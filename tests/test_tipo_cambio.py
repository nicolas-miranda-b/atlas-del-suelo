"""Tipo de cambio del BCB: lectura de la página, guardado por año y comando, sin red."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest

from atlas import cli, tipo_cambio
from atlas.errores import Bloqueada, FormaCambiada
from bcb_falso import CRUZA_REGIMEN, ROBOTS_BCB, pagina
from conftest import HacerCliente


def test_lee_las_dos_tablas_y_el_cambio_de_regimen() -> None:
    cotizaciones = tipo_cambio.interpretar(CRUZA_REGIMEN)

    assert [c.fecha for c in cotizaciones] == [date(2026, 6, d) for d in (25, 26, 27, 28, 29)]
    antes, despues = cotizaciones[1], cotizaciones[2]
    assert (antes.compra, antes.venta, antes.oficial) == (6.81, 6.91, None)
    assert (antes.regimen, antes.bob_por_usd) == ("compra_venta", 6.91)
    assert (despues.compra, despues.venta, despues.oficial) == (None, None, 9.5)
    assert (despues.regimen, despues.bob_por_usd) == ("oficial_unico", 9.5)


def test_pagina_sin_cotizaciones_es_forma_cambiada() -> None:
    with pytest.raises(FormaCambiada):
        tipo_cambio.interpretar("<html><body><table><tr><td>nada</td></tr></table></body></html>")


def test_mes_desconocido_es_forma_cambiada() -> None:
    html = pagina([], [(date(2026, 7, 1), 9.6)]).replace("Julio", "Juliember")
    with pytest.raises(FormaCambiada, match="mes"):
        tipo_cambio.interpretar(html)


def test_url_del_periodo() -> None:
    url = tipo_cambio.url_periodo(date(2025, 12, 1), date(2026, 12, 3))
    assert url == f"{tipo_cambio.URL_PERIODOS}?sdd=1&smm=12&saa=2025&edd=3&emm=12&eaa=2026&qlist=1"


def test_guardar_por_anio_conserva_y_actualiza(tmp_path: Path) -> None:
    primera = tipo_cambio.interpretar(pagina([(date(2025, 12, 31), 6.81, 6.91), (date(2026, 1, 5), 6.81, 6.91)], []))
    assert tipo_cambio.guardar(tmp_path, primera, "prueba") == {2025: 1, 2026: 1}

    segunda = tipo_cambio.interpretar(pagina([(date(2026, 1, 5), 6.82, 6.92)], [(date(2026, 7, 1), 9.6)]))
    assert tipo_cambio.guardar(tmp_path, segunda, "prueba") == {2026: 2}

    filas = tipo_cambio.leer_anio(tmp_path, 2026)
    assert [(f["fecha"], f["bob_por_usd"]) for f in filas] == [(date(2026, 1, 5), 6.92), (date(2026, 7, 1), 9.6)]
    assert tipo_cambio.ruta_anio(tmp_path, 2025).is_file()


def test_descargar_respeta_robots_y_hace_un_solo_pedido(hacer_cliente: HacerCliente) -> None:
    pedidos: list[str] = []

    def bcb(pedido: httpx.Request) -> httpx.Response:
        pedidos.append(pedido.url.path)
        if pedido.url.path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS_BCB, headers={"content-type": "text/plain; charset=UTF-8"})
        return httpx.Response(200, text=CRUZA_REGIMEN, headers={"content-type": "text/html; charset=UTF-8"})

    with hacer_cliente(bcb) as cliente:
        fuente, cotizaciones = tipo_cambio.descargar(cliente, date(2026, 6, 25), date(2026, 6, 29))

    assert pedidos == ["/robots.txt", "/librerias/indicadores/dolar/periodos.php"]
    assert fuente.startswith(tipo_cambio.URL_PERIODOS)
    assert len(cotizaciones) == 5


def test_descargar_se_detiene_si_robots_prohibe(hacer_cliente: HacerCliente) -> None:
    def bcb(pedido: httpx.Request) -> httpx.Response:
        if pedido.url.path == "/robots.txt":
            return httpx.Response(
                200, text="User-agent: *\nDisallow: /librerias/\n", headers={"content-type": "text/plain"}
            )
        raise AssertionError("no debía pedir la página")

    with hacer_cliente(bcb) as cliente, pytest.raises(Bloqueada):
        tipo_cambio.descargar(cliente, date(2026, 6, 25), date(2026, 6, 29))


def test_cli_lee_una_pagina_guardada(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    html = tmp_path / "bcb.html"
    html.write_text(CRUZA_REGIMEN, encoding="utf-8")

    codigo = cli.main(
        [
            "tipo-cambio",
            "--datos",
            str(tmp_path / "datos"),
            "--html",
            str(html),
            "--desde",
            "2026-06-26",
            "--hasta",
            "2026-06-28",
        ]
    )

    assert codigo == 0
    assert "Leídos 3 días: del 2026-06-26 al 2026-06-28" in capsys.readouterr().out
    filas = tipo_cambio.leer_anio(tmp_path / "datos", 2026)
    assert [f["regimen"] for f in filas] == ["compra_venta", "oficial_unico", "oficial_unico"]
    assert {f["fuente"] for f in filas} == {"archivo:bcb.html"}
