"""Lectura de una página del listado de C21 (sintética)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from atlas import c21
from atlas.errores import ErrorFuente, FormaCambiada
from c21_falso import C21Falso, lote


def _pedir(falso: C21Falso, url: str) -> httpx.Response:
    respuesta = falso(httpx.Request("GET", url))
    respuesta.request = httpx.Request("GET", url)
    return respuesta


def _json(cuerpo: Any, estado: int = 200) -> httpx.Response:
    respuesta = httpx.Response(
        estado, content=json.dumps(cuerpo).encode(), headers={"content-type": "application/json"}
    )
    respuesta.request = httpx.Request("GET", "https://c21.com.bo/v/resultados/operacion_venta/pagina_1?json=true")
    return respuesta


@pytest.mark.parametrize(
    ("valor", "esperado"), [("5.255", 5255), ("1.040", 1040), ("87", 87), (5255, 5255), ("1,126", 1126)]
)
def test_total_con_punto_de_miles(valor: object, esperado: int) -> None:
    assert c21.leer_total(valor) == esperado


@pytest.mark.parametrize("valor", ["muchos", None, True, 3.5, ""])
def test_total_ilegible_es_cambio_de_forma(valor: object) -> None:
    with pytest.raises(FormaCambiada):
        c21.leer_total(valor)


def test_url_con_los_segmentos_en_el_orden_de_c21() -> None:
    consulta = c21.Consulta("venta", departamento="santa-cruz", tipo="departamento")
    assert consulta.url(3) == (
        "https://c21.com.bo/v/resultados/tipo_departamento/operacion_venta/en-pais_bolivia/en-estado_santa-cruz"
        "/ordenado-por_fecha-de-alta_ascendente/pagina_3?json=true"
    )
    assert (
        c21.Consulta("renta")
        .url(1, "descendiente")
        .endswith("/operacion_renta/ordenado-por_fecha-de-alta_descendiente/pagina_1?json=true")
    )


def test_pagina_normal() -> None:
    falso = C21Falso(lote(0, 250))
    pagina = c21.interpretar(_pedir(falso, c21.Consulta("venta").url(1)), 1)
    assert pagina is not None
    assert pagina.total == 250
    assert len(pagina.avisos) == 100
    assert pagina.ultima_valida == 3
    assert "departamento" in pagina.tipos


def test_ultima_pagina_trae_el_resto() -> None:
    falso = C21Falso(lote(0, 250))
    pagina = c21.interpretar(_pedir(falso, c21.Consulta("venta").url(3)), 3)
    assert pagina is not None
    assert len(pagina.avisos) == 50


def test_consulta_vacia_responde_404_en_la_pagina_1() -> None:
    falso = C21Falso(lote(0, 10))
    assert c21.interpretar(_pedir(falso, c21.Consulta("renta").url(1)), 1) is None


def test_404_con_otro_texto_en_una_parte_es_vacia() -> None:
    # Pando, sin avisos, respondió 404 sin «pagina incorrecto» el 3-dic-2026.
    respuesta = _json({"error": "sin resultados"}, estado=404)
    assert c21.interpretar(respuesta, 1, parte=True) is None


def test_404_con_otro_texto_en_la_consulta_raiz_es_error() -> None:
    with pytest.raises(ErrorFuente):
        c21.interpretar(_json({"error": "sin resultados"}, estado=404), 1)


def test_pagina_vacia_con_200_tambien_se_entiende() -> None:
    pagina = c21.interpretar(_json({"totalHits": "0", "results": [], "filtros": []}), 1)
    assert pagina is not None
    assert pagina.total == 0
    assert pagina.avisos == []


def test_404_fuera_de_la_pagina_1_es_cambio_de_tope() -> None:
    falso = C21Falso(lote(0, 2000))
    with pytest.raises(FormaCambiada, match="tope"):
        c21.interpretar(_pedir(falso, c21.Consulta("venta").url(16)), 16)


def test_falta_el_marcador_de_forma() -> None:
    with pytest.raises(FormaCambiada, match="results"):
        c21.interpretar(_json({"hits": [], "total": 3}), 1)


def test_aviso_sin_campos_marcador() -> None:
    with pytest.raises(FormaCambiada, match="aviso"):
        c21.interpretar(_json({"totalHits": "1", "results": [{"id": "1"}], "filtros": []}), 1)


def test_html_en_vez_de_json() -> None:
    respuesta = httpx.Response(200, text="<html></html>", headers={"content-type": "text/html"})
    respuesta.request = httpx.Request("GET", "https://c21.com.bo/x")
    with pytest.raises(FormaCambiada, match="JSON"):
        c21.interpretar(respuesta, 1)


def test_error_http_que_no_es_404_de_pagina() -> None:
    with pytest.raises(ErrorFuente):
        c21.interpretar(_json({"error": "x"}, estado=500), 1)


@pytest.mark.parametrize(("declarado", "tolerancia"), [(0, 3), (1040, 3), (1500, 3), (5255, 11)])
def test_tolerancia(declarado: int, tolerancia: int) -> None:
    assert c21.tolerancia(declarado) == tolerancia
