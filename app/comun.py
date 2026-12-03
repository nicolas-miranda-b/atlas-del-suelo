"""Lo común a las páginas del explorador: la base, las consultas con caché, colores y leyendas.

Las consultas abren la base, leen y la cierran (en Windows una conexión abierta impediría que
``atlas derivar`` la reemplace). La caché se invalida sola cuando cambia el archivo.
"""

from __future__ import annotations

import html
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pydeck as pdk
import streamlit as st

from atlas import explorador
from atlas.explorador import Filtros, ResumenCorredor

#: Etapa → color (RGB). Las tres primeras son los tres primeros colores categóricos de la paleta de
#: referencia (validados de a pares también para daltonismo); usado y sin dato van en grises.
COLORES_ETAPA: dict[str, tuple[int, int, int]] = {
    "preventa": (37, 125, 224),
    "en_obra": (244, 114, 48),
    "a_estrenar": (0, 184, 148),
    "usado": (102, 102, 102),
    "sin_dato": (194, 194, 194),
}
#: Rampa secuencial de un solo tono (azul), de poco a mucho.
RAMPA = ((182, 213, 248), (132, 185, 243), (81, 156, 237), (37, 125, 224), (23, 87, 172))
#: Colores de los dos corredores comparados (A, B): los dos primeros categóricos.
COLORES_SERIE = ("#257de0", "#f47230")


class Base:
    """La base elegida y su versión (fecha de modificación), que entra en la clave de la caché."""

    def __init__(self, ruta: Path) -> None:
        self.ruta = str(ruta)
        self.version = ruta.stat().st_mtime_ns

    @property
    def meta(self) -> dict[str, str]:
        return _meta(self.ruta, self.version)

    @property
    def local(self) -> bool:
        return _local(self.ruta, self.version)

    @property
    def fecha_corte(self) -> str:
        return self.meta.get("fecha_datos", "sin fecha")

    def opciones(self) -> dict[str, list[str]]:
        return _opciones(self.ruta, self.version)

    def avisos(self, filtros: Filtros) -> list[dict[str, Any]]:
        return _avisos(self.ruta, self.version, filtros, self.local)

    def hexagonos(self, filtros: Filtros) -> list[dict[str, Any]]:
        return _hexagonos(self.ruta, self.version, filtros)

    def proyectos(self, corredores: tuple[str, ...], etapas: tuple[str, ...], minimo: int) -> list[dict[str, Any]]:
        return _proyectos(self.ruta, self.version, corredores, etapas, minimo, self.local)

    def avisos_de_proyecto(self, id_proyecto: str) -> list[dict[str, Any]]:
        return _avisos_de_proyecto(self.ruta, self.version, id_proyecto, self.local)

    def comparar(self, filtros: Filtros, corredores: tuple[str, ...]) -> list[ResumenCorredor]:
        return _comparar(self.ruta, self.version, filtros, corredores)


def base() -> Base:
    """La base de ``-- --duckdb <ruta>`` o de ``ATLAS_DUCKDB``; si no hay, explica y corta."""
    ruta = explorador.ruta_base(sys.argv[1:], os.environ)
    if ruta is None or not ruta.is_file():
        st.error(
            "Abrí el explorador con `streamlit run app/Inicio.py -- --duckdb <ruta a datos.duckdb>` "
            f"o con la variable `{explorador.VARIABLE_ENTORNO}`. La base se genera con `atlas derivar`.",
            title="No encuentro la base" + (f" {ruta}" if ruta else ""),
            icon=":material/database:",
        )
        st.stop()
    return Base(ruta)


@st.cache_data(ttl=600, show_spinner=False)
def _meta(ruta: str, version: int) -> dict[str, str]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.leer_meta(con)


@st.cache_data(ttl=600, show_spinner=False)
def _local(ruta: str, version: int) -> bool:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.es_local(con)


@st.cache_data(ttl=600, show_spinner=False)
def _opciones(ruta: str, version: int) -> dict[str, list[str]]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.opciones(con)


@st.cache_data(ttl=600, show_spinner=False, max_entries=50)
def _avisos(ruta: str, version: int, filtros: Filtros, local: bool) -> list[dict[str, Any]]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.avisos(con, filtros, con_privadas=local)


@st.cache_data(ttl=600, show_spinner=False, max_entries=50)
def _hexagonos(ruta: str, version: int, filtros: Filtros) -> list[dict[str, Any]]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.hexagonos(con, filtros)


@st.cache_data(ttl=600, show_spinner=False, max_entries=50)
def _proyectos(
    ruta: str, version: int, corredores: tuple[str, ...], etapas: tuple[str, ...], minimo: int, local: bool
) -> list[dict[str, Any]]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.proyectos(con, corredores=corredores, etapas=etapas, minimo_avisos=minimo, con_privadas=local)


@st.cache_data(ttl=600, show_spinner=False, max_entries=100)
def _avisos_de_proyecto(ruta: str, version: int, id_proyecto: str, local: bool) -> list[dict[str, Any]]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.avisos_de_proyecto(con, id_proyecto, con_privadas=local)


@st.cache_data(ttl=600, show_spinner=False, max_entries=50)
def _comparar(ruta: str, version: int, filtros: Filtros, corredores: tuple[str, ...]) -> list[ResumenCorredor]:
    with explorador.conectar(Path(ruta)) as con:
        return explorador.comparar(con, filtros, corredores)


# ---- Cabecera y piezas de página ------------------------------------------------------- #


def cabecera(datos: Base) -> None:
    """El aviso que va en todas las páginas: precio pedido, fuente, fecha y vigencia."""
    meta = datos.meta
    tc = meta.get("tipo_cambio_bob_por_usd")
    cambio = (
        f" Bolivianos a dólares con el tipo de cambio oficial del BCB ({numero(float(tc), 2)} Bs/USD)." if tc else ""
    )
    st.info(
        f"Fuente: {meta.get('fuente', 'sin dato')}. Datos al {datos.fecha_corte}.{cambio} "
        "Cifras con menos de 5 avisos, ocultas.",
        title=meta.get("aviso", "Precio pedido, no de cierre."),
        icon=":material/info:",
    )
    vigencia = explorador.vigencia(meta, datetime.now(UTC))
    if vigencia.vencida:
        horas = f"{vigencia.horas:,.0f} h".replace(",", ".") if vigencia.horas is not None else "sin fecha"
        st.warning(
            f"La captura más reciente en esta base es del {datos.fecha_corte} ({horas}). "
            "Regenerala con `atlas derivar` después de actualizar el repositorio de datos.",
            title="Datos con más de 48 horas",
            icon=":material/schedule:",
        )
    if datos.local:
        st.caption(":material/lock: Base local: lleva la coordenada exacta y el título de cada aviso. No se publica.")


RUTA_CORREDORES = Path(__file__).resolve().parents[1] / "config" / "corredores.geojson"


@st.cache_data(ttl=600, show_spinner=False)
def _contornos(ruta: str, version: int) -> list[dict[str, Any]]:
    return explorador.contornos_corredores(Path(ruta))


def capa_corredores() -> list[pdk.Layer]:
    """Contorno de los corredores (``config/corredores.geojson`` del repositorio), si existe."""
    if not RUTA_CORREDORES.is_file():
        return []
    contornos = _contornos(str(RUTA_CORREDORES), RUTA_CORREDORES.stat().st_mtime_ns)
    return [
        pdk.Layer(
            "PathLayer",
            [{**c, "contorno": [*c["contorno"], c["contorno"][0]]} for c in contornos],
            get_path="contorno",
            get_color=[71, 71, 71],
            width_min_pixels=2,
            pickable=False,
            id="corredores",
        )
    ]


def numero(valor: float | None, decimales: int = 0, prefijo: str = "") -> str:
    """Número con punto de miles, como se escribe en Bolivia."""
    if valor is None:
        return "—"
    texto = f"{valor:,.{decimales}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{prefijo}{texto}"


def leyenda(items: Sequence[tuple[str, tuple[int, int, int]]]) -> None:
    """Leyenda de colores: muestra + texto (el texto va en tinta normal, no en el color)."""
    partes = [
        f'<span style="display:inline-flex;align-items:center;gap:6px;margin-right:16px">'
        f'<span style="width:12px;height:12px;border-radius:50%;background:rgb{color}"></span>'
        f"{html.escape(texto)}</span>"
        for texto, color in items
    ]
    if RUTA_CORREDORES.is_file():
        partes.append(
            '<span style="display:inline-flex;align-items:center;gap:6px">'
            '<span style="width:18px;height:0;border-top:2px solid rgb(71,71,71)"></span>'
            "Corredores (borrador)</span>"
        )
    st.html(f'<div style="font-size:0.85rem;line-height:1.8">{"".join(partes)}</div>')


def leyenda_etapas(conteos: Mapping[str, int] | None = None) -> None:
    items = []
    for clave, color in COLORES_ETAPA.items():
        texto = explorador.ETAPAS[clave]
        if conteos is not None:
            texto += f" ({conteos.get(clave, 0)})"
        items.append((texto, color))
    leyenda(items)


def vista_inicial(puntos: Sequence[tuple[float, float]], zoom: float = 12) -> pdk.ViewState:
    """Centrada en la mediana de los puntos (lat, lon); Santa Cruz de la Sierra si no hay puntos."""
    if not puntos:
        return pdk.ViewState(latitude=-17.78, longitude=-63.18, zoom=11)
    lats = sorted(p[0] for p in puntos)
    lons = sorted(p[1] for p in puntos)
    return pdk.ViewState(latitude=lats[len(lats) // 2], longitude=lons[len(lons) // 2], zoom=zoom)


def etapa_corta(clave: str | None) -> str:
    return explorador.ETAPAS_CORTAS.get(clave or "sin_dato", clave or "Sin dato")


def dormitorios_corto(clave: str | None) -> str:
    return explorador.DORMITORIOS_CORTOS.get(clave or "sin_dato", clave or "Sin dato")


def etiqueta_etapa(clave: str | None) -> str:
    return explorador.ETAPAS.get(clave or "sin_dato", clave or "Sin dato")


def etiqueta_dormitorios(clave: str | None) -> str:
    return explorador.DORMITORIOS.get(clave or "sin_dato", clave or "Sin dato")
