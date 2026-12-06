"""Agrupación de avisos en proyectos (edificios, condominios) y registro curado.

**Candidatos.** Avisos de venta de departamento o de casa en condominio con coordenada útil (ni
sospechosa ni de baja precisión). Dos candidatos se comparan si están a ≤ 40 m o en la misma celda
H3 de resolución 11; si tienen exactamente el mismo nombre normalizado, hasta 150 m (medido el
3-dic: las oficinas ubican el mismo edificio con 40 a 150 m de diferencia).

**Confirmación.** Se unen si tienen el mismo nombre normalizado, o si a uno (o a los dos) le falta
el nombre y los publica la misma oficina con USD/m² compatibles (a lo sumo 30 % de diferencia; si
falta el precio, la misma coordenada exacta). Dos nombres distintos nunca se unen, ni por
transitividad: un grupo nunca tiene dos nombres.

**Proyecto.** Un grupo con nombre. Lo que queda sin nombre, aunque sean varios avisos juntos de una
oficina («edificio probable»), queda **sin asignar**: no se fuerza. El mismo nombre en grupos que no
llegaron a unirse por distancia no se une: si hay otro grupo con ese nombre a menos de 2 km, cada uno
se marca ``nombre_repetido_lejos`` para revisarlo (más lejos es otro edificio que se llama igual).

**Registro curado** (``config/proyectos.yaml``). Manda sobre lo automático: sus alias se traducen al
nombre del registro antes de agrupar; todos los grupos con ese nombre (en su corredor, si lo dice) se
unen en un solo proyecto aunque estén lejos; ``avisos_unir`` mete avisos puntuales (aunque su
coordenada sea sospechosa) y ``avisos_separar`` los saca. Etapa, entrega, pisos y unidades del
registro reemplazan lo leído en los avisos, con su fuente y fecha.

**Dos portales.** Las oficinas de RE/MAX llevan prefijo (``remax-…``), así que la unión por oficina es
siempre dentro de un portal. La unión por nombre no mira el portal: un aviso de C21 y uno de RE/MAX con
el mismo nombre normalizado a ≤ 150 m quedan en el mismo proyecto. El listado de RE/MAX no trae título:
su nombre sale del título de la ficha (:mod:`atlas.fichas_remax`), y sin ficha queda sin nombre. Un
aviso marcado como duplicado de otro portal no se agrupa (``duplicado_entre_portales``): la unidad ya
cuenta por el otro aviso.

**Límite.** Dos unidades iguales del mismo edificio publicadas en dos avisos no se distinguen de una
unidad publicada dos veces: se cuentan como **unidades anunciadas**, no como inventario.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations
from pathlib import Path
from statistics import median
from typing import Any, Literal

import h3
import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator

from atlas.encabezados import Etapa, normalizar_nombre

RUTA_POR_OMISION = Path("config/proyectos.yaml")
DISTANCIA_MAXIMA_M = 40.0
DISTANCIA_MISMO_NOMBRE_M = 150.0
DISTANCIA_REVISAR_M = 2000.0
RESOLUCION_EDIFICIO = 11
TOLERANCIA_USD_M2 = 1.3

MotivoUnion = Literal["nombre", "oficina", "registro"]


# ---- Registro curado ------------------------------------------------------------ #


class Fuente(BaseModel):
    """De dónde sale un dato del registro."""

    model_config = ConfigDict(extra="forbid")

    fuente: HttpUrl
    fecha: date


class DatoEtapa(Fuente):
    valor: Literal["preventa", "en_obra", "a_estrenar", "usado"]


class DatoEntrega(Fuente):
    anio: int = Field(ge=2000, le=2045)
    mes: int | None = Field(default=None, ge=1, le=12)


class DatoEntero(Fuente):
    valor: int = Field(gt=0)


class ProyectoRegistro(BaseModel):
    """Un proyecto del registro curado. Cada dato lleva su fuente (URL) y la fecha en que se vio."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,60}$")
    nombre: str = Field(min_length=2)
    alias: list[str] = Field(default_factory=list)
    corredor: str | None = None
    avisos_unir: list[str] = Field(default_factory=list)
    avisos_separar: list[str] = Field(default_factory=list)
    etapa: DatoEtapa | None = None
    entrega: DatoEntrega | None = None
    pisos: DatoEntero | None = None
    unidades_totales: DatoEntero | None = None
    notas: str | None = None

    @field_validator("avisos_unir", "avisos_separar")
    @classmethod
    def _claves(cls, valores: list[str]) -> list[str]:
        for valor in valores:
            portal, _, id_aviso = valor.partition(":")
            if not portal or not id_aviso:
                raise ValueError(f"aviso {valor!r}: se escribe como portal:id (por ejemplo c21:123456)")
        return valores

    @property
    def clave_nombre(self) -> str:
        clave = normalizar_nombre(self.nombre)
        if clave is None:
            raise ValueError(f"el proyecto {self.id} no tiene un nombre normalizable")
        return clave


class Registro(BaseModel):
    """``config/proyectos.yaml``."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    proyectos: list[ProyectoRegistro] = Field(default_factory=list)

    def validar_cruces(self) -> Registro:
        """Ids únicos y un mismo nombre o aviso en un solo proyecto."""
        vistos: dict[str, str] = {}
        for proyecto in self.proyectos:
            claves = [f"id:{proyecto.id}", f"nombre:{proyecto.clave_nombre}"]
            claves += [f"nombre:{normalizar_nombre(a)}" for a in proyecto.alias]
            claves += [f"aviso:{a}" for a in proyecto.avisos_unir]
            for clave in claves:
                if clave in vistos and vistos[clave] != proyecto.id:
                    raise ValueError(f"{clave} aparece en {vistos[clave]} y en {proyecto.id}")
                vistos[clave] = proyecto.id
        return self


def cargar_registro(ruta: Path = RUTA_POR_OMISION) -> Registro:
    """Lee y valida el registro; un archivo vacío o que no existe es un registro vacío."""
    if not ruta.is_file():
        return Registro()
    datos = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
    return Registro.model_validate(datos).validar_cruces()


# ---- Agrupación ---------------------------------------------------------------- #


@dataclass(frozen=True)
class AvisoAgrupable:
    """Lo que la agrupación necesita de un aviso. ``clave`` es ``portal:id_aviso``."""

    clave: str
    candidato: bool
    coordenada_util: bool
    lat: float | None
    lon: float | None
    nombre: str | None
    id_oficina: str | None
    usd_m2: float | None
    corredor: str | None
    primera_vez: date | None = None
    #: Motivo para dejarlo fuera aunque sea candidato (``duplicado_entre_portales``: ya cuenta en otro portal).
    fuera: str | None = None


@dataclass
class Grupo:
    """Un proyecto armado: sus miembros y cómo se unió cada uno."""

    id_proyecto: str
    nombre_norm: str
    origen: Literal["automatico", "registro"]
    miembros: dict[str, MotivoUnion] = field(default_factory=dict)
    nombre_repetido_lejos: bool = False
    registro: ProyectoRegistro | None = None


@dataclass(frozen=True)
class Agrupacion:
    """Proyectos y, para cada aviso que no quedó en uno, el motivo."""

    grupos: list[Grupo]
    sin_asignar: dict[str, str]

    def proyecto_de(self) -> dict[str, tuple[str, MotivoUnion]]:
        return {clave: (g.id_proyecto, motivo) for g in self.grupos for clave, motivo in g.miembros.items()}


def distancia_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distancia de gran círculo en metros."""
    radio = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat, dlon = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radio * math.asin(math.sqrt(a))


def _compatibles(a: AvisoAgrupable, b: AvisoAgrupable, distancia: float) -> bool:
    if a.usd_m2 and b.usd_m2:
        return max(a.usd_m2, b.usd_m2) / min(a.usd_m2, b.usd_m2) <= TOLERANCIA_USD_M2
    return distancia < 1.0


class _Union:
    """Unión de conjuntos que no deja juntar dos nombres distintos."""

    def __init__(self, claves: Iterable[str], nombres: Mapping[str, str | None]) -> None:
        self.padre = {c: c for c in claves}
        self.nombres: dict[str, set[str]] = {c: {n} if (n := nombres[c]) else set() for c in self.padre}

    def raiz(self, clave: str) -> str:
        while self.padre[clave] != clave:
            self.padre[clave] = self.padre[self.padre[clave]]
            clave = self.padre[clave]
        return clave

    def unir(self, a: str, b: str) -> bool:
        ra, rb = self.raiz(a), self.raiz(b)
        if ra == rb:
            return True
        if len(self.nombres[ra] | self.nombres[rb]) > 1:
            return False
        menor, mayor = sorted((ra, rb))
        self.padre[mayor] = menor
        self.nombres[menor] |= self.nombres.pop(mayor)
        return True


def _coordenada(aviso: AvisoAgrupable) -> tuple[float, float]:
    if aviso.lat is None or aviso.lon is None:
        raise ValueError(f"{aviso.clave}: un candidato necesita coordenada")
    return aviso.lat, aviso.lon


def _pares(avisos: Sequence[AvisoAgrupable]) -> list[tuple[float, str, str]]:
    """Pares a ≤ 150 m (o en la misma celda de resolución 11), con su distancia.

    Las celdas de resolución 9 miden unos 174 m de lado: dos puntos a ≤ 150 m están en la misma celda
    o en celdas vecinas, así que basta con mirar el anillo 1.
    """
    por_celda: dict[str, list[AvisoAgrupable]] = {}
    celda11: dict[str, str] = {}
    for aviso in avisos:
        lat, lon = _coordenada(aviso)
        por_celda.setdefault(h3.latlng_to_cell(lat, lon, 9), []).append(aviso)
        celda11[aviso.clave] = h3.latlng_to_cell(lat, lon, RESOLUCION_EDIFICIO)
    pares = []
    for celda, propios in sorted(por_celda.items()):
        vecinos = [v for c in sorted(h3.grid_disk(celda, 1)) for v in por_celda.get(c, [])]
        for a in propios:
            for b in vecinos:
                if a.clave >= b.clave:
                    continue
                d = distancia_m(*_coordenada(a), *_coordenada(b))
                if celda11[a.clave] == celda11[b.clave]:
                    d = min(d, DISTANCIA_MAXIMA_M)
                if d <= DISTANCIA_MISMO_NOMBRE_M:
                    pares.append((d, a.clave, b.clave))
    return sorted(pares)


def _centro(avisos: Sequence[AvisoAgrupable]) -> tuple[float, float]:
    puntos = [_coordenada(a) for a in avisos]
    return median(p[0] for p in puntos), median(p[1] for p in puntos)


def _id_automatico(nombre_norm: str, celda: str) -> str:
    return "p-" + hashlib.sha1(f"{nombre_norm}|{celda}".encode()).hexdigest()[:10]


def agrupar(avisos: Sequence[AvisoAgrupable], registro: Registro | None = None) -> Agrupacion:
    """Agrupa los avisos en proyectos. Determinista: mismo orden de entrada o no, mismo resultado."""
    registro = registro or Registro()
    alias: dict[str, str] = {}
    for proyecto in registro.proyectos:
        alias[proyecto.clave_nombre] = proyecto.clave_nombre
        for otro in proyecto.alias:
            clave_alias = normalizar_nombre(otro)
            if clave_alias:
                alias[clave_alias] = proyecto.clave_nombre
    separar = {a: p for p in registro.proyectos for a in p.avisos_separar}
    unir = {a: p for p in registro.proyectos for a in p.avisos_unir}

    por_clave = {a.clave: a for a in sorted(avisos, key=lambda a: a.clave)}
    nombres: dict[str, str | None] = {}
    for clave, aviso in por_clave.items():
        norm = normalizar_nombre(aviso.nombre)
        nombres[clave] = alias.get(norm, norm) if norm else None

    sin_asignar: dict[str, str] = {}
    candidatos = []
    for clave, aviso in por_clave.items():
        if clave in unir:
            continue
        if clave in separar:
            sin_asignar[clave] = "separado_por_registro"
        elif not aviso.candidato:
            sin_asignar[clave] = "no_es_candidato"
        elif aviso.fuera:
            sin_asignar[clave] = aviso.fuera
        elif not aviso.coordenada_util or aviso.lat is None or aviso.lon is None:
            sin_asignar[clave] = "coordenada_sospechosa"
        else:
            candidatos.append(aviso)

    union = _Union([a.clave for a in candidatos], nombres)
    motivo: dict[str, MotivoUnion] = {}
    pares = _pares(candidatos)
    # Primero los pares con el mismo nombre; después, los de la misma oficina sin nombre en uno de los dos.
    for _, a, b in pares:
        if nombres[a] and nombres[a] == nombres[b]:
            union.unir(a, b)
    for d, a, b in pares:
        aviso_a, aviso_b = por_clave[a], por_clave[b]
        if d > DISTANCIA_MAXIMA_M or (nombres[a] and nombres[b]):
            continue
        if aviso_a.id_oficina and aviso_a.id_oficina == aviso_b.id_oficina and _compatibles(aviso_a, aviso_b, d):
            union.unir(a, b)

    componentes: dict[str, list[str]] = {}
    for aviso in candidatos:
        componentes.setdefault(union.raiz(aviso.clave), []).append(aviso.clave)

    grupos: list[Grupo] = []
    por_registro: dict[str, Grupo] = {
        p.id: Grupo(id_proyecto=f"r-{p.id}", nombre_norm=p.clave_nombre, origen="registro", registro=p)
        for p in registro.proyectos
    }
    registro_por_nombre = {p.clave_nombre: p for p in registro.proyectos}
    automaticos: list[tuple[str, list[str]]] = []
    for raiz, claves in sorted(componentes.items()):
        nombre_grupo = next(iter(union.nombres[raiz]), None)
        if nombre_grupo is None:
            for clave in claves:
                sin_asignar[clave] = "sin_nombre"
            continue
        for clave in claves:
            motivo[clave] = "nombre" if nombres[clave] else "oficina"
        curado = registro_por_nombre.get(nombre_grupo)
        corredores = Counter(por_clave[c].corredor for c in claves)
        if curado and (curado.corredor is None or curado.corredor in corredores):
            for clave in claves:
                por_registro[curado.id].miembros[clave] = motivo[clave]
        else:
            automaticos.append((nombre_grupo, claves))

    for clave, proyecto in sorted(unir.items()):
        if clave in por_clave:
            por_registro[proyecto.id].miembros[clave] = "registro"

    centros = {min(claves): _centro([por_clave[c] for c in claves]) for _, claves in automaticos}
    cerca: set[str] = set()
    for (nombre_a, claves_a), (nombre_b, claves_b) in combinations(automaticos, 2):
        if nombre_a == nombre_b:
            centro_a, centro_b = centros[min(claves_a)], centros[min(claves_b)]
            if distancia_m(*centro_a, *centro_b) <= DISTANCIA_REVISAR_M:
                cerca |= {min(claves_a), min(claves_b)}
    usados: Counter[str] = Counter()
    for nombre_grupo, claves in sorted(automaticos, key=lambda par: (par[0], min(par[1]))):
        primero = min(claves, key=lambda c: (por_clave[c].primera_vez or date.max, c))
        base = _id_automatico(nombre_grupo, h3.latlng_to_cell(*_coordenada(por_clave[primero]), 8))
        usados[base] += 1
        id_proyecto = base if usados[base] == 1 else f"{base}-{usados[base]}"
        grupos.append(
            Grupo(
                id_proyecto=id_proyecto,
                nombre_norm=nombre_grupo,
                origen="automatico",
                miembros={c: motivo[c] for c in sorted(claves)},
                nombre_repetido_lejos=min(claves) in cerca,
            )
        )
    grupos.extend(g for g in por_registro.values() if g.miembros)
    for grupo in grupos:
        for clave in grupo.miembros:
            sin_asignar.pop(clave, None)
    return Agrupacion(grupos=sorted(grupos, key=lambda g: g.id_proyecto), sin_asignar=dict(sorted(sin_asignar.items())))


# ---- Ficha de proyecto ------------------------------------------------------------ #

CATEGORIAS_DORMITORIOS = ("mono", "1", "2", "3", "4+")
_ORDEN_ETAPAS: tuple[Etapa, ...] = ("preventa", "en_obra", "a_estrenar", "usado")


def _moda[T](valores: Iterable[T], orden: Sequence[T] | None = None) -> tuple[T | None, int]:
    """El valor más frecuente y cuántas veces aparece; empates por ``orden`` o por valor."""
    conteo = Counter(v for v in valores if v is not None)
    if not conteo:
        return None, 0

    def clave(par: tuple[T, int]) -> tuple[int, int, str]:
        posicion = orden.index(par[0]) if orden is not None and par[0] in orden else 0
        return (-par[1], posicion, str(par[0]))

    valor, veces = sorted(conteo.items(), key=clave)[0]
    return valor, veces


def _fuente(fuentes: set[str | None]) -> str:
    """De dónde sale un dato del proyecto: el título manda sobre la ficha y la ficha sobre el modelo."""
    if "regla" in fuentes:
        return "encabezado"
    return "ficha" if "ficha" in fuentes else "modelo"


def ficha(grupo: Grupo, miembros: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Ficha de un proyecto a partir de las filas de ``avisos_actuales`` de sus miembros."""
    registro = grupo.registro
    nombres = [m["nombre_extraido"] for m in miembros]
    # Un título en mayúsculas («EDIFICIO X», frecuente en RE/MAX) solo da el nombre si no hay otra forma.
    legibles = [n for n in nombres if n and not n.isupper()]
    nombre = registro.nombre if registro else (_moda(legibles)[0] or _moda(nombres)[0] or grupo.nombre_norm)
    corredor, _ = _moda([m["corredor"] for m in miembros])

    etapa: str | None
    etapa_fuente: str | None = None
    etapa_url: str | None = None
    if registro and registro.etapa:
        etapa, etapa_fuente, etapa_url = registro.etapa.valor, "registro", str(registro.etapa.fuente)
    else:
        etapa, _ = _moda([m["etapa"] for m in miembros], _ORDEN_ETAPAS)
        if etapa is not None:
            etapa_fuente = _fuente({m["etapa_por"] for m in miembros if m["etapa"] == etapa})

    entrega_anio: int | None = None
    entrega_mes: int | None = None
    entrega_fuente: str | None = None
    entrega_url: str | None = None
    entrega_avisos = 0
    if registro and registro.entrega:
        entrega_anio, entrega_mes = registro.entrega.anio, registro.entrega.mes
        entrega_fuente, entrega_url = "registro", str(registro.entrega.fuente)
    else:
        entregas = [(m["entrega_anio"], m["entrega_mes"]) for m in miembros if m["entrega_anio"] is not None]
        mejor, entrega_avisos = _moda(entregas)
        if mejor is not None:
            entrega_anio, entrega_mes = mejor
            entrega_fuente = _fuente(
                {m["entrega_por"] for m in miembros if (m["entrega_anio"], m["entrega_mes"]) == mejor}
            )

    pisos: int | None = None
    pisos_fuente: str | None = None
    if registro and registro.pisos:
        pisos, pisos_fuente = registro.pisos.valor, "registro"
    else:
        pisos, _ = _moda([m.get("pisos") for m in miembros])
        if pisos is not None:
            pisos_fuente = _fuente({m.get("pisos_por") for m in miembros if m.get("pisos") == pisos})

    tipologias = Counter(m["categoria_dormitorios"] or "sin_dato" for m in miembros)
    m2 = [m["m2_construidos"] for m in miembros if m["m2_construidos"]]
    aptos = [m for m in miembros if m["apto_agregados"]]
    usd_m2 = [m["usd_m2"] for m in aptos]
    precios = [m["precio_usd"] for m in aptos]
    oficinas = sorted({m["id_oficina"] for m in miembros if m["id_oficina"]}, key=lambda o: (len(o), o))
    nombres_oficinas = sorted({m["nombre_oficina"] for m in miembros if m.get("nombre_oficina")})
    coordenadas = [(m["lat"], m["lon"]) for m in miembros if m["coordenada_util"] and m["lat"] is not None]
    lat = median(c[0] for c in coordenadas) if coordenadas else None
    lon = median(c[1] for c in coordenadas) if coordenadas else None
    ejemplo = sorted(miembros, key=lambda m: (m["estado"] != "activo", m["id_aviso"]))[0]
    return {
        "id_proyecto": grupo.id_proyecto,
        "nombre": nombre,
        "nombre_norm": grupo.nombre_norm,
        "origen": grupo.origen,
        "corredor": corredor,
        "etapa": etapa,
        "etapa_fuente": etapa_fuente,
        "etapa_url": etapa_url,
        "entrega_anio": entrega_anio,
        "entrega_mes": entrega_mes,
        "entrega_fuente": entrega_fuente,
        "entrega_url": entrega_url,
        "entrega_avisos": entrega_avisos,
        "pisos": pisos,
        "pisos_fuente": pisos_fuente,
        "unidades_totales": registro.unidades_totales.valor if registro and registro.unidades_totales else None,
        "registro_fecha": max(
            (d.fecha for d in (registro.etapa, registro.entrega, registro.pisos, registro.unidades_totales) if d),
            default=None,
        )
        if registro
        else None,
        "tipologias": " · ".join(
            f"{c}: {tipologias[c]}" for c in (*CATEGORIAS_DORMITORIOS, "sin_dato") if tipologias[c]
        ),
        "n_mono": tipologias["mono"],
        "n_1d": tipologias["1"],
        "n_2d": tipologias["2"],
        "n_3d": tipologias["3"],
        "n_4d_mas": tipologias["4+"],
        "n_dorm_sin_dato": tipologias["sin_dato"],
        "m2_min": min(m2) if m2 else None,
        "m2_max": max(m2) if m2 else None,
        "usd_m2_mediana": median(usd_m2) if usd_m2 else None,
        "usd_m2_min": min(usd_m2) if usd_m2 else None,
        "usd_m2_max": max(usd_m2) if usd_m2 else None,
        "precio_usd_min": min(precios) if precios else None,
        "precio_usd_max": max(precios) if precios else None,
        "n_precios": len(aptos),
        "unidades_anunciadas": len(miembros),
        "unidades_disponibles": sum(1 for m in miembros if m["en_ultima_completa"]),
        "unidades_activas": sum(1 for m in miembros if m["estado"] == "activo"),
        "primera_vez": min(m["primera_vez"] for m in miembros),
        "ultima_vez": max(m["ultima_vez"] for m in miembros),
        "oficinas": ", ".join(oficinas),
        "n_oficinas": len(oficinas),
        "nombres_oficinas": " · ".join(nombres_oficinas) or None,
        "nombre_repetido_lejos": grupo.nombre_repetido_lejos,
        "lat": lat,
        "lon": lon,
        "h3_9": h3.latlng_to_cell(lat, lon, 9) if lat is not None and lon is not None else None,
        "url_ejemplo": ejemplo["url"],
    }
