"""robots.txt según el RFC 9309."""

from __future__ import annotations

import httpx
import pytest

from atlas.errores import Bloqueada, ErrorFuente
from atlas.robots import Robots, VerificadorRobots
from c21_falso import ROBOTS_SINTETICO
from conftest import HacerCliente

BASE = "https://portal.invalid"


def test_combina_los_dos_grupos_para_todos() -> None:
    robots = Robots.desde_texto(ROBOTS_SINTETICO)
    assert robots.permite("atlas-del-suelo", f"{BASE}/v/resultados/operacion_venta/pagina_1?json=true")
    assert robots.permite("atlas-del-suelo", f"{BASE}/propiedad/123_aviso")
    # Están en el segundo grupo «*»: la biblioteca estándar las ignoraría.
    assert not robots.permite("atlas-del-suelo", f"{BASE}/pdf/ficha.pdf")
    assert not robots.permite("atlas-del-suelo", f"{BASE}/propiedades/ft/123")
    assert not robots.permite("atlas-del-suelo", f"{BASE}/fichaTecnica?id=1")


def test_grupo_propio_reemplaza_al_general() -> None:
    robots = Robots.desde_texto(ROBOTS_SINTETICO)
    assert not robots.permite("BotDeEntrenamiento", f"{BASE}/v/resultados/")


def test_gana_la_regla_mas_larga_y_el_empate_permite() -> None:
    robots = Robots.desde_texto("User-agent: *\nDisallow: /v/\nAllow: /v/resultados/\nDisallow: /x$\nAllow: /x$\n")
    assert robots.permite("a", f"{BASE}/v/resultados/pagina_1")
    assert not robots.permite("a", f"{BASE}/v/otra")
    assert robots.permite("a", f"{BASE}/x")


def test_dolar_ancla_el_final() -> None:
    robots = Robots.desde_texto("User-agent: *\nDisallow: /*.pdf$\n")
    assert not robots.permite("a", f"{BASE}/a/b.pdf")
    assert robots.permite("a", f"{BASE}/a/b.pdf?ver=1")


def _verificador(hacer_cliente: HacerCliente, respuesta: httpx.Response) -> VerificadorRobots:
    return VerificadorRobots(hacer_cliente(lambda _: respuesta))


def test_robots_que_prohibe_bloquea(hacer_cliente: HacerCliente) -> None:
    texto = "User-agent: *\nDisallow: /\n"
    verificador = _verificador(hacer_cliente, httpx.Response(200, text=texto, headers={"content-type": "text/plain"}))
    with pytest.raises(Bloqueada, match="robots"):
        verificador.exigir(f"{BASE}/v/resultados/")


def test_sin_poder_leer_robots_no_se_asume_permiso(hacer_cliente: HacerCliente) -> None:
    verificador = _verificador(hacer_cliente, httpx.Response(500))
    with pytest.raises(ErrorFuente):
        verificador.exigir(f"{BASE}/v/resultados/")


def test_robots_que_no_es_texto_no_da_permiso(hacer_cliente: HacerCliente) -> None:
    verificador = _verificador(
        hacer_cliente, httpx.Response(200, text="<html>portada</html>", headers={"content-type": "text/html"})
    )
    with pytest.raises(ErrorFuente, match="no se asume permiso"):
        verificador.exigir(f"{BASE}/v/resultados/")


def test_sin_robots_404_no_hay_restricciones(hacer_cliente: HacerCliente) -> None:
    verificador = _verificador(hacer_cliente, httpx.Response(404))
    verificador.exigir(f"{BASE}/v/resultados/")


def test_robots_se_pide_una_sola_vez_por_host(hacer_cliente: HacerCliente) -> None:
    pedidos: list[str] = []

    def manejador(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido.url.path)
        return httpx.Response(200, text="User-agent: *\nAllow: /\n", headers={"content-type": "text/plain"})

    verificador = VerificadorRobots(hacer_cliente(manejador))
    for _ in range(3):
        verificador.exigir(f"{BASE}/v/resultados/")
    assert pedidos == ["/robots.txt"]
