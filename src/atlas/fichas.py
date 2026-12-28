"""Fichas de C21: la descripción libre y algunos hechos que el listado no trae.

Lo comprobado el 2026-12-04 con 3 pedidos a fichas (más el ``robots.txt``), espaciados 2,5 s y sin
desafío (ver ``docs/metodo.md`` §19):

* la ficha ``/propiedad/{id}_{slug}`` que ve una persona se arma con JavaScript, pero la misma ruta
  con ``?json=true`` devuelve sus datos como JSON (``application/json``), como el listado. ``robots.txt``
  permite ``/propiedad/``; no se usan ``/ft/``, ``/ds/``, ``/pdf/`` ni ``/fichaTecnica``;
* el aviso se busca por el número: el slug no importa (un id viejo con otro slug devolvió su ficha);
* ``entity`` trae la descripción (``descripcion``), el año de construcción (``edad``), el piso de la
  unidad, los niveles construidos, los ascensores, un ``idDesarrollo`` (vacío en lo visto), el estado
  del aviso (``status``: ``enPromocion``, ``cancelada``...) y **muchos datos personales** del asesor y de
  la oficina (nombre, teléfono, correo, WhatsApp, foto). ``amenities`` trae las amenidades marcadas.

Lo que se guarda pasa por una **lista blanca** (:data:`CAMPOS_ENTIDAD`, :data:`AMENIDADES`): nada del
asesor, de la oficina ni las fotos. La descripción se guarda sin teléfonos, correos, enlaces ni usuarios
de redes, y sin el nombre del asesor ni su firma (:mod:`atlas.firmas`: el nombre que trae la respuesta se
usa en memoria para borrarlo y no se guarda). Va solo en la capa privada (el repo del crudo):
``fichas/portal=c21/fecha=AAAA-MM-DD/fichas.jsonl.zst``. ``atlas resanear-fichas`` pasa las mismas reglas
por lo ya guardado.

**Qué fichas se piden.** Solo de avisos de venta de departamento o casa en condominio, activos en el
último día capturado, dentro de un corredor de ``config/corredores.geojson``, y **nuevos o con cambio de
contenido** (sin ficha, o con una versión posterior a su última ficha). Primero los que no tienen ficha
y cuyo título no dice nombre ni etapa. Hay un **tope diario** (150 por omisión) que cuenta lo ya pedido
ese día, y al menos 3 s entre pedidos. Un desafío, un 403 o un ``robots.txt`` que prohíbe detienen todo.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq

from atlas import almacen, c21, corredores, encabezados
from atlas.errores import Bloqueada, ErrorFuente, FormaCambiada
from atlas.firmas import Persona, quitar_nombres
from atlas.http import ClienteEducado
from atlas.robots import VerificadorRobots
from atlas.saneado import sin_contactos

PORTAL = "c21"
TOPE_DIARIO = 150
PAUSA_MINIMA = 3.0
#: Errores seguidos (sin contar los 404) que detienen la corrida.
ERRORES_SEGUIDOS = 3
LARGO_MAXIMO = 4000
#: Igual que ``derivar.OFICINAS_CENTROIDE`` (aquí sin DuckDB: la captura diaria no lo instala).
OFICINAS_CENTROIDE = 3

#: Campos de ``entity`` que pasan, con el nombre con que se guardan. Todo lo demás se descarta.
CAMPOS_ENTIDAD: Mapping[str, str] = {
    "descripcion": "descripcion",
    "edad": "anio_construccion",
    "pisoEnQueSeEncuentra": "piso",
    "nivelesConstruidos": "pisos_edificio",
    "numeroElevadores": "ascensores",
    "estacionamientos": "estacionamientos",
    "idDesarrollo": "id_desarrollo",
    "status": "estado_portal",
}

#: Amenidades que se guardan si la ficha las marca (las claves de ``amenities``).
AMENIDADES = frozenset(
    {
        "alberca",
        "albercaPrivada",
        "areaSocial",
        "areaJuegosInfantiles",
        "accesoNivelDePiso",
        "ascensor",
        "balcon",
        "buenosAccesos",
        "casaClub",
        "churrasquera",
        "cocinaEquipada",
        "controlAccesos",
        "depositos",
        "gimnasio",
        "hornoBarbacoa",
        "iluminacionNatural",
        "jacuzzi",
        "jardin",
        "lavanderia",
        "noMascotas",
        "parqueVisitas",
        "recepcion",
        "salonEventos",
        "sauna",
        "servicioSeguridad",
        "terraza",
        "vigilancia",
        "vistaPanoramica",
    }
)

_ENLACE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def ruta_fichas(privado: Path, fecha: date, portal: str = PORTAL) -> Path:
    """Archivo de fichas de un día, en la capa privada."""
    return privado / "fichas" / f"portal={portal}" / f"fecha={fecha.isoformat()}" / "fichas.jsonl.zst"


def url_ficha(url_aviso: str) -> str:
    """La dirección del JSON de una ficha: la del aviso con ``?json=true``."""
    base = url_aviso.split("?", 1)[0]
    if not base.startswith(f"{c21.BASE}/propiedad/"):
        raise ValueError(f"{url_aviso}: no es una ficha de C21")
    return f"{base}?json=true"


# ---- Saneado de una ficha ----------------------------------------------------------- #


#: Claves de la respuesta con el nombre del asesor; las de la oficina o del inmueble no.
_CLAVE_PILA = re.compile(r"^(?:usname|(?:primer|segundo)?nombres?)$", re.IGNORECASE)
_CLAVE_APELLIDO = re.compile(r"^apellido", re.IGNORECASE)
_CLAVE_COMPLETO = re.compile(r"^(?:asesornombre|nombreasesor|nombrecompleto)$", re.IGNORECASE)


def asesor_de(cuerpo: Mapping[str, Any]) -> Persona:
    """El nombre del asesor que trae la respuesta, solo para borrarlo del texto: nunca se guarda ni se imprime."""
    pila: list[str] = []
    apellidos: list[str] = []
    completos: list[str] = []
    entidad = cuerpo.get("entity")
    for objeto, es_asesor in ((entidad, False), (cuerpo.get("asesor"), True)):
        if not isinstance(objeto, Mapping):
            continue
        for clave, valor in objeto.items():
            if not isinstance(valor, str):
                continue
            if _CLAVE_APELLIDO.match(clave):
                apellidos.append(valor)
            elif clave.lower() == "usname":
                pila.append(valor)
            elif _CLAVE_COMPLETO.match(clave) or (es_asesor and _CLAVE_PILA.match(clave)):
                completos.append(valor)
    return Persona.de_textos(pila, apellidos, completos)


def descripcion_saneada(texto: Any, asesor: Persona | None = None) -> str | None:
    """Descripción sin contactos, enlaces, el nombre del asesor ni firmas; sin renglones vacíos."""
    if not isinstance(texto, str):
        return None
    originales = [" ".join(linea.split()) for linea in texto.splitlines()]
    originales = [linea for linea in originales if linea]
    lineas = [sin_contactos(_ENLACE.sub(" ", linea)) for linea in originales]
    habia_contacto = [antes != ahora for antes, ahora in zip(originales, lineas, strict=True)]
    limpio = "\n".join(linea for linea in quitar_nombres(lineas, asesor, habia_contacto) if linea)
    return limpio[:LARGO_MAXIMO] or None


def _entero(valor: Any, minimo: int, maximo: int) -> int | None:
    if isinstance(valor, bool):
        return None
    if isinstance(valor, str) and valor.strip().isdigit():
        valor = int(valor.strip())
    if isinstance(valor, int) and minimo <= valor <= maximo:
        return valor
    return None


def _palabra(valor: Any) -> str | None:
    if isinstance(valor, int) and not isinstance(valor, bool):
        valor = str(valor)
    if isinstance(valor, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", valor.strip()):
        return valor.strip()
    return None


@dataclass
class Ficha:
    """Lo que se guarda de una ficha: solo la lista blanca."""

    id_aviso: str
    fecha: date
    estado_portal: str | None = None
    descripcion: str | None = None
    anio_construccion: int | None = None
    piso: int | None = None
    pisos_edificio: int | None = None
    ascensores: int | None = None
    estacionamientos: int | None = None
    id_desarrollo: str | None = None
    amenidades: list[str] = field(default_factory=list)
    #: Si la respuesta decía quién es el asesor (para contarlo; no se guarda).
    con_asesor: bool = field(default=True, compare=False)

    def a_dict(self) -> dict[str, Any]:
        return {
            "id_aviso": self.id_aviso,
            "fecha": self.fecha.isoformat(),
            "estado_portal": self.estado_portal,
            "descripcion": self.descripcion,
            "anio_construccion": self.anio_construccion,
            "piso": self.piso,
            "pisos_edificio": self.pisos_edificio,
            "ascensores": self.ascensores,
            "estacionamientos": self.estacionamientos,
            "id_desarrollo": self.id_desarrollo,
            "amenidades": self.amenidades,
        }

    @classmethod
    def de_dict(cls, datos: Mapping[str, Any]) -> Ficha:
        return cls(
            id_aviso=str(datos["id_aviso"]),
            fecha=date.fromisoformat(datos["fecha"]),
            estado_portal=datos.get("estado_portal"),
            descripcion=datos.get("descripcion"),
            anio_construccion=datos.get("anio_construccion"),
            piso=datos.get("piso"),
            pisos_edificio=datos.get("pisos_edificio"),
            ascensores=datos.get("ascensores"),
            estacionamientos=datos.get("estacionamientos"),
            id_desarrollo=datos.get("id_desarrollo"),
            amenidades=list(datos.get("amenidades") or []),
        )


def sanear_ficha(cuerpo: Mapping[str, Any], id_aviso: str, fecha: date) -> Ficha:
    """De la respuesta entera, solo la lista blanca. Lanza :class:`FormaCambiada` si no es una ficha."""
    entidad = cuerpo.get("entity")
    if not isinstance(entidad, Mapping) or "id" not in entidad:
        raise FormaCambiada("la ficha ya no trae entity con id")
    if str(entidad["id"]) != id_aviso:
        raise FormaCambiada(f"la ficha pedida para {id_aviso} trae otro aviso")
    amenidades = cuerpo.get("amenities")
    asesor = asesor_de(cuerpo)
    marcadas = sorted(a for a in amenidades if a in AMENIDADES) if isinstance(amenidades, Mapping) else []
    return Ficha(
        id_aviso=id_aviso,
        fecha=fecha,
        estado_portal=_palabra(entidad.get("status")),
        descripcion=descripcion_saneada(entidad.get("descripcion"), asesor),
        anio_construccion=_entero(entidad.get("edad"), 1900, 2045),
        piso=_entero(entidad.get("pisoEnQueSeEncuentra"), 0, 80),
        pisos_edificio=_entero(entidad.get("nivelesConstruidos"), 1, 80),
        ascensores=_entero(entidad.get("numeroElevadores"), 0, 30),
        estacionamientos=_entero(entidad.get("estacionamientos"), 0, 30),
        id_desarrollo=_palabra(entidad.get("idDesarrollo")),
        amenidades=marcadas,
        con_asesor=bool(asesor),
    )


def interpretar(respuesta: httpx.Response, id_aviso: str, fecha: date) -> Ficha | None:
    """La ficha, o ``None`` si el portal ya no la tiene (404)."""
    if respuesta.status_code == 404:
        return None
    if respuesta.status_code != 200:
        raise ErrorFuente(f"ficha {id_aviso}: HTTP {respuesta.status_code}")
    if "json" not in respuesta.headers.get("content-type", ""):
        raise FormaCambiada(f"ficha {id_aviso}: la respuesta no es JSON")
    try:
        cuerpo = respuesta.json()
    except ValueError as exc:
        raise FormaCambiada(f"ficha {id_aviso}: JSON ilegible") from exc
    if not isinstance(cuerpo, Mapping):
        raise FormaCambiada(f"ficha {id_aviso}: la respuesta no es un objeto")
    return sanear_ficha(cuerpo, id_aviso, fecha)


# ---- Lectura y escritura de la capa ------------------------------------------------- #


def leer_dia(ruta: Path) -> list[Ficha]:
    """Fichas de un archivo ``fichas.jsonl.zst`` (vacío si no existe)."""
    if not ruta.exists():
        return []
    return [Ficha.de_dict(fila) for fila in almacen.leer_avisos(ruta)]


def escribir_dia(ruta: Path, fichas: Iterable[Ficha]) -> None:
    """Escribe las fichas de un día ordenadas por id (las mismas fichas, los mismos bytes)."""
    ordenadas = sorted(fichas, key=lambda f: (len(f.id_aviso), f.id_aviso))
    almacen.escribir_atomico(ruta, almacen.codificar_avisos(f.a_dict() for f in ordenadas))


def ultimas_fichas(privado: Path, portal: str = PORTAL) -> dict[str, Ficha]:
    """La ficha más reciente de cada aviso."""
    ultimas: dict[str, Ficha] = {}
    for ruta in sorted((privado / "fichas" / f"portal={portal}").glob("fecha=*/fichas.jsonl.zst")):
        for ficha in leer_dia(ruta):
            ultimas[ficha.id_aviso] = ficha
    return ultimas


@dataclass
class ResumenResaneado:
    """Conteos de :func:`resanear` (lo único que se imprime)."""

    archivos: int = 0
    fichas: int = 0
    cambiadas: int = 0
    avisos: set[str] = field(default_factory=set)
    archivos_cambiados: int = 0
    escrito: bool = False


def resanear(privado: Path, *, escribir: bool = False, portal: str = PORTAL) -> ResumenResaneado:
    """Vuelve a sanear las descripciones ya guardadas con las reglas de hoy.

    Sin ``escribir`` solo cuenta. El nombre del asesor no está en lo guardado: aquí solo se quitan las
    firmas por su forma. Reescribe los archivos del clon, no la historia de git.
    """
    resumen = ResumenResaneado(escrito=escribir)
    for ruta in sorted((privado / "fichas" / f"portal={portal}").glob("fecha=*/fichas.jsonl.zst")):
        nuevas, cambiadas = [], 0
        for ficha in leer_dia(ruta):
            limpia = replace(ficha, descripcion=descripcion_saneada(ficha.descripcion))
            if limpia != ficha:
                cambiadas += 1
                resumen.avisos.add(ficha.id_aviso)
            nuevas.append(limpia)
        resumen.archivos += 1
        resumen.fichas += len(nuevas)
        resumen.cambiadas += cambiadas
        resumen.archivos_cambiados += bool(cambiadas)
        if escribir and cambiadas:
            escribir_dia(ruta, nuevas)
    return resumen


def resumen_resaneado(resumen: ResumenResaneado) -> str:
    """Resumen de :func:`resanear` para la consola: solo conteos."""
    hecho = "reescritos" if resumen.escrito else "por reescribir (falta --escribir)"
    return (
        "### Fichas guardadas, saneadas de nuevo\n\n"
        f"- Fichas: {resumen.fichas} en {resumen.archivos} archivos\n"
        f"- Con algo para quitar: {resumen.cambiadas} fichas de {len(resumen.avisos)} avisos\n"
        f"- Archivos {hecho}: {resumen.archivos_cambiados}\n"
    )


# ---- Qué fichas pedir ------------------------------------------------------------------ #


@dataclass(frozen=True)
class Pendiente:
    """Un aviso cuya ficha hay que pedir."""

    id_aviso: str
    url: str
    corredor: str
    fecha_version: date
    tenia_ficha: bool
    titulo_resuelto: bool

    @property
    def prioridad(self) -> tuple[bool, bool, int, int, str]:
        """Primero sin ficha, después los de título pobre, los cambios más recientes y por id."""
        numero = int(self.id_aviso) if self.id_aviso.isdigit() else 0
        return (self.tenia_ficha, self.titulo_resuelto, -self.fecha_version.toordinal(), numero, self.id_aviso)


def _leer_capa(base: Path, capa: str, columnas: Sequence[str], portal: str) -> list[dict[str, Any]]:
    filas: list[dict[str, Any]] = []
    for ruta in sorted((base / capa / f"portal={portal}").glob("fecha=*/parte.parquet")):
        filas.extend(pq.read_table(ruta, columns=list(columnas)).to_pylist())
    return filas


def coordenadas_utiles(avisos: Iterable[tuple[str, Mapping[str, Any], Mapping[str, Any]]]) -> set[str]:
    """Ids cuya coordenada sirve, con la misma regla que ``derivar._coordenadas``.

    Una coordenada con ``calidad_geo = ok`` deja de servir si en el mismo punto (5 decimales) publican
    3 o más oficinas o avisos de 2 o más zonas: es un centroide, no un edificio.
    """
    puntos: dict[str, tuple[float, float]] = {}
    oficinas: dict[tuple[float, float], set[str]] = {}
    zonas: dict[tuple[float, float], set[str]] = {}
    for id_aviso, version, privada in avisos:
        if version["calidad_geo"] != "ok" or privada.get("lat") is None or privada.get("lon") is None:
            continue
        punto = (round(privada["lat"], 5), round(privada["lon"], 5))
        puntos[id_aviso] = punto
        oficinas.setdefault(punto, set()).add(version.get("id_oficina") or "?")
        zonas.setdefault(punto, set()).add(f"{version['departamento']}|{version['zona']}")
    return {
        id_aviso
        for id_aviso, punto in puntos.items()
        if len(oficinas[punto]) < OFICINAS_CENTROIDE and len(zonas[punto]) < 2
    }


def pendientes(
    datos: Path,
    privado: Path,
    lista_corredores: Sequence[corredores.Corredor],
    portal: str = PORTAL,
) -> list[Pendiente]:
    """Avisos que necesitan ficha, en orden de prioridad."""
    dias = sorted((datos / "avistamientos" / f"portal={portal}").glob("fecha=*/parte.parquet"))
    if not dias:
        return []
    activos = {str(i) for i in pq.read_table(dias[-1], columns=["id_aviso"]).column("id_aviso").to_pylist()}
    columnas = [
        "fecha",
        "id_aviso",
        "operacion",
        "tipo",
        "tipo_portal",
        "departamento",
        "zona",
        "calidad_geo",
        "id_oficina",
        "url",
    ]
    ultimas: dict[str, dict[str, Any]] = {}
    for fila in _leer_capa(datos, "versiones", columnas, portal):
        actual = ultimas.get(fila["id_aviso"])
        if actual is None or fila["fecha"] >= actual["fecha"]:
            ultimas[fila["id_aviso"]] = fila
    privadas: dict[tuple[str, date], dict[str, Any]] = {
        (f["id_aviso"], f["fecha"]): f
        for f in _leer_capa(privado, "versiones_privadas", ["fecha", "id_aviso", "lat", "lon", "encabezado"], portal)
    }
    fichas = ultimas_fichas(privado, portal)
    utiles = coordenadas_utiles(
        (id_aviso, v, privadas.get((id_aviso, v["fecha"]), {})) for id_aviso, v in ultimas.items()
    )
    salida: list[Pendiente] = []
    for id_aviso, version in ultimas.items():
        candidato = version["operacion"] == "venta" and (
            version["tipo"] == "departamento" or version["tipo_portal"] == "casa_en_condominio"
        )
        if not candidato or id_aviso not in activos or not version["url"]:
            continue
        ficha = fichas.get(id_aviso)
        if ficha is not None and ficha.fecha >= version["fecha"]:
            continue
        privada = privadas.get((id_aviso, version["fecha"]), {})
        # Como en las derivadas: por el polígono si la coordenada sirve; si no, por la etiqueta del portal.
        corredor, _ = corredores.asignar(
            lista_corredores,
            lat=privada.get("lat"),
            lon=privada.get("lon"),
            coordenada_util=id_aviso in utiles,
            departamento=version["departamento"],
            zona=version["zona"],
        )
        if corredor is None:
            continue
        titulo = encabezados.leer(privada.get("encabezado"))
        salida.append(
            Pendiente(
                id_aviso=id_aviso,
                url=version["url"],
                corredor=corredor,
                fecha_version=version["fecha"],
                tenia_ficha=ficha is not None,
                titulo_resuelto=titulo.nombre is not None and titulo.etapa is not None,
            )
        )
    return sorted(salida, key=lambda p: p.prioridad)


# ---- Corrida ------------------------------------------------------------------------- #


@dataclass
class ResumenFichas:
    """Conteos de una corrida de ``atlas fichas`` (lo único que se imprime)."""

    fecha: date
    pendientes: int = 0
    por_corredor: Counter[str] = field(default_factory=Counter)
    tope: int = 0
    ya_hoy: int = 0
    pedidas: int = 0
    guardadas: int = 0
    con_descripcion: int = 0
    #: Respuestas donde no se encontró el nombre del asesor: si crece, C21 cambió los campos.
    sin_asesor: int = 0
    no_encontradas: int = 0
    errores: int = 0
    pedidos_http: int = 0
    estado: str = "ok"
    motivo: str | None = None
    restantes: int = 0


def correr(
    datos: Path,
    privado: Path,
    cliente: ClienteEducado,
    lista_corredores: Sequence[corredores.Corredor],
    *,
    fecha: date,
    tope: int = TOPE_DIARIO,
) -> ResumenFichas:
    """Pide las fichas pendientes hasta el tope del día y las guarda en ``privado``.

    Lo leído se guarda aunque la corrida se corte (bloqueo, cambio de forma o errores seguidos).
    """
    resumen = ResumenFichas(fecha=fecha, tope=tope)
    ruta = ruta_fichas(privado, fecha)
    del_dia = {f.id_aviso: f for f in leer_dia(ruta)}
    resumen.ya_hoy = len(del_dia)
    lista = [p for p in pendientes(datos, privado, lista_corredores) if p.id_aviso not in del_dia]
    resumen.pendientes = len(lista)
    resumen.por_corredor = Counter(p.corredor for p in lista)
    cupo = max(0, tope - resumen.ya_hoy)
    robots = VerificadorRobots(cliente)
    seguidos = 0
    try:
        for pendiente in lista[:cupo]:
            url = url_ficha(pendiente.url)
            robots.exigir(url)
            resumen.pedidas += 1
            try:
                ficha = interpretar(cliente.get(url), pendiente.id_aviso, fecha)
            except FormaCambiada:
                raise
            except Bloqueada:
                raise
            except ErrorFuente:
                resumen.errores += 1
                seguidos += 1
                if seguidos >= ERRORES_SEGUIDOS:
                    raise
                continue
            seguidos = 0
            if ficha is None:
                resumen.no_encontradas += 1
                continue
            del_dia[ficha.id_aviso] = ficha
            resumen.guardadas += 1
            resumen.con_descripcion += ficha.descripcion is not None
            resumen.sin_asesor += not ficha.con_asesor
    except Bloqueada as exc:
        resumen.estado, resumen.motivo = "bloqueada", exc.motivo
    except ErrorFuente as exc:
        resumen.estado, resumen.motivo = "error", f"{type(exc).__name__}: {exc}"
    finally:
        resumen.pedidos_http = cliente.pedidos
        resumen.restantes = resumen.pendientes - resumen.guardadas - resumen.no_encontradas
        if resumen.guardadas:
            escribir_dia(ruta, del_dia.values())
    return resumen


def resumen_markdown(resumen: ResumenFichas) -> str:
    """Resumen para la consola o un job: solo conteos, nunca textos."""
    por_corredor = ", ".join(f"{k}: {v}" for k, v in sorted(resumen.por_corredor.items())) or "ninguna"
    lineas = [
        f"### Fichas de C21 ({resumen.fecha.isoformat()})",
        "",
        f"- Pendientes (nuevas o con cambio, en un corredor): {resumen.pendientes} ({por_corredor})",
        f"- Tope del día: {resumen.tope}; ya leídas hoy antes de esta corrida: {resumen.ya_hoy}",
        f"- Pedidas: {resumen.pedidas}; guardadas: {resumen.guardadas} ({resumen.con_descripcion} con descripción); "
        f"ya no están: {resumen.no_encontradas}; errores: {resumen.errores}; pedidos HTTP: {resumen.pedidos_http}",
        f"- Respuestas sin el nombre del asesor (solo se quitó la firma por su forma): {resumen.sin_asesor}",
        f"- Quedan para otro día: {resumen.restantes}",
        f"- Estado: {resumen.estado}" + (f" ({resumen.motivo})" if resumen.motivo else ""),
    ]
    return "\n".join(lineas) + "\n"


CODIGO_SALIDA = {"ok": 0, "error": 1, "bloqueada": 2}
