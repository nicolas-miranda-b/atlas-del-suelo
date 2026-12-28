"""Derivadas con capas sintéticas: retiro, tipo de cambio, dormitorios, proyectos, oferta y versión pública."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from atlas import cli, fichas
from atlas.derivar import COLUMNAS_PRIVADAS, TODAS_PRIVADAS, ciclo, derivar, dormitorios_corregidos
from atlas.lector import Lectura
from datos_falsos import LAT0, Escenario

D = [date(2026, 12, 1) + timedelta(days=i) for i in range(10)]


def _consulta(base: Path, sql: str) -> list[dict[str, Any]]:
    with duckdb.connect(str(base), read_only=True) as con:
        cursor = con.execute(sql)
        nombres = [d[0] for d in cursor.description or []]
        return [dict(zip(nombres, fila, strict=True)) for fila in cursor.fetchall()]


def _aviso(base: Path, id_aviso: str) -> dict[str, Any]:
    filas = _consulta(base, f"select * from avisos_actuales where id_aviso = '{id_aviso}'")
    assert len(filas) == 1
    return filas[0]


def _derivar(escenario: Escenario, salida: Path, **opciones: Any) -> Any:
    return derivar(escenario.datos, escenario.privado, salida, config=escenario.config, cache=None, **opciones)


# ---- Ciclo de vida ------------------------------------------------------------------ #


def test_retiro_a_las_tres_corridas_completas() -> None:
    assert ciclo([D[0]], [D[0], D[1], D[2]]).estado == "ausente"
    retirado = ciclo([D[0]], [D[0], D[1], D[2], D[3]])
    assert (retirado.estado, retirado.fecha_retiro, retirado.completas_sin_ver) == ("retirado", D[3], 3)


def test_una_corrida_incompleta_no_cuenta_como_ausencia(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": 1}, {"id": 2}])
    escenario.dia(D[1], [{"id": 2}])
    escenario.dia(D[2], [{"id": 2}], completa=False)
    escenario.dia(D[3], [{"id": 2}])
    salida = tmp_path / "datos.duckdb"

    _derivar(escenario, salida)
    uno = _aviso(salida, "1")
    assert (uno["estado"], uno["completas_sin_ver"], uno["fecha_retiro"]) == ("ausente", 2, None)

    escenario.dia(D[4], [{"id": 2}], completa=False)
    _derivar(escenario, salida)
    assert _aviso(salida, "1")["estado"] == "ausente"

    escenario.dia(D[5], [{"id": 2}])
    _derivar(escenario, salida)
    uno = _aviso(salida, "1")
    assert (uno["estado"], uno["fecha_retiro"], uno["ultima_vez"]) == ("retirado", D[5], D[0])
    dos = _aviso(salida, "2")
    assert (dos["estado"], dos["en_ultima_completa"], dos["dias_visto"]) == ("activo", True, 6)


def test_un_ultimo_dia_incompleto_no_vuelve_ausente_lo_que_no_leyo(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": 1}, {"id": 2}, {"id": 3}])
    escenario.dia(D[1], [{"id": 1}, {"id": 2}])
    # La corrida de D[2] se corta: lee el aviso 1 y uno nuevo, y no llega al 2.
    escenario.dia(D[2], [{"id": 1}, {"id": 4}], completa=False)
    salida = tmp_path / "datos.duckdb"
    resumen = _derivar(escenario, salida)
    assert {i: _aviso(salida, i)["estado"] for i in "1234"} == {
        "1": "activo",
        "2": "activo",  # estaba en la última completa
        "3": "ausente",  # ya faltaba en la última completa
        "4": "activo",  # la incompleta sí prueba que está publicado
    }
    assert resumen.estados == {"activo": 3, "ausente": 1}
    dos = _aviso(salida, "2")
    assert (dos["en_ultima_completa"], dos["completas_sin_ver"], dos["ultima_vez"]) == (True, 0, D[1])


def test_un_portal_incompleto_no_mira_las_corridas_del_otro(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": 1}, {"id": 2}])
    escenario.dia(D[0], [{"id": 8}], portal="remax")
    escenario.dia(D[1], [{"id": 1}], completa=False)
    escenario.dia(D[1], [{"id": 9}], portal="remax")
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    assert {i: _aviso(salida, i)["estado"] for i in "1289"} == {
        "1": "activo",
        "2": "activo",
        "8": "ausente",
        "9": "activo",
    }


def test_un_aviso_que_vuelve_abre_otro_episodio(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    for i in range(6):
        escenario.dia(D[i], [{"id": 9}] + ([{"id": 1}] if i in (0, 5) else []))
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    episodios = _consulta(salida, "select * from episodios where id_aviso = '1' order by episodio")
    assert [(e["inicio"], e["fin"], e["retirado"], e["fecha_retiro"]) for e in episodios] == [
        (D[0], D[0], True, D[3]),
        (D[5], D[5], False, None),
    ]
    assert _aviso(salida, "1")["estado"] == "activo"


# ---- Precio, tipo de cambio y banderas ------------------------------------------------ #


def test_conversion_a_usd_con_el_tipo_de_cambio_del_dia(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.tipo_cambio({D[0]: 10.0, D[2]: 12.5})
    bob = {"id": 1, "moneda": "BOB", "precio": 1_000_000.0, "m2_construidos": 80.0}
    escenario.dia(D[0], [bob])
    escenario.dia(D[1], [{**bob, "precio": 900_000.0}])
    escenario.dia(D[3], [{**bob, "precio": 900_000.0}])
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)

    aviso = _aviso(salida, "1")
    # Último día visto: D[3]; el último tipo de cambio publicado en o antes de ese día es el de D[2].
    assert (aviso["fecha_tc"], aviso["bob_por_usd"], aviso["precio_usd"]) == (D[2], 12.5, 72_000.0)
    assert aviso["usd_m2"] == 900.0
    historial = _consulta(salida, "select * from historial_precios where id_aviso = '1' order by fecha")
    assert [(h["fecha"], h["evento"], h["precio_usd"]) for h in historial] == [
        (D[0], "primero", 100_000.0),
        (D[1], "baja", 90_000.0),  # el de D[0] (10,0): D[1] no tiene cotización propia
    ]
    assert historial[1]["variacion_pct"] == -10.0


def test_banderas_de_moneda_y_terreno(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.tipo_cambio({D[0]: 10.0})
    escenario.dia(
        D[0],
        [
            # 60.000 «Bs» por 50 m² serían 120 USD/m²: es un precio en dólares mal rotulado.
            {"id": 1, "moneda": "BOB", "precio": 60_000.0},
            # Un terreno a 30 USD en total: publica el precio por m².
            {"id": 2, "tipo": "terreno", "tipo_portal": "terreno", "precio": 30.0, "m2_terreno": 400.0},
            # 1 USD/m² sin explicación: fuera de rango.
            {"id": 3, "precio": 50.0},
            {"id": 4},
        ],
    )
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = {f["id_aviso"]: f for f in _consulta(salida, "select * from avisos_actuales")}
    assert filas["1"]["bandera_moneda_dudosa"]
    assert filas["2"]["bandera_terreno_usd_m2"]
    assert filas["3"]["bandera_usd_m2_fuera_de_rango"]
    assert [filas[i]["apto_agregados"] for i in "1234"] == [False, False, False, True]


def test_salto_absurdo_no_es_rebaja_ni_alza(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.tipo_cambio({D[0]: 10.0})
    # Un error de tipeo (tres ceros de más) y su corrección; después, una rebaja de verdad.
    escenario.dia(D[0], [{"id": 1, "precio": 80_000.0}])
    escenario.dia(D[1], [{"id": 1, "precio": 80_000_000.0}])
    escenario.dia(D[2], [{"id": 1, "precio": 80_000.0}])
    escenario.dia(D[3], [{"id": 1, "precio": 76_000.0}])
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    historial = _consulta(salida, "select * from historial_precios where id_aviso = '1' order by fecha")
    assert [h["evento"] for h in historial] == ["primero", "salto_absurdo", "salto_absurdo", "baja"]
    assert [h["precio_plausible"] for h in historial] == [True, False, True, True]
    aviso = _aviso(salida, "1")
    # El precio actual es plausible: el aviso sigue en los agregados, con la bandera a la vista.
    assert (aviso["bandera_salto_absurdo"], aviso["apto_agregados"]) == (True, True)


def test_salto_absurdo_sin_rango_queda_fuera_de_los_agregados(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    terreno = {"id": 1, "tipo": "terreno", "tipo_portal": "terreno", "precio": 50_000.0, "m2_terreno": 400.0}
    escenario.dia(D[0], [terreno, {"id": 2, "operacion": "alquiler", "precio": 500.0}])
    escenario.dia(D[1], [{**terreno, "precio": 50_000_000.0}, {"id": 2, "operacion": "alquiler", "precio": 50.0}])
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = {f["id_aviso"]: f for f in _consulta(salida, "select * from avisos_actuales")}
    # Sin un rango que diga cuál de los dos precios es el bueno, el aviso no entra en las medianas.
    for id_aviso in "12":
        assert (filas[id_aviso]["bandera_salto_absurdo"], filas[id_aviso]["apto_agregados"]) == (True, False)
    eventos = _consulta(salida, "select evento from historial_precios where fecha = '2026-12-02'")
    assert sorted(e["evento"] for e in eventos) == ["salto_absurdo", "salto_absurdo"]


def test_la_version_implausible_no_entra_en_la_oferta_del_mes(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    noviembre, diciembre = date(2026, 11, 30), date(2026, 12, 1)
    normales = [{"id": i, "precio": 70_000.0 + 1000 * i} for i in range(5)]
    # El aviso 9 se vio en noviembre con un precio absurdo y se corrigió en diciembre.
    escenario.dia(noviembre, [*normales, {"id": 9, "precio": 75_000_000.0}])
    escenario.dia(diciembre, [*normales, {"id": 9, "precio": 75_000.0}])
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = _consulta(
        salida,
        "select mes, n_avisos, n, usd_m2_p90 from oferta_corredor_mes "
        "where tipo = 'departamento' and dormitorios = 'todos' and etapa = 'todas' order by mes",
    )
    assert [(f["mes"], f["n_avisos"], f["n"]) for f in filas] == [("2026-11", 6, 5), ("2026-12", 6, 6)]
    assert filas[0]["usd_m2_p90"] < 6000


def test_coordenada_compartida_por_tres_oficinas_es_sospechosa(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": i, "id_oficina": str(i), "norte_m": 500.0} for i in (1, 2, 3)] + [{"id": 4}])
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)
    filas = {f["id_aviso"]: f for f in _consulta(salida, "select * from avisos_actuales")}
    assert filas["1"]["motivo_coordenada"] == "compartida_por_oficinas"
    assert not filas["1"]["coordenada_util"]
    assert filas["4"]["coordenada_util"]


# ---- Dormitorios y lectura de títulos ---------------------------------------------------- #


@pytest.mark.parametrize(
    ("portal", "regla", "modelo", "esperado"),
    [
        (1, 0, None, (0, "regla")),  # el título dice monoambiente: manda sobre el 1 del portal
        (1, None, 0, (0, "modelo")),
        (2, 2, None, (2, "portal")),
        (None, 3, None, (3, "regla")),
        (None, None, 2, (2, "modelo")),
        (0, None, None, (0, "portal")),
        (None, None, None, (None, None)),
    ],
)
def test_dormitorios_corregidos(
    portal: int | None, regla: int | None, modelo: int | None, esperado: tuple[int | None, str | None]
) -> None:
    assert dormitorios_corregidos(portal, regla, modelo) == esperado


class LectorFijo:
    """Lector falso que siempre lee el mismo nombre."""

    modelo = "fijo"

    def leer(self, textos: list[str]) -> list[Lectura]:
        return [Lectura(nombre="Cuarzo Azul", etapa="en_obra") for _ in textos]


def test_titulos_reglas_modelo_y_monoambiente(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(
        D[0],
        [
            {"id": 1, "dormitorios": 1, "encabezado": "MONOAMBIENTE EN PREVENTA EDIFICIO LUNARIA"},
            {"id": 2, "dormitorios": None, "encabezado": "Departamento de 2 dormitorios en venta"},
            {"id": 3, "tipo": "terreno", "tipo_portal": "terreno", "encabezado": "Terreno en venta"},
        ],
    )
    salida = tmp_path / "datos.duckdb"

    resumen = _derivar(escenario, salida)
    uno, dos = _aviso(salida, "1"), _aviso(salida, "2")
    assert (uno["dormitorios_portal"], uno["dormitorios"], uno["categoria_dormitorios"]) == (1, 0, "mono")
    assert (uno["nombre_extraido"], uno["etapa"], uno["extraido_por"]) == ("LUNARIA", "preventa", "regla")
    # El 2 no tiene nombre: va al lector, que por omisión es el simulado y no inventa nada.
    assert (dos["dormitorios"], dos["dormitorios_por"], dos["nombre_extraido"]) == (2, "regla", None)
    assert dos["extraido_por"] == "simulado"
    assert (resumen.encabezados_candidatos, resumen.resueltos_por_reglas, resumen.para_el_modelo) == (2, 1, 1)

    _derivar(escenario, salida, lector_llm=LectorFijo())
    dos = _aviso(salida, "2")
    assert (dos["nombre_extraido"], dos["nombre_por"], dos["etapa"], dos["extraido_por"]) == (
        "Cuarzo Azul",
        "modelo",
        "en_obra",
        "modelo",
    )
    assert _aviso(salida, "1")["nombre_por"] == "regla"  # lo que leyó la regla no se pisa


class LectorQueAnota:
    """Lector falso que anota los textos que recibe y no lee nada."""

    modelo = "anota"

    def __init__(self) -> None:
        self.textos: list[str] = []

    def leer(self, textos: list[str]) -> list[Lectura]:
        self.textos.extend(textos)
        return [Lectura() for _ in textos]


def test_la_descripcion_de_la_ficha_completa_lo_que_el_titulo_no_dice(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.dia(
        D[0],
        [
            {"id": 1, "encabezado": "Departamento de 1 dormitorio en venta"},
            {"id": 2, "encabezado": "Departamento en venta", "norte_m": 10.0},
            {"id": 3, "encabezado": "PREVENTA EDIFICIO FICTICIO OCHO, 1 dormitorio", "norte_m": 500.0},
            {"id": 4, "encabezado": "Departamento de 2 dormitorios", "norte_m": -500.0},
        ],
    )
    descripcion = "Edificio Ficticio Uno, en construcción.\nEntrega marzo 2028. Torre de 18 pisos."
    fichas.escribir_dia(
        fichas.ruta_fichas(escenario.privado, D[0]),
        [
            fichas.Ficha(id_aviso="1", fecha=D[0], descripcion=descripcion),
            fichas.Ficha(id_aviso="2", fecha=D[0], descripcion=descripcion),
            # El título dice preventa y su nombre: manda sobre la descripción.
            fichas.Ficha(id_aviso="3", fecha=D[0], descripcion=descripcion, pisos_edificio=12),
        ],
    )
    salida = tmp_path / "datos.duckdb"
    anota = LectorQueAnota()
    resumen = _derivar(escenario, salida, lector_llm=anota)
    uno, tres = _aviso(salida, "1"), _aviso(salida, "3")
    assert (uno["nombre_extraido"], uno["nombre_por"]) == ("Ficticio Uno", "ficha")
    assert (uno["etapa"], uno["etapa_por"]) == ("en_obra", "ficha")
    assert (uno["entrega_anio"], uno["entrega_mes"], uno["entrega_por"]) == (2028, 3, "ficha")
    assert (uno["pisos"], uno["pisos_por"], uno["ficha_fecha"]) == (18, "ficha", D[0])
    assert (tres["nombre_extraido"], tres["etapa"], tres["etapa_por"]) == ("FICTICIO OCHO", "preventa", "regla")
    assert (tres["entrega_por"], tres["pisos"]) == ("ficha", 12)  # el dato de la ficha manda sobre su texto
    assert resumen.con_ficha == 3
    # Solo el 4 (sin nombre en el título ni ficha) va al modelo, y sin descripción.
    assert anota.textos == ["Departamento de 2 dormitorios"]

    proyecto = _consulta(salida, "select * from proyectos where nombre = 'Ficticio Uno'")[0]
    assert (proyecto["etapa_fuente"], proyecto["entrega_fuente"], proyecto["pisos"], proyecto["pisos_fuente"]) == (
        "ficha",
        "ficha",
        18,
        "ficha",
    )
    assert proyecto["unidades_anunciadas"] == 2


def test_al_modelo_va_el_titulo_con_la_descripcion(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": 1, "encabezado": "Departamento en venta", "dormitorios": None}])
    fichas.escribir_dia(
        fichas.ruta_fichas(escenario.privado, D[0]),
        [fichas.Ficha(id_aviso="1", fecha=D[0], descripcion="Lindo departamento. Llamar al 70000123.")],
    )
    anota = LectorQueAnota()
    _derivar(escenario, tmp_path / "datos.duckdb", lector_llm=anota)
    assert anota.textos == ["Título: Departamento en venta\nDescripción: Lindo departamento. Llamar al ."]


def test_tope_del_lector_deja_pendientes(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.dia(D[0], [{"id": i, "encabezado": f"Departamento inventado número {i}"} for i in range(30)])
    salida = tmp_path / "datos.duckdb"
    resumen = _derivar(escenario, salida, lector_llm=LectorFijo(), tope_llamadas=1)
    assert resumen.lectura is not None
    assert (resumen.lectura.llamadas, resumen.lectura.leidos, resumen.lectura.pendientes) == (1, 20, 10)
    pendientes = _consulta(salida, "select count(*) as n from avisos_actuales where lectura_pendiente")
    assert pendientes[0]["n"] == 10


# ---- Proyectos y corredores ----------------------------------------------------------- #


def test_proyectos_y_corredor(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa", lado_m=2000)
    escenario.dia(
        D[0],
        [
            {"id": 1, "encabezado": "Preventa Edificio Lunaria, 1 dormitorio", "id_oficina": "1"},
            {
                "id": 2,
                "encabezado": "Departamento en Edificio Lunaria",
                "dormitorios": 2,
                "norte_m": 15.0,
                "id_oficina": "2",
                "m2_construidos": 75.0,
            },
            {"id": 3, "encabezado": "Departamento en Torre Cuarzo Azul", "norte_m": 25.0},
            {"id": 4, "encabezado": "Departamento en venta", "este_m": 5000.0},  # fuera del corredor
            {"id": 5, "encabezado": "Edificio Lunaria", "calidad_geo": "sin_coordenada"},
        ],
    )
    salida = tmp_path / "datos.duckdb"
    resumen = _derivar(escenario, salida)

    filas = {f["id_aviso"]: f for f in _consulta(salida, "select * from avisos_actuales")}
    assert [(filas[i]["corredor"], filas[i]["corredor_por"]) for i in "1245"] == [
        ("alfa", "poligono"),
        ("alfa", "poligono"),
        (None, None),
        ("alfa", "etiqueta"),
    ]
    proyectos = {p["nombre_norm"]: p for p in _consulta(salida, "select * from proyectos")}
    assert set(proyectos) == {"lunaria", "cuarzo azul"}
    lunaria = proyectos["lunaria"]
    assert (lunaria["unidades_anunciadas"], lunaria["unidades_disponibles"], lunaria["n_oficinas"]) == (2, 2, 2)
    assert (lunaria["etapa"], lunaria["etapa_fuente"], lunaria["corredor"]) == ("preventa", "encabezado", "alfa")
    assert lunaria["tipologias"] == "1: 1 · 2: 1"
    assert filas["5"]["motivo_sin_asignar"] == "coordenada_sospechosa"
    assert filas["4"]["motivo_sin_asignar"] == "sin_nombre"
    unidades = _consulta(salida, f"select * from unidades_proyecto where id_proyecto = '{lunaria['id_proyecto']}'")
    assert sorted(u["id_aviso"] for u in unidades) == ["1", "2"]
    assert resumen.proyectos_por_corredor == {"alfa": 2}


def test_oferta_oculta_las_cifras_con_menos_de_cinco(tmp_path: Path) -> None:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    avisos = [{"id": i, "precio": 70_000.0 + 1000 * i, "dormitorios": 1} for i in range(6)]
    avisos += [{"id": 10 + i, "precio": 120_000.0, "dormitorios": 2, "m2_construidos": 80.0} for i in range(2)]
    escenario.dia(D[0], avisos)
    salida = tmp_path / "datos.duckdb"
    _derivar(escenario, salida)

    filas = _consulta(salida, "select * from oferta_corredor_mes where operacion = 'venta' and tipo = 'departamento'")
    por_segmento = {(f["dormitorios"], f["etapa"]): f for f in filas}
    total = por_segmento[("todos", "todas")]
    assert (total["n"], total["oculto"], total["mes"], total["fecha_corte"]) == (8, False, "2026-12", D[0])
    assert total["usd_m2_mediana"] is not None
    assert total["usd_m2_p10"] <= total["usd_m2_mediana"] <= total["usd_m2_p90"]
    uno = por_segmento[("1", "todas")]
    assert (uno["n"], uno["oculto"], uno["participacion"]) == (6, False, 0.75)
    assert uno["usd_m2_mediana"] == pytest.approx((72_000 + 73_000) / 2 / 50)
    dos = por_segmento[("2", "todas")]
    assert (dos["n"], dos["oculto"], dos["usd_m2_mediana"], dos["precio_usd_mediana"]) == (2, True, None, None)
    assert dos["participacion"] == 0.25


# ---- Versión pública, meta, determinismo y CLI ----------------------------------------- #

ENCABEZADO_SECRETO = "Departamento con título secreto inventado Edificio Lunaria"


def _escenario_completo(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.tipo_cambio({D[0]: 10.0})
    escenario.dia(
        D[0],
        [
            {"id": 1, "encabezado": ENCABEZADO_SECRETO, "nombre_oficina": "Oficina Secreta Inventada"},
            {"id": 2, "encabezado": ENCABEZADO_SECRETO, "norte_m": 10.0, "moneda": "BOB", "precio": 800_000.0},
        ],
    )
    return escenario


def test_version_publica_sin_nada_privado(tmp_path: Path) -> None:
    escenario = _escenario_completo(tmp_path)
    publica = tmp_path / "publica.duckdb"
    _derivar(escenario, publica, publico=True)

    with duckdb.connect(str(publica), read_only=True) as con:
        tablas = [t[0] for t in con.execute("show tables").fetchall()]
        assert set(tablas) >= {"avisos_actuales", "proyectos", "oferta_corredor_mes", "meta", "historial_precios"}
        for tabla in tablas:
            columnas = [c[0] for c in con.execute(f"describe {tabla}").fetchall()]
            assert not set(columnas) & TODAS_PRIVADAS, tabla
            for fila in con.execute(f"select * from {tabla}").fetchall():
                for valor in fila:
                    texto = str(valor)
                    assert "secreto" not in texto.lower()
                    assert "Calle Inventada" not in texto
                    assert "Oficina Secreta" not in texto
                    assert not (isinstance(valor, float) and abs(valor - LAT0) < 0.01)
        assert con.execute("select valor from meta where clave = 'publico'").fetchone() == ("si",)
        h3_9 = con.execute("select count(h3_9) from avisos_actuales").fetchone()
        assert h3_9 == (2,)
        # El proyecto se publica con su nombre (es un hecho del aviso) y su celda, no con su coordenada.
        assert con.execute("select nombre, h3_9 is not null from proyectos").fetchall() == [("Lunaria", True)]


def test_la_version_local_lleva_lo_privado_y_meta(tmp_path: Path) -> None:
    escenario = _escenario_completo(tmp_path)
    local = tmp_path / "local.duckdb"
    _derivar(escenario, local, version_codigo="0.0.0+prueba")
    aviso = _aviso(local, "1")
    assert aviso["encabezado"] == ENCABEZADO_SECRETO
    assert aviso["lat"] == pytest.approx(LAT0)
    assert set(COLUMNAS_PRIVADAS["avisos_actuales"]) <= set(aviso)
    meta = {f["clave"]: f["valor"] for f in _consulta(local, "select * from meta")}
    assert meta["fecha_datos"] == "2026-12-01"
    assert meta["version_codigo"] == "0.0.0+prueba"
    assert meta["publico"] == "no"
    assert meta["lector"] == "simulado"
    assert meta["aviso"] == "Precio pedido, no de cierre."


def test_derivar_es_determinista(tmp_path: Path) -> None:
    escenario = _escenario_completo(tmp_path)
    primera, segunda = tmp_path / "a.duckdb", tmp_path / "b.duckdb"
    _derivar(escenario, primera)
    _derivar(escenario, segunda)
    for tabla in (
        "avisos_actuales",
        "episodios",
        "historial_precios",
        "proyectos",
        "unidades_proyecto",
        "oferta_corredor_mes",
        "meta",
    ):
        assert _consulta(primera, f"select * from {tabla}") == _consulta(segunda, f"select * from {tabla}")


def test_cli_derivar_imprime_conteos_y_nunca_titulos(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    escenario = _escenario_completo(tmp_path)
    salida = tmp_path / "salida" / "datos.duckdb"
    argumentos = ["derivar", "--datos", str(escenario.datos), "--privado", str(escenario.privado)]
    codigo = cli.main([*argumentos, "--salida", str(salida), "--config", str(escenario.config)])
    texto = capsys.readouterr().out
    assert codigo == 0
    assert "Proyectos: 1" in texto
    assert "secreto" not in texto.lower()
    # La base local no puede quedar dentro del repo de datos.
    adentro = escenario.datos / "datos.duckdb"
    assert cli.main([*argumentos, "--salida", str(adentro), "--config", str(escenario.config)]) == 2
