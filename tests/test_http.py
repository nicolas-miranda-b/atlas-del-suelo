"""Cliente educado: pausa, reintentos, Retry-After y parada ante un desafío."""

from __future__ import annotations

import httpx
import pytest

from atlas.errores import Bloqueada, ErrorFuente
from conftest import HacerCliente, Reloj

URL = "https://portal.invalid/v/resultados/operacion_venta/pagina_1?json=true"


def test_pausa_minima_entre_pedidos_al_mismo_host(hacer_cliente: HacerCliente, reloj: Reloj) -> None:
    with hacer_cliente(lambda _: httpx.Response(200, json={}), min_intervalo=3.0) as cliente:
        for _ in range(3):
            cliente.get(URL)
    assert reloj.siestas == [3.0, 3.0]
    assert cliente.pedidos == 3


def test_desafio_de_cloudflare_por_cabecera_detiene(hacer_cliente: HacerCliente) -> None:
    def manejador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="<html></html>", headers={"cf-mitigated": "challenge", "server": "cloudflare", "cf-ray": "x-1"}
        )

    with hacer_cliente(manejador) as cliente, pytest.raises(Bloqueada) as error:
        cliente.get(URL)
    assert error.value.cabeceras["server"] == "cloudflare"
    assert cliente.pedidos == 1  # no se reintenta


def test_desafio_por_marca_en_el_html_detiene(hacer_cliente: HacerCliente) -> None:
    cuerpo = "<html><title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x'></script></html>"

    def manejador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text=cuerpo, headers={"content-type": "text/html"})

    with hacer_cliente(manejador) as cliente, pytest.raises(Bloqueada):
        cliente.get(URL)
    assert cliente.pedidos == 1


def test_403_detiene_sin_reintentar(hacer_cliente: HacerCliente) -> None:
    with hacer_cliente(lambda _: httpx.Response(403, text="prohibido")) as cliente, pytest.raises(Bloqueada):
        cliente.get(URL)
    assert cliente.pedidos == 1


def test_429_respeta_retry_after_y_sigue(hacer_cliente: HacerCliente, reloj: Reloj) -> None:
    respuestas = iter([httpx.Response(429, headers={"Retry-After": "20"}), httpx.Response(200, json={"ok": True})])
    with hacer_cliente(lambda _: next(respuestas)) as cliente:
        respuesta = cliente.get(URL)
    assert respuesta.status_code == 200
    assert cliente.pedidos == 2
    assert max(reloj.siestas) >= 20


def test_retry_after_mas_largo_que_el_tope_abandona_sin_esperar_menos(
    hacer_cliente: HacerCliente, reloj: Reloj
) -> None:
    manejador = lambda _: httpx.Response(429, headers={"Retry-After": "3600"})  # noqa: E731
    with hacer_cliente(manejador) as cliente, pytest.raises(ErrorFuente, match="pide esperar"):
        cliente.get(URL)
    assert reloj.siestas == []


def test_5xx_agota_los_intentos(hacer_cliente: HacerCliente) -> None:
    with hacer_cliente(lambda _: httpx.Response(502)) as cliente, pytest.raises(ErrorFuente, match="3 intentos"):
        cliente.get(URL)
    assert cliente.pedidos == 3


def test_404_se_devuelve_al_lector(hacer_cliente: HacerCliente) -> None:
    with hacer_cliente(lambda _: httpx.Response(404, text="no")) as cliente:
        assert cliente.get(URL).status_code == 404


def test_user_agent_dice_que_es_y_no_nombra_personas(hacer_cliente: HacerCliente) -> None:
    vistos: list[str] = []

    def manejador(pedido: httpx.Request) -> httpx.Response:
        vistos.append(pedido.headers["user-agent"])
        return httpx.Response(200)

    with hacer_cliente(manejador) as cliente:
        cliente.get(URL)
    assert vistos[0].startswith("atlas-del-suelo/")
    assert "lector de avisos publicos" in vistos[0]
    assert "@" not in vistos[0]
