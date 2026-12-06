"""Normalización: del crudo diario a las capas de solo agregar.

Por cada partición ``crudo/portal=<p>/fecha=<d>/avisos.jsonl.zst`` se escriben, en la carpeta de
datos (``--datos``, el repo que se publicará):

* ``avistamientos/portal=<p>/fecha=<d>/parte.parquet``: una fila por aviso visto ese día;
* ``versiones/portal=<p>/fecha=<d>/parte.parquet``: una fila por aviso cuyo ``hash_contenido`` (o
  receta) cambió respecto de su última versión conocida, con los campos normalizados que se pueden
  publicar;
* ``corridas/fecha=<d>/corridas.parquet``: copia exacta del archivo del crudo, para unir
  ``id_corrida`` con ``completa`` sin depender del repo del crudo.

Y en la carpeta privada (``--privado``, en el workflow el clon del repo del crudo, que nunca se
publica):

* ``versiones_privadas/portal=<p>/fecha=<d>/parte.parquet``: las mismas filas que ``versiones``, con
  lo que nunca se publica (coordenada exacta, calle, encabezado, precio que el portal oculta, nombre
  de la oficina). Nada de eso entra jamás en la carpeta de datos.

Qué días se procesan: con ``--desde``, todos los del crudo desde esa fecha (relleno). Sin
``--desde``, desde el primer día del crudo que falta en los datos o cuya partición fue reemplazada
después (una repesca que dejó una corrida más completa). La «última versión conocida» sale de las
versiones de los días anteriores al primero que se procesa, así que volver a correr sobre los mismos
días reescribe los mismos archivos y no duplica nada.

Una corrida incompleta se normaliza igual. Que no cuente como ausencia lo deciden las derivadas
(etapa 3) uniendo ``avistamientos.id_corrida`` con ``corridas.corrida_id`` → ``completa``.

Cada portal tiene su normalizador (:data:`NORMALIZADORES`) y su receta de huella; el esquema de las
capas es el mismo para todos. Sin ``portal``, se procesan todos los portales que hay en el crudo.
"""

from __future__ import annotations

import io
import math
import re
import unicodedata
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import h3
import pyarrow as pa
import pyarrow.parquet as pq

from atlas import almacen, c21, huella

RESOLUCION_H3 = 9

#: Rectángulo que contiene a Bolivia (con margen chico). Fuera de él la coordenada es un error.
BBOX_BOLIVIA = {"lat": (-23.0, -9.6), "lon": (-69.7, -57.4)}

#: ``tipoPropiedad`` de C21 → tipo normalizado. Lo que no está aquí es ``otro``.
TIPOS_C21: dict[str, str] = {
    "departamento": "departamento",
    "penthouse": "departamento",
    "casa": "casa",
    "casa_en_condominio": "casa",
    "quinta": "casa",
    "terreno": "terreno",
    "local": "local",
    "oficinas": "oficina",
    "deposito": "galpon",
    "tinglado": "galpon",
    "edificio": "edificio",
    "hotel": "edificio",
    "rural": "rural",
    "rancho": "rural",
    "ganaderas": "rural",
    "agricolas": "rural",
}
TIPOS = ("casa", "departamento", "terreno", "local", "oficina", "galpon", "edificio", "rural", "otro")

#: ``tipoOperacion`` de C21 → operación normalizada.
OPERACIONES_C21: dict[str, str] = {
    "venta": "venta",
    "renta": "alquiler",
    "alquiler": "alquiler",
    "anticretico": "anticretico",
    "anticresis": "anticretico",
}
OPERACIONES = ("venta", "alquiler", "anticretico")

# C21 no tiene la operación «anticrético»: esos avisos se publican como venta o renta y lo dicen en
# el título. Si el título habla de anticrético y no de venta ni alquiler, la operación es anticrético.
_ANTICRETICO = re.compile(r"anticr[eé]tico|anticresis", re.IGNORECASE)
_OTRA_OPERACION = re.compile(r"\b(?:venta|vendo|vende|alquiler|alquilo|alquila|renta)\b", re.IGNORECASE)

#: Unidad de superficie → factor a m². ``sqft`` aparece en 3 avisos con valores que solo tienen
#: sentido como m² (un departamento de «50 sqft»): se toma como m² mal rotulado.
UNIDADES_M2: dict[str, float] = {"m2": 1.0, "ha": 10_000.0, "sqft": 1.0}

MONEDAS: dict[str, str] = {"USD": "USD", "US$": "USD", "BOB": "BOB", "BS": "BOB"}

_NUMERO = re.compile(r"\d+(?:[.,]\d+)?")

ESQUEMA_AVISTAMIENTOS = pa.schema(
    [
        ("fecha", pa.date32()),
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("operacion", pa.string()),
        ("hash_listado", pa.string()),
        ("hash_contenido", pa.string()),
        ("precio", pa.float64()),
        ("moneda", pa.string()),
        ("id_corrida", pa.string()),
    ]
)

ESQUEMA_VERSIONES = pa.schema(
    [
        ("fecha", pa.date32()),
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("hash_contenido", pa.string()),
        ("receta_hash", pa.string()),
        ("operacion", pa.string()),
        ("operacion_portal", pa.string()),
        ("tipo", pa.string()),
        ("tipo_portal", pa.string()),
        ("precio", pa.float64()),
        ("moneda", pa.string()),
        ("precio_oculto", pa.bool_()),
        ("expensas", pa.float64()),
        ("expensas_incluidas", pa.bool_()),
        ("m2_terreno", pa.float64()),
        ("m2_construidos", pa.float64()),
        ("dormitorios", pa.int64()),
        ("banos", pa.int64()),
        ("estacionamientos", pa.int64()),
        ("departamento", pa.string()),
        ("municipio", pa.string()),
        ("zona", pa.string()),
        ("h3_9", pa.string()),
        ("calidad_geo", pa.string()),
        ("calle_oculta", pa.bool_()),
        ("estado_portal", pa.string()),
        ("exclusiva", pa.bool_()),
        ("id_oficina", pa.string()),
        ("fecha_alta_portal", pa.date32()),
        ("fecha_modificacion_portal", pa.date32()),
        ("n_fotos", pa.int64()),
        ("url", pa.string()),
        ("id_corrida", pa.string()),
    ]
)

ESQUEMA_VERSIONES_PRIVADAS = pa.schema(
    [
        ("fecha", pa.date32()),
        ("portal", pa.string()),
        ("id_aviso", pa.string()),
        ("hash_contenido", pa.string()),
        ("lat", pa.float64()),
        ("lon", pa.float64()),
        ("calle", pa.string()),
        ("encabezado", pa.string()),
        ("precio_portal", pa.float64()),
        ("nombre_oficina", pa.string()),
    ]
)

#: Capas que van al repo de datos (públicas en la etapa 4) y a la carpeta privada.
CAPAS_PUBLICAS = {"avistamientos": ESQUEMA_AVISTAMIENTOS, "versiones": ESQUEMA_VERSIONES}
CAPAS_PRIVADAS = {"versiones_privadas": ESQUEMA_VERSIONES_PRIVADAS}

#: Columnas que nunca pueden aparecer en el repo de datos.
COLUMNAS_PRIVADAS = frozenset(ESQUEMA_VERSIONES_PRIVADAS.names) - {"fecha", "portal", "id_aviso", "hash_contenido"}


# ---- Campos ------------------------------------------------------------------ #


def texto(valor: Any) -> str | None:
    """Texto con los espacios colapsados; ``None`` si está vacío o no es texto."""
    if not isinstance(valor, str):
        return None
    limpio = " ".join(valor.split())
    return limpio or None


def numero(valor: Any) -> float | None:
    """Número de un campo que puede venir como número o como texto (``"96600"``, ``"6,5"``)."""
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, int | float):
        resultado = float(valor)
    elif isinstance(valor, str) and _NUMERO.fullmatch(valor.strip()):
        resultado = float(valor.strip().replace(",", "."))
    else:
        return None
    return resultado if math.isfinite(resultado) else None


def positivo(valor: Any) -> float | None:
    """Número mayor que cero, o ``None`` (C21 usa 0 para «sin dato»)."""
    resultado = numero(valor)
    return resultado if resultado is not None and resultado > 0 else None


def entero(valor: Any) -> int | None:
    """Entero no negativo (dormitorios, baños, estacionamientos)."""
    resultado = numero(valor)
    if resultado is None or resultado < 0 or not resultado.is_integer():
        return None
    return int(resultado)


def booleano(valor: Any) -> bool | None:
    """Solo ``True`` o ``False``; cualquier otra cosa es ``None``."""
    return valor if isinstance(valor, bool) else None


def fecha_iso(valor: Any) -> date | None:
    """Fecha ``AAAA-MM-DD`` (acepta un instante ISO y se queda con la fecha)."""
    if not isinstance(valor, str):
        return None
    try:
        return date.fromisoformat(valor.strip()[:10])
    except ValueError:
        return None


def clave_tipo(valor: Any) -> str | None:
    """``tipoPropiedad`` en minúsculas y con guion bajo (``casa-en-condominio`` → ``casa_en_condominio``)."""
    limpio = texto(valor)
    return limpio.casefold().replace("-", "_").replace(" ", "_") if limpio else None


def tipo_normalizado(tipo_portal: str | None) -> str:
    """El tipo normalizado: uno de :data:`TIPOS`."""
    return TIPOS_C21.get(tipo_portal or "", "otro")


def operacion_normalizada(operacion_portal: str | None, encabezado: str | None) -> str | None:
    """Venta, alquiler o anticrético. El anticrético sale del título (C21 no lo tiene como operación)."""
    operacion = OPERACIONES_C21.get((operacion_portal or "").casefold())
    if (
        operacion in ("venta", "alquiler")
        and encabezado
        and _ANTICRETICO.search(encabezado)
        and not _OTRA_OPERACION.search(encabezado)
    ):
        return "anticretico"
    return operacion


def moneda_normalizada(valor: Any) -> str | None:
    """``USD`` o ``BOB``; otra moneda queda en mayúsculas tal cual."""
    limpio = texto(valor)
    return MONEDAS.get(limpio.upper(), limpio.upper()) if limpio else None


def superficie(valor: Any, unidad: Any) -> float | None:
    """Superficie en m² según la unidad del aviso; una unidad desconocida da ``None``."""
    factor = UNIDADES_M2.get((texto(unidad) or "m2").casefold())
    bruto = positivo(valor)
    return None if factor is None or bruto is None else round(bruto * factor, 4)


def calidad_geo(lat: float | None, lon: float | None) -> str:
    """Calidad de la coordenada, mirando solo el aviso.

    * ``sin_coordenada``: falta, no es un número o es (0, 0);
    * ``fuera_de_bolivia``: cae fuera de :data:`BBOX_BOLIVIA`;
    * ``baja_precision``: latitud y longitud con 3 decimales o menos (±100 m o peor);
    * ``ok``: lo demás.

    Las banderas que dependen de los otros avisos (una coordenada compartida por muchas oficinas,
    un centroide de zona) son de las derivadas: cambian de un día a otro sin que el aviso cambie.
    """
    if lat is None or lon is None or (lat == 0 and lon == 0):
        return "sin_coordenada"
    (lat_min, lat_max), (lon_min, lon_max) = BBOX_BOLIVIA["lat"], BBOX_BOLIVIA["lon"]
    if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
        return "fuera_de_bolivia"
    if round(lat, 3) == lat and round(lon, 3) == lon:
        return "baja_precision"
    return "ok"


def celda_h3(lat: float | None, lon: float | None, calidad: str) -> str | None:
    """Celda H3 de resolución 9 (~0,1 km²) si la coordenada sirve."""
    if lat is None or lon is None or calidad not in ("ok", "baja_precision"):
        return None
    celda: str = h3.latlng_to_cell(lat, lon, RESOLUCION_H3)
    return celda


def url_ficha(valor: Any) -> str | None:
    """Enlace absoluto a la ficha del aviso en C21."""
    ruta = texto(valor)
    if ruta is None:
        return None
    return f"{c21.BASE}{ruta}" if ruta.startswith("/") else ruta


@dataclass(frozen=True)
class AvisoNormalizado:
    """Un aviso saneado, ya normalizado: lo público y lo privado por separado."""

    id_aviso: str
    hash_listado: str
    hash_contenido: str
    publico: dict[str, Any]
    privado: dict[str, Any]


def normalizar_aviso(aviso: Mapping[str, Any]) -> AvisoNormalizado:
    """Normaliza un aviso saneado de C21 (una línea del crudo)."""
    encabezado = texto(aviso.get("encabezado"))
    operacion_portal = texto(aviso.get("tipoOperacion"))
    tipo_portal = clave_tipo(aviso.get("tipoPropiedad"))
    precio_portal = positivo(aviso.get("precio"))
    precio_oculto = aviso.get("ocultarPrecioInternet") is True
    lat, lon = numero(aviso.get("lat")), numero(aviso.get("lon"))
    calidad = calidad_geo(lat, lon)
    municipio = texto(aviso.get("municipio"))
    fotos = aviso.get("fotos")
    unidad = aviso.get("unidadDeMedida")
    publico: dict[str, Any] = {
        "operacion": operacion_normalizada(operacion_portal, encabezado),
        "operacion_portal": operacion_portal,
        "tipo": tipo_normalizado(tipo_portal),
        "tipo_portal": tipo_portal,
        # El precio que el portal oculta no se publica: queda solo en lo privado.
        "precio": None if precio_oculto else precio_portal,
        "moneda": moneda_normalizada(aviso.get("moneda")),
        "precio_oculto": precio_oculto,
        "expensas": positivo(aviso.get("cuotaMantenimiento")),
        "expensas_incluidas": booleano(aviso.get("mantenimientoIncluidoEnPrecio")),
        "m2_terreno": superficie(aviso.get("m2T"), unidad),
        "m2_construidos": superficie(aviso.get("m2C"), unidad),
        "dormitorios": entero(aviso.get("recamaras")),
        "banos": entero(aviso.get("banos")),
        "estacionamientos": entero(aviso.get("estacionamientos")),
        "departamento": texto(aviso.get("estado")),
        "municipio": municipio,
        # En Santa Cruz C21 deja la colonia vacía y pone la zona («Equipetrol», «Norte») en municipio.
        "zona": texto(aviso.get("colonia")) or municipio,
        "h3_9": celda_h3(lat, lon, calidad),
        "calidad_geo": calidad,
        "calle_oculta": aviso.get("ocultarCalleInternet") is True,
        "estado_portal": texto(aviso.get("status")),
        "exclusiva": booleano(aviso.get("exclusiva")),
        "id_oficina": None if aviso.get("idAfiliados") is None else str(aviso["idAfiliados"]),
        "fecha_alta_portal": fecha_iso(aviso.get("fechaAlta")),
        "fecha_modificacion_portal": fecha_iso(aviso.get("fechaModificacion")),
        "n_fotos": entero(fotos.get("totalFotos")) if isinstance(fotos, Mapping) else None,
        "url": url_ficha(aviso.get("urlCorrectaPropiedad")),
    }
    privado: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "calle": texto(aviso.get("calle")),
        "encabezado": encabezado,
        "precio_portal": precio_portal,
        "nombre_oficina": texto(aviso.get("nombreAfiliado")),
    }
    return AvisoNormalizado(
        id_aviso=str(aviso["id"]),
        hash_listado=huella.hash_listado(aviso),
        hash_contenido=huella.hash_contenido(aviso, huella.VOLATILES),
        publico=publico,
        privado=privado,
    )


# ---- RE/MAX -------------------------------------------------------------------- #

#: ``currency_id`` de RE/MAX → moneda. El 5-dic-2026 todos los avisos vistos (unos 190, de las tres
#: operaciones) traían 2, con ``amount`` igual a ``price_in_dollars``. Otro id se deduce del cociente.
MONEDAS_REMAX: dict[int, str] = {2: "USD"}

#: ``transaction_type.name`` de RE/MAX (sin acentos, en minúsculas) → operación. RE/MAX sí tiene anticrético.
OPERACIONES_REMAX: dict[str, str] = {"venta": "venta", "alquiler": "alquiler", "anticretico": "anticretico"}

#: ``subtype_property.name`` de RE/MAX (sin acentos, en minúsculas) → tipo, por palabras y en este orden:
#: «Casa con Espacio Comercial» es casa, «Terreno Comercial» es terreno, «Condominio / Departamento» es
#: departamento y «Estudio/Monoambiente» es un departamento de 0 dormitorios. Lo que no calza es ``otro``.
#: «edificio» va antes que «apartamento»: «Hotel/Edificio de apartamentos» y «Edificio de apartamentos
#: entero» son un inmueble completo, no una unidad (llegaban como departamento con decenas de dormitorios);
#: «Apartamento con servicio de hotel» sí es una unidad.
REGLAS_TIPO_REMAX: tuple[tuple[tuple[str, ...], str], ...] = (
    (("garaje", "baulera", "parqueo"), "otro"),
    (("edificio",), "edificio"),
    (("monoambiente", "estudio", "departamento", "penthouse", "duplex", "apartamento", "loft"), "departamento"),
    (("casa", "quinta", "chalet", "condominio"), "casa"),
    (("terreno", "lote"), "terreno"),
    (("oficina", "consultorio"), "oficina"),
    (("galpon", "deposito", "almacen", "tinglado", "industrial"), "galpon"),
    (("edificio", "hotel", "hostal"), "edificio"),
    (("local", "comercial", "negocio", "tienda"), "local"),
    (("agricola", "ganader", "finca", "hacienda", "estancia", "rural"), "rural"),
)
_MONOAMBIENTE = ("monoambiente", "estudio")

#: Zonas de RE/MAX (sin acentos, en minúsculas) que llevan otro nombre en las etiquetas de los corredores
#: (que vienen de C21). «Equipetrol/NorOeste» es la zona de RE/MAX que contiene Equipetrol.
#:
#: Las dos fuentes nombran los lugares de distinto modo: en Santa Cruz, C21 trae la zona de la ciudad («Norte»,
#: «Equipetrol», «Urubo») en su campo ``municipio`` y la normalización la pasa a ``zona``; RE/MAX trae la
#: ciudad en ``city`` (el municipio de verdad: «Santa Cruz de la Sierra») y la zona en ``zone`` («Norte»,
#: «Equipetrol/NorOeste», «Las Palmas»…). La columna común es ``zona``, con los nombres de C21 donde se
#: sabe que difieren; ``municipio`` de RE/MAX es la ciudad y no se compara con el de C21.
ZONAS_REMAX: dict[str, str] = {"equipetrol/noroeste": "Equipetrol", "equipetrol": "Equipetrol", "urubo": "Urubo"}


def sin_acentos(valor: str) -> str:
    """Texto sin tildes ni diéresis, en minúsculas y con los espacios colapsados."""
    descompuesto = unicodedata.normalize("NFKD", valor)
    return " ".join("".join(c for c in descompuesto if not unicodedata.combining(c)).casefold().split())


def clave_remax(valor: Any) -> str | None:
    """Nombre del portal como clave: ``"Condominio / Departamento"`` → ``condominio_departamento``."""
    limpio = texto(valor)
    if limpio is None:
        return None
    return re.sub(r"[^a-z0-9]+", "_", sin_acentos(limpio)).strip("_") or None


def tipo_remax(tipo_portal: str | None) -> str:
    """El tipo normalizado de un ``subtype_property`` de RE/MAX: uno de :data:`TIPOS`."""
    if not tipo_portal:
        return "otro"
    for palabras, tipo in REGLAS_TIPO_REMAX:
        if any(p in tipo_portal for p in palabras):
            return tipo
    return "otro"


def dormitorios_remax(valor: Any, tipo: str, tipo_portal: str | None) -> int | None:
    """Dormitorios de RE/MAX.

    El estudio o monoambiente es 0 aunque el portal diga 1 (así viene, como en C21). Un 0 en un
    departamento o una casa es «sin dato»: RE/MAX usa 0 para lo que no se cargó (``total_number_rooms``
    vale 0 en casi todos) y el monoambiente tiene su propio subtipo.
    """
    if tipo_portal and any(p in tipo_portal for p in _MONOAMBIENTE):
        return 0
    cantidad = entero(valor)
    if cantidad == 0 and tipo in ("departamento", "casa"):
        return None
    return cantidad


def moneda_remax(precio: Mapping[str, Any]) -> str | None:
    """``USD`` o ``BOB`` según ``currency_id``; un id no visto se deduce de ``amount / price_in_dollars``.

    El tipo de cambio de RE/MAX solo sirve aquí para reconocer un precio en bolivianos: nunca para convertir.
    """
    id_moneda = precio.get("currency_id")
    if isinstance(id_moneda, int) and not isinstance(id_moneda, bool) and id_moneda in MONEDAS_REMAX:
        return MONEDAS_REMAX[id_moneda]
    monto, dolares = positivo(precio.get("amount")), positivo(precio.get("price_in_dollars"))
    cambio = positivo(precio.get("exchange_rate_amount"))
    if monto is None or dolares is None:
        return None
    if abs(monto / dolares - 1) < 0.005:
        return "USD"
    if cambio is not None and abs(monto / dolares / cambio - 1) < 0.02:
        return "BOB"
    return None


def zona_remax(valor: Any) -> str | None:
    """La zona de RE/MAX, con los nombres de las etiquetas de los corredores donde difieren."""
    limpio = texto(valor)
    if limpio is None:
        return None
    return ZONAS_REMAX.get(sin_acentos(limpio), limpio)


def coordenada(valor: Any) -> float | None:
    """Latitud o longitud: número o texto con signo (``"-10.00012345"``)."""
    if isinstance(valor, bool) or valor is None:
        return None
    try:
        resultado = float(valor)
    except (TypeError, ValueError):
        return None
    return resultado if math.isfinite(resultado) else None


#: Forma del slug de RE/MAX (palabras en minúsculas con guiones; termina con el código MLS ``n-n``).
_SLUG_REMAX = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def url_remax(slug: Any) -> str | None:
    """El enlace a la ficha de RE/MAX, ``https://remax.bo/propiedad/{slug}``; nulo si el slug no tiene su forma."""
    limpio = texto(slug)
    if limpio is None or not _SLUG_REMAX.fullmatch(limpio):
        return None
    return f"https://remax.bo/propiedad/{limpio}"


def _objeto(valor: Any) -> Mapping[str, Any]:
    return valor if isinstance(valor, Mapping) else {}


def normalizar_aviso_remax(aviso: Mapping[str, Any]) -> AvisoNormalizado:
    """Normaliza un aviso saneado de RE/MAX (una línea del crudo).

    RE/MAX no trae título en el listado. El enlace a la ficha sale del slug (que termina con el código
    MLS: se guarda por decisión explícita, ver ``FUENTES.md``).
    """
    info = _objeto(aviso.get("listing_information"))
    lugar = _objeto(aviso.get("location"))
    ciudad = _objeto(lugar.get("city"))
    provincia = _objeto(ciudad.get("province"))
    precio = _objeto(aviso.get("price"))
    oficina = _objeto(_objeto(aviso.get("agent")).get("office"))
    tipo_portal = clave_remax(_objeto(info.get("subtype_property")).get("name"))
    tipo = tipo_remax(tipo_portal)
    operacion_portal = texto(_objeto(aviso.get("transaction_type")).get("name"))
    operacion = OPERACIONES_REMAX.get(sin_acentos(operacion_portal or ""))
    if operacion is None:
        operacion = OPERACIONES_REMAX.get(str(aviso.get("_operacion")))
    precio_portal = positivo(precio.get("amount"))
    precio_oculto = aviso.get("hidden_price") is True
    lat, lon = coordenada(lugar.get("latitude")), coordenada(lugar.get("longitude"))
    calidad = calidad_geo(lat, lon)
    calles = [c for c in (texto(lugar.get("first_address")), texto(lugar.get("second_address"))) if c]
    id_oficina = oficina.get("office_id") if oficina.get("office_id") is not None else oficina.get("id")
    publico: dict[str, Any] = {
        "operacion": operacion,
        "operacion_portal": operacion_portal,
        "tipo": tipo,
        "tipo_portal": tipo_portal,
        # El precio que el portal oculta no se publica: queda solo en lo privado.
        "precio": None if precio_oculto else precio_portal,
        "moneda": moneda_remax(precio),
        "precio_oculto": precio_oculto,
        "expensas": None,
        "expensas_incluidas": None,
        "m2_terreno": positivo(info.get("land_m2")),
        "m2_construidos": positivo(info.get("construction_area_m")),
        "dormitorios": dormitorios_remax(info.get("number_bedrooms"), tipo, tipo_portal),
        "banos": entero(info.get("number_bathrooms")) or None,
        "estacionamientos": None,
        "departamento": texto(_objeto(provincia.get("state")).get("name")),
        "municipio": texto(ciudad.get("name")),
        "zona": zona_remax(_objeto(lugar.get("zone")).get("name")),
        "h3_9": celda_h3(lat, lon, calidad),
        "calidad_geo": calidad,
        "calle_oculta": None,
        "estado_portal": texto(_objeto(aviso.get("status_listing")).get("name")),
        "exclusiva": None,
        # Las oficinas de RE/MAX llevan prefijo: un id de C21 y uno de RE/MAX nunca son la misma oficina.
        "id_oficina": None if id_oficina is None else f"remax-{id_oficina}",
        "fecha_alta_portal": fecha_iso(aviso.get("date_of_listing")),
        "fecha_modificacion_portal": None,
        "n_fotos": entero(aviso.get("_fotos")),
        "url": url_remax(aviso.get("slug")),
    }
    privado: dict[str, Any] = {
        "lat": lat,
        "lon": lon,
        "calle": " / ".join(calles) or None,
        "encabezado": None,
        "precio_portal": precio_portal,
        "nombre_oficina": texto(oficina.get("name")),
    }
    return AvisoNormalizado(
        id_aviso=str(aviso["id"]),
        hash_listado=huella.hash_listado(aviso),
        hash_contenido=huella.hash_contenido(aviso, huella.VOLATILES_REMAX),
        publico=publico,
        privado=privado,
    )


#: Normalizador de cada portal. Las dos recetas de huella están en ``huella.RECETA_HASH_POR_PORTAL``.
NORMALIZADORES: dict[str, Callable[[Mapping[str, Any]], AvisoNormalizado]] = {
    "c21": normalizar_aviso,
    "remax": normalizar_aviso_remax,
}


# ---- Rutas y archivos -------------------------------------------------------- #


def ruta_capa(datos: Path, capa: str, portal: str, fecha: date) -> Path:
    """Archivo de una capa de un portal y un día en el repo de datos."""
    return datos / capa / f"portal={portal}" / f"fecha={fecha.isoformat()}" / "parte.parquet"


def dias_del_crudo(crudo: Path, portal: str) -> list[date]:
    """Días con partición de avisos en el crudo, en orden."""
    base = crudo / "crudo" / f"portal={portal}"
    dias = []
    for carpeta in base.glob("fecha=*"):
        if (carpeta / "avisos.jsonl.zst").is_file():
            dias.append(date.fromisoformat(carpeta.name.removeprefix("fecha=")))
    return sorted(dias)


def _dias_de_capa(datos: Path, capa: str, portal: str) -> Iterator[tuple[date, Path]]:
    base = datos / capa / f"portal={portal}"
    for carpeta in sorted(base.glob("fecha=*")):
        archivo = carpeta / "parte.parquet"
        if archivo.is_file():
            yield date.fromisoformat(carpeta.name.removeprefix("fecha=")), archivo


def escribir_tabla(ruta: Path, filas: list[dict[str, Any]], esquema: pa.Schema) -> None:
    """Parquet con zstd, escrito de forma atómica. Mismas filas, mismos bytes."""
    buffer = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(filas, schema=esquema), buffer, compression="zstd")
    almacen.escribir_atomico(ruta, buffer.getvalue())


def ultimas_versiones(datos: Path, portal: str, antes_de: date) -> dict[str, tuple[str, str]]:
    """Última ``(hash_contenido, receta_hash)`` conocida de cada aviso, con versiones anteriores a ``antes_de``."""
    ultimas: dict[str, tuple[str, str]] = {}
    for dia, archivo in _dias_de_capa(datos, "versiones", portal):
        if dia >= antes_de:
            break
        tabla = pq.read_table(archivo, columns=["id_aviso", "hash_contenido", "receta_hash"])
        for id_aviso, contenido, receta in zip(
            tabla.column("id_aviso").to_pylist(),
            tabla.column("hash_contenido").to_pylist(),
            tabla.column("receta_hash").to_pylist(),
            strict=True,
        ):
            ultimas[id_aviso] = (contenido, receta)
    return ultimas


def _corrida_normalizada(datos: Path, portal: str, fecha: date) -> set[str | None] | None:
    ruta = ruta_capa(datos, "avistamientos", portal, fecha)
    if not ruta.is_file():
        return None
    valores: list[str | None] = pq.read_table(ruta, columns=["id_corrida"]).column("id_corrida").to_pylist()
    return set(valores)


def primer_dia_pendiente(crudo: Path, datos: Path, privado: Path, portal: str) -> date | None:
    """El primer día del crudo que falta en los datos o en lo privado, o cuya partición la escribió otra corrida."""
    for dia in dias_del_crudo(crudo, portal):
        normalizada = _corrida_normalizada(datos, portal, dia)
        if normalizada is None or not ruta_capa(privado, "versiones_privadas", portal, dia).is_file():
            return dia
        vigente = almacen.corrida_vigente(crudo, portal, dia)
        if normalizada != {vigente["corrida_id"] if vigente else None}:
            return dia
    return None


def copiar_corridas(crudo: Path, datos: Path) -> int:
    """Copia los archivos de ``corridas/`` que faltan o cambiaron. Devuelve cuántos copió."""
    copiados = 0
    for origen in sorted((crudo / "corridas").glob("fecha=*/corridas.parquet")):
        destino = datos / "corridas" / origen.parent.name / origen.name
        contenido = origen.read_bytes()
        if not destino.is_file() or destino.read_bytes() != contenido:
            almacen.escribir_atomico(destino, contenido)
            copiados += 1
    return copiados


# ---- Un día ------------------------------------------------------------------ #


@dataclass(frozen=True)
class ResumenDia:
    """Conteos de un día normalizado (lo único que se imprime)."""

    fecha: date
    avistamientos: int
    versiones: int
    completa: bool | None
    portal: str = "c21"


def normalizar_dia(
    crudo: Path, datos: Path, privado: Path, portal: str, fecha: date, ultimas: dict[str, tuple[str, str]]
) -> ResumenDia:
    """Normaliza un día y actualiza ``ultimas`` con las versiones nuevas."""
    vigente = almacen.corrida_vigente(crudo, portal, fecha)
    id_corrida = vigente["corrida_id"] if vigente else None
    normalizador, receta = NORMALIZADORES[portal], huella.RECETA_HASH_POR_PORTAL[portal]
    avistamientos: dict[str, dict[str, Any]] = {}
    versiones: list[dict[str, Any]] = []
    privadas: list[dict[str, Any]] = []
    for aviso in almacen.leer_avisos(almacen.ruta_avisos(crudo, portal, fecha)):
        norm = normalizador(aviso)
        if norm.id_aviso in avistamientos:
            continue  # un aviso cuenta una vez por día
        comun = {"fecha": fecha, "portal": portal, "id_aviso": norm.id_aviso}
        avistamientos[norm.id_aviso] = {
            **comun,
            "operacion": norm.publico["operacion"],
            "hash_listado": norm.hash_listado,
            "hash_contenido": norm.hash_contenido,
            "precio": norm.publico["precio"],
            "moneda": norm.publico["moneda"],
            "id_corrida": id_corrida,
        }
        actual = (norm.hash_contenido, receta)
        if ultimas.get(norm.id_aviso) != actual:
            ultimas[norm.id_aviso] = actual
            versiones.append(
                {
                    **comun,
                    "hash_contenido": norm.hash_contenido,
                    "receta_hash": receta,
                    **norm.publico,
                    "id_corrida": id_corrida,
                }
            )
            privadas.append({**comun, "hash_contenido": norm.hash_contenido, **norm.privado})

    def orden(fila: dict[str, Any]) -> str:
        return str(fila["id_aviso"])

    # Versiones primero y avistamientos al final: si se corta a la mitad, el día queda pendiente.
    escribir_tabla(
        ruta_capa(privado, "versiones_privadas", portal, fecha), sorted(privadas, key=orden), ESQUEMA_VERSIONES_PRIVADAS
    )
    escribir_tabla(ruta_capa(datos, "versiones", portal, fecha), sorted(versiones, key=orden), ESQUEMA_VERSIONES)
    escribir_tabla(
        ruta_capa(datos, "avistamientos", portal, fecha),
        sorted(avistamientos.values(), key=orden),
        ESQUEMA_AVISTAMIENTOS,
    )
    return ResumenDia(
        fecha=fecha,
        avistamientos=len(avistamientos),
        versiones=len(versiones),
        completa=bool(vigente["completa"]) if vigente else None,
        portal=portal,
    )


@dataclass(frozen=True)
class ResultadoNormalizacion:
    """Lo que hizo una corrida del normalizador."""

    dias: list[ResumenDia]
    corridas_copiadas: int


def portales_del_crudo(crudo: Path) -> list[str]:
    """Portales con al menos una partición en el crudo y con normalizador, en orden."""
    portales = sorted(p.name.removeprefix("portal=") for p in (crudo / "crudo").glob("portal=*") if p.is_dir())
    return [p for p in portales if p in NORMALIZADORES]


def normalizar(
    crudo: Path, datos: Path, *, privado: Path, desde: date | None = None, portal: str | None = None
) -> ResultadoNormalizacion:
    """Normaliza los días pendientes (o todos desde ``desde``) del crudo en ``datos`` y ``privado``.

    Sin ``portal``, todos los portales del crudo, uno tras otro. ``privado`` no puede ser la carpeta de
    datos (ni estar dentro de ella): lo privado nunca entra al repo que se publica.
    """
    destino_privado, destino_datos = privado.resolve(), datos.resolve()
    if destino_privado == destino_datos or destino_datos in destino_privado.parents:
        raise ValueError("la carpeta privada no puede estar dentro de la de datos")
    copiadas = copiar_corridas(crudo, datos)
    resumenes: list[ResumenDia] = []
    for actual in [portal] if portal is not None else portales_del_crudo(crudo):
        inicio = desde if desde is not None else primer_dia_pendiente(crudo, datos, privado, actual)
        if inicio is None:
            continue
        ultimas = ultimas_versiones(datos, actual, inicio)
        dias = [d for d in dias_del_crudo(crudo, actual) if d >= inicio]
        resumenes += [normalizar_dia(crudo, datos, privado, actual, dia, ultimas) for dia in dias]
    return ResultadoNormalizacion(resumenes, copiadas)


def resumen_markdown(resultado: ResultadoNormalizacion) -> str:
    """Resumen para el log y el resumen del job: solo conteos, nunca avisos."""
    lineas = ["### Normalización", ""]
    if not resultado.dias:
        lineas.append("- Nada pendiente: los datos ya están al día con el crudo.")
    else:
        lineas += [
            "| Portal | Día | Avistamientos | Versiones nuevas | Corrida completa |",
            "|---|---|---|---|---|",
        ]
        for dia in resultado.dias:
            completa = {True: "sí", False: "no (no cuenta como ausencia)", None: "sin corrida"}[dia.completa]
            lineas.append(
                f"| {dia.portal} | {dia.fecha.isoformat()} | {dia.avistamientos} | {dia.versiones} | {completa} |"
            )
    lineas.append(f"- Archivos de corridas copiados: {resultado.corridas_copiadas}")
    return "\n".join(lineas) + "\n"
