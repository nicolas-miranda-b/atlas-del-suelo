"""Agrupación en proyectos y registro curado, con avisos y edificios inventados."""

from __future__ import annotations

import random
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from atlas.proyectos import (
    AvisoAgrupable,
    Grupo,
    Registro,
    agrupar,
    cargar_registro,
    distancia_m,
    ficha,
)

LAT0, LON0 = -10.0, -60.0
METRO_LAT = 1 / 111_320


def _aviso(
    i: int,
    *,
    norte_m: float = 0.0,
    este_m: float = 0.0,
    nombre: str | None = None,
    oficina: str | None = "1",
    usd_m2: float | None = 1500.0,
    candidato: bool = True,
    util: bool = True,
    corredor: str | None = "alfa",
) -> AvisoAgrupable:
    return AvisoAgrupable(
        clave=f"c21:{i}",
        candidato=candidato,
        coordenada_util=util,
        lat=LAT0 + norte_m * METRO_LAT,
        lon=LON0 + este_m * METRO_LAT,
        nombre=nombre,
        id_oficina=oficina,
        usd_m2=usd_m2,
        corredor=corredor,
        primera_vez=date(2026, 12, 3),
    )


def _proyectos(agrupacion: Any) -> dict[str, list[str]]:
    return {g.nombre_norm + ("*" if g.nombre_repetido_lejos else ""): sorted(g.miembros) for g in agrupacion.grupos}


def test_distancia() -> None:
    assert distancia_m(LAT0, LON0, LAT0 + 100 * METRO_LAT, LON0) == pytest.approx(100, rel=0.01)


def test_mismo_edificio_se_une_aunque_lo_publiquen_dos_oficinas() -> None:
    avisos = [_aviso(1, nombre="Lunaria", oficina="1"), _aviso(2, norte_m=12, nombre="Edificio LUNARIA", oficina="2")]
    agrupacion = agrupar(avisos)
    assert _proyectos(agrupacion) == {"lunaria": ["c21:1", "c21:2"]}
    assert set(agrupacion.grupos[0].miembros.values()) == {"nombre"}
    assert agrupacion.grupos[0].id_proyecto.startswith("p-")


def test_edificios_vecinos_con_nombres_distintos_no_se_unen() -> None:
    avisos = [_aviso(1, nombre="Lunaria"), _aviso(2, norte_m=15, nombre="Cuarzo Azul")]
    assert _proyectos(agrupar(avisos)) == {"lunaria": ["c21:1"], "cuarzo azul": ["c21:2"]}


def test_aviso_sin_nombre_se_une_por_oficina_y_precio_compatible() -> None:
    avisos = [
        _aviso(1, nombre="Lunaria", oficina="7"),
        _aviso(2, este_m=20, oficina="7", usd_m2=1600.0),  # misma oficina, precio compatible
        _aviso(3, este_m=-20, oficina="7", usd_m2=3000.0),  # misma oficina, precio que no cuadra
        _aviso(4, norte_m=-20, oficina="8", usd_m2=1500.0),  # otra oficina
    ]
    agrupacion = agrupar(avisos)
    assert _proyectos(agrupacion) == {"lunaria": ["c21:1", "c21:2"]}
    assert agrupacion.grupos[0].miembros == {"c21:1": "nombre", "c21:2": "oficina"}
    assert agrupacion.sin_asignar == {"c21:3": "sin_nombre", "c21:4": "sin_nombre"}


def test_un_aviso_sin_nombre_no_junta_dos_nombres() -> None:
    avisos = [
        _aviso(1, nombre="Lunaria"),
        _aviso(2, este_m=30),  # entre los dos, de la misma oficina
        _aviso(3, este_m=60, nombre="Cuarzo Azul"),
    ]
    proyectos = _proyectos(agrupar(avisos))
    assert proyectos["lunaria"][0] == "c21:1"
    assert proyectos["cuarzo azul"][-1] == "c21:3"
    assert sum(len(v) for v in proyectos.values()) == 3


def test_avisos_sin_nombre_quedan_sin_asignar_aunque_esten_juntos() -> None:
    agrupacion = agrupar([_aviso(1), _aviso(2, norte_m=5)])
    assert agrupacion.grupos == []
    assert agrupacion.sin_asignar == {"c21:1": "sin_nombre", "c21:2": "sin_nombre"}


def test_coordenada_sospechosa_queda_sin_asignar() -> None:
    avisos = [_aviso(1, nombre="Lunaria"), _aviso(2, nombre="Lunaria", util=False), _aviso(3, candidato=False)]
    agrupacion = agrupar(avisos)
    assert _proyectos(agrupacion) == {"lunaria": ["c21:1"]}
    assert agrupacion.sin_asignar == {"c21:2": "coordenada_sospechosa", "c21:3": "no_es_candidato"}


def test_mismo_nombre_lejos_no_se_une_y_se_marca() -> None:
    avisos = [_aviso(1, nombre="Lunaria"), _aviso(2, norte_m=600, nombre="Lunaria"), _aviso(3, nombre="Lunaria")]
    agrupacion = agrupar(avisos)
    assert sorted(len(g.miembros) for g in agrupacion.grupos) == [1, 2]
    assert all(g.nombre_repetido_lejos for g in agrupacion.grupos)
    assert len({g.id_proyecto for g in agrupacion.grupos}) == 2


def test_agrupar_es_determinista() -> None:
    avisos = [_aviso(i, norte_m=i * 7 % 50, este_m=i * 13 % 40, nombre=["Lunaria", None][i % 2]) for i in range(30)]
    primero = agrupar(avisos)
    mezclados = avisos[:]
    random.Random(3).shuffle(mezclados)
    segundo = agrupar(mezclados)
    assert [(g.id_proyecto, g.miembros) for g in primero.grupos] == [
        (g.id_proyecto, g.miembros) for g in segundo.grupos
    ]
    assert primero.sin_asignar == segundo.sin_asignar


# ---- Registro curado -------------------------------------------------------------- #

FUENTE = {"fuente": "https://ejemplo.invalid/lunaria", "fecha": "2026-12-03"}


def _registro(**cambios: Any) -> Registro:
    proyecto = {"id": "lunaria", "nombre": "Edificio Lunaria", "alias": ["Lunaria Plaza"], **cambios}
    return Registro.model_validate({"version": 1, "proyectos": [proyecto]}).validar_cruces()


def test_el_registro_manda_sobre_lo_automatico() -> None:
    registro = _registro(
        corredor="alfa",
        avisos_unir=["c21:4"],
        avisos_separar=["c21:5"],
        etapa={"valor": "en_obra", **FUENTE},
        entrega={"anio": 2028, "mes": 6, **FUENTE},
        pisos={"valor": 20, **FUENTE},
    )
    avisos = [
        _aviso(1, nombre="Lunaria"),
        _aviso(2, norte_m=600, nombre="Lunaria Plaza"),  # lejos y con un alias: el registro los une
        _aviso(3, norte_m=300, nombre="Lunaria", corredor="beta"),  # en otro corredor: no
        _aviso(4, nombre="Otro Nombre", util=False),  # coordenada sospechosa, pero el registro lo pide
        _aviso(5, este_m=10, nombre="Lunaria"),  # el registro lo separa
    ]
    agrupacion = agrupar(avisos, registro)
    grupos = {g.id_proyecto: g for g in agrupacion.grupos}
    curado = grupos["r-lunaria"]
    assert curado.origen == "registro"
    assert curado.miembros == {"c21:1": "nombre", "c21:2": "nombre", "c21:4": "registro"}
    assert not curado.nombre_repetido_lejos
    otro = next(g for g in agrupacion.grupos if g.id_proyecto != "r-lunaria")
    assert sorted(otro.miembros) == ["c21:3"]
    assert agrupacion.sin_asignar == {"c21:5": "separado_por_registro"}

    filas = [_fila(c, etapa="preventa", etapa_por="regla") for c in curado.miembros]
    resultado = ficha(curado, filas)
    assert (resultado["nombre"], resultado["etapa"], resultado["etapa_fuente"]) == (
        "Edificio Lunaria",
        "en_obra",
        "registro",
    )
    assert (resultado["entrega_anio"], resultado["entrega_mes"], resultado["entrega_fuente"]) == (2028, 6, "registro")
    assert resultado["pisos"] == 20
    assert resultado["entrega_url"] == "https://ejemplo.invalid/lunaria"
    assert resultado["registro_fecha"] == date(2026, 12, 3)


@pytest.mark.parametrize(
    "cambios",
    [
        {"etapa": {"valor": "preventa", "fecha": "2026-12-03"}},  # sin fuente
        {"etapa": {"valor": "preventa", "fuente": "no es una url", "fecha": "2026-12-03"}},
        {"etapa": {"valor": "vendido", **FUENTE}},
        {"pisos": {"valor": 0, **FUENTE}},
        {"avisos_unir": ["123456"]},  # sin portal
        {"campo_inventado": 1},
        {"id": "Con Mayúsculas"},
    ],
)
def test_registro_invalido(cambios: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _registro(**cambios)


def test_un_nombre_en_dos_proyectos_del_registro_es_un_error() -> None:
    datos = {
        "proyectos": [
            {"id": "uno", "nombre": "Lunaria"},
            {"id": "dos", "nombre": "Otro", "alias": ["Edificio Lunaria"]},
        ]
    }
    with pytest.raises(ValueError, match="nombre:lunaria"):
        Registro.model_validate(datos).validar_cruces()


def test_el_registro_del_repositorio_y_su_ejemplo_son_validos(tmp_path: Path) -> None:
    ruta = Path(__file__).resolve().parents[1] / "config" / "proyectos.yaml"
    assert cargar_registro(ruta).proyectos == []
    # El ejemplo comentado, descomentado, también valida.
    texto = ruta.read_text(encoding="utf-8")
    ejemplo = "\n".join(linea.removeprefix("# ") for linea in texto.splitlines() if re.match(r"#\s{3}", linea))
    registro = Registro.model_validate(yaml.safe_load(ejemplo)).validar_cruces()
    assert [p.id for p in registro.proyectos] == ["edificio-ejemplo"]
    assert cargar_registro(tmp_path / "no-existe.yaml").proyectos == []


# ---- Ficha ---------------------------------------------------------------------- #


def _fila(clave: str, **cambios: Any) -> dict[str, Any]:
    fila: dict[str, Any] = {
        "id_aviso": clave.split(":")[1],
        "nombre_extraido": "Lunaria",
        "corredor": "alfa",
        "etapa": None,
        "etapa_por": None,
        "entrega_anio": None,
        "entrega_mes": None,
        "entrega_por": None,
        "categoria_dormitorios": "1",
        "m2_construidos": 50.0,
        "apto_agregados": True,
        "usd_m2": 1500.0,
        "precio_usd": 75000.0,
        "id_oficina": "1",
        "nombre_oficina": "Oficina Inventada",
        "coordenada_util": True,
        "lat": LAT0,
        "lon": LON0,
        "estado": "activo",
        "en_ultima_completa": True,
        "primera_vez": date(2026, 12, 3),
        "ultima_vez": date(2026, 12, 3),
        "url": f"https://ejemplo.invalid/{clave}",
    }
    return {**fila, **cambios}


def test_ficha_de_proyecto_automatico() -> None:
    grupo = Grupo(id_proyecto="p-1", nombre_norm="lunaria", origen="automatico", miembros={})
    filas = [
        _fila(
            "c21:1",
            categoria_dormitorios="mono",
            m2_construidos=35.0,
            usd_m2=1700.0,
            etapa="preventa",
            etapa_por="regla",
        ),
        _fila(
            "c21:2",
            m2_construidos=55.0,
            usd_m2=1500.0,
            etapa="preventa",
            etapa_por="modelo",
            entrega_anio=2028,
            entrega_mes=None,
            entrega_por="regla",
        ),
        _fila("c21:3", categoria_dormitorios="2", m2_construidos=80.0, usd_m2=1400.0, id_oficina="12"),
        _fila("c21:4", categoria_dormitorios=None, apto_agregados=False, estado="ausente", en_ultima_completa=False),
    ]
    resultado = ficha(grupo, filas)
    assert resultado["tipologias"] == "mono: 1 · 1: 1 · 2: 1 · sin_dato: 1"
    assert (resultado["n_mono"], resultado["n_1d"], resultado["n_2d"]) == (1, 1, 1)
    assert (resultado["m2_min"], resultado["m2_max"]) == (35.0, 80.0)
    assert resultado["usd_m2_mediana"] == 1500.0
    assert resultado["n_precios"] == 3
    assert (resultado["unidades_anunciadas"], resultado["unidades_disponibles"]) == (4, 3)
    assert (resultado["etapa"], resultado["etapa_fuente"]) == ("preventa", "encabezado")
    assert (resultado["entrega_anio"], resultado["entrega_mes"], resultado["entrega_avisos"]) == (2028, None, 1)
    assert (resultado["oficinas"], resultado["n_oficinas"]) == ("1, 12", 2)
    assert resultado["h3_9"] is not None


def test_mismo_nombre_a_menos_de_150_m_se_une_y_otro_lugar_no_se_marca() -> None:
    avisos = [
        _aviso(1, nombre="Lunaria", oficina="1"),
        _aviso(2, norte_m=110, nombre="Lunaria", oficina="2"),  # el mismo edificio, ubicado distinto
        _aviso(3, norte_m=60, oficina="3"),  # sin nombre, de otra oficina: no se une
        _aviso(4, norte_m=9000, nombre="Lunaria"),  # otra ciudad o barrio: otro edificio
    ]
    agrupacion = agrupar(avisos)
    assert sorted(sorted(g.miembros) for g in agrupacion.grupos) == [["c21:1", "c21:2"], ["c21:4"]]
    assert not any(g.nombre_repetido_lejos for g in agrupacion.grupos)
    assert agrupacion.sin_asignar == {"c21:3": "sin_nombre"}


def test_sin_nombre_por_oficina_solo_hasta_40_m() -> None:
    avisos = [_aviso(1, nombre="Lunaria"), _aviso(2, norte_m=80)]
    assert agrupar(avisos).sin_asignar == {"c21:2": "sin_nombre"}
