"""Corredores de varias ciudades (``docs/metodo.md`` §26): etiquetas de los dos portales juntas, borradores
que no pisan los ya dibujados, la misma etiqueta en dos departamentos y ``atlas.json`` con departamento y
ciudad. Todo inventado: coordenadas alrededor de puntos que no son de ningún aviso real."""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import h3
import pytest

from atlas import cli, corredores, web
from atlas.corredores import Corredor, DefinicionBorrador, asignar, borrador, completar, de_geojson, escribir
from atlas.derivar import derivar
from datos_falsos import LAT0, LON0, METRO, Escenario

RAIZ = Path(__file__).resolve().parents[1]
Punto = tuple[str, float, float]


def _nube(etiqueta: str, lat: float, lon: float, n: int, radio: float, azar: random.Random) -> list[Punto]:
    return [(etiqueta, lat + azar.uniform(-radio, radio), lon + azar.uniform(-radio, radio)) for _ in range(n)]


def _celdas(corredor: Corredor, resolucion: int = 9) -> set[str]:
    return {
        c
        for exterior, _ in corredor.poligonos
        for c in h3.h3shape_to_cells(h3.LatLngPoly(exterior[:-1]), resolucion)
        if corredor.contiene(*h3.cell_to_latlng(c))
    }


# ---- Borrador -------------------------------------------------------------------------------- #


def test_las_etiquetas_de_los_dos_portales_cuentan_juntas() -> None:
    """C21 dice «Norte» y RE/MAX «Barrio X» para el mismo lugar; al lado, «Otra» tiene más que cada una."""
    azar = random.Random(11)
    mezcla = (
        _nube("Norte", -10.0, -60.0, 120, 0.012, azar)
        + _nube("Barrio X", -10.0, -60.0, 120, 0.012, azar)
        + _nube("Otra", -10.0, -60.0, 150, 0.012, azar)
    )
    solo_c21 = [DefinicionBorrador("n", "Norte", "Depto", "Norte")]
    juntas = [DefinicionBorrador("n", "Norte (Ciudad)", "Depto", "Norte", ("Barrio X",), "Ciudad")]

    # Cada etiqueta por separado pierde casi todas las celdas contra «Otra»; juntas, las ganan.
    por_separado = de_geojson(borrador(mezcla, solo_c21, fecha="2026-12-05"))
    coleccion = borrador(mezcla, juntas, fecha="2026-12-05")
    (unido,) = de_geojson(coleccion)
    dentro = sum(unido.contiene(lat, lon) for _, lat, lon in mezcla)
    assert dentro > 0.6 * len(mezcla)
    assert dentro > 2 * sum(c.contiene(lat, lon) for c in por_separado for _, lat, lon in mezcla)

    propiedades = coleccion["features"][0]["properties"]
    assert propiedades["etiquetas"] == ["Norte", "Barrio X"]
    assert propiedades["ciudad"] == "Ciudad"
    assert "«Norte» o «Barrio X»" in propiedades["metodo"]
    assert unido.ciudad == "Ciudad"
    assert unido.etiquetas == ("Norte", "Barrio X")


def test_un_borrador_nuevo_no_pisa_un_corredor_ya_dibujado() -> None:
    """La zona nueva rodea a un corredor que ya existe: queda con un hueco, nunca encima."""
    azar = random.Random(5)
    puntos = _nube("Nueva", -10.0, -60.0, 900, 0.03, azar)
    lado = 0.008
    existente = de_geojson(
        {
            "features": [
                {
                    "type": "Feature",
                    "properties": {"id": "vieja", "nombre": "Vieja", "departamento": "Depto", "etiquetas": ["Vieja"]},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [-60.0 - lado, -10.0 - lado],
                                [-60.0 + lado, -10.0 - lado],
                                [-60.0 + lado, -10.0 + lado],
                                [-60.0 - lado, -10.0 + lado],
                                [-60.0 - lado, -10.0 - lado],
                            ]
                        ],
                    },
                }
            ]
        }
    )
    definicion = [DefinicionBorrador("nueva", "Nueva", "Depto", "Nueva")]

    sin_reserva = de_geojson(borrador(puntos, definicion, fecha="2026-12-05"))[0]
    coleccion = borrador(puntos, definicion, fecha="2026-12-05", reservados=existente)
    (nueva,) = de_geojson(coleccion)
    assert sin_reserva.contiene(-10.0, -60.0)  # sin reservar, la zona nueva tapa a la vieja
    assert not nueva.contiene(-10.0, -60.0)
    # Ningún punto del corredor viejo queda en el nuevo (salvo, a lo sumo, una astilla de unos 40 m en el
    # borde: el viejo es un cuadrado dibujado a mano, no hexágonos).
    paso, borde = lado / 20, 0.0004
    grilla = [
        (-10.0 + i * paso, -60.0 + j * paso)
        for i in range(-20, 21)
        for j in range(-20, 21)
        if max(abs(i), abs(j)) * paso <= lado - borde
    ]
    assert not any(nueva.contiene(lat, lon) for lat, lon in grilla)
    assert nueva.contiene(-10.0, -60.02)  # y sigue alrededor
    assert any(huecos for _, huecos in nueva.poligonos)
    assert "Fuera de los corredores ya dibujados" in coleccion["features"][0]["properties"]["metodo"]


def _puntos_de_dos_departamentos(azar: random.Random) -> dict[str, list[Punto]]:
    return {
        "Depto Uno": _nube("Norte", -10.0, -60.0, 200, 0.01, azar) + _nube("Oeste", -10.0, -60.04, 200, 0.01, azar),
        "Depto Dos": _nube("Norte", -12.0, -62.0, 200, 0.01, azar) + _nube("Barrio Y", -12.0, -62.0, 50, 0.01, azar),
    }


DEFINICIONES = (
    DefinicionBorrador("norte-uno", "Norte", "Depto Uno", "Norte"),
    DefinicionBorrador("oeste-uno", "Oeste", "Depto Uno", "Oeste", ciudad="Ciudad Uno"),
    DefinicionBorrador("norte-dos", "Norte (Ciudad Dos)", "Depto Dos", "Norte", ("Barrio Y",), "Ciudad Dos"),
)


def test_completar_conserva_lo_dibujado_y_agrega_lo_que_falta(tmp_path: Path) -> None:
    azar = random.Random(3)
    puntos = _puntos_de_dos_departamentos(azar)
    pedidos: list[str] = []

    def de(departamento: str) -> list[Punto]:
        pedidos.append(departamento)
        return puntos[departamento]

    # Primero solo «norte-uno» (como los corredores de la demo); después se agregan los otros dos.
    primero, nuevos = completar(None, DEFINICIONES[:1], de, fecha="2026-12-03")
    assert nuevos == ["norte-uno"]
    ruta = tmp_path / "corredores.geojson"
    escribir(ruta, primero)
    linea_vieja = ruta.read_text(encoding="utf-8").splitlines()[1]

    pedidos.clear()
    segundo, nuevos = completar(json.loads(ruta.read_text(encoding="utf-8")), DEFINICIONES, de, fecha="2026-12-05")
    assert nuevos == ["oeste-uno", "norte-dos"]
    assert pedidos == ["Depto Uno", "Depto Dos"]
    escribir(ruta, segundo)
    lineas = ruta.read_text(encoding="utf-8").splitlines()
    # El corredor que ya estaba queda byte a byte igual (salvo la coma de la lista).
    assert lineas[1].rstrip(",") == linea_vieja.rstrip(",")
    lista = corredores.cargar(ruta)
    assert [c.id for c in lista] == ["norte-uno", "oeste-uno", "norte-dos"]
    assert [(c.departamento, c.ciudad) for c in lista] == [
        ("Depto Uno", None),
        ("Depto Uno", "Ciudad Uno"),
        ("Depto Dos", "Ciudad Dos"),
    ]
    assert {f["properties"]["fecha"] for f in segundo["features"][1:]} == {"2026-12-05"}
    # Ningún par de corredores comparte una celda.
    celdas = [_celdas(c) for c in lista]
    assert all(not (a & b) for i, a in enumerate(celdas) for b in celdas[i + 1 :])

    # Correr de nuevo no cambia nada ni lee la base.
    pedidos.clear()
    tercero, nuevos = completar(segundo, DEFINICIONES, de, fecha="2026-12-06")
    assert (tercero, nuevos, pedidos) == (segundo, [], [])

    # Rehacer uno deja los demás tal cual.
    rehecho, nuevos = completar(segundo, DEFINICIONES[2:], de, fecha="2026-12-07", rehacer=True)
    assert nuevos == ["norte-dos"]
    assert rehecho["features"][:2] == segundo["features"][:2]
    assert rehecho["features"][2]["properties"]["fecha"] == "2026-12-07"


def test_la_misma_etiqueta_en_dos_departamentos() -> None:
    azar = random.Random(4)
    puntos = _puntos_de_dos_departamentos(azar)
    coleccion, _ = completar(None, DEFINICIONES, lambda d: puntos[d], fecha="2026-12-05")
    lista = de_geojson(coleccion)

    def por_etiqueta(departamento: str, zona: str) -> tuple[str | None, str | None]:
        return asignar(lista, lat=None, lon=None, coordenada_util=False, departamento=departamento, zona=zona)

    assert por_etiqueta("Depto Uno", "Norte") == ("norte-uno", "etiqueta")
    assert por_etiqueta("Depto Dos", "Norte") == ("norte-dos", "etiqueta")
    assert por_etiqueta("Depto Dos", "Barrio Y") == ("norte-dos", "etiqueta")
    assert por_etiqueta("Depto Uno", "Barrio Y") == (None, None)
    # Con coordenada buena manda el polígono, diga lo que diga el departamento del aviso.
    en_dos = asignar(lista, lat=-12.0, lon=-62.0, coordenada_util=True, departamento="Depto Uno", zona="Norte")
    assert en_dos == ("norte-dos", "poligono")


# ---- Los corredores del repositorio ---------------------------------------------------------- #


def test_los_corredores_del_repo_coinciden_con_las_definiciones_y_no_se_superponen() -> None:
    lista = corredores.cargar(RAIZ / "config" / "corredores.geojson")
    definiciones = {d.id: d for d in corredores.DEFINICIONES}
    assert len(definiciones) == len(corredores.DEFINICIONES)
    assert [c.id for c in lista] == list(definiciones)
    for corredor in lista:
        definicion = definiciones[corredor.id]
        assert corredor.estado == "borrador"
        assert (corredor.nombre, corredor.departamento) == (definicion.nombre, definicion.departamento)
        assert corredor.etiquetas == definicion.etiquetas
        assert corredor.ciudad == definicion.ciudad
    # Los tres de la demo no llevan ciudad (no se tocaron); los propuestos, sí.
    assert [c.ciudad is None for c in lista] == [d in corredores.CORREDORES_DEMO for d in corredores.DEFINICIONES]
    assert {c.departamento for c in lista} == {"Santa Cruz", "La Paz", "Cochabamba"}
    celdas = {c.id: _celdas(c) for c in lista}
    for i, a in enumerate(lista):
        assert celdas[a.id], a.id
        for b in lista[i + 1 :]:
            assert not celdas[a.id] & celdas[b.id], (a.id, b.id)
    # Vértices de hexágonos a 4 decimales, nada más fino.
    texto = (RAIZ / "config" / "corredores.geojson").read_text(encoding="utf-8")
    for feature in json.loads(texto)["features"]:
        for poligono in feature["geometry"]["coordinates"]:
            for anillo in poligono:
                assert all(round(v, 4) == v for punto in anillo for v in punto)


def test_cada_corredor_queda_en_su_departamento() -> None:
    """Un control grueso: el centro de cada corredor cae cerca de la capital de su departamento."""
    capitales = {"Santa Cruz": (-17.78, -63.18), "La Paz": (-16.50, -68.13), "Cochabamba": (-17.39, -66.16)}
    for corredor in corredores.cargar(RAIZ / "config" / "corredores.geojson"):
        exterior = corredor.poligonos[0][0]
        lat = sum(p[0] for p in exterior) / len(exterior)
        lon = sum(p[1] for p in exterior) / len(exterior)
        capital = capitales[corredor.departamento or ""]
        assert abs(lat - capital[0]) < 0.15, corredor.id
        assert abs(lon - capital[1]) < 0.15, corredor.id


# ---- atlas.json -------------------------------------------------------------------------------- #

D = [date(2026, 12, 1) + timedelta(days=i) for i in range(4)]
ESTE_DOS = 30_000.0  # metros al este del punto de referencia: el corredor del otro departamento


def _cuadrado(id_corredor: str, departamento: str, ciudad: str | None, este_m: float, etiqueta: str) -> dict[str, Any]:
    d = 1000 * METRO
    lon0 = LON0 + este_m * METRO
    anillo = [
        [lon0 - d, LAT0 - d],
        [lon0 + d, LAT0 - d],
        [lon0 + d, LAT0 + d],
        [lon0 - d, LAT0 + d],
        [lon0 - d, LAT0 - d],
    ]
    propiedades: dict[str, Any] = {
        "id": id_corredor,
        "nombre": id_corredor.title(),
        "estado": "borrador",
        "departamento": departamento,
        "etiquetas": [etiqueta],
    }
    if ciudad:
        propiedades["ciudad"] = ciudad
    return {"type": "Feature", "properties": propiedades, "geometry": {"type": "Polygon", "coordinates": [anillo]}}


def _escenario_dos_ciudades(tmp_path: Path) -> tuple[Escenario, Path]:
    escenario = Escenario(tmp_path)
    coleccion = {
        "type": "FeatureCollection",
        "features": [
            _cuadrado("alfa", "Depto Uno", None, 0.0, "ZonaA"),
            _cuadrado("beta", "Depto Dos", "Ciudad Dos", ESTE_DOS, "Norte"),
        ],
    }
    (escenario.config / "corredores.geojson").write_text(json.dumps(coleccion), encoding="utf-8")
    escenario.tipo_cambio({D[0]: 12.03})
    uno = [{"id": i, "este_m": 10.0 * i, "precio": 80_000.0 + 1000 * i} for i in range(6)]
    dos = [
        {
            "id": 100 + i,
            "este_m": ESTE_DOS + 10.0 * i,
            "departamento": "Depto Dos",
            "municipio": "Norte",
            "zona": "Norte",
            "precio": 60_000.0 + 1000 * i,
        }
        for i in range(6)
    ]
    # Un «departamento» de 25 dormitorios: un edificio entero mal rotulado.
    edificio = {**dos[0], "id": 200, "dormitorios": 25, "m2_construidos": 900.0, "precio": 900_000.0}
    for dia in D:
        escenario.dia(dia, [*uno, *dos, edificio])
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    return escenario, base


def test_atlas_json_con_corredores_de_dos_departamentos(tmp_path: Path) -> None:
    escenario, base = _escenario_dos_ciudades(tmp_path)
    datos = web.exportar(base, corredores.cargar(escenario.config / "corredores.geojson"))
    assert web.AtlasWeb.model_validate(datos)
    assert [(c["id"], c["departamento"], c["ciudad"]) for c in datos["corredores"]] == [
        ("alfa", "Depto Uno", None),
        ("beta", "Depto Dos", "Ciudad Dos"),
    ]
    por_corredor = {c: [u for u in datos["unidades"] if u["c"] == c] for c in ("alfa", "beta")}
    assert (len(por_corredor["alfa"]), len(por_corredor["beta"])) == (6, 7)
    # Los dormitorios imposibles van sin dato (el contrato admite hasta 10).
    assert sorted(u["d"] for u in por_corredor["beta"] if u["d"] is None or u["d"] > 1) == [None]
    oferta = {o["c"]: o for o in datos["oferta_corredor"]}
    assert set(oferta) == {"alfa", "beta"}
    assert oferta["alfa"]["um2_p50"] > oferta["beta"]["um2_p50"] > 0


def test_cli_exportar_web_por_departamento(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    escenario, base = _escenario_dos_ciudades(tmp_path)
    salida = tmp_path / "web" / "atlas.json"
    comun = ["exportar-web", "--duckdb", str(base), "--salida", str(salida), "--config", str(escenario.config)]
    assert cli.main([*comun, "--departamento", "Depto Dos"]) == 0
    datos = json.loads(salida.read_text(encoding="utf-8"))
    assert [c["id"] for c in datos["corredores"]] == ["beta"]
    assert {u["c"] for u in datos["unidades"]} == {"beta"}
    assert {o["c"] for o in datos["oferta_corredor"]} == {"beta"}
    assert "Corredores: 1" in capsys.readouterr().out


def test_cli_corredores_borrador_agrega_sin_tocar_lo_que_hay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    escenario, base = _escenario_dos_ciudades(tmp_path)
    salida = escenario.config / "corredores.geojson"
    antes = corredores.cargar(salida)
    # Las definiciones del repo son de Santa Cruz, La Paz y Cochabamba: en esta base no hay avisos de esos
    # departamentos, así que no sale ningún borrador nuevo y lo que hay queda igual.
    assert cli.main(["corredores-borrador", "--duckdb", str(base), "--salida", str(salida)]) == 0
    assert corredores.cargar(salida) == antes
    assert "nuevos: ninguno" in capsys.readouterr().out
    assert cli.main(["corredores-borrador", "--duckdb", str(base), "--salida", str(salida), "--departamento", "X"]) == 2


def test_siglas_del_ejemplo_sin_repetir() -> None:
    ids = [d.id for d in corredores.DEFINICIONES]
    siglas = web.siglas_ejemplo(ids)
    assert siglas["equipetrol"] == ("equ", "E")
    assert siglas["zona-norte"] == ("zon", "Z")
    assert siglas["urubo"] == ("uru", "U")
    assert len({p for p, _ in siglas.values()}) == len({s for _, s in siglas.values()}) == len(ids)


def test_el_ejemplo_con_varias_ciudades() -> None:
    lista = corredores.cargar(RAIZ / "config" / "corredores.geojson")
    datos = web.ejemplo(lista)
    ids = [p["id"] for p in datos["proyectos"]]
    assert len(ids) == len(set(ids))
    nombres = [p["nombre"] for p in datos["proyectos"]]
    assert len(nombres) == len(set(nombres))
    assert {c["departamento"] for c in datos["corredores"]} == {"Santa Cruz", "La Paz", "Cochabamba"}
    assert {u["c"] for u in datos["unidades"]} == {c.id for c in lista}


def test_la_cobertura_del_ejemplo_cuenta_solo_su_departamento() -> None:
    """La cobertura es de Santa Cruz: las unidades inventadas de La Paz y Cochabamba no suman."""
    from atlas import cobertura

    lista = corredores.cargar(RAIZ / "config" / "corredores.geojson")
    cifras = cobertura.cargar(RAIZ / "config" / "cobertura.yaml")
    datos = web.ejemplo(lista, cobertura=cifras)
    del_ambito = {c.id for c in lista if c.departamento == cifras.ambito_atlas.departamento}
    assert del_ambito == {"equipetrol", "zona-norte", "urubo", "zona-oeste"}
    nuevas = [u for u in datos["unidades"] if u["c"] in del_ambito and u["e"] in ("preventa", "en_obra", "a_estrenar")]
    assert datos["cobertura"]["atlas"]["unidades"] == len(nuevas)
