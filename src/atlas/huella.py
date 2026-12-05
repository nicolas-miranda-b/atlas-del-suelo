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

Cada portal tiene su receta (:data:`RECETA_HASH_POR_PORTAL`): la de C21 no cambió al sumar RE/MAX, que
deja fuera también rutas dentro de objetos (``price.updated_at``).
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


def sin_rutas(aviso: Mapping[str, Any], fuera: frozenset[str]) -> dict[str, Any]:
    """Copia del aviso sin las rutas de ``fuera`` (``"precio"`` o, dentro de un objeto, ``"price.updated_at"``)."""
    propias = {r for r in fuera if "." not in r}
    hijas: dict[str, set[str]] = {}
    for ruta in fuera:
        if "." in ruta:
            cabeza, resto = ruta.split(".", 1)
            hijas.setdefault(cabeza, set()).add(resto)
    copia: dict[str, Any] = {}
    for clave, valor in aviso.items():
        if clave in propias:
            continue
        if clave in hijas and isinstance(valor, Mapping):
            copia[clave] = sin_rutas(valor, frozenset(hijas[clave]))
        else:
            copia[clave] = valor
    return copia


def hash_contenido(aviso: Mapping[str, Any], fuera: frozenset[str] = VOLATILES) -> str:
    """Huella del aviso sin lo que cambia solo: decide si hay una versión nueva."""
    return huella(sin_rutas(aviso, fuera))


def _hash_receta(receta: Mapping[str, Any]) -> str:
    texto = json.dumps(receta, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


#: Huella de la receta: cambia si cambia la fórmula de :func:`hash_contenido`.
RECETA_HASH = _hash_receta(RECETA)

#: RE/MAX: lo que cambia solo está también dentro de objetos. ``quality_score`` es un puntaje del portal
#: (ordena el listado); ``price.price_in_dollars`` y ``price.exchange_rate_amount`` se mueven con el tipo de
#: cambio de RE/MAX, que no se usa (se convierte con el del BCB); ``price.updated_at`` es la fecha en que el
#: portal tocó el precio; ``_fotos`` es el conteo de fotos.
VOLATILES_REMAX = frozenset(
    {
        "_operacion",
        "_fotos",
        "quality_score",
        "price.updated_at",
        "price.price_in_dollars",
        "price.exchange_rate_amount",
        # El slug sale del título y la zona: si el portal lo rehace al editar el aviso, no es un cambio del
        # inmueble. El enlace de la versión vigente puede quedar viejo (ver docs/metodo.md §24.4).
        "slug",
    }
)
RECETA_REMAX: dict[str, Any] = {**RECETA, "nombre": "hash_contenido_remax", "fuera": sorted(VOLATILES_REMAX)}
RECETA_HASH_REMAX = _hash_receta(RECETA_REMAX)

#: Lo que cada portal deja fuera de ``hash_contenido`` y la huella de su receta.
FUERA_POR_PORTAL: dict[str, frozenset[str]] = {"c21": VOLATILES, "remax": VOLATILES_REMAX}
RECETA_HASH_POR_PORTAL: dict[str, str] = {"c21": RECETA_HASH, "remax": RECETA_HASH_REMAX}
