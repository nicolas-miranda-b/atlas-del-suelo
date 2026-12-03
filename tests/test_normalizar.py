"""Normalización: mapeos, versiones solo ante cambios, idempotencia, relleno y privacidad."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import h3
import pyarrow.parquet as pq
import pytest

from atlas import almacen, c21, cli, huella
from atlas.captura import Corrida, capturar_c21
from atlas.normalizar import (
    COLUMNAS_PRIVADAS,
    ESQUEMA_AVISTAMIENTOS,
    ESQUEMA_VERSIONES,
    ResultadoNormalizacion,
    calidad_geo,
    normalizar,
    normalizar_aviso,
    ruta_capa,
)
from c21_falso import C21Falso, aviso, lote
from conftest import HacerCliente

DIA_3, DIA_4, DIA_5 = date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 5)


def _capturar(
    crudo: Path,
    avisos: list[dict[str, Any]],
    dia: date,
    hacer_cliente: HacerCliente,
    *,
    hora: int = 10,
    **opciones: Any,
) -> Corrida:
    instante = datetime(dia.year, dia.month, dia.day, hora, 17, tzinfo=UTC)
    with hacer_cliente(C21Falso(avisos, **opciones)) as cliente:
        return capturar_c21(crudo, cliente, version_codigo="prueba", ahora=lambda: instante, progreso=False)


def _normalizar(crudo: Path, datos: Path, **opciones: Any) -> ResultadoNormalizacion:
    """Como el workflow: lo privado va al clon del crudo. Y en cada corrida se comprueba que no entra a datos."""
    opciones.setdefault("privado", crudo)
    resultado = normalizar(crudo, datos, **opciones)
    _sin_columnas_privadas(datos)
    return resultado


def _sin_columnas_privadas(datos: Path) -> None:
    """Ningún parquet del árbol de datos tiene una columna privada, ni existe la capa privada."""
    archivos = sorted(datos.rglob("*.parquet"))
    assert archivos
    for archivo in archivos:
        assert "versiones_privadas" not in archivo.as_posix()
        assert not set(pq.read_schema(archivo).names) & (COLUMNAS_PRIVADAS | {"descripcion"}), archivo


def _filas(datos: Path, capa: str, dia: date) -> list[dict[str, Any]]:
    filas: list[dict[str, Any]] = pq.read_table(ruta_capa(datos, capa, "c21", dia)).to_pylist()
    return filas


def _bytes(datos: Path) -> dict[str, bytes]:
    return {p.relative_to(datos).as_posix(): p.read_bytes() for p in sorted(datos.rglob("*.parquet"))}


def _normalizado(**cambios: Any) -> dict[str, Any]:
    """Un aviso sintético saneado como en el crudo, con cambios, ya normalizado (parte pública + privada)."""
    crudo = {**aviso(1), **cambios}
    norm = normalizar_aviso(c21.saneador().sanear(crudo))
    return {**norm.publico, **norm.privado}


def _tres_dias(crudo: Path, hacer_cliente: HacerCliente) -> None:
    avisos = lote(0, 30)
    _capturar(crudo, avisos, DIA_3, hacer_cliente)
    # Día 4: el portal toca la fecha de modificación de todos y las fotos de uno (no es versión nueva)
    # y le baja el precio a otro (sí es versión nueva).
    dia4 = [{**a, "fechaModificacion": "2026-12-04"} for a in avisos]
    dia4[1]["fotos"] = {"totalFotos": 12}
    dia4[5]["precio"] = "40000"
    _capturar(crudo, dia4, DIA_4, hacer_cliente)
    # Día 5: se va un aviso, entra uno nuevo y el de las fotos cambia de moneda.
    dia5 = [a for a in dia4 if a["id"] != "100007"] + lote(500, 1)
    dia5[1] = {**dia5[1], "moneda": "BOB"}
    _capturar(crudo, dia5, DIA_5, hacer_cliente)


# ---- Un día ------------------------------------------------------------------ #


def test_primer_dia_todo_es_version_nueva(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _capturar(crudo, lote(0, 30), DIA_3, hacer_cliente)

    resultado = _normalizar(crudo, datos)

    assert [(d.fecha, d.avistamientos, d.versiones, d.completa) for d in resultado.dias] == [(DIA_3, 30, 30, True)]
    avistamientos = _filas(datos, "avistamientos", DIA_3)
    versiones = _filas(datos, "versiones", DIA_3)
    assert len({f["id_aviso"] for f in avistamientos}) == 30
    assert {f["receta_hash"] for f in versiones} == {huella.RECETA_HASH}
    vigente = almacen.corrida_vigente(crudo, "c21", DIA_3)
    assert vigente is not None
    assert {f["id_corrida"] for f in avistamientos} == {vigente["corrida_id"]}
    # corridas/ se copia tal cual, para unir id_corrida con completa sin el repo del crudo.
    assert resultado.corridas_copiadas == 1
    assert almacen.ruta_corridas(datos, DIA_3).read_bytes() == almacen.ruta_corridas(crudo, DIA_3).read_bytes()


def test_capas_publicas_sin_coordenada_calle_ni_encabezado(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _capturar(crudo, lote(0, 5), DIA_3, hacer_cliente)
    _normalizar(crudo, datos)
    assert {"lat", "lon", "calle", "encabezado", "precio_portal", "nombre_oficina"} <= COLUMNAS_PRIVADAS
    for capa, esquema in (("avistamientos", ESQUEMA_AVISTAMIENTOS), ("versiones", ESQUEMA_VERSIONES)):
        columnas = set(pq.read_schema(ruta_capa(datos, capa, "c21", DIA_3)).names)
        assert columnas == set(esquema.names)
        assert not columnas & COLUMNAS_PRIVADAS
    # Lo privado queda en el clon del crudo, que nunca se publica.
    privada = _filas(crudo, "versiones_privadas", DIA_3)[0]
    assert privada["encabezado"].startswith("Departamento inventado")
    assert privada["calle"].startswith("Calle Inventada")


# ---- Versiones ----------------------------------------------------------------- #


def test_sin_cambio_no_hay_version_y_un_cambio_de_precio_si(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _tres_dias(crudo, hacer_cliente)

    resultado = _normalizar(crudo, datos)

    assert [(d.avistamientos, d.versiones) for d in resultado.dias] == [(30, 30), (30, 1), (30, 2)]
    (cambio,) = _filas(datos, "versiones", DIA_4)
    assert (cambio["id_aviso"], cambio["precio"]) == ("100005", 40000.0)
    assert {f["id_aviso"] for f in _filas(datos, "versiones", DIA_5)} == {"100001", "100500"}
    vistos_5 = {f["id_aviso"] for f in _filas(datos, "avistamientos", DIA_5)}
    assert "100007" not in vistos_5
    assert "100500" in vistos_5
    # El hash del listado ve las fotos y la fecha de modificación; el de contenido, no.
    hoy = {f["id_aviso"]: f for f in _filas(datos, "avistamientos", DIA_4)}
    ayer = {f["id_aviso"]: f for f in _filas(datos, "avistamientos", DIA_3)}
    assert hoy["100001"]["hash_listado"] != ayer["100001"]["hash_listado"]
    assert hoy["100001"]["hash_contenido"] == ayer["100001"]["hash_contenido"]


def test_volver_a_correr_no_duplica(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _tres_dias(crudo, hacer_cliente)
    _normalizar(crudo, datos)
    antes = _bytes(datos)

    assert _normalizar(crudo, datos).dias == []
    assert _bytes(datos) == antes

    relleno = _normalizar(crudo, datos, desde=DIA_3)
    assert [d.versiones for d in relleno.dias] == [30, 1, 2]
    assert _bytes(datos) == antes


def test_relleno_reconstruye_igual_que_dia_a_dia(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo = tmp_path / "crudo"
    _tres_dias(crudo, hacer_cliente)

    # Día a día: como el workflow, normalizando después de cada captura.
    crudo_parcial, dia_a_dia = tmp_path / "parcial", tmp_path / "dia-a-dia"
    for dia in (DIA_3, DIA_4, DIA_5):
        for origen in crudo.rglob("*"):
            if origen.is_file() and f"fecha={dia.isoformat()}" in origen.as_posix():
                destino = crudo_parcial / origen.relative_to(crudo)
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_bytes(origen.read_bytes())
        assert [d.fecha for d in _normalizar(crudo_parcial, dia_a_dia).dias] == [dia]
    privado_dia_a_dia = _bytes(crudo_parcial / "versiones_privadas")

    # Relleno desde cero y relleno desde el medio sobre datos que ya tienen el primer día.
    desde_cero, privado_cero = tmp_path / "desde-cero", tmp_path / "privado-cero"
    _normalizar(crudo, desde_cero, privado=privado_cero, desde=date(2026, 1, 1))
    assert _bytes(desde_cero) == _bytes(dia_a_dia)
    assert _bytes(privado_cero / "versiones_privadas") == privado_dia_a_dia

    desde_medio, privado_medio = tmp_path / "desde-medio", tmp_path / "privado-medio"
    _normalizar(crudo, desde_medio, privado=privado_medio, desde=DIA_3)
    for archivo in [*desde_medio.rglob("*.parquet"), *privado_medio.rglob("*.parquet")]:
        if "fecha=2026-12-03" not in archivo.as_posix():
            archivo.unlink()
    resultado = _normalizar(crudo, desde_medio, privado=privado_medio, desde=DIA_4)
    assert [d.fecha for d in resultado.dias] == [DIA_4, DIA_5]
    assert _bytes(desde_medio) == _bytes(dia_a_dia)
    assert _bytes(privado_medio / "versiones_privadas") == privado_dia_a_dia


def test_dia_sin_capa_privada_queda_pendiente(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    # Si se empujaron los datos pero no lo privado, la corrida siguiente rehace el día.
    crudo, datos, privado = tmp_path / "crudo", tmp_path / "datos", tmp_path / "privado"
    _tres_dias(crudo, hacer_cliente)
    _normalizar(crudo, datos, privado=privado)
    ruta_capa(privado, "versiones_privadas", "c21", DIA_4).unlink()

    assert [d.fecha for d in _normalizar(crudo, datos, privado=privado).dias] == [DIA_4, DIA_5]
    assert ruta_capa(privado, "versiones_privadas", "c21", DIA_4).is_file()


@pytest.mark.parametrize("dentro", ["", "sub"])
def test_lo_privado_no_puede_ir_dentro_de_datos(tmp_path: Path, hacer_cliente: HacerCliente, dentro: str) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _capturar(crudo, lote(0, 3), DIA_3, hacer_cliente)
    with pytest.raises(ValueError, match="privada"):
        normalizar(crudo, datos, privado=datos / dentro)
    assert not datos.exists()


def test_repesca_que_reemplaza_la_particion_se_vuelve_a_normalizar(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    # A la mañana un desafío corta la corrida: queda una partición incompleta.
    manana = _capturar(crudo, lote(0, 900), DIA_3, hacer_cliente, desafio_desde=2)
    assert not manana.completa
    (dia,) = _normalizar(crudo, datos).dias
    assert (dia.avistamientos, dia.completa) == (100, False)
    # Las derivadas unen avistamientos con corridas para no contar esta corrida como ausencia.
    (fila_corrida,) = almacen.leer_corridas(datos, DIA_3)
    assert {f["id_corrida"] for f in _filas(datos, "avistamientos", DIA_3)} == {fila_corrida["corrida_id"]}
    assert fila_corrida["completa"] is False

    # La repesca completa reemplaza la partición: el normalizador la detecta y rehace el día.
    _capturar(crudo, lote(0, 150), DIA_3, hacer_cliente, hora=16)
    resultado = _normalizar(crudo, datos)
    assert [(d.avistamientos, d.versiones, d.completa) for d in resultado.dias] == [(150, 150, True)]
    assert resultado.corridas_copiadas == 1
    assert [f["completa"] for f in almacen.leer_corridas(datos, DIA_3)] == [False, True]


# ---- Campos -------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("tipo_portal", "tipo"),
    [
        ("departamento", "departamento"),
        ("penthouse", "departamento"),
        ("casa", "casa"),
        ("casa-en-condominio", "casa"),
        ("terreno", "terreno"),
        ("local", "local"),
        ("oficinas", "oficina"),
        ("tinglado", "galpon"),
        ("deposito", "galpon"),
        ("edificio", "edificio"),
        ("ganaderas", "rural"),
        ("agricolas", "rural"),
        ("cochera", "otro"),
        ("tipo-que-no-existe", "otro"),
    ],
)
def test_mapeo_de_tipos(tipo_portal: str, tipo: str) -> None:
    normal = _normalizado(tipoPropiedad=tipo_portal.replace("-", "_"))
    assert (normal["tipo"], normal["tipo_portal"]) == (tipo, tipo_portal.replace("-", "_"))


@pytest.mark.parametrize(
    ("operacion_portal", "encabezado", "operacion"),
    [
        ("venta", "Casa inventada de tres plantas", "venta"),
        ("renta", "Departamento inventado amoblado", "alquiler"),
        ("venta", "CASA INVENTADA EN ANTICRÉTICO", "anticretico"),
        ("renta", "Habitación inventada en anticretico", "anticretico"),
        ("venta", "Casa inventada en venta o anticrético", "venta"),
        ("renta", "Local inventado en alquiler o anticrético", "alquiler"),
    ],
)
def test_mapeo_de_operaciones_con_anticretico(operacion_portal: str, encabezado: str, operacion: str) -> None:
    normal = _normalizado(tipoOperacion=operacion_portal, encabezado=encabezado)
    assert (normal["operacion"], normal["operacion_portal"]) == (operacion, operacion_portal)


def test_precio_oculto_no_se_publica(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    normal = _normalizado(ocultarPrecioInternet=True, precio="123456")
    assert (normal["precio"], normal["precio_oculto"], normal["precio_portal"]) == (None, True, 123456.0)

    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    avisos = lote(0, 3)
    avisos[0]["ocultarPrecioInternet"] = True
    _capturar(crudo, avisos, DIA_3, hacer_cliente)
    _normalizar(crudo, datos)
    oculto = "100000"
    for capa in ("avistamientos", "versiones"):
        filas = {f["id_aviso"]: f for f in _filas(datos, capa, DIA_3)}
        assert filas[oculto]["precio"] is None
        assert filas["100001"]["precio"] is not None
    privadas = {f["id_aviso"]: f for f in _filas(crudo, "versiones_privadas", DIA_3)}
    assert privadas[oculto]["precio_portal"] == 50_000.0


def test_zona_por_colonia_o_municipio() -> None:
    # Santa Cruz: colonia vacía, la zona viene en municipio.
    assert _normalizado(colonia="", municipio="Zona Inventada")["zona"] == "Zona Inventada"
    assert _normalizado(colonia=None, municipio=" Zona   Inventada ")["zona"] == "Zona Inventada"
    # Con colonia, manda la colonia; municipio queda tal cual.
    normal = _normalizado(colonia="Barrio Inventado", municipio="Municipio Inventado")
    assert (normal["zona"], normal["municipio"]) == ("Barrio Inventado", "Municipio Inventado")


def test_numeros_superficies_y_fechas() -> None:
    normal = _normalizado(precio="0", m2T=2.5, m2C=0, unidadDeMedida="ha", recamaras=None, cuotaMantenimiento="350")
    assert normal["precio"] is None
    assert normal["m2_terreno"] == 25_000.0
    assert normal["m2_construidos"] is None
    assert normal["dormitorios"] is None
    assert normal["expensas"] == 350.0
    assert normal["moneda"] == "USD"
    assert normal["fecha_alta_portal"] == date(2026, 1, 1)
    assert normal["url"] == "https://c21.com.bo/propiedad/100001_aviso-inventado-1"
    assert normal["n_fotos"] == 4
    assert normal["id_oficina"] == "7"


def test_calidad_geo_y_celda_h3() -> None:
    normal = _normalizado(lat=-17.7712345, lon=-63.1912345)
    assert normal["calidad_geo"] == "ok"
    assert normal["h3_9"] == h3.latlng_to_cell(-17.7712345, -63.1912345, 9)
    assert calidad_geo(None, -63.1) == "sin_coordenada"
    assert calidad_geo(0.0, 0.0) == "sin_coordenada"
    assert calidad_geo(-33.4, -70.6) == "fuera_de_bolivia"
    assert calidad_geo(-17.771, -63.191) == "baja_precision"
    assert _normalizado(lat=-33.4, lon=-70.6)["h3_9"] is None


# ---- Línea de comandos --------------------------------------------------------- #


def test_cli_normalizar_imprime_conteos_y_nunca_avisos(
    tmp_path: Path, hacer_cliente: HacerCliente, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _capturar(crudo, lote(0, 12), DIA_3, hacer_cliente)
    capsys.readouterr()
    resumen = tmp_path / "resumen.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(resumen))

    assert cli.main(["normalizar", "--crudo", str(crudo), "--datos", str(datos), "--privado", str(crudo)]) == 0

    salida = capsys.readouterr().out
    assert "| 2026-12-03 | 12 | 12 | sí |" in salida
    _sin_columnas_privadas(datos)
    assert ruta_capa(crudo, "versiones_privadas", "c21", DIA_3).is_file()
    for texto in (salida, resumen.read_text(encoding="utf-8")):
        assert "nventad" not in texto
        assert "100001" not in texto


def test_cli_normalizar_sin_crudo(tmp_path: Path) -> None:
    argumentos = ["--crudo", str(tmp_path / "no-existe"), "--datos", str(tmp_path / "d"), "--privado", str(tmp_path)]
    assert cli.main(["normalizar", *argumentos]) == 2


def test_cli_normalizar_exige_privado_fuera_de_datos(tmp_path: Path, hacer_cliente: HacerCliente) -> None:
    crudo, datos = tmp_path / "crudo", tmp_path / "datos"
    _capturar(crudo, lote(0, 3), DIA_3, hacer_cliente)
    with pytest.raises(SystemExit):
        cli.main(["normalizar", "--crudo", str(crudo), "--datos", str(datos)])
    assert cli.main(["normalizar", "--crudo", str(crudo), "--datos", str(datos), "--privado", str(datos)]) == 2
    assert not datos.exists()
