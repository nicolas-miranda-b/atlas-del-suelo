"""Cobertura: qué parte del mercado ve el Atlas, contra cifras oficiales y gremiales.

Las cifras se cargan a mano en ``config/cobertura.yaml`` (como la normativa): cada una con valor, unidad,
período, ámbito, qué cubre, documento, ubicación (hoja y celda, página), fecha de consulta y estado.
Lo que el esquema hace cumplir:

* ``verificado`` exige valor, fecha (``verificado_el``) y una fuente con ubicación en un documento
  declarado; ``por_verificar`` con valor exige una nota que diga por qué no se verificó;
* toda fuente nombra un documento declarado en el archivo.

La medición (:func:`medir`) cuenta, en una base de ``atlas derivar``, los departamentos en venta activos
en preventa, en obra o a estrenar del ámbito, con sus m² construidos. Un aviso es del ámbito si su
``municipio`` es una de las zonas del portal que caen en el municipio (C21 llama «municipio» a la zona
de la ciudad) o es el municipio oficial mismo (RE/MAX trae el municipio de verdad, de ``city``).
Si la base trae la columna de duplicados entre portales (:data:`COLUMNA_DUPLICADO`),
cada inmueble cuenta una vez.

La comparación (:func:`comparar`) es una **razón de orden de magnitud**, no un porcentaje de cobertura:
el Atlas mide un stock (lo anunciado hoy) y los permisos son un flujo (lo aprobado en un año, de todo
uso). La explicación de cada razón lo dice (``docs/metodo.md`` §23).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RUTA_POR_OMISION = Path("config/cobertura.yaml")
#: Las etapas que cuentan como oferta nueva.
ETAPAS_NUEVAS = ("preventa", "en_obra", "a_estrenar")
#: m² construidos plausibles de un departamento; fuera de esto el aviso cuenta, pero sin m².
M2_MIN, M2_MAX = 15.0, 1000.0
#: Columna de ``avisos_actuales`` que marca un aviso repetido de otro portal: el id del aviso que se
#: conserva, nula si no es un duplicado.
COLUMNA_DUPLICADO = "duplicado_de"
#: Denominadores de la etiqueta «≈ 1/N» (se elige el más cercano en escala logarítmica).
FRACCIONES = (2, 3, 4, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 200, 500, 1000)
AVISO = (
    "Razón de orden de magnitud, no un porcentaje de cobertura: el Atlas mide los m² de departamentos "
    "nuevos anunciados hoy (un stock) y los permisos de construcción, los m² de todo uso aprobados en un "
    "año (un flujo). Aquí no se usan precios; donde el Atlas da precios, son precio pedido, no de cierre."
)

Estado = Literal["verificado", "por_verificar"]
Unidad = Literal["m2", "obras", "permisos", "porcentaje"]
Magnitud = Literal["flujo_anual", "flujo_parcial", "stock", "participacion"]


# ---- Esquema de config/cobertura.yaml ------------------------------------------------------- #


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Documento(_Modelo):
    """Un documento consultado (no se commitea): URL, página que lo enlaza y hash si se descargó."""

    titulo: str
    editor: str
    url: str = Field(pattern=r"^https://")
    pagina: str | None = Field(default=None, pattern=r"^https://")
    publicado: str | None
    consultado_el: date
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class Fuente(_Modelo):
    documento: str
    ubicacion: str = Field(min_length=1, description="hoja y celda, página, cuadro o párrafo")


class Cifra(_Modelo):
    nombre: str
    valor: float | None
    unidad: Unidad
    magnitud: Magnitud
    periodo: str
    ambito: str
    municipio: str | None = Field(description="el municipio, si la cifra es exactamente de uno")
    cubre: str
    preliminar: bool
    comparar: bool = Field(description="se compara con lo que ve el Atlas")
    estado: Estado
    verificado_el: date | None
    nota: str | None = None
    fuente: Fuente

    @model_validator(mode="after")
    def _verificada_con_cita(self) -> Self:
        if self.estado == "verificado":
            if self.valor is None:
                raise ValueError(f"{self.nombre}: una cifra verificada tiene valor")
            if self.verificado_el is None:
                raise ValueError(f"{self.nombre}: una cifra verificada dice cuándo se verificó")
        elif self.valor is not None and not self.nota:
            raise ValueError(f"{self.nombre}: una cifra por verificar dice en la nota por qué")
        return self


class Ambito(_Modelo):
    """Qué avisos cuentan como el municipio: el portal llama «municipio» a la zona de la ciudad."""

    nombre: str
    municipio_oficial: str
    departamento: str
    zonas_portal: list[str] = Field(min_length=1)
    nota: str | None = None


class Cobertura(_Modelo):
    version: Literal[1]
    ambito_atlas: Ambito
    documentos: dict[str, Documento]
    cifras: dict[str, Cifra]

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        for clave, cifra in self.cifras.items():
            if cifra.fuente.documento not in self.documentos:
                raise ValueError(f"{clave}: documento {cifra.fuente.documento!r} no declarado")
        return self

    def comparables(self) -> list[tuple[str, Cifra]]:
        """Las cifras que se comparan: m² de flujo anual del municipio o de stock; verificadas primero."""
        lista = [
            (clave, c)
            for clave, c in self.cifras.items()
            if c.comparar
            and c.valor
            and c.unidad == "m2"
            and (
                (c.magnitud == "flujo_anual" and c.municipio == self.ambito_atlas.municipio_oficial)
                or c.magnitud == "stock"
            )
        ]
        return sorted(lista, key=lambda par: (par[1].estado != "verificado", par[1].magnitud != "flujo_anual"))


def cargar(ruta: Path = RUTA_POR_OMISION) -> Cobertura:
    return Cobertura.model_validate(yaml.safe_load(ruta.read_text(encoding="utf-8")))


# ---- Medición en la base ---------------------------------------------------------------------- #


@dataclass
class Oferta:
    """Lo que ve el Atlas en el ámbito: departamentos en venta activos, solo conteos y m²."""

    fecha: str
    portales: list[str] = field(default_factory=list)
    unidades: int = 0
    m2: float = 0.0
    por_etapa: dict[str, tuple[int, float]] = field(default_factory=dict)
    unidades_sin_m2: int = 0
    sin_etapa: int = 0
    m2_sin_etapa: float = 0.0
    usados: int = 0
    varias_tipologias: int = 0
    columna_duplicados: str | None = None
    duplicados: int | None = None
    fuera_del_ambito: dict[str, int] = field(default_factory=dict)

    def sumar(self, portal: str, etapa: str | None, m2: float | None, varias: bool, repetido: bool) -> None:
        """Un aviso activo del ámbito."""
        if repetido:
            self.duplicados = (self.duplicados or 0) + 1
            return
        if portal not in self.portales:
            self.portales = sorted([*self.portales, portal])
        util = m2 is not None and M2_MIN <= m2 <= M2_MAX
        if etapa is None:
            self.sin_etapa += 1
            self.m2_sin_etapa += m2 if util and m2 is not None else 0.0
            return
        if etapa not in ETAPAS_NUEVAS:
            self.usados += 1
            return
        self.unidades += 1
        self.varias_tipologias += varias
        n, superficie = self.por_etapa.get(etapa, (0, 0.0))
        if util and m2 is not None:
            self.m2 += m2
            self.por_etapa[etapa] = (n + 1, superficie + m2)
        else:
            self.unidades_sin_m2 += 1
            self.por_etapa[etapa] = (n + 1, superficie)


def medir(base: Path, ambito: Ambito) -> Oferta:
    """Cuenta la oferta nueva del ámbito en una base de ``atlas derivar`` (local o pública)."""
    import duckdb

    with duckdb.connect(str(base), read_only=True) as con:
        meta = dict(con.execute("select clave, valor from meta").fetchall())
        tipos = {fila[0]: str(fila[1]).upper() for fila in con.execute("describe avisos_actuales").fetchall()}
        columna = COLUMNA_DUPLICADO if COLUMNA_DUPLICADO in tipos else None
        repetido = f"{columna} is not null" if columna else "false"
        varias = "coalesce(varias_tipologias, false)" if "varias_tipologias" in tipos else "false"
        filas = con.execute(
            f"""
            select portal, etapa, m2_construidos, {varias}, {repetido}, municipio
            from avisos_actuales
            where operacion = 'venta' and tipo = 'departamento' and estado = 'activo' and departamento = ?
            order by portal, id_aviso
            """,
            [ambito.departamento],
        ).fetchall()
    oferta = Oferta(fecha=str(meta.get("ultima_corrida_completa") or meta.get("fecha_datos") or ""))
    oferta.columna_duplicados = columna
    if columna is not None:
        oferta.duplicados = 0
    # C21 trae la zona de la ciudad en `municipio`; RE/MAX, el municipio de verdad.
    zonas = {*ambito.zonas_portal, ambito.municipio_oficial}
    for portal, etapa, m2, es_varias, es_repetido, zona in filas:
        if zona not in zonas:
            clave = zona or "sin zona"
            oferta.fuera_del_ambito[clave] = oferta.fuera_del_ambito.get(clave, 0) + 1
            continue
        oferta.sumar(portal, etapa, m2, bool(es_varias), bool(es_repetido))
    return oferta


# ---- Comparación ------------------------------------------------------------------------------- #


def numero(valor: float, decimales: int = 0) -> str:
    """Número con punto de miles y coma decimal («478.502», «0,35»)."""
    texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "§").replace(".", ",").replace("§", ".")


def significativas(valor: float, cifras: int = 2) -> float:
    """Redondeo a ``cifras`` cifras significativas (0,0349 → 0,035)."""
    if valor == 0:
        return 0.0
    return round(valor, cifras - 1 - math.floor(math.log10(abs(valor))))


def orden(razon: float) -> str:
    """Etiqueta de orden de magnitud: la fracción «≈ 1/N» más cercana en escala logarítmica, con N en
    :data:`FRACCIONES` (o «≈ 1 vez» si 1 queda más cerca); desde 1, «≈ N veces» con N a una cifra
    significativa. 0,040 → «≈ 1/25»; 0,17 → «≈ 1/5»; 12 → «≈ 10 veces»."""
    if razon >= 1:
        veces = significativas(razon, 1)
        return "≈ 1 vez" if veces == 1 else f"≈ {numero(veces)} veces"
    n = min((1, *FRACCIONES), key=lambda d: abs(math.log(razon * d)))
    return "≈ 1 vez" if n == 1 else f"≈ 1/{numero(n)}"


def _texto_razon(razon: float) -> str:
    decimales = max(0, 1 - math.floor(math.log10(razon))) if razon > 0 else 0
    return numero(significativas(razon), decimales)


@dataclass(frozen=True)
class Comparacion:
    clave: str
    estado: Estado
    razon: float | None
    orden: str | None
    meses: float | None
    razon_con_sin_etapa: float | None
    explicacion: str


def comparar(oferta: Oferta, cobertura: Cobertura) -> tuple[list[Comparacion], str | None]:
    """Las razones contra cada cifra comparable y, si no hay ninguna, por qué."""
    ambito = cobertura.ambito_atlas
    comparables = cobertura.comparables()
    if not comparables:
        return [], (
            f"No hay una cifra oficial comparable cargada para {ambito.nombre}: hace falta una superficie (m²) "
            "de permisos de construcción de ese municipio o un censo de obras en construcción."
        )
    if oferta.m2 <= 0:
        return [
            Comparacion(
                clave, cifra.estado, None, None, None, None, "El Atlas no ve m² de departamentos nuevos en el ámbito."
            )
            for clave, cifra in comparables
        ], None
    salida = []
    for clave, cifra in comparables:
        assert cifra.valor is not None
        razon = oferta.m2 / cifra.valor
        texto = _texto_razon(razon)
        visto = f"Los {numero(oferta.m2)} m² de departamentos nuevos que el Atlas ve anunciados al {oferta.fecha}"
        if cifra.magnitud == "flujo_anual":
            meses = round(12 * razon, 1)
            explicacion = (
                f"{visto} son {texto} veces ({orden(razon)}) los {numero(cifra.valor)} m² que se registraron en "
                f"permisos de construcción en {ambito.municipio_oficial} en {cifra.periodo}: "
                f"unos {numero(meses, 1)} meses de permisos. No es un porcentaje de cobertura: un lado es lo "
                "anunciado hoy (solo departamentos, m² de la unidad, de proyectos aprobados en distintos años) y "
                "el otro lo aprobado en un año (todo uso, superficie construida, con ampliaciones, remodelaciones "
                "y regularizaciones)."
            )
        else:
            meses = None
            explicacion = (
                f"{visto} son {texto} veces ({orden(razon)}) los {numero(cifra.valor)} m² en construcción de "
                f"«{cifra.nombre}». Los dos son stock, pero el censo cuenta obras de todo uso "
                "en un ámbito más grande que el municipio y mide superficie construida, no la de las unidades en "
                "venta; y es de otra fecha."
            )
        tope = (oferta.m2 + oferta.m2_sin_etapa) / cifra.valor if oferta.sin_etapa else None
        if tope is not None:
            explicacion += (
                f" Si los {numero(oferta.sin_etapa)} avisos sin etapa ({numero(oferta.m2_sin_etapa)} m²) también "
                f"fueran nuevos, serían {_texto_razon(tope)} veces ({orden(tope)})."
            )
        if cifra.preliminar:
            explicacion += " La cifra oficial es preliminar."
        if cifra.estado == "por_verificar":
            explicacion += " Por verificar: la cifra no se leyó en el documento original."
        salida.append(
            Comparacion(
                clave,
                cifra.estado,
                significativas(razon, 3),
                orden(razon),
                meses,
                significativas(tope, 3) if tope is not None else None,
                explicacion,
            )
        )
    return salida, None


LIMITES = (
    "Un aviso no es una unidad vendible: un aviso puede ofrecer varias tipologías de un proyecto, y un "
    "proyecto puede anunciar solo una parte de sus unidades.",
    "Los m² de un aviso son los de la unidad que anuncia; los de un permiso son la superficie construida "
    "total, con áreas comunes y estacionamientos.",
    "El permiso cuenta todo uso y todo trámite (obra nueva, ampliación, remodelación, regularización); el "
    "INE no publica por municipio la parte de vivienda multifamiliar.",
    "Lo que el Atlas ve depende de los portales leídos: lo que se vende sin portal (directo de la "
    "constructora, redes sociales) no está.",
)


def _cifra_web(clave: str, cifra: Cifra, documentos: Mapping[str, Documento]) -> dict[str, Any]:
    documento = documentos[cifra.fuente.documento]
    return {
        "clave": clave,
        "nombre": cifra.nombre,
        "valor": cifra.valor,
        "unidad": cifra.unidad,
        "magnitud": cifra.magnitud,
        "periodo": cifra.periodo,
        "ambito": " ".join(cifra.ambito.split()),
        "cubre": " ".join(cifra.cubre.split()),
        "preliminar": cifra.preliminar,
        "estado": cifra.estado,
        "verificado_el": cifra.verificado_el.isoformat() if cifra.verificado_el else None,
        "fuente": f"{' '.join(documento.titulo.split())} ({documento.editor})",
        "url": documento.url,
        "ubicacion": cifra.fuente.ubicacion,
        "consultado_el": documento.consultado_el.isoformat(),
        "nota": " ".join(cifra.nota.split()) if cifra.nota else None,
    }


def seccion_web(oferta: Oferta, cobertura: Cobertura, *, ejemplo: bool = False) -> dict[str, Any]:
    """La clave ``cobertura`` de ``atlas.json`` (el modelo es ``web.CoberturaWeb``)."""
    comparaciones, sin_comparable = comparar(oferta, cobertura)
    ambito = cobertura.ambito_atlas
    return {
        "aviso": ("EJEMPLO SINTÉTICO: la oferta es inventada; las cifras oficiales son reales. " if ejemplo else "")
        + AVISO,
        "fecha_datos": oferta.fecha,
        "ambito": ambito.nombre,
        "zonas_portal": list(ambito.zonas_portal),
        "atlas": {
            "portales": oferta.portales,
            "unidades": oferta.unidades,
            "m2": round(oferta.m2),
            "por_etapa": {
                etapa: {"unidades": n, "m2": round(m2)} for etapa, (n, m2) in sorted(oferta.por_etapa.items())
            },
            "unidades_sin_m2": oferta.unidades_sin_m2,
            "sin_etapa": oferta.sin_etapa,
            "m2_sin_etapa": round(oferta.m2_sin_etapa),
            "varias_tipologias": oferta.varias_tipologias,
            "duplicados_descontados": oferta.duplicados,
        },
        "cifras": [_cifra_web(clave, c, cobertura.documentos) for clave, c in cobertura.cifras.items()],
        "comparaciones": [
            {
                "cifra": c.clave,
                "estado": c.estado,
                "razon": c.razon,
                "orden": c.orden,
                "meses": c.meses,
                "razon_con_sin_etapa": c.razon_con_sin_etapa,
                "explicacion": c.explicacion,
            }
            for c in comparaciones
        ],
        "sin_comparable": sin_comparable,
        "limites": list(LIMITES),
    }


def oferta_de_unidades(unidades: Sequence[Mapping[str, Any]], fecha: str, *, duplicados: int | None = None) -> Oferta:
    """Una :class:`Oferta` desde las ``unidades`` de un ``atlas.json`` (para el ejemplo sintético).

    Las unidades ya cuentan una vez: los repetidos entre portales no están entre ellas, y
    ``duplicados`` dice cuántos se descontaron (nulo: no se sabe)."""
    oferta = Oferta(fecha=fecha, duplicados=duplicados)
    for unidad in unidades:
        oferta.sumar(unidad.get("f") or "ejemplo", unidad.get("e"), unidad.get("m2"), False, False)
    return oferta


# ---- Ficha para la terminal ---------------------------------------------------------------------- #


def ficha(oferta: Oferta | None, cobertura: Cobertura) -> str:
    """La ficha en Markdown: lo que ve el Atlas, las cifras y las razones (solo conteos y m²)."""
    ambito = cobertura.ambito_atlas
    lineas = [f"# Cobertura del Atlas: {ambito.nombre}", "", AVISO, ""]
    if oferta is None:
        lineas += ["Sin base (`--duckdb`): solo las cifras cargadas.", ""]
    else:
        lineas += [
            f"## Lo que ve el Atlas al {oferta.fecha}",
            "",
            f"Departamentos en venta activos en preventa, en obra o a estrenar, zonas del portal "
            f"{', '.join(ambito.zonas_portal)} (departamento {ambito.departamento}).",
            "",
            f"- Avisos: {numero(oferta.unidades)}; m² construidos: {numero(oferta.m2)} "
            f"({numero(oferta.unidades_sin_m2)} avisos sin m² o con m² fuera de {numero(M2_MIN)}–{numero(M2_MAX)})",
        ]
        for etapa, (n, m2) in sorted(oferta.por_etapa.items()):
            lineas.append(f"  - {etapa.replace('_', ' ')}: {numero(n)} avisos, {numero(m2)} m²")
        lineas += [
            f"- Sin etapa (no cuentan): {numero(oferta.sin_etapa)} avisos, {numero(oferta.m2_sin_etapa)} m²; "
            f"usados (no cuentan): {numero(oferta.usados)}",
            f"- Avisos con varias tipologías: {numero(oferta.varias_tipologias)}",
            f"- Portales: {', '.join(oferta.portales) or 'ninguno'}; "
            + (
                f"repetidos entre portales descontados: {numero(oferta.duplicados or 0)} (columna "
                f"`{oferta.columna_duplicados}`)"
                if oferta.columna_duplicados
                else "la base no marca repetidos entre portales (cada aviso cuenta una vez por portal)"
            ),
        ]
        if oferta.fuera_del_ambito:
            fuera = ", ".join(f"{k}: {v}" for k, v in sorted(oferta.fuera_del_ambito.items()))
            lineas.append(f"- Fuera del ámbito (mismo departamento): {fuera}")
        lineas.append("")
    lineas += ["## Cifras cargadas", "", "| Cifra | Valor | Período | Estado | Dónde |", "|---|---|---|---|---|"]
    for clave, cifra in cobertura.cifras.items():
        valor = "—" if cifra.valor is None else f"{numero(cifra.valor)} {cifra.unidad.replace('m2', 'm²')}"
        lineas.append(
            f"| `{clave}` | {valor} | {cifra.periodo}{' (p)' if cifra.preliminar else ''} | {cifra.estado} | "
            f"{cifra.fuente.ubicacion} |"
        )
    lineas.append("")
    if oferta is not None:
        comparaciones, sin_comparable = comparar(oferta, cobertura)
        lineas += ["## Razones", ""]
        if sin_comparable:
            lineas.append(sin_comparable)
        for c in comparaciones:
            lineas.append(f"- **`{c.clave}`** ({c.estado}): {c.explicacion}")
        lineas.append("")
    lineas += ["## Límites", "", *(f"- {texto}" for texto in LIMITES)]
    return "\n".join(lineas) + "\n"
