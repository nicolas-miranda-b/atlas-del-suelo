"""Controles de la captura: diez fallas provocadas sobre una historia inventada, y ninguna alarma sin falla."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from atlas import almacen, cli, controles

D0 = date(2027, 3, 1)
DIAS = 10
HOY = D0 + timedelta(days=DIAS - 1)

Fila = dict[str, Any]


def _aviso(n: int, dia: date, rng: random.Random) -> Fila:
    return {
        "portal": "uno",
        "id_aviso": str(n),
        "fecha": dia,
        "operacion": rng.choices(["venta", "alquiler", "anticretico"], [80, 16, 4])[0],
        "moneda": "USD" if rng.random() < 0.7 else "BOB",
        "precio": float(rng.randint(40, 200) * 1000),
        "m2_terreno": 200.0,
        "m2_construidos": 80.0 if rng.random() < 0.7 else None,
        "zona": "Z",
        "h3_9": "898b2201677ffff",
    }


class Historia:
    """Diez días de un portal con 1.200 avisos y un movimiento normal de 1 % por día."""

    def __init__(self) -> None:
        rng = random.Random(11)
        self.versiones = [_aviso(n, D0, rng) for n in range(1200)]
        self.vistos: dict[date, set[str]] = {D0: {str(n) for n in range(1200)}}
        self.completas = {D0 + timedelta(days=k): True for k in range(DIAS)}
        for k in range(1, DIAS):
            dia = D0 + timedelta(days=k)
            nuevos = [_aviso(1200 + 12 * k + j, dia, rng) for j in range(12)]
            self.versiones += nuevos
            ayer = sorted(self.vistos[dia - timedelta(days=1)])
            self.vistos[dia] = (set(ayer) - set(rng.sample(ayer, 11))) | {v["id_aviso"] for v in nuevos}

    def cambiar_hoy(self, cambio: Callable[[Fila], Fila], parte: float = 1.0) -> None:
        """Una versión nueva hoy para una parte de los avisos."""
        ultima = {v["id_aviso"]: v for v in self.versiones}
        ids = sorted(self.vistos[HOY])
        elegidos = set(ids[: int(parte * len(ids))])
        self.versiones = [v for v in self.versiones if not (v["fecha"] == HOY and v["id_aviso"] in elegidos)]
        self.versiones += [cambio({**ultima[i], "fecha": HOY}) for i in sorted(elegidos)]

    def guardar(self, base: Path) -> Path:
        avistamientos = [{"portal": "uno", "id_aviso": i, "fecha": d} for d, ids in self.vistos.items() for i in ids]
        corridas = [
            {"portal": "uno", "fecha": d, "completa": c, "avisos_vistos": len(self.vistos.get(d, ()))}
            for d, c in self.completas.items()
        ]
        for nombre, filas in (
            ("versiones", self.versiones),
            ("avistamientos", avistamientos),
            ("corridas", corridas),
        ):
            (base / nombre).mkdir(parents=True)
            pq.write_table(pa.Table.from_pylist(filas), base / nombre / "a.parquet")
        return base


def _mitad(h: Historia) -> None:
    h.vistos[HOY] = set(sorted(h.vistos[HOY])[::2])


def _falta_un_quinto(h: Historia) -> None:
    h.vistos[HOY] = {i for i in h.vistos[HOY] if int(i) % 5}


def _sin_alquileres(h: Historia) -> None:
    alquiler = {v["id_aviso"] for v in h.versiones if v["operacion"] == "alquiler"}
    h.vistos[HOY] -= alquiler


def _duplicados(h: Historia) -> None:
    extra = [{**v, "id_aviso": "x" + v["id_aviso"], "fecha": HOY} for v in h.versiones[:300]]
    h.versiones += extra
    h.vistos[HOY] |= {v["id_aviso"] for v in extra}


def _precio_vacio(h: Historia) -> None:
    h.cambiar_hoy(lambda v: {**v, "precio": None}, 0.2)


def _superficie_vacia(h: Historia) -> None:
    h.cambiar_hoy(lambda v: {**v, "m2_construidos": None}, 0.2)


def _precio_en_miles(h: Historia) -> None:
    h.cambiar_hoy(lambda v: {**v, "precio": v["precio"] / 1000})


def _moneda_cambiada(h: Historia) -> None:
    h.cambiar_hoy(lambda v: {**v, "moneda": "USD"}, 0.24)


def _congelado(h: Historia) -> None:
    ayer, antes = HOY - timedelta(days=1), HOY - timedelta(days=2)
    h.versiones = [v for v in h.versiones if v["fecha"] <= antes]
    h.vistos[ayer] = h.vistos[HOY] = h.vistos[antes]


def _dejo_de_correr(h: Historia) -> None:
    for k in range(2):
        h.completas[HOY - timedelta(days=k)] = False


FALLAS = {
    "llega la mitad": (_mitad, "volumen"),
    "falta un quinto": (_falta_un_quinto, "volumen"),
    "no viene una operación": (_sin_alquileres, "operación"),
    "avisos duplicados": (_duplicados, "volumen"),
    "precio vacío en uno de cinco": (_precio_vacio, "contenido"),
    "superficie vacía en uno de cinco": (_superficie_vacia, "contenido"),
    "precio dividido por mil": (_precio_en_miles, "precio"),
    "moneda mal leída": (_moneda_cambiada, "contenido"),
    "página congelada": (_congelado, "congelado"),
    "dos días sin completar": (_dejo_de_correr, "frescura"),
}


@pytest.mark.parametrize("falla", FALLAS)
def test_cada_falla_provocada_avisa(falla: str, tmp_path: Path) -> None:
    provocar, control = FALLAS[falla]
    historia = Historia()
    provocar(historia)
    assert control in {a.control for a in controles.revisar(historia.guardar(tmp_path), HOY)}


def test_sin_fallas_no_hay_alarmas(tmp_path: Path) -> None:
    datos = Historia().guardar(tmp_path)
    for k in range(DIAS):
        dia = D0 + timedelta(days=k)
        assert [a for a in controles.revisar(datos, HOY, dia) if a.control != "frescura"] == []
    assert controles.revisar(datos, HOY) == []


def test_un_solo_dia_quieto_no_es_alarma(tmp_path: Path) -> None:
    historia = Historia()
    historia.versiones = [v for v in historia.versiones if v["fecha"] < HOY]
    historia.vistos[HOY] = historia.vistos[HOY - timedelta(days=1)]
    assert controles.revisar(historia.guardar(tmp_path), HOY) == []


def test_una_corrida_incompleta_no_entra_en_lo_normal(tmp_path: Path) -> None:
    historia = Historia()
    for k in (3, 4, 5):
        dia = D0 + timedelta(days=k)
        historia.completas[dia] = False
        historia.vistos[dia] = set(sorted(historia.vistos[dia])[:100])
    assert controles.revisar(historia.guardar(tmp_path), HOY) == []


def test_comando(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(almacen, "fecha_bolivia", lambda _: HOY)
    historia = Historia()
    catalogo = tmp_path / "fuentes.yaml"  # el portal inventado, como única fuente obligatoria
    una = yaml.safe_load(Path("config/fuentes.yaml").read_text(encoding="utf-8"))["fuentes"][0]
    catalogo.write_text(yaml.safe_dump({"version": 1, "fuentes": [{**una, "id": "uno"}]}), encoding="utf-8")
    con = ["--fuentes", str(catalogo)]
    assert cli.main(["controlar", "--datos", str(historia.guardar(tmp_path / "bien")), *con]) == 0
    _mitad(historia)
    assert cli.main(["controlar", "--datos", str(historia.guardar(tmp_path / "mal")), *con]) == 4
    assert "**volumen** · uno · 2027-03-10" in capsys.readouterr().out
    assert cli.main(["controlar", "--datos", str(tmp_path / "vacio"), *con]) == 4


def _huerfanos(h: Historia, dia: date, cuantos: int | None = None) -> None:
    """Avisos vistos ese día que no están en versiones. Sin ``cuantos``, todos."""
    ids = sorted(h.vistos[dia])
    h.vistos[dia] = {f"x{i}" for i in ids[:cuantos]} | set(ids[len(ids) if cuantos is None else cuantos :])


@pytest.mark.parametrize("cuantos", [None, 1, 300])
@pytest.mark.parametrize("hace", [0, 1, 5])
def test_avisos_sin_version_se_cuentan_y_ese_dia_no_es_normal(cuantos: int | None, hace: int, tmp_path: Path) -> None:
    """Con los de ayer sin versión, el control de hoy terminaba en KeyError: 'precio'."""
    historia = Historia()
    dia = HOY - timedelta(days=hace)
    total = len(historia.vistos[dia])
    _huerfanos(historia, dia, cuantos)
    alertas = controles.revisar(historia.guardar(tmp_path), HOY)
    integridad = [a for a in alertas if a.control == "integridad"]
    assert [(a.portal, a.fecha) for a in integridad] == [("uno", dia)]
    assert integridad[0].detalle == f"{cuantos or total} de {total} avisos vistos no tienen versión"
    if hace:  # el resto de hoy se compara igual, contra los días sanos, y está bien
        assert alertas == integridad


def test_un_dia_completo_sin_avisos_guardados_avisa(tmp_path: Path) -> None:
    historia = Historia()
    dia = HOY - timedelta(days=2)
    del historia.vistos[dia]
    alertas = controles.revisar(historia.guardar(tmp_path), HOY)
    assert [(a.control, a.fecha) for a in alertas] == [("integridad", dia)]


def test_si_casi_ningun_dia_sirve_se_dice_que_no_se_comparo(tmp_path: Path) -> None:
    historia = Historia()
    for k in range(1, DIAS - 3):
        _huerfanos(historia, HOY - timedelta(days=k))
    alertas = controles.revisar(historia.guardar(tmp_path), HOY)
    assert "solo 3 de 9 días anteriores sirven: no se pudo comparar" in [a.detalle for a in alertas]


def test_una_mediana_de_cero_no_corta_el_control() -> None:
    vacios = [controles.Dia() for _ in range(5)]
    assert controles.comparar("uno", HOY, controles.Dia(), vacios) == [
        controles.Alerta("uno", HOY, "congelado", "dos días sin ningún aviso nuevo ni cambiado")
    ]
    con = controles.Dia(avisos=50, por_operacion={"venta": 50}, cambiados=1)
    assert "volumen" in {a.control for a in controles.comparar("uno", HOY, con, vacios)}


def test_un_portal_roto_no_deja_sin_control_a_otro(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    historia = Historia()
    _mitad(historia)
    datos = historia.guardar(tmp_path)
    for nombre in ("versiones", "avistamientos", "corridas"):
        filas = pq.read_table(datos / nombre / "a.parquet").to_pylist()
        pq.write_table(pa.Table.from_pylist([{**f, "portal": "dos"} for f in filas]), datos / nombre / "b.parquet")
    huerfanos = pa.Table.from_pylist(
        [{"portal": "dos", "id_aviso": "x", "fecha": HOY - timedelta(days=1)}]  # solo «dos» queda con uno sin versión
    )
    pq.write_table(huerfanos, datos / "avistamientos" / "c.parquet")
    alertas = controles.revisar(datos, HOY)
    assert {a.portal for a in alertas if a.control == "volumen"} == {"uno", "dos"}
    assert {a.portal for a in alertas if a.control == "integridad"} == {"dos"}
    comparar = controles.comparar

    def se_rompe(portal: str, *resto: Any) -> list[controles.Alerta]:
        if portal == "dos":
            raise KeyError("precio")
        return comparar(portal, *resto)

    monkeypatch.setattr(controles, "comparar", se_rompe)
    alertas = controles.revisar(datos, HOY)
    assert ("dos", "interno") in {(a.portal, a.control) for a in alertas}
    assert ("uno", "volumen") in {(a.portal, a.control) for a in alertas}
