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


def test_las_fichas_de_remax_van_despues_de_las_de_c21_y_no_detienen_nada() -> None:
    pasos = _pasos("diario.yml")
    nombres = [p.get("name") for p in pasos]
    assert (
        nombres.index("Fichas de C21")
        < nombres.index("Fichas de RE/MAX")
        < nombres.index("Empujar lo privado al repo del crudo")
    )
    paso = pasos[nombres.index("Fichas de RE/MAX")]
    run = paso["run"]
    # Avisa y sigue: el paso nunca falla, y tiene su propio tope de tiempo (lo leído se guarda cada 25).
    assert run.lstrip().startswith("if ! timeout ")
    assert "::warning::" in run
    assert "atlas fichas --portal remax" in run
    assert "--privado crudo-repo" in run
    assert "--tope 100" in run
    assert "if" not in paso
    assert "continue-on-error" not in paso


def test_remax_se_captura_y_se_empuja_sin_detener_a_c21() -> None:
    pasos = _pasos("diario.yml")
    nombres = [p.get("name") for p in pasos]
    assert (
        nombres.index("Capturar C21")
        < nombres.index("Empujar al repo del crudo")
        < nombres.index("Capturar RE/MAX")
        < nombres.index("Empujar RE/MAX al repo del crudo")
        < nombres.index("Normalizar")
    )
    por_nombre = {p.get("name"): p for p in pasos}
    for portal, paso in (("c21", "Capturar C21"), ("remax", "Capturar RE/MAX")):
        captura = por_nombre[paso]
        # Cada captura guarda su código y nunca hace fallar el paso: lo demás corre igual.
        assert captura["run"].lstrip().startswith("set +e")
        assert f"--portal {portal}" in captura["run"]
        assert 'echo "codigo=$?"' in captura["run"]
        assert captura["if"] == f"steps.decidir.outputs.correr_{portal} == 'true'"
        assert "timeout-minutes" not in captura
    assert "timeout 40m atlas capturar --portal remax" in por_nombre["Capturar RE/MAX"]["run"]
    empuje = por_nombre["Empujar RE/MAX al repo del crudo"]
    assert "empujar.sh crudo-repo" in empuje["run"]
    assert '"remax ${fecha}' in empuje["run"]
    assert "steps.captura_remax.outputs.estado" in empuje["run"]
    # La repesca decide por portal.
    decidir = por_nombre["¿Hace falta correr?"]["run"]
    assert "for portal in c21 remax" in decidir
    assert 'atlas estado-hoy --portal "$portal"' in decidir
    # El resultado mira las dos capturas.
    resultado = por_nombre["Resultado"]["run"]
    assert "steps.captura.outputs.codigo" in resultado
    assert "steps.captura_remax.outputs.codigo" in resultado
    flujo = yaml.safe_load((WORKFLOWS / "diario.yml").read_text(encoding="utf-8"))
    assert flujo["jobs"]["capturar"]["timeout-minutes"] >= 90


def test_el_humo_prueba_los_dos_portales() -> None:
    pasos = [p for p in _pasos("humo.yml") if "atlas humo" in p.get("run", "")]
    assert [p["run"].strip() for p in pasos] == ["atlas humo --portal c21", "atlas humo --portal remax"]
    assert pasos[1]["if"] == "success() || failure()"
