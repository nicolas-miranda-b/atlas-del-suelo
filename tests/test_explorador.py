"""Explorador local: consultas sobre una base sintética y las tres páginas con AppTest."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from streamlit.testing.v1 import AppTest

from atlas import explorador
from atlas.derivar import derivar
from atlas.explorador import Filtros
from datos_falsos import Escenario

APP = Path(__file__).resolve().parents[1] / "app" / "Inicio.py"
DIA = date(2026, 12, 1)


def _base(tmp_path: Path, *, publico: bool = False) -> Path:
    """Dos corredores inventados: «alfa» con 8 avisos y «beta» con 3, más un proyecto."""
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", lado_m=2000, etiqueta="ZonaA")
    avisos: list[dict[str, Any]] = [
        {"id": i, "precio": 70_000.0 + 1000 * i, "dormitorios": 1 + i % 2, "norte_m": 30.0 * i} for i in range(6)
    ]
    avisos += [
        {"id": 10, "encabezado": "Preventa Edificio Lunaria", "norte_m": 300.0, "dormitorios": 0},
        {"id": 11, "encabezado": "Monoambiente en Edificio Lunaria", "norte_m": 310.0, "id_oficina": "2"},
    ]
    avisos += [
        {"id": 20 + i, "zona": "ZonaB", "municipio": "ZonaB", "este_m": 9000.0 + 40 * i, "calidad_geo": "ok"}
        for i in range(3)
    ]
    escenario.dia(DIA, avisos)
    salida = tmp_path / ("publica.duckdb" if publico else "datos.duckdb")
    derivar(escenario.datos, escenario.privado, salida, config=escenario.config, cache=None, publico=publico)
    return salida


def test_ruta_base_por_argumento_o_variable() -> None:
    assert explorador.ruta_base(["--duckdb", "a.duckdb"], {"ATLAS_DUCKDB": "b.duckdb"}) == Path("a.duckdb")
    assert explorador.ruta_base([], {"ATLAS_DUCKDB": "b.duckdb"}) == Path("b.duckdb")
    assert explorador.ruta_base(["--otro", "x"], {}) is None


def test_vigencia_avisa_pasadas_las_48_horas() -> None:
    meta = {"fecha_datos": "2026-12-01"}
    inicio = datetime(2026, 12, 1, 4, tzinfo=UTC)  # medianoche en Bolivia
    assert not explorador.vigencia(meta, inicio + timedelta(hours=47)).vencida
    assert explorador.vigencia(meta, inicio + timedelta(hours=49)).vencida
    assert explorador.vigencia({}, inicio).vencida


def test_tramos_de_hexagonos() -> None:
    assert explorador.tramos_texto() == ["1", "2 a 3", "4 a 6", "7 a 10", "11 o más"]
    assert [explorador.tramo(n) for n in (1, 2, 3, 4, 10, 11)] == [0, 1, 1, 2, 3, 4]


def test_donde_arma_filtros_con_parametros() -> None:
    sql, parametros = explorador.donde(
        Filtros(operacion="venta", dormitorios=("mono", "sin_dato"), etapas=("preventa",), m2=(30.0, 80.0))
    )
    assert "coalesce(categoria_dormitorios, 'sin_dato') in (?, ?)" in sql
    assert parametros == ["venta", "mono", "sin_dato", "preventa", 30.0, 80.0]
    assert explorador.donde(Filtros(operacion=None, solo_activos=False)) == ("true", [])


def test_consultas_sobre_la_base(tmp_path: Path) -> None:
    ruta = _base(tmp_path)
    with explorador.conectar(ruta) as con:
        assert explorador.es_local(con)
        assert explorador.leer_meta(con)["fecha_datos"] == "2026-12-01"
        assert explorador.opciones(con)["corredor"] == ["alfa"]

        mono = explorador.avisos(con, Filtros(dormitorios=("mono",)), con_privadas=True)
        assert sorted(a["id_aviso"] for a in mono) == ["10", "11"]

        celdas = explorador.hexagonos(con, Filtros())
        assert sum(c["n"] for c in celdas) == 11
        assert all(c["usd_m2_mediana"] is None for c in celdas if c["n_precio"] < 5)
        assert all(len(c["contorno"]) == 6 for c in celdas)

        proyectos = explorador.proyectos(con, minimo_avisos=2)
        assert [p["nombre"] for p in proyectos] == ["Lunaria"]
        unidades = explorador.avisos_de_proyecto(con, proyectos[0]["id_proyecto"], con_privadas=True)
        assert {u["id_aviso"] for u in unidades} == {"10", "11"}
        assert all(u["url"].startswith("https://ejemplo.invalid/") for u in unidades)


def test_comparar_oculta_con_menos_de_cinco(tmp_path: Path) -> None:
    ruta = _base(tmp_path)
    with explorador.conectar(ruta) as con:
        alfa, beta = explorador.comparar(con, Filtros(tipos=("departamento",)), ["alfa", "zona-inexistente"])
    assert (alfa.n, alfa.oculto) == (8, False)
    assert alfa.usd_m2_p10 is not None
    assert alfa.usd_m2_mediana is not None
    assert alfa.usd_m2_p10 <= alfa.usd_m2_mediana
    assert (beta.n, beta.oculto, beta.usd_m2_mediana) == (0, True, None)
    filas = explorador.mezcla([alfa, beta], "dormitorios", explorador.DORMITORIOS_CORTOS)
    assert filas[0] == {"categoria": "Mono", "alfa": 0.25, "zona-inexistente": None}


def test_base_publica_sin_coordenada_exacta(tmp_path: Path) -> None:
    ruta = _base(tmp_path, publico=True)
    with explorador.conectar(ruta) as con:
        assert not explorador.es_local(con)
        proyecto = explorador.proyectos(con, minimo_avisos=2)[0]
        # Sin coordenada exacta, el proyecto se ubica en el centro de su celda H3.
        assert (proyecto["lat"], proyecto["lon"]) == explorador.centro_de_celda(proyecto["h3_9"])
        assert "nombres_oficinas" not in proyecto
        with pytest.raises(duckdb.BinderException):
            explorador.avisos(con, Filtros(), con_privadas=True)


# ---- Páginas -------------------------------------------------------------------------- #


def _app(ruta: Path | None, monkeypatch: pytest.MonkeyPatch, pagina: str | None = None) -> AppTest:
    if ruta is None:
        monkeypatch.delenv(explorador.VARIABLE_ENTORNO, raising=False)
    else:
        monkeypatch.setenv(explorador.VARIABLE_ENTORNO, str(ruta))
    app = AppTest.from_file(str(APP), default_timeout=60).run()
    if pagina is not None:
        app.switch_page(f"app_pages/{pagina}.py").run()
    return app


@pytest.mark.parametrize("pagina", [None, "proyectos", "corredores"])
@pytest.mark.parametrize("publico", [False, True])
def test_las_paginas_abren_sin_errores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pagina: str | None, publico: bool
) -> None:
    app = _app(_base(tmp_path, publico=publico), monkeypatch, pagina)
    assert not app.exception
    assert app.info[0].proto.title == "Precio pedido, no de cierre."
    # Los datos sintéticos son del 1-dic-2026: ya pasaron más de 48 horas.
    assert any("48 horas" in w.proto.title for w in app.warning)


def test_sin_base_explica_como_abrir(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(None, monkeypatch)
    assert not app.exception
    assert "--duckdb" in app.error[0].value
