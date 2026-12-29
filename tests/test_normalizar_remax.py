"""Normalización de RE/MAX: mapeos, huella propia y dos portales en el mismo crudo."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import pytest

from atlas import huella, remax
from atlas.captura import Corrida, capturar_c21, capturar_remax
from atlas.normalizar import COLUMNAS_PRIVADAS, normalizar, normalizar_aviso_remax, ruta_capa
from c21_falso import C21Falso
from c21_falso import lote as lote_c21
from conftest import HacerCliente
from remax_falso import CODIGO_ASESOR, PERSONALES, RemaxFalso, aviso, lote

DIA = date(2026, 12, 5)


def _normalizado(**cambios: Any) -> dict[str, Any]:
    """Un aviso sintético de RE/MAX, saneado como en el crudo y normalizado (parte pública + privada)."""
    crudo = aviso(1)
    for ruta, valor in cambios.items():
        objeto = crudo
        *cabeza, ultima = ruta.split("__")
        for parte in cabeza:
            objeto = objeto[parte]
        objeto[ultima] = valor
    norm = normalizar_aviso_remax(remax.saneador().sanear(crudo))
    return {**norm.publico, **norm.privado}


def _hash(crudo: dict[str, Any]) -> str:
    return normalizar_aviso_remax(remax.saneador().sanear(crudo)).hash_contenido


@pytest.mark.parametrize(
    ("subtipo", "tipo", "clave"),
    [
        ("Departamento", "departamento", "departamento"),
        ("Condominio / Departamento", "departamento", "condominio_departamento"),
        ("Estudio/Monoambiente", "departamento", "estudio_monoambiente"),
        ("Penthouse", "departamento", "penthouse"),
        ("Casa", "casa", "casa"),
        ("Casa en Condominio", "casa", "casa_en_condominio"),
        ("Casa con Espacio Comercial", "casa", "casa_con_espacio_comercial"),
        ("Terreno", "terreno", "terreno"),
        ("Terreno Comercial", "terreno", "terreno_comercial"),
        ("Lote", "terreno", "lote"),
        ("Oficina", "oficina", "oficina"),
        ("Consultorio", "oficina", "consultorio"),
        ("Galpón", "galpon", "galpon"),
        ("Depósito", "galpon", "deposito"),
        ("Edificio", "edificio", "edificio"),
        ("Edificio/Construcción", "edificio", "edificio_construccion"),
        ("Hotel", "edificio", "hotel"),
        # Un edificio entero no es un departamento aunque diga «apartamentos»; un apart-hotel sí.
        ("Hotel/Edificio de apartamentos", "edificio", "hotel_edificio_de_apartamentos"),
        ("Edificio de apartamentos entero", "edificio", "edificio_de_apartamentos_entero"),
        ("Apartamento con servicio de hotel", "departamento", "apartamento_con_servicio_de_hotel"),
        ("Dúplex", "departamento", "duplex"),
        ("Clínica de salud", "otro", "clinica_de_salud"),
        ("Estación de servicio", "otro", "estacion_de_servicio"),
        ("Local Comercial", "local", "local_comercial"),
        ("Tienda", "local", "tienda"),
        ("Propiedad Agrícola", "rural", "propiedad_agricola"),
        ("Quinta", "casa", "quinta"),
        ("Garaje", "otro", "garaje"),
        ("Baulera", "otro", "baulera"),
        ("Tipo Que No Existe", "otro", "tipo_que_no_existe"),
    ],
)
def test_mapeo_de_tipos(subtipo: str, tipo: str, clave: str) -> None:
    normal = _normalizado(listing_information__subtype_property={"id": 1, "name": subtipo})
    assert (normal["tipo"], normal["tipo_portal"]) == (tipo, clave)


def test_dormitorios_monoambiente_y_cero_sin_dato() -> None:
    estudio = _normalizado(
        listing_information__subtype_property={"id": 1, "name": "Estudio/Monoambiente"},
        listing_information__number_bedrooms=1,
    )
    assert estudio["dormitorios"] == 0
    assert _normalizado(listing_information__number_bedrooms=0)["dormitorios"] is None
    terreno = _normalizado(
        listing_information__subtype_property={"id": 1, "name": "Terreno"}, listing_information__number_bedrooms=0
    )
    assert terreno["dormitorios"] == 0
    assert _normalizado(listing_information__number_bedrooms=3)["dormitorios"] == 3
    assert _normalizado(listing_information__number_bathrooms=0)["banos"] is None


@pytest.mark.parametrize(
    ("nombre", "operacion"), [("Venta", "venta"), ("Alquiler", "alquiler"), ("Anticrético", "anticretico")]
)
def test_operaciones_con_anticretico(nombre: str, operacion: str) -> None:
    normal = _normalizado(transaction_type={"id": 9, "name": nombre})
    assert (normal["operacion"], normal["operacion_portal"]) == (operacion, nombre)


def test_moneda_por_id_o_por_cociente() -> None:
    assert _normalizado()["moneda"] == "USD"
    # Un id que no se vio nunca: se deduce del cociente, y el tipo de cambio de RE/MAX solo sirve para eso.
    bob = _normalizado(price__currency_id=1, price__amount=125_000, price__price_in_dollars=10_000)
    assert (bob["moneda"], bob["precio"]) == ("BOB", 125_000.0)
    usd = _normalizado(price__currency_id=7, price__amount=10_000, price__price_in_dollars=10_000)
    assert usd["moneda"] == "USD"
    raro = _normalizado(price__currency_id=7, price__amount=55_000, price__price_in_dollars=10_000)
    assert raro["moneda"] is None


def test_precio_oculto_no_se_publica() -> None:
    normal = _normalizado(hidden_price=True, price__amount=123_456)
    assert (normal["precio"], normal["precio_oculto"], normal["precio_portal"]) == (None, True, 123_456.0)
    assert _normalizado()["precio_oculto"] is False


def test_zonas_con_el_nombre_de_las_etiquetas() -> None:
    assert _normalizado(location__zone={"id": 1, "name": "Equipetrol/NorOeste"})["zona"] == "Equipetrol"
    assert _normalizado(location__zone={"id": 1, "name": "Urubó"})["zona"] == "Urubo"
    assert _normalizado(location__zone={"id": 1, "name": "Zona Inventada"})["zona"] == "Zona Inventada"
    # «Norte» de RE/MAX es la misma etiqueta que el «Norte» que C21 trae en municipio (y que pasa a zona).
    norte = _normalizado(location__zone={"id": 1, "name": "Norte"})
    assert (norte["zona"], norte["municipio"], norte["departamento"]) == ("Norte", "Ciudad Inventada", "Santa Cruz")


def test_coordenadas_de_texto_oficina_con_prefijo_y_calle_privada() -> None:
    normal = _normalizado(location__second_address="Esquina Inventada")
    assert (normal["lat"], normal["lon"]) == (pytest.approx(-10.0001), pytest.approx(-60.0001))
    assert normal["calidad_geo"] != "sin_coordenada"
    assert normal["id_oficina"] == "remax-999000"
    assert normal["nombre_oficina"] == "Oficina Inventada"
    assert normal["calle"] == "Calle Inventada 1 / Esquina Inventada"
    assert (
        normal["url"]
        == f"https://remax.bo/propiedad/venta-departamento-ciudad-inventada-zona-inventada-{CODIGO_ASESOR}-1"
    )
    assert _normalizado(slug="no es un slug/../x")["url"] is None
    assert _normalizado(slug=None)["url"] is None
    assert normal["departamento"] == "Santa Cruz"
    assert normal["estado_portal"] == "Activa"
    assert normal["fecha_alta_portal"] == date(2026, 1, 1)
    assert normal["n_fotos"] is None  # sin pasar por el lector no hay conteo de fotos
    assert _normalizado(location__latitude="no es un número")["lat"] is None


def _cambiado(ruta: str, valor: Any) -> dict[str, Any]:
    crudo = aviso(1)
    objeto = crudo
    *cabeza, ultima = ruta.split(".")
    for parte in cabeza:
        objeto = objeto[parte]
    objeto[ultima] = valor
    return crudo


@pytest.mark.parametrize(
    ("ruta", "valor"),
    [
        ("quality_score", 3),
        ("_fotos", 30),
        ("multimedias", []),
        ("price.updated_at", "2026-12-05T00:00:00.000000Z"),
        ("price.exchange_rate_amount", 6.96),
        ("price.price_in_dollars", 1),
        ("agent.user.phone_number", "70000003"),
        # El portal puede rehacer el slug al editar el título: no es una versión nueva del inmueble.
        ("slug", "venta-casa-otra-zona-inventada-999000123-1"),
    ],
)
def test_huella_ignora_lo_que_cambia_solo(ruta: str, valor: Any) -> None:
    assert _hash(_cambiado(ruta, valor)) == _hash(aviso(1))


@pytest.mark.parametrize(
    ("ruta", "valor"),
    [("price.amount", 1), ("status_listing.name", "Vendida"), ("listing_information.construction_area_m", 99)],
)
def test_huella_cambia_con_el_aviso(ruta: str, valor: Any) -> None:
    assert _hash(_cambiado(ruta, valor)) != _hash(aviso(1))


def test_recetas_por_portal() -> None:
    # La receta de C21 no cambia con RE/MAX: sus versiones ya guardadas siguen valiendo.
    assert huella.RECETA_HASH == "f2167c10ad9e69c7"
    assert huella.RECETA_HASH_POR_PORTAL == {"c21": huella.RECETA_HASH, "remax": huella.RECETA_HASH_REMAX}
    assert huella.RECETA_HASH_REMAX != huella.RECETA_HASH


def _capturar_los_dos(crudo: Path, hacer_cliente: HacerCliente) -> tuple[Corrida, Corrida]:
    instante = datetime(DIA.year, DIA.month, DIA.day, 10, 17, tzinfo=UTC)
    with hacer_cliente(C21Falso(lote_c21(0, 25))) as cliente:
        c21 = capturar_c21(crudo, cliente, version_codigo="prueba", ahora=lambda: instante, progreso=False)
    avisos = lote(0, 25) + lote(100, 5, operacion="alquiler") + lote(200, 2, operacion="anticretico")
    with hacer_cliente(RemaxFalso(avisos), reintentos=remax.REINTENTOS) as cliente:
        rmx = capturar_remax(crudo, cliente, version_codigo="prueba", ahora=lambda: instante, progreso=False)
    return c21, rmx


def test_dos_portales_en_el_mismo_crudo(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    c21, rmx = _capturar_los_dos(crudo, hacer_cliente)
    assert c21.completa
    assert rmx.completa
    resultado = normalizar(crudo, datos, privado=crudo)
    portales = {d.portal: d for d in resultado.dias}
    assert set(portales) == {"c21", "remax"}
    assert (portales["remax"].avistamientos, portales["remax"].versiones) == (32, 32)

    filas = pq.read_table(ruta_capa(datos, "versiones", "remax", DIA)).to_pylist()
    assert {f["portal"] for f in filas} == {"remax"}
    assert {f["operacion"] for f in filas} == {"venta", "alquiler", "anticretico"}
    assert {f["receta_hash"] for f in filas} == {huella.RECETA_HASH_REMAX}
    assert all(f["url"].startswith("https://remax.bo/propiedad/") for f in filas)
    assert all(f["n_fotos"] == 3 for f in filas)
    c21_filas = pq.read_table(ruta_capa(datos, "versiones", "c21", DIA)).to_pylist()
    assert {f["receta_hash"] for f in c21_filas} == {huella.RECETA_HASH}

    for archivo in datos.rglob("*.parquet"):
        assert not set(pq.read_schema(archivo).names) & COLUMNAS_PRIVADAS, archivo
    privadas = pq.read_table(ruta_capa(crudo, "versiones_privadas", "remax", DIA)).to_pylist()
    assert all(p["lat"] is not None and p["calle"] for p in privadas)
    texto = "".join(p.read_bytes().decode("latin-1") for p in datos.rglob("*") if p.is_file())
    for valor in PERSONALES.values():
        assert valor not in texto

    # Volver a correr no cambia nada, y se puede pedir un solo portal.
    antes = {p: p.read_bytes() for p in sorted(datos.rglob("*.parquet"))}
    normalizar(crudo, datos, privado=crudo, portal="remax")
    assert {p: p.read_bytes() for p in sorted(datos.rglob("*.parquet"))} == antes
