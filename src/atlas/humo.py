"""Prueba de humo: ¿el runner llega al portal sin desafío?

Hace dos pedidos y ninguno más: ``robots.txt`` y la página 1 del listado de venta (en C21, el JSON; en
RE/MAX, la página HTML). Informa el código HTTP, las cabeceras ``server``, ``cf-ray`` y
``content-type``, si apareció un desafío y el total declarado. Nunca muestra el cuerpo de una respuesta.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from atlas import c21, remax
from atlas.errores import Bloqueada, ErrorFuente
from atlas.http import ClienteEducado, cabeceras_visibles, es_desafio
from atlas.robots import Robots

#: Por portal: nombre, ``robots.txt``, página 1 del listado de venta y cómo se describe ese pedido.
PORTALES = {
    "c21": ("Century 21", f"{c21.BASE}/robots.txt", c21.Consulta("venta").url(1), "listado venta, página 1 (JSON)"),
    "remax": ("RE/MAX", f"{remax.BASE}/robots.txt", remax.url_listado("venta", 1), "listado venta, página 1 (HTML)"),
}


@dataclass
class Fila:
    """Un pedido de la prueba."""

    pedido: str
    estado_http: int | None = None
    cabeceras: dict[str, str] = field(default_factory=dict)
    desafio: bool = False
    nota: str = ""


def correr(cliente: ClienteEducado, portal: str = "c21") -> tuple[list[Fila], bool]:
    """Hace los dos pedidos. Devuelve las filas del informe y si el runner pasó."""
    _, url_robots, url_listado, nombre_listado = PORTALES[portal]
    filas: list[Fila] = []
    fila = Fila("robots.txt")
    filas.append(fila)
    try:
        respuesta = cliente.get(url_robots)
    except Bloqueada as exc:
        fila.estado_http, fila.cabeceras, fila.desafio, fila.nota = exc.estado_http, exc.cabeceras, True, exc.motivo
        return filas, False
    except ErrorFuente as exc:
        fila.nota = str(exc)
        return filas, False
    fila.estado_http, fila.cabeceras, fila.desafio = (
        respuesta.status_code,
        cabeceras_visibles(respuesta),
        es_desafio(respuesta),
    )
    if respuesta.status_code != 200:
        fila.nota = "no se pudo leer robots.txt: no se asume permiso"
        return filas, False
    agente = cliente.user_agent.split("/")[0]
    if not Robots.desde_texto(respuesta.text).permite(agente, url_listado):
        fila.nota = "robots.txt no permite el listado: no se pide"
        return filas, False
    fila.nota = "permite el listado"

    fila = Fila(nombre_listado)
    filas.append(fila)
    try:
        respuesta = cliente.get(url_listado)
    except Bloqueada as exc:
        fila.estado_http, fila.cabeceras, fila.desafio, fila.nota = exc.estado_http, exc.cabeceras, True, exc.motivo
        return filas, False
    except ErrorFuente as exc:
        fila.nota = str(exc)
        return filas, False
    fila.estado_http, fila.cabeceras = respuesta.status_code, cabeceras_visibles(respuesta)
    try:
        if portal == "remax":
            total = remax.interpretar(respuesta, 1).total
        else:
            leida = c21.interpretar(respuesta, 1)
            total = leida.total if leida else 0
    except ErrorFuente as exc:
        fila.nota = f"{type(exc).__name__}: {exc}"
        return filas, False
    fila.nota = f"total declarado = {total}"
    return filas, True


def markdown(filas: list[Fila], paso: bool, portal: str = "c21") -> str:
    """Informe para el resumen del job."""
    lineas = [
        f"### Prueba de humo: {PORTALES[portal][0]}",
        "",
        f"**Resultado: {'el runner pasa' if paso else 'el runner NO pasa'}**",
        "",
        "| Pedido | HTTP | server | cf-ray | content-type | Desafío | Nota |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in filas:
        c = f.cabeceras
        lineas.append(
            f"| {f.pedido} | {f.estado_http if f.estado_http is not None else '—'} | {c.get('server', '')} | "
            f"{c.get('cf-ray', '')} | {c.get('content-type', '')} | {'sí' if f.desafio else 'no'} | {f.nota} |"
        )
    return "\n".join(lineas) + "\n"
