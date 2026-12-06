"""``atlas cobertura`` y la clave ``cobertura`` de ``atlas.json``: esquema de las cifras, medición,
razón de orden de magnitud y contrato. Todo sintético: zonas, avisos y cifras inventados."""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest
import yaml

from atlas import cli, cobertura, corredores, web
from atlas.derivar import derivar
from datos_falsos import Escenario

RAIZ = Path(__file__).resolve().parents[1]
D0 = date(2026, 12, 1)

#: Cifras inventadas: un municipio ficticio con 10.000 m² de permisos al año y un censo de 40.000 m².
CIFRAS: dict[str, Any] = {
    "version": 1,
    "ambito_atlas": {
        "nombre": "Municipio Ficticio",
        "municipio_oficial": "Municipio Ficticio",
        "departamento": "Depto Uno",
        "zonas_portal": ["ZonaA", "ZonaC"],
    },
    "documentos": {
        "cuadro": {
            "titulo": "Cuadro inventado de permisos",
            "editor": "Instituto inventado",
            "url": "https://ejemplo.invalid/cuadro.xlsx",
            "pagina": None,
            "publicado": None,
            "consultado_el": "2026-12-05",
            "sha256": "0" * 64,
        },
        "nota": {
            "titulo": "Nota de prensa inventada",
            "editor": "Diario inventado",
            "url": "https://ejemplo.invalid/nota",
            "pagina": None,
            "publicado": None,
            "consultado_el": "2026-12-05",
        },
    },
    "cifras": {
        "permisos_2024": {
            "nombre": "Permisos del municipio ficticio, 2024",
            "valor": 10_000.0,
            "unidad": "m2",
            "magnitud": "flujo_anual",
            "periodo": "2024",
            "ambito": "Municipio Ficticio",
            "municipio": "Municipio Ficticio",
            "cubre": "Todo uso, todo trámite.",
            "preliminar": True,
            "comparar": True,
            "estado": "verificado",
            "verificado_el": "2026-12-05",
            "fuente": {"documento": "cuadro", "ubicacion": "hoja 1, celda B2"},
        },
        "permisos_otro_2024": {
            "nombre": "Permisos de otro municipio",
            "valor": 99_000.0,
            "unidad": "m2",
            "magnitud": "flujo_anual",
            "periodo": "2024",
            "ambito": "Otro",
            "municipio": "Otro",
            "cubre": "Todo uso.",
            "preliminar": False,
            "comparar": True,
            "estado": "verificado",
            "verificado_el": "2026-12-05",
            "fuente": {"documento": "cuadro", "ubicacion": "hoja 1, celda B3"},
        },
        "censo": {
            "nombre": "Censo inventado de obras",
            "valor": 40_000.0,
            "unidad": "m2",
            "magnitud": "stock",
            "periodo": "2024",
            "ambito": "Área metropolitana ficticia",
            "municipio": None,
            "cubre": "Obras de todo uso.",
            "preliminar": False,
            "comparar": True,
            "estado": "por_verificar",
            "verificado_el": None,
            "nota": "Leída en prensa.",
            "fuente": {"documento": "nota", "ubicacion": "párrafo 2"},
        },
    },
}


def _cifras(**cambios: Any) -> cobertura.Cobertura:
    datos = copy.deepcopy(CIFRAS)
    for clave, valor in cambios.items():
        datos["cifras"][clave] = valor
    datos["cifras"] = {k: v for k, v in datos["cifras"].items() if v is not None}
    return cobertura.Cobertura.model_validate(datos)


def _base(tmp_path: Path, filas: list[tuple[Any, ...]], extra: str | None = None) -> Path:
    """Una base mínima con ``meta`` y ``avisos_actuales`` (solo las columnas que se leen)."""
    ruta = tmp_path / "chica.duckdb"
    columnas = (
        "portal varchar, id_aviso varchar, operacion varchar, tipo varchar, estado varchar, departamento varchar, "
        "municipio varchar, etapa varchar, m2_construidos double, varias_tipologias boolean"
    )
    with duckdb.connect(str(ruta)) as con:
        con.execute("create table meta (clave varchar, valor varchar)")
        con.execute("insert into meta values ('fecha_datos', '2026-12-04'), ('ultima_corrida_completa', '2026-12-04')")
        con.execute(f"create table avisos_actuales ({columnas}{', ' + extra if extra else ''})")
        marcas = ", ".join("?" for _ in filas[0])
        con.executemany(f"insert into avisos_actuales values ({marcas})", filas)
    return ruta


def _aviso(i: int, etapa: str | None, m2: float | None, zona: str = "ZonaA", **extra: Any) -> tuple[Any, ...]:
    fila = {
        "portal": "c21",
        "id_aviso": str(i),
        "operacion": "venta",
        "tipo": "departamento",
        "estado": "activo",
        "departamento": "Depto Uno",
        "municipio": zona,
        "etapa": etapa,
        "m2": m2,
        "varias": False,
    } | extra
    return tuple(fila.values())


FILAS = [
    _aviso(1, "preventa", 50.0),
    _aviso(2, "preventa", 70.0, varias=True),
    _aviso(3, "en_obra", 80.0, zona="ZonaC"),
    _aviso(4, "a_estrenar", 100.0),
    _aviso(5, "a_estrenar", 150_000.0),  # m² imposible: cuenta el aviso, no los m²
    _aviso(6, "usado", 90.0),
    _aviso(7, None, 60.0),
    _aviso(8, "preventa", 55.0, zona="ZonaB"),  # fuera del ámbito
    _aviso(9, "preventa", 65.0, estado="retirado"),
    _aviso(10, "preventa", 45.0, operacion="alquiler"),
    _aviso(11, "preventa", None),
]


def test_la_configuracion_del_repo_cumple_el_esquema() -> None:
    datos = cobertura.cargar(RAIZ / "config" / "cobertura.yaml")
    assert datos.ambito_atlas.municipio_oficial == "Santa Cruz de la Sierra"
    comparables = [clave for clave, _ in datos.comparables()]
    # La primera es la de permisos verificada del municipio; los censos por verificar van después.
    assert comparables[0].startswith("permisos_scz_")
    assert datos.cifras[comparables[0]].estado == "verificado"
    for clave, cifra in datos.cifras.items():
        documento = datos.documentos[cifra.fuente.documento]
        assert documento.url.startswith("https://"), clave
        if cifra.estado == "verificado":
            assert cifra.fuente.ubicacion, clave
            assert cifra.verificado_el, clave
        elif cifra.valor is not None:
            assert cifra.nota, clave


@pytest.mark.parametrize(
    ("cambio", "mensaje"),
    [
        ({"valor": None}, "verificada tiene valor"),
        ({"verificado_el": None}, "cuándo se verificó"),
        ({"estado": "por_verificar", "verificado_el": None}, "por qué"),
        ({"fuente": {"documento": "inexistente", "ubicacion": "p. 1"}}, "no declarado"),
        ({"fuente": {"documento": "cuadro", "ubicacion": ""}}, "ubicacion"),
    ],
)
def test_el_esquema_exige_cita_y_estado(cambio: dict[str, Any], mensaje: str) -> None:
    cifra = {**CIFRAS["cifras"]["permisos_2024"], **cambio}
    with pytest.raises(ValueError, match=mensaje):
        _cifras(permisos_2024=cifra)


def test_medir_cuenta_solo_departamentos_nuevos_del_ambito(tmp_path: Path) -> None:
    oferta = cobertura.medir(_base(tmp_path, FILAS), _cifras().ambito_atlas)
    assert oferta.fecha == "2026-12-04"
    assert (oferta.unidades, oferta.m2) == (6, 50 + 70 + 80 + 100)
    assert oferta.por_etapa == {"preventa": (3, 120.0), "en_obra": (1, 80.0), "a_estrenar": (2, 100.0)}
    assert (oferta.unidades_sin_m2, oferta.sin_etapa, oferta.m2_sin_etapa, oferta.usados) == (2, 1, 60.0, 1)
    assert oferta.varias_tipologias == 1
    assert oferta.fuera_del_ambito == {"ZonaB": 1}
    assert (oferta.columna_duplicados, oferta.duplicados, oferta.portales) == (None, None, ["c21"])


def test_los_repetidos_entre_portales_cuentan_una_vez(tmp_path: Path) -> None:
    columna = "duplicado_de varchar"
    filas = [
        (*_aviso(1, "preventa", 50.0), None),
        (*_aviso(2, "preventa", 50.0, portal="otro"), "c21:1"),
        (*_aviso(3, "en_obra", 70.0, portal="otro"), None),
    ]
    oferta = cobertura.medir(_base(tmp_path, filas, extra=columna), _cifras().ambito_atlas)
    assert (oferta.unidades, oferta.m2, oferta.duplicados) == (2, 120.0, 1)
    assert oferta.columna_duplicados == columna.split()[0]
    assert oferta.portales == ["c21", "otro"]


def test_la_razon_es_de_orden_de_magnitud_y_se_explica(tmp_path: Path) -> None:
    oferta = cobertura.medir(_base(tmp_path, FILAS), _cifras().ambito_atlas)
    comparaciones, sin_comparable = cobertura.comparar(oferta, _cifras())
    assert sin_comparable is None
    # Solo las del municipio del ámbito (flujo) y los censos (stock); la verificada primero.
    assert [c.clave for c in comparaciones] == ["permisos_2024", "censo"]
    permisos, censo = comparaciones
    assert (permisos.razon, permisos.orden, permisos.meses) == (0.03, "≈ 1/30", 0.4)
    assert permisos.razon_con_sin_etapa == 0.036
    assert "No es un porcentaje de cobertura" in permisos.explicacion
    assert "preliminar" in permisos.explicacion
    assert "Si los 1 avisos sin etapa (60 m²)" in permisos.explicacion
    assert (censo.razon, censo.orden, censo.meses, censo.estado) == (0.0075, "≈ 1/100", None, "por_verificar")
    assert "Por verificar" in censo.explicacion
    assert "Los dos son stock" in censo.explicacion


def test_sin_cifra_comparable_lo_dice(tmp_path: Path) -> None:
    oferta = cobertura.medir(_base(tmp_path, FILAS), _cifras().ambito_atlas)
    solo_otro = _cifras(permisos_2024=None, censo=None)
    comparaciones, sin_comparable = cobertura.comparar(oferta, solo_otro)
    assert comparaciones == []
    assert sin_comparable is not None
    assert "No hay una cifra oficial comparable" in sin_comparable
    vacia = cobertura.Oferta(fecha="2026-12-04")
    comparaciones, _ = cobertura.comparar(vacia, _cifras())
    assert all(c.razon is None and "no ve m²" in c.explicacion for c in comparaciones)


@pytest.mark.parametrize(
    ("razon", "esperado"),
    [
        (0.040, "≈ 1/25"),
        (0.17, "≈ 1/5"),
        (0.018, "≈ 1/50"),
        (0.03, "≈ 1/30"),
        (0.0075, "≈ 1/100"),
        (0.0004, "≈ 1/1.000"),
        (0.5, "≈ 1/2"),
        (0.9, "≈ 1 vez"),
        (1.0, "≈ 1 vez"),
        (2.6, "≈ 3 veces"),
        (12.0, "≈ 10 veces"),
    ],
)
def test_orden(razon: float, esperado: str) -> None:
    assert cobertura.orden(razon) == esperado


def _escenario(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.tipo_cambio({D0: 12.03})
    avisos = [
        {"id": 1, "encabezado": "Preventa Torre Ficticia Uno, texto secreto", "m2_construidos": 60.0},
        {"id": 2, "encabezado": "Preventa Torre Ficticia Uno, texto secreto", "m2_construidos": 80.0, "este_m": 10.0},
        {"id": 3, "encabezado": "Departamento a estrenar, texto secreto", "m2_construidos": 90.0, "norte_m": 300.0},
        {"id": 4, "encabezado": "Departamento, texto secreto", "m2_construidos": 70.0, "norte_m": -300.0},
        {"id": 5, "encabezado": "Preventa, texto secreto", "zona": "ZonaB", "municipio": "ZonaB", "este_m": 5000.0},
    ]
    escenario.dia(D0, avisos)
    return escenario


def _exportar(tmp_path: Path, cifras: cobertura.Cobertura | None) -> dict[str, Any]:
    escenario = _escenario(tmp_path)
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    return web.exportar(base, corredores.cargar(escenario.config / "corredores.geojson"), cobertura=cifras)


def test_atlas_json_lleva_la_clave_cobertura(tmp_path: Path) -> None:
    datos = _exportar(tmp_path, _cifras())
    assert web.AtlasWeb.model_validate(datos)
    seccion = datos["cobertura"]
    # Con la base que escribe atlas derivar: dos en preventa, uno a estrenar, uno sin etapa, uno fuera.
    assert seccion["atlas"]["unidades"] == 3
    assert seccion["atlas"]["m2"] == 60 + 80 + 90
    assert seccion["atlas"]["por_etapa"] == {
        "a_estrenar": {"unidades": 1, "m2": 90},
        "preventa": {"unidades": 2, "m2": 140},
    }
    # La base de `atlas derivar` trae la columna `duplicado_de`: se descuenta (aquí, ninguno).
    assert (seccion["atlas"]["sin_etapa"], seccion["atlas"]["duplicados_descontados"]) == (1, 0)
    assert [c["cifra"] for c in seccion["comparaciones"]] == ["permisos_2024", "censo"]
    assert seccion["comparaciones"][0]["razon"] == 0.023
    assert {c["clave"] for c in seccion["cifras"]} == set(CIFRAS["cifras"])
    assert seccion["aviso"].startswith("Razón de orden de magnitud")
    assert "precio pedido, no de cierre" in seccion["aviso"]
    texto = json.dumps(seccion, ensure_ascii=False)
    assert "secreto" not in texto.lower()  # nada de los títulos
    # Sin cifras, la clave queda nula (es aditiva: el contrato sigue en 1).
    assert _exportar(tmp_path / "sin", None)["cobertura"] is None


def test_el_ejemplo_lleva_cobertura_rotulada() -> None:
    lista = corredores.cargar(RAIZ / "config" / "corredores.geojson")
    cifras = cobertura.cargar(RAIZ / "config" / "cobertura.yaml")
    datos = web.ejemplo(lista, cobertura=cifras)
    assert datos["cobertura"]["aviso"].startswith("EJEMPLO SINTÉTICO")
    assert datos["cobertura"]["atlas"]["portales"] == ["c21", "remax"]
    assert datos["cobertura"]["atlas"]["duplicados_descontados"] == datos["calidad"]["duplicados_entre_portales"] > 0
    assert datos["cobertura"]["comparaciones"]


def test_cli_cobertura(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ruta = tmp_path / "cobertura.yaml"
    ruta.write_text(yaml.safe_dump(CIFRAS, allow_unicode=True), encoding="utf-8")
    base = _base(tmp_path, FILAS)
    assert cli.main(["cobertura", "--cifras", str(ruta), "--duckdb", str(base)]) == 0
    texto = capsys.readouterr().out
    assert "Avisos: 6; m² construidos: 300" in texto
    assert "≈ 1/100" in texto
    assert "Fuera del ámbito (mismo departamento): ZonaB: 1" in texto
    assert "no marca repetidos" in texto
    assert cli.main(["cobertura", "--cifras", str(ruta)]) == 0
    assert "Sin base" in capsys.readouterr().out
    assert cli.main(["cobertura", "--cifras", str(tmp_path / "no.yaml")]) == 2
    assert cli.main(["cobertura", "--cifras", str(ruta), "--duckdb", str(tmp_path / "no.duckdb")]) == 2


def test_cli_exportar_web_con_y_sin_cobertura(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    escenario = _escenario(tmp_path)
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    (escenario.config / "cobertura.yaml").write_text(yaml.safe_dump(CIFRAS, allow_unicode=True), encoding="utf-8")
    salida = tmp_path / "atlas.json"
    argumentos = ["exportar-web", "--duckdb", str(base), "--salida", str(salida), "--config", str(escenario.config)]
    assert cli.main([*argumentos, "--sin-lote"]) == 0
    assert "Cobertura: 3 avisos nuevos en el ámbito; razones: permisos_2024 ≈ 1/40" in capsys.readouterr().out
    assert json.loads(salida.read_text(encoding="utf-8"))["cobertura"]["atlas"]["unidades"] == 3
    assert cli.main([*argumentos, "--sin-lote", "--sin-cobertura"]) == 0
    assert "Cobertura: sin config/cobertura.yaml" in capsys.readouterr().out
    assert json.loads(salida.read_text(encoding="utf-8"))["cobertura"] is None
