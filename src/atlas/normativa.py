"""Normativa urbana de las zonas del piloto de lote (``config/normativa/<zona>.yaml``).

Cada archivo es una zona o faja del Código de Urbanismo y Obras de Santa Cruz de la Sierra, con sus
reglas. Lo que el esquema hace cumplir:

* toda regla dice ``estado``: ``verificado`` o ``por_verificar``;
* ``verificado`` exige valor, fecha (``verificado_el``) y al menos una fuente con artículo y página;
* ``por_verificar`` puede tener valor nulo o un supuesto, y entonces la nota dice cuál;
* cada fuente nombra un documento declarado en el archivo (con su URL y el hash del PDF que se leyó);
* las reglas que usa el cálculo de capacidad (:data:`REGLAS_CAPACIDAD`) tienen que estar.

Nunca se inventa una cifra normativa: si no hay cita exacta, la regla queda ``por_verificar``. La
normativa no reemplaza una consulta al municipio ni un estudio de suelo (``docs/normativa.md``).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

CARPETA_POR_OMISION = Path("config/normativa")
AVISO = "No reemplaza una consulta al municipio ni un estudio de suelo."

#: Reglas numéricas que necesita ``atlas.lote`` (todas verificadas en las zonas cargadas).
REGLAS_CAPACIDAD = (
    "indice_aprovechamiento",
    "indice_aprovechamiento_torre_aislada",
    "retiro_frontal_obligatorio",
    "linea_maxima_construccion",
    "niveles_basamento",
    "altura_piso_a_piso",
    "apoyo_colindancias_basamento",
    "retiro_primera_categoria",
    "retiro_segunda_categoria",
    "retiro_tercera_categoria",
    "incremento_torre_primera",
    "incremento_torre_segunda",
    "incremento_torre_tercera",
    "incentivo_ecosostenible",
    "superficie_minima_ecosostenible",
    "estacionamiento_mayor_80",
    "estacionamiento_menor_80",
    "estacionamiento_visitas",
    "modulo_estacionamiento",
    "area_uso_colectivo",
)

Valor = float | int | bool | str | None


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Documento(_Modelo):
    """Un documento leído: el PDF del municipio (no se commitea), con su URL y su hash."""

    titulo: str
    url: str = Field(pattern=r"^https://")
    edicion: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class Fuente(_Modelo):
    """Dónde está la regla: documento, artículo y página del PDF (la impresa, si es otra)."""

    documento: str
    articulo: str
    pagina_pdf: int = Field(ge=1)
    pagina_impresa: int | None = Field(default=None, ge=0)


class Regla(_Modelo):
    nombre: str
    valor: Valor
    unidad: str | None
    estado: Literal["verificado", "por_verificar"]
    verificado_el: date | None
    nota: str | None = None
    fuentes: list[Fuente] = Field(default_factory=list)

    @model_validator(mode="after")
    def _verificado_con_cita(self) -> Self:
        if self.estado == "verificado":
            if self.valor is None:
                raise ValueError(f"{self.nombre}: una regla verificada tiene valor")
            if self.verificado_el is None:
                raise ValueError(f"{self.nombre}: una regla verificada dice cuándo se verificó")
            if not self.fuentes:
                raise ValueError(f"{self.nombre}: una regla verificada cita artículo y página")
        elif self.valor is not None and not self.nota:
            raise ValueError(f"{self.nombre}: un valor por verificar es un supuesto y la nota lo dice")
        return self

    @property
    def numero(self) -> float:
        """El valor como número (falla si la regla no es numérica)."""
        if isinstance(self.valor, bool) or not isinstance(self.valor, int | float):
            raise TypeError(f"{self.nombre}: no es un número ({self.valor!r})")
        return float(self.valor)


class Zona(_Modelo):
    """Una zona o faja del Código, con sus reglas."""

    version: Literal[1]
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    nombre: str
    codigo: str
    corredor: str | None
    ubicacion: str
    aplicacion: str
    documentos: dict[str, Documento]
    aviso: str
    reglas: dict[str, Regla]

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        for clave, regla in self.reglas.items():
            for fuente in regla.fuentes:
                if fuente.documento not in self.documentos:
                    raise ValueError(f"{self.id}.{clave}: documento {fuente.documento!r} no declarado")
        faltan = [r for r in REGLAS_CAPACIDAD if r not in self.reglas]
        if faltan:
            raise ValueError(f"{self.id}: faltan reglas para la capacidad: {', '.join(faltan)}")
        for clave in REGLAS_CAPACIDAD:
            regla = self.reglas[clave]
            if regla.estado != "verificado":
                raise ValueError(f"{self.id}.{clave}: el cálculo de capacidad solo usa reglas verificadas")
            regla.numero  # noqa: B018 (falla si no es un número)
        if AVISO not in self.aviso:
            raise ValueError(f"{self.id}: el aviso dice «{AVISO}»")
        return self

    def regla(self, clave: str) -> Regla:
        return self.reglas[clave]

    def numero(self, clave: str) -> float:
        return self.reglas[clave].numero

    def cita(self, clave: str) -> str:
        """Cita corta: «Ley 1933, art. 432 (cuadro F1), p. 51 del PDF»; varias, separadas por «; »."""
        partes = []
        for fuente in self.reglas[clave].fuentes:
            numero = fuente.documento.partition("_")[2]
            origen = f"Ley {numero}" if fuente.documento.startswith("ley_") else f"CUO Tomo {numero.upper()}"
            pagina = f"p. {fuente.pagina_pdf} del PDF"
            if fuente.pagina_impresa is not None and fuente.pagina_impresa != fuente.pagina_pdf:
                pagina += f" (impresa {fuente.pagina_impresa})"
            articulo = f"art. {fuente.articulo}" if fuente.articulo[0].isdigit() else fuente.articulo
            partes.append(f"{origen}, {articulo}, {pagina}")
        return "; ".join(partes)

    def url(self, clave: str) -> str | None:
        fuentes = self.reglas[clave].fuentes
        return self.documentos[fuentes[0].documento].url if fuentes else None

    def por_verificar(self) -> list[str]:
        return [clave for clave, regla in self.reglas.items() if regla.estado == "por_verificar"]


def cargar_zona(ruta: Path) -> Zona:
    datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    zona = Zona.model_validate(datos)
    if zona.id != ruta.stem:
        raise ValueError(f"{ruta.name}: el id ({zona.id}) tiene que ser el nombre del archivo")
    return zona


def cargar(carpeta: Path = CARPETA_POR_OMISION) -> dict[str, Zona]:
    """Todas las zonas de la carpeta, por id."""
    zonas = [cargar_zona(ruta) for ruta in sorted(carpeta.glob("*.yaml"))]
    if not zonas:
        raise FileNotFoundError(f"{carpeta}: no hay zonas de normativa")
    return {z.id: z for z in zonas}
