"""Lector de RE/MAX Bolivia (remax.bo).

Lo comprobado el 2026-12-05 (ver ``docs/metodo.md`` §24):

* el sitio es Laravel con Inertia.js: cada página HTML trae su estado como JSON en el atributo
  ``data-page`` del div raíz (``{"component", "props", "url", "version"}``);
* el listado de una operación es ``/search/{venta|alquiler|anticretico}?order[0]=4&page=N``: ``props.listingsData``
  es un paginador de Laravel (``current_page``, ``last_page``, ``per_page`` = 20, ``total``, ``data``);
  sin tope de páginas en esas rutas (la 236 de venta trajo el aviso 4.701 de 4.701). Una página fuera de
  rango responde 200 con ``data`` vacío;
* las páginas se leen en este orden: la 1, de la última a la 2, las nuevas del final y la 1 otra vez
  (ver ``LectorRemax._operacion``): así una baja durante la corrida no hace perder avisos;
* después de la primera página, cada página se pide como lo hace el navegador al paginar: con las
  cabeceras del protocolo de Inertia (``X-Inertia``, ``X-Inertia-Version``) y la recarga parcial
  documentada (``X-Inertia-Partial-Component``, ``X-Inertia-Partial-Data: listingsData``). La respuesta es
  el mismo objeto en JSON, solo con el listado (unos 500 KB en vez de 690 KB de HTML). Si la versión de
  los recursos cambió, el sitio responde 409 y, como el navegador, se vuelve a pedir la página en HTML;
* sin parámetro de orden, el listado viene por ``quality_score`` (un puntaje del portal) descendente, que
  se mueve durante la corrida. Se pide ``order[0]=4`` («Más antiguas» en el buscador del sitio): fecha de
  alta ascendente, como C21; lo nuevo entra al final. Los empates de la misma fecha salieron en el mismo
  orden en dos pedidos a un minuto (5-dic). ``order[1]=1`` (precio) no desempata: pasa a ordenar por precio;
* el total y las páginas cuentan **filas**, no avisos: un aviso presentado por dos asesores sale dos veces
  (una fila por presentación, contiguas). Se cuentan aparte (``copresentados``) y la completitud compara
  avisos únicos más copresentados con el total. Una fila repetida con la misma presentación es deriva
  del orden (``filas_repetidas`` − ``copresentados``) y sí falta en la cuenta.

No se usan las consultas filtradas (``/search/venta/departamento/...``): una de ellas declaró exactamente
500 avisos y 25 páginas, y no hace falta partir nada.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from atlas.c21 import ResultadoOperacion
from atlas.errores import Bloqueada, ErrorFuente, FormaCambiada
from atlas.http import ClienteEducado, PoliticaReintentos, cabeceras_visibles
from atlas.robots import VerificadorRobots
from atlas.saneado import ListaBlanca, Saneador

BASE = "https://remax.bo"
OPERACIONES = ("venta", "alquiler", "anticretico")
TAMANO_PAGINA = 20
#: Componente de Inertia del buscador y prop que trae el paginador.
COMPONENTE = "Busqueda/Index"
PROP_LISTADO = "listingsData"
#: Cada aviso tiene que traer estos campos; si no, el listado cambió de forma.
MARCADOR_AVISO = frozenset({"id", "transaction_type", "date_of_listing", "price", "location", "listing_information"})
MARCADOR_PAGINADOR = frozenset({"current_page", "last_page", "per_page", "total", "data"})
#: Pausa por omisión entre pedidos: las páginas pesan unos 500 KB y el servidor tarda 1 a 2 s en armarlas.
PAUSA = 4.0
#: Reintentos: solo errores del servidor. Un 429 no se reintenta: detiene la corrida (ver :func:`interpretar`).
REINTENTOS = PoliticaReintentos(estados=frozenset({500, 502, 503, 504}))

_DATA_PAGE = re.compile(r'data-page="([^"]*)"')

# ---- Lista blanca ------------------------------------------------------------ #

_NOMBRE: ListaBlanca = {"id": None, "name": None}

LISTA_BLANCA: ListaBlanca = {
    # Identidad. `key` es el UUID del aviso (no de una persona). `slug` arma el enlace a la ficha
    # (/propiedad/{slug}); termina con el código MLS, que empieza con el código interno del asesor: se
    # guarda por decisión explícita del 5-dic-2026, para enlazar al aviso como en C21. El MLS aparte, no.
    "id": None,
    "key": None,
    "slug": None,
    # Precio pedido (no de cierre). El tipo de cambio de RE/MAX se guarda para auditar; no se usa para convertir.
    "price": {
        "amount": None,
        "currency_id": None,
        "price_in_dollars": None,
        "exchange_rate_amount": None,
        "updated_at": None,
    },
    "hidden_price": None,
    "price_type_id": None,
    # Qué es.
    "transaction_type": _NOMBRE,
    "area": _NOMBRE,
    "listing_information": {
        "number_bedrooms": None,
        "number_bathrooms": None,
        "total_number_rooms": None,
        "construction_area_m": None,
        "land_m2": None,
        "subtype_property": _NOMBRE,
    },
    # Dónde. Calles y coordenada exacta quedan en privado (ver FUENTES.md).
    "location": {
        "latitude": None,
        "longitude": None,
        "first_address": None,
        "second_address": None,
        "zone": _NOMBRE,
        "city": {"id": None, "name": None, "province": {"id": None, "name": None, "state": _NOMBRE}},
    },
    # Cuándo y en qué estado. `quality_score` es el puntaje con que el portal ordena: volátil.
    "date_of_listing": None,
    "status_listing": _NOMBRE,
    "quality_score": None,
    # Oficina que publica (persona jurídica, la franquicia), nunca el asesor.
    "agent": {"office": {"id": None, "office_id": None, "name": None}},
}

#: Datos de personas: se descartan siempre. Están aquí para que no cuenten como «inesperados».
#: `MLSID` también: el código MLS empieza con el código interno del asesor (oficina + número del
#: asesor). Va dentro del slug, que sí se guarda (es el enlace público), pero no como campo aparte.
CAMPOS_PERSONALES = frozenset(
    {
        "MLSID",
        "agent_id",
        "presentation_agent",
        "presentation_agent_id",
        "presentation_key",
        "agent.id",
        "agent.agent_internal_id",
        "agent.image_name",
        "agent.image_url",
        "agent.license_number",
        "agent.user",
        "agent.user_id",
    }
)

#: Fotos, ids internos repetidos y objetos de presentación: se descartan a sabiendas.
CAMPOS_DE_PRESENTACION = frozenset(
    {
        "area_id",
        "default_imagen",
        "multimedias",
        "presentation_type",
        "status_listing_id",
        "transaction_type_id",
        "agent.office_id",
        "agent.office.image_url",
        "listing_information.id",
        "listing_information.listing_id",
        "listing_information.subtype_property_id",
        "location.id",
        "location.listing_id",
        "location.city_id",
        "location.zone_id",
        "location.city.province_id",
        "location.city.province.state_id",
        "price.id",
        "price.listing_id",
        "price.created_at",
        "price.exchange_rate",
        "price.exchange_rate_id",
    }
)

TEXTOS_LIBRES = frozenset({"location.first_address", "location.second_address", "agent.office.name"})


def saneador() -> Saneador:
    """Un saneador nuevo con la lista blanca de RE/MAX."""
    return Saneador(LISTA_BLANCA, CAMPOS_PERSONALES | CAMPOS_DE_PRESENTACION, TEXTOS_LIBRES)


# ---- Páginas ------------------------------------------------------------------ #


#: Orden del listado: 4 = «Más antiguas» (fecha de alta ascendente) en el buscador del sitio.
ORDEN = 4


def url_listado(operacion: str, pagina: int) -> str:
    """Dirección de una página del listado de una operación, por fecha de alta ascendente."""
    return f"{BASE}/search/{operacion}?order%5B0%5D={ORDEN}&page={pagina}"


def presentacion(aviso: Mapping[str, Any]) -> str:
    """Qué presentación del aviso es una fila (tipo y asesor que lo presenta), como huella en memoria.

    Solo sirve para distinguir una copresentación de una fila repetida por deriva: nunca se guarda ni se
    imprime (lleva el id del asesor).
    """
    clave = (aviso.get("presentation_type"), aviso.get("presentation_agent_id"), aviso.get("presentation_key"))
    return hashlib.sha256(repr(clave).encode()).hexdigest()[:16]


def cabeceras_inertia(version: str) -> dict[str, str]:
    """Las cabeceras con que el navegador pide la página siguiente: protocolo de Inertia y recarga parcial."""
    return {
        "X-Inertia": "true",
        "X-Inertia-Version": version,
        "X-Inertia-Partial-Component": COMPONENTE,
        "X-Inertia-Partial-Data": PROP_LISTADO,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "text/html, application/xhtml+xml",
    }


@dataclass(frozen=True)
class Pagina:
    """Lo que interesa de una página del listado."""

    total: int
    ultima: int
    avisos: list[dict[str, Any]]
    #: Versión de los recursos de Inertia (para pedir la página siguiente).
    version: str | None


def leer_data_page(texto: str) -> Mapping[str, Any]:
    """El objeto de página de Inertia que viene en el atributo ``data-page`` del HTML."""
    encontrado = _DATA_PAGE.search(texto)
    if encontrado is None:
        raise FormaCambiada("el HTML ya no trae el atributo data-page de Inertia")
    try:
        objeto = json.loads(html.unescape(encontrado.group(1)))
    except ValueError as exc:
        raise FormaCambiada("data-page no es JSON") from exc
    if not isinstance(objeto, Mapping):
        raise FormaCambiada("data-page no es un objeto")
    return objeto


def _entero(valor: object, nombre: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise FormaCambiada(f"{nombre} no es un entero")
    return valor


def pagina_de(objeto: Mapping[str, Any], pagina: int) -> Pagina:
    """Valida el objeto de página de Inertia y saca el listado."""
    props = objeto.get("props")
    if not isinstance(props, Mapping):
        raise FormaCambiada("la página de Inertia ya no trae props")
    if objeto.get("component") != COMPONENTE:
        raise FormaCambiada(f"la página no es el buscador ({COMPONENTE})")
    listado = props.get(PROP_LISTADO)
    if not isinstance(listado, Mapping) or not listado.keys() >= MARCADOR_PAGINADOR:
        raise FormaCambiada(f"{PROP_LISTADO} ya no trae {sorted(MARCADOR_PAGINADOR)}")
    avisos = listado["data"]
    if not isinstance(avisos, list):
        raise FormaCambiada(f"{PROP_LISTADO}.data ya no es una lista")
    for aviso in avisos:
        if not isinstance(aviso, Mapping) or not aviso.keys() >= MARCADOR_AVISO:
            raise FormaCambiada(f"un aviso no trae {sorted(MARCADOR_AVISO)}")
    total = _entero(listado["total"], "total")
    ultima = _entero(listado["last_page"], "last_page")
    por_pagina = _entero(listado["per_page"], "per_page")
    actual = _entero(listado["current_page"], "current_page")
    if actual != pagina:
        raise FormaCambiada(f"se pidió la página {pagina} y vino la {actual}")
    if por_pagina <= 0 or ultima != max(1, -(-total // por_pagina)):
        raise FormaCambiada("last_page no cuadra con total y per_page")
    if len(avisos) > por_pagina:
        raise FormaCambiada("una página trae más avisos que per_page")
    version = objeto.get("version")
    return Pagina(total, ultima, [dict(a) for a in avisos], version if isinstance(version, str) else None)


def interpretar(respuesta: httpx.Response, pagina: int) -> Pagina:
    """Convierte la respuesta (HTML con ``data-page`` o JSON de Inertia) en una :class:`Pagina`.

    Un 429 detiene la corrida como un bloqueo: el portal pidió bajar el ritmo y no se insiste.
    """
    if respuesta.status_code == 429:
        raise Bloqueada(
            f"{respuesta.url.host} respondió 429 (demasiados pedidos); no se insiste",
            estado_http=429,
            cabeceras=cabeceras_visibles(respuesta),
        )
    if respuesta.status_code != 200:
        raise ErrorFuente(f"{respuesta.url}: HTTP {respuesta.status_code}")
    tipo = respuesta.headers.get("content-type", "").lower()
    if "json" in tipo:
        try:
            objeto = respuesta.json()
        except ValueError as exc:
            raise FormaCambiada(f"{respuesta.url}: JSON ilegible") from exc
        if not isinstance(objeto, Mapping):
            raise FormaCambiada(f"{respuesta.url}: el JSON no es un objeto")
    elif "html" in tipo:
        objeto = leer_data_page(respuesta.text)
    else:
        raise FormaCambiada(f"{respuesta.url}: la respuesta no es HTML ni JSON")
    return pagina_de(objeto, pagina)


# ---- Recorrido ---------------------------------------------------------------- #


class _TopePaginas(Exception):
    """Se llegó al máximo de páginas pedido para la operación."""


def contar_fotos(aviso: Mapping[str, Any]) -> int | None:
    """Cuántas fotos trae el aviso (el número; las fotos no se guardan)."""
    fotos = aviso.get("multimedias")
    return len(fotos) if isinstance(fotos, list) else None


class LectorRemax:
    """Recorre ``/search/{operacion}`` entero para venta, alquiler y anticrético."""

    def __init__(
        self,
        cliente: ClienteEducado,
        robots: VerificadorRobots,
        saneador_: Saneador,
        *,
        max_paginas: int | None = None,
        progreso: bool = True,
    ) -> None:
        self._cliente = cliente
        self._robots = robots
        self._saneador = saneador_
        self._max_paginas = max_paginas
        self._progreso = progreso
        #: Versión de los recursos de Inertia; ``None`` hasta leer la primera página en HTML.
        self._version: str | None = None
        #: Pedidos que respondieron 409 (versión vieja) y se repitieron en HTML.
        self.recargas = 0
        #: Se llena a medida que se lee: si la corrida se corta, lo leído sigue aquí.
        self.resultados: list[ResultadoOperacion] = []
        #: Presentaciones vistas de cada aviso de la operación en curso (solo en memoria).
        self._presentaciones: dict[str, set[str]] = {}

    def leer(self) -> list[ResultadoOperacion]:
        """Lee las tres operaciones en todo el país."""
        for operacion in OPERACIONES:
            resultado = ResultadoOperacion(operacion, filas_repetidas=0)
            self.resultados.append(resultado)
            self._presentaciones = {}
            try:
                self._operacion(resultado)
            except _TopePaginas:
                resultado.truncada = True
        return self.resultados

    def _operacion(self, res: ResultadoOperacion) -> None:
        """Página 1, después de la última a la 2, las que crecieron al final y la 1 otra vez.

        El orden es por fecha de alta ascendente. Una baja corre un lugar hacia arriba todo lo que viene
        después: leyendo de atrás hacia adelante, lo que se corre cae en una página que todavía no se leyó
        (a lo sumo se ve dos veces) y nunca en una ya leída. La excepción es la página 1, que se lee
        primero para saber el total: una baja allí pasa el primer aviso de la 2 a la 1, así que la 1 se
        vuelve a leer al final. Los avisos nuevos entran al final y no corren nada hacia atrás; si
        ``last_page`` crece, las páginas nuevas se leen después de la 2. Ver ``docs/metodo.md`` §24.7.
        """
        res.paginas_esperadas = 1
        primera = self._pedir(res, 1)
        res.total_declarado = primera.total
        ultima = primera.ultima
        res.paginas_esperadas = ultima + (1 if ultima > 1 else 0)
        self._avisar(f"{res.operacion}: {primera.total} filas, {ultima} páginas (de la última a la primera)")
        hasta = ultima
        for pagina in range(ultima, 1, -1):
            hasta = max(hasta, self._pedir(res, pagina).ultima)
        # Si entraron avisos durante la corrida, hay páginas nuevas al final.
        pagina = ultima
        while pagina < hasta:
            pagina += 1
            res.paginas_esperadas += 1
            hasta = max(hasta, self._pedir(res, pagina).ultima)
        if ultima > 1:
            self._pedir(res, 1, relectura=True)

    def _pedir(self, res: ResultadoOperacion, pagina: int, *, relectura: bool = False) -> Pagina:
        if self._max_paginas is not None and res.paginas_leidas >= self._max_paginas:
            raise _TopePaginas
        url = url_listado(res.operacion, pagina)
        self._robots.exigir(url)
        if self._version is None:
            respuesta = self._cliente.get(url)
        else:
            respuesta = self._cliente.get(url, cabeceras=cabeceras_inertia(self._version))
            if respuesta.status_code == 409:
                # Protocolo de Inertia: la versión de los recursos cambió y el navegador recarga en HTML.
                self.recargas += 1
                respuesta = self._cliente.get(url)
        leida = interpretar(respuesta, pagina)
        if leida.version:
            self._version = leida.version
        res.paginas_leidas += 1
        for aviso in leida.avisos:
            clave = str(aviso["id"])
            vistas = self._presentaciones.setdefault(clave, set())
            if clave not in res.avisos:
                # Se sanea una vez por aviso: los campos descartados se cuentan por aviso, no por fila.
                limpio = self._saneador.sanear(aviso)
                limpio["_operacion"] = res.operacion
                limpio["_fotos"] = contar_fotos(aviso)
                res.avisos[clave] = limpio
            else:
                if presentacion(aviso) not in vistas:
                    res.copresentados += 1
                    res.filas_repetidas = (res.filas_repetidas or 0) + 1
                elif not relectura:
                    # La misma presentación otra vez: el orden se corrió (inofensivo leyendo hacia atrás).
                    # La relectura de la página 1 repite casi todo a propósito y no cuenta.
                    res.filas_repetidas = (res.filas_repetidas or 0) + 1
            vistas.add(presentacion(aviso))
        return leida

    def _avisar(self, texto: str) -> None:
        if self._progreso:
            print(f"  {texto}", flush=True)
