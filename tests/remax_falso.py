"""Un RE/MAX sintético para las pruebas.

Imita la forma observada del listado (2026-12-05): Laravel con Inertia.js, el estado de la página en el
atributo ``data-page`` (HTML escapado), el paginador de Laravel en ``props.listingsData`` (20 por página),
la respuesta JSON a un pedido con ``X-Inertia`` (con recarga parcial si se pide), 409 con
``X-Inertia-Location`` si la versión no coincide y 200 con ``data`` vacío fuera de rango. Con
``order[0]=4`` ordena por fecha de alta ascendente (y el id para desempatar); sin orden, por
``quality_score`` descendente. Como el sitio, el total y las páginas cuentan filas: un aviso copresentado
sale en dos filas seguidas. **Todo es inventado**: ids, precios, coordenadas, calles, zonas, oficinas
y «asesores» (estos con valores que no existen, para comprobar que nunca pasan el saneado). Ninguna
respuesta real se guarda en el repositorio.
"""

from __future__ import annotations

import html
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx

VERSION = "version-inventada-1"
NOMBRES_OPERACION = {"venta": (1, "Venta"), "alquiler": (2, "Alquiler"), "anticretico": (3, "Anticrético")}

#: Valores personales inventados. Las pruebas comprueban que ninguno sobrevive al saneado.
PERSONALES: dict[str, str] = {
    "nombre": "Persona Inventada Ficticia",
    "telefono": "70000002",
    "correo": "persona.inventada@ejemplo.invalid",
    "licencia": "LIC-INVENTADA-1",
    "foto": "https://ejemplo.invalid/asesor-inventado.jpg",
    "foto_inmueble": "https://ejemplo.invalid/foto-inventada.jpg",
    "clave_presentacion": "clave-inventada-xyz",
}

#: Código interno del asesor inventado. Va en el MLS (que nunca se guarda) y al final del slug, que sí se
#: guarda porque es el enlace público a la ficha (decisión del 5-dic-2026): fuera del slug no debe aparecer.
CODIGO_ASESOR = "999000123"

ROBOTS_SINTETICO = "# robots.txt inventado con la forma del de RE/MAX\nUser-agent: *\nAllow: /\n\nSitemap: https://remax.bo/sitemap.xml\n"
ROBOTS_PROHIBE_TODO = "User-agent: *\nDisallow: /\n"


def _asesor() -> dict[str, Any]:
    return {
        "id": 9001,
        "agent_internal_id": CODIGO_ASESOR,
        "user_id": 9001,
        "office_id": 999000,
        "image_name": "asesor-inventado.jpg",
        "image_url": PERSONALES["foto"],
        "license_number": PERSONALES["licencia"],
        "user": {
            "id": 9001,
            "name_to_show": PERSONALES["nombre"],
            "phone_number": PERSONALES["telefono"],
            "email": PERSONALES["correo"],
            "whatsapp_enabled": 1,
        },
        "office": {"id": 7, "office_id": 999000, "name": "Oficina Inventada", "image_url": None},
    }


def aviso(
    i: int,
    *,
    operacion: str = "venta",
    tipo: str = "Departamento",
    dormitorios: int = 2,
    m2: float = 85.5,
    precio: float | None = None,
    alta: date = date(2026, 1, 1),
    estado: str = "Activa",
    zona: str = "Zona Inventada",
) -> dict[str, Any]:
    """Un aviso inventado con todos los campos que trae el listado real."""
    monto = precio if precio is not None else 50_000 + 137 * i
    id_operacion, nombre_operacion = NOMBRES_OPERACION[operacion]
    asesor = _asesor()
    return {
        "id": 500_000 + i,
        "MLSID": f"{CODIGO_ASESOR}-{i}",
        "key": f"00000000-0000-4000-8000-{i:012d}",
        "slug": f"{operacion}-departamento-ciudad-inventada-zona-inventada-{CODIGO_ASESOR}-{i}",
        "date_of_listing": alta.isoformat(),
        "hidden_price": False,
        "price_type_id": None,
        "quality_score": 99 - (i % 40),
        "presentation_type": 1,
        "presentation_key": PERSONALES["clave_presentacion"],
        "agent_id": 9001,
        "presentation_agent_id": 9001,
        "area_id": 2,
        "area": {"id": 2, "name": "Residencial"},
        "status_listing_id": 2,
        "status_listing": {"id": 2, "name": estado},
        "transaction_type_id": id_operacion,
        "transaction_type": {"id": id_operacion, "name": nombre_operacion},
        "listing_information": {
            "id": 500_000 + i,
            "listing_id": 500_000 + i,
            "number_bedrooms": dormitorios,
            "number_bathrooms": 2,
            "total_number_rooms": 0,
            "construction_area_m": m2,
            "land_m2": 0,
            "subtype_property_id": 131,
            "subtype_property": {"id": 131, "name": tipo},
        },
        "location": {
            "id": 500_000 + i,
            "listing_id": 500_000 + i,
            "latitude": f"{-10.0 - i * 1e-4:.8f}",
            "longitude": f"{-60.0 - i * 1e-4:.8f}",
            "first_address": f"Calle Inventada {i}",
            "second_address": None,
            "zone_id": 1,
            "zone": {"id": 1, "name": zona},
            "city_id": 1,
            "city": {
                "id": 1,
                "name": "Ciudad Inventada",
                "province_id": 1,
                "province": {
                    "id": 1,
                    "name": "Provincia Inventada",
                    "state_id": 3,
                    "state": {"id": 3, "name": "Santa Cruz"},
                },
            },
        },
        "price": {
            "id": 700_000 + i,
            "listing_id": 500_000 + i,
            "amount": monto,
            "currency_id": 2,
            "price_in_dollars": monto,
            "exchange_rate_amount": 12.5,
            "exchange_rate_id": 1,
            "exchange_rate": {"id": 1, "amount": 12.5, "date": "2026-11-30 00:01:00", "user_id": None},
            "created_at": "2026-01-01T10:00:00.000000Z",
            "updated_at": "2026-11-30T10:00:00.000000Z",
        },
        "agent": {k: v for k, v in asesor.items() if k not in ("agent_internal_id", "license_number")},
        "presentation_agent": asesor,
        "default_imagen": {"id": 1, "listing_id": 500_000 + i, "url": PERSONALES["foto_inmueble"]},
        "multimedias": [{"id": k, "url": PERSONALES["foto_inmueble"], "description": None} for k in range(3)],
    }


def lote(desde: int, cantidad: int, *, operacion: str = "venta", **opciones: Any) -> list[dict[str, Any]]:
    """Varios avisos seguidos, con fechas de alta repartidas."""
    return [
        aviso(i, operacion=operacion, alta=date(2025, 1, 1) + timedelta(days=i // 7), **opciones)
        for i in range(desde, desde + cantidad)
    ]


@dataclass
class RemaxFalso:
    """Manejador para ``httpx.MockTransport`` que responde como el buscador de RE/MAX."""

    avisos: list[dict[str, Any]]
    robots: str | None = ROBOTS_SINTETICO
    version: str = VERSION
    #: Avisos que el portal declara de más por operación (para simular una corrida incompleta).
    declarar_de_mas: dict[str, int] = field(default_factory=dict)
    #: A partir de este pedido de listado (1 = el primero) responde con un desafío anti-bot.
    desafio_desde: int | None = None
    #: A partir de este pedido de listado responde con este estado HTTP (429, 500...).
    estado_desde: tuple[int, int] | None = None
    #: En este pedido de listado cambia la versión de los recursos (el siguiente con la vieja recibe 409).
    cambiar_version_en: int | None = None
    #: Transforma cada aviso antes de responder (para simular cambios de forma).
    alterar: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    #: Transforma el objeto de página entero.
    alterar_pagina: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    #: Ids de avisos que presenta un segundo asesor: salen en dos filas seguidas (otra presentación).
    copresentados: frozenset[int] = frozenset()
    #: Páginas ``(operación, página)`` donde el orden se corrió: la página empieza repitiendo la última fila
    #: de la anterior y su última fila no la ve nadie (un aviso cambió de lugar entre dos pedidos).
    deriva: frozenset[tuple[str, int]] = frozenset()
    #: El parámetro ``order[0]`` de cada pedido de listado (``None`` si no vino).
    ordenes: list[str | None] = field(default_factory=list)
    pedidos: list[str] = field(default_factory=list)
    #: Qué pedidos de listado vinieron con ``X-Inertia`` (y si pidieron recarga parcial).
    inertia: list[tuple[bool, bool]] = field(default_factory=list)

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        self.pedidos.append(str(pedido.url))
        ruta = pedido.url.path
        if ruta == "/robots.txt":
            if self.robots is None:
                return httpx.Response(503, text="no disponible")
            return httpx.Response(200, text=self.robots, headers={"content-type": "text/plain; charset=utf-8"})
        if not ruta.startswith("/search/"):
            return httpx.Response(404, text="no existe")
        n = self.pedidos_de_listado
        es_inertia = pedido.headers.get("x-inertia") == "true"
        parcial = pedido.headers.get("x-inertia-partial-data", "")
        self.inertia.append((es_inertia, bool(parcial)))
        if self.cambiar_version_en is not None and n >= self.cambiar_version_en:
            self.version = VERSION + "-nueva"
        if self.desafio_desde is not None and n >= self.desafio_desde:
            return httpx.Response(
                403,
                text="<html><head><title>Just a moment...</title></head><body>challenge-platform</body></html>",
                headers={"content-type": "text/html; charset=UTF-8", "cf-mitigated": "challenge"},
            )
        if self.estado_desde is not None and n >= self.estado_desde[0]:
            return httpx.Response(
                self.estado_desde[1], text="demasiados pedidos", headers={"content-type": "text/html"}
            )
        if es_inertia and pedido.headers.get("x-inertia-version") != self.version:
            return httpx.Response(409, headers={"x-inertia-location": str(pedido.url)})
        operacion = ruta.removeprefix("/search/").strip("/")
        if operacion not in NOMBRES_OPERACION:
            return httpx.Response(404, text="no existe")
        consulta = parse_qs(pedido.url.query.decode())
        pagina = int(consulta.get("page", ["1"])[0])
        orden = consulta.get("order[0]", [None])[0]
        self.ordenes.append(orden)
        objeto = self.objeto_pagina(operacion, pagina, orden)
        if self.alterar_pagina is not None:
            objeto = self.alterar_pagina(objeto)
        if es_inertia:
            if parcial and pedido.headers.get("x-inertia-partial-component") == objeto.get("component"):
                pedidas = set(parcial.split(","))
                objeto = {
                    **objeto,
                    "props": {k: v for k, v in objeto["props"].items() if k in pedidas or k == "errors"},
                }
            return httpx.Response(
                200,
                content=json.dumps(objeto).encode(),
                headers={"content-type": "application/json", "x-inertia": "true", "vary": "X-Inertia"},
            )
        cuerpo = (
            "<!DOCTYPE html><html><head><title>Inventado</title></head><body>"
            f'<div id="app" data-page="{html.escape(json.dumps(objeto), quote=True)}"></div></body></html>'
        )
        return httpx.Response(200, text=cuerpo, headers={"content-type": "text/html; charset=UTF-8"})

    def objeto_pagina(self, operacion: str, pagina: int, orden: str | None = "4") -> dict[str, Any]:
        """El objeto de página de Inertia del buscador para una operación y una página."""
        nombre = NOMBRES_OPERACION[operacion][1]
        elegidos = sorted(
            (a for a in self.avisos if a["transaction_type"]["name"] == nombre),
            key=(lambda a: (a["date_of_listing"], a["id"]))
            if orden == "4"
            else (lambda a: (-a["quality_score"], a["id"])),
        )
        filas: list[dict[str, Any]] = []
        for a in elegidos:
            filas.append(a)
            if a["id"] in self.copresentados:
                filas.append({**a, "presentation_type": 2, "presentation_agent_id": 9002, "presentation_key": "otra"})
        total = len(filas) + self.declarar_de_mas.get(operacion, 0)
        ultima = max(1, -(-total // 20))
        datos = filas[(pagina - 1) * 20 : pagina * 20]
        if (operacion, pagina) in self.deriva and pagina > 1 and datos:
            datos = [filas[(pagina - 1) * 20 - 1], *datos[:-1]]
        if self.alterar is not None:
            datos = [self.alterar(dict(a)) for a in datos]
        return {
            "component": "Busqueda/Index",
            "props": {
                "errors": {},
                "auth": {"user": None},
                "zones": [{"id": 1, "name": "Zona Inventada"}],
                "listingsData": {
                    "current_page": pagina,
                    "data": datos,
                    "from": (pagina - 1) * 20 + 1 if datos else None,
                    "last_page": ultima,
                    "per_page": 20,
                    "to": (pagina - 1) * 20 + len(datos) if datos else None,
                    "total": total,
                    "next_page_url": None,
                    "path": f"https://remax.bo/search/{operacion}",
                },
            },
            "url": f"/search/{operacion}?page={pagina}",
            "version": self.version,
        }

    @property
    def pedidos_de_listado(self) -> int:
        return sum("/search/" in p for p in self.pedidos)


# ---- Fichas (/propiedad/{slug}) ------------------------------------------------------------ #

#: Lo que la ficha trae de más (contrato) y nunca se guarda. Inventado.
FECHA_CONTRATO = "2031-07-19"


def slug_ficha(i: int) -> str:
    """Slug inventado con la forma real: palabras y, al final, el código MLS (código del asesor - n)."""
    return f"venta-departamento-ciudad-inventada-zona-inventada-{CODIGO_ASESOR}-{i}"


def url_ficha(i: int) -> str:
    return f"https://remax.bo/propiedad/{slug_ficha(i)}"


def ficha_listing(
    i: int,
    *,
    titulo: str | None = "Departamento en venta en Edificio Ficticio Uno",
    descripcion: str | None = "Departamento inventado.",
    marketing: str | None = None,
    caracteristicas: tuple[str, ...] = ("Piscina", "Ascensor", "Hospital cercano", "Agua potable"),
    estado: str = "Activa",
) -> dict[str, Any]:
    """``props.listing`` de una ficha, con todos los campos vistos el 5 y el 6-dic. Todo inventado."""
    base = aviso(i)
    asesor = _asesor()
    return {
        "id": base["id"],
        "key": base["key"],
        "MLSID": base["MLSID"],
        "slug": slug_ficha(i),
        "date_of_listing": base["date_of_listing"],
        "contract_end_date": FECHA_CONTRATO,
        "cancellation_date": None,
        "reference": None,
        "property_registration_number": None,
        "title": titulo,
        "description_website": descripcion,
        "hidden_price": False,
        "marketing_description": marketing,
        "location_information": "La zona inventada tiene avenidas inventadas.",
        "translations": {"ENB": {"title": None, "description_website": None}},
        "financial_note": None,
        "first_upload_date": base["date_of_listing"],
        "is_published": 0,
        "project_id": None,
        "contract_type_id": 1,
        "area_id": 2,
        "status_listing_id": 2,
        "price_type_id": 7,
        "agent_id": 9001,
        "is_draft": 0,
        "is_external": 0,
        "created_at": "2026-01-01T00:00:00.000000Z",
        "updated_at": "2026-11-30T10:00:00.000000Z",
        "transaction_type_id": 1,
        "rent_timeframe_id": None,
        "cancellation_reason_id": None,
        "date_of_listing_backup": None,
        "quality_score": 90,
        "all_features": [{"id": 1, "name": "Caracteristica Principales", "feature_id": None}],
        "prices": {**base["price"], "price_in_bolivianos": 1},
        "listing_information": base["listing_information"],
        "transaction_type": base["transaction_type"],
        "status_listing": {"id": 2, "name": estado},
        "area": base["area"],
        "agents": [{**asesor, "pivot": {"listing_id": base["id"], "agent_id": 9001, "type": 1}}],
        "location": base["location"],
        "default_imagen": base["default_imagen"],
        "contract_type": {"id": 1, "name": "Exclusiva"},
        "features": [
            {"id": k, "name": nombre, "feature_id": 1, "pivot": {"listing_id": base["id"], "feature_id": k}}
            for k, nombre in enumerate(caracteristicas, start=1)
        ],
        "multimedias": base["multimedias"],
    }


def pagina_ficha(listing: dict[str, Any], version: str = VERSION) -> str:
    """El HTML de una ficha: ``data-page`` con el componente ``Listings/Show`` y los datos del asesor."""
    asesor = _asesor()
    objeto = {
        "component": "Listings/Show",
        "props": {
            "errors": {},
            "auth": {"user": None},
            "slug": listing.get("slug"),
            "listing": listing,
            "agent": asesor,
            "presentation_agent": asesor,
            "seoData": {"title": listing.get("title"), "og": {"image": PERSONALES["foto_inmueble"]}},
        },
        "url": f"/propiedad/{listing.get('slug')}",
        "version": version,
    }
    return (
        "<!DOCTYPE html><html><head><title>Inventado</title></head><body>"
        f'<div id="app" data-page="{html.escape(json.dumps(objeto), quote=True)}"></div></body></html>'
    )
