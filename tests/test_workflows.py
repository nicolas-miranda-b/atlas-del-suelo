"""Reglas de los workflows: nada como artefacto ni Release, la publicación apagada y las claves en su paso."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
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
    # Exportar pide además que la corrida no haya dejado alertas; empujar lleva también web/estado.json.
    assert publicar[0]["if"] == "vars.PUBLICAR_WEB == 'true' && steps.publicable.outputs.publicar == 'true'"
    assert publicar[1]["if"] == "vars.PUBLICAR_WEB == 'true'"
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


# ---- Claves de despliegue y acciones ------------------------------------------------------ #

SCRIPT_CLAVE = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "clave.sh"
CARGA = "source .github/scripts/clave.sh"
SECRETO_DE = {"crudo-repo": "CRUDO_DEPLOY_KEY", "datos-repo": "DATOS_DEPLOY_KEY"}


def test_cada_clave_esta_solo_en_el_paso_que_clona_o_empuja() -> None:
    flujo = yaml.safe_load((WORKFLOWS / "diario.yml").read_text(encoding="utf-8"))
    assert "secrets." not in str(flujo.get("env"))
    assert all("secrets." not in str(trabajo.get("env")) for trabajo in flujo["jobs"].values())
    con_clave = []
    for paso in _pasos("diario.yml"):
        run = paso.get("run", "")
        usa_git = "git clone" in run or "empujar.sh" in run
        assert ("secrets." in str(paso)) == usa_git, paso.get("name")
        if not usa_git:
            continue
        con_clave.append(paso["name"])
        clon = next(c for c in SECRETO_DE if c in run)
        assert paso["env"]["CLAVE_DESPLIEGUE"] == f"${{{{ secrets.{SECRETO_DE[clon]} }}}}"
        assert str(paso).count("secrets.") == 1
        # La clave se carga primero, y el paso no corre código del proyecto ni de sus dependencias.
        assert run.splitlines()[0] == CARGA
        assert not re.search(r"\b(?:atlas|pip|python)\b", re.sub(r'"[^"]*"', "", run)), paso["name"]
    assert len(con_clave) == 7


def test_ninguna_clave_pasa_de_un_paso_a_otro() -> None:
    texto = (WORKFLOWS / "diario.yml").read_text(encoding="utf-8")
    assert "~/.ssh" not in texto
    assert "GITHUB_ENV" not in texto
    script = SCRIPT_CLAVE.read_text(encoding="utf-8")
    assert "~/.ssh" not in script
    assert "GITHUB_ENV" not in script


def test_las_acciones_del_diario_van_por_hash() -> None:
    lineas = [
        linea.split("uses:", 1)[1].strip()
        for linea in (WORKFLOWS / "diario.yml").read_text(encoding="utf-8").splitlines()
        if re.match(r"\s*-?\s*uses:", linea)
    ]
    assert lineas
    for linea in lineas:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)*", linea), linea


def _bash() -> str | None:
    """Un bash que entiende las rutas de este equipo (en Windows, el de Git; el de System32 es WSL)."""
    ruta = shutil.which("bash")
    return None if ruta is None or "system32" in ruta.lower() else ruta


@pytest.mark.skipif(_bash() is None, reason="sin bash")
@pytest.mark.parametrize("codigo", [0, 7])
def test_la_clave_se_borra_al_terminar_el_paso_tambien_si_falla(codigo: int, tmp_path: Path) -> None:
    guion = tmp_path / "paso.sh"
    guion.write_text(
        f"source '{SCRIPT_CLAVE.as_posix()}'\n"
        # La ruta de la clave sale de GIT_SSH_COMMAND, como la lee git.
        'eval "partes=($GIT_SSH_COMMAND)"\n'
        'echo "contenido=$(cat "${partes[2]}")"\n'
        "echo \"en el entorno=$(env | grep -c '^CLAVE_DESPLIEGUE=' || true)\"\n"
        'echo "carpetas=$(ls "$RUNNER_TEMP" | wc -l | tr -d " ")"\n'
        f"(exit {codigo})\n"
        "echo fin\n",
        encoding="utf-8",
        newline="\n",
    )
    temporal = tmp_path / "temporal"
    temporal.mkdir()
    entorno = {**os.environ, "RUNNER_TEMP": temporal.as_posix(), "CLAVE_DESPLIEGUE": "clave-inventada"}
    # Igual que Actions: `bash -e guion`.
    proceso = subprocess.run(
        [str(_bash()), "-e", guion.as_posix()],
        env=entorno,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proceso.returncode == codigo, proceso.stderr
    lineas = proceso.stdout.split("\n")
    assert "contenido=clave-inventada" in lineas
    assert "en el entorno=0" in lineas
    assert "carpetas=1" in lineas
    assert ("fin" in lineas) == (codigo == 0)
    assert list(temporal.iterdir()) == []


@pytest.mark.skipif(_bash() is None, reason="sin bash")
def test_sin_clave_el_paso_falla(tmp_path: Path) -> None:
    entorno = {**os.environ, "RUNNER_TEMP": tmp_path.as_posix(), "CLAVE_DESPLIEGUE": ""}
    proceso = subprocess.run(
        [str(_bash()), "-e", "-c", f"source '{SCRIPT_CLAVE.as_posix()}'; echo sigue"],
        env=entorno,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proceso.returncode == 1
    assert "::error::" in proceso.stdout
    assert "sigue" not in proceso.stdout
