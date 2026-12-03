"""Consultas del explorador local (``app/``) sobre ``datos.duckdb``, que se abre solo para leer.

Todo lo que el explorador muestra sale de aquí, sin Streamlit: se prueba con pytest sobre una base
sintética. Las cifras de USD/m² usan solo avisos ``apto_agregados`` y se ocultan con n < 5, igual
que ``oferta_corredor_mes``. Funciona con la base local (con coordenada exacta y título) y con la
pública (solo celda H3 de resolución 9).
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import duckdb
import h3

from atlas import corredores as corredores_mod
from atlas.corredores import CORREDORES_DEMO
from atlas.derivar import N_MINIMO

VARIABLE_ENTORNO = "ATLAS_DUCKDB"
#: Con datos más viejos que esto, el explorador avisa.
HORAS_VIGENCIA = 48.0
#: La captura corre en hora de Bolivia (UTC−4, sin horario de verano).
BOLIVIA = timezone(timedelta(hours=-4))

ETAPAS: dict[str, str] = {
    "preventa": "Preventa",
    "en_obra": "En obra",
    "a_estrenar": "A estrenar / entrega inmediata",
    "usado": "Usado",
    "sin_dato": "Sin dato",
}
DORMITORIOS: dict[str, str] = {
    "mono": "Monoambiente",
    "1": "1 dormitorio",
    "2": "2 dormitorios",
    "3": "3 dormitorios",
    "4+": "4 o más",
    "sin_dato": "Sin dato",
}
#: Etiquetas cortas, para botones y ejes.
ETAPAS_CORTAS: dict[str, str] = {**ETAPAS, "a_estrenar": "A estrenar"}
DORMITORIOS_CORTOS: dict[str, str] = {"mono": "Mono", "1": "1", "2": "2", "3": "3", "4+": "4+", "sin_dato": "Sin dato"}
NOMBRES_CORREDORES = {d.id: d.nombre for d in CORREDORES_DEMO}
#: Cortes fijos (avisos por hexágono) para el mapa: 1, 2–3, 4–6, 7–10, 11 o más.
CORTES_HEXAGONOS = (1, 3, 6, 10)


def tramo(n: int, cortes: Sequence[int] = CORTES_HEXAGONOS) -> int:
    """Índice del tramo de ``n`` (0 = el más bajo)."""
    return sum(n > c for c in cortes)


def tramos_texto(cortes: Sequence[int] = CORTES_HEXAGONOS) -> list[str]:
    """«1», «2 a 3», …, «11 o más»."""
    limites = [0, *cortes]
    textos = []
    for i, desde in enumerate(limites):
        desde += 1
        if i == len(cortes):
            textos.append(f"{desde} o más")
        else:
            hasta = limites[i + 1]
            textos.append(str(desde) if desde == hasta else f"{desde} a {hasta}")
    return textos


def nombre_corredor(id_corredor: str | None) -> str:
    if id_corredor is None:
        return "Sin corredor"
    return NOMBRES_CORREDORES.get(id_corredor, id_corredor)


# ---- Base y vigencia ------------------------------------------------------------------- #


def ruta_base(argv: Sequence[str], entorno: Mapping[str, str]) -> Path | None:
    """``--duckdb <ruta>`` (después de ``--`` en ``streamlit run``) o la variable ``ATLAS_DUCKDB``."""
    lector = argparse.ArgumentParser(add_help=False)
    lector.add_argument("--duckdb", type=Path, default=None)
    argumentos, _ = lector.parse_known_args(list(argv))
    if argumentos.duckdb is not None:
        return Path(argumentos.duckdb)
    valor = entorno.get(VARIABLE_ENTORNO)
    return Path(valor) if valor else None


def conectar(ruta: Path) -> duckdb.DuckDBPyConnection:
    """Solo lectura: el explorador nunca escribe en la base."""
    return duckdb.connect(str(ruta), read_only=True)


def _filas(con: duckdb.DuckDBPyConnection, sql: str, parametros: Sequence[Any] = ()) -> list[dict[str, Any]]:
    cursor = con.execute(sql, list(parametros))
    nombres = [d[0] for d in cursor.description or []]
    return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


def leer_meta(con: duckdb.DuckDBPyConnection) -> dict[str, str]:
    return {f["clave"]: f["valor"] for f in _filas(con, "select clave, valor from meta")}


def es_local(con: duckdb.DuckDBPyConnection) -> bool:
    """La base local trae la coordenada exacta; la pública no."""
    columnas = {f["column_name"] for f in _filas(con, "select column_name from (describe avisos_actuales)")}
    return {"lat", "lon"} <= columnas


@dataclass(frozen=True)
class Vigencia:
    fecha_datos: date | None
    horas: float | None

    @property
    def vencida(self) -> bool:
        return self.horas is None or self.horas > HORAS_VIGENCIA


def vigencia(meta: Mapping[str, str], ahora: datetime) -> Vigencia:
    """Horas desde el inicio del día de los datos (hora de Bolivia) hasta ``ahora``."""
    valor = meta.get("fecha_datos")
    if not valor:
        return Vigencia(None, None)
    fecha = date.fromisoformat(valor)
    inicio = datetime(fecha.year, fecha.month, fecha.day, tzinfo=BOLIVIA)
    return Vigencia(fecha, (ahora - inicio).total_seconds() / 3600)


# ---- Filtros ---------------------------------------------------------------------- #


@dataclass(frozen=True)
class Filtros:
    """Lo que se elige en el explorador. Una tupla vacía es «todos»."""

    operacion: str | None = "venta"
    tipos: tuple[str, ...] = ()
    dormitorios: tuple[str, ...] = ()
    etapas: tuple[str, ...] = ()
    corredores: tuple[str, ...] = ()
    m2: tuple[float, float] | None = None
    precio_usd: tuple[float, float] | None = None
    solo_activos: bool = True


def _en(columna: str, valores: Sequence[str]) -> tuple[str, list[Any]]:
    return f"{columna} in ({', '.join('?' for _ in valores)})", list(valores)


def donde(filtros: Filtros) -> tuple[str, list[Any]]:
    """Cláusula ``where`` (con parámetros) sobre ``avisos_actuales``."""
    partes: list[str] = []
    parametros: list[Any] = []

    def agregar(sql: str, valores: Sequence[Any] = ()) -> None:
        partes.append(sql)
        parametros.extend(valores)

    if filtros.solo_activos:
        agregar("estado = 'activo'")
    if filtros.operacion:
        agregar("operacion = ?", [filtros.operacion])
    if filtros.tipos:
        agregar(*_en("tipo", filtros.tipos))
    if filtros.dormitorios:
        agregar(*_en("coalesce(categoria_dormitorios, 'sin_dato')", filtros.dormitorios))
    if filtros.etapas:
        agregar(*_en("coalesce(etapa, 'sin_dato')", filtros.etapas))
    if filtros.corredores:
        agregar(*_en("corredor", filtros.corredores))
    if filtros.m2 is not None:
        agregar("m2_base between ? and ?", filtros.m2)
    if filtros.precio_usd is not None:
        agregar("precio_usd between ? and ?", filtros.precio_usd)
    return (" and ".join(partes) or "true"), parametros


def opciones(con: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    """Valores presentes en la base, para armar los filtros."""

    def distintos(columna: str) -> list[str]:
        sql = f"select distinct {columna} as v from avisos_actuales where {columna} is not null order by 1"
        return [f["v"] for f in _filas(con, sql)]

    return {"operacion": distintos("operacion"), "tipo": distintos("tipo"), "corredor": distintos("corredor")}


# ---- Mapa ------------------------------------------------------------------------- #

COLUMNAS_PUNTO = (
    "portal, id_aviso, url, tipo, operacion, corredor, zona, precio_usd, m2_base, usd_m2, apto_agregados, "
    "coalesce(categoria_dormitorios, 'sin_dato') as dormitorios, coalesce(etapa, 'sin_dato') as etapa, "
    "id_proyecto, h3_9"
)


def avisos(con: duckdb.DuckDBPyConnection, filtros: Filtros, *, con_privadas: bool) -> list[dict[str, Any]]:
    """Avisos filtrados; con ``con_privadas`` (base local) agrega coordenada y título."""
    columnas = COLUMNAS_PUNTO + (", lat, lon, encabezado, coordenada_util" if con_privadas else "")
    sql_donde, parametros = donde(filtros)
    return _filas(
        con, f"select {columnas} from avisos_actuales where {sql_donde} order by portal, id_aviso", parametros
    )


def hexagonos(con: duckdb.DuckDBPyConnection, filtros: Filtros) -> list[dict[str, Any]]:
    """Una fila por celda H3 de resolución 9 con n y la mediana de USD/m² (oculta con n < 5)."""
    sql_donde, parametros = donde(filtros)
    filas = _filas(
        con,
        f"""
        select h3_9, count(*) as n,
               count(*) filter (where apto_agregados) as n_precio,
               median(usd_m2) filter (where apto_agregados) as usd_m2_mediana
        from avisos_actuales where h3_9 is not null and {sql_donde}
        group by h3_9 order by h3_9
        """,
        parametros,
    )
    for fila in filas:
        if fila["n_precio"] < N_MINIMO:
            fila["usd_m2_mediana"] = None
        fila["contorno"] = [[round(lon, 6), round(lat, 6)] for lat, lon in h3.cell_to_boundary(fila["h3_9"])]
        fila["usd_m2_texto"] = (
            f"{fila['usd_m2_mediana']:,.0f}".replace(",", ".") if fila["usd_m2_mediana"] is not None else "n < 5"
        )
    return filas


def centro_de_celda(celda: str) -> tuple[float, float]:
    lat, lon = h3.cell_to_latlng(celda)
    return float(lat), float(lon)


# ---- Proyectos ---------------------------------------------------------------------- #

COLUMNAS_PROYECTO = (
    "id_proyecto, nombre, corredor, coalesce(etapa, 'sin_dato') as etapa, etapa_fuente, entrega_anio, entrega_mes, "
    "entrega_fuente, tipologias, unidades_anunciadas, unidades_disponibles, unidades_activas, m2_min, m2_max, "
    "usd_m2_mediana, n_precios, precio_usd_min, precio_usd_max, n_oficinas, primera_vez, ultima_vez, origen, "
    "nombre_repetido_lejos, url_ejemplo, h3_9"
)


def proyectos(
    con: duckdb.DuckDBPyConnection,
    *,
    corredores: Sequence[str] = (),
    etapas: Sequence[str] = (),
    minimo_avisos: int = 1,
    con_privadas: bool = False,
) -> list[dict[str, Any]]:
    """Proyectos con al menos ``minimo_avisos``, de más a menos avisos."""
    partes, parametros = ["unidades_anunciadas >= ?"], [minimo_avisos]
    if corredores:
        sql, valores = _en("corredor", corredores)
        partes.append(sql)
        parametros.extend(valores)
    if etapas:
        sql, valores = _en("coalesce(etapa, 'sin_dato')", etapas)
        partes.append(sql)
        parametros.extend(valores)
    columnas = COLUMNAS_PROYECTO + (", lat, lon, nombres_oficinas" if con_privadas else "")
    filas = _filas(
        con,
        f"select {columnas} from proyectos where {' and '.join(partes)} "
        "order by unidades_anunciadas desc, nombre, id_proyecto",
        parametros,
    )
    for fila in filas:
        if fila["n_precios"] < N_MINIMO:
            # La mediana de un proyecto se muestra igual (es un edificio, no un agregado de mercado),
            # pero se marca para que no se lea como cifra de zona.
            fila["usd_m2_nota"] = f"n = {fila['n_precios']}"
        else:
            fila["usd_m2_nota"] = ""
        if not con_privadas and fila["h3_9"]:
            fila["lat"], fila["lon"] = centro_de_celda(fila["h3_9"])
    return filas


def avisos_de_proyecto(con: duckdb.DuckDBPyConnection, id_proyecto: str, *, con_privadas: bool) -> list[dict[str, Any]]:
    """Los avisos de un proyecto, con el enlace a cada ficha original."""
    extra = ", a.encabezado" if con_privadas else ""
    return _filas(
        con,
        f"""
        select u.id_aviso, u.estado, u.en_ultima_completa,
               coalesce(u.categoria_dormitorios, 'sin_dato') as dormitorios,
               u.m2_construidos, u.precio, u.moneda, u.precio_usd, u.usd_m2,
               coalesce(u.etapa, 'sin_dato') as etapa, u.id_oficina, u.motivo_union,
               u.apto_agregados, u.primera_vez, u.ultima_vez, u.url{extra}
        from unidades_proyecto u
        join avisos_actuales a using (portal, id_aviso)
        where u.id_proyecto = ?
        order by u.precio_usd nulls last, u.id_aviso
        """,
        [id_proyecto],
    )


# ---- Corredores --------------------------------------------------------------------- #


@dataclass
class ResumenCorredor:
    """Lo que se compara de un corredor en un segmento y un rango de m²."""

    corredor: str
    n_avisos: int = 0
    n: int = 0
    usd_m2_mediana: float | None = None
    usd_m2_p10: float | None = None
    usd_m2_p90: float | None = None
    precio_usd_mediana: float | None = None
    m2_mediana: float | None = None
    dormitorios: dict[str, int] = field(default_factory=dict)
    etapas: dict[str, int] = field(default_factory=dict)

    @property
    def oculto(self) -> bool:
        return self.n < N_MINIMO


def comparar(con: duckdb.DuckDBPyConnection, filtros: Filtros, corredores: Sequence[str]) -> list[ResumenCorredor]:
    """Un resumen por corredor, con los mismos filtros (los corredores de ``filtros`` se ignoran)."""
    resumenes = []
    for id_corredor in corredores:
        propios = Filtros(**{**filtros.__dict__, "corredores": (id_corredor,)})
        sql_donde, parametros = donde(propios)
        total = _filas(
            con,
            f"""
            select count(*) as n_avisos,
                   count(*) filter (where apto_agregados) as n,
                   quantile_cont(usd_m2, 0.5) filter (where apto_agregados) as usd_m2_mediana,
                   quantile_cont(usd_m2, 0.1) filter (where apto_agregados) as usd_m2_p10,
                   quantile_cont(usd_m2, 0.9) filter (where apto_agregados) as usd_m2_p90,
                   quantile_cont(precio_usd, 0.5) filter (where apto_agregados) as precio_usd_mediana,
                   quantile_cont(m2_base, 0.5) filter (where apto_agregados) as m2_mediana
            from avisos_actuales where {sql_donde}
            """,
            parametros,
        )[0]
        resumen = ResumenCorredor(corredor=id_corredor, n_avisos=total["n_avisos"], n=total["n"])
        if not resumen.oculto:
            for clave in ("usd_m2_mediana", "usd_m2_p10", "usd_m2_p90", "precio_usd_mediana", "m2_mediana"):
                setattr(resumen, clave, total[clave])
        for columna, destino in (("categoria_dormitorios", resumen.dormitorios), ("etapa", resumen.etapas)):
            for fila in _filas(
                con,
                f"select coalesce({columna}, 'sin_dato') as k, count(*) as n from avisos_actuales "
                f"where {sql_donde} group by 1 order by 1",
                parametros,
            ):
                destino[fila["k"]] = fila["n"]
        resumenes.append(resumen)
    return resumenes


def mezcla(resumenes: Sequence[ResumenCorredor], atributo: str, etiquetas: Mapping[str, str]) -> list[dict[str, Any]]:
    """Filas ``categoría → participación por corredor`` (0 a 1) para un gráfico de barras agrupadas.

    ``etiquetas`` da el orden y el nombre de cada categoría. Un corredor con menos de 5 avisos no
    muestra su mezcla (queda en ``None``).
    """
    filas = []
    for clave, etiqueta in etiquetas.items():
        fila: dict[str, Any] = {"categoria": etiqueta}
        for r in resumenes:
            conteos: dict[str, int] = getattr(r, atributo)
            total = sum(conteos.values())
            fila[nombre_corredor(r.corredor)] = conteos.get(clave, 0) / total if total >= N_MINIMO else None
        filas.append(fila)
    return filas


def contornos_corredores(ruta: Path) -> list[dict[str, Any]]:
    """Contorno exterior de cada polígono de ``config/corredores.geojson``, en (lon, lat), para dibujarlo."""
    return [
        {"id": c.id, "nombre": c.nombre, "estado": c.estado, "contorno": [[lon, lat] for lat, lon in exterior]}
        for c in corredores_mod.cargar(ruta)
        for exterior, _ in c.poligonos
    ]
