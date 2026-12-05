"""atlas.json con dos portales: la unidad duplicada va una vez y cada unidad dice de qué portal viene."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from atlas import corredores, web
from atlas.derivar import derivar
from datos_falsos import Escenario

RAIZ = Path(__file__).resolve().parents[1]
DIA = date(2026, 12, 5)
#: Slug inventado con la forma de RE/MAX (termina con el código MLS) y un teléfono inventado en las palabras.
URL_902 = "https://remax.bo/propiedad/venta-departamento-zona-inventada-70012345-999000123-902"
SIN_TITULO = {"encabezado": None, "id_oficina": "remax-7", "nombre_oficina": "Oficina Inventada Dos"}


def _exportar(tmp_path: Path) -> dict[str, Any]:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.tipo_cambio({DIA: 12.03})
    c21 = [{"id": i, "este_m": 100.0 * i, "id_oficina": str(i), "precio": 80_000.0 + 1000 * i} for i in range(1, 6)]
    remax = [
        {"id": 901, **SIN_TITULO, "este_m": 100.0, "norte_m": 8.0, "precio": 81_500.0},  # la misma que el 1 de C21
        {"id": 902, **SIN_TITULO, "norte_m": -300.0, "url": URL_902},
        {"id": 903, **SIN_TITULO, "norte_m": -500.0, "estado_portal": "Oferta/Reserva"},
    ]
    escenario.dia(DIA, c21)
    escenario.dia(DIA, remax, portal="remax")
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    return web.exportar(base, corredores.cargar(escenario.config / "corredores.geojson"))


def test_unidades_de_los_dos_portales_sin_duplicar(tmp_path: Path) -> None:
    datos = _exportar(tmp_path)
    # Cinco de C21 y una de RE/MAX: la que es la misma unidad que una de C21 y la reservada no van.
    assert Counter(u["f"] for u in datos["unidades"]) == {"c21": 5, "remax": 1}
    # El enlace de RE/MAX se publica como el de C21: con el código MLS, sin el teléfono.
    assert [u["url"] for u in datos["unidades"] if u["f"] == "remax"] == [
        "https://remax.bo/propiedad/venta-departamento-zona-inventada-999000123-902"
    ]
    calidad = datos["calidad"]
    assert (calidad["duplicados_entre_portales"], calidad["no_disponibles_excluidas"]) == (1, 1)
    assert "RE/MAX" in datos["aviso"]
    assert "Precio pedido, no de cierre" in datos["aviso"]
    assert "una vez" in datos["aviso"]
    assert [o["n"] for o in datos["oferta_corredor"]] == [6]


def test_el_contrato_sigue_valiendo_sin_las_claves_nuevas() -> None:
    """Un atlas.json de antes (sin ``f`` ni los conteos nuevos) sigue siendo válido: los cambios solo agregan."""
    ejemplo = json.loads((RAIZ / "outputs" / "web" / "atlas-ejemplo.json").read_text(encoding="utf-8"))
    for unidad in ejemplo["unidades"]:
        unidad.pop("f", None)
    for clave in ("duplicados_entre_portales", "no_disponibles_excluidas"):
        ejemplo["calidad"].pop(clave, None)
    validado = web.validar(ejemplo)
    assert all(u["f"] is None for u in validado["unidades"])
    assert validado["calidad"]["duplicados_entre_portales"] == 0
