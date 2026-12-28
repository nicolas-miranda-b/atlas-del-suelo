"""Las claves del lote en ``atlas.json``: los casos de paridad se recalculan desde sus entradas, los lotes
son hipotéticos y ``atlas lote`` imprime la ficha."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from atlas import cli, lote, normativa, residual, web

pytest.importorskip("inmobiliario")
pytest.importorskip("obra")

from atlas import lote_web

RAIZ = Path(__file__).resolve().parents[1]
ZONAS = normativa.cargar(RAIZ / "config" / "normativa")
EJEMPLO = json.loads((RAIZ / "outputs" / "web" / "atlas-ejemplo.json").read_text(encoding="utf-8"))


def _norma(datos: dict[str, Any]) -> lote.Norma:
    campos: dict[str, Any] = {k: tuple(v) if isinstance(v, list) else v for k, v in datos.items()}
    return lote.Norma(**campos)


def test_el_ejemplo_trae_las_cuatro_claves_y_valida() -> None:
    assert web.AtlasWeb.model_validate(EJEMPLO)
    assert [z["zona"] for z in EJEMPLO["normativa"]] == ["f1-segundo-anillo", "f3-cristo-redentor"]
    assert len(EJEMPLO["lotes_ejemplo"]) == 4
    tipos = [c["tipo"] for c in EJEMPLO["casos_paridad"]]
    assert (tipos.count("capacidad"), tipos.count("precio_maximo")) == (13, 8)
    dependencias = {d["nombre"]: d["commit"] for d in EJEMPLO["lote_supuestos"]["dependencias"]}
    assert dependencias == {
        "factibilidad-inmobiliaria": residual.COMMIT_FACTIBILIDAD,
        "control-obra": residual.COMMIT_CONTROL_OBRA,
    }


@pytest.mark.parametrize(
    "caso", [c for c in EJEMPLO["casos_paridad"] if c["tipo"] == "capacidad"], ids=lambda c: c["id"]
)
def test_caso_de_capacidad_se_recalcula_desde_sus_entradas(caso: dict[str, Any]) -> None:
    """Lo mismo que hará la prueba en TypeScript: solo con lo que trae el caso (norma incluida)."""
    terreno = lote.Lote(**caso["lote"])
    mezcla = tuple(lote.Tipologia(t["d"], t["m2"], t["p"]) for t in caso["mezcla"])
    sup = lote.SupuestosCapacidad(**caso["supuestos"])
    cap = lote.capacidad_con_norma(terreno, _norma(caso["norma"]), mezcla, sup)
    assert lote_web.capacidad_dict(cap) == caso["salida"]


@pytest.mark.parametrize(
    "caso", [c for c in EJEMPLO["casos_paridad"] if c["tipo"] == "precio_maximo"], ids=lambda c: c["id"]
)
def test_caso_de_precio_maximo_se_recalcula_con_factibilidad(caso: dict[str, Any]) -> None:
    from inmobiliario.flujos import precio_maximo_terreno

    params = residual.desde_dict(caso["parametros"])
    salida = precio_maximo_terreno(params)
    assert salida.precio == pytest.approx(caso["salida"]["precio_maximo"], abs=0.01)
    assert salida.metodo == caso["salida"]["metodo"]


def test_los_casos_cubren_esquina_eco_retiros_y_escenarios() -> None:
    capacidad = [c for c in EJEMPLO["casos_paridad"] if c["tipo"] == "capacidad"]
    assert any(c["lote"]["esquina"] for c in capacidad)
    assert {c["lote"]["superficie"] >= 720 for c in capacidad if c["supuestos"]["ecosostenible"]} == {True, False}
    assert {c["zona"] for c in capacidad if c["supuestos"]["torre_aislada"]} == {
        "f1-segundo-anillo",
        "f3-cristo-redentor",
    }
    assert {c["salida"]["limitado_por"] for c in capacidad} == {"indice", "retiros", "niveles_max"}
    assert any(c["salida"]["niveles_torre"] == 0 for c in capacidad)
    descripciones = " ".join(c["descripcion"] for c in EJEMPLO["casos_paridad"] if c["tipo"] == "precio_maximo")
    for escenario in ("+20 %", "−15 %", "6 meses", "650.000"):
        assert escenario in descripciones


def test_los_lotes_de_ejemplo_son_hipoteticos_y_coherentes() -> None:
    for ejemplo in EJEMPLO["lotes_ejemplo"]:
        assert ejemplo["hipotetico"] is True
        assert "hipotético" in ejemplo["nombre"]
        assert ejemplo["id"].startswith("ej-")
        for config in ejemplo["configuraciones"]:
            cap = config["capacidad"]
            assert cap["m2_computables"] <= cap["m2_computables_norma"] + 0.01
            assert cap["m2_vendibles_usados"] <= cap["m2_vendibles"] + 0.01
            assert len(config["sensibilidad"]) == len(residual.ESCENARIOS)
            if config["precio_maximo"] is not None:
                assert all(s["precio_maximo"] < config["precio_maximo"] for s in config["sensibilidad"])
    # Ninguno repite un precio de aviso: los precios salen de la mediana del corredor del mismo JSON.
    texto = json.dumps(EJEMPLO["lotes_ejemplo"], ensure_ascii=False)
    assert "http" not in texto


def test_la_normativa_del_json_cita_y_avisa() -> None:
    for zona in EJEMPLO["normativa"]:
        assert normativa.AVISO in zona["aviso"]
        for regla in zona["reglas"]:
            if regla["estado"] == "verificado":
                assert regla["cita"]
                assert "art. " in regla["cita"] or "disposición transitoria" in regla["cita"]
                assert regla["url"].startswith("https://www.gmsantacruz.gob.bo/pdf/")
    assert normativa.AVISO in EJEMPLO["lote_supuestos"]["aviso"]


def test_cli_lote_imprime_la_ficha(capsys: pytest.CaptureFixture[str]) -> None:
    argumentos = [
        "lote",
        "--zona",
        "f1-segundo-anillo",
        "--superficie",
        "600",
        "--frente",
        "20",
        "--comparar",
        "--atlas-json",
        str(RAIZ / "outputs" / "web" / "atlas-ejemplo.json"),
        "--normativa",
        str(RAIZ / "config" / "normativa"),
    ]
    assert cli.main(argumentos) == 0
    texto = capsys.readouterr().out
    for parte in ("## Capacidad", "Precio máximo del lote", "## Sensibilidad", "art. 432", "EJEMPLO SINTÉTICO"):
        assert parte in texto
    assert normativa.AVISO in texto
    assert texto.count("| Pisos") == 1
    assert "Compacta" in texto
    assert "Familiar" in texto


def test_cli_lote_con_torre_aislada(capsys: pytest.CaptureFixture[str]) -> None:
    base = ["lote", "--zona", "f3-cristo-redentor", "--superficie", "2000", "--frente", "40", "--precio-m2"]
    base += ["1:1650,2:1600,3:1550", "--normativa", str(RAIZ / "config" / "normativa")]
    assert cli.main(base) == 0
    assert "con basamento apoyado" in capsys.readouterr().out
    assert cli.main([*base, "--torre-aislada"]) == 0
    texto = capsys.readouterr().out
    assert "torre aislada, sin basamento" in texto
    assert "(0 + " in texto  # pisos: ninguno de basamento


def test_cli_lote_con_precios_a_mano_y_errores(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    base = ["--normativa", str(RAIZ / "config" / "normativa"), "--atlas-json", str(tmp_path / "no-hay.json")]
    argumentos = ["lote", "--zona", "f3-cristo-redentor", "--superficie", "1000", "--frente", "25", "--esquina"]
    assert cli.main([*argumentos, *base, "--precio-m2", "1:1650,2:1600,3:1550"]) == 0
    assert "dados a mano" in capsys.readouterr().out
    assert cli.main(["lote", "--zona", "f9", "--superficie", "600", "--frente", "20", *base]) == 2
    assert "desconocida" in capsys.readouterr().err
    assert cli.main([*argumentos, *base, "--mezcla", "1:55"]) == 2
    # Sin precios no hay precio máximo, pero la capacidad se imprime igual.
    assert cli.main([*argumentos, *base]) == 0
    salida = capsys.readouterr()
    assert "sin precio de venta" in salida.err
    assert "## Capacidad" in salida.out


def test_cli_exportar_web_ejemplo_con_normativa(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    salida = tmp_path / "atlas.json"
    argumentos = ["exportar-web", "--ejemplo", "--salida", str(salida), "--config", str(RAIZ / "config")]
    assert cli.main(argumentos) == 0
    assert "Lote: normativa de 2 zonas, 4 lotes hipotéticos, 21 casos de paridad" in capsys.readouterr().out
    assert json.loads(salida.read_text(encoding="utf-8")) == EJEMPLO
    assert cli.main([*argumentos, "--sin-lote"]) == 0
    assert json.loads(salida.read_text(encoding="utf-8")).get("normativa") is None
