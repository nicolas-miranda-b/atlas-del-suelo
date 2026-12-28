"""Saneado por lista blanca: nada personal sobrevive, ni siquiera un campo nuevo."""

from __future__ import annotations

import json

import pytest

from atlas import c21
from atlas.saneado import sin_contactos
from c21_falso import PERSONALES, aviso


def test_ningun_campo_personal_sobrevive() -> None:
    limpio = c21.saneador().sanear(aviso(1))
    texto = json.dumps(limpio, ensure_ascii=False)
    for campo, valor in PERSONALES.items():
        assert campo not in limpio
        if isinstance(valor, str) and len(valor) > 3:
            assert valor not in texto


def test_campo_nuevo_inesperado_se_descarta_y_se_cuenta() -> None:
    saneador = c21.saneador()
    crudo = aviso(1) | {"celularDelAsesor": "70000002", "datosAsesor": {"nombre": "Otra Persona Inventada"}}
    limpio = saneador.sanear(crudo)
    saneador.sanear(aviso(2) | {"celularDelAsesor": "70000003"})
    assert "celularDelAsesor" not in limpio
    assert "datosAsesor" not in limpio
    assert saneador.descartados == {"celularDelAsesor": 2, "datosAsesor": 1}


def test_los_descartes_conocidos_no_cuentan_como_inesperados() -> None:
    saneador = c21.saneador()
    saneador.sanear(aviso(1))
    assert not saneador.descartados


def test_campo_de_la_lista_que_cambia_a_objeto_no_se_cuela() -> None:
    saneador = c21.saneador()
    limpio = saneador.sanear(aviso(1) | {"encabezado": {"texto": "x", "asesor": "Persona Inventada"}})
    assert "encabezado" not in limpio
    assert saneador.descartados == {"encabezado (forma)": 1}


def test_subcampos_nuevos_tambien_pasan_por_la_lista() -> None:
    saneador = c21.saneador()
    crudo = aviso(1)
    crudo["fotos"] = {"totalFotos": 4, "autor": "Persona Inventada"}
    limpio = saneador.sanear(crudo)
    assert limpio["fotos"] == {"totalFotos": 4}
    assert saneador.descartados == {"fotos.autor": 1}


def test_se_guardan_las_marcas_de_ocultar() -> None:
    limpio = c21.saneador().sanear(aviso(1) | {"ocultarPrecioInternet": True, "ocultarCalleInternet": True})
    assert limpio["ocultarPrecioInternet"] is True
    assert limpio["ocultarCalleInternet"] is True
    assert limpio["ocultarNumeroInternet"] is False


def test_contactos_quitados_del_encabezado() -> None:
    crudo = aviso(1) | {
        "encabezado": "Depto 3 dorm. Llamar al 77712345 o +591 7 123 4567, correo venta@ejemplo.invalid"
    }
    limpio = c21.saneador().sanear(crudo)
    assert limpio["encabezado"] == "Depto 3 dorm. Llamar al o , correo"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Precio USD 1.250.000 negociable", "Precio USD 1.250.000 negociable"),
        ("Lote de 2.500 m2, 12 pisos, entrega 2027", "Lote de 2.500 m2, 12 pisos, entrega 2027"),
        ("Info: 3-3456789 (fijo)", "Info: (fijo)"),
        ("WhatsApp wa.me/59170000009 ya", "WhatsApp ya"),
        ("escribir a nombre.apellido+depto@correo.invalid hoy", "escribir a hoy"),
        ("Cel. (591) 70000004", "Cel."),
    ],
)
def test_sin_contactos(texto: str, esperado: str) -> None:
    assert sin_contactos(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Telf.70000001", "Telf."),
        ("Cel:3000001 y Tel.300-0001", "Cel: y Tel."),
        ("Llamar 70000001/70000002", "Llamar /"),
        ("Fijo 3000001/3000002 oficina", "Fijo oficina"),
        ("Info 700.00.001 o 7000.0001", "Info o"),
        ("whatsapp: 700/00/001", "whatsapp:"),
        ("+591-700.00001 consultas", "consultas"),
        ("IG @persona.inventada y @ficticia_bienes", "IG y"),
        ("Seguinos en instagram.com/persona.inventada hoy", "Seguinos en hoy"),
        ("Info https://wa.link/abc123 ya", "Info ya"),
    ],
)
def test_formas_de_telefono_y_de_usuario_que_antes_pasaban(texto: str, esperado: str) -> None:
    assert sin_contactos(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "USD 1.250.000 o Bs 70.000.001",
        "Entrega 07/12/2028 o 12/2028",
        "Coordenada -17.70000001, -63.18000001",
        "Unidades de 60/70/80 m2 y 65.5/70.5 m2",
        "2 dormitorios @ 100 USD, 7/8 del terreno",
    ],
)
def test_precios_fechas_y_medidas_quedan(texto: str) -> None:
    assert sin_contactos(texto) == texto
