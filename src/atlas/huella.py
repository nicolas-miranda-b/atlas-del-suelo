"""Huellas de un aviso: qué cuenta como «cambió el contenido».

Dos huellas por aviso, las dos como los primeros 16 hex del SHA-256 de un JSON canónico:

* ``hash_listado``: el aviso saneado entero, tal como se vio ese día;
* ``hash_contenido``: lo mismo sin lo que cambia solo (:data:`VOLATILES`): la fecha de
  modificación del portal, el conteo de fotos y la consulta que lo trajo. Una versión nueva del
  aviso se escribe solo cuando cambia esta huella.

El JSON canónico (:func:`canonico`) no depende del orden de las claves, de los espacios ni de las
mayúsculas; un número escrito como texto vale lo mismo que el número; un campo nulo o vacío vale lo
mismo que un campo ausente. La fórmula entera está en :data:`RECETA`, y su huella
(:data:`RECETA_HASH`) va en cada versión: si la receta cambia, cambia la huella de la receta y hay
que reconstruir las versiones desde el primer día (``atlas normalizar --desde``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from typing import Any

#: Campos del aviso saneado que cambian solos y no cuentan como cambio de contenido.
#: (Los contadores de visitas ni siquiera pasan la lista blanca.)
VOLATILES = frozenset({"fechaModificacion", "fotos", "_operacion"})

RECETA: dict[str, Any] = {
    "nombre": "hash_contenido",
    "version": 1,
    "fuera": sorted(VOLATILES),
    "claves": "ordenadas",
    "textos": "espacios colapsados y casefold; vacío = nulo",
    "numeros": "texto numérico = número; float redondeado a 7 decimales; entero si no tiene parte decimal",
    "nulos": "un campo nulo o vacío (texto, objeto o lista) = un campo ausente",
    "corte": "sha256, 16 hex",
}

_ENTERO = re.compile(r"-?\d+")
_DECIMAL = re.compile(r"-?\d+\.\d+")


def _vacio(valor: Any) -> bool:
    return valor is None or valor == {} or valor == []


def canonico(valor: Any) -> Any:
    """Forma canónica de un valor JSON (ver el docstring del módulo)."""
    if valor is None or isinstance(valor, bool):
        return valor
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        if not math.isfinite(valor):
            return None
        redondo = round(valor, 7)
        return int(redondo) if redondo.is_integer() else redondo
    if isinstance(valor, str):
        texto = " ".join(valor.split()).casefold()
        if not texto:
            return None
        if _ENTERO.fullmatch(texto):
            return int(texto)
        if _DECIMAL.fullmatch(texto):
            return canonico(float(texto))
        return texto
    if isinstance(valor, Mapping):
        objeto: dict[str, Any] = {}
        for clave in sorted(valor, key=str):
            limpio = canonico(valor[clave])
            if not _vacio(limpio):
                objeto[str(clave)] = limpio
        return objeto
    if isinstance(valor, list | tuple):
        return [canonico(v) for v in valor]
    raise TypeError(f"valor no JSON: {type(valor).__name__}")


def huella(valor: Any) -> str:
    """Los primeros 16 hex del SHA-256 del JSON canónico de ``valor``."""
    texto = json.dumps(canonico(valor), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def hash_listado(aviso: Mapping[str, Any]) -> str:
    """Huella del aviso entero, con lo volátil incluido."""
    return huella(aviso)


def hash_contenido(aviso: Mapping[str, Any]) -> str:
    """Huella del aviso sin lo que cambia solo: decide si hay una versión nueva."""
    return huella({clave: valor for clave, valor in aviso.items() if clave not in VOLATILES})


#: Huella de la receta: cambia si cambia la fórmula de :func:`hash_contenido`.
RECETA_HASH = hashlib.sha256(
    json.dumps(RECETA, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()[:16]
