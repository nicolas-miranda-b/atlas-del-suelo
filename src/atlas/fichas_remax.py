"""Fichas de RE/MAX: el **título** (el listado no lo trae), la descripción y las amenidades marcadas.

Lo comprobado el 2026-12-05 y el 2026-12-06 (ver ``docs/metodo.md`` §24.6 y §24.8), con pedidos
espaciados y sin desafío:

* la ficha ``/propiedad/{slug}`` es una página de Inertia.js como el listado: el estado viene en el
  atributo ``data-page`` del HTML (componente ``Listings/Show``) y el aviso en ``props.listing``, con
  ``title``, ``description_website``, ``marketing_description``, ``features`` (amenidades marcadas) y
  ``project_id`` (nulo en lo visto). Pesa entre 65 y 85 KB;
* el aviso se busca por el código MLS del final del slug: con otras palabras delante y el mismo código,
  el sitio devolvió el mismo aviso. Un slug que no existe **no da 404**: el sitio redirige (302) a la
  página anterior de la sesión, o sea a **otro aviso**. Por eso cada ficha se acepta solo si
  ``props.listing.id`` es el aviso pedido; si no lo es y hubo una redirección, el aviso «ya no está»;
* la ficha trae, además, **muchos datos personales** del asesor (``agents``, ``props.agent``,
  ``props.presentation_agent``: nombre, teléfono, correo, WhatsApp, matrícula, foto) y las fotos;
* ``/propiedad/json/{key}`` (por el UUID) no trae ni el título ni la descripción: no se usa.

Lo que se guarda pasa por una **lista blanca**: de ``props.listing`` solo ``id`` (para comprobar que es
el aviso pedido), ``title``, ``description_website`` y ``marketing_description`` (sin teléfonos, correos
ni enlaces), el nombre del estado, ``project_id`` y las amenidades de :data:`AMENIDADES`. Nada del asesor
ni de la oficina, ninguna foto, ninguna fecha de contrato. Un campo de ``props.listing`` que no está en
:data:`CAMPOS_CONOCIDOS` se descarta y se cuenta (solo su nombre) en el resumen. Todo va a la capa
privada: ``fichas/portal=remax/fecha=AAAA-MM-DD/fichas.jsonl.zst`` en el repo del crudo.

Un 429, un 403 o un desafío detienen la corrida sin reintentar (como el listado de RE/MAX).
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Mapping
from datetime import date
from typing import Any

import httpx

from atlas import fichas, remax
from atlas.encabezados import sin_acentos
from atlas.errores import Bloqueada, ErrorFuente, FormaCambiada
from atlas.http import cabeceras_visibles

PORTAL = "remax"
#: 100 por día: los ~510 avisos en corredor pendientes el 5-dic se cubren en unos 6 días; después
#: alcanza de sobra para los nuevos y cambiados de cada día. Unos 7 a 9 minutos por corrida.
TOPE_DIARIO = 100
#: Igual que el listado de RE/MAX (``remax.PAUSA``): páginas de 65 a 85 KB.
PAUSA_MINIMA = remax.PAUSA
COMPONENTE = "Listings/Show"

_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*-\d+-\d+")
_ETIQUETA = re.compile(r"<[^>]{0,200}>")

#: Campos de ``props.listing`` vistos el 5 y el 6-dic. Los que no están en la lista blanca se descartan a
#: sabiendas (datos del asesor, fotos, contrato, ids internos, el aviso ya leído del listado). Cualquier
#: otro también se descarta, pero se cuenta: avisa que la ficha cambió de forma.
CAMPOS_CONOCIDOS = frozenset(
    {
        # Lista blanca.
        "id",
        "title",
        "description_website",
        "marketing_description",
        "status_listing",
        "project_id",
        "features",
        # Personales o del asesor: nunca.
        "MLSID",
        "agent_id",
        "agents",
        # Fotos y videos: nunca.
        "default_imagen",
        "multimedias",
        # Contrato y gestión interna del aviso: no hacen falta.
        "contract_end_date",
        "contract_type",
        "contract_type_id",
        "cancellation_date",
        "cancellation_reason_id",
        "financial_note",
        "is_draft",
        "is_external",
        "is_published",
        "reference",
        "property_registration_number",
        # Lo que ya trae el listado (precio, lugar, tipo, fechas) o no sirve.
        "all_features",
        "area",
        "area_id",
        "created_at",
        "date_of_listing",
        "date_of_listing_backup",
        "first_upload_date",
        "hidden_price",
        "key",
        "listing_information",
        "location",
        "location_information",
        "price_type_id",
        "prices",
        "quality_score",
        "rent_timeframe_id",
        "slug",
        "status_listing_id",
        "transaction_type",
        "transaction_type_id",
        "translations",
        "updated_at",
    }
)

#: Amenidades que se guardan si la ficha las marca: nombre del portal (sin tildes, en minúsculas) → clave.
#: Solo las del edificio o la unidad; no las de «ubicación» («Hospital cercano»), las de orientación ni los
#: servicios básicos (agua, luz, gas). «A estrenar» y «Edificio Nuevo» se guardan como marcas, pero no
#: fijan la etapa: el asesor las marca con criterios muy distintos.
AMENIDADES: Mapping[str, str] = {
    "a estrenar": "a_estrenar",
    "acceso silla de ruedas": "accesible",
    "amoblado": "amoblado",
    "ascensor": "ascensor",
    "balcon": "balcon",
    "balcon terraza": "balcon",
    "camara de seguridad": "camaras",
    "communal pool": "piscina_comun",
    "conserje disponible": "conserjeria",
    "cuarto de juegos": "sala_juegos",
    "edificio antiguo": "edificio_antiguo",
    "edificio nuevo": "edificio_nuevo",
    "electric vehicle charge station": "carga_vehiculos",
    "estacionamiento": "parqueo",
    "garage para dos vehiculos": "parqueo",
    "generador electrico": "generador",
    "generador electrico de emergencia": "generador",
    "gimnasio": "gimnasio",
    "gimnasio de deportes": "gimnasio",
    "hall de entrada": "hall",
    "jacuzzi": "jacuzzi",
    "jardin": "jardin",
    "lavanderia (en depto.)": "lavanderia",
    "lavanderia (en edificio)": "lavanderia_edificio",
    "paneles solares": "paneles_solares",
    "parqueo": "parqueo",
    "parqueo subterraneo": "parqueo_subterraneo",
    "piscina": "piscina",
    "sauna": "sauna",
    "seguridad - vigilancia": "vigilancia",
    "servicio de conserjeria": "conserjeria",
    "terraza": "terraza",
}


def url_ficha(url_aviso: str) -> str:
    """La dirección de la ficha: la del aviso (``https://remax.bo/propiedad/{slug}``), sin consulta."""
    base = url_aviso.split("?", 1)[0]
    prefijo = f"{remax.BASE}/propiedad/"
    if not base.startswith(prefijo) or not _SLUG.fullmatch(base.removeprefix(prefijo)):
        raise ValueError(f"{url_aviso}: no es una ficha de RE/MAX")
    return base


# ---- Saneado ------------------------------------------------------------------------- #


def _texto_plano(valor: Any) -> str | None:
    """Sin etiquetas HTML ni entidades (lo visto es texto plano; por si acaso)."""
    if not isinstance(valor, str):
        return None
    return html.unescape(_ETIQUETA.sub(" ", valor))


def _clave(valor: Any) -> str | None:
    if not isinstance(valor, str):
        return None
    return re.sub(r"[^a-z0-9]+", "_", sin_acentos(valor)).strip("_")[:40] or None


def _id_proyecto(valor: Any) -> str | None:
    if isinstance(valor, int) and not isinstance(valor, bool):
        valor = str(valor)
    if isinstance(valor, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", valor.strip()):
        return valor.strip()
    return None


def _nombre_amenidad(valor: Any) -> str | None:
    if not isinstance(valor, Mapping) or not isinstance(valor.get("name"), str):
        return None
    return " ".join(sin_acentos(valor["name"]).split())


def amenidades(features: Any) -> list[str]:
    """Las amenidades marcadas que están en :data:`AMENIDADES`, ordenadas y sin repetir."""
    if not isinstance(features, list):
        return []
    nombres = (_nombre_amenidad(f) for f in features)
    return sorted({AMENIDADES[n] for n in nombres if n is not None and n in AMENIDADES})


def descripcion(listing: Mapping[str, Any]) -> str | None:
    """La descripción del sitio y la de marketing (si es otra), saneadas como en C21."""
    partes: list[str] = []
    for campo in ("description_website", "marketing_description"):
        texto = _texto_plano(listing.get(campo))
        if texto and texto.strip() and texto.strip() not in partes:
            partes.append(texto.strip())
    return fichas.descripcion_saneada("\n".join(partes)) if partes else None


def sanear_ficha(
    listing: Mapping[str, Any], id_aviso: str, fecha: date, nuevos: Counter[str] | None = None
) -> fichas.Ficha:
    """De ``props.listing``, solo la lista blanca. Lanza :class:`FormaCambiada` si es otro aviso."""
    if str(listing.get("id")) != id_aviso:
        raise FormaCambiada(f"la ficha pedida para {id_aviso} trae otro aviso")
    if nuevos is not None:
        for campo in listing:
            if campo not in CAMPOS_CONOCIDOS:
                nuevos[f"listing.{campo}"] += 1
    estado = listing.get("status_listing")
    return fichas.Ficha(
        id_aviso=id_aviso,
        fecha=fecha,
        estado_portal=_clave(estado.get("name")) if isinstance(estado, Mapping) else None,
        titulo=fichas.titulo_saneado(_texto_plano(listing.get("title"))),
        descripcion=descripcion(listing),
        id_desarrollo=_id_proyecto(listing.get("project_id")),
        amenidades=amenidades(listing.get("features")),
    )


def interpretar(
    respuesta: httpx.Response, id_aviso: str, fecha: date, nuevos: Counter[str] | None = None
) -> fichas.Ficha | None:
    """La ficha, o ``None`` si el aviso ya no está (404, o una redirección a otra página).

    Un 429 detiene la corrida como un bloqueo: el portal pidió bajar el ritmo y no se insiste.
    """
    if respuesta.status_code in (404, 410):
        return None
    if respuesta.status_code == 429:
        raise Bloqueada(
            f"{respuesta.url.host} respondió 429 (demasiados pedidos); no se insiste",
            estado_http=429,
            cabeceras=cabeceras_visibles(respuesta),
        )
    if respuesta.status_code != 200:
        raise ErrorFuente(f"ficha {id_aviso}: HTTP {respuesta.status_code}")
    if "html" not in respuesta.headers.get("content-type", "").lower():
        raise FormaCambiada(f"ficha {id_aviso}: la respuesta no es HTML")
    redirigida = bool(respuesta.history)
    try:
        objeto = remax.leer_data_page(respuesta.text)
    except FormaCambiada:
        if redirigida:
            return None
        raise
    props = objeto.get("props")
    listing = props.get("listing") if isinstance(props, Mapping) else None
    if objeto.get("component") != COMPONENTE or not isinstance(listing, Mapping):
        if redirigida:
            return None
        raise FormaCambiada(f"ficha {id_aviso}: la página no es una ficha ({COMPONENTE})")
    if str(listing.get("id")) != id_aviso and redirigida:
        # El sitio redirige un slug que no existe a la página anterior: otro aviso. Este ya no está.
        return None
    return sanear_ficha(listing, id_aviso, fecha, nuevos)


REMAX = fichas.PortalFichas(
    id=PORTAL,
    nombre="RE/MAX",
    tope=TOPE_DIARIO,
    pausa_minima=PAUSA_MINIMA,
    url_ficha=url_ficha,
    interpretar=interpretar,
)
