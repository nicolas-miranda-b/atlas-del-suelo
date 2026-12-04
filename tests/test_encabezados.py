"""Reglas sobre encabezados y descripciones inventados: dormitorios, monoambiente, etapa, nombre, entrega y pisos."""

from __future__ import annotations

import pytest

from atlas.encabezados import (
    leer,
    leer_descripcion,
    leer_dormitorios,
    leer_entrega,
    leer_etapa,
    leer_nombre,
    leer_pisos,
    normalizar_nombre,
)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Departamento de 2 dormitorios en venta", 2),
        ("DEPTO 3DORMITORIOS ZONA ALTA", 3),
        ("Departamento de dos suites en venta", 2),
        ("Depto 1 dorm. con balcón", 1),
        ("Departamento de 1 DORM,ITORIO con vista", 1),
        ("Preventa modelo 1D-A en edificio Lunaria", 1),
        ("DEPARTAMENTO 3D EN VENTA", 3),
        ("Departamento en venta de 2 Habitaciones", 2),
        ("MONOAMBIENTE EN VENTA", 0),
        ("Mono ambiente amoblado", 0),
        ("Departamento en venta", None),
        ("Departamento en el piso 12 de 120 m2", None),
    ],
)
def test_dormitorios(texto: str, esperado: int | None) -> None:
    assert leer_dormitorios(texto)[0] == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "Departamentos de 1 y 2 dormitorios en preventa",
        "Deptos de 1, 2 y 3 dorm. en venta",
        "Monoambientes y departamentos de 1 dormitorio",
    ],
)
def test_varias_tipologias_no_se_adivinan(texto: str) -> None:
    assert leer_dormitorios(texto) == (None, True)


def test_monoambiente_es_cero_aunque_el_portal_diga_uno() -> None:
    # C21 carga el monoambiente como 1 dormitorio: el título manda y lo deja en 0 («mono»).
    assert leer("PREVENTA MONOAMBIENTE EN TORRE INVENTADA").dormitorios == 0


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Departamento en PRE VENTA", "preventa"),
        ("MONOAMBIENTE EN PRE-VENTA", "preventa"),
        ("Departamentos en Preventa, zona alta", "preventa"),
        ("Departamento en construcción, entrega 2028", "en_obra"),
        ("Departamento a estrenar en venta", "a_estrenar"),
        ("Departamento con entrega inmediata", "a_estrenar"),
        ("Departamento usado en buen estado", "usado"),
        ("Departamento en venta", None),
        ("Hermoso departamento con vista", None),
    ],
)
def test_etapa(texto: str, esperado: str | None) -> None:
    assert leer_etapa(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Preventa, entrega diciembre 2027", (2027, 12)),
        ("Entrega en Dic. 2027", (2027, 12)),
        ("ENTREGA: 06/2028", (2028, 6)),
        ("Entrega prevista para el primer semestre 2029", (2029, None)),
        ("Entrega 2028", (2028, None)),
        ("Entrega inmediata", (None, None)),
        ("Departamento en venta 2027", (None, None)),
    ],
)
def test_entrega(texto: str, esperado: tuple[int | None, int | None]) -> None:
    assert leer_entrega(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("DEPARTAMENTO EN VENTA - EDIFICIO LUNARIA", "LUNARIA"),
        ("Monoambiente en venta, Condominio Las Garzas Uno | zona alta", "Las Garzas Uno"),
        ("PREVENTA EDIFICIO ORBITA 2 | DEPARTAMENTO DE 1 DORMITORIO", "ORBITA 2"),
        ("MONOAMBIENTE EN VENTA EDIF. CUARZO AZUL, ZONA ALTA", "CUARZO AZUL"),
        ('DEPARTAMENTOS EN PREVENTA " EDIFICIO PALMERAL "', "PALMERAL"),
        ("Departamento a estrenar en Brisa Tower", "Brisa Tower"),
        ("Departamentos en preventa en Arce Residence", "Arce Residence"),
        ("TAPIOCA VERDE - Departamentos de 1 dormitorio en preventa", "TAPIOCA VERDE"),
        ("Departamento 2 dormitorios en Pre Venta – Quinoa90 – Segundo Anillo", "Quinoa90"),
        ("Departamento en venta - Condominio Cedro / zona alta - Av. Principal", "Cedro"),
        # Lo que no es nombre.
        ("DEPARTAMENTO EN VENTA - EQUIPETROL", None),
        ("Departamento en condominio cerrado con piscina", None),
        ("DEPARTAMENTO EN VENTA TORRE II PISO 4", None),
        ("Departamento de dos suites en venta", None),
        ("En Venta | Departamento de 2 dormitorios en zona norte", None),
        ("Departamento en venta", None),
    ],
)
def test_nombre(texto: str, esperado: str | None) -> None:
    assert leer_nombre(texto) == esperado


def test_nombre_normalizado() -> None:
    assert normalizar_nombre("Edificio Lunaria") == "lunaria"
    assert normalizar_nombre("TORRE  Cuarzó-Azul") == "cuarzo azul"
    assert normalizar_nombre("Condominio Las Garzas Uno") == "las garzas uno"
    assert normalizar_nombre("Edificio") is None
    assert normalizar_nombre(None) is None


def test_leer_junta_todo() -> None:
    lectura = leer("PREVENTA EDIFICIO ORBITA 2 | DEPARTAMENTO DE 2 DORMITORIOS, entrega junio 2028")
    assert (lectura.dormitorios, lectura.etapa, lectura.nombre) == (2, "preventa", "ORBITA 2")
    assert (lectura.entrega_anio, lectura.entrega_mes) == (2028, 6)
    assert leer(None) == leer("")


def test_un_lugar_no_es_nombre_de_edificio() -> None:
    lugares = frozenset({"loma inventada", "villa ficticia"})
    assert leer_nombre("Departamento en venta - Loma Inventada", lugares) is None
    assert leer_nombre("Departamento en venta - Villa Ficticia - Edificio Lunaria", lugares) == "Lunaria"
    assert leer_nombre("Departamento en venta - Loma Inventada") == "Loma Inventada"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Edificio de 18 pisos con piscina", 18),
        ("Torre inventada de 22 niveles. Piso 15.", 22),
        ("Departamento en el piso 15", None),
        ("Casa de 2 plantas en condominio", None),  # la unidad, no el edificio
        ("Edificio de 12 pisos; la torre B también tiene 9 pisos", None),  # dos cifras: no se elige
        ("Proyecto de 120 pisos", None),
    ],
)
def test_pisos(texto: str, esperado: int | None) -> None:
    assert leer_pisos(texto) == esperado


DESCRIPCION = """DEPARTAMENTO EN PRE VENTA, EDIFICIO FICTICIO UNO
Av. Inventada y calle Ficticia.
SUPERFICIE: 52 m2. PISO: 15.
ENTREGA DICIEMBRE 2027
Edificio de 20 pisos con piscina y área social.
Modelo A - Living comedor - Cocina equipada"""


def test_la_descripcion_da_etapa_entrega_nombre_y_pisos() -> None:
    lectura = leer_descripcion(DESCRIPCION)
    assert (lectura.etapa, lectura.nombre, lectura.pisos) == ("preventa", "FICTICIO UNO", 20)
    assert (lectura.entrega_anio, lectura.entrega_mes) == (2027, 12)
    # Los dormitorios de una descripción no se leen (suele hablar de varias unidades).
    assert lectura.dormitorios is None
    assert leer_descripcion(None) == leer_descripcion("")


@pytest.mark.parametrize(
    "texto",
    [
        "El proyecto que combina diseño y confort",
        "El edificio ofrecerá amenidades de primer nivel",
        "Un condominio tranquila y seguro",
        "Área living con balcón",
    ],
)
def test_en_la_descripcion_el_nombre_va_con_mayuscula(texto: str) -> None:
    assert leer_descripcion(texto).nombre is None


def test_en_la_descripcion_un_nombre_con_articulo_sirve() -> None:
    assert leer_descripcion("Ubicado en el Condominio Las Ficticias Moras").nombre == "Las Ficticias Moras"


def test_en_la_descripcion_un_tramo_suelto_no_es_nombre() -> None:
    assert leer_descripcion("Hermoso departamento - Cocina Italiana - Vista Linda").nombre is None
    assert leer_nombre("Departamento - Ficticio Uno") == "Ficticio Uno"
