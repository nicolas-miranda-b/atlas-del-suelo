"""``atlas.json`` para la página del sitio (contrato versión 1), desde una base de ``atlas derivar``.

Todo lo que sale de aquí es **público**: solo hechos de los avisos. Nunca títulos, calles,
coordenadas exactas, nombres de oficinas ni datos personales. La ubicación de un proyecto es el
centro de su celda H3 de resolución 9 (4 decimales), las cifras agregadas con n < 5 son nulas y el
JSON se valida contra :class:`AtlasWeb` (el mismo esquema que ``docs/atlas-web.schema.json``) antes de
escribirse.

Contenido (ver ``docs/metodo.md`` §20):

* ``corredores``: los polígonos de ``config/corredores.geojson`` (anillo exterior, [lon, lat]), con su
  departamento y su ciudad: hay corredores de varias ciudades y el sitio filtra por esas claves;
* ``proyectos``: los proyectos de un corredor, con etapa, entrega anunciada y su fuente;
* ``unidades``: los departamentos en venta activos dentro de un corredor (para los comparables);
* ``oferta_corredor``: n, USD/m² (p10, mediana, p90) y mezcla por dormitorios y etapa, por mes;
* ``cambios``: proyecto nuevo, cambio de precio, entrega reprogramada y proyecto que deja de verse,
  de los últimos 60 días (como mucho 200);
* ``calidad``: cuánto falta (sin proyecto, sin dormitorios, sin etapa...).

:func:`ejemplo` arma un ``atlas.json`` **sintético** (``"ejemplo": true``) con proyectos, nombres y
precios inventados, para que el sitio tenga con qué trabajar mientras no se publica.
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from statistics import median, quantiles
from typing import TYPE_CHECKING, Annotated, Any, Literal

import h3
from pydantic import BaseModel, ConfigDict, Field

from atlas import almacen, corredores

if TYPE_CHECKING:
    from atlas.cobertura import Cobertura
    from atlas.normativa import Zona

VERSION = 1
N_MINIMO = 5
#: Más dormitorios que esto en «un departamento» es un edificio entero mal rotulado (RE/MAX llama
#: «Hotel/Edificio de apartamentos» a un edificio y la normalización lo deja como departamento): va sin dato.
MAX_DORMITORIOS = 10
DIAS_CAMBIOS = 60
MAX_CAMBIOS = 200
FUENTE = "Century 21 Bolivia (c21.com.bo) y RE/MAX Bolivia (remax.bo), listados públicos"
AVISO = (
    "Precio pedido, no de cierre. Fuentes: Century 21 Bolivia (c21.com.bo) y RE/MAX Bolivia (remax.bo), "
    "listados públicos. Una unidad publicada en los dos portales se cuenta una vez. "
    "Unidades anunciadas no es inventario: cuenta avisos, y la salida de un aviso no se cuenta como venta. "
    "Cifras con menos de 5 avisos, ocultas."
)

Etapa = Literal["preventa", "en_obra", "a_estrenar", "usado"]
FuenteDato = Literal["titulo", "ficha", "registro", "modelo"]
TipoCambio = Literal["nuevo_proyecto", "cambio_precio", "entrega_reprogramada", "deja_de_verse"]
Fecha = str
_FECHA = r"^\d{4}-\d{2}-\d{2}$"
_MES = r"^\d{4}-\d{2}$"

#: Cómo se llama en el contrato la fuente que la base llama distinto.
FUENTES = {"encabezado": "titulo", "ficha": "ficha", "registro": "registro", "modelo": "modelo"}
#: Categorías de dormitorios de la base → claves de la mezcla.
MEZCLA = {"mono": "0", "1": "1", "2": "2", "3": "3", "4+": "4", "sin_dato": "sd"}
ETAPAS: tuple[Etapa, ...] = ("preventa", "en_obra", "a_estrenar", "usado")
_ORDEN_CAMBIOS = {"nuevo_proyecto": 0, "entrega_reprogramada": 1, "deja_de_verse": 2, "cambio_precio": 3}


# ---- Esquema (contrato) ---------------------------------------------------------------- #


class _Modelo(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TipoCambioWeb(_Modelo):
    valor: float = Field(gt=0)
    fecha: Fecha = Field(pattern=_FECHA)
    fuente: str


class CorredorWeb(_Modelo):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    nombre: str
    estado: Literal["borrador", "revisado"]
    anillo: list[tuple[float, float]] = Field(min_length=4, description="[lon, lat], 4 decimales, cerrado")
    # Agregadas después de la versión 1 del contrato (corredores de varias ciudades, docs/metodo.md §26).
    departamento: str | None = Field(default=None, description="departamento del corredor («Santa Cruz», «La Paz»…)")
    ciudad: str | None = Field(
        default=None, description="ciudad o área urbana; null en los corredores que no la declaran"
    )


class EntregaWeb(_Modelo):
    anio: int = Field(ge=2000, le=2045)
    mes: int | None = Field(ge=1, le=12)
    fuente: FuenteDato


class ProyectoWeb(_Modelo):
    id: str = Field(pattern=r"^[pr]-[a-z0-9-]+$")
    nombre: str | None
    corredor: str | None
    h3: str | None = Field(description="celda H3 de resolución 9")
    lon: float | None = Field(description="centro de la celda H3, 4 decimales")
    lat: float | None
    etapa: Etapa | None
    etapa_fuente: FuenteDato | None
    entrega: EntregaWeb | None
    unidades_anunciadas: int = Field(ge=0)
    unidades_disponibles: int = Field(ge=0)
    oficinas: int = Field(ge=0)
    primera_vez: Fecha = Field(pattern=_FECHA)
    ultima_vez: Fecha = Field(pattern=_FECHA)
    usd_m2_mediana: int | None = Field(description="null si n < 5")
    revision: bool


class UnidadWeb(_Modelo):
    p: str | None = Field(description="id de proyecto o null (sin asignar)")
    c: str
    d: int | None = Field(ge=0, le=MAX_DORMITORIOS, description="dormitorios; 0 = monoambiente")
    m2: float | None
    usd: int | None
    um2: int | None = Field(description="USD/m²; null si no es plausible")
    e: Etapa | None
    fa: Fecha | None = Field(pattern=_FECHA)
    url: str | None
    # Agregada después de la versión 1 del contrato.
    f: str | None = Field(default=None, pattern=r"^[a-z0-9]+$", description="portal del aviso (c21, remax)")


class OfertaWeb(_Modelo):
    c: str
    mes: str = Field(pattern=_MES)
    n: int = Field(ge=0)
    um2_p50: int | None
    um2_p10: int | None
    um2_p90: int | None
    mezcla: dict[Literal["0", "1", "2", "3", "4", "sd"], float] | None
    etapa: dict[Literal["preventa", "en_obra", "a_estrenar", "usado", "sd"], float] | None


class CambioWeb(_Modelo):
    fecha: Fecha = Field(pattern=_FECHA)
    tipo: TipoCambio
    p: str | None
    c: str | None
    detalle: str


class CalidadWeb(_Modelo):
    unidades_sin_proyecto: int = Field(ge=0)
    unidades_sin_dormitorios: int = Field(ge=0)
    unidades_sin_etapa: int = Field(ge=0)
    proyectos_con_entrega: int = Field(ge=0)
    coordenadas_sospechosas_excluidas: int = Field(ge=0)
    # Agregadas después de la versión 1 del contrato (los cambios solo agregan claves).
    unidades_con_ficha: int = Field(ge=0)
    saltos_absurdos_excluidos: int = Field(ge=0)
    # Agregadas con RE/MAX (segunda fuente): lo que no entra en `unidades`.
    duplicados_entre_portales: int = Field(
        default=0, ge=0, description="unidades activas que ya cuentan por el aviso de otro portal"
    )
    no_disponibles_excluidas: int = Field(
        default=0, ge=0, description="avisos activos que el portal marca vendidos, alquilados o reservados"
    )


# ---- Lote (etapa 5): claves agregadas a la versión 1 ---------------------------------- #

EstadoRegla = Literal["verificado", "por_verificar"]
ValorRegla = float | int | bool | str | None


class ReglaWeb(_Modelo):
    clave: str
    nombre: str
    valor: ValorRegla
    unidad: str | None
    estado: EstadoRegla
    verificado_el: Fecha | None = Field(pattern=_FECHA)
    cita: str | None = Field(description="artículo y página del PDF del Código de Urbanismo y Obras")
    url: str | None
    nota: str | None


class NormativaWeb(_Modelo):
    zona: str = Field(pattern=r"^[a-z0-9-]+$")
    nombre: str
    codigo: str
    corredor: str | None
    ubicacion: str
    aplicacion: str
    aviso: str
    reglas: list[ReglaWeb]


class SupuestoWeb(_Modelo):
    clave: str
    nombre: str
    valor: float | int | bool
    unidad: str
    fuente: str = Field(description="la fuente, o «supuesto» y de dónde sale")


class EscenarioSupuestoWeb(_Modelo):
    clave: str
    nombre: str
    costo: float = Field(description="multiplica el costo de obra")
    precio: float = Field(description="multiplica el precio de venta")
    meses_atraso: int = Field(ge=0, description="se suman al plazo de obra")


class DependenciaWeb(_Modelo):
    nombre: str
    repo: str
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    uso: str


class LoteSupuestosWeb(_Modelo):
    aviso: str
    capacidad: list[SupuestoWeb]
    precio_maximo: list[SupuestoWeb]
    escenarios: list[EscenarioSupuestoWeb]
    dependencias: list[DependenciaWeb]


class LoteEntradaWeb(_Modelo):
    superficie: float = Field(gt=0, description="m²")
    frente: float = Field(gt=0, description="m")
    fondo: float | None = Field(gt=0, description="m; null = superficie / frente")
    esquina: bool


class TipologiaWeb(_Modelo):
    d: int = Field(ge=0, description="dormitorios; 0 = monoambiente")
    m2: float = Field(gt=0)
    p: float = Field(gt=0, le=1, description="fracción de las unidades")


class SupuestosCapacidadWeb(_Modelo):
    vendible_computable: float
    eficiencia: float
    computable_por_planta: float
    planta_minima_m2: float
    categoria_retiro: int = Field(ge=1, le=3)
    ecosostenible: bool
    niveles_max: int = Field(ge=1)


class PlantaWeb(_Modelo):
    n: int = Field(ge=1)
    parte: Literal["basamento", "torre"]
    m2: float
    computable: float


class UnidadesTipoWeb(_Modelo):
    d: int = Field(ge=0)
    m2: float
    n: int = Field(ge=0)


class EstacionamientosWeb(_Modelo):
    base: int = Field(ge=0)
    visitas: int = Field(ge=0)
    total: int = Field(ge=0)


class CapacidadWeb(_Modelo):
    huella_m2: float
    ocupacion: float
    m2_computables_norma: float
    m2_computables: float
    limitado_por: Literal["indice", "retiros", "niveles_max"]
    pisos: int = Field(ge=0)
    niveles_basamento: int = Field(ge=0)
    niveles_torre: int = Field(ge=0)
    altura_m: float
    m2_vendibles: float
    m2_vendibles_usados: float
    m2_construidos: float
    eficiencia_efectiva: float
    unidades: list[UnidadesTipoWeb]
    unidades_total: int = Field(ge=0)
    estacionamientos: EstacionamientosWeb
    m2_estacionamiento: float
    area_uso_colectivo_m2: float
    plantas: list[PlantaWeb] | None
    avisos: list[str]


class PrecioTipologiaWeb(_Modelo):
    d: int = Field(ge=0)
    um2: int | None = Field(description="mediana de USD/m² pedidos en el corredor; null si n < 5")
    n: int = Field(ge=0)
    fuente: Literal["tipologia", "corredor", "manual", "sin_dato"]


class EscenarioResultadoWeb(_Modelo):
    clave: str
    nombre: str
    precio_maximo: int
    delta: int
    delta_pct: float | None


class ConfiguracionWeb(_Modelo):
    nombre: str
    mezcla: list[TipologiaWeb]
    supuestos: SupuestosCapacidadWeb
    capacidad: CapacidadWeb
    precios: list[PrecioTipologiaWeb]
    precio_m2: float | None = Field(description="precio de lista promedio, USD por m² vendible")
    absorcion: float | None = Field(description="unidades por mes")
    ventas_usd: int | None
    precio_maximo: int | None = Field(description="USD; negativo si ni regalado alcanza la tasa exigida")
    precio_maximo_m2_lote: int | None
    incidencia: float | None = Field(description="precio máximo / ventas")
    metodo: str | None
    sensibilidad: list[EscenarioResultadoWeb]


class LoteEjemploWeb(_Modelo):
    id: str = Field(pattern=r"^ej-[a-z0-9-]+$")
    nombre: str
    hipotetico: Literal[True]
    zona: str
    corredor: str
    lote: LoteEntradaWeb
    configuraciones: list[ConfiguracionWeb]


class NormaWeb(_Modelo):
    """Las reglas numéricas que usa la capacidad (las de ``atlas.lote.Norma``)."""

    zona: str
    ia: float
    rfo: float
    lmc: float
    niveles_basamento: int
    altura_piso: float
    apoyo: float
    retiro: list[float] = Field(min_length=3, max_length=3)
    incremento: list[float] = Field(min_length=3, max_length=3)
    incentivo_eco: float
    est_mayor_80: float
    est_menor_80: float
    est_visitas: float
    modulo_est: float
    uso_colectivo: float


class CasoCapacidadWeb(_Modelo):
    id: str = Field(pattern=r"^cap-\d{2}$")
    tipo: Literal["capacidad"]
    zona: str
    lote: LoteEntradaWeb
    norma: NormaWeb
    mezcla: list[TipologiaWeb]
    supuestos: SupuestosCapacidadWeb
    salida: CapacidadWeb


class SalidaResidualWeb(_Modelo):
    precio_maximo: float
    metodo: str
    ventas_usd: float


class CasoResidualWeb(_Modelo):
    id: str = Field(pattern=r"^res-\d{2}$")
    tipo: Literal["precio_maximo"]
    descripcion: str
    parametros: dict[str, float | int | bool] = Field(
        description="los Parametros de factibilidad-inmobiliaria (inmobiliario.config.Parametros)"
    )
    salida: SalidaResidualWeb


CasoParidadWeb = Annotated[CasoCapacidadWeb | CasoResidualWeb, Field(discriminator="tipo")]


# ---- Cobertura (etapa 6): clave agregada a la versión 1 -------------------------------------- #


class EtapaCoberturaWeb(_Modelo):
    unidades: int = Field(ge=0)
    m2: int = Field(ge=0)


class OfertaCoberturaWeb(_Modelo):
    portales: list[str]
    unidades: int = Field(ge=0, description="avisos activos de departamentos en venta nuevos (no es inventario)")
    m2: int = Field(ge=0, description="m² construidos de esos avisos (los plausibles)")
    por_etapa: dict[Literal["preventa", "en_obra", "a_estrenar"], EtapaCoberturaWeb]
    unidades_sin_m2: int = Field(ge=0)
    sin_etapa: int = Field(ge=0, description="avisos sin etapa: no cuentan")
    m2_sin_etapa: int = Field(ge=0)
    varias_tipologias: int = Field(ge=0)
    duplicados_descontados: int | None = Field(ge=0, description="null si la base no marca repetidos")


class CifraCoberturaWeb(_Modelo):
    clave: str
    nombre: str
    valor: float | None
    unidad: Literal["m2", "obras", "permisos", "porcentaje"]
    magnitud: Literal["flujo_anual", "flujo_parcial", "stock", "participacion"]
    periodo: str
    ambito: str
    cubre: str
    preliminar: bool
    estado: EstadoRegla
    verificado_el: Fecha | None = Field(pattern=_FECHA)
    fuente: str
    url: str
    ubicacion: str = Field(description="hoja y celda, página o cuadro del documento")
    consultado_el: Fecha = Field(pattern=_FECHA)
    nota: str | None


class ComparacionCoberturaWeb(_Modelo):
    cifra: str = Field(description="clave de la cifra comparada")
    estado: EstadoRegla
    razon: float | None = Field(description="m² del Atlas / m² de la cifra; orden de magnitud, no cobertura")
    orden: str | None = Field(description="fracción 1/N más cercana en escala logarítmica («≈ 1/25») o «≈ N veces»")
    meses: float | None = Field(description="contra un flujo anual: a cuántos meses de ese flujo equivale")
    razon_con_sin_etapa: float | None = Field(description="la razón si los avisos sin etapa también fueran nuevos")
    explicacion: str


class CoberturaWeb(_Modelo):
    aviso: str
    fecha_datos: str
    ambito: str
    zonas_portal: list[str]
    atlas: OfertaCoberturaWeb
    cifras: list[CifraCoberturaWeb]
    comparaciones: list[ComparacionCoberturaWeb]
    sin_comparable: str | None
    limites: list[str]


class AtlasWeb(_Modelo):
    """``atlas.json``, versión 1. Los cambios futuros solo agregan claves."""

    model_config = ConfigDict(extra="forbid", title="atlas.json (Atlas del Suelo, contrato versión 1)")

    version: Literal[1]
    ejemplo: bool
    aviso: str
    fecha_datos: Fecha = Field(pattern=_FECHA)
    primera_fecha: Fecha = Field(pattern=_FECHA)
    tc: TipoCambioWeb | None
    corredores: list[CorredorWeb]
    proyectos: list[ProyectoWeb]
    unidades: list[UnidadWeb]
    oferta_corredor: list[OfertaWeb]
    cambios: list[CambioWeb] = Field(max_length=MAX_CAMBIOS)
    calidad: CalidadWeb
    # Piloto de lote (etapa 5), agregadas a la versión 1: nulas si se exporta sin normativa.
    normativa: list[NormativaWeb] | None = None
    lote_supuestos: LoteSupuestosWeb | None = None
    lotes_ejemplo: list[LoteEjemploWeb] | None = None
    casos_paridad: list[CasoParidadWeb] | None = None
    # Cobertura (etapa 6), agregada a la versión 1: nula sin config/cobertura.yaml.
    cobertura: CoberturaWeb | None = None


def esquema_json() -> dict[str, Any]:
    """El JSON Schema del contrato (lo que va en ``docs/atlas-web.schema.json``)."""
    esquema = AtlasWeb.model_json_schema()
    esquema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return esquema


def texto_esquema() -> str:
    return json.dumps(esquema_json(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


# ---- Utilidades -------------------------------------------------------------------------- #


def _entero(valor: float | None) -> int | None:
    return None if valor is None else round(valor)


def _dormitorios(valor: int | None) -> int | None:
    """Los dormitorios del aviso, o nulo si no son plausibles para un departamento."""
    return valor if valor is not None and 0 <= valor <= MAX_DORMITORIOS else None


def _fecha(valor: date | None) -> str | None:
    return valor.isoformat() if valor else None


def centro_h3(celda: str | None) -> tuple[float | None, float | None]:
    """``(lon, lat)`` del centro de la celda, a 4 decimales."""
    if not celda:
        return None, None
    lat, lon = h3.cell_to_latlng(celda)
    return round(lon, 4), round(lat, 4)


_URL_C21 = re.compile(r"^(https://[^/?#]+/propiedad/\d+)(?:_([^?#]*))?")
#: RE/MAX: ``/propiedad/{palabras}-{código MLS n-n}``. El código MLS es parte del enlace y se deja.
_URL_REMAX = re.compile(r"^(https://remax\.bo/propiedad/)([a-z0-9-]*?)-?(\d+-\d+)$")


def url_publica(url: str | None) -> str | None:
    """El enlace a la ficha original, sin secuencias de 7 o más dígitos en el slug (un teléfono en el título)."""
    if not url:
        return None
    remax = _URL_REMAX.match(url)
    if remax:
        palabras = re.sub(r"-{2,}", "-", re.sub(r"\d{7,}", "", remax.group(2))).strip("-")
        return remax.group(1) + (f"{palabras}-" if palabras else "") + remax.group(3)
    encontrada = _URL_C21.match(url)
    if not encontrada:
        return re.sub(r"\d{7,}", "", url)
    slug = re.sub(r"-{2,}", "-", re.sub(r"\d{7,}", "", encontrada.group(2) or "")).strip("-")
    return encontrada.group(1) + (f"_{slug}" if slug else "")


def nombre_para_mostrar(nombre: str | None) -> str | None:
    """«FICTICIO» → «Ficticio»; una sigla sin vocales («KW») y lo que ya tiene mayúsculas y minúsculas, igual."""
    if not nombre:
        return None
    nombre = " ".join(nombre.split())
    if not (nombre.isupper() or nombre.islower()):
        return nombre
    palabras = []
    for palabra in nombre.split():
        sigla = not re.search(r"[aeiouáéíóú]", palabra, re.IGNORECASE) or re.fullmatch(r"[ivxlc]+", palabra, re.I)
        palabras.append(palabra.upper() if sigla or any(c.isdigit() for c in palabra) else palabra.capitalize())
    return " ".join(palabras)


def _numero(valor: float, decimales: int = 0) -> str:
    """Número con punto de miles y coma decimal («120.000», «5,0»)."""
    texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "§").replace(".", ",").replace("§", ".")


def _anillo(corredor: corredores.Corredor) -> list[tuple[float, float]]:
    """El anillo exterior más grande, en [lon, lat] con 4 decimales y cerrado."""

    def area(anillo: Sequence[tuple[float, float]]) -> float:
        return abs(sum(a[1] * b[0] - b[1] * a[0] for a, b in zip(anillo, [*anillo[1:], anillo[0]], strict=True)))

    exterior = max((p[0] for p in corredor.poligonos), key=area)
    puntos = [(round(lon, 4), round(lat, 4)) for lat, lon in exterior]
    if puntos[0] != puntos[-1]:
        puntos.append(puntos[0])
    return puntos


def corredores_web(lista: Sequence[corredores.Corredor]) -> list[dict[str, Any]]:
    return [
        {
            "id": c.id,
            "nombre": c.nombre,
            "estado": c.estado if c.estado in ("borrador", "revisado") else "borrador",
            "anillo": _anillo(c),
            "departamento": c.departamento,
            "ciudad": c.ciudad,
        }
        for c in lista
        if c.poligonos
    ]


def validar(datos: Mapping[str, Any]) -> dict[str, Any]:
    """Valida contra el contrato y devuelve el JSON tal como se escribe."""
    return AtlasWeb.model_validate(datos).model_dump(mode="json")


def escribir(salida: Path, datos: Mapping[str, Any]) -> int:
    """Valida y escribe el JSON compacto (atómico). Devuelve los bytes escritos."""
    texto = json.dumps(validar(datos), ensure_ascii=False, separators=(",", ":"))
    contenido = texto.encode("utf-8")
    almacen.escribir_atomico(salida, contenido)
    return len(contenido)


# ---- Exportación desde la base -------------------------------------------------------------- #


def _filas(con: Any, sql: str, parametros: Sequence[Any] = ()) -> list[dict[str, Any]]:
    cursor = con.execute(sql, list(parametros))
    nombres = [d[0] for d in cursor.description or []]
    return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


def _columnas(con: Any, tabla: str) -> set[str]:
    return {fila[0] for fila in con.execute(f"describe {tabla}").fetchall()}


def _proyecto(fila: Mapping[str, Any]) -> dict[str, Any]:
    lon, lat = centro_h3(fila["h3_9"])
    entrega = None
    if fila["entrega_anio"]:
        entrega = {
            "anio": fila["entrega_anio"],
            "mes": fila["entrega_mes"],
            "fuente": FUENTES.get(fila["entrega_fuente"] or "", "modelo"),
        }
    return {
        "id": fila["id_proyecto"],
        "nombre": nombre_para_mostrar(fila["nombre"]),
        "corredor": fila["corredor"],
        "h3": fila["h3_9"],
        "lon": lon,
        "lat": lat,
        "etapa": fila["etapa"],
        "etapa_fuente": FUENTES.get(fila["etapa_fuente"] or "") if fila["etapa"] else None,
        "entrega": entrega,
        "unidades_anunciadas": fila["unidades_anunciadas"],
        "unidades_disponibles": fila["unidades_disponibles"],
        "oficinas": fila["n_oficinas"],
        "primera_vez": _fecha(fila["primera_vez"]),
        "ultima_vez": _fecha(fila["ultima_vez"]),
        "usd_m2_mediana": _entero(fila["usd_m2_mediana"]) if (fila["n_precios"] or 0) >= N_MINIMO else None,
        "revision": bool(fila["nombre_repetido_lejos"]),
    }


def _oferta(filas: Iterable[Mapping[str, Any]], ids: set[str]) -> list[dict[str, Any]]:
    por_mes: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for fila in filas:
        if fila["corredor"] in ids:
            por_mes[(fila["corredor"], fila["mes"])].append(fila)
    salida = []
    for (corredor, mes), grupo in sorted(por_mes.items()):
        total = next(f for f in grupo if f["dormitorios"] == "todos" and f["etapa"] == "todas")
        n = total["n_avisos"]
        visible = n >= N_MINIMO
        mezcla = dict.fromkeys(("0", "1", "2", "3", "4", "sd"), 0.0)
        etapas = dict.fromkeys((*ETAPAS, "sd"), 0.0)
        for fila in grupo:
            if fila["etapa"] == "todas" and fila["dormitorios"] != "todos":
                mezcla[MEZCLA[fila["dormitorios"]]] = round(fila["participacion"], 2)
            elif fila["dormitorios"] == "todos" and fila["etapa"] != "todas":
                etapas["sd" if fila["etapa"] == "sin_dato" else fila["etapa"]] = round(fila["participacion"], 2)
        salida.append(
            {
                "c": corredor,
                "mes": mes,
                "n": n,
                "um2_p50": _entero(total["usd_m2_mediana"]) if visible else None,
                "um2_p10": _entero(total["usd_m2_p10"]) if visible else None,
                "um2_p90": _entero(total["usd_m2_p90"]) if visible else None,
                "mezcla": mezcla if visible else None,
                "etapa": etapas if visible else None,
            }
        )
    return salida


def _cambios(
    con: Any,
    proyectos: Sequence[Mapping[str, Any]],
    fecha_datos: date,
    primera_fecha: date,
    anterior: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    desde = fecha_datos - timedelta(days=DIAS_CAMBIOS)
    cambios: list[dict[str, Any]] = []
    ids = {p["id"]: p for p in proyectos}

    for proyecto in proyectos:
        primera = date.fromisoformat(proyecto["primera_vez"])
        if primera > primera_fecha and primera >= desde:
            detalle = f"{proyecto['unidades_anunciadas']} unidades anunciadas"
            if proyecto["etapa"]:
                detalle += f", {proyecto['etapa'].replace('_', ' ')}"
            cambios.append(
                {
                    "fecha": proyecto["primera_vez"],
                    "tipo": "nuevo_proyecto",
                    "p": proyecto["id"],
                    "c": proyecto["corredor"],
                }
                | {"detalle": detalle}
            )

    columnas_historial = _columnas(con, "historial_precios")
    plausible = "coalesce(h.precio_plausible, true)" if "precio_plausible" in columnas_historial else "true"
    for fila in _filas(
        con,
        f"""
        select h.fecha, h.evento, h.precio, h.precio_anterior, h.moneda, h.variacion_pct,
               a.id_proyecto, a.corredor, a.categoria_dormitorios
        from historial_precios h
        join avisos_actuales a on a.portal = h.portal and a.id_aviso = h.id_aviso
        where h.evento in ('baja', 'sube') and {plausible}
          and a.operacion = 'venta' and a.tipo = 'departamento' and a.corredor is not null
          and h.fecha >= ? and h.fecha <= ?
        order by h.fecha desc, a.id_aviso
        """,
        [desde, fecha_datos],
    ):
        tipologia = {
            None: "",
            "mono": "monoambiente",
            "1": "de 1 dormitorio",
            "4+": "de 4 o más dormitorios",
        }.get(fila["categoria_dormitorios"], f"de {fila['categoria_dormitorios']} dormitorios")
        moneda = "Bs" if fila["moneda"] == "BOB" else "USD"
        verbo = "Rebaja" if fila["evento"] == "baja" else "Alza"
        detalle = (
            f"{verbo} de {_numero(abs(fila['variacion_pct'] or 0), 1)} % en un departamento {tipologia}".rstrip()
            + f" ({moneda} {_numero(fila['precio_anterior'])} → {_numero(fila['precio'])})"
        )
        cambios.append(
            {
                "fecha": _fecha(fila["fecha"]),
                "tipo": "cambio_precio",
                "p": fila["id_proyecto"] if fila["id_proyecto"] in ids else None,
                "c": fila["corredor"],
                "detalle": detalle,
            }
        )

    for fila in _filas(
        con,
        """
        select u.id_proyecto, max(a.fecha_retiro) as fecha, count(*) as n
        from unidades_proyecto u join avisos_actuales a on a.portal = u.portal and a.id_aviso = u.id_aviso
        group by 1 having bool_and(a.estado = 'retirado')
        """,
    ):
        sin_avisos = ids.get(fila["id_proyecto"])
        if sin_avisos and fila["fecha"] and desde <= fila["fecha"] <= fecha_datos:
            cambios.append(
                {
                    "fecha": _fecha(fila["fecha"]),
                    "tipo": "deja_de_verse",
                    "p": fila["id_proyecto"],
                    "c": sin_avisos["corredor"],
                    "detalle": f"Sus {fila['n']} avisos se retiraron (3 corridas completas sin verlos); "
                    "no es una venta",
                }
            )

    if anterior and not anterior.get("ejemplo"):
        previos = {p["id"]: p for p in anterior.get("proyectos", [])}
        for proyecto in proyectos:
            antes, ahora = (previos.get(proyecto["id"]) or {}).get("entrega"), proyecto["entrega"]
            if antes and ahora and (antes["anio"], antes["mes"]) != (ahora["anio"], ahora["mes"]):
                cambios.append(
                    {
                        "fecha": fecha_datos.isoformat(),
                        "tipo": "entrega_reprogramada",
                        "p": proyecto["id"],
                        "c": proyecto["corredor"],
                        "detalle": f"Entrega anunciada de {_mes_anio(antes)} a {_mes_anio(ahora)} ({ahora['fuente']})",
                    }
                )
        for cambio in anterior.get("cambios", []):
            if (
                cambio.get("tipo") == "entrega_reprogramada"
                and desde.isoformat() <= cambio["fecha"] < fecha_datos.isoformat()
            ):
                cambios.append(dict(cambio))

    unicos = {(c["fecha"], c["tipo"], c["p"], c["c"], c["detalle"]): c for c in cambios}
    ordenados = sorted(unicos.values(), key=lambda c: (c["fecha"], -_ORDEN_CAMBIOS[c["tipo"]]), reverse=True)
    return ordenados[:MAX_CAMBIOS]


def _mes_anio(entrega: Mapping[str, Any]) -> str:
    return f"{entrega['mes']}/{entrega['anio']}" if entrega.get("mes") else str(entrega["anio"])


def _lote(zonas: Mapping[str, Zona] | None, unidades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Las claves del piloto de lote (vacías sin normativa). Necesitan el extra ``lote``."""
    if not zonas:
        return {}
    from atlas import lote_web

    return lote_web.seccion(zonas, unidades)


def _cobertura(base: Path, cobertura: Cobertura | None) -> dict[str, Any]:
    """La clave ``cobertura`` (vacía sin ``config/cobertura.yaml``), ver ``docs/metodo.md`` §23."""
    if cobertura is None:
        return {}
    from atlas import cobertura as modulo

    return {"cobertura": modulo.seccion_web(modulo.medir(base, cobertura.ambito_atlas), cobertura)}


def _cobertura_ejemplo(
    unidades: list[dict[str, Any]],
    fecha: date,
    cobertura: Cobertura | None,
    lista_corredores: Sequence[corredores.Corredor],
) -> dict[str, Any]:
    """En el ejemplo, la oferta es la de las unidades inventadas (las cifras oficiales son las reales).

    Solo cuentan las unidades de corredores del departamento del ámbito (la cobertura es de Santa Cruz).
    """
    if cobertura is None:
        return {}
    from atlas import cobertura as modulo

    departamento = cobertura.ambito_atlas.departamento
    del_ambito = {c.id for c in lista_corredores if c.departamento in (None, departamento)}
    oferta = modulo.oferta_de_unidades([u for u in unidades if u["c"] in del_ambito], fecha.isoformat())
    return {"cobertura": modulo.seccion_web(oferta, cobertura, ejemplo=True)}


def exportar(
    base: Path,
    lista_corredores: Sequence[corredores.Corredor],
    *,
    anterior: Mapping[str, Any] | None = None,
    zonas: Mapping[str, Zona] | None = None,
    cobertura: Cobertura | None = None,
) -> dict[str, Any]:
    """Arma el ``atlas.json`` (ya validado) desde una base de ``atlas derivar`` (local o pública).

    Con ``zonas`` (``config/normativa``) agrega las claves del piloto de lote (``docs/metodo.md`` §22) y
    con ``cobertura`` (``config/cobertura.yaml``), la clave ``cobertura`` (§23).
    """
    import duckdb

    ids_corredores = {c.id for c in lista_corredores}
    with duckdb.connect(str(base), read_only=True) as con:
        meta = {f["clave"]: f["valor"] for f in _filas(con, "select clave, valor from meta")}
        fecha_datos = date.fromisoformat(meta.get("ultima_corrida_completa") or meta["fecha_datos"])
        primera = con.execute("select min(primera_vez) from avisos_actuales").fetchone()
        primera_fecha: date = primera[0] if primera and primera[0] else fecha_datos
        tc = None
        if meta.get("tipo_cambio_bob_por_usd"):
            tc = {
                "valor": round(float(meta["tipo_cambio_bob_por_usd"]), 4),
                "fecha": meta["tipo_cambio_fecha"],
                "fuente": "BCB, tipo de cambio oficial",
            }

        proyectos = [
            _proyecto(f)
            for f in _filas(con, "select * from proyectos where corredor is not null order by corredor, id_proyecto")
            if f["corredor"] in ids_corredores
        ]
        etapa_proyecto = {p["id"]: p["etapa"] for p in proyectos}

        columnas = _columnas(con, "avisos_actuales")
        con_ficha = "ficha_fecha is not null" if "ficha_fecha" in columnas else "false"
        salto = "bandera_salto_absurdo" if "bandera_salto_absurdo" in columnas else "false"
        duplicado = "duplicado_de is not null" if "duplicado_de" in columnas else "false"
        vendido = "coalesce(bandera_no_disponible, false)" if "bandera_no_disponible" in columnas else "false"
        avisos = _filas(
            con,
            f"""
            select portal, id_aviso, id_proyecto, corredor, dormitorios, m2_construidos, precio_usd, usd_m2,
                   apto_agregados, etapa, fecha_alta_portal, url, motivo_sin_asignar,
                   {con_ficha} as con_ficha, {salto} as salto, {duplicado} as duplicado, {vendido} as vendido
            from avisos_actuales
            where operacion = 'venta' and tipo = 'departamento' and corredor is not null and estado = 'activo'
            order by corredor, id_proyecto nulls last, length(id_aviso), id_aviso
            """,
        )
        avisos = [a for a in avisos if a["corredor"] in ids_corredores]
        # Una unidad en dos portales va una vez; lo que el portal marca vendido o reservado no es oferta.
        excluidos = Counter(
            "duplicado" if a["duplicado"] else "vendido" for a in avisos if a["duplicado"] or a["vendido"]
        )
        avisos = [a for a in avisos if not (a["duplicado"] or a["vendido"])]
        unidades = []
        for a in avisos:
            proyecto = a["id_proyecto"] if a["id_proyecto"] in etapa_proyecto else None
            unidades.append(
                {
                    "p": proyecto,
                    "c": a["corredor"],
                    "d": _dormitorios(a["dormitorios"]),
                    "m2": round(a["m2_construidos"], 1) if a["m2_construidos"] else None,
                    "usd": _entero(a["precio_usd"]),
                    "um2": _entero(a["usd_m2"]) if a["apto_agregados"] else None,
                    "e": a["etapa"] or (etapa_proyecto.get(proyecto) if proyecto else None),
                    "fa": _fecha(a["fecha_alta_portal"]),
                    "url": url_publica(a["url"]),
                    "f": a["portal"],
                }
            )

        oferta = _oferta(
            _filas(
                con,
                "select * from oferta_corredor_mes where operacion = 'venta' and tipo = 'departamento' "
                "order by corredor, mes",
            ),
            ids_corredores,
        )
        cambios = _cambios(con, proyectos, fecha_datos, primera_fecha, anterior)

    calidad = {
        "unidades_sin_proyecto": sum(1 for u in unidades if u["p"] is None),
        "unidades_sin_dormitorios": sum(1 for u in unidades if u["d"] is None),
        "unidades_sin_etapa": sum(1 for u in unidades if u["e"] is None),
        "proyectos_con_entrega": sum(1 for p in proyectos if p["entrega"]),
        "coordenadas_sospechosas_excluidas": sum(
            1 for a in avisos if a["motivo_sin_asignar"] == "coordenada_sospechosa"
        ),
        "unidades_con_ficha": sum(1 for a in avisos if a["con_ficha"]),
        "saltos_absurdos_excluidos": sum(1 for a in avisos if a["salto"] and not a["apto_agregados"]),
        "duplicados_entre_portales": excluidos["duplicado"],
        "no_disponibles_excluidas": excluidos["vendido"],
    }
    return validar(
        {
            "version": VERSION,
            "ejemplo": False,
            "aviso": AVISO,
            "fecha_datos": fecha_datos.isoformat(),
            "primera_fecha": primera_fecha.isoformat(),
            "tc": tc,
            "corredores": corredores_web([c for c in lista_corredores if c.id in ids_corredores]),
            "proyectos": proyectos,
            "unidades": unidades,
            "oferta_corredor": oferta,
            "cambios": cambios,
            "calidad": calidad,
        }
        | _lote(zonas, unidades)
        | _cobertura(base, cobertura)
    )


def resumen(datos: Mapping[str, Any], bytes_escritos: int) -> str:
    """Conteos del JSON (lo único que se imprime)."""
    por_corredor = Counter(u["c"] for u in datos["unidades"])
    calidad = datos["calidad"]
    return (
        f"### atlas.json ({'ejemplo' if datos['ejemplo'] else 'real'})\n\n"
        f"- Datos al {datos['fecha_datos']} (desde {datos['primera_fecha']}); {bytes_escritos / 1024:.0f} KB\n"
        f"- Corredores: {len(datos['corredores'])}; proyectos: {len(datos['proyectos'])} "
        f"({calidad['proyectos_con_entrega']} con entrega anunciada)\n"
        f"- Unidades: {len(datos['unidades'])} ("
        + ", ".join(f"{k}: {v}" for k, v in sorted(por_corredor.items()))
        + f"); sin proyecto: {calidad['unidades_sin_proyecto']}, sin etapa: {calidad['unidades_sin_etapa']}, "
        f"con ficha: {calidad['unidades_con_ficha']}\n"
        f"- Filas de oferta: {len(datos['oferta_corredor'])}; cambios: {len(datos['cambios'])}\n"
        + (
            f"- Lote: normativa de {len(datos['normativa'])} zonas, {len(datos['lotes_ejemplo'])} lotes hipotéticos, "
            f"{len(datos['casos_paridad'])} casos de paridad\n"
            if datos.get("normativa")
            else "- Lote: sin normativa (las claves del piloto van nulas)\n"
        )
        + _resumen_cobertura(datos.get("cobertura"))
    )


def _resumen_cobertura(cobertura: Mapping[str, Any] | None) -> str:
    if not cobertura:
        return "- Cobertura: sin config/cobertura.yaml (la clave va nula)\n"
    razones = ", ".join(f"{c['cifra']} {c['orden']}" for c in cobertura["comparaciones"] if c["orden"]) or "ninguna"
    return f"- Cobertura: {cobertura['atlas']['unidades']} avisos nuevos en el ámbito; razones: {razones}\n"


# ---- Ejemplo sintético -------------------------------------------------------------------- #

_PREFIJOS = ("Edificio", "Condominio", "Torre")
#: USD/m² base de cada corredor en el ejemplo (inventado, del orden de lo publicado).
_BASE_EJEMPLO = {
    "equipetrol": 1650.0,
    "zona-norte": 1250.0,
    "urubo": 1150.0,
    "zona-oeste": 1200.0,
    "la-paz-zona-sur": 1000.0,
    "cochabamba-norte": 1100.0,
    "cochabamba-sarco": 1050.0,
}
_M2_EJEMPLO = {0: (30, 45), 1: (45, 72), 2: (70, 115), 3: (110, 175), 4: (160, 260)}


def _nombre_ejemplo(rng: random.Random, sigla: str, numero: int) -> str:
    """Un nombre inequívocamente ficticio: «Edificio de ejemplo E-01» (sigla del corredor y número)."""
    return f"{rng.choice(_PREFIJOS)} de ejemplo {sigla}-{numero:02d}"


def siglas_ejemplo(ids: Sequence[str]) -> dict[str, tuple[str, str]]:
    """``id → (prefijo de los ids de proyecto, sigla del nombre)``, sin repetir entre corredores.

    El prefijo son las 3 primeras letras del id (sin guiones) y la sigla, la primera en mayúscula; si ya
    las usó otro corredor, se alargan (``cochabamba-norte`` → ``coc``, ``C``; ``cochabamba-sarco`` → ``coch``, ``CS``).
    """
    salida: dict[str, tuple[str, str]] = {}
    prefijos: set[str] = set()
    siglas: set[str] = set()
    for id_corredor in ids:
        letras = id_corredor.replace("-", "")
        prefijo = next(
            (letras[:n] for n in range(3, len(letras) + 1) if letras[:n] not in prefijos),
            letras + str(len(prefijos)),
        )
        partes = [p for p in id_corredor.split("-") if p]
        candidatas = [letras[:1], "".join(p[0] for p in partes), *(letras[:n] for n in range(2, len(letras) + 1))]
        sigla = next((s.upper() for s in candidatas if s.upper() not in siglas), prefijo.upper())
        prefijos.add(prefijo)
        siglas.add(sigla)
        salida[id_corredor] = (prefijo, sigla)
    return salida


def _celda_dentro(rng: random.Random, corredor: corredores.Corredor) -> str:
    exterior = corredor.poligonos[0][0]
    lats, lons = [p[0] for p in exterior], [p[1] for p in exterior]
    for _ in range(1000):
        lat, lon = rng.uniform(min(lats), max(lats)), rng.uniform(min(lons), max(lons))
        if corredor.contiene(lat, lon):
            celda: str = h3.latlng_to_cell(lat, lon, 9)
            return celda
    raise ValueError(f"no se encontró un punto dentro de {corredor.id}")


def ejemplo(
    lista_corredores: Sequence[corredores.Corredor],
    *,
    semilla: int = 2026,
    zonas: Mapping[str, Zona] | None = None,
    cobertura: Cobertura | None = None,
) -> dict[str, Any]:
    """Un ``atlas.json`` sintético y determinista: proyectos, nombres y precios inventados (y, con
    ``zonas``, el piloto de lote con lotes hipotéticos sobre esos precios; con ``cobertura``, la razón de
    esas unidades inventadas contra las cifras oficiales)."""
    rng = random.Random(semilla)
    fecha_datos, primera_fecha = date(2026, 12, 4), date(2026, 10, 1)
    proyectos: list[dict[str, Any]] = []
    unidades: list[dict[str, Any]] = []
    cambios: list[dict[str, Any]] = []
    meses = ("2026-10", "2026-11", "2026-12")
    oferta: list[dict[str, Any]] = []
    lista = [c for c in lista_corredores if c.poligonos]
    siglas = siglas_ejemplo([c.id for c in lista])
    for corredor in lista:
        prefijo, sigla = siglas[corredor.id]
        base = _BASE_EJEMPLO.get(corredor.id, 1200.0)
        cantidad = {"equipetrol": 26, "zona-norte": 34}.get(corredor.id, 12)
        for i in range(cantidad):
            celda = _celda_dentro(rng, corredor)
            lon, lat = centro_h3(celda)
            etapa: str | None = rng.choices([*ETAPAS, None], weights=(3, 2, 3, 1, 3))[0]
            entrega = None
            if etapa in ("preventa", "en_obra") and rng.random() < 0.6:
                entrega = {
                    "anio": rng.choice((2027, 2027, 2028, 2028, 2029)),
                    "mes": rng.choice((None, *range(1, 13))),
                    "fuente": rng.choice(("titulo", "ficha", "ficha", "registro")),
                }
            nivel = base * rng.uniform(0.8, 1.25) * {"preventa": 0.92, "usado": 0.85}.get(etapa or "", 1.0)
            primera = primera_fecha + timedelta(days=rng.choice((0, 0, 0, rng.randrange(0, 64))))
            id_proyecto = f"p-ej{prefijo}{i:03d}"
            n_unidades = rng.randint(1, 18)
            disponibles = 0
            precios = []
            for _ in range(n_unidades):
                d = rng.choices((0, 1, 2, 3, 4, None), weights=(3, 5, 4, 2, 0.5, 0.7))[0]
                m2 = round(rng.uniform(*_M2_EJEMPLO[d if d is not None else 1]), 1)
                um2 = round(nivel * rng.uniform(0.9, 1.1))
                activa = rng.random() < 0.85
                disponibles += activa
                precios.append(um2)
                if activa:
                    unidades.append(
                        {
                            "p": id_proyecto,
                            "c": corredor.id,
                            "d": d,
                            "m2": m2,
                            "usd": round(m2 * um2 / 500) * 500,
                            "um2": um2,
                            "e": etapa,
                            "fa": (primera - timedelta(days=rng.randrange(0, 400))).isoformat(),
                            "url": None,
                        }
                    )
            proyectos.append(
                {
                    "id": id_proyecto,
                    "nombre": _nombre_ejemplo(rng, sigla, i + 1),
                    "corredor": corredor.id,
                    "h3": celda,
                    "lon": lon,
                    "lat": lat,
                    "etapa": etapa,
                    "etapa_fuente": rng.choice(("titulo", "ficha", "registro")) if etapa else None,
                    "entrega": entrega,
                    "unidades_anunciadas": n_unidades,
                    "unidades_disponibles": disponibles,
                    "oficinas": rng.randint(1, 3),
                    "primera_vez": primera.isoformat(),
                    "ultima_vez": fecha_datos.isoformat()
                    if disponibles
                    else (fecha_datos - timedelta(days=9)).isoformat(),
                    "usd_m2_mediana": round(median(precios)) if len(precios) >= N_MINIMO else None,
                    "revision": rng.random() < 0.05,
                }
            )
            if primera > primera_fecha:
                cambios.append(
                    {
                        "fecha": primera.isoformat(),
                        "tipo": "nuevo_proyecto",
                        "p": id_proyecto,
                        "c": corredor.id,
                        "detalle": f"{n_unidades} unidades anunciadas"
                        + (f", {etapa.replace('_', ' ')}" if etapa else ""),
                    }
                )
        # Unidades sin proyecto (sin nombre en el aviso).
        for _ in range(cantidad * 3):
            d = rng.choices((0, 1, 2, 3, None), weights=(3, 5, 4, 2, 1))[0]
            m2 = round(rng.uniform(*_M2_EJEMPLO[d if d is not None else 1]), 1)
            um2 = round(base * rng.uniform(0.7, 1.3))
            unidades.append(
                {
                    "p": None,
                    "c": corredor.id,
                    "d": d,
                    "m2": m2,
                    "usd": round(m2 * um2 / 500) * 500,
                    "um2": um2 if rng.random() > 0.03 else None,
                    "e": rng.choices([*ETAPAS, None], weights=(1, 1, 2, 1, 6))[0],
                    "fa": (fecha_datos - timedelta(days=rng.randrange(0, 500))).isoformat(),
                    "url": None,
                }
            )
        propias = [u for u in unidades if u["c"] == corredor.id]
        for k, mes in enumerate(meses):
            factor = 1 - 0.01 * (len(meses) - 1 - k)
            valores = sorted(u["um2"] * factor for u in propias if u["um2"])
            deciles = quantiles(valores, n=10)
            n = len(propias) - 4 * (len(meses) - 1 - k)
            mezcla = Counter(MEZCLA[_categoria(u["d"])] for u in propias)
            etapas = Counter(u["e"] or "sd" for u in propias)
            oferta.append(
                {
                    "c": corredor.id,
                    "mes": mes,
                    "n": n,
                    "um2_p50": round(median(valores)),
                    "um2_p10": round(deciles[0]),
                    "um2_p90": round(deciles[-1]),
                    "mezcla": {k2: round(mezcla[k2] / len(propias), 2) for k2 in ("0", "1", "2", "3", "4", "sd")},
                    "etapa": {k2: round(etapas[k2] / len(propias), 2) for k2 in (*ETAPAS, "sd")},
                }
            )
        for _ in range(8):
            proyecto = rng.choice([p for p in proyectos if p["corredor"] == corredor.id])
            variacion = rng.choice((-1, -1, -1, 1)) * rng.uniform(2, 9)
            antes = round(rng.uniform(70_000, 220_000) / 500) * 500
            despues = round(antes * (1 + variacion / 100) / 500) * 500
            cambios.append(
                {
                    "fecha": (fecha_datos - timedelta(days=rng.randrange(0, 60))).isoformat(),
                    "tipo": "cambio_precio",
                    "p": proyecto["id"],
                    "c": corredor.id,
                    "detalle": f"{'Rebaja' if variacion < 0 else 'Alza'} de {_numero(abs(variacion), 1)} % "
                    f"(USD {_numero(antes)} → {_numero(despues)})",
                }
            )
        con_entrega = [p for p in proyectos if p["corredor"] == corredor.id and p["entrega"]]
        if con_entrega:
            proyecto = con_entrega[0]
            ahora = proyecto["entrega"]
            cambios.append(
                {
                    "fecha": (fecha_datos - timedelta(days=12)).isoformat(),
                    "tipo": "entrega_reprogramada",
                    "p": proyecto["id"],
                    "c": corredor.id,
                    "detalle": f"Entrega anunciada de {_mes_anio({**ahora, 'anio': ahora['anio'] - 1})} "
                    f"a {_mes_anio(ahora)} ({ahora['fuente']})",
                }
            )
        sin_ver = [p for p in proyectos if p["corredor"] == corredor.id and not p["unidades_disponibles"]]
        for proyecto in sin_ver[:2]:
            cambios.append(
                {
                    "fecha": proyecto["ultima_vez"],
                    "tipo": "deja_de_verse",
                    "p": proyecto["id"],
                    "c": corredor.id,
                    "detalle": f"Sus {proyecto['unidades_anunciadas']} avisos se retiraron "
                    "(3 corridas completas sin verlos); no es una venta",
                }
            )
    cambios.sort(key=lambda c: (c["fecha"], -_ORDEN_CAMBIOS[c["tipo"]]), reverse=True)
    calidad = {
        "unidades_sin_proyecto": sum(1 for u in unidades if u["p"] is None),
        "unidades_sin_dormitorios": sum(1 for u in unidades if u["d"] is None),
        "unidades_sin_etapa": sum(1 for u in unidades if u["e"] is None),
        "proyectos_con_entrega": sum(1 for p in proyectos if p["entrega"]),
        "coordenadas_sospechosas_excluidas": rng.randint(20, 60),
        "unidades_con_ficha": round(len(unidades) * 0.4),
        "saltos_absurdos_excluidos": 1,
    }
    return validar(
        {
            "version": VERSION,
            "ejemplo": True,
            "aviso": "EJEMPLO SINTÉTICO: proyectos, nombres y precios inventados. " + AVISO,
            "fecha_datos": fecha_datos.isoformat(),
            "primera_fecha": primera_fecha.isoformat(),
            "tc": {"valor": 12.03, "fecha": fecha_datos.isoformat(), "fuente": "BCB, tipo de cambio oficial (ejemplo)"},
            "corredores": corredores_web(lista),
            "proyectos": proyectos,
            "unidades": unidades,
            "oferta_corredor": oferta,
            "cambios": cambios[:MAX_CAMBIOS],
            "calidad": calidad,
        }
        | _lote(zonas, unidades)
        | _cobertura_ejemplo(unidades, fecha_datos, cobertura, lista)
    )


def _categoria(dormitorios: int | None) -> str:
    if dormitorios is None:
        return "sin_dato"
    if dormitorios == 0:
        return "mono"
    return str(dormitorios) if dormitorios < 4 else "4+"


def leer_anterior(ruta: Path | None) -> dict[str, Any] | None:
    """Un ``atlas.json`` anterior, si existe (para la entrega reprogramada)."""
    if ruta is None or not ruta.is_file():
        return None
    datos: dict[str, Any] = json.loads(ruta.read_text(encoding="utf-8"))
    return datos
