"""Línea de comandos y prueba de humo, sin red."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from atlas import cli, humo
from atlas.http import ClienteEducado, PoliticaReintentos
from c21_falso import PERSONALES, C21Falso, lote

CATALOGO = Path(__file__).resolve().parents[1] / "config" / "fuentes.yaml"


def _cliente_falso(monkeypatch: pytest.MonkeyPatch, manejador: Any) -> None:
    def fabrica(**opciones: Any) -> ClienteEducado:
        return ClienteEducado(transport=httpx.MockTransport(manejador), dormir=lambda _: None, **opciones)

    monkeypatch.setattr(cli, "ClienteEducado", fabrica)


def test_capturar_imprime_conteos_y_nunca_avisos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _cliente_falso(monkeypatch, C21Falso(lote(0, 120) + lote(500, 30, operacion="renta")))
    resumen, salidas = tmp_path / "resumen.md", tmp_path / "salidas.txt"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumen))
    monkeypatch.setenv("GITHUB_OUTPUT", str(salidas))
    monkeypatch.setenv("GITHUB_SHA", "abcdef1234567")

    codigo = cli.main(["capturar", "--portal", "c21", "--salida", str(tmp_path / "datos"), "--fuentes", str(CATALOGO)])

    salida = capsys.readouterr().out
    assert codigo == 0
    assert "**ok**" in salida
    assert "0.1.0+abcdef1" in salida
    for texto in (salida, resumen.read_text(encoding="utf-8")):
        assert "inventad" not in texto.lower()
        for valor in PERSONALES.values():
            assert str(valor) not in texto
    assert salidas.read_text(encoding="utf-8") == "estado=ok\n"


def test_capturar_se_niega_con_una_fuente_que_no_se_lee(tmp_path: Path) -> None:
    catalogo = tmp_path / "fuentes.yaml"
    catalogo.write_text(
        CATALOGO.read_text(encoding="utf-8").replace("estado: activa", "estado: pendiente"),
        encoding="utf-8",
        newline="\n",
    )
    assert cli.main(["capturar", "--portal", "c21", "--salida", str(tmp_path), "--fuentes", str(catalogo)]) == 2


def test_estado_hoy_escribe_la_salida_del_paso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    salidas = tmp_path / "salidas.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(salidas))
    assert cli.main(["estado-hoy", "--portal", "c21", "--salida", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == "falta"
    assert salidas.read_text(encoding="utf-8") == "estado=falta\n"


def _humo(manejador: Any) -> tuple[list[humo.Fila], bool]:
    cliente = ClienteEducado(
        transport=httpx.MockTransport(manejador), dormir=lambda _: None, reintentos=PoliticaReintentos(max_intentos=1)
    )
    with cliente:
        return humo.correr(cliente)


def test_humo_pasa_e_informa_total_sin_cuerpo() -> None:
    falso = C21Falso(lote(0, 5255 // 10))
    filas, paso = _humo(falso)
    assert paso
    assert len(falso.pedidos) == 2
    texto = humo.markdown(filas, paso)
    assert "total declarado = 525" in texto
    assert "el runner pasa" in texto
    assert "inventad" not in texto.lower()


def test_humo_con_desafio_no_pasa_y_muestra_cabeceras() -> None:
    falso = C21Falso(lote(0, 5), desafio_desde=1)
    filas, paso = _humo(falso)
    assert not paso
    assert filas[-1].desafio
    assert filas[-1].estado_http == 403
    assert "cloudflare" in humo.markdown(filas, paso)


def test_humo_respeta_robots() -> None:
    falso = C21Falso(lote(0, 5), robots="User-agent: *\nDisallow: /v/\n")
    filas, paso = _humo(falso)
    assert not paso
    assert len(falso.pedidos) == 1
    assert "no permite" in filas[0].nota
