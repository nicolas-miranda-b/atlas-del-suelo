"""Posibles duplicados entre portales: la misma unidad publicada en C21 y en RE/MAX.

Dos avisos de **portales distintos** son la misma unidad si se cumplen todas:

* misma operación y mismo tipo normalizados, y los mismos dormitorios (corregidos; nulo = nulo);
* coordenadas a ≤ :data:`DISTANCIA_M` (25 m). Se usa la coordenada exacta (privada); basta con que
  exista, aunque sea compartida por varias oficinas: con los demás criterios, un falso positivo
  necesita dos unidades del mismo tamaño y precio en el mismo punto;
* m² de la superficie base (construidos, o del terreno en terreno y rural) a ±2 % y precio en USD a ±3 %
  (el tipo de cambio del día puede mover un poco un precio en bolivianos);
* estuvieron publicados a la vez (sus períodos entre primera y última vez se tocan).

Cada aviso se empareja a lo sumo con uno del otro portal: primero los pares más cercanos y de precio
más parecido. De cada par cuenta uno solo en los agregados: el que tiene nombre de proyecto si solo
uno lo tiene (así la unidad entra al proyecto por el aviso que lo nombra), y si no, el del portal que va
primero en :data:`PRIORIDAD` (C21). El otro queda con ``duplicado_de`` = ``portal:id`` del que cuenta.
**Ninguna fila se borra**: las dos siguen en ``avisos_actuales`` con ``posible_duplicado``.

Es conservador a propósito: agentes de dos portales ubican el mismo edificio con decenas de metros de
diferencia (§14), así que muchos duplicados reales no se marcan y la oferta puede contar de más. Una
marca de más haría lo contrario (contar de menos) y es peor para un comité.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import h3

from atlas.proyectos import distancia_m

DISTANCIA_M = 25.0
TOLERANCIA_M2 = 0.02
TOLERANCIA_PRECIO = 0.03
#: Cuál cuenta cuando dos avisos son la misma unidad: el primer portal de la lista.
PRIORIDAD = ("c21", "remax")


def _razon(a: float, b: float) -> float:
    return max(a, b) / min(a, b)


def _comparable(fila: Mapping[str, Any]) -> bool:
    return bool(
        fila.get("lat") is not None
        and fila.get("lon") is not None
        and fila.get("operacion")
        and fila.get("tipo")
        and (fila.get("precio_usd") or 0) > 0
        and (fila.get("m2_base") or 0) > 0
    )


def mismo_inmueble(a: Mapping[str, Any], b: Mapping[str, Any], distancia: float) -> bool:
    """Si dos avisos de portales distintos parecen la misma unidad (ver el docstring del módulo)."""
    if a["portal"] == b["portal"] or not (_comparable(a) and _comparable(b)):
        return False
    if (a["operacion"], a["tipo"], a.get("dormitorios")) != (b["operacion"], b["tipo"], b.get("dormitorios")):
        return False
    if distancia > DISTANCIA_M:
        return False
    if _razon(a["m2_base"], b["m2_base"]) > 1 + TOLERANCIA_M2:
        return False
    if _razon(a["precio_usd"], b["precio_usd"]) > 1 + TOLERANCIA_PRECIO:
        return False
    desde_a: date | None = a.get("primera_vez")
    hasta_a: date | None = a.get("ultima_vez")
    desde_b: date | None = b.get("primera_vez")
    hasta_b: date | None = b.get("ultima_vez")
    if desde_a is None or hasta_a is None or desde_b is None or hasta_b is None:
        return True
    return desde_a <= hasta_b and desde_b <= hasta_a


def _orden(portal: str) -> tuple[int, str]:
    return (PRIORIDAD.index(portal) if portal in PRIORIDAD else len(PRIORIDAD), portal)


def _cual_cuenta(fila: Mapping[str, Any]) -> tuple[bool, tuple[int, str], str]:
    """Orden para elegir cuál cuenta: primero el que tiene nombre de proyecto, después por portal e id."""
    return (not fila.get("nombre_extraido"), _orden(fila["portal"]), str(fila["id_aviso"]))


def marcar(filas: Sequence[dict[str, Any]]) -> int:
    """Pone ``posible_duplicado`` y ``duplicado_de`` en cada fila. Devuelve cuántas quedan fuera de los agregados."""
    for fila in filas:
        fila["posible_duplicado"] = False
        fila["duplicado_de"] = None
    comparables = [f for f in filas if _comparable(f)]
    if len({f["portal"] for f in comparables}) < 2:
        return 0
    por_celda: dict[str, list[dict[str, Any]]] = {}
    celda: dict[int, str] = {}
    for fila in comparables:
        # Resolución 9: celdas de unos 174 m de lado; dos puntos a ≤ 25 m están en la misma o en una vecina.
        celda[id(fila)] = h3.latlng_to_cell(fila["lat"], fila["lon"], 9)
        por_celda.setdefault(celda[id(fila)], []).append(fila)

    def clave(fila: Mapping[str, Any]) -> str:
        return f"{fila['portal']}:{fila['id_aviso']}"

    pares: list[tuple[float, float, str, str, dict[str, Any], dict[str, Any]]] = []
    for a in comparables:
        for vecina in sorted(h3.grid_disk(celda[id(a)], 1)):
            for b in por_celda.get(vecina, []):
                if a["portal"] == b["portal"] or clave(a) >= clave(b):
                    continue
                distancia = distancia_m(a["lat"], a["lon"], b["lat"], b["lon"])
                if mismo_inmueble(a, b, distancia):
                    pares.append(
                        (round(distancia, 3), _razon(a["precio_usd"], b["precio_usd"]), clave(a), clave(b), a, b)
                    )
    usados: set[str] = set()
    fuera = 0
    for _, _, clave_a, clave_b, a, b in sorted(pares, key=lambda p: p[:4]):
        if clave_a in usados or clave_b in usados:
            continue
        usados |= {clave_a, clave_b}
        cuenta, otro = sorted((a, b), key=_cual_cuenta)
        cuenta["posible_duplicado"] = otro["posible_duplicado"] = True
        otro["duplicado_de"] = clave(cuenta)
        fuera += 1
    return fuera
