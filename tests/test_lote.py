"""Capacidad de un lote contra cálculos a mano (las fórmulas de ``docs/metodo.md`` §22)."""

from __future__ import annotations

import itertools
from dataclasses import replace
from pathlib import Path

import pytest

from atlas import lote, normativa
from atlas.lote import Lote, Norma, SupuestosCapacidad, Tipologia, Unidades

RAIZ = Path(__file__).resolve().parents[1]
ZONAS = normativa.cargar(RAIZ / "config" / "normativa")
F1 = ZONAS["f1-segundo-anillo"]
F3 = ZONAS["f3-cristo-redentor"]
NORMA_F1 = Norma.desde_zona(F1)
SUP = SupuestosCapacidad()


def test_la_norma_numerica_sale_de_las_reglas_verificadas() -> None:
    # Ley 1933/2026: índice 8 con basamento apoyado y 10 con torre aislada; basamento de 5 niveles.
    assert (NORMA_F1.ia, NORMA_F1.ia_torre, NORMA_F1.niveles_basamento) == (8.0, 10.0, 5)
    assert (NORMA_F1.rfo, NORMA_F1.lmc, NORMA_F1.eco_minimo) == (5.0, 3.0, 720.0)
    assert (NORMA_F1.apoyo, NORMA_F1.retiro, NORMA_F1.incremento) == (0.7, (3.5, 3.0, 2.0), (0.25, 0.2, 0.15))
    assert (NORMA_F1.est_mayor_80, NORMA_F1.est_menor_80, NORMA_F1.est_visitas, NORMA_F1.modulo_est) == (
        1.0,
        0.25,
        0.15,
        25.0,
    )
    assert (Norma.desde_zona(F3).ia, Norma.desde_zona(F3).ia_torre) == (10.0, 12.0)
    assert Norma.desde_zona(F3).incentivo_eco == 0.2


@pytest.mark.parametrize(
    ("terreno", "nivel", "parte", "esperada"),
    [
        # Medianero 30 × 40. Nivel 1: ancho 30, fondo 40 − 5 = 35 → 1.050; colindancias 2·35 + 30 = 100;
        # 30 % sin apoyo con patio de 3,50 m: 0,3·100·3,5 = 105 → 945.
        (Lote(1200, 30), 1, "basamento", 945.0),
        # Nivel 2: voladizo hasta 3 m → 30 × 37 = 1.110; colindancias 104; 0,3·104·3,5 = 109,2 → 1.000,8.
        (Lote(1200, 30), 2, "basamento", 1000.8),
        (Lote(1200, 30), 5, "basamento", 1000.8),
        # Torre, k = 1: r = 3,50 + 0,25 = 3,75; ancho 30 − 7,5 = 22,5; fondo 40 − 5 − 3,75 = 31,25 → 703,125.
        (Lote(1200, 30), 6, "torre", 703.125),
        # k = 2: r = 4 → 22 × 31 = 682.
        (Lote(1200, 30), 7, "torre", 682.0),
        # Esquina 25 × 36, nivel 1: 25 − 5 = 20 por 36 − 5 = 31 → 620; colindancias 31 + 20 = 51;
        # 0,3·51·3,5 = 53,55 → 566,45.
        (Lote(900, 25, 36, True), 1, "basamento", 566.45),
        # Nivel 2: 22 × 33 = 726; colindancias 55; 0,3·55·3,5 = 57,75 → 668,25.
        (Lote(900, 25, 36, True), 2, "basamento", 668.25),
        # Torre k = 1: ancho 25 − 5 − 3,75 = 16,25; fondo 36 − 5 − 3,75 = 27,25 → 442,8125.
        (Lote(900, 25, 36, True), 6, "torre", 442.8125),
    ],
)
def test_planta_contra_calculo_a_mano(terreno: Lote, nivel: int, parte: str, esperada: float) -> None:
    obtenida = lote.planta(terreno, NORMA_F1, SUP, nivel)
    assert obtenida[0] == parte
    assert obtenida[1] == pytest.approx(esperada)


def test_planta_con_retiros_de_tercera_categoria() -> None:
    sup = replace(SUP, categoria_retiro=3)
    # Nivel 1: 1.050 − 0,3·100·2 = 990. Torre k = 1: r = 2 + 0,15 = 2,15 → (30 − 4,3)·(40 − 5 − 2,15) = 25,7·32,85.
    assert lote.planta(Lote(1200, 30), NORMA_F1, sup, 1)[1] == pytest.approx(990.0)
    assert lote.planta(Lote(1200, 30), NORMA_F1, sup, 6)[1] == pytest.approx(25.7 * 32.85)


def test_torre_aislada_sin_basamento_ni_apoyos() -> None:
    aislada = replace(SUP, torre_aislada=True)
    # Planta baja, k = 1: r = 3,75 → 22,5 × (40 − 5 − 3,75) = 703,125. Nivel 6, k = 6: r = 5 → 20 × 30 = 600.
    parte, metros = lote.planta(Lote(1200, 30), NORMA_F1, aislada, 1)
    assert parte == "torre"
    assert metros == pytest.approx(703.125)
    parte, metros = lote.planta(Lote(1200, 30), NORMA_F1, aislada, 6)
    assert parte == "torre"
    assert metros == pytest.approx(600.0)
    cap = lote.capacidad(Lote(2000, 40, 50, True), F1, supuestos=aislada)
    assert (cap.niveles_basamento, cap.limitado_por) == (0, "indice")
    assert cap.m2_computables == pytest.approx(10 * 2000)
    # En un lote angosto el índice mayor no se aprovecha: la torre aislada rinde menos que con basamento.
    chico = Lote(600, 20, 30)
    assert lote.capacidad(chico, F1, supuestos=aislada).m2_computables < lote.capacidad(chico, F1).m2_computables


def test_capacidad_que_llega_al_indice_dentro_del_basamento() -> None:
    norma = replace(NORMA_F1, ia=2.0)
    cap = lote.capacidad_con_norma(Lote(1200, 30), norma, (Tipologia(2, 80.0, 1.0),), SUP)
    # Objetivo 2 × 1.200 = 2.400. Computable por planta (85 %): 945·0,85 = 803,25 (nivel 1) y
    # 1.000,8·0,85 = 850,68 (niveles 2 y 3); del 3 se usan 2.400 − 1.653,93 = 746,07.
    assert [p.computable for p in cap.plantas] == pytest.approx([803.25, 850.68, 746.07])
    assert (cap.pisos, cap.limitado_por, cap.niveles_torre) == (3, "indice", 0)
    assert cap.m2_computables == pytest.approx(2400.0)
    assert cap.huella_m2 == pytest.approx(945.0)
    assert cap.ocupacion == pytest.approx(0.7875)
    assert cap.altura_m == pytest.approx(10.2)
    # Vendibles 2.400·0,9 = 2.160 → 27 departamentos de 80 m².
    assert cap.m2_vendibles == pytest.approx(2160.0)
    assert cap.unidades == (Unidades(2, 80.0, 27),)
    # 80 m² exactos cuentan como grandes: 27 + ⌈27·0,15⌉ = 27 + 5 = 32 plazas, 800 m².
    assert cap.estacionamientos == lote.Estacionamientos(27, 5, 32)
    assert cap.m2_estacionamiento == pytest.approx(800.0)
    # Construidos: máx(2.160 / 0,7 = 3.085,7; 2.400 + 800 = 3.200) = 3.200.
    assert cap.m2_construidos == pytest.approx(3200.0)
    assert cap.eficiencia_efectiva == pytest.approx(2160 / 3200)
    assert any("estacionamientos" in a for a in cap.avisos)
    # Más de 20 unidades: 7 % del terreno de uso colectivo.
    assert cap.area_uso_colectivo_m2 == pytest.approx(84.0)


def test_capacidad_limitada_por_los_retiros() -> None:
    cap = lote.capacidad(Lote(450, 10, 45), F1)
    # Torre k = 1: 10 − 7,5 = 2,5 de ancho → 2,5 × 36,25 = 90,6 m² < 150: no hay torre.
    assert (cap.pisos, cap.niveles_torre, cap.limitado_por) == (5, 0, "retiros")
    # Nivel 1: 10 × 40 − 0,3·90·3,5 = 305,5; niveles 2-5: 10 × 42 − 0,3·94·3,5 = 321,3.
    assert cap.m2_computables == pytest.approx(0.85 * (305.5 + 4 * 321.3))
    assert cap.m2_computables < cap.m2_computables_norma == pytest.approx(3600.0)
    assert any("retiros" in a for a in cap.avisos)


def test_capacidad_con_torre_hasta_el_indice() -> None:
    cap = lote.capacidad(Lote(1200, 30), F1)
    assert cap.limitado_por == "indice"
    assert cap.m2_computables == pytest.approx(8 * 1200)
    assert cap.niveles_basamento == 5
    assert cap.niveles_torre > 0
    assert sum(p.computable for p in cap.plantas) == pytest.approx(cap.m2_computables)
    # Las plantas de la torre se achican nivel a nivel (el retiro crece 0,25 m por nivel).
    torre = [p.m2 for p in cap.plantas if p.parte == "torre"]
    assert all(a > b for a, b in itertools.pairwise(torre))


def test_incentivo_ecosostenible_suma_al_indice() -> None:
    cap = lote.capacidad(Lote(1200, 30), F1, supuestos=replace(SUP, ecosostenible=True))
    assert cap.m2_computables_norma == pytest.approx(8 * 1.3 * 1200)
    # Ley 1933, art. 356: el terreno tiene que tener al menos 720 m². Con 600 no hay incentivo, y se avisa.
    chico = lote.capacidad(Lote(600, 20, 30), F1, supuestos=replace(SUP, ecosostenible=True))
    assert chico.m2_computables_norma == pytest.approx(8 * 600)
    assert any("720 m²" in a for a in chico.avisos)
    assert lote.capacidad(Lote(720, 20), F1, supuestos=replace(SUP, ecosostenible=True)).m2_computables_norma == (
        pytest.approx(8 * 1.3 * 720)
    )


def test_repartir_sin_pasarse_de_los_vendibles() -> None:
    mezcla = (Tipologia(1, 50.0, 0.5), Tipologia(2, 100.0, 0.5))
    # Promedio 75 → N = 13; ⌊6,5⌋ = 6 y 6 (900 m²); restos iguales: la primera recibe una (950 m²).
    assert lote.repartir(1000.0, mezcla) == (Unidades(1, 50.0, 7), Unidades(2, 100.0, 6))
    mezcla = (Tipologia(1, 50.0, 0.3), Tipologia(3, 150.0, 0.7))
    # Promedio 120 → N = 8; ⌊2,4⌋ = 2 y ⌊5,6⌋ = 5 (850 m²); la de mayor resto (la segunda) entra justo.
    assert lote.repartir(1000.0, mezcla) == (Unidades(1, 50.0, 2), Unidades(3, 150.0, 6))
    # Con 990 m² la segunda no entra (1.000 > 990): la unidad va a la primera (900 m²).
    assert lote.repartir(990.0, mezcla) == (Unidades(1, 50.0, 3), Unidades(3, 150.0, 5))


def test_estacionamientos_del_articulo_539() -> None:
    # 9 chicos → ⌈9/4⌉ = 3; 2 grandes → 2; base 5; visitas ⌈0,75⌉ = 1.
    unidades = (Unidades(1, 55.0, 9), Unidades(3, 115.0, 2))
    assert lote.estacionamientos(unidades, NORMA_F1) == lote.Estacionamientos(5, 1, 6)
    assert lote.estacionamientos((Unidades(2, 80.0, 4),), NORMA_F1) == lote.Estacionamientos(4, 1, 5)
    assert lote.estacionamientos((Unidades(1, 50.0, 0),), NORMA_F1) == lote.Estacionamientos(0, 0, 0)


def test_avisos_de_minimos_del_lote() -> None:
    cap = lote.capacidad(Lote(400, 9), F1)
    assert any("Superficie mínima de lote: 450 m²" in a for a in cap.avisos)
    assert any("Frente mínimo de lote: 10 m" in a for a in cap.avisos)
    esquina = lote.capacidad(Lote(500, 12, None, True), F1)
    assert any("en esquina" in a for a in esquina.avisos)


def test_leer_mezcla_y_validaciones() -> None:
    assert lote.leer_mezcla("1:55:40,2:85:60") == (Tipologia(1, 55.0, 0.4), Tipologia(2, 85.0, 0.6))
    with pytest.raises(ValueError, match="dormitorios:m²:participación"):
        lote.leer_mezcla("1:55")
    with pytest.raises(ValueError, match="positivos"):
        Lote(0, 10)
    with pytest.raises(ValueError, match="categoría"):
        SupuestosCapacidad(categoria_retiro=4)
    with pytest.raises(ValueError, match="participación"):
        Tipologia(1, 50.0, 0.0)
