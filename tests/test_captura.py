"""Corridas enteras contra el C21 sintético."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from atlas import almacen, c21
from atlas.captura import Corrida, EstadoCorrida, capturar_c21, resumen_markdown
from c21_falso import PERSONALES, ROBOTS_PROHIBE_TODO, C21Falso, aviso, lote
from conftest import HacerCliente

AHORA = datetime(2026, 12, 3, 10, 17, tzinfo=UTC)


def _mercado() -> list[dict[str, Any]]:
    """Un mercado que obliga a partir: venta nacional > 1.500, Santa Cruz > 1.500, departamentos de SCZ > 1.500."""
    avisos = [
        *lote(0, 1700, departamento="santa-cruz", tipo="departamento"),
        *lote(2000, 700, departamento="santa-cruz", tipo="casa"),
        *lote(3000, 300, departamento="santa-cruz", tipo="terreno"),
        *lote(4000, 400, departamento="la-paz", tipo="casa"),
        *lote(5000, 120, departamento="cochabamba", tipo="local"),
        *lote(6000, 250, operacion="renta", departamento="santa-cruz", tipo="departamento"),
    ]
    # Un aviso sin departamento conocido: ninguna partición lo alcanza.
    avisos.append(aviso(9000, departamento="exterior", tipo="casa"))
    return avisos


def _correr(
    salida: Path, falso: C21Falso, hacer_cliente: HacerCliente, *, ahora: datetime = AHORA, **opciones: Any
) -> Corrida:
    with hacer_cliente(falso) as cliente:
        return capturar_c21(salida, cliente, version_codigo="prueba", ahora=lambda: ahora, progreso=False, **opciones)


def test_corrida_completa_partiendo_por_departamento_y_tipo(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(_mercado())
    corrida = _correr(tmp_path, falso, hacer_cliente)

    assert corrida.estado is EstadoCorrida.OK
    assert corrida.completa
    venta, renta = corrida.operaciones
    assert venta["total_declarado"] == 3221
    assert venta["avisos_vistos"] == 3220  # el aviso sin departamento queda fuera, dentro de la tolerancia
    assert venta["brecha_particion"] == 1
    assert venta["inalcanzables"] == 0
    assert renta["avisos_vistos"] == renta["total_declarado"] == 250
    assert corrida.paginas_leidas == corrida.paginas_esperadas
    # Nunca se pidió una página más allá del tope.
    assert not any("pagina_16" in p for p in falso.pedidos)
    # Los departamentos de SCZ (1.700) se leyeron en los dos órdenes.
    assert any("tipo_departamento" in p and "descendiente" in p for p in falso.pedidos)

    avisos = almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "c21", corrida.fecha))
    assert len(avisos) == 3470
    texto = json.dumps(avisos, ensure_ascii=False)
    for valor in PERSONALES.values():
        if isinstance(valor, str) and len(valor) > 3:
            assert valor not in texto

    filas = almacen.leer_corridas(tmp_path, corrida.fecha)
    assert len(filas) == 1
    assert filas[0]["estado"] == "ok"
    assert filas[0]["particion_escrita"] is True
    assert filas[0]["campos_descartados"] == []


def test_corrida_incompleta_si_faltan_avisos_declarados(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 300), declarar_de_mas={"venta": 20})
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.PARCIAL
    assert not corrida.completa
    venta = corrida.operaciones[0]
    assert (venta["total_declarado"], venta["avisos_vistos"], venta["completa"]) == (320, 300, False)


def test_desafio_a_mitad_de_camino_detiene_y_queda_bloqueada(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 900), desafio_desde=4)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.BLOQUEADA
    assert not corrida.completa
    assert "desafío" in corrida.detalle
    assert falso.pedidos_de_listado == 4  # se detuvo en el primer desafío
    assert corrida.avisos_vistos == 300
    # Lo leído se guarda (no había nada mejor ese día) y la corrida queda registrada.
    assert corrida.particion_escrita
    assert almacen.leer_corridas(tmp_path, corrida.fecha)[0]["estado"] == "bloqueada"


def test_robots_que_prohibe_no_pide_el_listado(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 10), robots=ROBOTS_PROHIBE_TODO)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.BLOQUEADA
    assert falso.pedidos_de_listado == 0
    assert not almacen.ruta_avisos(tmp_path, "c21", corrida.fecha).exists()
    assert len(almacen.leer_corridas(tmp_path, corrida.fecha)) == 1


def test_robots_ilegible_es_error(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 10), robots=None)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.ERROR
    assert falso.pedidos_de_listado == 0


def test_cambio_de_forma_es_error(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    def sin_fecha(a: dict[str, Any]) -> dict[str, Any]:
        a.pop("fechaAlta")
        return a

    corrida = _correr(tmp_path, C21Falso(lote(0, 10), alterar=sin_fecha), hacer_cliente)
    assert corrida.estado is EstadoCorrida.ERROR
    assert "FormaCambiada" in corrida.detalle


def test_campo_nuevo_se_cuenta_en_la_corrida(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    def con_campo_nuevo(a: dict[str, Any]) -> dict[str, Any]:
        return a | {"telefonoOficina": "70000005"}

    corrida = _correr(tmp_path, C21Falso(lote(0, 150), alterar=con_campo_nuevo), hacer_cliente)
    assert corrida.estado is EstadoCorrida.OK
    assert corrida.campos_descartados == {"telefonoOficina": 150}
    assert "telefonoOficina" in resumen_markdown(corrida)
    assert "70000005" not in json.dumps(almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "c21", corrida.fecha)))


def test_max_paginas_corta_y_queda_parcial(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 500) + lote(1000, 300, operacion="renta"))
    corrida = _correr(tmp_path, falso, hacer_cliente, max_paginas=2)
    assert corrida.estado is EstadoCorrida.PARCIAL
    assert falso.pedidos_de_listado == 4
    assert all(op["truncada"] for op in corrida.operaciones)
    assert corrida.avisos_vistos == 400


def test_hoja_mas_grande_que_dos_topes_declara_lo_inalcanzable(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = C21Falso(lote(0, 400), tope=1)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    venta = corrida.operaciones[0]
    assert venta["inalcanzables"] == 200
    assert venta["avisos_vistos"] == 200
    assert corrida.estado is EstadoCorrida.PARCIAL


def test_pagina_vacia_de_un_tipo_no_rompe_la_particion(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    # Santa Cruz pasa del tope con solo dos tipos: los otros 17 tipos responden 404 en la página 1.
    falso = C21Falso(lote(0, 900, tipo="casa") + lote(1000, 800, tipo="terreno"))
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.OK
    assert corrida.avisos_vistos == 1700


def test_resumen_sin_avisos(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    corrida = _correr(tmp_path, C21Falso(lote(0, 120)), hacer_cliente)
    texto = resumen_markdown(corrida)
    assert "**ok**" in texto
    assert "inventado" not in texto  # ni encabezados ni calles
    assert "Persona" not in texto


@pytest.mark.parametrize("ahora", [datetime(2026, 12, 4, 3, 59, tzinfo=UTC)])
def test_particion_en_hora_de_bolivia(tmp_path: Path, hacer_cliente: HacerCliente, ahora: datetime) -> None:
    corrida = _correr(tmp_path, C21Falso(lote(0, 5)), hacer_cliente, ahora=ahora)
    assert corrida.fecha.isoformat() == "2026-12-03"
    assert almacen.ruta_avisos(tmp_path, "c21", corrida.fecha).exists()
    assert c21.OPERACIONES == ("venta", "renta")
