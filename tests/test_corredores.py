"""Corredores: punto en polígono, respaldo por etiqueta y polígonos borrador sin superposición."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from atlas.corredores import Corredor, DefinicionBorrador, asignar, borrador, cargar, de_geojson, escribir


def _cuadrado(lat: float, lon: float, lado: float) -> list[list[float]]:
    return [[lon, lat], [lon + lado, lat], [lon + lado, lat + lado], [lon, lat + lado], [lon, lat]]


def _coleccion() -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"id": "alfa", "nombre": "Alfa", "departamento": "Depto Uno", "etiquetas": ["ZonaA"]},
                # Cuadrado de 0,1° con un hueco en el centro.
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [_cuadrado(-10.0, -60.0, 0.1), _cuadrado(-9.96, -59.96, 0.02)],
                },
            },
            {
                "type": "Feature",
                "properties": {"id": "beta", "nombre": "Beta", "etiquetas": ["ZonaB"]},
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [[_cuadrado(-11.0, -61.0, 0.05)], [_cuadrado(-11.2, -61.2, 0.05)]],
                },
            },
        ],
    }


def test_punto_en_poligono_con_huecos_y_multipoligonos() -> None:
    alfa, beta = de_geojson(_coleccion())
    assert alfa.contiene(-9.99, -59.99)
    assert not alfa.contiene(-9.95, -59.95)  # en el hueco
    assert not alfa.contiene(-9.85, -59.95)  # afuera
    assert beta.contiene(-10.97, -60.97)
    assert beta.contiene(-11.17, -61.17)
    assert not beta.contiene(-11.1, -61.1)


def test_asignacion_por_poligono_y_etiqueta_como_respaldo() -> None:
    corredores = de_geojson(_coleccion())
    comun: dict[str, Any] = {"departamento": "Depto Uno", "zona": "ZonaA"}
    assert asignar(corredores, lat=-9.99, lon=-59.99, coordenada_util=True, **comun) == ("alfa", "poligono")
    # Coordenada buena pero fuera de todo polígono: el polígono manda, sin corredor.
    assert asignar(corredores, lat=-5.0, lon=-50.0, coordenada_util=True, **comun) == (None, None)
    # Coordenada sospechosa (un centroide): se usa la etiqueta del portal.
    assert asignar(corredores, lat=-10.97, lon=-60.97, coordenada_util=False, **comun) == ("alfa", "etiqueta")
    assert asignar(corredores, lat=None, lon=None, coordenada_util=False, **comun) == ("alfa", "etiqueta")
    # La etiqueta solo vale en el departamento del corredor.
    otro = {"departamento": "Depto Dos", "zona": "ZonaA"}
    assert asignar(corredores, lat=None, lon=None, coordenada_util=False, **otro) == (None, None)
    sin_depto = {"departamento": "Depto Dos", "zona": "ZonaB"}
    assert asignar(corredores, lat=None, lon=None, coordenada_util=False, **sin_depto) == ("beta", "etiqueta")


def _nube(
    etiqueta: str, lat: float, lon: float, n: int, radio: float, azar: random.Random
) -> list[tuple[str, float, float]]:
    return [(etiqueta, lat + azar.uniform(-radio, radio), lon + azar.uniform(-radio, radio)) for _ in range(n)]


def test_borrador_de_dos_zonas_vecinas_sin_superposicion(tmp_path: Path) -> None:
    azar = random.Random(7)
    puntos = (
        _nube("ZonaA", -10.000, -60.000, 300, 0.02, azar)
        + _nube("ZonaB", -10.000, -59.955, 300, 0.02, azar)
        + _nube("ZonaC", -10.050, -60.000, 100, 0.01, azar)
        # Un aviso suelto lejos: no arma un polígono propio.
        + [("ZonaA", -10.5, -60.5)]
    )
    definiciones = [
        DefinicionBorrador("a", "Zona A", "Depto Uno", "ZonaA"),
        DefinicionBorrador("b", "Zona B", "Depto Uno", "ZonaB"),
    ]

    coleccion = borrador(puntos, definiciones, fecha="2026-12-03")

    assert [f["properties"]["id"] for f in coleccion["features"]] == ["a", "b"]
    for feature in coleccion["features"]:
        assert feature["properties"]["estado"] == "borrador"
        assert feature["properties"]["fecha"] == "2026-12-03"
        assert feature["properties"]["metodo"]
    ruta = tmp_path / "corredores.geojson"
    escribir(ruta, coleccion)
    a, b = cargar(ruta)
    assert isinstance(a, Corredor)
    assert not a.contiene(-10.5, -60.5)
    dentro_a = [p for p in puntos if a.contiene(p[1], p[2])]
    dentro_b = [p for p in puntos if b.contiene(p[1], p[2])]
    # Nunca un punto en los dos; y cada polígono es mayormente de su zona.
    assert not set(dentro_a) & set(dentro_b)
    assert sum(p[0] == "ZonaA" for p in dentro_a) / len(dentro_a) > 0.8
    assert sum(p[0] == "ZonaB" for p in dentro_b) / len(dentro_b) > 0.8
    assert sum(p[0] == "ZonaA" for p in dentro_a) > 200
    # Ningún vértice es la coordenada de un aviso (ni redondeada a 4 decimales).
    redondeados = {(round(lon, 4), round(lat, 4)) for _, lat, lon in puntos}
    for feature in coleccion["features"]:
        for poligono in feature["geometry"]["coordinates"]:
            for anillo in poligono:
                assert anillo[0] == anillo[-1]
                assert all(len(str(v).split(".")[-1]) <= 4 for punto in anillo for v in punto)
                assert not {tuple(p) for p in anillo} & redondeados


def test_cargar_un_archivo_que_no_existe_es_vacio(tmp_path: Path) -> None:
    assert cargar(tmp_path / "no.geojson") == []
