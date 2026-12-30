"""Las fuentes que tienen que estar contra las que están, una por una.

``controles.revisar`` recorre los portales que aparecen en ``corridas``. Uno que falta entero no aparece, así que no
avisaba: con C21 completo y RE/MAX sin una sola fila, los controles pasaban y se decidía publicar. Acá la lista no sale
de los datos, sale de ``config/fuentes.yaml``: toda fuente activa, comprobada y con lector es obligatoria.

De cada una se mide lo mismo, haya datos o no, y se escribe en ``web/estado.json``:

* la última captura completa, y cuántos avisos dijo haber visto;
* cuántos quedaron normalizados ese día, y de qué fecha es el dato más nuevo;
* qué parte trae precio y qué parte alguna superficie;
* avisos sin identificador, repetidos el mismo día o sin ninguna versión.

Un ``problema`` en una fuente obligatoria impide reemplazar la última publicación válida. No impide guardar lo de las
demás. Los pisos de precio y superficie no se comparan con la historia: rigen también el primer día de un portal, cuando
``controles.comparar`` todavía no opina.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from atlas import controles
from atlas.fuentes import Catalogo

#: Parte mínima de los avisos con precio y con alguna superficie. Los dos portales pasan de 99 % desde el 3-dic-2026.
MINIMO_PRECIO, MINIMO_SUPERFICIE = 0.90, 0.90


@dataclass(frozen=True)
class Estado:
    """Lo que se sabe de una fuente a una fecha. ``problemas`` vacío es que se puede usar."""

    portal: str
    captura: date | None = None
    vistos: int = 0
    dato: date | None = None
    registros: int = 0
    con_precio: float | None = None
    con_superficie: float | None = None
    problemas: tuple[str, ...] = field(default=())

    def a_json(self) -> dict[str, Any]:
        return {
            "captura": self.captura.isoformat() if self.captura else None,
            "vistos": self.vistos,
            "dato": self.dato.isoformat() if self.dato else None,
            "registros": self.registros,
            "con_precio": None if self.con_precio is None else round(self.con_precio, 4),
            "con_superficie": None if self.con_superficie is None else round(self.con_superficie, 4),
            "problemas": list(self.problemas),
        }


def obligatorias(catalogo: Catalogo) -> list[str]:
    """Las que el sistema lee solo. Sacar una es cambiar el catálogo, con su motivo, y no olvidarse de capturarla."""
    return [f.id for f in catalogo.fuentes if f.se_lee]


def mirar(datos: Path, esperadas: Iterable[str], hoy: date) -> dict[str, Estado]:
    """Una entrada por fuente esperada, aunque no haya nada de ella."""
    corridas = controles._tabla(datos / "corridas", ["portal", "fecha", "completa", "avisos_vistos"])
    desde = controles._desde(hoy)
    filas = controles._tabla(datos / "avistamientos", ["portal", "id_aviso", "fecha"], desde)
    versiones = controles._tabla(
        datos / "versiones", ["portal", "id_aviso", "fecha", "precio", "m2_construidos", "m2_terreno"]
    )
    return {p: _una(p, corridas, filas, versiones, hoy) for p in esperadas}


def _una(
    portal: str,
    corridas: list[dict[str, Any]],
    filas: list[dict[str, Any]],
    versiones: list[dict[str, Any]],
    hoy: date,
) -> Estado:
    completas = [c for c in corridas if c["portal"] == portal and c["completa"] and c["fecha"] <= hoy]
    suyas = [f for f in filas if f["portal"] == portal and f["fecha"] <= hoy]
    dato = max((f["fecha"] for f in suyas), default=None)
    if not completas:
        return Estado(portal, dato=dato, problemas=("no hay ninguna captura completa",))
    captura = max(c["fecha"] for c in completas)
    vistos = max(int(c["avisos_vistos"] or 0) for c in completas if c["fecha"] == captura)
    ids = Counter(f["id_aviso"] for f in suyas if f["fecha"] == captura)
    problemas = []
    if (hoy - captura).days > controles.FRESCURA:
        problemas.append(f"la última captura completa es del {captura}")
    if not vistos:
        problemas.append(f"la captura del {captura} figura completa y no vio ningún aviso")
    if not ids:
        problemas.append(f"la captura del {captura} no dejó ningún aviso normalizado")
        return Estado(portal, captura, vistos, dato, problemas=tuple(problemas))
    if sum(ids.values()) < vistos:
        problemas.append(f"faltan normalizar {vistos - sum(ids.values())} de {vistos} avisos del {captura}")
    if vacios := sum(n for i, n in ids.items() if not i):
        problemas.append(f"{vacios} avisos sin identificador")
    if repetidos := sum(n > 1 for i, n in ids.items() if i):
        problemas.append(f"{repetidos} identificadores repetidos el mismo día")

    vigentes: dict[str, dict[str, Any]] = {}
    for v in sorted(
        (v for v in versiones if v["portal"] == portal and v["fecha"] <= captura), key=lambda v: v["fecha"]
    ):
        vigentes[v["id_aviso"]] = v
    hay = [vigentes[i] for i in ids if i in vigentes]
    if sin := len([i for i in ids if i]) - len([i for i in ids if i and i in vigentes]):
        problemas.append(f"{sin} avisos sin ninguna versión")
    precio = sum(v["precio"] is not None for v in hay) / len(hay) if hay else 0.0
    superficie = sum((v["m2_construidos"] or v["m2_terreno"]) is not None for v in hay) / len(hay) if hay else 0.0
    if precio < MINIMO_PRECIO:
        problemas.append(f"solo {precio:.0%} de los avisos trae precio (mínimo {MINIMO_PRECIO:.0%})")
    if superficie < MINIMO_SUPERFICIE:
        problemas.append(f"solo {superficie:.0%} trae alguna superficie (mínimo {MINIMO_SUPERFICIE:.0%})")
    return Estado(portal, captura, vistos, dato, sum(ids.values()), precio, superficie, tuple(problemas))


def alertas(estados: dict[str, Estado], hoy: date) -> list[controles.Alerta]:
    """Lo mismo, en la forma de los demás controles."""
    return [controles.Alerta(p, hoy, "fuente", x) for p, e in estados.items() for x in e.problemas]
