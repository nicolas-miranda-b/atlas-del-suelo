"""Corredores: polígonos con nombre (``config/corredores.geojson``) y asignación de avisos.

Un aviso va al corredor cuyo polígono contiene su coordenada (``corredor_por = "poligono"``). Si la
coordenada no sirve (falta, baja precisión o es sospechosa: un centroide compartido por varias
oficinas), se usa como respaldo la etiqueta de zona del portal (``corredor_por = "etiqueta"``). Una
coordenada buena fuera de todo polígono no tiene corredor: los polígonos mandan.

Los polígonos de esta etapa son **borradores**: :func:`borrador` los deriva de las coordenadas no
sospechosas de los avisos que el portal rotula con la zona. Método: cada celda H3 (resolución 8, unos
0,7 km²) va a la zona con más avisos en ella (entre todas las zonas del departamento, para no darle a
un corredor una celda que es de otra zona); se toman las celdas de la zona con al menos
``min_avisos``, se rellenan los huecos rodeados, se quedan los grupos conexos que pesan y se toma el
contorno exterior de su unión. Así dos corredores vecinos nunca se superponen, no hace falta una
biblioteca de geometría y ningún vértice es la coordenada de un aviso: son vértices de hexágonos,
redondeados a 4 decimales. Los revisa (o los redibuja) una persona.

Un corredor puede juntar varias etiquetas (las de C21 y las de RE/MAX que hablan del mismo lugar): para
la mayoría de cada celda cuentan como una sola zona. Los corredores que ya están en el archivo no se
rehacen: sus celdas quedan reservadas y un borrador nuevo nunca se les superpone
(``docs/metodo.md`` §26). Los corredores son de varias ciudades: el departamento y la ciudad van en sus
propiedades, y la etiqueta solo vale dentro de su departamento.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import h3

RUTA_POR_OMISION = Path("config/corredores.geojson")
RESOLUCION_BORRADOR = 8

Punto = tuple[float, float]  # (lat, lon)
Anillo = list[Punto]


@dataclass(frozen=True)
class Corredor:
    """Un corredor: polígonos (anillo exterior y huecos) y las etiquetas del portal que lo respaldan."""

    id: str
    nombre: str
    estado: str
    departamento: str | None
    etiquetas: tuple[str, ...]
    poligonos: tuple[tuple[Anillo, tuple[Anillo, ...]], ...]
    #: La ciudad (o el área urbana: el Urubó es de Porongo pero va con Santa Cruz de la Sierra). Nula en
    #: los corredores anteriores al 5-dic-2026, que no la llevan.
    ciudad: str | None = None

    def contiene(self, lat: float, lon: float) -> bool:
        """Punto en polígono (par-impar), con huecos."""
        for exterior, huecos in self.poligonos:
            if _en_anillo(lat, lon, exterior) and not any(_en_anillo(lat, lon, h) for h in huecos):
                return True
        return False


def _en_anillo(lat: float, lon: float, anillo: Anillo) -> bool:
    dentro = False
    n = len(anillo)
    for i in range(n):
        (lat1, lon1), (lat2, lon2) = anillo[i], anillo[(i + 1) % n]
        if (lat1 > lat) != (lat2 > lat):
            cruce = lon1 + (lat - lat1) * (lon2 - lon1) / (lat2 - lat1)
            if lon < cruce:
                dentro = not dentro
    return dentro


def _anillo_geojson(coordenadas: Sequence[Sequence[float]]) -> Anillo:
    """GeoJSON es (lon, lat); aquí se trabaja en (lat, lon)."""
    return [(float(c[1]), float(c[0])) for c in coordenadas]


def de_geojson(coleccion: Mapping[str, Any]) -> list[Corredor]:
    """Corredores de una FeatureCollection (Polygon o MultiPolygon)."""
    corredores = []
    for feature in coleccion.get("features", []):
        geometria, props = feature["geometry"], feature.get("properties") or {}
        if geometria["type"] == "Polygon":
            partes = [geometria["coordinates"]]
        elif geometria["type"] == "MultiPolygon":
            partes = geometria["coordinates"]
        else:
            raise ValueError(f"geometría no admitida en un corredor: {geometria['type']}")
        poligonos = tuple((_anillo_geojson(parte[0]), tuple(_anillo_geojson(h) for h in parte[1:])) for parte in partes)
        corredores.append(
            Corredor(
                id=str(props["id"]),
                nombre=str(props["nombre"]),
                estado=str(props.get("estado", "borrador")),
                departamento=props.get("departamento"),
                etiquetas=tuple(props.get("etiquetas", [])),
                poligonos=poligonos,
                ciudad=props.get("ciudad"),
            )
        )
    ids = [c.id for c in corredores]
    if len(set(ids)) != len(ids):
        raise ValueError("hay corredores con el mismo id")
    return corredores


def cargar(ruta: Path = RUTA_POR_OMISION) -> list[Corredor]:
    """Lee los corredores; un archivo que no existe es una lista vacía."""
    if not ruta.is_file():
        return []
    return de_geojson(json.loads(ruta.read_text(encoding="utf-8")))


def asignar(
    corredores: Sequence[Corredor],
    *,
    lat: float | None,
    lon: float | None,
    coordenada_util: bool,
    departamento: str | None,
    zona: str | None,
) -> tuple[str | None, str | None]:
    """``(id del corredor, "poligono" | "etiqueta")`` o ``(None, None)``."""
    if coordenada_util and lat is not None and lon is not None:
        for corredor in corredores:
            if corredor.contiene(lat, lon):
                return corredor.id, "poligono"
        return None, None
    if zona:
        for corredor in corredores:
            if zona in corredor.etiquetas and (corredor.departamento is None or corredor.departamento == departamento):
                return corredor.id, "etiqueta"
    return None, None


# ---- Borrador ------------------------------------------------------------------ #


@dataclass(frozen=True)
class DefinicionBorrador:
    """Un corredor a derivar: su id, nombre y las etiquetas de zona de los portales que lo forman.

    ``etiqueta`` es la principal; ``otras`` son las que, en el otro portal (o en el mismo, con otro
    nombre), hablan del mismo lugar. Todas cuentan juntas para la mayoría de cada celda.
    """

    id: str
    nombre: str
    departamento: str
    etiqueta: str
    otras: tuple[str, ...] = ()
    ciudad: str | None = None

    @property
    def etiquetas(self) -> tuple[str, ...]:
        return (self.etiqueta, *self.otras)


#: Los corredores de la primera demo y uno de control (zonas de la ciudad, no avisos).
CORREDORES_DEMO = (
    DefinicionBorrador("equipetrol", "Equipetrol", "Santa Cruz", "Equipetrol"),
    DefinicionBorrador("zona-norte", "Zona Norte", "Santa Cruz", "Norte"),
    DefinicionBorrador("urubo", "Urubó (control)", "Santa Cruz", "Urubo"),
)

#: Corredores propuestos el 5-dic-2026 (``docs/metodo.md`` §26): zonas con al menos
#: :data:`UMBRAL_PROPUESTA` departamentos en venta activos, contados una vez entre los dos portales.
#: Las etiquetas son las de los portales, tal cual (C21 en ``colonia`` o ``municipio``, RE/MAX en ``zone``).
CORREDORES_PROPUESTOS = (
    DefinicionBorrador(
        "zona-oeste",
        "Zona Oeste",
        "Santa Cruz",
        "Oeste",
        ("Las Palmas", "Roca y Coronado", "Urbari", "Pirai", "La Cuchilla"),
        "Santa Cruz de la Sierra",
    ),
    DefinicionBorrador(
        "la-paz-zona-sur",
        "Zona Sur (La Paz)",
        "La Paz",
        "Sur",
        (
            "Achumani",
            "Calacoto",
            "San Miguel",
            "Cota Cota",
            "Irpavi",
            "Irpavi 2",
            "Alto Irpavi",
            "Los Pinos",
            "Seguencoma",
            "Auquisamaña",
            "Alto Calacoto",
            "El Pedregal",
            "Zona Sur",
            "La Florida",
            "Bella Vista",
        ),
        "La Paz",
    ),
    DefinicionBorrador(
        "cochabamba-norte",
        "Zona Norte (Cochabamba)",
        "Cochabamba",
        "Norte",
        ("Cala Cala", "Queru Queru", "Queru Queru Alto", "Temporal", "Muyurina", "Tupuraya", "Aranjuez"),
        "Cochabamba",
    ),
    DefinicionBorrador(
        "cochabamba-sarco", "Sarco (Cochabamba)", "Cochabamba", "Sarco", ("Condebamba", "Mayorazgo"), "Cochabamba"
    ),
)

#: Todos los corredores que se saben derivar, en el orden del archivo.
DEFINICIONES = (*CORREDORES_DEMO, *CORREDORES_PROPUESTOS)

#: Departamentos en venta activos (sin repetidos entre portales) que hacen falta para proponer un corredor.
UMBRAL_PROPUESTA = 80


def _rellenar(celdas: set[str], ajenas: set[str], vueltas: int = 2) -> set[str]:
    """Agrega celdas vacías (no ajenas) con al menos 4 de sus 6 vecinas dentro."""
    resultado = set(celdas)
    for _ in range(vueltas):
        candidatas = {v for c in resultado for v in h3.grid_ring(c, 1)} - resultado - ajenas
        nuevas = {c for c in candidatas if sum(v in resultado for v in h3.grid_ring(c, 1)) >= 4}
        if not nuevas:
            break
        resultado |= nuevas
    return resultado


def _componentes(celdas: set[str]) -> list[set[str]]:
    pendientes, grupos = set(celdas), []
    while pendientes:
        inicio = min(pendientes)
        grupo, frontera = {inicio}, [inicio]
        while frontera:
            for vecina in h3.grid_ring(frontera.pop(), 1):
                if vecina in pendientes and vecina not in grupo:
                    grupo.add(vecina)
                    frontera.append(vecina)
        pendientes -= grupo
        grupos.append(grupo)
    return grupos


def _redondear(anillo: Iterable[Punto]) -> list[list[float]]:
    """Anillo GeoJSON (lon, lat) a 4 decimales, sin vértices repetidos seguidos y cerrado."""
    puntos: list[list[float]] = []
    for lat, lon in anillo:
        punto = [round(lon, 4), round(lat, 4)]
        if not puntos or puntos[-1] != punto:
            puntos.append(punto)
    if puntos and puntos[0] != puntos[-1]:
        puntos.append(puntos[0])
    return puntos


#: Qué tanto se achica una celda (hacia su centro) para ver si toca un corredor ya dibujado: así la celda
#: vecina de un corredor hecho de hexágonos (que comparte su borde) no cuenta como tocada.
_MARGEN_CELDA = 0.9


def _toca(celda: str, reservados: Sequence[Corredor]) -> bool:
    """¿La celda (achicada un 10 %) toca algún corredor reservado? Mira su centro, sus vértices y los
    puntos medios de sus lados, y si alguna punta del corredor cae dentro de la celda."""
    lat0, lon0 = h3.cell_to_latlng(celda)
    borde = [
        (lat0 + _MARGEN_CELDA * (lat - lat0), lon0 + _MARGEN_CELDA * (lon - lon0))
        for lat, lon in h3.cell_to_boundary(celda)
    ]
    medios = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(borde, [*borde[1:], borde[0]], strict=True)]
    muestras = [(lat0, lon0), *borde, *medios]
    for corredor in reservados:
        if any(corredor.contiene(lat, lon) for lat, lon in muestras):
            return True
        if any(_en_anillo(lat, lon, borde) for exterior, _ in corredor.poligonos for lat, lon in exterior):
            return True
    return False


def _texto_etiquetas(etiquetas: Sequence[str]) -> str:
    """«A», «A» o «B», «A», «B» o «C»."""
    citadas = [f"«{e}»" for e in etiquetas]
    return citadas[0] if len(citadas) == 1 else ", ".join(citadas[:-1]) + " o " + citadas[-1]


def borrador(
    puntos: Iterable[tuple[str, float, float]],
    definiciones: Sequence[DefinicionBorrador],
    *,
    fecha: str,
    resolucion: int = RESOLUCION_BORRADOR,
    min_avisos: int = 2,
    peso_minimo: float = 0.1,
    reservados: Sequence[Corredor] = (),
) -> dict[str, Any]:
    """FeatureCollection de polígonos borrador a partir de ``(etiqueta, lat, lon)`` no sospechosos.

    ``puntos`` deben ser todos los avisos del departamento (de todas las zonas), para que la mayoría
    de cada celda sea justa. Las etiquetas de una misma definición cuentan como una sola zona. Las
    celdas cuyo centro cae en un corredor de ``reservados`` (los que ya están dibujados) no son de
    nadie: el borrador nuevo las rodea y nunca se superpone a ellos.
    """
    # Cada etiqueta cuenta para su grupo: la principal de su definición, o ella misma si no es de ninguna.
    zona_de = {e: d.etiqueta for d in definiciones for e in d.etiquetas}
    por_celda: dict[str, Counter[str]] = {}
    for etiqueta, lat, lon in puntos:
        por_celda.setdefault(h3.latlng_to_cell(lat, lon, resolucion), Counter())[zona_de.get(etiqueta, etiqueta)] += 1
    memo: dict[str, bool] = {}

    def reservada(celda: str) -> bool:
        if celda not in memo:
            memo[celda] = bool(reservados) and _toca(celda, reservados)
        return memo[celda]

    reservadas = {c for c in por_celda if reservada(c)}

    def ganadora(conteo: Counter[str]) -> str:
        return sorted(conteo.items(), key=lambda par: (-par[1], par[0]))[0][0]

    duena = {celda: ganadora(conteo) for celda, conteo in por_celda.items()}
    features = []
    for definicion in definiciones:
        propias = {
            c
            for c, e in duena.items()
            if e == definicion.etiqueta and por_celda[c][e] >= min_avisos and c not in reservadas
        }
        if not propias:
            continue
        ajenas = {c for c, e in duena.items() if e != definicion.etiqueta} | reservadas
        # El relleno tampoco toma una celda reservada sin avisos.
        celdas = {c for c in _rellenar(propias, ajenas) if not reservada(c)}
        avisos = {c: por_celda.get(c, Counter())[definicion.etiqueta] for c in celdas}
        total = sum(avisos.values())
        grupos = [g for g in _componentes(celdas) if sum(avisos[c] for c in g) >= peso_minimo * total]
        poligonos: list[list[list[list[float]]]] = []
        for grupo in sorted(grupos, key=lambda g: (-sum(avisos[c] for c in g), min(g))):
            forma = h3.cells_to_h3shape(sorted(grupo))
            partes = forma.polys if hasattr(forma, "polys") else [forma]
            # Solo el contorno exterior: los huecos que quedan son calles o celdas sin avisos. Salvo el
            # hueco que encierra un corredor ya dibujado: ese queda, para no superponerse.
            for parte in partes:
                huecos = [
                    _redondear(hueco)
                    for hueco in parte.holes
                    if any(reservada(c) for c in h3.h3shape_to_cells(h3.LatLngPoly(hueco), resolucion))
                ]
                poligonos.append([_redondear(parte.outer), *huecos])
        propiedades: dict[str, Any] = {
            "id": definicion.id,
            "nombre": definicion.nombre,
            "estado": "borrador",
            "fecha": fecha,
            "departamento": definicion.departamento,
        }
        if definicion.ciudad:
            propiedades["ciudad"] = definicion.ciudad
        if definicion.otras:
            zona = f"las zonas {_texto_etiquetas(definicion.etiquetas)} de los portales (contadas juntas) tienen"
        else:
            zona = f"la zona «{definicion.etiqueta}» del portal tiene"
        propiedades |= {
            "etiquetas": list(definicion.etiquetas),
            "metodo": (
                f"Celdas H3 de resolución {resolucion} donde {zona} "
                f"la mayoría de los avisos con coordenada no sospechosa (al menos {min_avisos}), "
                "huecos rodeados rellenados, grupos con al menos "
                f"{peso_minimo:.0%} de los avisos; contorno exterior redondeado a 4 decimales. "
                + ("Fuera de los corredores ya dibujados. " if reservados else "")
                + "Borrador: falta revisión a mano."
            ),
        }
        features.append(
            {
                "type": "Feature",
                "properties": propiedades,
                "geometry": {"type": "MultiPolygon", "coordinates": poligonos},
            }
        )
    return {"type": "FeatureCollection", "features": features}


def completar(
    anterior: Mapping[str, Any] | None,
    definiciones: Sequence[DefinicionBorrador],
    puntos: Callable[[str], Iterable[tuple[str, float, float]]],
    *,
    fecha: str,
    rehacer: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    """Agrega a ``anterior`` los borradores de ``definiciones`` que faltan; ``(colección, ids nuevos)``.

    Los corredores que ya están se conservan **tal cual** (un borrador revisado o redibujado a mano no
    se pisa) y sus celdas quedan reservadas: el nuevo no se les superpone. Con ``rehacer``, los de
    ``definiciones`` se vuelven a derivar y los demás (otro departamento, o dibujados a mano) se
    conservan. ``puntos(departamento)`` da los ``(etiqueta, lat, lon)`` no sospechosos del departamento.
    """
    a_rehacer = {d.id for d in definiciones} if rehacer else set()
    conservados = [f for f in (anterior or {}).get("features", []) if f["properties"]["id"] not in a_rehacer]
    presentes = {f["properties"]["id"] for f in conservados}
    reservados = de_geojson({"features": conservados})
    faltan = [d for d in definiciones if d.id not in presentes]
    nuevos: list[dict[str, Any]] = []
    for departamento in dict.fromkeys(d.departamento for d in faltan):
        vecinos = [r for r in reservados if r.departamento in (None, departamento)]
        coleccion = borrador(
            puntos(departamento),
            [d for d in faltan if d.departamento == departamento],
            fecha=fecha,
            reservados=vecinos,
        )
        nuevos.extend(coleccion["features"])
    orden = {d.id: i for i, d in enumerate(definiciones)}
    nuevos.sort(key=lambda f: orden[f["properties"]["id"]])
    return {"type": "FeatureCollection", "features": [*conservados, *nuevos]}, [f["properties"]["id"] for f in nuevos]


def escribir(ruta: Path, coleccion: Mapping[str, Any]) -> None:
    """GeoJSON con un corredor por línea (diffs legibles), UTF-8 y fin de línea LF."""
    features = ",\n".join(" " + json.dumps(f, ensure_ascii=False, separators=(",", ":")) for f in coleccion["features"])
    texto = '{"type":"FeatureCollection","features":[\n' + features + "\n]}\n"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto, encoding="utf-8", newline="\n")
