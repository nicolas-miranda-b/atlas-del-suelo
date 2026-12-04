"""Lectura de encabezados con reglas: dormitorios, etapa, nombre del edificio y entrega anunciada.

El listado de C21 no trae descripción: solo el título del aviso (``encabezado``). Estas reglas leen
lo que se puede leer con seguridad; lo que no resuelven va, con tope y caché, al lector de modelo
(:mod:`atlas.lector`). Las reglas no inventan: si el texto es ambiguo (``1 y 2 dormitorios``,
``monoambientes y 1 dormitorio``) devuelven ``None``.

* **Dormitorios.** ``0`` es monoambiente (C21 lo carga como 1 dormitorio). Acepta cifras y palabras
  (``dos suites``) y los códigos de modelo con D mayúscula (``1D-A``, ``3D``).
* **Etapa.** ``preventa``, ``en_obra``, ``a_estrenar`` (también «entrega inmediata») o ``usado``.
  La ausencia de etapa no dice nada: un aviso de reventa casi nunca dice «usado».
* **Nombre.** Tras «edificio», «condominio», «torre», «residencial», «proyecto» o «complejo»; antes
  de «tower», «residence», «living» y otras palabras de marca; entre comillas; o un tramo corto del
  título separado por ``|`` o guiones que no tenga palabras genéricas ni de ubicación. Las reglas no
  llevan nombres de proyectos reales.
* **Entrega.** Mes y año (o solo año) después de «entrega».
* **Pisos del edificio.** «edificio de 18 pisos», «torre de 12 niveles» (no el piso de la unidad).

Las mismas reglas se aplican a la **descripción** de la ficha (:func:`leer_descripcion`), línea por
línea y solo con las formas fuertes del nombre (palabra de edificio, comillas, marca): en un texto
largo, un tramo suelto entre guiones no identifica un edificio.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

#: Sube cuando cambia lo que devuelven las reglas.
VERSION_REGLAS = "2"

Etapa = Literal["preventa", "en_obra", "a_estrenar", "usado"]
ETAPAS: tuple[Etapa, ...] = ("preventa", "en_obra", "a_estrenar", "usado")

MESES = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}

_PALABRAS_NUMERO = {"un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5}

_N = r"(?:\d{1,2}|un[oa]?|dos|tres|cuatro|cinco)"
_DORM = r"(?:dormitorios?|dorms?\b\.?|dorm\.|habitaciones|habitaci[oó]n|hab\b\.?|rec[aá]maras?|suites?)"
_MONO = re.compile(r"\bmono\s*-?\s*ambientes?\b|\bmonoamb\b", re.IGNORECASE)
_DORMITORIOS = re.compile(rf"(?<![\w.,])({_N})\s*-?\s*{_DORM}", re.IGNORECASE)
# «1 y 2 dormitorios», «1, 2 y 3 dorm.»: varias tipologías en un aviso.
_VARIAS = re.compile(rf"(?<![\w.,]){_N}\s*(?:,|y|o|/|-|a)\s*{_N}(?:\s*(?:,|y|o)\s*{_N})?\s*-?\s*{_DORM}", re.IGNORECASE)
# Código de modelo con D mayúscula: «1D-A», «3D», «2D».
_CODIGO_D = re.compile(r"(?<![\w.,])([1-5])\s?D(?:-[A-Z0-9]{1,3})?\b")

_ETAPAS: tuple[tuple[Etapa, re.Pattern[str]], ...] = (
    ("preventa", re.compile(r"\bpre[\s\-‐–]?venta\b|\blanzamiento\b", re.IGNORECASE)),
    ("en_obra", re.compile(r"\ben\s+(?:obra|construcci[oó]n)\b|\bobra\s+gruesa\b", re.IGNORECASE)),
    (
        "a_estrenar",
        re.compile(r"\b(?:a|para)\s+estrenar\b|\bestrenar\b|\bentrega\s+inmediata\b|\breci[eé]n\s+entregad", re.I),
    ),
    ("usado", re.compile(r"\busad[oa]s?\b|\bsegunda\s+mano\b", re.IGNORECASE)),
)

_MES = (
    r"(?:ene(?:ro)?|feb(?:rero)?|mar(?:zo)?|abr(?:il)?|may(?:o)?|jun(?:io)?|jul(?:io)?|ago(?:sto)?"
    r"|sep(?:tiembre)?|set(?:iembre)?|oct(?:ubre)?|nov(?:iembre)?|dic(?:iembre)?)"
)
_ENTREGA = re.compile(
    rf"\bentrega\w*(?:\s*(?::|\b(?:en|para|el|la|prevista|estimada|programada)\b))*\s*"
    rf"(?:(?P<mes>{_MES})\.?\s*(?:de|del|-|/)?\s*|(?P<mesnum>\d{{1,2}})\s*[/\-]\s*"
    rf"|(?:(?:1er|primer|2do|segundo)\s+semestre|fin(?:es|al)?)\s*(?:de|del)?\s*)?(?P<anio>20[2-4]\d)\b",
    re.IGNORECASE,
)

# Pisos del edificio: «edificio de 18 pisos», «12 plantas», «torre de 20 niveles». No «piso 15» ni «15° piso».
# Desde 4: «casa de 2 plantas» o «dúplex de 2 niveles» hablan de la unidad, no del edificio.
_PISOS = re.compile(r"(?<![\w.,°º])(\d{1,2})\s+(?:pisos|plantas|niveles)\b", re.IGNORECASE)
PISOS_MIN, PISOS_MAX = 4, 60

# Nombre tras una palabra de edificio.
_PREFIJO = re.compile(
    r"\b(?:edifici?o|edif\.|condominio|cond\.|torres?|residencial|proyecto|complejo)\s+(?P<resto>.+)",
    re.IGNORECASE,
)
# Nombre antes de una palabra de marca («X Tower», «X Residence»).
_SUFIJO = re.compile(
    r"(?P<nombre>(?:[^\W\d_][\w'&.]*\s+){0,2}[^\W\d_][\w'&.]*)\s+"
    r"(?P<marca>towers?|residences?|living|homes?|plaza|park|garden)\b",
    re.IGNORECASE,
)
_COMILLAS = re.compile(r"[\"“”«»]\s*([^\"“”«»]{2,60}?)\s*[\"“”«»]")
_SEPARADORES = re.compile(r"\s+[-–—]\s*|\s*[-–—]\s+|\s*\|\s*")
_CORTE = re.compile(r"\s*(?:[|/,;:()\[\]\"“”«»!¡?¿]|\s[-–—]\s|\s[-–—]|[-–—]\s|$)")


def _palabras(texto: str) -> frozenset[str]:
    return frozenset(texto.split())


#: Palabras que terminan un nombre: lo que sigue ya no es parte de él.
_PARADAS = _palabras(
    """
    a al ante con de del desde el en entre frente junto la las los para por sobre y o
    ubicado ubicada ubicados situado zona av avenida calle esq esquina barrio
    venta vendo vende preventa pre alquiler alquilo anticretico anticresis oferta
    departamento departamentos depto deptos dpto dptos depa monoambiente monoambientes
    dormitorio dormitorios dorm habitacion habitaciones suite suites
    piso pisos amoblado amoblados semiamoblado equipado nuevo nueva estrenar entrega
    lujo hermoso hermosa exclusivo exclusiva excelente moderno moderna
    """
)
#: Un tramo con alguna de estas palabras no es un nombre.
_GENERICAS = _PARADAS | _palabras(
    """
    casa casas terreno terrenos lote lotes local oficina penthouse duplex loft inmueble propiedad
    inversion oportunidad credito directo financiamiento m2 mts precio ocasion remate gran
    vista panoramica balcon parqueo garaje baulera piscina estudio tipo modelo ochava flex monoflex area areas social
    cerrado cerrada privado privada familiar seguro segura centrico amplio amplia
    equipetrol equipetro norte sur este oeste centro urubo anillo radial santa cruz bolivia paz cochabamba
    tarija sucre colegio universidad mercado plaza parque
    cuarto primer segundo tercer tercero quinto sexto septimo octavo noveno 1er 2do 3er 4to 5to 6to 7mo 8vo 9no
    """
)
#: Artículos: no cortan un nombre («Condominio Las Garzas»); si quedan al final se quitan.
_ARTICULOS = _palabras("el la las los")
#: Palabras de edificio que se quitan al normalizar un nombre.
_PALABRAS_EDIFICIO = _palabras("edificio edif condominio cond torre torres residencial proyecto complejo conjunto")


@dataclass(frozen=True)
class LecturaReglas:
    """Lo que las reglas leyeron de un encabezado. ``None`` es «no se lee» (no «no tiene»)."""

    dormitorios: int | None = None
    varias_tipologias: bool = False
    etapa: Etapa | None = None
    nombre: str | None = None
    entrega_anio: int | None = None
    entrega_mes: int | None = None
    pisos: int | None = None


def sin_acentos(texto: str) -> str:
    """Minúsculas y sin tildes (``Macororó`` → ``macororo``)."""
    descompuesto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def normalizar_nombre(nombre: str | None) -> str | None:
    """Clave para comparar nombres: minúsculas, sin tildes ni signos, sin «edificio/condominio/torre»."""
    if not nombre:
        return None
    palabras = re.sub(r"[^\w]+", " ", sin_acentos(nombre)).split()
    palabras = [p for p in palabras if p not in _PALABRAS_EDIFICIO]
    clave = " ".join(palabras)
    return clave or None


def _numero(texto: str) -> int:
    return int(texto) if texto.isdigit() else _PALABRAS_NUMERO[texto.casefold()]


def leer_dormitorios(texto: str) -> tuple[int | None, bool]:
    """Dormitorios del título (``0`` = monoambiente) y si menciona varias tipologías."""
    valores: set[int] = set()
    if _MONO.search(texto):
        valores.add(0)
    if _VARIAS.search(texto):
        return None, True
    valores |= {_numero(m.group(1)) for m in _DORMITORIOS.finditer(texto)}
    valores |= {int(m.group(1)) for m in _CODIGO_D.finditer(texto)}
    valores = {v for v in valores if v <= 10}
    if len(valores) == 1:
        return valores.pop(), False
    return None, len(valores) > 1


def leer_etapa(texto: str) -> Etapa | None:
    """La primera etapa que aparece, en el orden preventa, en obra, a estrenar, usado."""
    for etapa, patron in _ETAPAS:
        if patron.search(texto):
            return etapa
    return None


def leer_entrega(texto: str) -> tuple[int | None, int | None]:
    """Año y mes (si lo hay) de la entrega anunciada."""
    encontrada = _ENTREGA.search(texto)
    if not encontrada:
        return None, None
    anio = int(encontrada.group("anio"))
    mes: int | None = None
    if encontrada.group("mes"):
        mes = MESES[sin_acentos(encontrada.group("mes"))[:3]]
    elif encontrada.group("mesnum") and 1 <= int(encontrada.group("mesnum")) <= 12:
        mes = int(encontrada.group("mesnum"))
    return anio, mes


def leer_pisos(texto: str) -> int | None:
    """Pisos del edificio si el texto los dice una sola vez (o siempre igual), entre 4 y 60."""
    valores = {int(m.group(1)) for m in _PISOS.finditer(texto)}
    valores = {v for v in valores if PISOS_MIN <= v <= PISOS_MAX}
    return valores.pop() if len(valores) == 1 else None


def _limpiar_nombre(candidato: str) -> str | None:
    """Recorta un nombre en la primera palabra de parada y lo descarta si no queda nada propio."""
    palabras: list[str] = []
    for palabra in candidato.split():
        base = sin_acentos(palabra.strip(".'"))
        if base in _ARTICULOS:
            palabras.append(palabra)
            continue
        if base in _PARADAS or re.fullmatch(r"\d+(?:[.,]\d+)?m2?", base):
            break
        palabras.append(palabra.strip(".,"))
        if len(palabras) == 4:
            break
    while palabras and sin_acentos(palabras[-1]) in _GENERICAS | _ARTICULOS:
        palabras.pop()
    if not palabras:
        return None
    propias = [p for p in palabras if sin_acentos(p) not in _GENERICAS and sin_acentos(p) not in _PALABRAS_EDIFICIO]
    if not any(_palabra_propia(p) for p in propias):
        return None
    return " ".join(palabras)


_ROMANO = re.compile(r"[ivxlc]+", re.IGNORECASE)


def _palabra_propia(palabra: str) -> bool:
    """Una palabra que puede identificar un edificio: al menos dos letras y no un número romano."""
    return bool(re.search(r"[^\W\d_]{2,}", palabra)) and not _ROMANO.fullmatch(palabra)


def _tramo_es_nombre(tramo: str) -> bool:
    palabras = [sin_acentos(p.strip(".")) for p in tramo.split()]
    if not 1 <= len(palabras) <= 3:
        return False
    if any(p in _GENERICAS or p in _PALABRAS_EDIFICIO for p in palabras):
        return False
    if any(re.fullmatch(r"\d+(?:[.,]\d+)?(?:m2?)?", p) for p in palabras):
        return False
    return any(_palabra_propia(p) for p in palabras)


def _candidatos(texto: str, *, tramos: bool = True) -> Iterator[str | None]:
    """Nombres posibles, del más confiable al menos: palabra de edificio, comillas, marca, tramo."""
    for encontrada in _PREFIJO.finditer(texto):
        yield _limpiar_nombre(_CORTE.split(encontrada.group("resto"), maxsplit=1)[0])
    for encontrada in _COMILLAS.finditer(texto):
        yield _limpiar_nombre(re.sub(r"^(?:edificio|condominio|torres?)\s+", "", encontrada.group(1), flags=re.I))
    for encontrada in _SUFIJO.finditer(texto):
        # Las palabras propias inmediatamente antes de la marca («en venta Brisa Tower» → «Brisa Tower»).
        propias: list[str] = []
        for palabra in reversed(encontrada.group("nombre").split()):
            if sin_acentos(palabra) in _GENERICAS:
                break
            propias.insert(0, palabra)
        if any(_palabra_propia(p) for p in propias):
            yield f"{' '.join(propias)} {encontrada.group('marca')}"
    if not tramos:
        return
    partes = [t.strip(" .") for t in _SEPARADORES.split(texto)]
    if len(partes) > 1:
        yield from (parte for parte in partes if _tramo_es_nombre(parte))


def leer_nombre(texto: str, lugares: frozenset[str] = frozenset(), *, tramos: bool = True) -> str | None:
    """Nombre del edificio, condominio o proyecto, tal como aparece en el título.

    ``lugares`` son nombres de zonas, barrios y ciudades ya normalizados (:func:`normalizar_nombre`):
    un candidato que es un lugar («Sopocachi», «Equipetrol Norte») no es un nombre de edificio.
    """
    for nombre in _candidatos(texto, tramos=tramos):
        if nombre and normalizar_nombre(nombre) not in lugares:
            return nombre
    return None


def leer(encabezado: str | None, lugares: frozenset[str] = frozenset()) -> LecturaReglas:
    """Aplica todas las reglas a un encabezado (``lugares``: ver :func:`leer_nombre`)."""
    if not encabezado:
        return LecturaReglas()
    dormitorios, varias = leer_dormitorios(encabezado)
    anio, mes = leer_entrega(encabezado)
    return LecturaReglas(
        dormitorios=dormitorios,
        varias_tipologias=varias,
        etapa=leer_etapa(encabezado),
        nombre=leer_nombre(encabezado, lugares),
        entrega_anio=anio,
        entrega_mes=mes,
        pisos=leer_pisos(encabezado),
    )


def _capitalizado(nombre: str) -> bool:
    """En un texto largo, un nombre propio va con mayúscula: «que combina diseño» no es un edificio."""
    return all(p[0].isupper() or p[0].isdigit() or sin_acentos(p) in _CONECTORES for p in nombre.split())


#: Palabras que pueden ir en minúscula dentro de un nombre propio («Santa Cruz la Vieja»).
_CONECTORES = _ARTICULOS | _palabras("de del y")


def leer_descripcion(descripcion: str | None, lugares: frozenset[str] = frozenset()) -> LecturaReglas:
    """Etapa, entrega, nombre y pisos de la descripción de una ficha (no dormitorios).

    La descripción suele hablar de varias unidades o del edificio entero: los dormitorios quedan para
    el título y el portal. El nombre se busca línea por línea, solo con las formas fuertes y con
    mayúscula inicial en cada palabra (salvo artículos y «de»).
    """
    if not descripcion:
        return LecturaReglas()
    nombre = next(
        (
            candidato
            for linea in descripcion.splitlines()
            for candidato in _candidatos(linea, tramos=False)
            if candidato and _capitalizado(candidato) and normalizar_nombre(candidato) not in lugares
        ),
        None,
    )
    anio, mes = leer_entrega(descripcion)
    return LecturaReglas(
        etapa=leer_etapa(descripcion),
        nombre=nombre,
        entrega_anio=anio,
        entrega_mes=mes,
        pisos=leer_pisos(descripcion),
    )
