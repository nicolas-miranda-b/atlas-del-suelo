"""Huellas de contenido: estables ante la forma, sensibles a lo que importa."""

from __future__ import annotations

from typing import Any

import pytest

from atlas import huella

BASE: dict[str, Any] = {
    "id": "100001",
    "precio": "96600",
    "moneda": "USD",
    "tipoPropiedad": "departamento",
    "encabezado": "Departamento inventado de 2 dormitorios",
    "lat": -17.7712345678,
    "lon": -63.1912345678,
    "fechaModificacion": "2026-11-30",
    "fotos": {"totalFotos": 4},
    "precios": {"vista": {"precio": 96600, "moneda": "USD"}, "contrato": None},
    "_operacion": "venta",
}


def _con(**cambios: Any) -> dict[str, Any]:
    return {**BASE, **cambios}


def test_hash_es_de_16_hex() -> None:
    valor = huella.hash_contenido(BASE)
    assert len(valor) == 16
    int(valor, 16)
    assert len(huella.RECETA_HASH) == 16


def test_hash_estable_ante_orden_de_claves() -> None:
    al_reves = dict(reversed(list(BASE.items())))
    al_reves["precios"] = {"contrato": None, "vista": {"moneda": "USD", "precio": 96600}}
    assert huella.hash_contenido(al_reves) == huella.hash_contenido(BASE)
    assert huella.hash_listado(al_reves) == huella.hash_listado(BASE)


def test_hash_estable_ante_espacios_y_mayusculas() -> None:
    otro = _con(encabezado="  DEPARTAMENTO   inventado de 2\tdormitorios ", moneda="usd ")
    assert huella.hash_contenido(otro) == huella.hash_contenido(BASE)


def test_numero_como_texto_y_nulo_como_ausente() -> None:
    assert huella.hash_contenido(_con(precio=96600)) == huella.hash_contenido(BASE)
    assert huella.hash_contenido(_con(precio="96600.0")) == huella.hash_contenido(BASE)
    sin_contrato = _con(precios={"vista": {"precio": 96600, "moneda": "USD"}})
    assert huella.hash_contenido(sin_contrato) == huella.hash_contenido(BASE)
    assert (
        huella.hash_contenido(_con(calle="")) == huella.hash_contenido(_con(calle=None)) == huella.hash_contenido(BASE)
    )


@pytest.mark.parametrize(
    "cambios",
    [
        {"fechaModificacion": "2026-12-02"},
        {"fotos": {"totalFotos": 9}},
        {"_operacion": "renta"},
    ],
)
def test_hash_de_contenido_insensible_a_contadores(cambios: dict[str, Any]) -> None:
    otro = _con(**cambios)
    assert huella.hash_contenido(otro) == huella.hash_contenido(BASE)
    # El hash del listado sí lo ve: es el aviso entero.
    assert huella.hash_listado(otro) != huella.hash_listado(BASE)


@pytest.mark.parametrize(
    "cambios",
    [
        {"precio": "96500"},
        {"moneda": "BOB"},
        {"precios": {"vista": {"precio": 96500, "moneda": "USD"}}},
        {"lat": -17.7712},
        {"encabezado": "Departamento inventado de 3 dormitorios"},
    ],
)
def test_hash_de_contenido_sensible_a_lo_que_importa(cambios: dict[str, Any]) -> None:
    assert huella.hash_contenido(_con(**cambios)) != huella.hash_contenido(BASE)


def test_canonico_rechaza_lo_que_no_es_json() -> None:
    with pytest.raises(TypeError):
        huella.canonico({"a": object()})
