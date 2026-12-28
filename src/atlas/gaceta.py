"""Vigía de la Gaceta Municipal de Santa Cruz de la Sierra: avisa cuando sale una norma de construcción.

El municipio publica sus leyes y decretos en páginas HTML con una tabla: número, fecha, título y PDF.
Cada día se leen las dos listas y se comparan con las normas ya revisadas (``config/gaceta.yaml``). Una
que hable de urbanismo y no esté ahí es un aviso: alguien tiene que leerla y, si cambia un valor,
actualizar ``config/normativa/``. El vigía **no interpreta** la ley ni cambia ninguna cifra.

La comparación es por número y fecha juntos, y nunca por «más nueva que»: la lista trae fechas mal
cargadas (un decreto de 2020 figura en 1969) y leyes fuera de orden. El número solo no alcanza: una
corrección se publica con el mismo número que la ley que corrige (pasó con la 1234 y la 1614).

El filtro mira el título. Una norma que cambie la edificación sin decirlo en el título se escapa; por
eso el resumen cuenta también cuántas normas se leyeron, y si la lista viene más corta que lo conocido
se corta con error en vez de decir «sin novedades».
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from urllib.parse import quote, urljoin

import yaml
from pydantic import BaseModel, ConfigDict, Field

from atlas.errores import FormaCambiada
from atlas.http import ClienteEducado
from atlas.robots import VerificadorRobots

RUTA_CONFIG = Path("config/gaceta.yaml")

#: Temas que pueden cambiar lo que se puede construir. Se busca en el título, en mayúsculas y sin tildes.
_TEMAS = re.compile(
    r"URBANISMO|ORDENAMIENTO (TERRITORIAL|URBANO)|PLAN (DIRECTOR|MAESTRO)|\bPLOT\b|EDIFICACION|ZONIFICACION"
    r"|APROVECHAMIENTO|ESTRUCTURA URBANA|LIMITACION DEL AREA URBANA|RADIO URBANO|PROPIEDAD HORIZONTAL"
    r"|NORMA(S|TIVA)? (TECNICAS? )?URBAN|LINEA MUNICIPAL|MI CONSTRUCCION|CONSTRUCCIONES\b|ALTURAS? DE EDIFI"
)
#: Presupuesto y créditos para obras públicas: nombran construcciones y no cambian ninguna regla.
_AJENAS = re.compile(r"MODIFICACION PRESUPUESTARIA|CREDITO PUBLICO|TRANSPORTE NO MOTORIZADO")

_FILA = re.compile(r"<tr[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_CELDA = re.compile(r"<td[^>]*>(.*?)</td>", re.IGNORECASE | re.DOTALL)
_ETIQUETA = re.compile(r"<[^>]+>")
_ENLACE = re.compile(r'href="([^"]+)"', re.IGNORECASE)
#: «N° 1933», «Nº 028/2015», «N° 07-2025» y «Nº 001-A/2021».
_NUMERO = re.compile(r"(\d+)(?:\s*-\s*([A-Z]))?(?:\s*[/-]\s*(\d{4}))?\s*$")


class Lista(BaseModel):
    """Una página de la Gaceta y cuántas normas traía la última vez que se miró."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tipo: Annotated[str, Field(pattern=r"^[a-z]+$")]
    url: Annotated[str, Field(pattern=r"^https://www\.gmsantacruz\.gob\.bo/")]
    minimo: Annotated[int, Field(gt=0)]


class Configuracion(BaseModel):
    """``config/gaceta.yaml``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    listas: Annotated[list[Lista], Field(min_length=1)]
    revisadas: list[Annotated[str, Field(pattern=r"^[a-z]+-\d+(-[a-z])?(-\d{4})?(-\d{8})?$")]]


@dataclass(frozen=True)
class Norma:
    """Una fila de la lista."""

    clave: str
    nombre: str
    fecha: str
    titulo: str
    url: str

    @property
    def es_de_construccion(self) -> bool:
        """El título habla de urbanismo o edificación, y no es una ley de presupuesto."""
        titulo = _plano(self.titulo)
        return bool(_TEMAS.search(titulo)) and not _AJENAS.search(titulo)


def cargar(ruta: Path = RUTA_CONFIG) -> Configuracion:
    """Lee y valida la configuración."""
    return Configuracion.model_validate(yaml.safe_load(ruta.read_text(encoding="utf-8")))


def _plano(texto: str) -> str:
    sin_tildes = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_tildes).upper()


def _texto(celda: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_ETIQUETA.sub(" ", celda))).strip()


def interpretar(pagina: str, lista: Lista) -> list[Norma]:
    """Las normas de una página. Corta si faltan filas o si una no se entiende: callar sería peor."""
    normas = []
    for fila in _FILA.findall(pagina):
        celdas = _CELDA.findall(fila)
        if len(celdas) < 4:
            continue
        nombre, fecha, titulo = (_texto(c) for c in celdas[:3])
        numero = _NUMERO.search(nombre)
        if numero is None:
            raise FormaCambiada(f"{lista.tipo}: una fila no trae número de norma")
        orden, letra, anio = numero.groups()
        partes = [lista.tipo, str(int(orden)), (letra or "").lower(), anio, re.sub(r"\D", "", fecha)]
        clave = "-".join(x for x in partes if x)
        enlace = _ENLACE.search(celdas[3])
        url = quote(urljoin(lista.url, html.unescape(enlace.group(1))), safe=":/%") if enlace else lista.url
        normas.append(Norma(clave, nombre, fecha, titulo, url))
    if len(normas) < lista.minimo:
        raise FormaCambiada(f"{lista.tipo}: la lista trae {len(normas)} normas y se conocían {lista.minimo}")
    return normas


def descargar(cliente: ClienteEducado, lista: Lista) -> list[Norma]:
    """Un pedido por lista, si ``robots.txt`` lo permite."""
    VerificadorRobots(cliente).exigir(lista.url)
    respuesta = cliente.get(lista.url)
    if respuesta.status_code != 200:
        raise FormaCambiada(f"{lista.tipo}: la Gaceta respondió HTTP {respuesta.status_code}")
    return interpretar(respuesta.text, lista)


def sin_revisar(normas: Iterable[Norma], revisadas: Collection[str]) -> list[Norma]:
    """Las de construcción que nadie marcó como leídas."""
    vistas = set(revisadas)
    nuevas = {n.clave: n for n in normas if n.es_de_construccion and n.clave not in vistas}
    return list(nuevas.values())


def aviso_markdown(norma: Norma) -> str:
    """Cuerpo del aviso. El título viene de una página ajena: va como bloque de código, sin formato ni menciones."""
    titulo = re.sub(r"[`\x00-\x1f]", " ", norma.titulo)[:900]
    return "\n".join(
        [
            "La Gaceta Municipal de Santa Cruz de la Sierra trae una norma que puede cambiar lo que se puede",
            "construir.",
            "",
            "```text",
            titulo,
            "```",
            "",
            f"- Fecha que figura en la lista: {re.sub(r'[^0-9-]', '', norma.fecha) or 'sin fecha'}",
            f"- Documento: <{norma.url}>",
            "",
            "Qué hacer: leerla, corregir `config/normativa/` si cambia un valor (con artículo y página) y agregar "
            f"`{norma.clave}` a `revisadas` en `config/gaceta.yaml`. Hasta entonces, las capacidades del piloto "
            "pueden estar calculadas con una regla vieja.",
            "",
        ]
    )


def resumen_markdown(leidas: dict[str, int], nuevas: list[Norma]) -> str:
    """Una línea por lista y una por norma sin revisar."""
    lineas = ["### Gaceta Municipal", "", *[f"- {tipo}: {n} normas leídas" for tipo, n in leidas.items()]]
    lineas.append(f"- normas de construcción sin revisar: {len(nuevas)}")
    return "\n".join([*lineas, *[f"  - {n.clave}: <{n.url}>" for n in nuevas]])
