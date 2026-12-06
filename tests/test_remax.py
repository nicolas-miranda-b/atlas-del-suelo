"""RE/MAX sintético: lectura de páginas (HTML e Inertia), saneado, corridas, línea de comandos y humo."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from atlas import almacen, cli, humo, remax
from atlas.captura import Corrida, EstadoCorrida, capturar_remax, resumen_markdown
from atlas.errores import Bloqueada, ErrorFuente, FormaCambiada
from atlas.http import ClienteEducado, PoliticaReintentos
from conftest import HacerCliente
from remax_falso import CODIGO_ASESOR, PERSONALES, ROBOTS_PROHIBE_TODO, VERSION, RemaxFalso, aviso, lote

AHORA = datetime(2026, 12, 5, 10, 17, tzinfo=UTC)
CATALOGO = Path(__file__).resolve().parents[1] / "config" / "fuentes.yaml"


def _pedir(falso: RemaxFalso, url: str, **cabeceras: str) -> httpx.Response:
    pedido = httpx.Request("GET", url, headers=cabeceras)
    respuesta = falso(pedido)
    respuesta.request = pedido
    return respuesta


def _mercado() -> list[dict[str, Any]]:
    return [*lote(0, 95), *lote(200, 41, operacion="alquiler"), *lote(400, 7, operacion="anticretico")]


def _correr(salida: Path, falso: RemaxFalso, hacer_cliente: HacerCliente, **opciones: Any) -> Corrida:
    with hacer_cliente(falso, reintentos=remax.REINTENTOS) as cliente:
        return capturar_remax(salida, cliente, version_codigo="prueba", ahora=lambda: AHORA, progreso=False, **opciones)


def _sin_personales(texto: str) -> None:
    for valor in PERSONALES.values():
        assert valor not in texto


# ---- Una página ------------------------------------------------------------------- #


def test_pagina_normal_en_html() -> None:
    pagina = remax.interpretar(_pedir(RemaxFalso(lote(0, 45)), remax.url_listado("venta", 1)), 1)
    assert (pagina.total, pagina.ultima, len(pagina.avisos), pagina.version) == (45, 3, 20, VERSION)
    # Pedida por fecha de alta ascendente («Más antiguas» en el buscador).
    altas = [a["date_of_listing"] for a in pagina.avisos]
    assert altas == sorted(altas)


def test_la_url_pide_el_orden_por_fecha_de_alta() -> None:
    assert remax.url_listado("alquiler", 7) == "https://remax.bo/search/alquiler?order%5B0%5D=4&page=7"


def test_pagina_por_inertia_con_recarga_parcial() -> None:
    falso = RemaxFalso(lote(0, 45))
    respuesta = _pedir(falso, remax.url_listado("venta", 2), **remax.cabeceras_inertia(VERSION))
    assert respuesta.headers["content-type"] == "application/json"
    assert set(respuesta.json()["props"]) == {"errors", "listingsData"}
    pagina = remax.interpretar(respuesta, 2)
    assert (pagina.total, len(pagina.avisos)) == (45, 20)


def test_ultima_pagina_trae_el_resto() -> None:
    pagina = remax.interpretar(_pedir(RemaxFalso(lote(0, 45)), remax.url_listado("venta", 3)), 3)
    assert len(pagina.avisos) == 5


def test_pagina_fuera_de_rango_viene_vacia() -> None:
    pagina = remax.interpretar(_pedir(RemaxFalso(lote(0, 45)), remax.url_listado("venta", 9)), 9)
    assert (pagina.total, pagina.ultima, pagina.avisos) == (45, 3, [])


def test_operacion_sin_avisos() -> None:
    pagina = remax.interpretar(_pedir(RemaxFalso(lote(0, 5)), remax.url_listado("anticretico", 1)), 1)
    assert (pagina.total, pagina.ultima, pagina.avisos) == (0, 1, [])


def _html(texto: str) -> httpx.Response:
    respuesta = httpx.Response(200, text=texto, headers={"content-type": "text/html; charset=UTF-8"})
    respuesta.request = httpx.Request("GET", remax.url_listado("venta", 1))
    return respuesta


def test_html_sin_data_page_es_cambio_de_forma() -> None:
    with pytest.raises(FormaCambiada, match="data-page"):
        remax.interpretar(_html("<html><body><div id='app'></div></body></html>"), 1)


def test_data_page_ilegible_es_cambio_de_forma() -> None:
    with pytest.raises(FormaCambiada, match="JSON"):
        remax.interpretar(_html('<div data-page="{no es json"></div>'), 1)


@pytest.mark.parametrize(
    ("cambio", "mensaje"),
    [
        (lambda o: {**o, "component": "Otra/Pagina"}, "buscador"),
        (lambda o: {k: v for k, v in o.items() if k != "props"}, "props"),
        (lambda o: {**o, "props": {**o["props"], "listingsData": {"data": []}}}, "listingsData"),
        (
            lambda o: {**o, "props": {**o["props"], "listingsData": {**o["props"]["listingsData"], "last_page": 7}}},
            "cuadra",
        ),
        (
            lambda o: {**o, "props": {**o["props"], "listingsData": {**o["props"]["listingsData"], "total": "45"}}},
            "entero",
        ),
    ],
)
def test_pagina_con_otra_forma(cambio: Any, mensaje: str) -> None:
    falso = RemaxFalso(lote(0, 45), alterar_pagina=cambio)
    with pytest.raises(FormaCambiada, match=mensaje):
        remax.interpretar(_pedir(falso, remax.url_listado("venta", 1)), 1)


def test_aviso_sin_campos_marcador() -> None:
    def sin_precio(a: dict[str, Any]) -> dict[str, Any]:
        a.pop("price")
        return a

    with pytest.raises(FormaCambiada, match="aviso"):
        remax.interpretar(_pedir(RemaxFalso(lote(0, 3), alterar=sin_precio), remax.url_listado("venta", 1)), 1)


def test_otra_pagina_que_la_pedida() -> None:
    respuesta = _pedir(RemaxFalso(lote(0, 45)), remax.url_listado("venta", 2))
    with pytest.raises(FormaCambiada, match="página 3"):
        remax.interpretar(respuesta, 3)


def test_429_detiene_como_bloqueo_y_500_es_error() -> None:
    respuesta = httpx.Response(429, text="lento", request=httpx.Request("GET", remax.url_listado("venta", 1)))
    with pytest.raises(Bloqueada, match="429") as error:
        remax.interpretar(respuesta, 1)
    assert error.value.estado_http == 429
    respuesta = httpx.Response(500, text="x", request=httpx.Request("GET", remax.url_listado("venta", 1)))
    with pytest.raises(ErrorFuente):
        remax.interpretar(respuesta, 1)


# ---- Saneado ---------------------------------------------------------------------- #


def test_saneado_deja_solo_la_lista_blanca() -> None:
    saneador = remax.saneador()
    limpio = saneador.sanear(aviso(1))
    texto = json.dumps(limpio, ensure_ascii=False)
    _sin_personales(texto)
    for campo in ("MLSID", "presentation_agent", "multimedias", "default_imagen", "agent_id"):
        assert campo not in limpio
    # El slug pasa (es el enlace a la ficha) y lleva el código MLS; fuera del slug, el código no aparece.
    assert limpio["slug"] == f"venta-departamento-ciudad-inventada-zona-inventada-{CODIGO_ASESOR}-1"
    assert CODIGO_ASESOR not in json.dumps({k: v for k, v in limpio.items() if k != "slug"})
    assert limpio["agent"] == {"office": {"id": 7, "office_id": 999000, "name": "Oficina Inventada"}}
    assert limpio["location"]["first_address"] == "Calle Inventada 1"
    assert set(limpio["price"]) == {"amount", "currency_id", "price_in_dollars", "exchange_rate_amount", "updated_at"}
    assert saneador.descartados == {}


def test_un_campo_personal_nuevo_no_pasa_y_se_cuenta() -> None:
    saneador = remax.saneador()
    crudo = aviso(1)
    crudo["agent_phone"] = "70000009"
    crudo["agent"]["office"]["phone_number"] = "70000008"
    crudo["agent"]["office"]["manager"] = {"name": "Gerente Inventado"}
    crudo["location"]["owner_name"] = "Dueño Inventado"
    crudo["price"]["amount"] = {"valor": 1}
    limpio = saneador.sanear(crudo)
    texto = json.dumps(limpio, ensure_ascii=False)
    for valor in ("70000009", "70000008", "Gerente Inventado", "Dueño Inventado"):
        assert valor not in texto
    assert saneador.descartados == {
        "agent_phone": 1,
        "agent.office.phone_number": 1,
        "agent.office.manager": 1,
        "location.owner_name": 1,
        "price.amount (forma)": 1,
    }


def test_las_calles_pierden_telefonos_y_correos() -> None:
    crudo = aviso(1)
    crudo["location"]["second_address"] = "Frente al parque, llamar al 70012345 o a alguien@ejemplo.invalid"
    limpio = remax.saneador().sanear(crudo)
    assert limpio["location"]["second_address"] == "Frente al parque, llamar al o a"


# ---- Corridas --------------------------------------------------------------------- #


def test_corrida_completa_de_las_tres_operaciones(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado())
    corrida = _correr(tmp_path, falso, hacer_cliente)

    assert corrida.estado is EstadoCorrida.OK
    assert corrida.completa
    venta, alquiler, anticretico = corrida.operaciones
    # Cada operación: la página 1, de la última a la 2 y la 1 otra vez (una sola página: se lee una vez).
    assert (venta["total_declarado"], venta["avisos_vistos"], venta["paginas_leidas"]) == (95, 95, 6)
    assert (alquiler["total_declarado"], alquiler["paginas_leidas"]) == (41, 4)
    assert (anticretico["total_declarado"], anticretico["paginas_leidas"]) == (7, 1)
    paginas = [int(p.rsplit("page=", 1)[1]) for p in falso.pedidos if "/search/venta" in p]
    assert paginas == [1, 5, 4, 3, 2, 1]
    # robots.txt + 11 páginas; solo la primera en HTML, las demás por Inertia con recarga parcial.
    assert corrida.pedidos_http == 12
    assert falso.inertia == [(False, False)] + [(True, True)] * 10
    # Todas las páginas (también las que arma el lector al paginar) piden el orden por fecha de alta.
    assert falso.ordenes == ["4"] * 11
    assert [(op["filas_repetidas"], op["copresentados"]) for op in corrida.operaciones] == [(0, 0)] * 3
    assert "| 0 (0) |" in resumen_markdown(corrida)

    avisos = almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "remax", corrida.fecha))
    assert len(avisos) == 143
    assert {a["_operacion"] for a in avisos} == {"venta", "alquiler", "anticretico"}
    assert all(a["_fotos"] == 3 for a in avisos)
    _sin_personales(json.dumps(avisos, ensure_ascii=False))
    filas = almacen.leer_corridas(tmp_path, corrida.fecha)
    assert [(f["portal"], f["estado"], f["campos_descartados"]) for f in filas] == [("remax", "ok", [])]


def test_version_nueva_a_mitad_de_camino_se_recarga_en_html(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), cambiar_version_en=3)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.OK
    assert corrida.pedidos_http == 13  # el 409 y su repetición en HTML
    assert falso.inertia[2:4] == [(True, True), (False, False)]
    assert all(es for es, _ in falso.inertia[4:])


def test_corrida_incompleta_si_faltan_avisos_declarados(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    corrida = _correr(tmp_path, RemaxFalso(_mercado(), declarar_de_mas={"venta": 12}), hacer_cliente)
    assert corrida.estado is EstadoCorrida.PARCIAL
    venta = corrida.operaciones[0]
    assert (venta["total_declarado"], venta["avisos_vistos"], venta["completa"]) == (107, 95, False)
    # La página que el total declara de más vino vacía: se pidió y no rompió nada.
    assert venta["paginas_leidas"] == venta["paginas_esperadas"] == 7


def test_desafio_detiene_y_queda_bloqueada(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), desafio_desde=3)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.BLOQUEADA
    assert "desafío" in corrida.detalle
    assert falso.pedidos_de_listado == 3
    assert corrida.avisos_vistos == 35  # la página 1 y la 5 (la última), antes del desafío
    assert corrida.particion_escrita


def test_429_detiene_sin_reintentar(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), estado_desde=(2, 429))
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.BLOQUEADA
    assert "429" in corrida.detalle
    assert falso.pedidos_de_listado == 2  # ni un reintento
    assert not corrida.completa


def test_un_500_se_reintenta_y_despues_es_error(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), estado_desde=(2, 503))
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.ERROR
    assert falso.pedidos_de_listado == 1 + remax.REINTENTOS.max_intentos


def test_robots_que_prohibe_no_pide_el_listado(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), robots=ROBOTS_PROHIBE_TODO)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.BLOQUEADA
    assert falso.pedidos_de_listado == 0
    assert not almacen.ruta_avisos(tmp_path, "remax", corrida.fecha).exists()


def test_cambio_de_forma_es_error(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado(), alterar_pagina=lambda o: {**o, "component": "Mantenimiento"})
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.ERROR
    assert "FormaCambiada" in corrida.detalle


def test_campo_nuevo_se_cuenta_en_la_corrida(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(lote(0, 30), alterar=lambda a: a | {"owner_phone": "70000007"})
    corrida = _correr(tmp_path, falso, hacer_cliente)
    assert corrida.estado is EstadoCorrida.OK
    assert corrida.campos_descartados == {"owner_phone": 30}
    assert "owner_phone" in resumen_markdown(corrida)
    assert "70000007" not in json.dumps(almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "remax", corrida.fecha)))


def test_max_paginas_corta_y_queda_parcial(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    falso = RemaxFalso(_mercado())
    corrida = _correr(tmp_path, falso, hacer_cliente, max_paginas=1)
    assert corrida.estado is EstadoCorrida.PARCIAL
    assert falso.pedidos_de_listado == 3
    assert [op["truncada"] for op in corrida.operaciones] == [True, True, False]


def test_el_listado_que_crece_durante_la_corrida_se_lee_hasta_el_final(
    tmp_path: Path, hacer_cliente: HacerCliente
) -> None:
    avisos = lote(0, 40)
    falso = RemaxFalso(avisos)
    original = falso.objeto_pagina

    def crece(operacion: str, pagina: int, orden: str | None = "4") -> dict[str, Any]:
        if operacion == "venta" and pagina >= 2 and len(falso.avisos) == 40:
            falso.avisos.append(aviso(999))  # entra un aviso nuevo: va al final (la fecha de alta más reciente)
        return original(operacion, pagina, orden)

    falso.objeto_pagina = crece  # type: ignore[method-assign]
    corrida = _correr(tmp_path, falso, hacer_cliente)
    venta = corrida.operaciones[0]
    # 1, 2 (ya dice que hay 3), 3 (la nueva, al final) y la 1 otra vez.
    assert (venta["paginas_esperadas"], venta["paginas_leidas"], venta["avisos_vistos"]) == (4, 4, 41)
    assert corrida.completa


# ---- Línea de comandos y humo ------------------------------------------------------------ #


def _cliente_falso(monkeypatch: pytest.MonkeyPatch, manejador: Any) -> list[dict[str, Any]]:
    creados: list[dict[str, Any]] = []

    def fabrica(**opciones: Any) -> ClienteEducado:
        creados.append(opciones)
        return ClienteEducado(transport=httpx.MockTransport(manejador), dormir=lambda _: None, **opciones)

    monkeypatch.setattr(cli, "ClienteEducado", fabrica)
    return creados


def test_cli_capturar_remax_imprime_conteos_y_nunca_avisos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    creados = _cliente_falso(monkeypatch, RemaxFalso(_mercado()))
    resumen, salidas = tmp_path / "resumen.md", tmp_path / "salidas.txt"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumen))
    monkeypatch.setenv("GITHUB_OUTPUT", str(salidas))

    argumentos = ["capturar", "--portal", "remax", "--salida", str(tmp_path / "crudo"), "--fuentes", str(CATALOGO)]
    assert cli.main(argumentos) == 0

    salida = capsys.readouterr().out
    assert "Captura remax" in salida
    assert "**ok**" in salida
    for texto in (salida, resumen.read_text(encoding="utf-8")):
        assert "nventad" not in texto
        _sin_personales(texto)
        assert "500001" not in texto
    assert salidas.read_text(encoding="utf-8") == "estado=ok\n"
    # Pausa de RE/MAX por omisión y sin reintentos ante un 429.
    assert creados[0]["min_intervalo"] == remax.PAUSA
    assert 429 not in creados[0]["reintentos"].estados


def test_cli_estado_hoy_de_remax(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["estado-hoy", "--portal", "remax", "--salida", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == "falta"


def _humo(manejador: Any) -> tuple[list[humo.Fila], bool]:
    cliente = ClienteEducado(
        transport=httpx.MockTransport(manejador), dormir=lambda _: None, reintentos=PoliticaReintentos(max_intentos=1)
    )
    with cliente:
        return humo.correr(cliente, "remax")


def test_humo_remax_pasa_con_dos_pedidos() -> None:
    falso = RemaxFalso(_mercado())
    filas, paso = _humo(falso)
    assert paso
    assert falso.pedidos == ["https://remax.bo/robots.txt", "https://remax.bo/search/venta?order%5B0%5D=4&page=1"]
    texto = humo.markdown(filas, paso, "remax")
    assert "RE/MAX" in texto
    assert "total declarado = 95" in texto
    assert "nventad" not in texto


def test_humo_remax_con_desafio_no_pasa() -> None:
    filas, paso = _humo(RemaxFalso(_mercado(), desafio_desde=1))
    assert not paso
    assert filas[-1].desafio


# ---- Filas repetidas: copresentaciones y deriva del orden ------------------------------------ #


def test_un_aviso_copresentado_cuenta_para_el_total_y_no_se_duplica(
    tmp_path: Path, hacer_cliente: HacerCliente
) -> None:
    # El sitio cuenta filas: tres avisos con dos presentaciones suman 98 filas de venta para 95 avisos.
    falso = RemaxFalso(_mercado(), copresentados=frozenset({500_003, 500_019, 500_060}))
    corrida = _correr(tmp_path, falso, hacer_cliente)
    venta = corrida.operaciones[0]
    assert (venta["total_declarado"], venta["avisos_vistos"]) == (98, 95)
    assert (venta["filas_repetidas"], venta["copresentados"], venta["completa"]) == (3, 3, True)
    assert corrida.estado is EstadoCorrida.OK
    assert "| 3 (3) |" in resumen_markdown(corrida)
    # Lo único que distingue una copresentación (el asesor) nunca llega al crudo.
    avisos = almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "remax", corrida.fecha))
    assert len(avisos) == 143
    assert "9002" not in json.dumps(avisos)


def test_la_deriva_del_orden_se_cuenta_y_deja_la_corrida_parcial(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    # En las páginas 2 y 4 el orden se corrió: se repite una fila de la página anterior y otra no se ve.
    falso = RemaxFalso(_mercado(), deriva=frozenset({("venta", 2), ("venta", 4)}))
    corrida = _correr(tmp_path, falso, hacer_cliente)
    venta = corrida.operaciones[0]
    assert (venta["total_declarado"], venta["avisos_vistos"]) == (95, 93)
    assert (venta["filas_repetidas"], venta["copresentados"]) == (2, 0)
    # Dentro de la tolerancia (3): la corrida queda completa, pero el diagnóstico lo muestra.
    assert venta["completa"]
    assert "| 2 (0) |" in resumen_markdown(corrida)
    fila = almacen.leer_corridas(tmp_path, corrida.fecha)[0]
    assert [(o["operacion"], o["filas_repetidas"], o["copresentados"]) for o in fila["operaciones"]] == [
        ("venta", 2, 0),
        ("alquiler", 0, 0),
        ("anticretico", 0, 0),
    ]


def test_deriva_grande_deja_la_corrida_parcial(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    # 200 avisos de venta (tolerancia 3) y el orden corrido en cuatro páginas.
    deriva = frozenset(("venta", p) for p in (2, 4, 6, 8))
    corrida = _correr(tmp_path, RemaxFalso(lote(0, 200), deriva=deriva), hacer_cliente)
    venta = corrida.operaciones[0]
    assert (venta["avisos_vistos"], venta["filas_repetidas"], venta["completa"]) == (196, 4, False)
    assert corrida.estado is EstadoCorrida.PARCIAL


def test_las_corridas_viejas_sin_el_diagnostico_se_siguen_leyendo(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    """Las columnas nuevas de `operaciones` son aditivas: un archivo de corridas de antes se lee y se amplía."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    operaciones = almacen.ESQUEMA_CORRIDAS.field("operaciones").type.value_type
    vieja = pa.struct([c for c in operaciones if c.name not in ("filas_repetidas", "copresentados")])
    esquema = pa.schema(
        [pa.field("operaciones", pa.list_(vieja)) if f.name == "operaciones" else f for f in almacen.ESQUEMA_CORRIDAS]
    )
    fila = dict.fromkeys(esquema.names) | {
        "corrida_id": "vieja",
        "portal": "c21",
        "fecha": AHORA.date(),
        "inicio": AHORA,
        "fin": AHORA,
        "estado": "ok",
        "completa": True,
        "particion_escrita": False,
        "campos_descartados": [],
        "operaciones": [{"operacion": "venta", "total_declarado": 1, "avisos_vistos": 1}],
    }
    ruta = almacen.ruta_corridas(tmp_path, AHORA.date())
    ruta.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([fila], schema=esquema), ruta)

    corrida = _correr(tmp_path, RemaxFalso(_mercado()), hacer_cliente)
    filas = almacen.leer_corridas(tmp_path, corrida.fecha)
    assert [f["corrida_id"] for f in filas][:1] == ["vieja"]
    assert filas[0]["operaciones"][0]["filas_repetidas"] is None
    assert filas[1]["operaciones"][0]["filas_repetidas"] == 0


# ---- Bajas y altas durante la corrida: por qué se lee de la última página a la primera -------- #

#: Avisos de venta que se dan de baja, uno antes de cada pedido de listado a partir del segundo: uno en
#: cada página (las posiciones 3, 25, 47, 66 y 88 en el orden por fecha de alta).
BAJAS = (500_003, 500_025, 500_047, 500_066, 500_088)


def _cambio_del_mercado(avisos: list[dict[str, Any]], n: int) -> None:
    """Antes del pedido n (desde el 2): una baja de `BAJAS`; antes del 3, además, un alta (va al final)."""
    if 2 <= n < 2 + len(BAJAS):
        avisos[:] = [a for a in avisos if a["id"] != BAJAS[n - 2]]
    if n == 3:
        avisos.append(aviso(900, alta=date(2026, 12, 5)))


def _leer_en_orden(falso: RemaxFalso, paginas: list[int]) -> set[int]:
    """Lo que verían otros recorridos (las páginas en este orden) con el mismo mercado cambiante."""
    vistos: set[int] = set()
    for n, pagina in enumerate(paginas, start=1):
        assert falso.cambio is not None
        falso.cambio(falso.avisos, n)
        vistos |= {a["id"] for a in falso.objeto_pagina("venta", pagina)["props"]["listingsData"]["data"]}
    return vistos


def test_leyendo_hacia_atras_las_bajas_no_hacen_perder_avisos(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    originales = lote(0, 100)
    sobrevivientes = {a["id"] for a in originales} - set(BAJAS)

    # La lectura directa pierde un aviso por cada baja en una página ya leída: el que pasa de la página
    # siguiente (todavía sin leer) a la que se acaba de leer. Con las bajas acumuladas, uno por página.
    adelante = _leer_en_orden(RemaxFalso([dict(a) for a in originales], cambio=_cambio_del_mercado), [1, 2, 3, 4, 5])
    assert sobrevivientes - adelante == {500_020, 500_041, 500_062, 500_083}
    # Hacia atrás sin volver a la página 1, solo se pierde el que la baja de la página 1 pasó de la 2 a la 1.
    atras = _leer_en_orden(RemaxFalso([dict(a) for a in originales], cambio=_cambio_del_mercado), [1, 5, 4, 3, 2])
    assert sobrevivientes - atras == {500_020}

    # La del lector (1, última…2, las nuevas al final, 1 otra vez) los ve todos.
    falso = RemaxFalso([dict(a) for a in originales], cambio=_cambio_del_mercado)
    corrida = _correr(tmp_path, falso, hacer_cliente)
    avisos = almacen.leer_avisos(almacen.ruta_avisos(tmp_path, "remax", corrida.fecha))
    vistos = {a["id"] for a in avisos}
    assert sobrevivientes <= vistos
    venta = corrida.operaciones[0]
    assert venta["completa"]
    # Lo que se corrió hacia páginas sin leer se vio dos veces: repetidas inofensivas, sin copresentaciones.
    assert venta["filas_repetidas"] > 0
    assert venta["copresentados"] == 0
    paginas = [int(p.rsplit("page=", 1)[1]) for p in falso.pedidos if "/search/venta" in p]
    assert paginas == [1, 5, 4, 3, 2, 1]
