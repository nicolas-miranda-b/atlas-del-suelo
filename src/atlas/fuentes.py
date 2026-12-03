"""Catálogo de fuentes (``config/fuentes.yaml``).

Cada portal tiene una entrada con su base legal, su estado y la fecha en que se comprobó.
El catálogo no es decorativo: ``atlas capturar`` se niega a leer un portal que no esté
``activa``, comprobado y con lector.

Reglas que el esquema hace cumplir:

* toda entrada declara ``base_legal`` y ``estado``;
* ``verificada: {valor: true}`` exige fecha: lo comprobado dice cuándo;
* ``activa`` exige ``url``.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

RUTA_POR_OMISION = Path("config/fuentes.yaml")


class EstadoFuente(StrEnum):
    """Si la fuente se lee."""

    ACTIVA = "activa"
    PENDIENTE = "pendiente"
    BLOQUEADA = "bloqueada"


class Publicable(StrEnum):
    """Si lo derivado de la fuente se puede publicar."""

    SI = "si"
    NO = "no"
    A_CONFIRMAR = "a_confirmar"


class Verificacion(BaseModel):
    """Si lo que dice la entrada se comprobó contra la fuente real, y cuándo."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    valor: bool
    fecha: date | None = None

    @model_validator(mode="after")
    def _con_fecha(self) -> Self:
        if self.valor and self.fecha is None:
            raise ValueError("verificada.valor = true exige verificada.fecha")
        return self


class Fuente(BaseModel):
    """Un portal de avisos."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    nombre: str
    url: str | None = None
    acceso: str
    base_legal: str = Field(min_length=10)
    estado: EstadoFuente
    publicable: Publicable
    verificada: Verificacion
    lector: str | None = None
    notas: str = ""

    @model_validator(mode="after")
    def _activa_con_url(self) -> Self:
        if self.estado is EstadoFuente.ACTIVA and not self.url:
            raise ValueError(f"{self.id}: una fuente activa exige url")
        return self

    @property
    def se_lee(self) -> bool:
        """El sistema la lee solo: activa, comprobada y con lector."""
        return self.estado is EstadoFuente.ACTIVA and self.verificada.valor and self.lector is not None


class Catalogo(BaseModel):
    """El archivo entero."""

    model_config = ConfigDict(extra="forbid")

    version: int
    fuentes: list[Fuente]

    @model_validator(mode="after")
    def _ids_unicos(self) -> Self:
        ids = [fuente.id for fuente in self.fuentes]
        repetidos = sorted({i for i in ids if ids.count(i) > 1})
        if repetidos:
            raise ValueError(f"ids repetidos: {repetidos}")
        return self

    def fuente(self, id_: str) -> Fuente:
        """La entrada con ese id."""
        for fuente in self.fuentes:
            if fuente.id == id_:
                return fuente
        raise KeyError(f"no hay una fuente {id_!r} en el catálogo")


def cargar(ruta: Path = RUTA_POR_OMISION) -> Catalogo:
    """Lee y valida el catálogo."""
    with ruta.open(encoding="utf-8") as archivo:
        return Catalogo.model_validate(yaml.safe_load(archivo))
