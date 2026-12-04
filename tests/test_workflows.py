"""Reglas de los workflows: nada como artefacto ni Release, y la publicación apagada por una variable."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _pasos(nombre: str) -> list[dict[str, Any]]:
    flujo = yaml.safe_load((WORKFLOWS / nombre).read_text(encoding="utf-8"))
    return [paso for trabajo in flujo["jobs"].values() for paso in trabajo["steps"]]


@pytest.mark.parametrize("nombre", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_ningun_workflow_sube_artefactos_ni_releases(nombre: str) -> None:
    texto = (WORKFLOWS / nombre).read_text(encoding="utf-8")
    assert "upload-artifact" not in texto
    assert "gh release" not in texto
    assert "action-gh-release" not in texto


def test_la_publicacion_depende_de_publicar_web() -> None:
    pasos = _pasos("diario.yml")
    publicar = [p for p in pasos if "exportar-web" in p.get("run", "") or "atlas.json" in p.get("name", "")]
    assert len(publicar) == 2
    for paso in publicar:
        assert paso["if"] == "vars.PUBLICAR_WEB == 'true'"
    # atlas.json va al repo de datos; la base derivada se queda en el disco del runner.
    assert "datos-repo/web/atlas.json" in publicar[0]["run"]
    assert '--salida "$RUNNER_TEMP/datos.duckdb"' in publicar[0]["run"]
    # El piloto de lote (normativa y precio máximo) se instala solo para publicar, no para capturar.
    assert 'pip install -e ".[derivar,lote]"' in publicar[0]["run"]
    instalaciones = [p["run"] for p in pasos if "pip install" in p.get("run", "") and p not in publicar]
    assert instalaciones
    assert not any("lote" in r for r in instalaciones)


def test_las_fichas_van_al_crudo_despues_de_normalizar() -> None:
    nombres = [p.get("name") for p in _pasos("diario.yml")]
    assert (
        nombres.index("Normalizar")
        < nombres.index("Fichas de C21")
        < nombres.index("Empujar lo privado al repo del crudo")
    )
    privado = next(p for p in _pasos("diario.yml") if p.get("name") == "Empujar lo privado al repo del crudo")
    assert "crudo-repo" in privado["run"]
    assert "fichas" in privado["run"].split("empujar.sh crudo-repo", 1)[1]
    fichas = next(p for p in _pasos("diario.yml") if p.get("name") == "Fichas de C21")
    assert "--privado crudo-repo" in fichas["run"]
    assert "--tope" in fichas["run"]
