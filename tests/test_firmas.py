"""Nombres de personas en las descripciones: se van el del asesor y las firmas; lo del inmueble queda.

Todos los nombres son inventados («Persona Inventada», «Ana Ficticia»); ninguno sale de un aviso.
"""

from __future__ import annotations

import pytest

from atlas.fichas import descripcion_saneada
from atlas.firmas import Persona

ASESOR = Persona.de_textos(["Persona Segunda"], ["Inventada", "Ficticia"])


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        # Rol y nombre, con o sin calificativo, título y signos.
        ("Agente Persona Inventada", None),
        ("Agente: Persona Inventada\nExcelente ubicación", "Excelente ubicación"),
        ("Asesora inmobiliaria Persona de la Inventada", None),
        ("Asesor: Lic. Persona S. Inventada", None),
        (
            "Con patio. Su asesora Persona Inventada le muestra el departamento",
            "Con patio. Su asesora le muestra el departamento",
        ),
        # Nombre y marca o rol.
        ("Terraza\nPersona Inventada | Century 21 Ejemplo", "Terraza"),
        ("Persona Inventada – Century 21 Ejemplo", None),
        ("Persona Inventada - Asesor C21 Ejemplo", None),
        ("Terraza\nPersona Inventada\nBroker Persona | Century 21 Ejemplo", "Terraza"),
        ("Century 21 Ejemplo\nPersona Inventada", "Century 21 Ejemplo"),
        # Contacto y nombre: con un nombre de pila conocido, o con un teléfono en el renglón.
        ("Horarios de informes y visitas: Ana Ficticia", "Horarios de informes y visitas"),
        ("Terraza\nConsultas y visitas: Lic. Ana Ficticia", "Terraza"),
        ("Agenda tu visita\nAna Ficticia", "Agenda tu visita"),
        ("Terraza\nPersona Inventada 70000001", "Terraza"),
        ("Contacto Persona Inventada, cel. 70000001", None),
    ],
)
def test_las_firmas_se_quitan(texto: str, esperado: str | None) -> None:
    assert descripcion_saneada(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        # Lugares con nombre de persona.
        "Av. Ana Ficticia casi 4to anillo",
        "Informes en calle Ana Ficticia 123",
        "Visitas: Edificio Ana Ficticia, piso 3",
        "Contacto: San Martín esquina Beni",
        # Palabras de un rol que hablan del inmueble o de nadie.
        "Mesa ejecutiva Italiana",
        "Corredor Equipetrol Norte",
        "Consultá con tu asesor. Excelente Ubicación",
        "ASESORA DISPONIBLE PARA VISITAS",
        "Contactar al asesor para visitas",
        # Junto a la marca, lo que no es una persona.
        "Edificio Ficticio Nueve\nCentury 21 Ejemplo",
        "Equipetrol Norte\nCentury 21 Ejemplo",
        "Departamento cerca de Santa Cruz | Century 21",
        "Century 21 Ejemplo",
        "Dos Dormitorios\nAgenda tu visita",
        "Torre Ficticia Uno\nAgenda tu visita",
    ],
)
def test_lo_que_describe_el_inmueble_queda(texto: str) -> None:
    assert descripcion_saneada(texto) == texto


def test_un_edificio_con_telefono_en_el_renglon_queda() -> None:
    assert descripcion_saneada("Torre Ficticia 70000001") == "Torre Ficticia"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        # En cualquier parte, sin mirar mayúsculas ni tildes, con segundo nombre o inicial.
        ("PERSONA INVENTADA les ofrece este departamento", "les ofrece este departamento"),
        ("Hoy hay visitas con persona segunda inventada ficticia", "Hoy hay visitas con"),
        ("Pregunte por Persona S. Inventada hoy", "Pregunte por hoy"),
        ("Mi nombre es Persona y te espero", "Mi nombre es y te espero"),
        ("Escribí a Persona: 70000001", None),
        # Ni un lugar ni una palabra suelta que coincide con parte del nombre.
        ("Calle Persona Inventada 123", "Calle Persona Inventada 123"),
        ("Fachada inventada por el arquitecto", "Fachada inventada por el arquitecto"),
        ("Una persona por dormitorio", "Una persona por dormitorio"),
    ],
)
def test_el_nombre_del_asesor_se_borra_del_texto(texto: str, esperado: str | None) -> None:
    assert descripcion_saneada(texto, ASESOR) == esperado


def test_del_nombre_completo_la_primera_palabra_es_de_pila() -> None:
    persona = Persona.de_textos([], ["Inventada"], ["Persona de la Inventada"])
    assert (persona.pila, persona.apellidos) == (frozenset({"persona"}), frozenset({"inventada"}))
    assert not Persona.de_textos([], [])
