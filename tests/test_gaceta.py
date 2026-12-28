"""Vigía de la Gaceta: lectura de la lista, filtro, avisos y workflow, sin red. Las normas de prueba son inventadas."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import yaml

from atlas import cli, gaceta
from atlas.errores import FormaCambiada
from conftest import HacerCliente

RAIZ = Path(__file__).resolve().parents[1]
URL = "https://www.gmsantacruz.gob.bo/Gaceta-Municipal/Leyes_Autonomicas_Municipales/"
LEYES = gaceta.Lista(tipo="ley", url=URL, minimo=2)
CODIGO = "LEY MODIFICATORIA AL C&Oacute;DIGO DE URBANISMO Y OBRAS"


def fila(numero: str, fecha: str, titulo: str, pdf: str = "LEY 9.pdf") -> str:
    return (
        f'<tr>\n<td style="width:20%;">LEY AUTONÓMICA MUNICIPAL GAMSCS N° {numero}</td><td align="center">{fecha}</td>'
        f'<td><p>{titulo}</p>\n</td><td><a href="//www.gmsantacruz.gob.bo/pdf/{pdf}"><img src="x.png"></a></td></tr>'
    )


def pagina(*filas: str) -> str:
    return "<table><tr><th>Nombre</th></tr>" + "".join(filas) + "</table>"


CALLE = fila("1925", "2026-12-10", "NOMINA LA &quot;AVENIDA DE PRUEBA&quot;")


def test_lee_numero_titulo_y_enlace() -> None:
    calle, codigo = gaceta.interpretar(pagina(CALLE, fila("1933", "2026-12-15", CODIGO, "Ley 1933.pdf")), LEYES)
    assert calle.titulo == 'NOMINA LA "AVENIDA DE PRUEBA"'
    assert not calle.es_de_construccion
    assert codigo.clave == "ley-1933-20261215"
    assert codigo.es_de_construccion
    assert codigo.url == "https://www.gmsantacruz.gob.bo/pdf/Ley%201933.pdf"


@pytest.mark.parametrize(
    ("numero", "clave"), [("028/2015", "ley-28-2015-20150101"), ("001-A/2021", "ley-1-a-2021-20150101")]
)
def test_claves_con_anio_y_con_letra(numero: str, clave: str) -> None:
    assert gaceta.interpretar(pagina(CALLE, fila(numero, "2015-01-01", "X")), LEYES)[1].clave == clave


def test_sin_la_1933_en_la_lista_revisada_la_detecta() -> None:
    """La prueba de aceptación del vigía: el día que salió, habría avisado."""
    config = gaceta.cargar(RAIZ / "config" / "gaceta.yaml")
    normas = gaceta.interpretar(pagina(CALLE, fila("1933", "2026-12-15", CODIGO)), LEYES)
    assert gaceta.sin_revisar(normas, config.revisadas) == []
    antes = [c for c in config.revisadas if not c.startswith("ley-1933")]
    assert [n.clave for n in gaceta.sin_revisar(normas, antes)] == ["ley-1933-20261215"]


def test_una_correccion_con_el_mismo_numero_tambien_avisa() -> None:
    normas = gaceta.interpretar(
        pagina(fila("1933", "2026-12-15", CODIGO), fila("1933", "2027-02-01", "SE CORRIGE LA " + CODIGO)), LEYES
    )
    assert [n.clave for n in gaceta.sin_revisar(normas, ["ley-1933-20261215"])] == ["ley-1933-20270201"]


@pytest.mark.parametrize(
    ("titulo", "avisa"),
    [
        ("Ley de delimitación del área urbana", True),
        ("REGULARIZACIÓN TÉCNICA Y EXCEPCIONAL DE EDIFICACIONES", True),
        ("Aprueba el PLOT del municipio", True),
        ("MODIFICACIÓN PRESUPUESTARIA PARA EDIFICACIÓN DE UN MÓDULO EDUCATIVO", False),
        ("REGULARIZACIÓN DE DERECHO PROPIETARIO DE UN TERRENO", False),
        ("PILOTO DE RECICLAJE", False),
    ],
)
def test_filtro(titulo: str, avisa: bool) -> None:
    assert gaceta.interpretar(pagina(CALLE, fila("2000", "2027-01-01", titulo)), LEYES)[1].es_de_construccion is avisa


def test_lista_corta_o_sin_numero_corta_con_error() -> None:
    with pytest.raises(FormaCambiada, match="trae 1 normas"):
        gaceta.interpretar(pagina(CALLE), LEYES)
    with pytest.raises(FormaCambiada, match="número"):
        gaceta.interpretar(pagina(CALLE, fila("sin dato", "2027-01-01", "X")), LEYES)


def test_el_aviso_no_deja_pasar_formato_ajeno() -> None:
    titulo = "URBANISMO ``` @alguien [clic](http://malo)"
    norma = gaceta.interpretar(pagina(CALLE, fila("2001", "2027-01-01", titulo)), LEYES)[1]
    texto = gaceta.aviso_markdown(norma)
    assert texto.count("```") == 2
    assert texto.index("```text") < texto.index("@alguien") < texto.rindex("```")


def _correr(monkeypatch: pytest.MonkeyPatch, hacer_cliente: HacerCliente, tmp_path: Path, cuerpo: str) -> int:
    def responder(pedido: httpx.Request) -> httpx.Response:
        if pedido.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        return httpx.Response(200, html=cuerpo)

    monkeypatch.setattr(cli, "ClienteEducado", lambda **_: hacer_cliente(responder))
    config = tmp_path / "gaceta.yaml"
    config.write_text(
        yaml.safe_dump({"listas": [{"tipo": "ley", "url": URL, "minimo": 2}], "revisadas": []}), encoding="utf-8"
    )
    return cli.main(["gaceta", "--config", str(config), "--avisos", str(tmp_path / "avisos")])


def test_comando_deja_un_aviso_por_norma(
    monkeypatch: pytest.MonkeyPatch,
    hacer_cliente: HacerCliente,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _correr(monkeypatch, hacer_cliente, tmp_path, pagina(CALLE, fila("1940", "2027-01-20", CODIGO))) == 0
    assert [p.name for p in (tmp_path / "avisos").iterdir()] == ["ley-1940-20270120.md"]
    salida = capsys.readouterr().out
    assert "ley: 2 normas leídas" in salida
    assert "sin revisar: 1" in salida


def test_comando_falla_si_la_pagina_cambio(
    monkeypatch: pytest.MonkeyPatch, hacer_cliente: HacerCliente, tmp_path: Path
) -> None:
    assert _correr(monkeypatch, hacer_cliente, tmp_path, "<html>en mantenimiento</html>") == 1


def test_workflow_corre_cada_dia_y_no_repite_avisos() -> None:
    texto = (RAIZ / ".github" / "workflows" / "gaceta.yml").read_text(encoding="utf-8")
    flujo = yaml.safe_load(texto)
    # PyYAML lee la clave «on» como True.
    crons = [c["cron"].split() for c in flujo[True]["schedule"]]
    assert any(c[2:] == ["*", "*", "*"] for c in crons)
    assert flujo["permissions"] == {"contents": "read", "issues": "write"}
    assert "--state all" in texto
    mantener = (RAIZ / ".github" / "workflows" / "mantener-vivo.yml").read_text(encoding="utf-8")
    assert "gaceta.yml" in mantener
