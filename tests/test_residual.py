"""Precio máximo con ``factibilidad-inmobiliaria`` (paridad), sensibilidad y precios del corredor."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from atlas import lote, normativa, residual
from atlas.lote import Lote, Unidades

pytest.importorskip("inmobiliario")
pytest.importorskip("obra")

from inmobiliario.config import TIPOLOGIAS, Parametros
from inmobiliario.flujos import precio_maximo_terreno

RAIZ = Path(__file__).resolve().parents[1]
ZONAS = normativa.cargar(RAIZ / "config" / "normativa")
F1 = ZONAS["f1-segundo-anillo"]


def _capacidad_como_factibilidad() -> lote.Capacidad:
    """Una capacidad con la mezcla de ``factibilidad-inmobiliaria`` (60 departamentos, 4.770 m² vendibles)."""
    base = lote.capacidad(Lote(1600, 40), F1)
    unidades = tuple(Unidades(i + 1, t.m2, t.unidades) for i, t in enumerate(TIPOLOGIAS))
    vendibles = sum(t.unidades * t.m2 for t in TIPOLOGIAS)
    return replace(base, unidades=unidades, m2_vendibles_usados=vendibles, m2_construidos=round(vendibles / 0.70))


def test_paridad_con_el_caso_de_factibilidad_inmobiliaria() -> None:
    """Con las mismas entradas, los Parametros y el precio máximo son los de ``factibilidad-inmobiliaria``."""
    cap = _capacidad_como_factibilidad()
    precios = {i + 1: t.precio_m2 for i, t in enumerate(TIPOLOGIAS)}
    sup = residual.SupuestosResidual(costo_obra_m2=480.0, absorcion=2.0, meses_obra=24, tasa_exigida=0.20)
    params = residual.parametros(cap, precios, sup, precio_terreno=650_000.0)
    referencia = Parametros()
    assert replace(params, precio_m2=referencia.precio_m2) == referencia
    assert params.precio_m2 == pytest.approx(referencia.precio_m2, rel=1e-12)
    nuestro = residual.precio_maximo(params)
    suyo = precio_maximo_terreno(referencia)
    assert nuestro.precio == pytest.approx(suyo.precio, abs=1e-6)
    assert nuestro.metodo == suyo.metodo
    # El precio pedido de partida no cambia la respuesta.
    assert residual.precio_maximo(replace(params, precio_terreno=0.0)).precio == pytest.approx(suyo.precio, abs=0.01)


def test_paridad_de_un_lote_del_atlas() -> None:
    """El adaptador solo traduce: lo mismo que llamar a factibilidad con los números del lote a mano."""
    precios = {d: residual.PrecioTipologia(d, 1500.0 + 50 * d, 10, "manual") for d in (1, 2, 3)}
    ev = residual.evaluar(Lote(600, 20), F1, lote.Configuracion("mixta"), precios)
    cap = ev.capacidad
    precio_m2 = sum(u.n * u.m2 * (1500.0 + 50 * u.dormitorios) for u in cap.unidades) / cap.m2_vendibles_usados
    a_mano = Parametros(
        precio_terreno=0.0,
        superficie_lote_m2=600.0,
        unidades=cap.unidades_total,
        m2_vendibles=cap.m2_vendibles_usados,
        m2_construidos=cap.m2_construidos,
        precio_m2=precio_m2,
        costo_obra_m2=480.0,
        absorcion=cap.unidades_total * 2 / 60,
        meses_obra=24,
        tasa_exigida=0.20,
    )
    assert ev.parametros == a_mano
    assert ev.precio_maximo is not None
    assert ev.precio_maximo.precio == pytest.approx(precio_maximo_terreno(a_mano).precio, abs=1e-6)


def test_sensibilidad_va_en_el_sentido_esperado() -> None:
    precios = {d: residual.PrecioTipologia(d, 1650.0, 10, "manual") for d in (1, 2, 3)}
    ev = residual.evaluar(Lote(900, 25, 36, True), F1, lote.Configuracion("mixta"), precios)
    assert ev.precio_maximo is not None
    por_clave = {s.escenario.clave: s.precio_maximo for s in ev.sensibilidad}
    base = ev.precio_maximo.precio
    assert por_clave["costo_20"] < por_clave["costo_10"] < base
    assert por_clave["precio_15"] < por_clave["precio_10"] < base
    assert por_clave["atraso_6"] < por_clave["atraso_3"] < base
    assert [s.escenario.clave for s in ev.sensibilidad] == [e.clave for e in residual.ESCENARIOS]


def test_aplicar_un_escenario_mueve_costo_precio_y_plazo() -> None:
    p = Parametros()
    atraso = next(e for e in residual.ESCENARIOS if e.clave == "atraso_3")
    movido = residual.aplicar(p, atraso, 0.01)
    assert movido.costo_obra_m2 == pytest.approx(480.0 * 1.03)
    assert (movido.meses_obra, movido.precio_m2) == (27, p.precio_m2)
    precio = next(e for e in residual.ESCENARIOS if e.clave == "precio_15")
    assert residual.aplicar(p, precio, 0.01).precio_m2 == pytest.approx(p.precio_m2 * 0.85)


def test_sobrecosto_del_atraso_sale_de_control_obra() -> None:
    from obra.config import SupuestosCosto
    from obra.red import obra

    atraso = residual.sobrecosto_atraso()
    esperado = SupuestosCosto().gastos_generales_bs_sem * 52 / 12 / obra().presupuesto_total
    assert atraso.fraccion_mes == pytest.approx(esperado)
    assert 0 < atraso.fraccion_mes < 0.05
    assert residual.COMMIT_CONTROL_OBRA[:7] in atraso.fuente


def test_el_extra_esta_fijado_a_los_commits_del_modulo() -> None:
    texto = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert f"factibilidad-inmobiliaria.git@{residual.COMMIT_FACTIBILIDAD}" in texto
    assert f"control-obra.git@{residual.COMMIT_CONTROL_OBRA}" in texto


def test_precios_del_corredor_por_tipologia_con_respaldo() -> None:
    unidades = [{"c": "alfa", "d": 1, "um2": 1000 + i} for i in range(5)]
    unidades += [{"c": "alfa", "d": 2, "um2": 2000}, {"c": "beta", "d": 2, "um2": 9999}]
    unidades += [{"c": "alfa", "d": 5, "um2": 3000}, {"c": "alfa", "d": None, "um2": 1500}]
    unidades += [{"c": "alfa", "d": 3, "um2": None}]
    precios = residual.precios_del_corredor(unidades, "alfa", [1, 2, 4])
    assert precios[1] == residual.PrecioTipologia(1, 1002.0, 5, "tipologia")
    # Menos de 5 con 2 dormitorios: la mediana del corredor entero (8 con USD/m²).
    assert precios[2].fuente == "corredor"
    assert precios[2].n == 8
    assert precios[2].usd_m2 == pytest.approx(1003.5)
    # 4 y más dormitorios van juntos.
    assert precios[4].fuente == "corredor"
    assert residual.precios_del_corredor(unidades, "beta", [2])[2].fuente == "sin_dato"


def test_sin_precio_no_hay_precio_maximo() -> None:
    precios = {d: residual.PrecioTipologia(d, None, 0, "sin_dato") for d in (1, 2, 3)}
    ev = residual.evaluar(Lote(600, 20), F1, lote.Configuracion("mixta"), precios)
    assert ev.precio_maximo is None
    assert ev.parametros is None
    assert not ev.sensibilidad
    assert ev.capacidad.unidades_total > 0


def test_supuestos_de_factibilidad_listan_el_resto_con_su_rotulo() -> None:
    claves = {c for c, *_ in residual.supuestos_de_factibilidad()}
    assert {"descuento_preventa", "credito_pct", "tasa_credito", "it", "iue"} <= claves
    assert not claves & {"precio_m2", "costo_obra_m2", "unidades", "absorcion"}
