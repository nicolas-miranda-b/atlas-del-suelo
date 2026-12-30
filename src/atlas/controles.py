"""Controles de la captura contra los días anteriores: volumen, contenido y frescura.

La captura ya comprueba que lo leído coincida con el total que declara el portal. Eso no alcanza: si el
portal declara la mitad, o manda los avisos sin precio, la corrida queda «completa». Acá se compara cada
día con la mediana de los siete anteriores completos del mismo portal:

* **volumen**: cuántos avisos, en total y por operación;
* **contenido**: qué parte trae precio, superficie, zona y celda, qué parte está en dólares y la mediana
  del precio de venta en dólares;
* **movimiento**: dos días seguidos sin un solo aviso nuevo ni cambiado son una página congelada (uno
  solo pasa los fines de semana), y uno con una cuarta parte cambiada es un cambio de forma, no del
  mercado;
* **frescura**: el último día completo;
* **integridad**: avisos vistos que no tienen ninguna versión, o un día completo sin un solo aviso. Es una falla de lo
  guardado, no del portal. Ese día se dice cuál es y no entra en lo normal.

Los umbrales se probaron con los datos reales del 3 al 27 de diciembre de 2026 (docs/metodo.md §7). Un
control que falla no borra nada ni frena lo guardado: pone la corrida en rojo para que alguien mire. Solo
se imprimen conteos.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import pyarrow.compute as pc
import pyarrow.dataset as ds

#: Días anteriores que entran en la comparación, y cuántos hacen falta para opinar.
VENTANA, MINIMO_DIAS = 7, 4
#: Cuánto puede moverse el total de avisos de un portal, y el de una operación (con al menos tantos avisos).
VOLUMEN, OPERACION, OPERACION_MINIMO = 0.10, 0.25, 40
#: Puntos que puede moverse la parte de avisos con cada campo, y cuánto la mediana de precio.
CONTENIDO, PRECIO = 0.05, 0.10
#: Parte de los avisos que puede cambiar en un día.
CAMBIADOS = 0.25
#: Días sin una corrida completa.
FRESCURA = 1
#: Avisos vistos sin versión que se aceptan en un día. Normalizar escribe las dos cosas: uno solo ya es falla.
SIN_VERSION = 0

CAMPOS = ("precio", "m2_construidos", "zona", "h3_9")


@dataclass
class Dia:
    """Lo que se mide de un portal en un día."""

    avisos: int = 0
    por_operacion: dict[str, int] = field(default_factory=dict)
    con: dict[str, float] = field(default_factory=dict)
    en_dolares: float = 0.0
    precio_venta: float | None = None
    cambiados: int = 0
    nuevos: int = 0
    #: Avisos vistos que no se pudieron unir con ninguna versión. No están en ``avisos``.
    sin_version: int = 0

    @property
    def sirve(self) -> bool:
        """Si puede contar como un día normal."""
        return self.avisos > 0 and self.sin_version <= SIN_VERSION


@dataclass(frozen=True)
class Alerta:
    """Un control que falló."""

    portal: str
    fecha: date
    control: str
    detalle: str


def _tabla(ruta: Path, columnas: list[str], desde: date | None = None) -> list[dict[str, Any]]:
    if not ruta.is_dir():
        return []
    archivos = sorted(ruta.rglob("*.parquet"))
    if not archivos:
        return []
    datos = ds.dataset(archivos, format="parquet", partitioning=None)
    filtro = pc.field("fecha") >= desde if desde else None
    filas: list[dict[str, Any]] = datos.to_table(columns=columnas, filter=filtro).to_pylist()
    return filas


def dias_completos(datos: Path) -> dict[str, set[date]]:
    """Los días con al menos una corrida completa, por portal."""
    r: dict[str, set[date]] = defaultdict(set)
    for c in _tabla(datos / "corridas", ["portal", "fecha", "completa"]):
        r[c["portal"]]  # un portal que nunca completó también figura
        if c["completa"]:
            r[c["portal"]].add(c["fecha"])
    return dict(r)


def _desde(hoy: date) -> date:
    return hoy - timedelta(days=3 * VENTANA)


def medir(datos: Path, hoy: date) -> dict[str, dict[date, Dia]]:
    """Una medición por portal y día, de los últimos días que hacen falta."""
    desde = _desde(hoy)
    versiones: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for v in _tabla(datos / "versiones", ["portal", "id_aviso", "fecha", "operacion", "moneda", *CAMPOS]):
        versiones[v["portal"], v["id_aviso"]].append(v)
    for vs in versiones.values():
        vs.sort(key=lambda v: v["fecha"])
    vistos: dict[tuple[str, date], set[str]] = defaultdict(set)
    for a in _tabla(datos / "avistamientos", ["portal", "id_aviso", "fecha"], desde):
        vistos[a["portal"], a["fecha"]].add(a["id_aviso"])
    r: dict[str, dict[date, Dia]] = defaultdict(dict)
    for (portal, fecha), ids in vistos.items():
        # La versión vigente ese día: la última que no es posterior.
        filas = []
        for ident in ids:
            hasta = [v for v in versiones[portal, ident] if v["fecha"] <= fecha]
            if hasta:
                filas.append((hasta[-1], len(hasta)))
        r[portal][fecha] = _dia(filas, fecha)
        r[portal][fecha].sin_version = len(ids) - len(filas)
    return dict(r)


def _dia(filas: list[tuple[dict[str, Any], int]], fecha: date) -> Dia:
    n = len(filas)
    d = Dia(avisos=n)
    if not n:
        return d
    operaciones: dict[str, int] = defaultdict(int)
    for v, _ in filas:
        operaciones[v["operacion"] or "sin operación"] += 1
    d.por_operacion = dict(operaciones)
    d.con = {c: sum(v[c] is not None for v, _ in filas) / n for c in CAMPOS}
    d.en_dolares = sum(v["moneda"] == "USD" for v, _ in filas) / n
    precios = [v["precio"] for v, _ in filas if v["operacion"] == "venta" and v["moneda"] == "USD" and v["precio"]]
    d.precio_venta = median(precios) if precios else None
    d.cambiados = sum(v["fecha"] == fecha for v, _ in filas)
    d.nuevos = sum(v["fecha"] == fecha and cuantas == 1 for v, cuantas in filas)
    return d


def comparar(portal: str, fecha: date, hoy: Dia, antes: list[Dia]) -> list[Alerta]:
    """Los controles de un día contra los anteriores. Con poca historia no se opina."""
    if len(antes) < MINIMO_DIAS:
        return []
    fallas: list[tuple[str, str]] = []

    base = median(d.avisos for d in antes)
    if abs(hoy.avisos - base) > VOLUMEN * base:
        fallas.append(("volumen", f"{hoy.avisos} avisos; lo normal es {base:.0f}"))
    for op in sorted({o for d in [hoy, *antes] for o in d.por_operacion}):
        base = median(d.por_operacion.get(op, 0) for d in antes)
        n = hoy.por_operacion.get(op, 0)
        if max(n, base) >= OPERACION_MINIMO and abs(n - base) > OPERACION * max(base, OPERACION_MINIMO):
            fallas.append(("operación", f"{n} de {op}; lo normal es {base:.0f}"))
    partes = {f"con {c}": (hoy.con.get(c, 0.0), median(d.con.get(c, 0.0) for d in antes)) for c in CAMPOS}
    partes["en dólares"] = (hoy.en_dolares, median(d.en_dolares for d in antes))
    for que, (parte, base) in partes.items():
        if abs(parte - base) > CONTENIDO:
            fallas.append(("contenido", f"{parte:.0%} {que}; lo normal es {base:.0%}"))
    normales = [d.precio_venta for d in antes if d.precio_venta]
    if normales and (hoy.precio_venta is None or abs(hoy.precio_venta / median(normales) - 1) > PRECIO):
        ahora = f"{hoy.precio_venta:.0f}" if hoy.precio_venta else "sin dato"
        fallas.append(("precio", f"mediana de venta en USD {ahora}; lo normal es {median(normales):.0f}"))
    if hoy.cambiados == 0 and antes[-1].cambiados == 0:
        fallas.append(("congelado", "dos días sin ningún aviso nuevo ni cambiado"))
    elif hoy.cambiados > CAMBIADOS * hoy.avisos:
        fallas.append(("forma", f"cambiaron {hoy.cambiados} de {hoy.avisos} avisos en un día"))
    return [Alerta(portal, fecha, control, detalle) for control, detalle in fallas]


def integridad(portal: str, dia: date, d: Dia | None) -> list[Alerta]:
    """Lo guardado de un día completo tiene que poder leerse: avisos, y una versión para cada uno."""
    if d is None or not d.avisos + d.sin_version:
        return [Alerta(portal, dia, "integridad", "la corrida figura completa y no hay ningún aviso guardado")]
    if d.sin_version > SIN_VERSION:
        total = d.avisos + d.sin_version
        return [Alerta(portal, dia, "integridad", f"{d.sin_version} de {total} avisos vistos no tienen versión")]
    return []


def _un_portal(portal: str, dia: date, dias: set[date], por_dia: dict[date, Dia], desde: date) -> list[Alerta]:
    """Los controles de un portal. Un día roto se avisa y no cuenta como normal, ni hoy ni en los días que siguen."""
    antes = [d for d in sorted(dias) if desde <= d < dia]
    alertas = [a for d in [*antes[-VENTANA:], dia] for a in integridad(portal, d, por_dia.get(d))]
    sirven = [por_dia[d] for d in antes if d in por_dia and por_dia[d].sirve][-VENTANA:]
    if len(sirven) < MINIMO_DIAS <= len(antes):
        detalle = f"solo {len(sirven)} de {len(antes)} días anteriores sirven: no se pudo comparar"
        alertas.append(Alerta(portal, dia, "integridad", detalle))
    return alertas + comparar(portal, dia, por_dia.get(dia, Dia()), sirven)


def revisar(datos: Path, hoy: date, fecha: date | None = None) -> list[Alerta]:
    """Los controles del último día completo de cada portal (o de ``fecha``) y la frescura a ``hoy``."""
    alertas: list[Alerta] = []
    completos = dias_completos(datos)
    if not completos:
        return [Alerta("todos", hoy, "frescura", "no hay ninguna corrida")]
    medidos = medir(datos, fecha or hoy)
    for portal, dias in sorted(completos.items()):
        ultimo = max(dias, default=None)
        if ultimo is None or (hoy - ultimo).days > FRESCURA:
            alertas.append(Alerta(portal, hoy, "frescura", f"última corrida completa: {ultimo or 'ninguna'}"))
        dia = fecha or ultimo
        if dia is None or dia not in dias:
            continue
        try:
            alertas += _un_portal(portal, dia, dias, medidos.get(portal, {}), _desde(fecha or hoy))
        except Exception as error:  # un portal que no se puede revisar no deja sin control a los demás
            alertas.append(Alerta(portal, dia, "interno", f"el control se cortó ({type(error).__name__})"))
    return alertas


def resumen_markdown(alertas: list[Alerta]) -> str:
    """Una línea por control que falló."""
    if not alertas:
        return "### Controles de la captura\n\n- sin novedades: volumen, contenido, integridad y frescura en lo normal"
    filas = [f"- **{a.control}** · {a.portal} · {a.fecha}: {a.detalle}" for a in alertas]
    return "\n".join(["### Controles de la captura", "", *filas])
