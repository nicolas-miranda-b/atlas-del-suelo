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
"""

from __future__ import annotations

import io
import math
import re
from collections.abc import Iterator, Mapping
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
        hash_contenido=huella.hash_contenido(aviso),
        publico=publico,
        privado=privado,
    )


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


def normalizar_dia(
    crudo: Path, datos: Path, privado: Path, portal: str, fecha: date, ultimas: dict[str, tuple[str, str]]
) -> ResumenDia:
    """Normaliza un día y actualiza ``ultimas`` con las versiones nuevas."""
    vigente = almacen.corrida_vigente(crudo, portal, fecha)
    id_corrida = vigente["corrida_id"] if vigente else None
    avistamientos: dict[str, dict[str, Any]] = {}
    versiones: list[dict[str, Any]] = []
    privadas: list[dict[str, Any]] = []
    for aviso in almacen.leer_avisos(almacen.ruta_avisos(crudo, portal, fecha)):
        norm = normalizar_aviso(aviso)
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
        actual = (norm.hash_contenido, huella.RECETA_HASH)
        if ultimas.get(norm.id_aviso) != actual:
            ultimas[norm.id_aviso] = actual
            versiones.append(
                {
                    **comun,
                    "hash_contenido": norm.hash_contenido,
                    "receta_hash": huella.RECETA_HASH,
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
    )


@dataclass(frozen=True)
class ResultadoNormalizacion:
    """Lo que hizo una corrida del normalizador."""

    dias: list[ResumenDia]
    corridas_copiadas: int


def normalizar(
    crudo: Path, datos: Path, *, privado: Path, desde: date | None = None, portal: str = "c21"
) -> ResultadoNormalizacion:
    """Normaliza los días pendientes (o todos desde ``desde``) del crudo en ``datos`` y ``privado``.

    ``privado`` no puede ser la carpeta de datos (ni estar dentro de ella): lo privado nunca entra
    al repo que se publica.
    """
    destino_privado, destino_datos = privado.resolve(), datos.resolve()
    if destino_privado == destino_datos or destino_datos in destino_privado.parents:
        raise ValueError("la carpeta privada no puede estar dentro de la de datos")
    copiadas = copiar_corridas(crudo, datos)
    inicio = desde if desde is not None else primer_dia_pendiente(crudo, datos, privado, portal)
    if inicio is None:
        return ResultadoNormalizacion([], copiadas)
    ultimas = ultimas_versiones(datos, portal, inicio)
    dias = [d for d in dias_del_crudo(crudo, portal) if d >= inicio]
    resumenes = [normalizar_dia(crudo, datos, privado, portal, dia, ultimas) for dia in dias]
    return ResultadoNormalizacion(resumenes, copiadas)


def resumen_markdown(resultado: ResultadoNormalizacion) -> str:
    """Resumen para el log y el resumen del job: solo conteos, nunca avisos."""
    lineas = ["### Normalización", ""]
    if not resultado.dias:
        lineas.append("- Nada pendiente: los datos ya están al día con el crudo.")
    else:
        lineas += ["| Día | Avistamientos | Versiones nuevas | Corrida completa |", "|---|---|---|---|"]
        for dia in resultado.dias:
            completa = {True: "sí", False: "no (no cuenta como ausencia)", None: "sin corrida"}[dia.completa]
            lineas.append(f"| {dia.fecha.isoformat()} | {dia.avistamientos} | {dia.versiones} | {completa} |")
    lineas.append(f"- Archivos de corridas copiados: {resultado.corridas_copiadas}")
    return "\n".join(lineas) + "\n"
