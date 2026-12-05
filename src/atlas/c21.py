"""Lector de Century 21 Bolivia (c21.com.bo).

Lo comprobado el 2026-12-03 (ver ``docs/metodo.md``):

* el listado se pide como JSON agregando ``?json=true`` a la ruta de resultados:
  ``/v/resultados/[tipo_X/]operacion_venta[/en-pais_bolivia/en-estado_Y]/ordenado-por_fecha-de-alta_ascendente/pagina_N``;
* 100 avisos por página; ``totalHits`` viene como texto con punto de miles (``"5.255"``);
* **una consulta no pasa de la página 15** (1.500 avisos): la 16 responde 404 con
  «Parámetro pagina incorrecto». El filtro ``pagina`` de la respuesta lista las páginas válidas;
* por eso una consulta con más de 1.500 avisos se parte: primero por departamento y, si
  sigue grande, por tipo de inmueble. Si aun así no alcanza, se lee la hoja en orden
  ascendente y descendente (hasta 3.000 avisos) y lo que quede fuera se declara.

Se pagina en orden de fecha de alta ascendente: un aviso nuevo cae al final y no corre
los que ya se leyeron.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import httpx

from atlas.errores import ErrorFuente, FormaCambiada
from atlas.http import ClienteEducado
from atlas.robots import VerificadorRobots
from atlas.saneado import ListaBlanca, Saneador

BASE = "https://c21.com.bo"
TAMANO_PAGINA = 100
#: Última página válida observada. Se usa solo si la respuesta no trae la lista de páginas válidas.
TOPE_PAGINAS = 15
OPERACIONES = ("venta", "renta")
DEPARTAMENTOS = (
    "beni",
    "chuquisaca",
    "cochabamba",
    "la-paz",
    "oruro",
    "pando",
    "potosi",
    "santa-cruz",
    "tarija",
)
#: Cada aviso tiene que traer estos campos; si no, el listado cambió de forma.
MARCADOR_AVISO = frozenset({"id", "tipoOperacion", "fechaAlta"})

Orden = Literal["ascendente", "descendiente"]

# ---- Lista blanca ------------------------------------------------------------ #

_PRECIO: ListaBlanca = {"precio": None, "moneda": None}

LISTA_BLANCA: ListaBlanca = {
    # Identidad y enlace a la ficha original.
    "id": None,
    "idOriginal": None,
    "urlCorrectaPropiedad": None,
    # Precio pedido (no de cierre).
    "precio": None,
    "moneda": None,
    "precios": {"vista": _PRECIO, "contrato": _PRECIO, "principal": _PRECIO},
    "mantenimiento": None,
    "cuotaMantenimiento": None,
    "mantenimientoIncluidoEnPrecio": None,
    # Qué es.
    "tipoOperacion": None,
    "tipoPropiedad": None,
    "m2T": None,
    "m2C": None,
    "unidadDeMedida": None,
    "recamaras": None,
    "banos": None,
    "estacionamientos": None,
    "alberca": None,
    "mascotas": None,
    # Dónde. Calle y coordenada exacta quedan en privado (ver README).
    "calle": None,
    "colonia": None,
    "municipio": None,
    "estado": None,
    "pais": None,
    "lat": None,
    "lon": None,
    "conMapa": None,
    # Cuándo y en qué estado.
    "fechaAlta": None,
    "fechaModificacion": None,
    "status": None,
    "exclusiva": None,
    "enInternet": None,
    # Oficina que publica (persona jurídica), nunca el asesor.
    "idAfiliados": None,
    "nombreAfiliado": None,
    # Texto: se le quitan teléfonos y correos.
    "encabezado": None,
    "fotos": {"totalFotos": None},
    # Marcas de lo que C21 oculta: se guardan para respetarlas al publicar.
    "ocultarPrecioInternet": None,
    "ocultarCalleInternet": None,
    "ocultarNumeroInternet": None,
}

#: Datos de personas: se descartan siempre. Están aquí para que no cuenten como «inesperados».
CAMPOS_PERSONALES = frozenset(
    {
        "asesorNombre",
        "telefono",
        "whatsapp",
        "email",
        "idAsesor",
        "asesorThumbnail",
        "asesorFotoMostrarEnInternet",
        "idAsesoresDB",
        "idAsesoresOS",
        "idAsesoresOriginalDB",
        "idAsesoresOriginalOS",
    }
)

#: Campos de presentación, traducciones o duplicados: se descartan a sabiendas.
CAMPOS_DE_PRESENTACION = frozenset(
    {
        "albercaTxt",
        "albercaTxtShort",
        "banosTxt",
        "banosTxtShort",
        "coloniaWeb",
        "conVideo",
        "diasModificacionTxt",
        "estacionamientosTxt",
        "estacionamientosTxtShort",
        "estadoWeb",
        "etiquetas",
        "fotos.propiedadThumbnail",
        "fotos360",
        "idAfiliadosDB",
        "idAfiliadosOS",
        "idPropiedadesDB",
        "idPropiedadesOS",
        "logoOficina",
        "m2CFormat",
        "m2CSort",
        "m2CTxt",
        "m2TFormat",
        "m2TSort",
        "m2TTxt",
        "mascotasTxt",
        "mascotasTxtShort",
        "metaTags",
        "monedaSecundaria",
        "mostrarMonedaSecundaria",
        "municipioWeb",
        "paisWeb",
        "precioFormat",
        "precioMapa",
        "precioSecundarioFormat",
        "precios.precioMapa",
        "precios.vista.precioFormat",
        "precios.contrato.precioFormat",
        "precios.principal.precioFormat",
        "recamarasTxt",
        "recamarasTxtShort",
        "recorridoVirtual",
        "statusTrans",
        "tipoOperacionTrans",
        "tipoOperacionTxt",
        "tipoPropiedadEnTipoOperacion",
        "tipoPropiedadTrans",
    }
)

TEXTOS_LIBRES = frozenset({"encabezado", "calle", "colonia", "nombreAfiliado"})


def saneador() -> Saneador:
    """Un saneador nuevo con la lista blanca de C21."""
    return Saneador(LISTA_BLANCA, CAMPOS_PERSONALES | CAMPOS_DE_PRESENTACION, TEXTOS_LIBRES)


# ---- Consultas y páginas ----------------------------------------------------- #


@dataclass(frozen=True)
class Consulta:
    """Un recorte del listado: operación y, si hace falta, departamento y tipo."""

    operacion: str
    departamento: str | None = None
    tipo: str | None = None

    def url(self, pagina: int, orden: Orden = "ascendente") -> str:
        """Dirección del JSON de una página. Los segmentos van en el orden de los filtros de C21."""
        partes = ["/v/resultados"]
        if self.tipo:
            partes.append(f"/tipo_{self.tipo}")
        partes.append(f"/operacion_{self.operacion}")
        if self.departamento:
            partes.append(f"/en-pais_bolivia/en-estado_{self.departamento}")
        partes.append(f"/ordenado-por_fecha-de-alta_{orden}/pagina_{pagina}")
        return f"{BASE}{''.join(partes)}?json=true"

    @property
    def nombre(self) -> str:
        """Nombre corto para el progreso: ``venta/santa-cruz/departamento``."""
        return "/".join(p for p in (self.operacion, self.departamento, self.tipo) if p)


@dataclass(frozen=True)
class Pagina:
    """Lo que interesa de una respuesta del listado."""

    total: int
    avisos: list[dict[str, Any]]
    #: Última página válida según el filtro ``pagina`` de la respuesta (``None`` si no viene).
    ultima_valida: int | None
    #: Tipos de inmueble ofrecidos como filtro (para partir una consulta grande).
    tipos: tuple[str, ...]


def leer_total(valor: object) -> int:
    """``totalHits`` como entero: acepta ``5255``, ``"5.255"`` o ``"5,255"``."""
    if isinstance(valor, bool):
        raise FormaCambiada(f"totalHits inesperado: {type(valor).__name__}")
    if isinstance(valor, int):
        return valor
    if isinstance(valor, str):
        limpio = valor.strip().replace(".", "").replace(",", "").replace(" ", "")
        if limpio.isdigit():
            return int(limpio)
    raise FormaCambiada("totalHits no es un número")


def _filtro(filtros: list[Any], id_: str) -> Mapping[str, Any] | None:
    for filtro in filtros:
        if isinstance(filtro, Mapping) and filtro.get("id") == id_:
            return filtro
    return None


def _valores(filtro: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    valores = filtro.get("validValues") if filtro else None
    return [v for v in valores if isinstance(v, Mapping)] if isinstance(valores, list) else []


def interpretar(respuesta: httpx.Response, pagina: int, *, parte: bool = False) -> Pagina | None:
    """Convierte la respuesta en una :class:`Pagina`.

    Devuelve ``None`` si la consulta no tiene avisos: C21 rechaza con 404 la página 1 de una
    consulta vacía, a veces con «pagina incorrecto» y a veces con otro texto (Pando, sin avisos,
    el 3-dic-2026). En una ``parte`` de una partición (un departamento o un tipo), cualquier 404
    en la página 1 cuenta como vacía: si en realidad tenía avisos, la suma de las partes queda
    corta frente al total declarado y la corrida sale incompleta. Un 404 en otra página quiere
    decir que cambió el tope: :class:`FormaCambiada`.
    """
    if respuesta.status_code == 404 and pagina == 1 and parte:
        return None
    if respuesta.status_code == 404 and "pagina incorrecto" in respuesta.text[:200]:
        if pagina == 1:
            return None
        raise FormaCambiada(f"C21 rechazó la página {pagina}, que esperaba válida: ¿cambió el tope de páginas?")
    if respuesta.status_code != 200:
        raise ErrorFuente(f"{respuesta.url}: HTTP {respuesta.status_code}")
    if "json" not in respuesta.headers.get("content-type", ""):
        raise FormaCambiada(f"{respuesta.url}: la respuesta no es JSON")
    try:
        cuerpo = respuesta.json()
    except ValueError as exc:
        raise FormaCambiada(f"{respuesta.url}: JSON ilegible") from exc
    if not isinstance(cuerpo, Mapping) or not {"results", "totalHits", "filtros"} <= cuerpo.keys():
        raise FormaCambiada("el listado ya no trae results, totalHits y filtros")
    avisos, filtros = cuerpo["results"], cuerpo["filtros"]
    if not isinstance(avisos, list) or not isinstance(filtros, list):
        raise FormaCambiada("results o filtros ya no son listas")
    for aviso in avisos:
        if not isinstance(aviso, Mapping) or not aviso.keys() >= MARCADOR_AVISO:
            raise FormaCambiada(f"un aviso no trae {sorted(MARCADOR_AVISO)}")
    paginas = [v.get("valueES", v.get("id")) for v in _valores(_filtro(filtros, "pagina"))]
    enteros = [p for p in paginas if isinstance(p, int) and not isinstance(p, bool)]
    tipos = tuple(str(v["id"]) for v in _valores(_filtro(filtros, "tipo")) if v.get("id"))
    return Pagina(
        total=leer_total(cuerpo["totalHits"]),
        avisos=[dict(a) for a in avisos],
        ultima_valida=max(enteros) if enteros else None,
        tipos=tipos,
    )


# ---- Recorrido --------------------------------------------------------------- #


@dataclass
class ResultadoOperacion:
    """Lo leído de una operación (venta o renta)."""

    operacion: str
    total_declarado: int | None = None
    avisos: dict[str, dict[str, Any]] = field(default_factory=dict)
    paginas_esperadas: int = 0
    paginas_leidas: int = 0
    #: Avisos declarados por una consulta que no aparecen en ninguna de sus partes (p. ej. sin departamento).
    brecha_particion: int = 0
    #: Avisos que el tope de páginas deja fuera aun leyendo en los dos órdenes.
    inalcanzables: int = 0
    #: Se cortó por ``--max-paginas``.
    truncada: bool = False
    #: Diagnóstico: filas que repiten un aviso ya visto en la operación (nulo si el lector no lo cuenta).
    filas_repetidas: int | None = None
    #: De esas, las que son otra presentación del mismo aviso (RE/MAX: una fila por asesor que lo presenta,
    #: y su total cuenta filas). Cuentan para la completitud; las demás repetidas son deriva del orden.
    copresentados: int = 0


class _TopePaginas(Exception):
    """Se llegó al máximo de páginas pedido para la operación."""


class LectorC21:
    """Recorre el listado de C21 entero, partiendo las consultas que pasan del tope."""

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
        #: Se llena a medida que se lee: si la corrida se corta, lo leído sigue aquí.
        self.resultados: list[ResultadoOperacion] = []

    def leer(self) -> list[ResultadoOperacion]:
        """Lee venta y renta en todo Bolivia."""
        for operacion in OPERACIONES:
            resultado = ResultadoOperacion(operacion)
            self.resultados.append(resultado)
            try:
                resultado.total_declarado = self._nodo(resultado, Consulta(operacion), declarar=True)
            except _TopePaginas:
                resultado.truncada = True
        return self.resultados

    def _pedir(
        self, res: ResultadoOperacion, consulta: Consulta, pagina: int, orden: Orden = "ascendente"
    ) -> Pagina | None:
        if self._max_paginas is not None and res.paginas_leidas >= self._max_paginas:
            raise _TopePaginas
        url = consulta.url(pagina, orden)
        self._robots.exigir(url)
        es_parte = consulta.departamento is not None or consulta.tipo is not None
        leida = interpretar(self._cliente.get(url), pagina, parte=es_parte)
        res.paginas_leidas += 1
        if leida is not None:
            for aviso in leida.avisos:
                limpio = self._saneador.sanear(aviso)
                limpio["_operacion"] = res.operacion
                res.avisos.setdefault(str(aviso["id"]), limpio)
        return leida

    def _nodo(self, res: ResultadoOperacion, consulta: Consulta, *, declarar: bool = False) -> int:
        """Lee una consulta entera y devuelve cuántos avisos declaró."""
        res.paginas_esperadas += 1
        primera = self._pedir(res, consulta, 1)
        if primera is None:
            return 0
        if declarar:
            res.total_declarado = primera.total
        necesarias = math.ceil(primera.total / TAMANO_PAGINA)
        tope = primera.ultima_valida or TOPE_PAGINAS
        self._avisar(f"{consulta.nombre}: {primera.total} avisos, {necesarias} páginas")
        if necesarias <= tope:
            res.paginas_esperadas += max(0, necesarias - 1)
            for pagina in range(2, necesarias + 1):
                self._pedir(res, consulta, pagina)
            return primera.total
        partes = self._partir(consulta, primera)
        if partes:
            suma = sum(self._nodo(res, parte) for parte in partes)
            res.brecha_particion += max(0, primera.total - suma)
            return primera.total
        # Hoja que no se puede partir más: hasta el tope en un orden y lo que falte en el otro.
        faltan = primera.total - tope * TAMANO_PAGINA
        al_reves = min(tope, math.ceil(faltan / TAMANO_PAGINA) + 1)  # una página de más por el solapamiento
        res.paginas_esperadas += (tope - 1) + al_reves
        res.inalcanzables += max(0, primera.total - 2 * tope * TAMANO_PAGINA)
        for pagina in range(2, tope + 1):
            self._pedir(res, consulta, pagina)
        for pagina in range(1, al_reves + 1):
            self._pedir(res, consulta, pagina, "descendiente")
        return primera.total

    @staticmethod
    def _partir(consulta: Consulta, primera: Pagina) -> list[Consulta]:
        if consulta.departamento is None:
            return [replace(consulta, departamento=d) for d in DEPARTAMENTOS]
        if consulta.tipo is None:
            return [replace(consulta, tipo=t) for t in primera.tipos]
        return []

    def _avisar(self, texto: str) -> None:
        if self._progreso:
            print(f"  {texto}", flush=True)


def tolerancia(declarado: int) -> int:
    """Diferencia admitida entre avisos vistos y declarados: 3 avisos o el 0,2 %, lo que sea mayor.

    Cubre los avisos que entran o salen durante la corrida (unos minutos) y los pocos que una
    partición no alcanza (un aviso sin departamento). Ver ``docs/metodo.md``.
    """
    return max(3, math.ceil(declarado * 0.002))


def operacion_completa(res: ResultadoOperacion) -> bool:
    """Completa: se leyeron todas las páginas previstas y los ids únicos coinciden con lo declarado."""
    if res.total_declarado is None or res.truncada or res.paginas_leidas < res.paginas_esperadas:
        return False
    return abs(len(res.avisos) + res.copresentados - res.total_declarado) <= tolerancia(res.total_declarado)
