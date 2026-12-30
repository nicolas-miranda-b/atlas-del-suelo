"""La publicación se frena con una alerta. Se corren los pasos de ``diario.yml`` de verdad, con repos de mentira."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from atlas import almacen, publicacion

RAIZ = Path(__file__).resolve().parents[1]
HOY = almacen.fecha_bolivia(almacen.ahora_utc())
AYER = HOY - timedelta(days=1)
VIEJO = '{"version": "la de ayer"}\n'

_bash = shutil.which("bash")
sin_bash = pytest.mark.skipif(_bash is None or "system32" in _bash.lower(), reason="sin bash")

# Lo que hace cada programa en la simulación. ``publicable`` es el de verdad.
ATLAS = """#!/usr/bin/env bash
echo "$1" >> "$HECHOS"
case "$1" in
  controlar) exit "$CODIGO_CONTROLES" ;;
  derivar) exit "$CODIGO_DERIVAR" ;;
  exportar-web)
    while [ $# -gt 0 ]; do if [ "$1" = "--salida" ]; then salida="$2"; fi; shift; done
    echo '{"version": "nueva"}' > "$salida"; exit "$CODIGO_EXPORTAR" ;;
  publicable) exec "$PYTHON" -c "import sys; from atlas.cli import main; sys.exit(main(sys.argv[1:]))" "$@" ;;
esac
"""


def _git(*args: str, en: Path) -> str:
    return subprocess.run(["git", *args], cwd=en, capture_output=True, text=True, check=True).stdout.strip()


@dataclass
class Corrida:
    """Un job desde «Controles» hasta el final."""

    base: Path
    salidas: dict[str, dict[str, str]] = field(default_factory=dict)
    texto: str = ""
    codigo: int = 0
    pasos: list[str] = field(default_factory=list)

    def valor(self, expresion: str) -> str:
        """Lo que vale una expresión de Actions, con lo poco que usa este workflow."""
        if m := re.fullmatch(r"(.+?) && '([^']*)' \|\| '([^']*)'", expresion):
            return m[2] if self.cumple(m[1]) else m[3]
        if expresion == "vars.PUBLICAR_WEB":
            return "true"
        if m := re.fullmatch(r"steps\.(\w+)\.outputs\.(\w+)", expresion):
            return self.salidas.get(m[1], {}).get(m[2], "")
        assert expresion.startswith("secrets."), expresion
        return "clave-inventada"

    def cumple(self, condicion: str) -> bool:
        def una(parte: str) -> bool:
            izquierda, derecha = parte.split(" == ")
            return self.valor(izquierda.strip()) == derecha.strip().strip("'")

        return all(una(parte) for parte in condicion.split(" && "))

    def reemplazar(self, texto: str) -> str:
        return re.sub(r"\$\{\{ (.+?) \}\}", lambda m: self.valor(m[1]), texto)

    def correr(self, pasos: list[dict[str, Any]], entorno: dict[str, str]) -> None:
        for paso in pasos:
            if self.codigo or ("if" in paso and not self.cumple(paso["if"])):
                continue
            self.pasos.append(paso["name"])
            salida = self.base / "salida"
            salida.write_text("", encoding="utf-8")
            propio = {k: self.reemplazar(v) for k, v in paso.get("env", {}).items()}
            p = subprocess.run(
                [str(_bash), "-e", "-c", self.reemplazar(paso["run"])],
                cwd=self.base,
                env={**entorno, **propio, "GITHUB_OUTPUT": str(salida)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.texto += p.stdout + p.stderr
            self.codigo = p.returncode
            pares = [linea.split("=", 1) for linea in salida.read_text(encoding="utf-8").splitlines()]
            self.salidas[paso.get("id", paso["name"])] = dict(pares)


@pytest.fixture
def job(tmp_path: Path) -> Any:
    """Prepara los repos y devuelve cómo correr el final del job."""
    remoto, clon, programas = tmp_path / "remoto.git", tmp_path / "datos-repo", tmp_path / "bin"
    _git("init", "--quiet", "--bare", "-b", "main", str(remoto), en=tmp_path)
    _git("clone", "--quiet", str(remoto), str(clon), en=tmp_path)
    (clon / "corridas").mkdir()
    corridas = [{"portal": p, "fecha": AYER, "completa": True} for p in ("c21", "remax")]
    pq.write_table(pa.Table.from_pylist(corridas), clon / "corridas" / "a.parquet")
    (clon / "web").mkdir()
    (clon / "web" / "atlas.json").write_text(VIEJO, encoding="utf-8")
    (clon / "avistamientos").write_text("lo capturado hoy, ya guardado\n", encoding="utf-8")
    _git("add", ".", en=clon)
    _git("-c", "user.name=x", "-c", "user.email=x@x.test", "commit", "--quiet", "-m", "antes", en=clon)
    _git("push", "--quiet", "origin", "HEAD:main", en=clon)
    (tmp_path / ".github").symlink_to(RAIZ / ".github")
    programas.mkdir()
    for nombre, texto in (("atlas", ATLAS), ("pip", "#!/usr/bin/env bash\n")):
        (programas / nombre).write_text(texto, encoding="utf-8")
        (programas / nombre).chmod(0o755)
    flujo = yaml.safe_load((RAIZ / ".github/workflows/diario.yml").read_text(encoding="utf-8"))
    pasos = flujo["jobs"]["capturar"]["steps"]
    pasos = pasos[[p.get("name") for p in pasos].index("Controles") :]

    def correr(
        controles: str = "0",
        c21: tuple[str, str] = ("true", "0"),
        remax: tuple[str, str] = ("true", "0"),
        derivar: str = "0",
        exportar: str = "0",
    ) -> Corrida:
        temporal = tmp_path / "temporal"
        temporal.mkdir(exist_ok=True)
        entorno = {
            **os.environ,
            "PATH": f"{programas}:{os.environ['PATH']}",
            "PYTHON": sys.executable,
            "PYTHONPATH": str(RAIZ / "src"),
            "RUNNER_TEMP": str(temporal),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "resumen.md"),
            "HECHOS": str(tmp_path / "hechos"),
            "CODIGO_CONTROLES": controles,
            "CODIGO_DERIVAR": derivar,
            "CODIGO_EXPORTAR": exportar,
        }
        corrida = Corrida(tmp_path)
        corrida.salidas = {
            "decidir": {"correr_c21": c21[0], "correr_remax": remax[0]},
            "captura": {"codigo": c21[1]},
            "captura_remax": {"codigo": remax[1]},
        }
        corrida.correr(pasos, entorno)
        return corrida

    def publicado(archivo: str) -> str:
        return _git("show", f"main:{archivo}", en=remoto)

    return correr, publicado, lambda: _git("log", "--format=%s", "main", en=remoto).splitlines(), clon


MALAS: dict[str, tuple[dict[str, Any], str]] = {
    "un control no pasó": ({"controles": "4"}, "un control de la captura no pasó"),
    "el control se rompió": ({"controles": "1"}, "los controles no terminaron (código 1)"),
    "C21 parcial": ({"c21": ("true", "3")}, "c21: la corrida quedó parcial"),
    "RE/MAX bloqueado": ({"remax": ("true", "2")}, "remax: el portal bloqueó la corrida"),
    "RE/MAX cortado por tiempo": ({"remax": ("true", "124")}, "remax: la corrida pasó su tope de tiempo"),
    "C21 falló sin código": ({"c21": ("true", "")}, "c21: la captura falló (código ninguno)"),
}


@sin_bash
@pytest.mark.parametrize("caso", MALAS)
def test_con_una_alerta_queda_el_ultimo_valido(job: Any, caso: str) -> None:
    correr, publicado, mensajes, _ = job
    como, motivo = MALAS[caso]
    c = correr(**como)
    assert publicado("web/atlas.json") == VIEJO.strip()
    assert publicado("avistamientos") == "lo capturado hoy, ya guardado"
    assert c.codigo == 1
    assert "::error::atlas.json no se publicó: " + motivo in c.texto
    assert "Derivar y exportar atlas.json" not in c.pasos
    assert not [m for m in mensajes() if "atlas.json" in m]
    estado = json.loads(publicado("web/estado.json"))
    assert estado["publicacion"] is None
    assert estado["bloqueo"] == {"fecha": HOY.isoformat(), "motivos": [motivo]}
    assert estado["captura"] == {"c21": AYER.isoformat(), "remax": AYER.isoformat()}


@sin_bash
def test_una_corrida_sana_publica_una_sola_vez(job: Any) -> None:
    correr, publicado, mensajes, _ = job
    c = correr()
    assert c.codigo == 0
    assert publicado("web/atlas.json") == '{"version": "nueva"}'
    assert json.loads(publicado("web/estado.json"))["publicacion"] == HOY.isoformat()
    c = correr(c21=("false", ""), remax=("false", ""))  # la repesca, sin nada que capturar
    assert c.codigo == 0
    assert "Derivar y exportar atlas.json" not in c.pasos
    assert len([m for m in mensajes() if "atlas.json" in m]) == 1


@sin_bash
def test_la_repesca_publica_lo_que_la_manana_freno(job: Any) -> None:
    correr, publicado, _, _ = job
    assert correr(remax=("true", "3")).codigo == 1
    assert correr(c21=("false", ""), remax=("true", "0")).codigo == 0
    assert publicado("web/atlas.json") == '{"version": "nueva"}'
    assert json.loads(publicado("web/estado.json"))["bloqueo"] is None


@sin_bash
@pytest.mark.parametrize("como", [{"derivar": "1"}, {"exportar": "1"}])
def test_si_exportar_se_corta_no_se_toca_el_anterior(job: Any, como: dict[str, str]) -> None:
    correr, publicado, _, clon = job
    assert correr(**como).codigo == 1
    assert publicado("web/atlas.json") == VIEJO.strip() == (clon / "web/atlas.json").read_text(encoding="utf-8").strip()


def test_el_atraso_se_cuenta_aparte_de_la_captura(tmp_path: Path) -> None:
    ruta, dia = tmp_path / "web" / "estado.json", date(2027, 3, 1)
    completos = {"c21": {dia}, "remax": set()}
    publicacion.anotar(ruta, dia, completos, None, publicada=True)
    mala = publicacion.decidir("4", {"c21": (True, "0")}, dia, dia)
    for k, atraso in ((1, None), (2, None), (3, 3), (9, 9)):
        hoy = dia + timedelta(days=k)
        estado = publicacion.anotar(ruta, hoy, {"c21": {hoy}, "remax": set()}, mala)
        assert publicacion.atrasada(estado, hoy) == atraso
        assert estado["captura"] == {"c21": hoy.isoformat(), "remax": None}
        assert (f"{k} días sin publicar" in publicacion.resumen_markdown(mala, estado, hoy)) == (atraso is not None)
    ruta.write_text("roto", encoding="utf-8")
    assert publicacion.leer_estado(ruta) == {}
