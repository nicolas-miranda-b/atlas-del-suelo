"""Dos portales en las derivadas: duplicados entre portales, avisos no disponibles y retiro por portal."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from atlas import duplicados
from atlas.derivar import derivar, no_disponible
from datos_falsos import METRO, Escenario

D = [date(2026, 12, 1) + timedelta(days=i) for i in range(8)]
LAT, LON = -10.0, -60.0


def _consulta(base: Path, sql: str) -> list[dict[str, Any]]:
    with duckdb.connect(str(base), read_only=True) as con:
        cursor = con.execute(sql)
        nombres = [d[0] for d in cursor.description or []]
        return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


def _derivar(escenario: Escenario, salida: Path) -> Any:
    return derivar(escenario.datos, escenario.privado, salida, config=escenario.config, cache=None)


def _fila(portal: str, id_aviso: str, norte_m: float = 0.0, **cambios: Any) -> dict[str, Any]:
    return {
        "portal": portal,
        "id_aviso": id_aviso,
        "lat": LAT + norte_m * METRO,
        "lon": LON,
        "operacion": "venta",
        "tipo": "departamento",
        "dormitorios": 2,
        "precio_usd": 100_000.0,
        "m2_base": 80.0,
        "primera_vez": D[0],
        "ultima_vez": D[2],
    } | cambios


# ---- La regla, sin derivadas ----------------------------------------------------------- #


def test_un_par_duplicado_y_un_vecino_distinto() -> None:
    filas = [
        _fila("c21", "1"),
        _fila("remax", "9", norte_m=10.0, m2_base=81.0, precio_usd=102_000.0),  # la misma unidad
        _fila("remax", "8", norte_m=12.0, m2_base=90.0),  # vecina del mismo edificio, otro tamaño
    ]
    assert duplicados.marcar(filas) == 1
    c21, igual, vecina = filas
    assert (c21["posible_duplicado"], c21["duplicado_de"]) == (True, None)
    assert (igual["posible_duplicado"], igual["duplicado_de"]) == (True, "c21:1")
    assert (vecina["posible_duplicado"], vecina["duplicado_de"]) == (False, None)


@pytest.mark.parametrize(
    "cambio",
    [
        {"norte_m": 30.0},
        {"m2_base": 82.0},  # 2,5 % más
        {"precio_usd": 104_000.0},  # 4 % más
        {"dormitorios": 3},
        {"dormitorios": None},
        {"tipo": "casa"},
        {"operacion": "alquiler"},
        {"primera_vez": D[4], "ultima_vez": D[5]},  # no estuvieron publicados a la vez
        {"precio_usd": None},
        {"m2_base": None},
        {"portal": "c21"},  # dos avisos del mismo portal nunca son duplicados entre portales
    ],
)
def test_lo_que_no_es_la_misma_unidad(cambio: dict[str, Any]) -> None:
    norte = cambio.pop("norte_m", 10.0)
    filas = [_fila("c21", "1"), _fila("remax", "9", norte_m=norte) | cambio]
    assert duplicados.marcar(filas) == 0
    assert not any(f["posible_duplicado"] for f in filas)


def test_cada_aviso_se_empareja_una_vez_con_el_mas_cercano() -> None:
    filas = [
        _fila("c21", "1"),
        _fila("c21", "2", norte_m=20.0),
        _fila("remax", "9", norte_m=18.0),
        _fila("remax", "7", norte_m=3.0),
    ]
    assert duplicados.marcar(filas) == 2
    por_id = {f["id_aviso"]: f for f in filas}
    assert por_id["7"]["duplicado_de"] == "c21:1"
    assert por_id["9"]["duplicado_de"] == "c21:2"
    assert por_id["1"]["duplicado_de"] is None


def test_cuenta_el_que_nombra_el_proyecto_y_si_no_c21() -> None:
    # Solo el de RE/MAX tiene nombre (el título de su ficha): cuenta él.
    filas = [_fila("c21", "1"), _fila("remax", "9", norte_m=5.0, nombre_extraido="Edificio Ficticio")]
    assert duplicados.marcar(filas) == 1
    assert (filas[0]["duplicado_de"], filas[1]["duplicado_de"]) == ("remax:9", None)
    # Los dos con nombre (o ninguno): cuenta C21.
    for nombre in ("Edificio Ficticio", None):
        filas = [_fila("c21", "1", nombre_extraido=nombre), _fila("remax", "9", norte_m=5.0, nombre_extraido=nombre)]
        duplicados.marcar(filas)
        assert (filas[0]["duplicado_de"], filas[1]["duplicado_de"]) == (None, "c21:1")


def test_un_solo_portal_no_marca_nada() -> None:
    filas = [_fila("c21", "1"), _fila("c21", "2", norte_m=1.0)]
    assert duplicados.marcar(filas) == 0


@pytest.mark.parametrize(
    ("estado", "esperado"),
    [
        ("Venta Aceptada/Vendida", True),
        ("Alquilado", True),
        ("Anticrético Realizado", True),
        ("Oferta/Reserva", True),
        ("Activa", False),
        (None, False),
    ],
)
def test_no_disponible(estado: str | None, esperado: bool) -> None:
    assert no_disponible(estado) is esperado


# ---- En las derivadas ------------------------------------------------------------------ #

DEPARTAMENTO = {"dormitorios": 2, "m2_construidos": 80.0, "precio": 100_000.0}
SIN_TITULO = {"encabezado": None, "nombre_oficina": "Oficina Inventada Dos", "id_oficina": "remax-7"}


def _dos_portales(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", lado_m=2000)
    c21: list[dict[str, Any]] = [
        {"id": i, **DEPARTAMENTO, "norte_m": -100.0 * (i - 1), "id_oficina": str(i), "precio": 100_000.0 + 1000 * i}
        for i in range(1, 7)
    ]
    c21[0] |= {"encabezado": "Departamento en Edificio Lunaria", "este_m": 40.0}
    lunaria = {"encabezado": "Departamento de 3 dormitorios en Edificio Lunaria", "dormitorios": 3}
    c21.append({"id": 7, **DEPARTAMENTO, **lunaria, "este_m": 40.0, "norte_m": 20.0, "m2_construidos": 110.0})
    remax: list[dict[str, Any]] = [
        # La misma unidad que el aviso 1 de C21, a 10 m, con el precio redondeado de otro modo.
        {"id": 501, **DEPARTAMENTO, **SIN_TITULO, "este_m": 40.0, "norte_m": 10.0, "precio": 101_500.0},
        # Una vecina del mismo edificio, de otro tamaño: no es la misma.
        {"id": 502, **DEPARTAMENTO, **SIN_TITULO, "este_m": 40.0, "norte_m": 12.0, "m2_construidos": 95.0},
        # Vendida según el portal: queda en la tabla, fuera de la oferta.
        {"id": 503, **DEPARTAMENTO, **SIN_TITULO, "este_m": -300.0, "estado_portal": "Venta Aceptada/Vendida"},
    ]
    escenario.dia(D[0], c21)
    escenario.dia(D[0], remax, portal="remax")
    return escenario


def test_duplicado_cuenta_una_vez_y_no_se_borra(tmp_path: Path) -> None:
    escenario = _dos_portales(tmp_path)
    salida = tmp_path / "datos.duckdb"
    resumen = _derivar(escenario, salida)
    assert (resumen.duplicados, resumen.no_disponibles) == (1, 1)

    filas = {(f["portal"], f["id_aviso"]): f for f in _consulta(salida, "select * from avisos_actuales")}
    assert len(filas) == 10  # ninguna fila se borra
    assert filas[("remax", "501")]["duplicado_de"] == "c21:1"
    assert filas[("remax", "501")]["posible_duplicado"]
    assert filas[("c21", "1")]["posible_duplicado"]
    assert filas[("c21", "1")]["duplicado_de"] is None
    assert not filas[("remax", "502")]["posible_duplicado"]
    assert filas[("remax", "503")]["bandera_no_disponible"]
    assert not filas[("remax", "503")]["apto_agregados"]
    assert filas[("remax", "501")]["motivo_sin_asignar"] == "duplicado_entre_portales"

    total = _consulta(
        salida,
        "select * from oferta_corredor_mes where operacion = 'venta' and tipo = 'departamento' "
        "and dormitorios = 'todos' and etapa = 'todas'",
    )
    # 7 de C21 + la vecina de RE/MAX; el duplicado y la vendida no cuentan.
    assert [(f["n_avisos"], f["n"]) for f in total] == [(8, 8)]

    meta = {f["clave"]: f["valor"] for f in _consulta(salida, "select * from meta")}
    assert meta["portales"] == "c21, remax"
    assert meta["duplicados_entre_portales"] == "1"
    assert meta["duplicados_umbrales"] == "25 m, m² ±2%, USD ±3%"
    assert "remax:" in meta["recetas"]
    assert "RE/MAX" in meta["fuente"]


def test_el_duplicado_no_suma_unidades_al_proyecto(tmp_path: Path) -> None:
    escenario = _dos_portales(tmp_path)
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    proyectos = {p["nombre_norm"]: p for p in _consulta(salida, "select * from proyectos")}
    # Los avisos 1 y 7 de C21. RE/MAX no trae título en el listado y aquí no hay fichas: sus avisos no
    # nombran proyectos (con ficha, ver tests/test_fichas_remax.py).
    assert proyectos["lunaria"]["unidades_anunciadas"] == 2
    unidades = _consulta(salida, "select portal, id_aviso from unidades_proyecto")
    assert ("remax", "501") not in {(u["portal"], u["id_aviso"]) for u in unidades}


def test_coordenada_compartida_se_mira_dentro_de_cada_portal(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    # Dos oficinas de C21 y una de RE/MAX en el mismo punto: en ningún portal son tres.
    escenario.dia(D[0], [{"id": i, "id_oficina": str(i), "norte_m": 500.0, "precio": 90_000.0 + i} for i in (1, 2)])
    escenario.dia(D[0], [{"id": 3, "id_oficina": "remax-3", "norte_m": 500.0, "encabezado": None}], portal="remax")
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = _consulta(salida, "select * from avisos_actuales")
    assert all(f["coordenada_util"] for f in filas)


def test_el_retiro_se_cuenta_en_las_corridas_de_cada_portal(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": 1}, {"id": 2}])
    escenario.dia(D[0], [{"id": 1, "encabezado": None}], portal="remax")
    for dia in D[1:5]:
        escenario.dia(dia, [{"id": 2}])  # C21 corre cuatro días más; RE/MAX no vuelve a correr
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = {(f["portal"], f["id_aviso"]): f for f in _consulta(salida, "select * from avisos_actuales")}
    assert filas[("c21", "1")]["estado"] == "retirado"
    assert filas[("remax", "1")]["estado"] == "activo"
    corridas = _consulta(salida, "select * from avisos_actuales where portal = 'remax'")
    assert corridas[0]["completas_sin_ver"] == 0
