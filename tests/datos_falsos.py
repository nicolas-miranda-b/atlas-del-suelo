"""Capas normalizadas sintéticas para probar las derivadas.

Escribe ``avistamientos/``, ``versiones/``, ``corridas/`` y ``tipo_cambio/`` en una carpeta de datos y
``versiones_privadas/`` en una carpeta privada, con los esquemas reales de la normalización. **Todo
es inventado**: ids, títulos, coordenadas (alrededor de un punto que no corresponde a ningún aviso
real), oficinas y precios.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from atlas import almacen, tipo_cambio
from atlas.normalizar import (
    ESQUEMA_AVISTAMIENTOS,
    ESQUEMA_VERSIONES,
    ESQUEMA_VERSIONES_PRIVADAS,
    celda_h3,
    ruta_capa,
)

LAT0, LON0 = -10.0, -60.0
METRO = 1 / 111_320

#: Lo que lleva un aviso si la prueba no dice otra cosa.
BASE: dict[str, Any] = {
    "operacion": "venta",
    "operacion_portal": "venta",
    "tipo": "departamento",
    "tipo_portal": "departamento",
    "precio": 80_000.0,
    "moneda": "USD",
    "precio_oculto": False,
    "m2_construidos": 50.0,
    "dormitorios": 1,
    "departamento": "Depto Uno",
    "municipio": "ZonaA",
    "zona": "ZonaA",
    "calidad_geo": "ok",
    "calle_oculta": False,
    "id_oficina": "1",
    "encabezado": "Departamento inventado en venta",
    "nombre_oficina": "Oficina Inventada",
    "norte_m": 0.0,
    "este_m": 0.0,
}


def _hash(huella: tuple[Any, ...]) -> str:
    return hashlib.sha256(repr(huella).encode()).hexdigest()[:16]


def _escribir(ruta: Path, filas: list[dict[str, Any]], esquema: pa.Schema) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(filas, schema=esquema), ruta)


class Escenario:
    """Días de captura inventados. Cada :meth:`dia` escribe lo que la normalización escribiría."""

    def __init__(self, raiz: Path) -> None:
        self.datos = raiz / "datos"
        self.privado = raiz / "privado"
        self.config = raiz / "config"
        self.config.mkdir(parents=True, exist_ok=True)
        self._ultimas: dict[tuple[str, str], tuple[Any, ...]] = {}
        self._corridas: dict[date, list[dict[str, Any]]] = {}

    def dia(self, fecha: date, avisos: list[dict[str, Any]], *, completa: bool = True, portal: str = "c21") -> None:
        """Un día de un portal. Varios portales el mismo día comparten el archivo de corridas, como en el crudo."""
        corrida = f"corrida-{fecha.isoformat()}" if portal == "c21" else f"corrida-{portal}-{fecha.isoformat()}"
        avistamientos, versiones, privadas = [], [], []
        for aviso in avisos:
            a = {**BASE, **aviso}
            id_aviso = str(a["id"])
            lat, lon = LAT0 + a["norte_m"] * METRO, LON0 + a["este_m"] * METRO
            precio = None if a["precio_oculto"] else a["precio"]
            huella = tuple(sorted((k, str(v)) for k, v in a.items()))
            comun = {"fecha": fecha, "portal": portal, "id_aviso": id_aviso}
            avistamientos.append(
                {
                    **comun,
                    "operacion": a["operacion"],
                    "hash_listado": _hash(huella),
                    "hash_contenido": _hash(huella),
                    "precio": precio,
                    "moneda": a["moneda"],
                    "id_corrida": corrida,
                }
            )
            if self._ultimas.get((portal, id_aviso)) != huella:
                self._ultimas[(portal, id_aviso)] = huella
                versiones.append(
                    {
                        **comun,
                        **{k: a.get(k) for k in ESQUEMA_VERSIONES.names if k in a},
                        "precio": precio,
                        "hash_contenido": _hash(huella),
                        "receta_hash": "prueba",
                        "h3_9": celda_h3(lat, lon, a["calidad_geo"]),
                        "url": a.get("url") or f"https://ejemplo.invalid/aviso/{id_aviso}",
                        "id_corrida": corrida,
                    }
                )
                privadas.append(
                    {
                        **comun,
                        "hash_contenido": _hash(huella),
                        "lat": lat if a["calidad_geo"] != "sin_coordenada" else None,
                        "lon": lon if a["calidad_geo"] != "sin_coordenada" else None,
                        "calle": "Calle Inventada 123",
                        "encabezado": a["encabezado"],
                        "precio_portal": a["precio"],
                        "nombre_oficina": a["nombre_oficina"],
                    }
                )
        _escribir(ruta_capa(self.datos, "avistamientos", portal, fecha), avistamientos, ESQUEMA_AVISTAMIENTOS)
        _escribir(ruta_capa(self.datos, "versiones", portal, fecha), versiones, ESQUEMA_VERSIONES)
        _escribir(ruta_capa(self.privado, "versiones_privadas", portal, fecha), privadas, ESQUEMA_VERSIONES_PRIVADAS)
        instante = datetime(fecha.year, fecha.month, fecha.day, 10, tzinfo=UTC)
        fila_corrida = dict.fromkeys(almacen.ESQUEMA_CORRIDAS.names) | {
            "corrida_id": corrida,
            "portal": portal,
            "fecha": fecha,
            "inicio": instante,
            "fin": instante,
            "estado": "ok" if completa else "parcial",
            "completa": completa,
            "particion_escrita": True,
            "campos_descartados": [],
            "operaciones": [],
        }
        del_dia = [f for f in self._corridas.get(fecha, []) if f["portal"] != portal] + [fila_corrida]
        self._corridas[fecha] = del_dia
        _escribir(almacen.ruta_corridas(self.datos, fecha), del_dia, almacen.ESQUEMA_CORRIDAS)

    def tipo_cambio(self, valores: dict[date, float]) -> None:
        cotizaciones = [tipo_cambio.Cotizacion(f, None, None, v) for f, v in sorted(valores.items())]
        tipo_cambio.guardar(self.datos, cotizaciones, "prueba")

    def corredor(self, id_corredor: str = "alfa", lado_m: float = 2000.0, etiqueta: str = "ZonaA") -> None:
        """Un corredor cuadrado centrado en el punto de referencia."""
        d = lado_m / 2 * METRO
        anillo = [
            [LON0 - d, LAT0 - d],
            [LON0 + d, LAT0 - d],
            [LON0 + d, LAT0 + d],
            [LON0 - d, LAT0 + d],
            [LON0 - d, LAT0 - d],
        ]
        coleccion = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "id": id_corredor,
                        "nombre": id_corredor.title(),
                        "estado": "borrador",
                        "departamento": "Depto Uno",
                        "etiquetas": [etiqueta],
                    },
                    "geometry": {"type": "Polygon", "coordinates": [anillo]},
                }
            ],
        }

        (self.config / "corredores.geojson").write_text(json.dumps(coleccion), encoding="utf-8")
