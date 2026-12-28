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
        corridas = [{"portal": "uno", "fecha": d, "completa": c} for d, c in self.completas.items()]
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
    assert cli.main(["controlar", "--datos", str(historia.guardar(tmp_path / "bien"))]) == 0
    _mitad(historia)
    assert cli.main(["controlar", "--datos", str(historia.guardar(tmp_path / "mal"))]) == 4
    assert "**volumen** · uno · 2027-03-10" in capsys.readouterr().out
    assert cli.main(["controlar", "--datos", str(tmp_path / "vacio")]) == 4
