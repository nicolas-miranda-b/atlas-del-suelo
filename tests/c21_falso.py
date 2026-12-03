"""Un C21 sintético para las pruebas.

Imita la forma observada del listado (2026-12-03): rutas con segmentos de filtro, JSON con
``totalHits`` como texto con punto de miles, 100 avisos por página, tope de 15 páginas y 404
«Parámetro pagina incorrecto» fuera de rango. **Todo es inventado**: ids, precios, coordenadas,
textos, oficinas y «asesores» (estos últimos con valores que no existen, para comprobar que nunca
pasan el saneado). Ninguna respuesta real se guarda en el repositorio.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx

TIPOS = (
    "casa",
    "casa-en-condominio",
    "departamento",
    "penthouse",
    "terreno",
    "quinta",
    "rural",
    "rancho",
    "cochera",
    "edificio",
    "colegio",
    "hotel",
    "proyecto",
    "local",
    "oficinas",
    "deposito",
    "tinglado",
    "ganaderas",
    "agricolas",
)
NOMBRES = {"santa-cruz": "Santa Cruz", "la-paz": "La Paz", "cochabamba": "Cochabamba", "tarija": "Tarija"}

#: Valores personales inventados. Las pruebas comprueban que ninguno sobrevive al saneado.
PERSONALES: dict[str, Any] = {
    "asesorNombre": "Persona Inventada Ficticia",
    "telefono": "70000001",
    "whatsapp": "59170000001",
    "email": "persona.inventada@ejemplo.invalid",
    "idAsesor": "999001",
    "asesorThumbnail": "https://ejemplo.invalid/asesor.jpg",
    "asesorFotoMostrarEnInternet": True,
    "idAsesoresDB": "999",
    "idAsesoresOS": 999001,
    "idAsesoresOriginalDB": "999",
    "idAsesoresOriginalOS": 999001,
}

ROBOTS_SINTETICO = """\
# robots.txt inventado con la misma estructura que el de C21: dos grupos para todos.
User-agent: *
Allow: /

User-agent: BotDeEntrenamiento
Disallow: /

User-agent: *
Disallow: /pdf/
Disallow: /*/ft/
Disallow: /fichaTecnica
"""

ROBOTS_PROHIBE_TODO = "User-agent: *\nDisallow: /\n"


def aviso(
    i: int,
    *,
    operacion: str = "venta",
    departamento: str = "santa-cruz",
    tipo: str = "departamento",
    alta: date = date(2026, 1, 1),
) -> dict[str, Any]:
    """Un aviso inventado con todos los campos que trae el listado real."""
    precio = 50_000 + 137 * i
    return {
        "id": str(100_000 + i),
        "idOriginal": 900_000 + i,
        "idPropiedadesDB": str(100_000 + i),
        "idPropiedadesOS": 900_000 + i,
        "urlCorrectaPropiedad": f"/propiedad/{100_000 + i}_aviso-inventado-{i}",
        "precio": str(precio),
        "precioFormat": f"{precio} USD",
        "precioMapa": "50K",
        "precioSecundarioFormat": "0",
        "moneda": "USD",
        "monedaSecundaria": "",
        "mostrarMonedaSecundaria": False,
        "precios": {
            "vista": {"precio": precio, "moneda": "USD", "precioFormat": f"{precio} USD"},
            "contrato": None,
            "principal": None,
            "precioMapa": {"precio": precio, "moneda": "USD", "precioFormat": "50K"},
        },
        "mantenimiento": "",
        "cuotaMantenimiento": None,
        "mantenimientoIncluidoEnPrecio": False,
        "tipoOperacion": operacion,
        "tipoOperacionTrans": operacion,
        "tipoOperacionTxt": f"en {operacion}",
        "tipoPropiedad": tipo.replace("-", "_"),
        "tipoPropiedadTrans": tipo,
        "tipoPropiedadEnTipoOperacion": f"{tipo} en {operacion}",
        "m2T": 120.0,
        "m2TFormat": "120",
        "m2TSort": 120.0,
        "m2TTxt": "m² Terreno",
        "m2C": 85.5,
        "m2CFormat": "85",
        "m2CSort": 85.5,
        "m2CTxt": "m² Construcción",
        "unidadDeMedida": "m2",
        "recamaras": 2,
        "recamarasTxt": "Recámaras",
        "recamarasTxtShort": "Rec.",
        "banos": 2,
        "banosTxt": "Baños",
        "banosTxtShort": "Baños",
        "estacionamientos": 1,
        "estacionamientosTxt": "Estacionamientos",
        "estacionamientosTxtShort": "Estac.",
        "alberca": None,
        "albercaTxt": "Tiene Alberca",
        "albercaTxtShort": "Alberca",
        "mascotas": None,
        "mascotasTxt": "Acepta Mascotas",
        "mascotasTxtShort": "Mascotas",
        "calle": f"Calle Inventada {i}",
        "colonia": "Barrio Inventado",
        "coloniaWeb": "barrio-inventado",
        "municipio": "Municipio Inventado",
        "municipioWeb": "municipio-inventado",
        "estado": NOMBRES.get(departamento, departamento),
        "estadoWeb": departamento,
        "pais": "Bolivia",
        "paisWeb": "bolivia",
        "lat": -17.0 - i * 1e-4,
        "lon": -63.0 - i * 1e-4,
        "conMapa": True,
        "fechaAlta": alta.isoformat(),
        "fechaModificacion": "2026-11-30",
        "diasModificacionTxt": "Actualizado hace 3 días",
        "status": "enPromocion",
        "statusTrans": "enPromocion",
        "exclusiva": False,
        "enInternet": True,
        "idAfiliados": "7",
        "idAfiliadosDB": "7",
        "idAfiliadosOS": 7007,
        "nombreAfiliado": "Oficina Inventada",
        "logoOficina": "https://ejemplo.invalid/logo.png",
        "encabezado": f"Departamento inventado número {i}",
        "fotos": {"totalFotos": 4, "propiedadThumbnail": ["https://ejemplo.invalid/foto.jpg"]},
        "fotos360": False,
        "conVideo": False,
        "recorridoVirtual": False,
        "etiquetas": [{"label": "Nueva en el Mercado", "icon": "x", "fechaVigencia": None}],
        "metaTags": {"fotos": "texto inventado"},
        "ocultarPrecioInternet": False,
        "ocultarCalleInternet": False,
        "ocultarNumeroInternet": False,
        **PERSONALES,
    }


def lote(
    desde: int, cantidad: int, *, operacion: str = "venta", departamento: str = "santa-cruz", tipo: str = "departamento"
) -> list[dict[str, Any]]:
    """Varios avisos seguidos, con fechas de alta repartidas (y repetidas, como en el real)."""
    return [
        aviso(
            i, operacion=operacion, departamento=departamento, tipo=tipo, alta=date(2025, 1, 1) + timedelta(days=i // 7)
        )
        for i in range(desde, desde + cantidad)
    ]


_SEGMENTO = re.compile(r"^(tipo|operacion|en-pais|en-estado|ordenado-por|pagina)_(.+)$")


@dataclass
class C21Falso:
    """Manejador para ``httpx.MockTransport`` que responde como el listado de C21."""

    avisos: list[dict[str, Any]]
    tope: int = 15
    robots: str | None = ROBOTS_SINTETICO
    #: Avisos que el portal declara de más por operación (para simular una corrida incompleta).
    declarar_de_mas: dict[str, int] = field(default_factory=dict)
    #: A partir de este pedido de listado (1 = el primero) responde con un desafío de Cloudflare.
    desafio_desde: int | None = None
    #: Transforma cada aviso antes de responder (para simular cambios de forma).
    alterar: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    pedidos: list[str] = field(default_factory=list)

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        self.pedidos.append(str(pedido.url))
        ruta = pedido.url.path
        if ruta == "/robots.txt":
            if self.robots is None:
                return httpx.Response(503, text="no disponible")
            return httpx.Response(200, text=self.robots, headers={"content-type": "text/plain; charset=utf-8"})
        if self.desafio_desde is not None and self.pedidos_de_listado >= self.desafio_desde:
            return httpx.Response(
                403,
                text="<html><head><title>Just a moment...</title></head><body>challenge-platform</body></html>",
                headers={
                    "content-type": "text/html; charset=UTF-8",
                    "cf-mitigated": "challenge",
                    "server": "cloudflare",
                },
            )
        if not ruta.startswith("/v/resultados/") or pedido.url.params.get("json") != "true":
            return httpx.Response(404, text="no existe")
        filtros: dict[str, str] = {}
        for segmento in ruta.removeprefix("/v/resultados/").split("/"):
            encontrado = _SEGMENTO.match(segmento)
            if not encontrado:
                return httpx.Response(404, text="no existe")
            filtros[encontrado.group(1)] = encontrado.group(2)
        operacion = filtros["operacion"]
        elegidos = [
            a
            for a in self.avisos
            if a["tipoOperacion"] == operacion
            and ("en-estado" not in filtros or a["estadoWeb"] == filtros["en-estado"])
            and ("tipo" not in filtros or a["tipoPropiedadTrans"] == filtros["tipo"])
        ]
        elegidos.sort(key=lambda a: (a["fechaAlta"], a["id"]), reverse=filtros["ordenado-por"].endswith("descendiente"))
        total = len(elegidos) + (self.declarar_de_mas.get(operacion, 0) if len(filtros) == 3 else 0)
        ultima = min(self.tope, math.ceil(total / 100))
        pagina = int(filtros["pagina"])
        if not 1 <= pagina <= ultima:
            return httpx.Response(404, text="Parámetro pagina incorrecto pfh1", headers={"content-type": "text/html"})
        resultados = elegidos[(pagina - 1) * 100 : pagina * 100]
        if self.alterar is not None:
            resultados = [self.alterar(dict(a)) for a in resultados]
        cuerpo = {
            "totalHitsRelation": "eq",
            "totalHits": f"{total:,}".replace(",", "."),
            "results": resultados,
            "filtros": [
                {"id": "tipo", "validValues": [{"id": t, "url": f"/tipo_{t}"} for t in TIPOS]},
                {"id": "pagina", "validValues": [{"id": k, "valueES": k} for k in range(1, ultima + 1)]},
            ],
            "aggregations": {"ubicacion": []},
        }
        return httpx.Response(200, content=json.dumps(cuerpo).encode(), headers={"content-type": "application/json"})

    @property
    def pedidos_de_listado(self) -> int:
        return sum("/v/resultados/" in p for p in self.pedidos)
