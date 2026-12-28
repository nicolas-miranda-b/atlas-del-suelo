"""``config/normativa``: esquema, citas y que ninguna cifra verificada quede sin artículo ni página."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from atlas import normativa

RAIZ = Path(__file__).resolve().parents[1]
CARPETA = RAIZ / "config" / "normativa"


def _crudo(nombre: str = "f1-segundo-anillo") -> dict[str, Any]:
    datos: dict[str, Any] = yaml.safe_load((CARPETA / f"{nombre}.yaml").read_text(encoding="utf-8"))
    return datos


def test_las_dos_zonas_cargan_y_apuntan_a_los_corredores_de_la_demo() -> None:
    zonas = normativa.cargar(CARPETA)
    assert set(zonas) == {"f1-segundo-anillo", "f3-cristo-redentor"}
    assert zonas["f1-segundo-anillo"].corredor == "equipetrol"
    assert zonas["f3-cristo-redentor"].corredor == "zona-norte"
    assert (zonas["f1-segundo-anillo"].codigo, zonas["f3-cristo-redentor"].codigo) == ("F1", "F3")


def test_toda_regla_verificada_cita_articulo_pagina_y_fecha() -> None:
    for zona in normativa.cargar(CARPETA).values():
        for clave, regla in zona.reglas.items():
            if regla.estado == "verificado":
                assert regla.valor is not None, clave
                assert regla.verificado_el is not None, clave
                assert regla.fuentes, clave
                assert "art. " in zona.cita(clave) or "disposición transitoria" in zona.cita(clave)
                assert "p. " in zona.cita(clave)
            url = zona.url(clave)
            assert url is None or url.startswith("https://www.gmsantacruz.gob.bo/pdf/")


def test_los_topes_son_los_de_la_ley_1933() -> None:
    """Contra el cuadro del art. 413 de la ley (p. 21) y el del art. 410 (p. 20), leídos dos veces."""
    zonas = normativa.cargar(CARPETA)
    for zona, apoyado, aislada in (("f1-segundo-anillo", 8, 10), ("f3-cristo-redentor", 10, 12)):
        z = zonas[zona]
        assert z.numero("indice_aprovechamiento") == apoyado
        assert z.numero("indice_aprovechamiento_torre_aislada") == aislada
        assert z.numero("niveles_basamento") == 5
        for clave in ("indice_aprovechamiento", "niveles_basamento", "retiro_frontal_obligatorio"):
            assert z.cita(clave).startswith("Ley 1933, art. ")
        # El cuadro viejo del Tomo III ya no se cita para ninguna regla de la faja.
        assert not any("CUO Tomo III, art. 43" in z.cita(c) for c in z.reglas)
    assert "retiro_reducido_basamento" in zonas["f1-segundo-anillo"].por_verificar()


def test_lo_que_no_tiene_cita_exacta_queda_por_verificar() -> None:
    zonas = normativa.cargar(CARPETA)
    assert "conteo_nivel_torre" in zonas["f1-segundo-anillo"].por_verificar()
    assert "asignacion_del_lote" in zonas["f3-cristo-redentor"].por_verificar()
    # El art. 311 no fija frente mínimo para F3: queda nulo, no se inventa.
    frente = zonas["f3-cristo-redentor"].regla("frente_minimo")
    assert (frente.estado, frente.valor) == ("por_verificar", None)


def test_el_aviso_dice_que_no_reemplaza_al_municipio() -> None:
    for zona in normativa.cargar(CARPETA).values():
        assert normativa.AVISO in zona.aviso


def test_una_regla_verificada_sin_fuente_no_pasa() -> None:
    datos = _crudo()
    datos["reglas"]["indice_aprovechamiento"]["fuentes"] = []
    with pytest.raises(ValidationError, match="cita artículo y página"):
        normativa.Zona.model_validate(datos)


def test_una_regla_verificada_sin_valor_o_sin_fecha_no_pasa() -> None:
    datos = _crudo()
    datos["reglas"]["altura_piso_a_piso"]["valor"] = None
    with pytest.raises(ValidationError, match="tiene valor"):
        normativa.Zona.model_validate(datos)
    datos = _crudo()
    datos["reglas"]["altura_piso_a_piso"]["verificado_el"] = None
    with pytest.raises(ValidationError, match="cuándo se verificó"):
        normativa.Zona.model_validate(datos)


def test_un_supuesto_por_verificar_dice_que_es_supuesto() -> None:
    datos = _crudo()
    regla = datos["reglas"]["estacionamiento_exactamente_80"]
    regla["valor"], regla["nota"] = 1.0, None
    with pytest.raises(ValidationError, match="supuesto"):
        normativa.Zona.model_validate(datos)


def test_el_calculo_solo_usa_reglas_verificadas_y_numericas() -> None:
    datos = _crudo()
    datos["reglas"]["indice_aprovechamiento"]["estado"] = "por_verificar"
    with pytest.raises(ValidationError, match="solo usa reglas verificadas"):
        normativa.Zona.model_validate(datos)
    datos = _crudo()
    del datos["reglas"]["modulo_estacionamiento"]
    with pytest.raises(ValidationError, match="faltan reglas"):
        normativa.Zona.model_validate(datos)
    datos = _crudo()
    datos["reglas"]["niveles_basamento"]["valor"] = "seis"
    with pytest.raises((ValidationError, TypeError)):
        normativa.Zona.model_validate(datos)


def test_las_fuentes_nombran_documentos_declarados() -> None:
    datos = copy.deepcopy(_crudo())
    datos["reglas"]["uso_suelo"]["fuentes"][0]["documento"] = "tomo_iv"
    with pytest.raises(ValidationError, match="no declarado"):
        normativa.Zona.model_validate(datos)


def test_el_id_es_el_nombre_del_archivo(tmp_path: Path) -> None:
    datos = _crudo()
    (tmp_path / "otro-nombre.yaml").write_text(yaml.safe_dump(datos, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match="nombre del archivo"):
        normativa.cargar(tmp_path)
    with pytest.raises(FileNotFoundError):
        normativa.cargar(tmp_path / "vacia")


def test_cita_corta_con_pagina_impresa() -> None:
    zona = normativa.cargar(CARPETA)["f1-segundo-anillo"]
    assert zona.cita("superficie_minima_lote") == "CUO Tomo II, art. 311 (F1), p. 37 del PDF (impresa 36)"
