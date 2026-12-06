"""Derivadas: de las capas normalizadas a ``datos.duckdb``, recalculado entero en cada corrida.

Lee ``avistamientos/``, ``versiones/``, ``corridas/`` y ``tipo_cambio/`` de la carpeta de datos y
``versiones_privadas/`` y ``fichas/`` (si las hay) de la carpeta privada, y escribe una base DuckDB con:

* ``avisos_actuales``: una fila por aviso con su última versión, estado de ciclo
  (``activo | ausente | retirado``), precio en USD con el tipo de cambio del BCB del último día en
  que se vio, USD/m², dormitorios corregidos (monoambiente = ``mono``), lo leído del título y de la
  descripción de la ficha (en RE/MAX, el título también sale de la ficha), banderas de calidad,
  corredor y proyecto;
* ``episodios``: tramos de presencia de cada aviso (se corta tras 3 corridas completas sin verlo);
* ``historial_precios``: cada cambio de precio o de moneda, en la moneda del aviso; un salto de precio
  en la misma moneda mayor que ×5 (o menor que ×0,2) es ``salto_absurdo``, no una rebaja ni un alza;
* ``proyectos`` y ``unidades_proyecto``: la agrupación de :mod:`atlas.proyectos`;
* ``oferta_corredor_mes``: n, mediana y p10/p90 de USD/m² por corredor, mes, operación y tipo, con la
  mezcla por dormitorios y por etapa; con n < 5 las cifras se ocultan;
* ``meta``: fecha de los datos, versiones de esquema, código, reglas y prompt.

**Retiro.** Un aviso se da por retirado cuando pasan 3 corridas **completas** sin verlo. Una
corrida incompleta (o un día sin corrida) no cuenta: un aviso que falta en ella sigue ``ausente``.

**Dos portales.** Las banderas de coordenada se calculan dentro de cada portal (cada uno geocodifica
a su modo). Una unidad publicada en C21 y en RE/MAX se marca como posible duplicado
(:mod:`atlas.duplicados`) y cuenta una sola vez en la oferta y en los proyectos, sin borrar ninguna fila.
Un aviso que el portal marca vendido, alquilado o reservado (``bandera_no_disponible``) sigue en la
tabla pero no cuenta como oferta.

**Local y público.** La base local lleva columnas privadas (coordenada exacta, título, calle,
nombre de oficina) para el explorador. Con ``publico=True`` se escriben las mismas tablas sin
ninguna columna de :data:`COLUMNAS_PRIVADAS` (la ubicación queda como celda H3 de resolución 9).

Determinista: los mismos insumos (y la misma caché del lector) dan las mismas filas.
"""

from __future__ import annotations

import bisect
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from atlas import __version__, corredores, duplicados, encabezados, fichas, huella, lector, proyectos
from atlas.normalizar import sin_acentos

VERSION_ESQUEMA = "1"
CORRIDAS_PARA_RETIRO = 3
N_MINIMO = 5

#: USD/m² plausibles para la venta de algo construido (departamento, casa, local, oficina).
USD_M2_MIN, USD_M2_MAX = 250.0, 6000.0
#: Un terreno en venta por menos de esto casi siempre publica el precio por m².
TERRENO_PRECIO_MINIMO_USD = 5000.0
#: Un cambio de precio en la misma moneda por más de ×5 (o menos de ×0,2) es un error de tipeo o su
#: corrección, no una rebaja ni un alza (el 4-dic-2026: tres saltos, mediana +97.000 %).
RAZON_SALTO_ABSURDO = 5.0
#: Coordenada compartida por al menos tantas oficinas: centroide, no edificio.
OFICINAS_CENTROIDE = 3

TIPOS_CONSTRUIDOS = frozenset({"departamento", "casa", "local", "oficina", "edificio", "galpon"})
TIPOS_SUELO = frozenset({"terreno", "rural"})
#: Portales con fichas en ``fichas/`` de la carpeta privada. La de RE/MAX trae, además, el título.
PORTALES_CON_FICHA = ("c21", "remax")

FUENTE = "Century 21 Bolivia (c21.com.bo) y RE/MAX Bolivia (remax.bo), listados públicos"
AVISO = "Precio pedido, no de cierre."
#: Estado del aviso en el portal que dice que ya no está en oferta (RE/MAX lista avisos «Venta
#: Aceptada/Vendida», «Alquilado», «Anticrético Realizado» y «Oferta/Reserva»). No es una venta
#: confirmada: el portal lo dice.
NO_DISPONIBLE = re.compile(r"vendid|alquilad|realizad|reserva|anticresad")

#: Columnas que nunca van a la versión pública, por tabla.
COLUMNAS_PRIVADAS: dict[str, frozenset[str]] = {
    "avisos_actuales": frozenset(
        {"lat", "lon", "calle", "encabezado", "precio_portal", "nombre_oficina", "nombre_extraido", "nombre_norm"}
    ),
    "proyectos": frozenset({"lat", "lon", "nombres_oficinas"}),
}
#: Todas las columnas privadas, sin importar la tabla.
TODAS_PRIVADAS = frozenset().union(*COLUMNAS_PRIVADAS.values())


# ---- Esquemas ---------------------------------------------------------------- #

ESQUEMA_AVISOS = pa.schema(
    [
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("url", pa.string()),
        ("estado", pa.string()),
        ("primera_vez", pa.date32()),
        ("ultima_vez", pa.date32()),
        ("dias_visto", pa.int64()),
        ("en_ultima_completa", pa.bool_()),
        ("completas_sin_ver", pa.int64()),
        ("fecha_retiro", pa.date32()),
        ("fecha_version", pa.date32()),
        ("operacion", pa.string()),
        ("tipo", pa.string()),
        ("tipo_portal", pa.string()),
        ("departamento", pa.string()),
        ("municipio", pa.string()),
        ("zona", pa.string()),
        ("corredor", pa.string()),
        ("corredor_por", pa.string()),
        ("precio", pa.float64()),
        ("moneda", pa.string()),
        ("precio_oculto", pa.bool_()),
        ("fecha_tc", pa.date32()),
        ("bob_por_usd", pa.float64()),
        ("precio_usd", pa.float64()),
        ("m2_construidos", pa.float64()),
        ("m2_terreno", pa.float64()),
        ("m2_base", pa.float64()),
        ("usd_m2", pa.float64()),
        ("dormitorios_portal", pa.int64()),
        ("dormitorios", pa.int64()),
        ("categoria_dormitorios", pa.string()),
        ("dormitorios_por", pa.string()),
        ("varias_tipologias", pa.bool_()),
        ("banos", pa.int64()),
        ("estacionamientos", pa.int64()),
        ("etapa", pa.string()),
        ("etapa_por", pa.string()),
        ("entrega_anio", pa.int64()),
        ("entrega_mes", pa.int64()),
        ("entrega_por", pa.string()),
        ("pisos", pa.int64()),
        ("pisos_por", pa.string()),
        ("ficha_fecha", pa.date32()),
        ("nombre_por", pa.string()),
        ("extraido_por", pa.string()),
        ("lectura_pendiente", pa.bool_()),
        ("id_oficina", pa.string()),
        ("h3_9", pa.string()),
        ("calidad_geo", pa.string()),
        ("coordenada_util", pa.bool_()),
        ("motivo_coordenada", pa.string()),
        ("avisos_en_coordenada", pa.int64()),
        ("oficinas_en_coordenada", pa.int64()),
        ("bandera_moneda_dudosa", pa.bool_()),
        ("bandera_terreno_usd_m2", pa.bool_()),
        ("bandera_usd_m2_fuera_de_rango", pa.bool_()),
        ("bandera_salto_absurdo", pa.bool_()),
        ("bandera_no_disponible", pa.bool_()),
        ("apto_agregados", pa.bool_()),
        ("posible_duplicado", pa.bool_()),
        ("duplicado_de", pa.string()),
        ("id_proyecto", pa.string()),
        ("motivo_union", pa.string()),
        ("motivo_sin_asignar", pa.string()),
        ("fecha_alta_portal", pa.date32()),
        ("fecha_modificacion_portal", pa.date32()),
        # Privadas (solo en la base local).
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("calle", pa.string()),
        ("encabezado", pa.string()),
        ("precio_portal", pa.float64()),
        ("nombre_oficina", pa.string()),
        ("nombre_extraido", pa.string()),
        ("nombre_norm", pa.string()),
    ]
)

ESQUEMA_EPISODIOS = pa.schema(
    [
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("episodio", pa.int64()),
        ("inicio", pa.date32()),
        ("fin", pa.date32()),
        ("dias_visto", pa.int64()),
        ("retirado", pa.bool_()),
        ("fecha_retiro", pa.date32()),
    ]
)

ESQUEMA_PROYECTOS = pa.schema(
    [
        ("id_proyecto", pa.string()),
        ("nombre", pa.string()),
        ("nombre_norm", pa.string()),
        ("origen", pa.string()),
        ("corredor", pa.string()),
        ("etapa", pa.string()),
        ("etapa_fuente", pa.string()),
        ("etapa_url", pa.string()),
        ("entrega_anio", pa.int64()),
        ("entrega_mes", pa.int64()),
        ("entrega_fuente", pa.string()),
        ("entrega_url", pa.string()),
        ("entrega_avisos", pa.int64()),
        ("pisos", pa.int64()),
        ("pisos_fuente", pa.string()),
        ("unidades_totales", pa.int64()),
        ("registro_fecha", pa.date32()),
        ("tipologias", pa.string()),
        ("n_mono", pa.int64()),
        ("n_1d", pa.int64()),
        ("n_2d", pa.int64()),
        ("n_3d", pa.int64()),
        ("n_4d_mas", pa.int64()),
        ("n_dorm_sin_dato", pa.int64()),
        ("m2_min", pa.float64()),
        ("m2_max", pa.float64()),
        ("usd_m2_mediana", pa.float64()),
        ("usd_m2_min", pa.float64()),
        ("usd_m2_max", pa.float64()),
        ("precio_usd_min", pa.float64()),
        ("precio_usd_max", pa.float64()),
        ("n_precios", pa.int64()),
        ("unidades_anunciadas", pa.int64()),
        ("unidades_disponibles", pa.int64()),
        ("unidades_activas", pa.int64()),
        ("primera_vez", pa.date32()),
        ("ultima_vez", pa.date32()),
        ("oficinas", pa.string()),
        ("n_oficinas", pa.int64()),
        ("nombre_repetido_lejos", pa.bool_()),
        ("h3_9", pa.string()),
        ("url_ejemplo", pa.string()),
        # Privadas.
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("nombres_oficinas", pa.string()),
    ]
)

ESQUEMA_UNIDADES = pa.schema(
    [
        ("id_proyecto", pa.string()),
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("motivo_union", pa.string()),
        ("estado", pa.string()),
        ("en_ultima_completa", pa.bool_()),
        ("categoria_dormitorios", pa.string()),
        ("m2_construidos", pa.float64()),
        ("precio", pa.float64()),
        ("moneda", pa.string()),
        ("precio_usd", pa.float64()),
        ("usd_m2", pa.float64()),
        ("apto_agregados", pa.bool_()),
        ("etapa", pa.string()),
        ("id_oficina", pa.string()),
        ("primera_vez", pa.date32()),
        ("ultima_vez", pa.date32()),
        ("url", pa.string()),
    ]
)

ESQUEMA_META = pa.schema([("clave", pa.string()), ("valor", pa.string())])


# ---- Lectura de capas ------------------------------------------------------------ #


def _archivos(base: Path, patron: str) -> list[str]:
    return [p.as_posix() for p in sorted(base.glob(patron))]


def _cargar(con: duckdb.DuckDBPyConnection, tabla: str, archivos: list[str], columnas: str = "*") -> None:
    con.execute(
        f"create or replace table {tabla} as select {columnas} from read_parquet(?, hive_partitioning = false)",
        [archivos],
    )


def leer_capas(con: duckdb.DuckDBPyConnection, datos: Path, privado: Path) -> None:
    """Carga las capas en tablas de la conexión (``versiones``, ``privadas``, ``avistamientos``, …)."""
    versiones = _archivos(datos, "versiones/portal=*/fecha=*/parte.parquet")
    avistamientos = _archivos(datos, "avistamientos/portal=*/fecha=*/parte.parquet")
    privadas = _archivos(privado, "versiones_privadas/portal=*/fecha=*/parte.parquet")
    corridas = _archivos(datos, "corridas/fecha=*/corridas.parquet")
    tc = _archivos(datos, "tipo_cambio/anio=*/tc.parquet")
    if not versiones or not avistamientos:
        raise ValueError(f"{datos}: no hay versiones ni avistamientos")
    if not privadas:
        raise ValueError(f"{privado}: no hay versiones_privadas")
    _cargar(con, "versiones", versiones)
    _cargar(con, "avistamientos", avistamientos)
    _cargar(con, "privadas", privadas)
    if corridas:
        _cargar(con, "corridas", corridas, "corrida_id, completa")
    else:
        con.execute("create or replace table corridas (corrida_id varchar, completa boolean)")
    if tc:
        _cargar(con, "tc", tc, "fecha, bob_por_usd")
    else:
        con.execute("create or replace table tc (fecha date, bob_por_usd double)")


def _filas(con: duckdb.DuckDBPyConnection, sql: str, parametros: Sequence[Any] = ()) -> list[dict[str, Any]]:
    cursor = con.execute(sql, list(parametros))
    nombres = [d[0] for d in cursor.description or []]
    return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


# ---- Ciclo de vida -------------------------------------------------------------- #


@dataclass(frozen=True)
class Ciclo:
    """Estado de un aviso según sus días vistos y las corridas completas."""

    estado: str
    primera_vez: date
    ultima_vez: date
    dias_visto: int
    en_ultima_completa: bool
    completas_sin_ver: int
    fecha_retiro: date | None
    episodios: list[dict[str, Any]]


def ciclo(vistos: Sequence[date], completas: Sequence[date], fecha_datos: date) -> Ciclo:
    """Episodios y estado. ``vistos`` y ``completas`` ordenados; un episodio se corta tras 3 completas sin verlo."""

    def completas_entre(desde: date, hasta: date | None) -> list[date]:
        inicio = bisect.bisect_right(completas, desde)
        fin = len(completas) if hasta is None else bisect.bisect_left(completas, hasta)
        return list(completas[inicio:fin])

    episodios: list[dict[str, Any]] = []
    inicio, dias = vistos[0], 0
    for i, dia in enumerate(vistos):
        dias += 1
        siguiente = vistos[i + 1] if i + 1 < len(vistos) else None
        hueco = completas_entre(dia, siguiente)
        if siguiente is None or len(hueco) >= CORRIDAS_PARA_RETIRO:
            retirado = len(hueco) >= CORRIDAS_PARA_RETIRO
            episodios.append(
                {
                    "episodio": len(episodios) + 1,
                    "inicio": inicio,
                    "fin": dia,
                    "dias_visto": dias,
                    "retirado": retirado,
                    "fecha_retiro": hueco[CORRIDAS_PARA_RETIRO - 1] if retirado else None,
                }
            )
            if siguiente is not None:
                inicio, dias = siguiente, 0
    ultima = vistos[-1]
    sin_ver = completas_entre(ultima, None)
    ultima_completa = completas[-1] if completas else None
    if ultima == fecha_datos:
        estado = "activo"
    elif len(sin_ver) >= CORRIDAS_PARA_RETIRO:
        estado = "retirado"
    else:
        estado = "ausente"
    return Ciclo(
        estado=estado,
        primera_vez=vistos[0],
        ultima_vez=ultima,
        dias_visto=len(vistos),
        en_ultima_completa=ultima_completa is not None and ultima_completa in set(vistos),
        completas_sin_ver=len(sin_ver),
        fecha_retiro=episodios[-1]["fecha_retiro"],
        episodios=episodios,
    )


# ---- Tipo de cambio --------------------------------------------------------------- #


class TipoCambio:
    """Serie diaria: el valor de un día es el último publicado en o antes de ese día."""

    def __init__(self, filas: Iterable[tuple[date, float]]) -> None:
        ordenadas = sorted((f, v) for f, v in filas if v)
        self.fechas = [f for f, _ in ordenadas]
        self.valores = [v for _, v in ordenadas]

    def en(self, dia: date) -> tuple[date, float] | None:
        indice = bisect.bisect_right(self.fechas, dia) - 1
        return (self.fechas[indice], self.valores[indice]) if indice >= 0 else None


def a_usd(precio: float | None, moneda: str | None, tc: tuple[date, float] | None) -> float | None:
    """Precio en USD: tal cual si es USD; con el tipo de cambio del día si es BOB."""
    if precio is None:
        return None
    if moneda == "USD":
        return precio
    if moneda == "BOB" and tc is not None:
        return round(precio / tc[1], 2)
    return None


# ---- Dormitorios ------------------------------------------------------------------ #


def categoria(dormitorios: int | None) -> str | None:
    """``mono``, ``1``, ``2``, ``3`` o ``4+``."""
    if dormitorios is None:
        return None
    if dormitorios == 0:
        return "mono"
    return str(dormitorios) if dormitorios < 4 else "4+"


def dormitorios_corregidos(portal: int | None, regla: int | None, modelo: int | None) -> tuple[int | None, str | None]:
    """Dormitorios y de dónde salen. El monoambiente del título manda (C21 lo carga como 1)."""
    if regla == 0:
        return 0, "regla"
    if modelo == 0 and portal in (None, 0, 1):
        return 0, "modelo"
    if portal:
        return portal, "portal"
    if regla is not None:
        return regla, "regla"
    if modelo is not None:
        return modelo, "modelo"
    if portal == 0:
        return 0, "portal"
    return None, None


# ---- Resumen ---------------------------------------------------------------------- #


@dataclass
class ResumenDerivar:
    """Conteos de una corrida de ``atlas derivar`` (lo único que se imprime)."""

    fecha_datos: date | None = None
    avisos: int = 0
    estados: Counter[str] = field(default_factory=Counter)
    encabezados_candidatos: int = 0
    con_ficha: int = 0
    resueltos_por_reglas: int = 0
    para_el_modelo: int = 0
    lectura: lector.ResultadoLectura | None = None
    proyectos: int = 0
    proyectos_por_corredor: Counter[str] = field(default_factory=Counter)
    sin_asignar: Counter[str] = field(default_factory=Counter)
    oferta_filas: int = 0
    duplicados: int = 0
    no_disponibles: int = 0
    publico: bool = False


def resumen_markdown(resumen: ResumenDerivar) -> str:
    """Resumen para la consola o un job: solo conteos."""
    lineas = [
        "### Derivadas",
        "",
        f"- Datos al {resumen.fecha_datos.isoformat() if resumen.fecha_datos else '—'}; "
        f"{resumen.avisos} avisos ({', '.join(f'{k}: {v}' for k, v in sorted(resumen.estados.items()))})",
        f"- Candidatos (venta de departamento o casa en condominio): {resumen.encabezados_candidatos}, "
        f"{resumen.con_ficha} con ficha; resueltos por reglas: {resumen.resueltos_por_reglas}; "
        f"para el modelo: {resumen.para_el_modelo}",
    ]
    if resumen.lectura is not None:
        lectura = resumen.lectura
        lineas.append(
            f"- Lector `{lectura.modelo}`: {lectura.textos_unicos} textos únicos, {lectura.desde_cache} de la caché, "
            f"{lectura.leidos} leídos en {lectura.llamadas} llamadas, {lectura.pendientes} pendientes"
            + (f" (se detuvo: {lectura.error})" if lectura.error else "")
        )
    por_corredor = ", ".join(f"{k}: {v}" for k, v in sorted(resumen.proyectos_por_corredor.items()))
    lineas.append(f"- Proyectos: {resumen.proyectos} ({por_corredor or 'ninguno en un corredor'})")
    lineas.append("- Sin asignar: " + ", ".join(f"{k}: {v}" for k, v in sorted(resumen.sin_asignar.items())))
    lineas.append(f"- Filas de oferta por corredor y mes: {resumen.oferta_filas}")
    lineas.append(
        f"- Posibles duplicados entre portales (cuentan una vez): {resumen.duplicados}; "
        f"marcados no disponibles por el portal: {resumen.no_disponibles}"
    )
    lineas.append(
        "- Versión " + ("pública (sin columnas privadas)" if resumen.publico else "local (con columnas privadas)")
    )
    return "\n".join(lineas) + "\n"


# ---- Derivar ---------------------------------------------------------------------- #


def _primero[T](*opciones: tuple[T | None, str]) -> tuple[T | None, str | None]:
    """El primer valor que no es nulo, con su origen."""
    for valor, origen in opciones:
        if valor is not None:
            return valor, origen
    return None, None


def _es_candidato(fila: dict[str, Any]) -> bool:
    return bool(fila["operacion"] == "venta") and (
        fila["tipo"] == "departamento" or fila["tipo_portal"] == "casa_en_condominio"
    )


def _banderas(fila: dict[str, Any]) -> None:
    """Moneda dudosa, terreno publicado por m² y USD/m² fuera de rango (solo venta)."""
    fila["bandera_moneda_dudosa"] = False
    fila["bandera_terreno_usd_m2"] = False
    fila["bandera_usd_m2_fuera_de_rango"] = False
    if fila["operacion"] != "venta" or fila["precio_usd"] is None:
        return
    if fila["tipo"] in TIPOS_SUELO:
        fila["bandera_terreno_usd_m2"] = fila["tipo"] == "terreno" and fila["precio_usd"] < TERRENO_PRECIO_MINIMO_USD
        return
    usd_m2, m2 = fila["usd_m2"], fila["m2_base"]
    if fila["tipo"] not in TIPOS_CONSTRUIDOS or usd_m2 is None or not m2:
        return
    tc = fila["bob_por_usd"]
    if not USD_M2_MIN <= usd_m2 <= USD_M2_MAX:
        if fila["moneda"] == "BOB":
            # En bolivianos parece barato: ¿es un precio en dólares mal rotulado?
            fila["bandera_moneda_dudosa"] = USD_M2_MIN <= fila["precio"] / m2 <= USD_M2_MAX
        elif fila["moneda"] == "USD" and tc:
            fila["bandera_moneda_dudosa"] = USD_M2_MIN <= fila["precio"] / tc / m2 <= USD_M2_MAX
        fila["bandera_usd_m2_fuera_de_rango"] = not fila["bandera_moneda_dudosa"]


def rango_aplica(fila: dict[str, Any]) -> bool:
    """Si el rango plausible de USD/m² (250–6.000) dice algo de este aviso: venta de algo construido con m²."""
    return bool(
        fila["operacion"] == "venta"
        and fila["tipo"] in TIPOS_CONSTRUIDOS
        and fila["usd_m2"] is not None
        and fila["m2_base"]
    )


def no_disponible(estado_portal: str | None) -> bool:
    """El portal dice que el aviso ya no está en oferta (vendido, alquilado o reservado)."""
    return bool(estado_portal and NO_DISPONIBLE.search(sin_acentos(estado_portal)))


def apto_agregados(fila: dict[str, Any]) -> bool:
    """Tiene USD/m² y ninguna bandera. Tras un salto absurdo, solo si el rango confirma el precio actual."""
    if fila["usd_m2"] is None or fila.get("bandera_no_disponible"):
        return False
    if fila["bandera_moneda_dudosa"] or fila["bandera_terreno_usd_m2"] or fila["bandera_usd_m2_fuera_de_rango"]:
        return False
    return not (fila["bandera_salto_absurdo"] and not rango_aplica(fila))


def _coordenadas(filas: list[dict[str, Any]]) -> None:
    """Banderas de coordenada que dependen de los demás avisos (centroides compartidos).

    Se miran dentro de cada portal: cada uno ubica y nombra las zonas a su modo, y un edificio publicado en
    los dos portales no es un centroide.
    """
    oficinas: dict[tuple[str, float, float], set[str]] = defaultdict(set)
    zonas: dict[tuple[str, float, float], set[str]] = defaultdict(set)
    avisos: Counter[tuple[str, float, float]] = Counter()
    for fila in filas:
        if fila["calidad_geo"] == "ok" and fila["lat"] is not None:
            punto = (fila["portal"], round(fila["lat"], 5), round(fila["lon"], 5))
            fila["_punto"] = punto
            avisos[punto] += 1
            oficinas[punto].add(fila["id_oficina"] or "?")
            zonas[punto].add(f"{fila['departamento']}|{fila['zona']}")
    for fila in filas:
        punto = fila.pop("_punto", None)
        motivo: str | None
        if punto is None:
            motivo = fila["calidad_geo"] if fila["calidad_geo"] != "ok" else "sin_coordenada"
        elif len(oficinas[punto]) >= OFICINAS_CENTROIDE:
            motivo = "compartida_por_oficinas"
        elif len(zonas[punto]) >= 2:
            motivo = "varias_zonas"
        else:
            motivo = None
        fila["motivo_coordenada"] = motivo
        fila["coordenada_util"] = motivo is None
        fila["avisos_en_coordenada"] = avisos[punto] if punto else None
        fila["oficinas_en_coordenada"] = len(oficinas[punto]) if punto else None


def _avisos_base(
    con: duckdb.DuckDBPyConnection, tc: TipoCambio
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], Ciclo], dict[str, date | None], date]:
    """Última versión de cada aviso con su parte privada, y su ciclo de vida."""
    filas = _filas(
        con,
        """
        select v.* exclude (hash_contenido, receta_hash, id_corrida),
               p.lat, p.lon, p.calle, p.encabezado, p.precio_portal, p.nombre_oficina
        from (
            select *, row_number() over (partition by portal, id_aviso order by fecha desc) as rn from versiones
        ) v
        left join privadas p on p.portal = v.portal and p.id_aviso = v.id_aviso and p.fecha = v.fecha
        where v.rn = 1
        order by v.portal, v.id_aviso
        """,
    )
    completas: dict[str, list[date]] = defaultdict(list)
    for fila in _filas(
        con,
        """
        select distinct a.portal, a.fecha from avistamientos a
        join corridas c on c.corrida_id = a.id_corrida where c.completa order by 1, 2
        """,
    ):
        completas[fila["portal"]].append(fila["fecha"])
    fechas_datos = {
        f["portal"]: f["fecha"] for f in _filas(con, "select portal, max(fecha) as fecha from avistamientos group by 1")
    }
    ciclos: dict[tuple[str, str], Ciclo] = {}
    for fila in _filas(
        con, "select portal, id_aviso, list(distinct fecha order by fecha) as vistos from avistamientos group by 1, 2"
    ):
        portal = fila["portal"]
        ciclos[(portal, fila["id_aviso"])] = ciclo(fila["vistos"], completas[portal], fechas_datos[portal])
    ultima_completa = {p: (c[-1] if c else None) for p, c in completas.items()}
    fecha_datos = max(fechas_datos.values())
    for fila in filas:
        fila.pop("rn", None)
        fila["fecha_version"] = fila.pop("fecha")
        c = ciclos.get((fila["portal"], fila["id_aviso"]))
        dia = c.ultima_vez if c else fila["fecha_version"]
        cambio = tc.en(dia)
        fila["fecha_tc"], fila["bob_por_usd"] = cambio if cambio else (None, None)
        fila["precio_usd"] = a_usd(fila["precio"], fila["moneda"], cambio)
    return filas, ciclos, ultima_completa, fecha_datos


def derivar(
    datos: Path,
    privado: Path,
    salida: Path,
    *,
    config: Path = Path("config"),
    lector_llm: lector.LectorLLM | None = None,
    cache: Path | None = None,
    tope_llamadas: int = lector.TOPE_LLAMADAS,
    publico: bool = False,
    version_codigo: str = __version__,
) -> ResumenDerivar:
    """Recalcula todas las derivadas y escribe ``salida`` (se reemplaza entera)."""
    resumen = ResumenDerivar(publico=publico)
    con = duckdb.connect()
    leer_capas(con, datos, privado)
    tc = TipoCambio((f["fecha"], f["bob_por_usd"]) for f in _filas(con, "select fecha, bob_por_usd from tc"))
    filas, ciclos, ultima_completa, fecha_datos = _avisos_base(con, tc)
    resumen.fecha_datos = fecha_datos
    lista_corredores = corredores.cargar(config / "corredores.geojson")
    registro = proyectos.cargar_registro(config / "proyectos.yaml")

    historial = _historial_precios(con)
    saltos = {
        (f["portal"], f["id_aviso"])
        for f in historial.select(["portal", "id_aviso", "evento"]).to_pylist()
        if f["evento"] == "salto_absurdo"
    }

    # Fichas (capa privada): la más reciente de cada aviso, de cada portal que las tenga.
    ultimas_fichas = {
        (portal, i): f for portal in PORTALES_CON_FICHA for i, f in fichas.ultimas_fichas(privado, portal).items()
    }

    # Ciclo, superficie, USD/m², reglas sobre el título y la descripción.
    reglas: dict[tuple[str, str], encabezados.LecturaReglas] = {}
    de_ficha: dict[tuple[str, str], encabezados.LecturaReglas] = {}
    # Zonas, barrios y ciudades del propio portal: un «nombre» que es un lugar no es un edificio.
    lugares = frozenset(
        nombre
        for f in filas
        for valor in (f["zona"], f["municipio"], f["departamento"])
        if (nombre := encabezados.normalizar_nombre(valor))
    )
    for fila in filas:
        c = ciclos[(fila["portal"], fila["id_aviso"])]
        fila.update(
            estado=c.estado,
            primera_vez=c.primera_vez,
            ultima_vez=c.ultima_vez,
            dias_visto=c.dias_visto,
            en_ultima_completa=c.en_ultima_completa,
            completas_sin_ver=c.completas_sin_ver,
            fecha_retiro=c.fecha_retiro if c.estado == "retirado" else None,
        )
        fila["m2_base"] = fila["m2_terreno"] if fila["tipo"] in TIPOS_SUELO else fila["m2_construidos"]
        base = fila["m2_base"]
        fila["usd_m2"] = round(fila["precio_usd"] / base, 2) if fila["precio_usd"] is not None and base else None
        clave = (fila["portal"], fila["id_aviso"])
        ficha = ultimas_fichas.get(clave)
        # El listado de RE/MAX no trae título: el de su ficha hace de encabezado (privado, como el de C21).
        if fila["encabezado"] is None and ficha is not None and ficha.titulo:
            fila["encabezado"] = ficha.titulo
        reglas[clave] = encabezados.leer(fila["encabezado"], lugares)
        fila["ficha_fecha"] = ficha.fecha if ficha else None
        fila["_descripcion"] = ficha.descripcion if ficha else None
        lectura_ficha = encabezados.leer_descripcion(fila["_descripcion"], lugares)
        if ficha and ficha.pisos_edificio and encabezados.PISOS_MIN <= ficha.pisos_edificio <= encabezados.PISOS_MAX:
            lectura_ficha = replace(lectura_ficha, pisos=ficha.pisos_edificio)
        de_ficha[clave] = lectura_ficha
    _coordenadas(filas)
    for fila in filas:
        fila["corredor"], fila["corredor_por"] = corredores.asignar(
            lista_corredores,
            lat=fila["lat"],
            lon=fila["lon"],
            coordenada_util=fila["coordenada_util"],
            departamento=fila["departamento"],
            zona=fila["zona"],
        )
        _banderas(fila)
        fila["bandera_salto_absurdo"] = (fila["portal"], fila["id_aviso"]) in saltos
        fila["bandera_no_disponible"] = no_disponible(fila.get("estado_portal"))
        fila["apto_agregados"] = apto_agregados(fila)

    # Lo que las reglas (título y descripción) no resuelven va al lector de modelo (con caché y tope).
    pendientes: list[tuple[dict[str, Any], str]] = []
    for fila in filas:
        if not _es_candidato(fila):
            continue
        resumen.encabezados_candidatos += 1
        resumen.con_ficha += fila["ficha_fecha"] is not None
        clave = (fila["portal"], fila["id_aviso"])
        r, d = reglas[clave], de_ficha[clave]
        falta_dormitorios = r.dormitorios is None and not fila["dormitorios"] and not r.varias_tipologias
        if (fila["encabezado"] or fila["_descripcion"]) and ((r.nombre or d.nombre) is None or falta_dormitorios):
            pendientes.append((fila, lector.texto_para_enviar(fila["encabezado"], fila["_descripcion"])))
        else:
            resumen.resueltos_por_reglas += 1
    resumen.para_el_modelo = len(pendientes)
    # Prioridad: primero lo que está en un corredor, después lo activo, después por id.
    pendientes.sort(key=lambda p: (p[0]["corredor"] is None, p[0]["estado"] != "activo", p[0]["id_aviso"]))
    elegido = lector_llm or lector.LectorSimulado()
    resultado = lector.leer_con_cache(
        elegido,
        [texto for _, texto in pendientes],
        cache=lector.CacheLecturas(cache, elegido.modelo),
        tope_llamadas=tope_llamadas,
    )
    resumen.lectura = resultado
    origen_modelo = "simulado" if elegido.modelo == "simulado" else "modelo"
    leidas = {(f["portal"], f["id_aviso"]): resultado.lecturas.get(lector.clave_texto(t)) for f, t in pendientes}

    for fila in filas:
        clave = (fila["portal"], fila["id_aviso"])
        r, d = reglas[clave], de_ficha[clave]
        del fila["_descripcion"]
        enviado = clave in leidas
        m = leidas.get(clave) or lector.Lectura()
        fila["lectura_pendiente"] = enviado and leidas[clave] is None
        fila["varias_tipologias"] = r.varias_tipologias
        fila["dormitorios_portal"] = fila.pop("dormitorios")
        if fila["tipo"] in ("departamento", "casa"):
            fila["dormitorios"], fila["dormitorios_por"] = dormitorios_corregidos(
                fila["dormitorios_portal"], r.dormitorios, m.dormitorios
            )
        else:
            fila["dormitorios"], fila["dormitorios_por"] = fila["dormitorios_portal"], "portal"
        fila["categoria_dormitorios"] = (
            categoria(fila["dormitorios"]) if fila["tipo"] in ("departamento", "casa") else None
        )
        # Primero el título (regla), después la descripción de la ficha (regla), al final el modelo.
        fila["nombre_extraido"], fila["nombre_por"] = _primero(
            (r.nombre, "regla"), (d.nombre, "ficha"), (m.nombre, "modelo")
        )
        fila["nombre_norm"] = encabezados.normalizar_nombre(fila["nombre_extraido"])
        fila["etapa"], fila["etapa_por"] = _primero((r.etapa, "regla"), (d.etapa, "ficha"), (m.etapa, "modelo"))
        fila["pisos"], fila["pisos_por"] = _primero((r.pisos, "regla"), (d.pisos, "ficha"))
        fila["entrega_anio"] = fila["entrega_mes"] = fila["entrega_por"] = None
        for anio, mes, por in (
            (r.entrega_anio, r.entrega_mes, "regla"),
            (d.entrega_anio, d.entrega_mes, "ficha"),
            (m.entrega_anio, m.entrega_mes, "modelo"),
        ):
            if anio:
                fila["entrega_anio"], fila["entrega_mes"], fila["entrega_por"] = anio, mes, por
                break
        usados = {
            fila["dormitorios_por"],
            fila["nombre_por"],
            fila["etapa_por"],
            fila["entrega_por"],
            fila["pisos_por"],
        }
        if enviado and leidas[clave] is not None:
            fila["extraido_por"] = origen_modelo
        elif usados & {"regla", "ficha"}:
            fila["extraido_por"] = "regla"
        else:
            fila["extraido_por"] = None

    # Duplicados entre portales (con los dormitorios ya corregidos): el que no cuenta no entra a proyectos.
    resumen.duplicados = duplicados.marcar(filas)
    resumen.no_disponibles = sum(1 for f in filas if f["bandera_no_disponible"])

    # Proyectos.
    agrupables = [
        proyectos.AvisoAgrupable(
            clave=f"{f['portal']}:{f['id_aviso']}",
            candidato=_es_candidato(f),
            fuera="duplicado_entre_portales" if f["duplicado_de"] else None,
            coordenada_util=f["coordenada_util"],
            lat=f["lat"],
            lon=f["lon"],
            nombre=f["nombre_extraido"],
            id_oficina=f["id_oficina"],
            usd_m2=f["usd_m2"] if f["apto_agregados"] else None,
            corredor=f["corredor"],
            primera_vez=f["primera_vez"],
        )
        for f in filas
    ]
    agrupacion = proyectos.agrupar(agrupables, registro)
    de_proyecto = agrupacion.proyecto_de()
    por_clave = {f"{f['portal']}:{f['id_aviso']}": f for f in filas}
    for clave_aviso, fila in por_clave.items():
        id_proyecto, motivo = de_proyecto.get(clave_aviso, (None, None))
        fila["id_proyecto"], fila["motivo_union"] = id_proyecto, motivo
        fila["motivo_sin_asignar"] = None if id_proyecto else agrupacion.sin_asignar.get(clave_aviso)
        if fila["motivo_sin_asignar"] != "no_es_candidato" and fila["motivo_sin_asignar"]:
            resumen.sin_asignar[fila["motivo_sin_asignar"]] += 1
    filas_proyectos = []
    filas_unidades = []
    for grupo in agrupacion.grupos:
        miembros = [por_clave[c] for c in grupo.miembros]
        filas_proyectos.append(proyectos.ficha(grupo, miembros))
        for clave_aviso, motivo in grupo.miembros.items():
            unidad = {**por_clave[clave_aviso], "id_proyecto": grupo.id_proyecto, "motivo_union": motivo}
            filas_unidades.append(unidad)
    resumen.proyectos = len(filas_proyectos)
    resumen.proyectos_por_corredor = Counter(p["corredor"] or "sin corredor" for p in filas_proyectos)

    resumen.avisos = len(filas)
    resumen.estados = Counter(f["estado"] for f in filas)
    episodios = [
        {"portal": portal, "id_aviso": id_aviso, **e}
        for (portal, id_aviso), c in sorted(ciclos.items())
        for e in c.episodios
    ]

    tablas: dict[str, pa.Table] = {
        "avisos_actuales": pa.Table.from_pylist(filas, schema=ESQUEMA_AVISOS),
        "episodios": pa.Table.from_pylist(episodios, schema=ESQUEMA_EPISODIOS),
        "proyectos": pa.Table.from_pylist(
            sorted(filas_proyectos, key=lambda p: p["id_proyecto"]), schema=ESQUEMA_PROYECTOS
        ),
        "unidades_proyecto": pa.Table.from_pylist(
            sorted(filas_unidades, key=lambda u: (u["id_proyecto"], u["portal"], u["id_aviso"])),
            schema=ESQUEMA_UNIDADES,
        ),
    }
    con.register("_avisos", tablas["avisos_actuales"])
    tablas["historial_precios"] = historial
    tablas["oferta_corredor_mes"] = _oferta_corredor_mes(con)
    resumen.oferta_filas = tablas["oferta_corredor_mes"].num_rows
    ultima = max((d for d in ultima_completa.values() if d), default=None)
    cambio = tc.en(fecha_datos)
    meta = {
        "fecha_datos": fecha_datos.isoformat(),
        "ultima_corrida_completa": ultima.isoformat() if ultima else "",
        "version_esquema": VERSION_ESQUEMA,
        "version_codigo": version_codigo,
        "version_reglas": encabezados.VERSION_REGLAS,
        "version_prompt": lector.VERSION_PROMPT,
        "receta_hash": huella.RECETA_HASH,
        "recetas": ", ".join(f"{p}: {h}" for p, h in sorted(huella.RECETA_HASH_POR_PORTAL.items())),
        "portales": ", ".join(sorted({f["portal"] for f in filas})),
        "lector": elegido.modelo,
        "publico": "si" if publico else "no",
        "fuente": FUENTE,
        "aviso": AVISO,
        "tipo_cambio_fecha": cambio[0].isoformat() if cambio else "",
        "tipo_cambio_bob_por_usd": f"{cambio[1]}" if cambio else "",
        "tipo_cambio_fuente": "Banco Central de Bolivia, tipo de cambio oficial",
        "corredores": ", ".join(f"{c.id} ({c.estado})" for c in lista_corredores),
        "n_minimo_agregados": str(N_MINIMO),
        "corridas_para_retiro": str(CORRIDAS_PARA_RETIRO),
        "duplicados_entre_portales": str(resumen.duplicados),
        "duplicados_umbrales": f"{duplicados.DISTANCIA_M:g} m, m² ±{duplicados.TOLERANCIA_M2:.0%}, "
        f"USD ±{duplicados.TOLERANCIA_PRECIO:.0%}",
    }
    tablas["meta"] = pa.Table.from_pylist([{"clave": k, "valor": v} for k, v in meta.items()], schema=ESQUEMA_META)
    if publico:
        tablas = version_publica(tablas)
    escribir_base(salida, tablas)
    con.close()
    return resumen


def _lista_sql(valores: Iterable[str]) -> str:
    return ", ".join(f"'{v}'" for v in sorted(valores))


def _historial_precios(con: duckdb.DuckDBPyConnection) -> pa.Table:
    """Cada cambio de precio o de moneda de cada aviso (y el primero), con el USD del día.

    Un cambio en la misma moneda con razón mayor que :data:`RAZON_SALTO_ABSURDO` (o menor que su
    inversa) es ``salto_absurdo``: no cuenta como ``baja`` ni ``sube``. ``precio_plausible`` dice si el
    USD/m² de esa versión cae en 250–6.000 (solo venta de algo construido; si no, nulo).
    """
    return con.sql(
        f"""
        with v as (
            select portal, id_aviso, fecha, precio, moneda, operacion, tipo,
                   case when tipo in ({_lista_sql(TIPOS_SUELO)}) then m2_terreno else m2_construidos end as m2_base,
                   lag(precio) over w as precio_anterior,
                   lag(moneda) over w as moneda_anterior,
                   row_number() over w as n
            from versiones
            window w as (partition by portal, id_aviso order by fecha)
        ),
        cambios as (
            select * from v
            where n = 1 or precio is distinct from precio_anterior or moneda is distinct from moneda_anterior
        ),
        conusd as (
            select c.*, t.bob_por_usd,
                   case when c.moneda = 'USD' then c.precio
                        when c.moneda = 'BOB' then round(c.precio / t.bob_por_usd, 2) end as precio_usd
            from cambios c
            asof left join tc t on c.fecha >= t.fecha
        )
        select portal, id_aviso, fecha,
               precio, moneda, precio_anterior, moneda_anterior,
               case
                   when n = 1 then 'primero'
                   when precio is null then 'oculto'
                   when moneda is distinct from moneda_anterior then 'cambio_moneda'
                   when precio_anterior is null then 'visible'
                   when precio_anterior > 0 and (precio / precio_anterior > {RAZON_SALTO_ABSURDO}
                                                 or precio / precio_anterior < {1 / RAZON_SALTO_ABSURDO})
                        then 'salto_absurdo'
                   when precio < precio_anterior then 'baja'
                   else 'sube'
               end as evento,
               case when moneda = moneda_anterior and precio_anterior > 0
                    then round((precio / precio_anterior - 1) * 100, 2) end as variacion_pct,
               bob_por_usd,
               precio_usd,
               case when m2_base > 0 then round(precio_usd / m2_base, 2) end as usd_m2,
               case when operacion = 'venta' and tipo in ({_lista_sql(TIPOS_CONSTRUIDOS)}) and m2_base > 0
                         and precio_usd is not null
                    then precio_usd / m2_base between {USD_M2_MIN} and {USD_M2_MAX} end as precio_plausible
        from conusd
        order by portal, id_aviso, fecha
        """
    ).to_arrow_table()


def _oferta_corredor_mes(con: duckdb.DuckDBPyConnection) -> pa.Table:
    """Agregados por corredor y mes. Precio del último avistamiento del mes; atributos de la versión actual."""
    return con.sql(
        f"""
        with ultimo as (
            select portal, id_aviso, strftime(fecha, '%Y-%m') as mes, max(fecha) as fecha_obs,
                   arg_max(precio, fecha) as precio, arg_max(moneda, fecha) as moneda
            from avistamientos group by all
        ),
        obs as (
            select u.*, t.bob_por_usd from ultimo u asof left join tc t on u.fecha_obs >= t.fecha
        ),
        base as (
            select o.mes, a.corredor, a.operacion, a.tipo,
                   coalesce(a.categoria_dormitorios, 'sin_dato') as dormitorios,
                   coalesce(a.etapa, 'sin_dato') as etapa,
                   o.portal || ':' || o.id_aviso as clave,
                   o.fecha_obs,
                   a.apto_agregados as apto,
                   case when o.moneda = 'USD' then o.precio
                        when o.moneda = 'BOB' then o.precio / o.bob_por_usd end as precio_usd,
                   a.m2_base
            from obs o join _avisos a on a.portal = o.portal and a.id_aviso = o.id_aviso
            -- Una unidad en dos portales cuenta una vez; lo que el portal marca vendido o reservado, no cuenta.
            where a.corredor is not null and a.operacion is not null
              and a.duplicado_de is null and not coalesce(a.bandera_no_disponible, false)
        ),
        conusd as (
            -- La observación del mes con un precio implausible (un error de tipeo ya corregido) no entra.
            select *, case when apto and m2_base > 0
                                and (not (operacion = 'venta' and tipo in ({_lista_sql(TIPOS_CONSTRUIDOS)}))
                                     or precio_usd / m2_base between {USD_M2_MIN} and {USD_M2_MAX})
                           then precio_usd / m2_base end as usd_m2
            from base
        ),
        agregado as (
            select corredor, mes, operacion, tipo,
                   case when grouping(dormitorios) = 1 then 'todos' else dormitorios end as dormitorios,
                   case when grouping(etapa) = 1 then 'todas' else etapa end as etapa,
                   count(distinct clave) as n_avisos,
                   count(distinct clave) filter (where usd_m2 is not null) as n,
                   median(usd_m2) as usd_m2_mediana,
                   quantile_cont(usd_m2, 0.1) as usd_m2_p10,
                   quantile_cont(usd_m2, 0.9) as usd_m2_p90,
                   median(precio_usd) filter (where usd_m2 is not null) as precio_usd_mediana,
                   median(m2_base) filter (where usd_m2 is not null) as m2_mediana,
                   max(fecha_obs) as fecha_corte
            from conusd
            group by grouping sets (
                (corredor, mes, operacion, tipo),
                (corredor, mes, operacion, tipo, dormitorios),
                (corredor, mes, operacion, tipo, etapa)
            )
        ),
        con_total as (
            select g.*, t.n_avisos as n_avisos_segmento
            from agregado g
            join agregado t on t.corredor = g.corredor and t.mes = g.mes and t.operacion = g.operacion
                 and t.tipo = g.tipo and t.dormitorios = 'todos' and t.etapa = 'todas'
        )
        select corredor, mes, operacion, tipo, dormitorios, etapa, n_avisos, n,
               round(n_avisos / n_avisos_segmento, 4) as participacion,
               n < {N_MINIMO} as oculto,
               case when n >= {N_MINIMO} then round(usd_m2_mediana, 2) end as usd_m2_mediana,
               case when n >= {N_MINIMO} then round(usd_m2_p10, 2) end as usd_m2_p10,
               case when n >= {N_MINIMO} then round(usd_m2_p90, 2) end as usd_m2_p90,
               case when n >= {N_MINIMO} then round(precio_usd_mediana, 2) end as precio_usd_mediana,
               case when n >= {N_MINIMO} then round(m2_mediana, 2) end as m2_mediana,
               fecha_corte
        from con_total
        order by corredor, mes, operacion, tipo, dormitorios, etapa
        """
    ).to_arrow_table()


def version_publica(tablas: dict[str, pa.Table]) -> dict[str, pa.Table]:
    """Las mismas tablas sin columnas privadas; ``meta.publico`` queda en ``si``."""
    publicas = {}
    for nombre, tabla in tablas.items():
        quitar = [c for c in tabla.column_names if c in TODAS_PRIVADAS]
        publicas[nombre] = tabla.drop_columns(quitar)
    meta = publicas["meta"].to_pylist()
    for fila in meta:
        if fila["clave"] == "publico":
            fila["valor"] = "si"
    publicas["meta"] = pa.Table.from_pylist(meta, schema=ESQUEMA_META)
    return publicas


def escribir_base(salida: Path, tablas: dict[str, pa.Table]) -> None:
    """Escribe una base nueva en un temporal y la pone en su lugar (nunca queda una base a medias)."""
    salida.parent.mkdir(parents=True, exist_ok=True)
    temporal = salida.with_name(salida.name + ".tmp")
    temporal.unlink(missing_ok=True)
    con = duckdb.connect(str(temporal))
    try:
        for nombre, tabla in tablas.items():
            con.register("_t", tabla)
            con.execute(f"create table {nombre} as select * from _t")
            con.unregister("_t")
        con.execute("checkpoint")
    finally:
        con.close()
    temporal.replace(salida)
