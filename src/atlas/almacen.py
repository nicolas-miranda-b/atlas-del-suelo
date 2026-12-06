"""Dónde y cómo se guarda una corrida.

Rutas (relativas a la carpeta de salida, que en Actions es el clon del repo privado del crudo):

* ``crudo/portal=<portal>/fecha=<AAAA-MM-DD>/avisos.jsonl.zst``: un aviso saneado por línea;
* ``corridas/fecha=<AAAA-MM-DD>/corridas.parquet``: una fila por corrida (también las fallidas).

La fecha es la de Bolivia (UTC−4, sin horario de verano), no la de UTC: una corrida a las
22:00 de Bolivia es del mismo día aunque en UTC ya sea el siguiente.

Toda escritura es atómica (archivo temporal en la misma carpeta y renombre). La partición de
avisos de un día se reemplaza solo si la nueva corrida es al menos tan completa como la que la
escribió (ver :func:`al_menos_tan_completa`); las filas de corridas se acumulan.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq
import zstandard

#: Bolivia no tiene horario de verano: un desfase fijo evita depender de la base tzdata.
ZONA_BOLIVIA = timezone(timedelta(hours=-4), "BOT")
NIVEL_ZSTD = 10

ESQUEMA_CORRIDAS = pa.schema(
    [
        ("corrida_id", pa.string()),
        ("portal", pa.string()),
        ("fecha", pa.date32()),
        ("inicio", pa.timestamp("s", tz="UTC")),
        ("fin", pa.timestamp("s", tz="UTC")),
        ("version_codigo", pa.string()),
        ("estado", pa.string()),
        ("completa", pa.bool_()),
        ("total_declarado", pa.int64()),
        ("avisos_vistos", pa.int64()),
        ("tolerancia", pa.int64()),
        ("paginas_esperadas", pa.int64()),
        ("paginas_leidas", pa.int64()),
        ("pedidos_http", pa.int64()),
        ("particion_escrita", pa.bool_()),
        ("archivo_bytes", pa.int64()),
        ("archivo_sha256", pa.string()),
        ("detalle", pa.string()),
        (
            "campos_descartados",
            pa.list_(pa.struct([("campo", pa.string()), ("avisos", pa.int64())])),
        ),
        (
            "operaciones",
            pa.list_(
                pa.struct(
                    [
                        ("operacion", pa.string()),
                        ("total_declarado", pa.int64()),
                        ("avisos_vistos", pa.int64()),
                        ("paginas_esperadas", pa.int64()),
                        ("paginas_leidas", pa.int64()),
                        ("brecha_particion", pa.int64()),
                        ("inalcanzables", pa.int64()),
                        ("truncada", pa.bool_()),
                        ("completa", pa.bool_()),
                        # Agregadas con el orden de RE/MAX (nulas en las corridas anteriores y en C21).
                        ("filas_repetidas", pa.int64()),
                        ("copresentados", pa.int64()),
                    ]
                )
            ),
        ),
    ]
)

EstadoHoy = Literal["completa", "incompleta", "falta"]


def fecha_bolivia(momento: datetime) -> date:
    """Fecha calendario en Bolivia de un instante con zona horaria."""
    if momento.tzinfo is None:
        raise ValueError("el instante necesita zona horaria")
    return momento.astimezone(ZONA_BOLIVIA).date()


def ruta_avisos(salida: Path, portal: str, fecha: date) -> Path:
    """Archivo de avisos de un portal y un día."""
    return salida / "crudo" / f"portal={portal}" / f"fecha={fecha.isoformat()}" / "avisos.jsonl.zst"


def ruta_corridas(salida: Path, fecha: date) -> Path:
    """Archivo de corridas de un día (todas las fuentes)."""
    return salida / "corridas" / f"fecha={fecha.isoformat()}" / "corridas.parquet"


def escribir_atomico(ruta: Path, datos: bytes) -> None:
    """Escribe en un temporal de la misma carpeta y lo renombra: nunca queda un archivo a medias."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(prefix=f".{ruta.name}.", suffix=".tmp", dir=ruta.parent)
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(datos)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
    except BaseException:
        Path(temporal).unlink(missing_ok=True)
        raise


def codificar_avisos(avisos: Iterable[dict[str, Any]]) -> bytes:
    """JSON Lines comprimido con zstd. Claves ordenadas: la misma entrada da los mismos bytes."""
    texto = "".join(
        json.dumps(aviso, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for aviso in avisos
    )
    return zstandard.ZstdCompressor(level=NIVEL_ZSTD).compress(texto.encode("utf-8"))


def leer_avisos(ruta: Path) -> list[dict[str, Any]]:
    """Avisos de un archivo ``.jsonl.zst``."""
    with ruta.open("rb") as archivo, zstandard.ZstdDecompressor().stream_reader(archivo) as lector:
        texto = io.TextIOWrapper(lector, encoding="utf-8").read()
    return [json.loads(linea) for linea in texto.splitlines() if linea]


def leer_corridas(salida: Path, fecha: date) -> list[dict[str, Any]]:
    """Filas de corridas de un día, en el orden en que se agregaron."""
    ruta = ruta_corridas(salida, fecha)
    if not ruta.exists():
        return []
    tabla = pq.read_table(ruta)
    # Arrow guarda el instante en UTC; se lee sin zona y se le pone UTC en Python, para no
    # depender de la base tzdata (que en Windows no viene).
    for nombre in ("inicio", "fin"):
        indice = tabla.schema.get_field_index(nombre)
        tabla = tabla.set_column(indice, nombre, tabla.column(nombre).cast(pa.timestamp("s")))
    filas: list[dict[str, Any]] = tabla.to_pylist()
    for fila in filas:
        for nombre in ("inicio", "fin"):
            fila[nombre] = fila[nombre].replace(tzinfo=UTC)
    return filas


def agregar_corrida(salida: Path, fila: dict[str, Any]) -> None:
    """Agrega una fila al archivo de corridas de su día."""
    fecha: date = fila["fecha"]
    filas = [*leer_corridas(salida, fecha), fila]
    buffer = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(filas, schema=ESQUEMA_CORRIDAS), buffer, compression="zstd")
    escribir_atomico(ruta_corridas(salida, fecha), buffer.getvalue())


def corrida_vigente(salida: Path, portal: str, fecha: date) -> dict[str, Any] | None:
    """La corrida que escribió la partición de avisos que hay hoy en disco, si hay una."""
    if not ruta_avisos(salida, portal, fecha).exists():
        return None
    escritoras = [f for f in leer_corridas(salida, fecha) if f["portal"] == portal and f["particion_escrita"]]
    return escritoras[-1] if escritoras else None


def al_menos_tan_completa(completa: bool, avisos: int, vigente: dict[str, Any] | None) -> bool:
    """Si una corrida nueva puede reemplazar la partición vigente del día.

    Se compara primero si es completa y después cuántos avisos vio. Una partición en disco sin
    corrida que la respalde (escritura cortada a la mitad) se reemplaza siempre.
    """
    if vigente is None:
        return True
    return (completa, avisos) >= (bool(vigente["completa"]), int(vigente["avisos_vistos"]))


def estado_hoy(salida: Path, portal: str, ahora: datetime) -> EstadoHoy:
    """Para la repesca: si la partición del día (en Bolivia) existe y la escribió una corrida completa."""
    vigente = corrida_vigente(salida, portal, fecha_bolivia(ahora))
    if vigente is None:
        return "incompleta" if ruta_avisos(salida, portal, fecha_bolivia(ahora)).exists() else "falta"
    return "completa" if vigente["completa"] else "incompleta"


def ahora_utc() -> datetime:
    """El instante actual en UTC, sin microsegundos."""
    return datetime.now(UTC).replace(microsecond=0)
