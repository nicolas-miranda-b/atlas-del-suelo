"""Particiones por día de Bolivia, escritura atómica y reescritura del mismo día."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from atlas import almacen
from atlas.captura import capturar_c21
from c21_falso import C21Falso, lote
from conftest import HacerCliente

MANANA_BO = datetime(2026, 12, 3, 10, 17, tzinfo=UTC)  # 06:17 en Bolivia
TARDE_BO = datetime(2026, 12, 3, 16, 17, tzinfo=UTC)  # 12:17 en Bolivia, la repesca


@pytest.mark.parametrize(
    ("instante", "esperado"),
    [
        (datetime(2026, 12, 3, 3, 59, tzinfo=UTC), date(2026, 12, 2)),
        (datetime(2026, 12, 3, 4, 0, tzinfo=UTC), date(2026, 12, 3)),
        (datetime(2026, 12, 3, 23, 30, tzinfo=UTC), date(2026, 12, 3)),
        (datetime(2026, 12, 3, 22, 0, tzinfo=timezone(timedelta(hours=-4))), date(2026, 12, 3)),
    ],
)
def test_fecha_en_hora_de_bolivia(instante: datetime, esperado: date) -> None:
    assert almacen.fecha_bolivia(instante) == esperado


def test_fecha_sin_zona_horaria_se_rechaza() -> None:
    with pytest.raises(ValueError, match="zona"):
        almacen.fecha_bolivia(datetime(2026, 12, 3, 12, 0))


def test_rutas_con_particiones() -> None:
    salida = Path("raiz")
    assert almacen.ruta_avisos(salida, "c21", date(2026, 12, 3)).as_posix() == (
        "raiz/crudo/portal=c21/fecha=2026-12-03/avisos.jsonl.zst"
    )
    assert (
        almacen.ruta_corridas(salida, date(2026, 12, 3)).as_posix() == "raiz/corridas/fecha=2026-12-03/corridas.parquet"
    )


def test_escritura_atomica_no_deja_temporales(tmp_path: Path) -> None:
    ruta = tmp_path / "a" / "b.bin"
    almacen.escribir_atomico(ruta, b"uno")
    almacen.escribir_atomico(ruta, b"dos")
    assert ruta.read_bytes() == b"dos"
    assert [p.name for p in ruta.parent.iterdir()] == ["b.bin"]


def test_codificacion_estable() -> None:
    avisos: list[dict[str, Any]] = [{"b": 1, "a": "ñ"}, {"a": 2}]
    assert almacen.codificar_avisos(avisos) == almacen.codificar_avisos([{"a": "ñ", "b": 1}, {"a": 2}])


def _correr(salida: Path, falso: C21Falso, hacer_cliente: HacerCliente, ahora: datetime) -> None:
    with hacer_cliente(falso) as cliente:
        capturar_c21(salida, cliente, version_codigo="prueba", ahora=lambda: ahora, progreso=False)


def test_volver_a_correr_el_mismo_dia_no_duplica(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 150))
    _correr(tmp_path, falso, hacer_cliente, MANANA_BO)
    ruta = almacen.ruta_avisos(tmp_path, "c21", date(2026, 12, 3))
    primera = ruta.read_bytes()
    _correr(tmp_path, falso, hacer_cliente, TARDE_BO)
    assert ruta.read_bytes() == primera
    assert len(almacen.leer_avisos(ruta)) == 150
    filas = almacen.leer_corridas(tmp_path, date(2026, 12, 3))
    assert [f["particion_escrita"] for f in filas] == [True, True]


def test_corrida_incompleta_no_pisa_una_completa(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    _correr(tmp_path, C21Falso(lote(0, 150)), hacer_cliente, MANANA_BO)
    _correr(tmp_path, C21Falso(lote(0, 900), desafio_desde=2), hacer_cliente, TARDE_BO)
    ruta = almacen.ruta_avisos(tmp_path, "c21", date(2026, 12, 3))
    assert len(almacen.leer_avisos(ruta)) == 150
    filas = almacen.leer_corridas(tmp_path, date(2026, 12, 3))
    assert [(f["estado"], f["particion_escrita"]) for f in filas] == [("ok", True), ("bloqueada", False)]
    assert almacen.estado_hoy(tmp_path, "c21", TARDE_BO) == "completa"


def test_corrida_completa_pisa_una_incompleta(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    _correr(tmp_path, C21Falso(lote(0, 900), desafio_desde=2), hacer_cliente, MANANA_BO)
    assert almacen.estado_hoy(tmp_path, "c21", MANANA_BO) == "incompleta"
    _correr(tmp_path, C21Falso(lote(0, 150)), hacer_cliente, TARDE_BO)
    assert almacen.estado_hoy(tmp_path, "c21", TARDE_BO) == "completa"
    assert len(almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "c21", date(2026, 12, 3)))) == 150


def test_estado_hoy_sin_nada_es_falta(tmp_path: Path) -> None:
    assert almacen.estado_hoy(tmp_path, "c21", MANANA_BO) == "falta"


def test_estado_hoy_mira_el_dia_de_bolivia(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    _correr(tmp_path, C21Falso(lote(0, 50)), hacer_cliente, MANANA_BO)
    # 02:00 UTC del 4 de diciembre todavía es 3 de diciembre en Bolivia.
    assert almacen.estado_hoy(tmp_path, "c21", datetime(2026, 12, 4, 2, 0, tzinfo=UTC)) == "completa"
    assert almacen.estado_hoy(tmp_path, "c21", datetime(2026, 12, 4, 10, 0, tzinfo=UTC)) == "falta"


def test_particion_sin_corrida_que_la_respalde_se_considera_incompleta(tmp_path: Path) -> None:
    ruta = almacen.ruta_avisos(tmp_path, "c21", date(2026, 12, 3))
    almacen.escribir_atomico(ruta, almacen.codificar_avisos([{"id": "1"}]))
    assert almacen.estado_hoy(tmp_path, "c21", MANANA_BO) == "incompleta"
