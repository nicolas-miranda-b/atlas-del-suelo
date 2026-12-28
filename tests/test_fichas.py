"""Fichas de C21 con un portal sintético: qué se pide, qué se guarda, tope, pausa y bloqueos."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import zstandard

from atlas import cli, corredores, fichas
from atlas.errores import FormaCambiada
from atlas.http import ClienteEducado
from c21_falso import ROBOTS_PROHIBE_TODO, ROBOTS_SINTETICO
from conftest import HacerCliente, Reloj
from datos_falsos import Escenario

D = [date(2026, 12, 1) + timedelta(days=i) for i in range(5)]
HOY = D[4]

DESCRIPCION = (
    "DEPARTAMENTO EN PREVENTA, EDIFICIO FICTICIO UNO\r\n"
    "Llamá al 70000123 o escribí a persona.inventada@ejemplo.invalid\r\n"
    "Más fotos en https://ejemplo.invalid/fotos\r\n\r\n"
    "ENTREGA JUNIO 2028. Edificio de 20 pisos."
)


def _url(id_aviso: int) -> str:
    return f"https://c21.com.bo/propiedad/{id_aviso}_departamento-inventado"


def _cuerpo(id_aviso: str, descripcion: str = DESCRIPCION) -> dict[str, Any]:
    """Una ficha con la forma observada; los datos del asesor y de la oficina son inventados."""
    return {
        "siteKey": "inventada",
        "entity": {
            "id": int(id_aviso),
            "status": "enPromocion",
            "descripcion": descripcion,
            "edad": 2024,
            "pisoEnQueSeEncuentra": "7",
            "nivelesConstruidos": None,
            "numeroElevadores": "2",
            "idDesarrollo": None,
            "calle": "Calle Inventada 123",
            "lat": "-10.0000001",
            "usname": "Persona",
            "apellidoP": "Inventada",
            "usuaemail": "persona.inventada@ejemplo.invalid",
            "usuatelMovil": "59170000001",
            "whatsapp": "59170000001",
            "nombreOfna": "Oficina Inventada",
            "fotoPath": "https://ejemplo.invalid/asesor.jpg",
        },
        "amenities": {
            "alberca": {"label": "Pileta", "value": "", "group": "caracteristicas"},
            "terraza": {"label": "Terraza", "value": "", "group": "caracteristicas"},
            "campoNuevoRaro": {"label": "Algo", "value": "x", "group": "otro"},
        },
        "asesor": {"nombre": "Persona Inventada", "telefono": "70000001", "email": "persona.inventada@ejemplo.invalid"},
        "oficina": {"nombre": "Oficina Inventada", "telefono": "70000002"},
        "fotos": [{"url": "https://ejemplo.invalid/foto1.jpg"}],
    }


class PortalFalso:
    """Responde ``robots.txt`` y fichas; cuenta los pedidos de fichas."""

    def __init__(self, robots: str = ROBOTS_SINTETICO, estados: dict[str, int] | None = None) -> None:
        self.robots = robots
        self.estados = estados or {}
        self.fichas: list[str] = []

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        if pedido.url.path == "/robots.txt":
            return httpx.Response(200, text=self.robots, headers={"content-type": "text/plain"})
        assert pedido.url.params.get("json") == "true"
        id_aviso = pedido.url.path.removeprefix("/propiedad/").split("_", 1)[0]
        self.fichas.append(id_aviso)
        estado = self.estados.get(id_aviso, 200)
        if estado != 200:
            return httpx.Response(estado, text="no", headers={"content-type": "text/html"})
        return httpx.Response(200, json=_cuerpo(id_aviso))


def _escenario(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", etiqueta="ZonaA")
    base = [
        {"id": 1, "url": _url(1), "encabezado": "Departamento en venta"},
        {"id": 2, "url": _url(2), "encabezado": "Preventa Edificio Ficticio Nueve"},  # título resuelto: va después
        {"id": 3, "url": _url(3), "operacion": "alquiler"},  # no es venta
        {"id": 4, "url": _url(4), "tipo": "terreno", "tipo_portal": "terreno"},  # no es candidato
        {"id": 5, "url": _url(5), "norte_m": 50_000.0, "zona": "Otra"},  # fuera de todo corredor
        {"id": 6, "url": _url(6), "tipo": "casa", "tipo_portal": "casa_en_condominio"},
        {"id": 7, "url": _url(7), "calidad_geo": "sin_coordenada"},  # sin coordenada: por la etiqueta
    ]
    escenario.dia(D[0], [*base, {"id": 8, "url": _url(8)}])
    escenario.dia(D[1], base)  # el 8 ya no está activo
    return escenario


def _lista(escenario: Escenario) -> list[corredores.Corredor]:
    return corredores.cargar(escenario.config / "corredores.geojson")


def test_pendientes_solo_venta_en_corredor_activas_y_por_prioridad(tmp_path: Path) -> None:
    escenario = _escenario(tmp_path)
    lista = fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario))
    assert [p.id_aviso for p in lista] == ["1", "6", "7", "2"]
    assert {p.corredor for p in lista} == {"alfa"}


def test_una_ficha_al_dia_no_se_vuelve_a_pedir_y_un_cambio_si(tmp_path: Path) -> None:
    escenario = _escenario(tmp_path)
    fichas.escribir_dia(
        fichas.ruta_fichas(escenario.privado, D[1]),
        [fichas.Ficha(id_aviso=i, fecha=D[1]) for i in ("1", "2")],
    )
    assert [p.id_aviso for p in fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario))] == [
        "6",
        "7",
    ]
    # El aviso 1 cambia de precio: su ficha vuelve a pedirse (después de las que nunca se leyeron).
    escenario.dia(D[2], [{"id": 1, "url": _url(1), "precio": 79_000.0, "encabezado": "Departamento en venta"}])
    escenario.dia(D[3], [{"id": i, "url": _url(i)} for i in (1, 6, 7)])
    lista = fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario))
    assert [(p.id_aviso, p.tenia_ficha) for p in lista] == [("6", False), ("7", False), ("1", True)]


def test_se_guarda_solo_la_lista_blanca_y_la_descripcion_sin_contactos(
    tmp_path: Path, hacer_cliente: HacerCliente, reloj: Reloj
) -> None:
    escenario = _escenario(tmp_path)
    portal = PortalFalso()
    with hacer_cliente(portal, min_intervalo=3.0) as cliente:
        resumen = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY)
    assert (resumen.estado, resumen.pedidas, resumen.guardadas, resumen.con_descripcion) == ("ok", 4, 4, 4)
    assert portal.fichas == ["1", "6", "7", "2"]
    # Al menos 3 s entre pedidos (el robots.txt también cuenta).
    assert len(reloj.siestas) == 4
    assert all(s >= 3.0 for s in reloj.siestas)

    ruta = fichas.ruta_fichas(escenario.privado, HOY)
    texto = zstandard.ZstdDecompressor().decompress(ruta.read_bytes()).decode("utf-8")
    for prohibido in ("Inventada", "70000", "59170000001", "@", "ejemplo.invalid", "Calle", "-10.0000001", ".jpg"):
        assert prohibido not in texto, prohibido
    ficha = json.loads(texto.splitlines()[0])
    assert set(ficha) == {
        "id_aviso",
        "fecha",
        "estado_portal",
        "descripcion",
        "anio_construccion",
        "piso",
        "pisos_edificio",
        "ascensores",
        "estacionamientos",
        "id_desarrollo",
        "amenidades",
    }
    assert ficha["descripcion"].splitlines() == [
        "DEPARTAMENTO EN PREVENTA, EDIFICIO FICTICIO UNO",
        "Llamá al o escribí a",
        "Más fotos en",
        "ENTREGA JUNIO 2028. Edificio de 20 pisos.",
    ]
    assert (ficha["anio_construccion"], ficha["piso"], ficha["ascensores"]) == (2024, 7, 2)
    assert ficha["amenidades"] == ["alberca", "terraza"]


def test_el_tope_es_diario(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = PortalFalso()
    with hacer_cliente(portal, min_intervalo=3.0) as cliente:
        primera = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY, tope=3)
    with hacer_cliente(portal, min_intervalo=3.0) as cliente:
        segunda = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY, tope=3)
    assert (primera.guardadas, primera.restantes) == (3, 1)
    assert (segunda.ya_hoy, segunda.pedidas, segunda.pendientes) == (3, 0, 1)
    assert portal.fichas == ["1", "6", "7"]
    assert len(fichas.leer_dia(fichas.ruta_fichas(escenario.privado, HOY))) == 3


def test_un_403_detiene_y_guarda_lo_leido(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = PortalFalso(estados={"7": 403, "6": 404})
    with hacer_cliente(portal, min_intervalo=3.0) as cliente:
        resumen = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY)
    assert (resumen.estado, resumen.guardadas, resumen.no_encontradas) == ("bloqueada", 1, 1)
    assert portal.fichas == ["1", "6", "7"]
    assert [f.id_aviso for f in fichas.leer_dia(fichas.ruta_fichas(escenario.privado, HOY))] == ["1"]


def test_robots_que_prohibe_no_deja_pedir_ninguna_ficha(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = PortalFalso(robots=ROBOTS_PROHIBE_TODO)
    with hacer_cliente(portal, min_intervalo=3.0) as cliente:
        resumen = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY)
    assert (resumen.estado, resumen.pedidas, portal.fichas) == ("bloqueada", 0, [])


def test_una_ficha_de_otro_aviso_es_cambio_de_forma() -> None:
    with pytest.raises(FormaCambiada):
        fichas.sanear_ficha(_cuerpo("9"), "1", HOY)
    with pytest.raises(FormaCambiada):
        fichas.sanear_ficha({"otra": 1}, "1", HOY)


def test_no_se_piden_rutas_prohibidas() -> None:
    assert fichas.url_ficha(_url(1) + "?x=1") == _url(1) + "?json=true"
    with pytest.raises(ValueError, match="no es una ficha"):
        fichas.url_ficha("https://c21.com.bo/fichaTecnica/1")


def test_cli_fichas_imprime_conteos_y_nunca_textos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    escenario = _escenario(tmp_path)
    portal = PortalFalso()

    def cliente_falso(**opciones: Any) -> Any:
        return ClienteEducado(transport=httpx.MockTransport(portal), dormir=lambda _: None, **opciones)

    monkeypatch.setattr(cli, "ClienteEducado", cliente_falso)
    argumentos = ["fichas", "--datos", str(escenario.datos), "--privado", str(escenario.privado)]
    codigo = cli.main([*argumentos, "--config", str(escenario.config)])
    texto = capsys.readouterr().out
    assert codigo == 0
    assert "guardadas: 4" in texto
    assert "FICTICIO UNO" not in texto.upper()
    assert cli.main([*argumentos, "--config", str(escenario.config), "--pausa", "1"]) == 2
    adentro = ["fichas", "--datos", str(escenario.datos), "--privado", str(escenario.datos / "x")]
    assert cli.main(adentro) == 2


def test_la_regla_de_coordenada_es_la_de_las_derivadas() -> None:
    from atlas import derivar

    assert fichas.OFICINAS_CENTROIDE == derivar.OFICINAS_CENTROIDE


def test_una_coordenada_buena_fuera_de_los_poligonos_no_cae_por_la_etiqueta(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", etiqueta="ZonaA")
    lejos = {"norte_m": 5000.0, "zona": "ZonaA"}
    escenario.dia(
        D[0],
        [
            {"id": 1, "url": _url(1), **lejos},  # coordenada buena fuera del polígono: sin corredor
            # Tres oficinas en el mismo punto: centroide, cae por la etiqueta.
            *({"id": i, "url": _url(i), "id_oficina": str(i), "norte_m": 3000.0} for i in (2, 3, 4)),
        ],
    )
    lista = fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario))
    assert [p.id_aviso for p in lista] == ["2", "3", "4"]


FIRMADA = (
    "Departamento con terraza\r\n"
    "Lo muestra Persona Inventada todos los días\r\n"
    "Persona Inventada | Century 21 Ejemplo\r\n"
    "Telf.70000001 IG @persona.inventada"
)


def test_el_nombre_del_asesor_que_trae_la_respuesta_no_queda_en_la_descripcion() -> None:
    ficha = fichas.sanear_ficha(_cuerpo("1", FIRMADA), "1", HOY)
    assert ficha.descripcion == "Departamento con terraza\nLo muestra todos los días\nTelf. IG"
    assert ficha.con_asesor is True
    assert "con_asesor" not in ficha.a_dict()


def test_se_cuentan_las_respuestas_sin_nombre_del_asesor(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    cuerpo = _cuerpo("1")
    assert fichas.asesor_de(cuerpo).pila == {"persona"}
    # La oficina no es una persona: su nombre no se busca en el texto.
    assert "oficina" not in fichas.asesor_de(cuerpo).pila | fichas.asesor_de(cuerpo).apellidos
    del cuerpo["asesor"]
    for clave in ("usname", "apellidoP"):
        del cuerpo["entity"][clave]
    assert fichas.sanear_ficha(cuerpo, "1", HOY).con_asesor is False

    escenario = _escenario(tmp_path)
    with hacer_cliente(PortalFalso(), min_intervalo=3.0) as cliente:
        resumen = fichas.correr(escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY)
    assert resumen.sin_asesor == 0
    assert "sin el nombre del asesor" in fichas.resumen_markdown(resumen)


def test_resanear_limpia_lo_guardado_solo_con_escribir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ruta = fichas.ruta_fichas(tmp_path, HOY)
    limpia = fichas.Ficha(id_aviso="2", fecha=HOY, descripcion="Edificio Ficticio Uno", piso=3)
    firmada = "Con terraza\nPersona Inventada | Century 21 Ejemplo"
    fichas.escribir_dia(ruta, [fichas.Ficha(id_aviso="1", fecha=HOY, descripcion=firmada, piso=7), limpia])
    antes = ruta.read_bytes()

    assert cli.main(["resanear-fichas", "--privado", str(tmp_path)]) == 0
    texto = capsys.readouterr().out
    assert "1 fichas de 1 avisos" in texto
    assert "Inventada" not in texto
    assert ruta.read_bytes() == antes  # sin --escribir solo cuenta

    assert cli.main(["resanear-fichas", "--privado", str(tmp_path), "--escribir"]) == 0
    assert fichas.leer_dia(ruta) == [
        fichas.Ficha(id_aviso="1", fecha=HOY, descripcion="Con terraza", piso=7),
        limpia,
    ]
    assert fichas.resanear(tmp_path).cambiadas == 0
    assert cli.main(["resanear-fichas", "--privado", str(tmp_path / "nada")]) == 2
