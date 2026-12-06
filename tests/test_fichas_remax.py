"""Fichas de RE/MAX con un portal sintético: qué se pide, qué se guarda, bloqueos y su uso en las derivadas."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import httpx
import pytest
import zstandard

from atlas import cli, corredores, fichas, fichas_remax, remax
from atlas.derivar import derivar
from atlas.http import ClienteEducado
from conftest import HacerCliente, Reloj
from datos_falsos import Escenario
from remax_falso import (
    CODIGO_ASESOR,
    FECHA_CONTRATO,
    PERSONALES,
    ROBOTS_PROHIBE_TODO,
    ROBOTS_SINTETICO,
    ficha_listing,
    pagina_ficha,
    slug_ficha,
    url_ficha,
)

D = [date(2026, 12, 1) + timedelta(days=i) for i in range(5)]
HOY = D[4]
REMAX = fichas_remax.REMAX
SIN_TITULO = {"encabezado": None, "nombre_oficina": "Oficina Inventada Dos", "id_oficina": "remax-7"}


DESCRIPCION = "Entrega junio 2028.\r\nEscribí a persona.inventada@ejemplo.invalid\r\n\r\nEdificio de 20 pisos."


def _id(i: int) -> str:
    return str(500_000 + i)


class FichasFalsas:
    """Responde ``robots.txt`` y fichas como RE/MAX: un slug que no existe redirige a la página anterior."""

    def __init__(
        self,
        listings: dict[int, dict[str, Any]] | None = None,
        *,
        robots: str = ROBOTS_SINTETICO,
        estados: dict[int, int] | None = None,
        ausentes: frozenset[int] = frozenset(),
        desafio: frozenset[int] = frozenset(),
    ) -> None:
        self.listings = listings or {}
        self.robots = robots
        self.estados = estados or {}
        self.ausentes = ausentes
        self.desafio = desafio
        self.pedidos: list[int] = []
        self._anterior = "/"

    def __call__(self, pedido: httpx.Request) -> httpx.Response:
        ruta = pedido.url.path
        if ruta == "/robots.txt":
            return httpx.Response(200, text=self.robots, headers={"content-type": "text/plain"})
        assert ruta.startswith("/propiedad/"), ruta
        assert not ruta.startswith("/propiedad/json/"), ruta
        i = int(ruta.rsplit("-", 1)[1])
        self.pedidos.append(i)
        if i in self.desafio:
            return httpx.Response(
                200,
                text="<html><title>Just a moment...</title>challenge-platform</html>",
                headers={"content-type": "text/html"},
            )
        if (estado := self.estados.get(i, 200)) != 200:
            return httpx.Response(estado, text="no", headers={"content-type": "text/html"})
        if i in self.ausentes:
            # Como el sitio: un slug que no existe vuelve a la página anterior de la sesión.
            return httpx.Response(302, headers={"location": f"https://remax.bo{self._anterior}"})
        self._anterior = ruta
        listing = self.listings.get(i) or ficha_listing(i)
        return httpx.Response(200, text=pagina_ficha(listing), headers={"content-type": "text/html; charset=UTF-8"})


def _escenario(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", etiqueta="ZonaA")
    escenario.dia(
        D[0],
        [
            {"id": 500_001, "url": url_ficha(1), **SIN_TITULO},
            {"id": 500_002, "url": url_ficha(2), **SIN_TITULO, "norte_m": 100.0},
            {"id": 500_003, "url": url_ficha(3), **SIN_TITULO, "norte_m": 200.0},
            {"id": 500_004, "url": url_ficha(4), **SIN_TITULO, "operacion": "alquiler"},  # no es venta
            {"id": 500_005, "url": url_ficha(5), **SIN_TITULO, "norte_m": 50_000.0, "zona": "Otra"},  # fuera
        ],
        portal="remax",
    )
    return escenario


def _lista(escenario: Escenario) -> list[corredores.Corredor]:
    return corredores.cargar(escenario.config / "corredores.geojson")


def _correr(
    escenario: Escenario, hacer_cliente: HacerCliente, portal: FichasFalsas, **opciones: Any
) -> fichas.ResumenFichas:
    with hacer_cliente(portal, min_intervalo=REMAX.pausa_minima, reintentos=remax.REINTENTOS) as cliente:
        return fichas.correr(
            escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY, portal=REMAX, **opciones
        )


def _texto_guardado(escenario: Escenario) -> str:
    ruta = fichas.ruta_fichas(escenario.privado, HOY, "remax")
    return zstandard.ZstdDecompressor().decompress(ruta.read_bytes()).decode("utf-8")


# ---- Qué se pide ------------------------------------------------------------------------ #


def test_pendientes_de_remax_solo_venta_en_corredor(tmp_path: Path) -> None:
    escenario = _escenario(tmp_path)
    lista = fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario), "remax")
    assert [p.id_aviso for p in lista] == [_id(1), _id(2), _id(3)]
    assert all(not p.titulo_resuelto for p in lista)  # el listado de RE/MAX no trae título
    # C21 no ve los avisos de RE/MAX.
    assert fichas.pendientes(escenario.datos, escenario.privado, _lista(escenario)) == []


def test_url_de_la_ficha() -> None:
    assert fichas_remax.url_ficha(url_ficha(1) + "?x=1") == url_ficha(1)
    for mala in (
        "https://remax.bo/propiedad/json/00000000-0000-4000-8000-000000000001",
        "https://otro.invalid/propiedad/" + slug_ficha(1),
        "https://remax.bo/search/venta",
        "https://c21.com.bo/propiedad/1_departamento",
    ):
        with pytest.raises(ValueError, match="no es una ficha"):
            fichas_remax.url_ficha(mala)


# ---- Qué se guarda ---------------------------------------------------------------------- #


def test_se_guarda_el_titulo_y_nada_del_asesor(tmp_path: Path, hacer_cliente: HacerCliente, reloj: Reloj) -> None:
    escenario = _escenario(tmp_path)
    listing = ficha_listing(
        1,
        titulo="PREVENTA EDIFICIO FICTICIO UNO - llamá al 70000123 www.ejemplo.invalid/x",
        descripcion=DESCRIPCION,
        marketing=DESCRIPCION,
        caracteristicas=("Piscina", "Communal Pool", "Ascensor", "Hospital cercano", "Gas", "Edificio Nuevo"),
        estado="Venta Aceptada/Vendida",
    )
    portal = FichasFalsas({1: listing})
    resumen = _correr(escenario, hacer_cliente, portal)
    assert (resumen.estado, resumen.pedidas, resumen.guardadas) == ("ok", 3, 3)
    assert (resumen.con_titulo, resumen.con_descripcion, resumen.tope) == (3, 3, fichas_remax.TOPE_DIARIO)
    assert portal.pedidos == [1, 2, 3]
    assert all(s >= REMAX.pausa_minima for s in reloj.siestas)  # al menos 4 s entre pedidos

    texto = _texto_guardado(escenario)
    for prohibido in (
        *PERSONALES.values(),
        CODIGO_ASESOR,
        FECHA_CONTRATO,
        "Exclusiva",
        "Calle Inventada",
        "Oficina Inventada",
        "00000000-0000-4000",
        "70000123",
        "ejemplo.invalid",
        "@",
        "Hospital",
    ):
        assert prohibido not in texto, prohibido
    ficha = json.loads(texto.splitlines()[0])
    assert set(ficha) == set(fichas.Ficha(id_aviso="x", fecha=HOY).a_dict())
    assert ficha["id_aviso"] == _id(1)
    assert ficha["titulo"] == "PREVENTA EDIFICIO FICTICIO UNO - llamá al"
    # La de marketing repetía la del sitio: va una vez.
    assert ficha["descripcion"].splitlines() == ["Entrega junio 2028.", "Escribí a", "Edificio de 20 pisos."]
    assert ficha["estado_portal"] == "venta_aceptada_vendida"
    assert ficha["amenidades"] == ["ascensor", "edificio_nuevo", "piscina", "piscina_comun"]
    assert ficha["id_desarrollo"] is None


def test_un_campo_personal_nuevo_no_pasa_y_solo_se_cuenta_su_nombre(
    tmp_path: Path, hacer_cliente: HacerCliente
) -> None:
    escenario = _escenario(tmp_path)
    listing = ficha_listing(1)
    listing["agent_whatsapp_number"] = "59170000009"
    listing["status_listing"] = {"id": 2, "name": "Activa", "agent_email": "otra.persona@ejemplo.invalid"}
    listing["features"].append({"id": 99, "name": "Asesor Persona Inventada", "phone": "70000009"})
    portal = FichasFalsas({1: listing})
    resumen = _correr(escenario, hacer_cliente, portal)
    assert resumen.estado == "ok"
    assert resumen.campos_nuevos == {"listing.agent_whatsapp_number": 1}
    texto = _texto_guardado(escenario)
    for prohibido in ("59170000009", "70000009", "otra.persona", "Asesor", "Inventada"):
        assert prohibido not in texto, prohibido
    markdown = fichas.resumen_markdown(resumen)
    assert "listing.agent_whatsapp_number (1)" in markdown
    assert "59170000009" not in markdown
    assert "Ficticio" not in markdown


def test_un_aviso_que_ya_no_esta_redirige_a_otro_y_no_se_guarda(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = FichasFalsas(
        {1: ficha_listing(1, titulo="Edificio Ficticio Uno"), 3: ficha_listing(3, titulo="Edificio Ficticio Tres")},
        ausentes=frozenset({2}),
    )
    resumen = _correr(escenario, hacer_cliente, portal)
    assert (resumen.estado, resumen.guardadas, resumen.no_encontradas, resumen.restantes) == ("ok", 2, 1, 0)
    guardadas = {f.id_aviso: f.titulo for f in fichas.leer_dia(fichas.ruta_fichas(escenario.privado, HOY, "remax"))}
    # El 2 redirigió a la ficha del 1: no se guarda nada del 1 a nombre del 2.
    assert guardadas == {_id(1): "Edificio Ficticio Uno", _id(3): "Edificio Ficticio Tres"}


def test_un_404_es_que_ya_no_esta(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    resumen = _correr(escenario, hacer_cliente, FichasFalsas(estados={2: 404}))
    assert (resumen.estado, resumen.guardadas, resumen.no_encontradas) == ("ok", 2, 1)


def test_otro_aviso_sin_redireccion_es_cambio_de_forma(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    resumen = _correr(escenario, hacer_cliente, FichasFalsas({2: ficha_listing(9)}))
    assert (resumen.estado, resumen.guardadas) == ("error", 1)
    assert "FormaCambiada" in (resumen.motivo or "")
    assert [f.id_aviso for f in fichas.leer_dia(fichas.ruta_fichas(escenario.privado, HOY, "remax"))] == [_id(1)]


# ---- Bloqueos ------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "portal",
    [
        FichasFalsas(estados={2: 429}),
        FichasFalsas(estados={2: 403}),
        FichasFalsas(desafio=frozenset({2})),
    ],
    ids=["429", "403", "desafio"],
)
def test_un_bloqueo_detiene_sin_reintentar_y_guarda_lo_leido(
    tmp_path: Path, hacer_cliente: HacerCliente, portal: FichasFalsas
) -> None:
    escenario = _escenario(tmp_path)
    resumen = _correr(escenario, hacer_cliente, portal)
    assert (resumen.estado, resumen.guardadas, resumen.restantes) == ("bloqueada", 1, 2)
    assert portal.pedidos == [1, 2]  # ni un reintento, ni el aviso siguiente
    assert [f.id_aviso for f in fichas.leer_dia(fichas.ruta_fichas(escenario.privado, HOY, "remax"))] == [_id(1)]


def test_robots_que_prohibe_no_deja_pedir_ninguna_ficha(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = FichasFalsas(robots=ROBOTS_PROHIBE_TODO)
    resumen = _correr(escenario, hacer_cliente, portal)
    assert (resumen.estado, resumen.pedidas, portal.pedidos) == ("bloqueada", 0, [])


# ---- Tope y guardado ---------------------------------------------------------------------- #


def test_el_tope_es_diario_y_lo_pendiente_sigue_otro_dia(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    escenario = _escenario(tmp_path)
    portal = FichasFalsas()
    primera = _correr(escenario, hacer_cliente, portal, tope=2)
    segunda = _correr(escenario, hacer_cliente, portal, tope=2)  # la repesca del mismo día no pide de más
    assert (primera.guardadas, primera.restantes) == (2, 1)
    assert (segunda.ya_hoy, segunda.pedidas, segunda.pendientes) == (2, 0, 1)
    assert portal.pedidos == [1, 2]
    # Al día siguiente sigue con lo pendiente, y lo ya leído no se vuelve a pedir.
    with hacer_cliente(portal, min_intervalo=REMAX.pausa_minima) as cliente:
        otro_dia = fichas.correr(
            escenario.datos, escenario.privado, cliente, _lista(escenario), fecha=HOY + timedelta(days=1), portal=REMAX
        )
    assert (otro_dia.pendientes, otro_dia.guardadas) == (1, 1)
    assert portal.pedidos == [1, 2, 3]


def test_lo_leido_se_guarda_cada_tantas_fichas(
    tmp_path: Path, hacer_cliente: HacerCliente, monkeypatch: pytest.MonkeyPatch
) -> None:
    escenario = _escenario(tmp_path)
    escrituras: list[int] = []
    original: Callable[..., None] = fichas.escribir_dia

    def contar(ruta: Path, lista: Any) -> None:
        lista = list(lista)
        escrituras.append(len(lista))
        original(ruta, lista)

    monkeypatch.setattr(fichas, "GUARDAR_CADA", 2)
    monkeypatch.setattr(fichas, "escribir_dia", contar)
    _correr(escenario, hacer_cliente, FichasFalsas())
    assert escrituras == [2, 3]  # a las 2 fichas, y al final


# ---- Línea de comandos -------------------------------------------------------------------- #


def test_cli_fichas_de_remax_imprime_conteos_y_nunca_textos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    escenario = _escenario(tmp_path)
    portal = FichasFalsas()
    opciones_vistas: list[dict[str, Any]] = []

    def cliente_falso(**opciones: Any) -> Any:
        opciones_vistas.append(opciones)
        return ClienteEducado(transport=httpx.MockTransport(portal), dormir=lambda _: None, **opciones)

    monkeypatch.setattr(cli, "ClienteEducado", cliente_falso)
    argumentos = ["fichas", "--portal", "remax", "--datos", str(escenario.datos), "--privado", str(escenario.privado)]
    codigo = cli.main([*argumentos, "--config", str(escenario.config)])
    texto = capsys.readouterr().out
    assert codigo == 0
    assert "Fichas de RE/MAX" in texto
    assert "guardadas: 3 (3 con título, 3 con descripción)" in texto
    assert "Tope del día: 100" in texto
    assert "ficticio" not in texto.lower()
    assert opciones_vistas[0]["min_intervalo"] == 4.0
    assert opciones_vistas[0]["reintentos"] == remax.REINTENTOS  # un 429 no se reintenta
    # Menos de 4 s entre pedidos no se acepta en RE/MAX.
    assert cli.main([*argumentos, "--config", str(escenario.config), "--pausa", "3"]) == 2


# ---- En las derivadas ------------------------------------------------------------------- #


def _consulta(base: Path, sql: str) -> list[dict[str, Any]]:
    with duckdb.connect(str(base), read_only=True) as con:
        cursor = con.execute(sql)
        nombres = [d[0] for d in cursor.description or []]
        return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


def _ficha(id_aviso: str, titulo: str) -> fichas.Ficha:
    return fichas.Ficha(id_aviso=id_aviso, fecha=D[0], titulo=titulo)


def test_el_titulo_de_la_ficha_nombra_el_proyecto_y_se_une_con_c21(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.dia(D[0], [{"id": 1, "encabezado": "Departamento en Edificio Ficticio Uno", "m2_construidos": 60.0}])
    escenario.dia(
        D[0],
        [
            # El mismo edificio que el aviso 1 de C21, ubicado a 100 m por otra oficina (otra unidad).
            {"id": 501, **SIN_TITULO, "norte_m": 100.0, "m2_construidos": 90.0},
            # El mismo nombre a 400 m: otro edificio (o una ubicación mala); no se une.
            {"id": 502, **SIN_TITULO, "norte_m": 400.0},
            # Sin ficha: sin nombre.
            {"id": 503, **SIN_TITULO, "norte_m": -300.0},
        ],
        portal="remax",
    )
    fichas.escribir_dia(
        fichas.ruta_fichas(escenario.privado, D[0], "remax"),
        [
            _ficha("501", "DEPARTAMENTO EN VENTA EDIFICIO FICTICIO UNO"),
            _ficha("502", "Departamento en venta en Condominio Ficticio Uno"),
        ],
    )
    salida = tmp_path / "datos.duckdb"
    resumen = derivar(escenario.datos, escenario.privado, salida, config=escenario.config, cache=None)
    assert resumen.con_ficha == 2
    filas = {(f["portal"], f["id_aviso"]): f for f in _consulta(salida, "select * from avisos_actuales")}
    uno, cerca, lejos, sin = (
        filas[("c21", "1")],
        filas[("remax", "501")],
        filas[("remax", "502")],
        filas[("remax", "503")],
    )
    assert (cerca["nombre_extraido"], cerca["nombre_por"], cerca["nombre_norm"]) == (
        "FICTICIO UNO",
        "regla",
        "ficticio uno",
    )
    assert cerca["encabezado"] == "DEPARTAMENTO EN VENTA EDIFICIO FICTICIO UNO"  # privado, en la base local
    assert cerca["id_proyecto"] == uno["id_proyecto"] is not None
    assert cerca["motivo_union"] == "nombre"
    assert lejos["id_proyecto"] not in (None, uno["id_proyecto"])
    assert (sin["id_proyecto"], sin["motivo_sin_asignar"]) == (None, "sin_nombre")
    proyecto = _consulta(salida, f"select * from proyectos where id_proyecto = '{uno['id_proyecto']}'")[0]
    # El nombre en mayúsculas de RE/MAX no le gana al legible.
    assert (proyecto["nombre"], proyecto["unidades_anunciadas"], proyecto["n_oficinas"]) == ("Ficticio Uno", 2, 2)
    assert proyecto["nombre_repetido_lejos"]

    publica = tmp_path / "publica.duckdb"
    derivar(escenario.datos, escenario.privado, publica, config=escenario.config, cache=None, publico=True)
    with duckdb.connect(str(publica), read_only=True) as con:
        for (tabla,) in con.execute("show tables").fetchall():
            for fila in con.execute(f"select * from {tabla}").fetchall():
                assert not any("EN VENTA" in str(v).upper() for v in fila), tabla


def test_en_un_duplicado_cuenta_el_aviso_que_nombra_el_proyecto(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    unidad = {"dormitorios": 2, "m2_construidos": 80.0, "precio": 100_000.0}
    escenario.dia(
        D[0],
        [
            {"id": 1, **unidad, "encabezado": "Departamento en venta"},
            {
                "id": 2,
                **unidad,
                "encabezado": "Departamento en Edificio Ficticio Dos",
                "norte_m": 30.0,
                "m2_construidos": 95.0,
            },
        ],
    )
    escenario.dia(D[0], [{"id": 501, **unidad, **SIN_TITULO, "norte_m": 10.0, "precio": 101_000.0}], portal="remax")
    fichas.escribir_dia(
        fichas.ruta_fichas(escenario.privado, D[0], "remax"),
        [_ficha("501", "Departamento en Edificio Ficticio Dos")],
    )
    salida = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, salida, config=escenario.config, cache=None)
    filas = {(f["portal"], f["id_aviso"]): f for f in _consulta(salida, "select * from avisos_actuales")}
    # Solo el de RE/MAX nombra el proyecto: cuenta él, y el de C21 queda como su duplicado.
    assert filas[("c21", "1")]["duplicado_de"] == "remax:501"
    assert filas[("remax", "501")]["duplicado_de"] is None
    assert filas[("remax", "501")]["id_proyecto"] == filas[("c21", "2")]["id_proyecto"] is not None
    assert filas[("c21", "1")]["motivo_sin_asignar"] == "duplicado_entre_portales"
