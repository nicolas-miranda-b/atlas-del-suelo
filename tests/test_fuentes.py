"""Catálogo de fuentes."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from atlas import fuentes

CATALOGO = Path(__file__).resolve().parents[1] / "config" / "fuentes.yaml"


def test_el_catalogo_del_repo_es_valido() -> None:
    catalogo = fuentes.cargar(CATALOGO)
    assert {f.id for f in catalogo.fuentes} == {"c21", "remax", "infocasas", "ultracasas"}
    assert [f.id for f in catalogo.fuentes if f.se_lee] == ["c21", "remax"]
    assert catalogo.fuente("infocasas").estado is fuentes.EstadoFuente.BLOQUEADA
    assert catalogo.fuente("ultracasas").estado is fuentes.EstadoFuente.BLOQUEADA
    assert catalogo.fuente("remax").lector == "remax"
    assert catalogo.fuente("c21").publicable is fuentes.Publicable.A_CONFIRMAR
    assert catalogo.fuente("remax").publicable is fuentes.Publicable.A_CONFIRMAR
    assert catalogo.fuente("remax").verificada.fecha == date(2026, 12, 5)
    assert all(f.verificada.fecha == date(2026, 12, 3) for f in catalogo.fuentes if f.id != "remax")


def test_verificada_exige_fecha() -> None:
    with pytest.raises(ValidationError, match="fecha"):
        fuentes.Verificacion(valor=True)


def test_activa_exige_url() -> None:
    with pytest.raises(ValidationError, match="url"):
        fuentes.Fuente(
            id="x",
            nombre="X",
            acceso="api",
            base_legal="una base legal suficiente",
            estado=fuentes.EstadoFuente.ACTIVA,
            publicable=fuentes.Publicable.NO,
            verificada=fuentes.Verificacion(valor=False),
        )


def test_fuente_inexistente() -> None:
    with pytest.raises(KeyError):
        fuentes.cargar(CATALOGO).fuente("otra")
