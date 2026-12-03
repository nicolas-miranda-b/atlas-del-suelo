"""Tipo de cambio oficial USD/BOB del Banco Central de Bolivia (BCB).

Fuente: la consulta «Tipo de cambio - información por períodos» del BCB,
``https://www.bcb.gob.bo/librerias/indicadores/dolar/periodos.php``, que con un GET
(``sdd, smm, saa`` = día, mes y año inicial; ``edd, emm, eaa`` = final; ``qlist=1``) devuelve una
página HTML con hasta dos tablas. Lo comprobado el 2026-12-03 (ver ``docs/metodo.md``):

* hasta el **26-jun-2026**, una tabla con COMPRA y VENTA por día hábil (6,86 y 6,96, el régimen
  fijo), con el texto ``Bs6,86``;
* desde el **27-jun-2026**, una tabla con un único «Tipo de Cambio Oficial del dólar
  Estadounidense», todos los días (también sábados y domingos), con el texto ``Bs9,73 por 1 US$``;
* las fechas vienen como ``5 de Enero 2026``.

``robots.txt`` del BCB permite esa ruta y pide ``Crawl-delay: 10``: se hace un pedido por corrida,
con 11 s de pausa si hiciera falta otro.

Se guarda en ``tipo_cambio/anio=AAAA/tc.parquet``. ``bob_por_usd`` es el valor para convertir un
precio pedido: el oficial único desde el 27-jun-2026 y, antes, el de venta (6,96, el que usaba el
mercado y el que usa C21 para mostrar en dólares un precio en bolivianos). Para un día sin dato (un
feriado antes de junio) se usa el último anterior.
"""

from __future__ import annotations

import html
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.parquet as pq

from atlas import almacen
from atlas.errores import FormaCambiada
from atlas.http import ClienteEducado
from atlas.robots import VerificadorRobots

URL_PERIODOS = "https://www.bcb.gob.bo/librerias/indicadores/dolar/periodos.php"
#: ``Crawl-delay: 10`` del robots.txt del BCB, con un segundo de margen.
PAUSA_BCB = 11.0

MESES = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

ESQUEMA = pa.schema(
    [
        ("fecha", pa.date32()),
        ("compra", pa.float64()),
        ("venta", pa.float64()),
        ("oficial", pa.float64()),
        ("bob_por_usd", pa.float64()),
        ("regimen", pa.string()),
        ("fuente", pa.string()),
    ]
)

_FILA = re.compile(r"<tr[^>]*>(.*?)</tr>", re.IGNORECASE | re.DOTALL)
_CELDA = re.compile(r"<td[^>]*>(.*?)</td>", re.IGNORECASE | re.DOTALL)
_ETIQUETA = re.compile(r"<[^>]+>")
_FECHA = re.compile(r"^(\d{1,2}) de ([a-záéíóú]+) (\d{4})$", re.IGNORECASE)
_MONTO = re.compile(r"(\d+(?:,\d+)?)")


@dataclass(frozen=True)
class Cotizacion:
    """Un día de la serie."""

    fecha: date
    compra: float | None
    venta: float | None
    oficial: float | None

    @property
    def regimen(self) -> str:
        """``oficial_unico`` desde el 27-jun-2026; ``compra_venta`` antes."""
        return "oficial_unico" if self.oficial is not None else "compra_venta"

    @property
    def bob_por_usd(self) -> float | None:
        """Bolivianos por dólar para convertir un precio pedido."""
        return self.oficial if self.oficial is not None else self.venta


def url_periodo(desde: date, hasta: date) -> str:
    """Dirección de la consulta por períodos."""
    parametros = {
        "sdd": desde.day,
        "smm": desde.month,
        "saa": desde.year,
        "edd": hasta.day,
        "emm": hasta.month,
        "eaa": hasta.year,
        "qlist": 1,
    }
    return f"{URL_PERIODOS}?{urlencode(parametros)}"


def _texto(celda: str) -> str:
    return " ".join(html.unescape(_ETIQUETA.sub(" ", celda)).split())


def _fecha(texto: str) -> date | None:
    encontrada = _FECHA.match(texto)
    if not encontrada:
        return None
    mes = MESES.get(encontrada.group(2).casefold())
    if mes is None:
        raise FormaCambiada(f"mes desconocido en la tabla del BCB: {encontrada.group(2)!r}")
    return date(int(encontrada.group(3)), mes, int(encontrada.group(1)))


def _monto(texto: str) -> float:
    encontrado = _MONTO.search(texto)
    if not encontrado:
        raise FormaCambiada(f"monto ilegible en la tabla del BCB: {texto[:40]!r}")
    return float(encontrado.group(1).replace(",", "."))


def interpretar(pagina: str) -> list[Cotizacion]:
    """Lee las cotizaciones de una página de la consulta por períodos.

    Reconoce cada tabla por su fila de títulos: «COMPRA» y «VENTA», o «Oficial». Una fila de datos
    tiene número, fecha y montos. Si no hay ninguna fila, o los títulos no son los conocidos,
    lanza :class:`FormaCambiada`.
    """
    cotizaciones: dict[date, Cotizacion] = {}
    columnas: str | None = None
    for fila in _FILA.findall(pagina):
        celdas = [_texto(c) for c in _CELDA.findall(fila)]
        if len(celdas) < 3:
            continue
        titulos = " ".join(celdas).casefold()
        if "fecha" in titulos and "compra" in titulos and "venta" in titulos:
            columnas = "compra_venta"
            continue
        if "fecha" in titulos and "oficial" in titulos:
            columnas = "oficial"
            continue
        dia = _fecha(celdas[1])
        if dia is None:
            continue
        if columnas == "compra_venta":
            # Nro, Fecha, COMPRA, (ícono), VENTA, (ícono)
            montos = [c for c in celdas[2:] if c]
            if len(montos) < 2:
                raise FormaCambiada(f"la fila del {dia} no trae compra y venta")
            cotizacion = Cotizacion(dia, _monto(montos[0]), _monto(montos[1]), None)
        elif columnas == "oficial":
            cotizacion = Cotizacion(dia, None, None, _monto(celdas[2]))
        else:
            raise FormaCambiada("fila de datos antes de una fila de títulos conocida")
        cotizaciones[dia] = cotizacion
    if not cotizaciones:
        raise FormaCambiada("la página del BCB no trae ninguna cotización")
    return [cotizaciones[d] for d in sorted(cotizaciones)]


def descargar(cliente: ClienteEducado, desde: date, hasta: date) -> tuple[str, list[Cotizacion]]:
    """Un pedido al BCB por el período entero. Devuelve la URL y las cotizaciones."""
    url = url_periodo(desde, hasta)
    VerificadorRobots(cliente).exigir(url)
    respuesta = cliente.get(url)
    if respuesta.status_code != 200:
        raise FormaCambiada(f"el BCB respondió HTTP {respuesta.status_code} a la consulta por períodos")
    return url, interpretar(respuesta.text)


def ruta_anio(datos: Path, anio: int) -> Path:
    """Archivo de un año."""
    return datos / "tipo_cambio" / f"anio={anio}" / "tc.parquet"


def leer_anio(datos: Path, anio: int) -> list[dict[str, Any]]:
    """Filas guardadas de un año (vacío si no hay archivo)."""
    ruta = ruta_anio(datos, anio)
    if not ruta.is_file():
        return []
    filas: list[dict[str, Any]] = pq.read_table(ruta).to_pylist()
    return filas


def guardar(datos: Path, cotizaciones: Iterable[Cotizacion], fuente: str) -> dict[int, int]:
    """Agrega o actualiza los días en el archivo de cada año. Devuelve las filas por año.

    Lo ya guardado se conserva; un día que vuelve a venir se reemplaza por el valor nuevo.
    """
    por_anio: dict[int, dict[date, dict[str, Any]]] = {}
    for c in cotizaciones:
        fila = {
            "fecha": c.fecha,
            "compra": c.compra,
            "venta": c.venta,
            "oficial": c.oficial,
            "bob_por_usd": c.bob_por_usd,
            "regimen": c.regimen,
            "fuente": fuente,
        }
        por_anio.setdefault(c.fecha.year, {})[c.fecha] = fila
    conteos: dict[int, int] = {}
    for anio, nuevas in sorted(por_anio.items()):
        filas = {fila["fecha"]: fila for fila in leer_anio(datos, anio)}
        filas.update(nuevas)
        ordenadas = [filas[d] for d in sorted(filas)]
        buffer = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(ordenadas, schema=ESQUEMA), buffer, compression="zstd")
        almacen.escribir_atomico(ruta_anio(datos, anio), buffer.getvalue())
        conteos[anio] = len(ordenadas)
    return conteos


def resumen_markdown(cotizaciones: list[Cotizacion], conteos: dict[int, int]) -> str:
    """Resumen para el log: cobertura y último valor (la serie es pública)."""
    primera, ultima = cotizaciones[0], cotizaciones[-1]
    lineas = [
        "### Tipo de cambio (BCB)",
        "",
        f"- Leídos {len(cotizaciones)} días: del {primera.fecha.isoformat()} al {ultima.fecha.isoformat()}",
        f"- Último: {ultima.bob_por_usd} Bs por USD ({ultima.regimen})",
        "- Filas por año guardadas: " + ", ".join(f"{a}: {n}" for a, n in sorted(conteos.items())),
    ]
    return "\n".join(lineas) + "\n"
