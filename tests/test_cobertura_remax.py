"""Cobertura con dos portales: el duplicado real de ``atlas derivar`` cuenta una vez y RE/MAX entra por municipio."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import test_cobertura
from atlas import cobertura
from atlas.derivar import derivar
from datos_falsos import Escenario

DIA = date(2026, 12, 4)
REMAX = {"encabezado": None, "id_oficina": "remax-7", "nombre_oficina": "Oficina Dos", "zona": "Zona Rmx"}


def test_la_cobertura_descuenta_el_duplicado_de_derivar(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.tipo_cambio({DIA: 12.03})
    unidad = {"m2_construidos": 60.0, "dormitorios": 1, "precio": 90_000.0}
    escenario.dia(
        DIA,
        [
            {"id": 1, **unidad, "encabezado": "Preventa Torre Ficticia Uno"},
            {"id": 2, "encabezado": "Preventa Torre Ficticia Dos", "m2_construidos": 80.0, "norte_m": 400.0},
        ],
    )
    escenario.dia(
        DIA,
        [
            # La misma unidad que el aviso 1 de C21, a 8 m: `derivar` la marca y la cobertura no la cuenta.
            {"id": 901, **unidad, **REMAX, "municipio": "Municipio Ficticio", "norte_m": 8.0},
            # RE/MAX trae el municipio de verdad: este cuenta (sin etapa: el listado no trae título).
            {"id": 902, **REMAX, "municipio": "Municipio Ficticio", "norte_m": -400.0, "m2_construidos": 70.0},
            # Otro municipio: fuera del ámbito.
            {"id": 903, **REMAX, "municipio": "Otro Municipio", "este_m": 900.0},
        ],
        portal="remax",
    )
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)

    oferta = cobertura.medir(base, test_cobertura._cifras().ambito_atlas)
    assert oferta.columna_duplicados == "duplicado_de"
    assert oferta.duplicados == 1
    assert (oferta.unidades, oferta.m2) == (2, 140.0)  # los dos de C21 en preventa
    assert (oferta.sin_etapa, oferta.m2_sin_etapa) == (1, 70.0)  # el 902 de RE/MAX
    assert oferta.fuera_del_ambito == {"Otro Municipio": 1}
    assert oferta.portales == ["c21", "remax"]
