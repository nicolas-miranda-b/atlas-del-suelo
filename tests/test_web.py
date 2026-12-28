"""``atlas exportar-web``: contrato, nada privado, n < 5, cambios y el ejemplo sintético."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import h3
import pytest
from pydantic import ValidationError

from atlas import cli, corredores, web
from atlas.derivar import derivar
from datos_falsos import LAT0, LON0, Escenario

RAIZ = Path(__file__).resolve().parents[1]
D = [date(2026, 12, 1) + timedelta(days=i) for i in range(8)]
SECRETO = "título secreto inventado"


def _ficticio_seis(i: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": i,
        "encabezado": f"Departamento en Edificio Ficticio Seis, entrega junio 2028, {SECRETO}",
        "nombre_oficina": "Oficina Secreta Inventada",
        "norte_m": float(i),
        "precio": 70_000.0 + 1000 * i,
        **extra,
    }


def _escenario(tmp_path: Path) -> Escenario:
    escenario = Escenario(tmp_path)
    escenario.corredor("alfa")
    escenario.tipo_cambio({D[0]: 12.03})
    seis = [_ficticio_seis(i) for i in range(1, 7)]
    dos = [{"id": i, "encabezado": "Preventa Torre Ficticio Dos", "norte_m": 400.0, "dormitorios": 2} for i in (10, 11)]
    cuatro = [{"id": i, "encabezado": "Edificio Ficticio Cuatro", "norte_m": -400.0} for i in (30, 31)]
    suelto = {
        "id": 20,
        "encabezado": f"Departamento en venta, llamar al 70012345, {SECRETO}",
        "url": "https://c21.com.bo/propiedad/20_departamento-llamar-al-70012345",
        "este_m": 600.0,
        "id_oficina": "9",
    }
    escenario.dia(D[0], [*seis, *dos, *cuatro, suelto])
    for i, dia in enumerate(D[1:6], start=1):
        hoy = [*seis, *dos, suelto]
        if i >= 2:  # aviso 1 baja de precio en D[2]; el 2 tiene un error de tipeo en D[3] que se corrige en D[4]
            hoy[0] = {**hoy[0], "precio": 66_000.0}
        if i == 3:
            hoy[1] = {**hoy[1], "precio": 72_000_000.0}
        if i >= 2:  # Ficticio Tres aparece en D[2]
            hoy += [{"id": 40 + k, "encabezado": "Edificio Ficticio Tres", "este_m": -600.0} for k in range(2)]
        escenario.dia(dia, hoy)
    return escenario


def _exportar(tmp_path: Path, anterior: dict[str, Any] | None = None) -> dict[str, Any]:
    escenario = _escenario(tmp_path)
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    lista = corredores.cargar(escenario.config / "corredores.geojson")
    return web.exportar(base, lista, anterior=anterior)


def _recorrer(valor: Any, clave: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(valor, dict):
        for k, v in valor.items():
            yield k, v
            yield from _recorrer(v, k)
    elif isinstance(valor, list):
        for v in valor:
            yield from _recorrer(v, clave)
    else:
        yield clave, valor


def test_el_json_cumple_el_contrato(tmp_path: Path) -> None:
    datos = _exportar(tmp_path)
    assert web.AtlasWeb.model_validate(datos)
    assert (datos["version"], datos["ejemplo"]) == (1, False)
    # Sin normativa, las claves del piloto de lote quedan nulas (son aditivas: el contrato sigue en 1).
    assert all(datos.get(k) is None for k in ("normativa", "lote_supuestos", "lotes_ejemplo", "casos_paridad"))
    assert (datos["fecha_datos"], datos["primera_fecha"]) == ("2026-12-06", "2026-12-01")
    assert datos["tc"] == {"valor": 12.03, "fecha": "2026-12-01", "fuente": "BCB, tipo de cambio oficial"}
    assert [c["id"] for c in datos["corredores"]] == ["alfa"]
    anillo = datos["corredores"][0]["anillo"]
    assert anillo[0] == anillo[-1]

    proyectos = {p["nombre"]: p for p in datos["proyectos"]}
    assert set(proyectos) == {"Ficticio Seis", "Ficticio Dos", "Ficticio Tres", "Ficticio Cuatro"}
    seis = proyectos["Ficticio Seis"]
    assert seis["entrega"] == {"anio": 2028, "mes": 6, "fuente": "titulo"}
    assert (seis["unidades_anunciadas"], seis["unidades_disponibles"], seis["oficinas"]) == (6, 6, 1)
    assert seis["usd_m2_mediana"] is not None
    # Con menos de 5 precios, la mediana no se muestra.
    assert proyectos["Ficticio Dos"]["usd_m2_mediana"] is None
    assert (proyectos["Ficticio Dos"]["etapa"], proyectos["Ficticio Dos"]["etapa_fuente"]) == ("preventa", "titulo")
    # El id es el mismo de la base (estable mientras el grupo no cambie).
    assert re.fullmatch(r"p-[0-9a-f]{10}", seis["id"])

    unidades = datos["unidades"]
    assert len(unidades) == 6 + 2 + 2 + 1  # los dos de Ficticio Cuatro ya no están activos
    suelta = next(u for u in unidades if u["p"] is None)
    assert suelta["url"] == "https://c21.com.bo/propiedad/20_departamento-llamar-al"
    assert {u["e"] for u in unidades if u["p"] == proyectos["Ficticio Dos"]["id"]} == {"preventa"}
    assert datos["calidad"]["unidades_sin_proyecto"] == 1
    assert datos["calidad"]["proyectos_con_entrega"] == 1


def test_n_menor_que_cinco_es_nulo_en_la_oferta(tmp_path: Path) -> None:
    datos = _exportar(tmp_path)
    oferta = {o["mes"]: o for o in datos["oferta_corredor"]}
    diciembre = oferta["2026-12"]
    assert diciembre["n"] == 13
    assert diciembre["um2_p10"] <= diciembre["um2_p50"] <= diciembre["um2_p90"]
    assert sum(diciembre["mezcla"].values()) == pytest.approx(1.0, abs=0.02)

    escenario = Escenario(tmp_path / "chico")
    escenario.corredor("alfa")
    escenario.dia(D[0], [{"id": i} for i in range(4)])
    base = tmp_path / "chico.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    chico = web.exportar(base, corredores.cargar(escenario.config / "corredores.geojson"))
    fila = chico["oferta_corredor"][0]
    assert (fila["n"], fila["um2_p50"], fila["um2_p10"], fila["mezcla"], fila["etapa"]) == (4, None, None, None, None)


def test_un_aviso_fuera_de_rango_se_descarta_y_se_cuenta(tmp_path: Path) -> None:
    escenario = _escenario(tmp_path)
    # Un edificio entero publicado como departamento, visto el último día junto con lo demás.
    seis = [_ficticio_seis(i) for i in range(1, 7)]
    edificio = {"id": 60, "encabezado": "Edificio completo en venta", "dormitorios": 37, "este_m": 300.0}
    escenario.dia(D[6], [*seis, edificio])
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    lista = corredores.cargar(escenario.config / "corredores.geojson")
    datos = web.exportar(base, lista)
    assert len(datos["unidades"]) == 6
    assert all(u["d"] is None or u["d"] <= 10 for u in datos["unidades"])
    calidad = datos["calidad"]
    assert (calidad["unidades_fuera_de_rango"], calidad["proyectos_fuera_de_rango"]) == (1, 0)
    assert calidad["unidades_sin_proyecto"] == 0  # las demás cuentas tampoco lo incluyen
    assert "fuera de rango: 1 unidades, 0 proyectos" in web.resumen(datos, 1)


def test_un_proyecto_fuera_de_rango_se_descarta_y_sus_unidades_quedan(tmp_path: Path) -> None:
    escenario = _escenario(tmp_path)
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    with duckdb.connect(str(base)) as con:
        con.execute("update proyectos set entrega_anio = 2099 where entrega_anio is not null")
    datos = web.exportar(base, corredores.cargar(escenario.config / "corredores.geojson"))
    assert datos["calidad"]["proyectos_fuera_de_rango"] == 1
    assert "Ficticio Seis" not in {p["nombre"] for p in datos["proyectos"]}
    assert len(datos["unidades"]) == 6 + 2 + 2 + 1
    assert {u["p"] for u in datos["unidades"]} <= {None, *(p["id"] for p in datos["proyectos"])}


def test_solo_un_valor_fuera_de_rango_se_descarta() -> None:
    unidad = {
        "p": None,
        "c": "alfa",
        "d": 2,
        "m2": 80.0,
        "usd": 90_000,
        "um2": 1125,
        "e": None,
        "fa": None,
        "url": None,
    }
    assert web.dentro_de_rango(web.UnidadWeb, unidad)
    assert not web.dentro_de_rango(web.UnidadWeb, unidad | {"d": 11})
    # Una clave de más o un tipo cambiado es una falla del código: no se esconde.
    with pytest.raises(ValidationError):
        web.dentro_de_rango(web.UnidadWeb, unidad | {"calle": "x"})
    with pytest.raises(ValidationError):
        web.dentro_de_rango(web.UnidadWeb, unidad | {"d": 11, "m2": "muchos"})


def test_cambios_de_los_ultimos_60_dias(tmp_path: Path) -> None:
    datos = _exportar(tmp_path)
    cambios = datos["cambios"]
    assert cambios == sorted(cambios, key=lambda c: c["fecha"], reverse=True)
    por_tipo = {(c["tipo"], c["fecha"]) for c in cambios}
    # Ficticio Tres es nuevo (lo del primer día no cuenta); Ficticio Cuatro deja de verse a la 3.ª completa.
    assert ("nuevo_proyecto", "2026-12-03") in por_tipo
    assert ("deja_de_verse", "2026-12-04") in por_tipo
    precios = [c for c in cambios if c["tipo"] == "cambio_precio"]
    # La rebaja del aviso 1 cuenta; el error de tipeo del 2 y su corrección (salto absurdo) no.
    assert [(c["fecha"], c["detalle"]) for c in precios] == [
        ("2026-12-03", "Rebaja de 7,0 % en un departamento de 1 dormitorio (USD 71.000 → 66.000)")
    ]
    assert not any(c["tipo"] == "entrega_reprogramada" for c in cambios)


def test_entrega_reprogramada_contra_el_json_anterior(tmp_path: Path) -> None:
    primero = _exportar(tmp_path / "a")
    anterior = copy.deepcopy(primero)
    for proyecto in anterior["proyectos"]:
        if proyecto["nombre"] == "Ficticio Seis":
            proyecto["entrega"] = {"anio": 2027, "mes": 12, "fuente": "titulo"}
    datos = _exportar(tmp_path / "b", anterior=anterior)
    reprogramadas = [c for c in datos["cambios"] if c["tipo"] == "entrega_reprogramada"]
    assert [c["detalle"] for c in reprogramadas] == ["Entrega anunciada de 12/2027 a 6/2028 (titulo)"]
    # Un ejemplo sintético nunca sirve de anterior.
    anterior["ejemplo"] = True
    assert not any(c["tipo"] == "entrega_reprogramada" for c in _exportar(tmp_path / "c", anterior)["cambios"])


_TELEFONO = re.compile(r"\d{7,}")
_CORREO = re.compile(r"[\w.+-]+@[\w-]+\.")
CLAVES_PRIVADAS = {"encabezado", "calle", "nombre_oficina", "nombres_oficinas", "descripcion", "asesor", "telefono"}


def test_el_json_real_no_tiene_nada_privado(tmp_path: Path) -> None:
    datos = _exportar(tmp_path)
    texto = json.dumps(datos, ensure_ascii=False)
    assert "secreto" not in texto.lower()
    assert "Calle Inventada" not in texto
    assert "Oficina" not in texto
    centros = {p["h3"]: (p["lon"], p["lat"]) for p in datos["proyectos"]}
    for clave, valor in _recorrer(datos):
        assert clave not in CLAVES_PRIVADAS
        if isinstance(valor, str):
            assert not _TELEFONO.search(valor), valor
            assert not _CORREO.search(valor), valor
        if isinstance(valor, float) and clave in ("lon", "lat", "anillo"):
            assert round(valor, 4) == valor
    for celda, (lon, lat) in centros.items():
        # El punto es el centro de la celda H3 de resolución 9, no la coordenada de un aviso.
        centro_lat, centro_lon = h3.cell_to_latlng(celda)
        assert (lon, lat) == (round(centro_lon, 4), round(centro_lat, 4))
        assert h3.get_resolution(celda) == 9
    exactas = {round(LAT0 + i / 111_320, 6) for i in range(0, 700)}
    assert not any(round(lat, 6) in exactas and lon == LON0 for lon, lat in centros.values())


def test_el_esquema_del_repo_es_el_del_codigo() -> None:
    assert (RAIZ / "docs" / "atlas-web.schema.json").read_text(encoding="utf-8") == web.texto_esquema()


def test_el_ejemplo_es_sintetico_determinista_y_es_el_del_repo() -> None:
    pytest.importorskip("inmobiliario")
    from atlas import cobertura, normativa

    lista = corredores.cargar(RAIZ / "config" / "corredores.geojson")
    zonas = normativa.cargar(RAIZ / "config" / "normativa")
    cifras = cobertura.cargar(RAIZ / "config" / "cobertura.yaml")
    datos = web.ejemplo(lista, zonas=zonas, cobertura=cifras)
    assert datos["ejemplo"] is True
    assert datos["aviso"].startswith("EJEMPLO SINTÉTICO")
    assert all(u["url"] is None for u in datos["unidades"])
    assert datos == web.ejemplo(lista, zonas=zonas, cobertura=cifras)
    guardado = json.loads((RAIZ / "outputs" / "web" / "atlas-ejemplo.json").read_text(encoding="utf-8"))
    assert guardado == datos
    assert len(json.dumps(datos, ensure_ascii=False, separators=(",", ":")).encode()) < 400_000


@pytest.mark.parametrize(
    ("url", "esperada"),
    [
        ("https://c21.com.bo/propiedad/123_depto-en-venta", "https://c21.com.bo/propiedad/123_depto-en-venta"),
        ("https://c21.com.bo/propiedad/123_depto-70012345-venta", "https://c21.com.bo/propiedad/123_depto-venta"),
        ("https://c21.com.bo/propiedad/123_70012345", "https://c21.com.bo/propiedad/123"),
        # RE/MAX: el código MLS del final es parte del enlace y queda; un teléfono en las palabras, no.
        (
            "https://remax.bo/propiedad/venta-depto-zona-999000123-45",
            "https://remax.bo/propiedad/venta-depto-zona-999000123-45",
        ),
        (
            "https://remax.bo/propiedad/venta-depto-70012345-zona-999000123-45",
            "https://remax.bo/propiedad/venta-depto-zona-999000123-45",
        ),
        ("https://remax.bo/propiedad/lote-500-999000123-45", "https://remax.bo/propiedad/lote-500-999000123-45"),
        ("https://remax.bo/propiedad/70012345-999000123-45", "https://remax.bo/propiedad/999000123-45"),
        (None, None),
    ],
)
def test_url_publica(url: str | None, esperada: str | None) -> None:
    assert web.url_publica(url) == esperada


@pytest.mark.parametrize(
    ("nombre", "esperado"),
    [
        ("FICTICIO SIETE", "Ficticio Siete"),
        ("KW FICTICIO", "KW Ficticio"),
        ("Brisa Tower", "Brisa Tower"),
        ("FICTICIO 2", "Ficticio 2"),
    ],
)
def test_nombre_para_mostrar(nombre: str, esperado: str) -> None:
    assert web.nombre_para_mostrar(nombre) == esperado


def test_cli_exportar_web(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    escenario = _escenario(tmp_path)
    base = tmp_path / "datos.duckdb"
    derivar(escenario.datos, escenario.privado, base, config=escenario.config, cache=None)
    salida = tmp_path / "web" / "atlas.json"
    argumentos = ["exportar-web", "--duckdb", str(base), "--salida", str(salida), "--config", str(escenario.config)]
    assert cli.main(argumentos) == 0
    texto = capsys.readouterr().out
    assert "proyectos: 4" in texto
    assert "Lote: sin normativa" in texto
    assert "secreto" not in texto
    escrito = salida.read_text(encoding="utf-8")
    assert "\n" not in escrito
    assert ", " not in escrito.split('"aviso":')[0]  # compacto
    assert cli.main(["exportar-web", "--salida", str(salida), "--config", str(escenario.config)]) == 2
