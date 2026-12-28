"""Las claves del piloto de lote en ``atlas.json`` (etapa 5): ``normativa``, ``lote_supuestos``,
``lotes_ejemplo`` y ``casos_paridad``.

* ``normativa``: por zona, cada regla con su valor, unidad, estado y una cita corta (artículo y página).
* ``lote_supuestos``: los supuestos de la capacidad y del residual, cada uno con su fuente o «supuesto», y
  los commits de las dependencias.
* ``lotes_ejemplo``: lotes **hipotéticos** (no son avisos) en las zonas cargadas, con la capacidad, el
  precio máximo y la sensibilidad de cada configuración, usando los precios del corredor del mismo JSON.
* ``casos_paridad``: entradas y salidas exactas de la capacidad y del precio máximo, para que la página
  implemente las mismas fórmulas en TypeScript y su prueba compruebe que dan lo mismo.

Necesita el extra ``lote`` (``factibilidad-inmobiliaria`` y ``control-obra`` fijados a un commit).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from atlas import residual
from atlas.lote import (
    CONFIGURACIONES_POR_OMISION,
    MEZCLA_POR_OMISION,
    Capacidad,
    Configuracion,
    Lote,
    Norma,
    SupuestosCapacidad,
    Tipologia,
    capacidad_con_norma,
)
from atlas.normativa import AVISO, Zona

AVISO_LOTE = (
    "Piloto: volumen simplificado con la normativa citada y supuestos visibles. "
    + AVISO
    + " Los lotes de ejemplo son hipotéticos; los precios de venta son precios pedidos, no de cierre."
)


def _r(valor: float, decimales: int = 2) -> float:
    return round(valor, decimales)


def _entero(valor: float | None) -> int | None:
    return None if valor is None else round(valor)


# ---- Normativa y supuestos -------------------------------------------------------------- #


def normativa_web(zonas: Mapping[str, Zona]) -> list[dict[str, Any]]:
    salida = []
    for zona in zonas.values():
        reglas = []
        for clave, regla in zona.reglas.items():
            reglas.append(
                {
                    "clave": clave,
                    "nombre": regla.nombre,
                    "valor": regla.valor,
                    "unidad": regla.unidad,
                    "estado": regla.estado,
                    "verificado_el": regla.verificado_el.isoformat() if regla.verificado_el else None,
                    "cita": zona.cita(clave) or None,
                    "url": zona.url(clave),
                    "nota": " ".join(regla.nota.split()) if regla.nota else None,
                }
            )
        salida.append(
            {
                "zona": zona.id,
                "nombre": zona.nombre,
                "codigo": zona.codigo,
                "corredor": zona.corredor,
                "ubicacion": " ".join(zona.ubicacion.split()),
                "aplicacion": " ".join(zona.aplicacion.split()),
                "aviso": " ".join(zona.aviso.split()),
                "reglas": reglas,
            }
        )
    return salida


def _supuesto(clave: str, nombre: str, valor: float | int | bool, unidad: str, fuente: str) -> dict[str, Any]:
    return {"clave": clave, "nombre": nombre, "valor": valor, "unidad": unidad, "fuente": fuente}


def supuestos_web(
    sup_cap: SupuestosCapacidad | None = None, sup_res: residual.SupuestosResidual | None = None
) -> dict[str, Any]:
    cap = sup_cap or SupuestosCapacidad()
    res = sup_res or residual.SupuestosResidual()
    atraso = residual.sobrecosto_atraso()
    fact = f"factibilidad-inmobiliaria@{residual.COMMIT_FACTIBILIDAD[:7]}"
    capacidad = [
        _supuesto(
            "vendible_computable",
            "m² vendibles / m² computables",
            cap.vendible_computable,
            "fracción",
            "supuesto (lo computable incluye muros y áreas comunes cerradas, art. 414)",
        ),
        _supuesto(
            "eficiencia",
            "Eficiencia: m² vendibles / m² construidos",
            cap.eficiencia,
            "fracción",
            f"supuesto (el de {fact}, config.EFICIENCIA)",
        ),
        _supuesto(
            "computable_por_planta",
            "Parte de cada planta que computa en el IA",
            cap.computable_por_planta,
            "fracción",
            "supuesto (no computan circulación común cerrada ni ascensores, art. 414)",
        ),
        _supuesto("planta_minima_m2", "Planta mínima que se construye", cap.planta_minima_m2, "m²", "supuesto"),
        _supuesto(
            "categoria_retiro",
            "Categoría de las fachadas hacia colindancias",
            cap.categoria_retiro,
            "1, 2 o 3",
            "supuesto (1.ª: dormitorios y estar, la más exigente)",
        ),
        _supuesto(
            "torre_aislada",
            "Torre aislada, sin basamento",
            cap.torre_aislada,
            "sí o no",
            "elección del proyecto: cambia el índice y quita los apoyos (Ley 1933, arts. 413, 432 y 434)",
        ),
        _supuesto("niveles_max", "Tope de niveles del cálculo", cap.niveles_max, "niveles", "supuesto"),
        _supuesto(
            "estacionamiento_80_exactos",
            "Departamentos de 80 m² exactos: plazas por departamento",
            1,
            "plazas",
            "supuesto (el art. 539 no cubre 80 m² exactos)",
        ),
        _supuesto(
            "redondeo_visitas",
            "Estacionamientos de visitas: redondeo hacia arriba",
            True,
            "sí o no",
            "supuesto (el art. 539 no dice cómo se redondea)",
        ),
    ]
    precio = [
        _supuesto(
            "costo_obra_m2",
            "Costo de obra (gruesa, fina e instalaciones)",
            res.costo_obra_m2,
            "USD por m² construido",
            f"supuesto (el de {fact}); no se encontró un índice público citable de la Cámara de la Construcción",
        ),
        _supuesto(
            "absorcion_fraccion_mes",
            "Absorción: fracción de las unidades que se vende por mes",
            round(res.absorcion_fraccion_mes, 6),
            "fracción por mes",
            f"supuesto (2 de 60 unidades por mes, la absorción de {fact}: 30 meses de venta)",
        ),
        _supuesto("meses_obra", "Plazo de obra", res.meses_obra, "meses", f"supuesto (el de {fact})"),
        _supuesto(
            "tasa_exigida",
            "Tasa exigida al capital propio (efectiva)",
            res.tasa_exigida,
            "anual",
            f"decisión del desarrollador (supuesto; el de {fact})",
        ),
        _supuesto(
            "sobrecosto_atraso_mes",
            "Gastos generales de obra por mes de atraso",
            round(atraso.fraccion_mes, 6),
            "fracción del costo de obra por mes",
            atraso.fuente,
        ),
        _supuesto(
            "precio_venta",
            "Precio de venta por tipología",
            True,
            "USD por m² vendible",
            "Atlas: mediana de USD/m² de los departamentos en venta activos del corredor, por dormitorios "
            f"(con menos de {residual.N_MINIMO}, la del corredor entero); precio pedido, no de cierre",
        ),
    ]
    for clave, nombre, valor, unidad, rotulo in residual.supuestos_de_factibilidad():
        precio.append(_supuesto(clave, nombre, valor, unidad, f"{rotulo} ({fact})"))
    return {
        "aviso": AVISO_LOTE,
        "capacidad": capacidad,
        "precio_maximo": precio,
        "escenarios": [
            {
                "clave": e.clave,
                "nombre": e.nombre,
                "costo": e.costo,
                "precio": e.precio,
                "meses_atraso": e.meses_atraso,
            }
            for e in residual.ESCENARIOS
        ],
        "dependencias": [
            {
                "nombre": "factibilidad-inmobiliaria",
                "repo": f"https://github.com/{residual.REPO_FACTIBILIDAD}",
                "commit": residual.COMMIT_FACTIBILIDAD,
                "uso": "método residual: inmobiliario.flujos.precio_maximo_terreno y sus Parametros",
            },
            {
                "nombre": "control-obra",
                "repo": f"https://github.com/{residual.REPO_CONTROL_OBRA}",
                "commit": residual.COMMIT_CONTROL_OBRA,
                "uso": "gastos generales de obra por semana sobre el costo directo (efecto del atraso)",
            },
        ],
    }


# ---- Capacidad, precio y sensibilidad en JSON ------------------------------------------- #


def lote_dict(lote: Lote) -> dict[str, Any]:
    return {"superficie": lote.superficie, "frente": lote.frente, "fondo": lote.fondo, "esquina": lote.esquina}


def mezcla_dict(mezcla: Iterable[Tipologia]) -> list[dict[str, Any]]:
    return [{"d": t.dormitorios, "m2": t.m2, "p": _r(t.participacion, 6)} for t in mezcla]


def supuestos_capacidad_dict(sup: SupuestosCapacidad) -> dict[str, Any]:
    return {
        "vendible_computable": sup.vendible_computable,
        "eficiencia": sup.eficiencia,
        "computable_por_planta": sup.computable_por_planta,
        "planta_minima_m2": sup.planta_minima_m2,
        "categoria_retiro": sup.categoria_retiro,
        "ecosostenible": sup.ecosostenible,
        "torre_aislada": sup.torre_aislada,
        "niveles_max": sup.niveles_max,
    }


def capacidad_dict(cap: Capacidad, *, plantas: bool = True) -> dict[str, Any]:
    return {
        "huella_m2": _r(cap.huella_m2),
        "ocupacion": _r(cap.ocupacion, 4),
        "m2_computables_norma": _r(cap.m2_computables_norma),
        "m2_computables": _r(cap.m2_computables),
        "limitado_por": cap.limitado_por,
        "pisos": cap.pisos,
        "niveles_basamento": cap.niveles_basamento,
        "niveles_torre": cap.niveles_torre,
        "altura_m": _r(cap.altura_m),
        "m2_vendibles": _r(cap.m2_vendibles),
        "m2_vendibles_usados": _r(cap.m2_vendibles_usados),
        "m2_construidos": _r(cap.m2_construidos),
        "eficiencia_efectiva": _r(cap.eficiencia_efectiva, 4),
        "unidades": [{"d": u.dormitorios, "m2": u.m2, "n": u.n} for u in cap.unidades],
        "unidades_total": cap.unidades_total,
        "estacionamientos": {
            "base": cap.estacionamientos.base,
            "visitas": cap.estacionamientos.visitas,
            "total": cap.estacionamientos.total,
        },
        "m2_estacionamiento": _r(cap.m2_estacionamiento),
        "area_uso_colectivo_m2": _r(cap.area_uso_colectivo_m2),
        "plantas": [
            {"n": p.nivel, "parte": p.parte, "m2": _r(p.m2), "computable": _r(p.computable)} for p in cap.plantas
        ]
        if plantas
        else None,
        "avisos": list(cap.avisos),
    }


def evaluacion_dict(ev: residual.Evaluacion) -> dict[str, Any]:
    pm = ev.precio_maximo
    p = ev.parametros
    return {
        "nombre": ev.configuracion.nombre,
        "mezcla": mezcla_dict(ev.configuracion.mezcla),
        "supuestos": supuestos_capacidad_dict(ev.configuracion.supuestos),
        "capacidad": capacidad_dict(ev.capacidad),
        "precios": [
            {"d": d, "um2": _entero(pt.usd_m2), "n": pt.n, "fuente": pt.fuente} for d, pt in ev.precios.items()
        ],
        "precio_m2": _r(p.precio_m2) if p is not None else None,
        "absorcion": _r(p.absorcion, 4) if p is not None else None,
        "ventas_usd": _entero(pm.ventas) if pm else None,
        "precio_maximo": _entero(pm.precio) if pm else None,
        "precio_maximo_m2_lote": _entero(pm.precio / ev.capacidad.lote.superficie) if pm else None,
        "incidencia": _r(pm.precio / pm.ventas, 4) if pm and pm.ventas > 0 else None,
        "metodo": pm.metodo if pm else None,
        "sensibilidad": [
            {
                "clave": s.escenario.clave,
                "nombre": s.escenario.nombre,
                "precio_maximo": round(s.precio_maximo),
                "delta": round(s.delta),
                "delta_pct": _r(s.delta_pct, 4) if s.delta_pct is not None else None,
            }
            for s in ev.sensibilidad
        ],
    }


# ---- Lotes de ejemplo (hipotéticos) ----------------------------------------------------- #


@dataclass(frozen=True)
class LoteEjemplo:
    id: str
    nombre: str
    zona: str
    lote: Lote


#: Lotes **hipotéticos**: no son avisos ni terrenos reales. Medidas redondas en las dos fajas cargadas.
LOTES_EJEMPLO = (
    LoteEjemplo(
        "ej-f1-medianero", "Lote hipotético F1-A (medianero, 20 × 30 m)", "f1-segundo-anillo", Lote(600, 20, 30)
    ),
    LoteEjemplo(
        "ej-f1-esquina", "Lote hipotético F1-B (esquina, 25 × 36 m)", "f1-segundo-anillo", Lote(900, 25, 36, True)
    ),
    LoteEjemplo(
        "ej-f3-medianero", "Lote hipotético F3-A (medianero, 25 × 40 m)", "f3-cristo-redentor", Lote(1000, 25, 40)
    ),
    LoteEjemplo(
        "ej-f3-esquina", "Lote hipotético F3-B (esquina, 40 × 50 m)", "f3-cristo-redentor", Lote(2000, 40, 50, True)
    ),
)


def lotes_ejemplo_web(
    zonas: Mapping[str, Zona],
    unidades: Sequence[Mapping[str, Any]],
    lotes: Sequence[LoteEjemplo] = LOTES_EJEMPLO,
    configuraciones: Sequence[Configuracion] = CONFIGURACIONES_POR_OMISION,
) -> list[dict[str, Any]]:
    salida = []
    for ejemplo in lotes:
        zona = zonas.get(ejemplo.zona)
        if zona is None or zona.corredor is None:
            continue
        dormitorios = {t.dormitorios for c in configuraciones for t in c.mezcla}
        precios = residual.precios_del_corredor(unidades, zona.corredor, dormitorios)
        salida.append(
            {
                "id": ejemplo.id,
                "nombre": ejemplo.nombre,
                "hipotetico": True,
                "zona": zona.id,
                "corredor": zona.corredor,
                "lote": lote_dict(ejemplo.lote),
                "configuraciones": [
                    evaluacion_dict(residual.evaluar(ejemplo.lote, zona, c, precios)) for c in configuraciones
                ],
            }
        )
    return salida


# ---- Casos de paridad ------------------------------------------------------------------- #

_ECO = replace(SupuestosCapacidad(), ecosostenible=True)
_AISLADA = replace(SupuestosCapacidad(), torre_aislada=True)
#: (id, zona, lote, mezcla, supuestos): cubren medianero y esquina, las dos fajas, límite por índice y por
#: retiros, incentivo ecosostenible (con y sin el terreno mínimo), torre aislada, otra categoría de retiro,
#: departamentos de 80 m² exactos y lotes chicos.
CASOS_CAPACIDAD: tuple[tuple[str, str, Lote, tuple[Tipologia, ...], SupuestosCapacidad], ...] = (
    ("cap-01", "f1-segundo-anillo", Lote(600, 20, 30), MEZCLA_POR_OMISION, SupuestosCapacidad()),
    ("cap-02", "f1-segundo-anillo", Lote(900, 25, 36, True), MEZCLA_POR_OMISION, SupuestosCapacidad()),
    ("cap-03", "f1-segundo-anillo", Lote(1200, 30), CONFIGURACIONES_POR_OMISION[0].mezcla, SupuestosCapacidad()),
    ("cap-04", "f1-segundo-anillo", Lote(1200, 30), CONFIGURACIONES_POR_OMISION[2].mezcla, _ECO),
    ("cap-05", "f1-segundo-anillo", Lote(450, 10, 45), MEZCLA_POR_OMISION, SupuestosCapacidad()),
    ("cap-06", "f1-segundo-anillo", Lote(800, 20, 40), (Tipologia(2, 80.0, 1.0),), SupuestosCapacidad()),
    ("cap-07", "f3-cristo-redentor", Lote(1000, 25, 40), MEZCLA_POR_OMISION, SupuestosCapacidad()),
    ("cap-08", "f3-cristo-redentor", Lote(2000, 40, 50, True), MEZCLA_POR_OMISION, SupuestosCapacidad()),
    (
        "cap-09",
        "f3-cristo-redentor",
        Lote(1500, 30, 50),
        (Tipologia(0, 35.0, 0.3), Tipologia(1, 52.0, 0.7)),
        replace(SupuestosCapacidad(), categoria_retiro=3, eficiencia=0.75),
    ),
    (
        "cap-10",
        "f3-cristo-redentor",
        Lote(3000, 50, 60),
        CONFIGURACIONES_POR_OMISION[2].mezcla,
        replace(SupuestosCapacidad(), niveles_max=12, planta_minima_m2=300.0),
    ),
    ("cap-11", "f1-segundo-anillo", Lote(1200, 30), MEZCLA_POR_OMISION, _AISLADA),
    ("cap-12", "f3-cristo-redentor", Lote(2000, 40, 50, True), MEZCLA_POR_OMISION, _AISLADA),
    ("cap-13", "f1-segundo-anillo", Lote(600, 20, 30), MEZCLA_POR_OMISION, _ECO),
)

#: Lotes con precios fijos (USD/m² por dormitorios) para los casos del precio máximo: no dependen del Atlas.
PRECIOS_PARIDAD = {0: 1700.0, 1: 1650.0, 2: 1600.0, 3: 1550.0}


def caso_capacidad(
    id_caso: str, zona: Zona, lote: Lote, mezcla: Sequence[Tipologia], sup: SupuestosCapacidad
) -> dict[str, Any]:
    norma = Norma.desde_zona(zona)
    cap = capacidad_con_norma(lote, norma, mezcla, sup)
    return {
        "id": id_caso,
        "tipo": "capacidad",
        "zona": zona.id,
        "lote": lote_dict(lote),
        "norma": norma.como_dict(),
        "mezcla": mezcla_dict(cap.mezcla),
        "supuestos": supuestos_capacidad_dict(sup),
        "salida": capacidad_dict(cap),
    }


def casos_paridad_web(zonas: Mapping[str, Zona]) -> list[dict[str, Any]]:
    """13 casos de capacidad y 8 de precio máximo (4 lotes en el caso base y 4 escenarios)."""
    casos = [
        caso_capacidad(id_caso, zonas[zona], lote, mezcla, sup)
        for id_caso, zona, lote, mezcla, sup in CASOS_CAPACIDAD
        if zona in zonas
    ]
    sobrecosto = residual.sobrecosto_atraso().fraccion_mes
    de_capacidad = {"cap-01": None, "cap-02": "atraso_6", "cap-07": "costo_20", "cap-08": "precio_15"}
    numero = 1
    for id_caso, zona_id, lote, mezcla, sup in CASOS_CAPACIDAD:
        if id_caso not in de_capacidad or zona_id not in zonas:
            continue
        cap = capacidad_con_norma(lote, Norma.desde_zona(zonas[zona_id]), mezcla, sup)
        base = residual.parametros(cap, PRECIOS_PARIDAD)
        variantes: list[tuple[str, Any]] = [("caso base", base)]
        clave = de_capacidad[id_caso]
        if clave is not None:
            escenario = next(e for e in residual.ESCENARIOS if e.clave == clave)
            variantes.append((escenario.nombre, residual.aplicar(base, escenario, sobrecosto)))
        else:
            variantes.append(("con precio pedido de USD 650.000", replace(base, precio_terreno=650_000.0)))
        for descripcion, params in variantes:
            pm = residual.precio_maximo(params)
            casos.append(
                {
                    "id": f"res-{numero:02d}",
                    "tipo": "precio_maximo",
                    "descripcion": f"{id_caso} con los precios fijos de la paridad, {descripcion}",
                    "parametros": residual.como_dict(params),
                    "salida": {"precio_maximo": _r(pm.precio), "metodo": pm.metodo, "ventas_usd": _r(pm.ventas)},
                }
            )
            numero += 1
    return casos


def seccion(zonas: Mapping[str, Zona], unidades: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Las cuatro claves del lote para ``atlas.json``."""
    return {
        "normativa": normativa_web(zonas),
        "lote_supuestos": supuestos_web(),
        "lotes_ejemplo": lotes_ejemplo_web(zonas, unidades),
        "casos_paridad": casos_paridad_web(zonas),
    }


# ---- Ficha de texto (atlas lote) -------------------------------------------------------- #


def _miles(valor: float | None, decimales: int = 0) -> str:
    if valor is None:
        return "—"
    texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "§").replace(".", ",").replace("§", ".")


def _pct(valor: float | None, signo: bool = False) -> str:
    if valor is None:
        return "—"
    texto = _miles(valor * 100, 1) + " %"
    return ("+" if signo and valor > 0 else "") + texto


def _tabla(encabezado: Sequence[str], filas: Sequence[Sequence[str]]) -> list[str]:
    lineas = ["| " + " | ".join(encabezado) + " |", "|" + "---|" * len(encabezado)]
    lineas += ["| " + " | ".join(fila) + " |" for fila in filas]
    return lineas


def _valor(valor: object) -> str:
    if valor is None:
        return "—"
    if isinstance(valor, bool):
        return "sí" if valor else "no"
    if isinstance(valor, int | float):
        return f"{valor:g}".replace(".", ",")
    return str(valor)


#: Reglas que la ficha muestra (las que usa el cálculo y las que lo condicionan).
REGLAS_FICHA = (
    "uso_suelo",
    "indice_aprovechamiento",
    "indice_aprovechamiento_torre_aislada",
    "retiro_frontal_obligatorio",
    "linea_maxima_construccion",
    "retiro_frontal_esquina",
    "niveles_basamento",
    "altura_piso_a_piso",
    "apoyo_colindancias_basamento",
    "retiro_primera_categoria",
    "retiro_segunda_categoria",
    "retiro_tercera_categoria",
    "incremento_torre_primera",
    "incremento_torre_segunda",
    "incremento_torre_tercera",
    "altura_maxima",
    "incentivo_ecosostenible",
    "superficie_minima_ecosostenible",
    "estacionamiento_mayor_80",
    "estacionamiento_menor_80",
    "estacionamiento_visitas",
    "modulo_estacionamiento",
    "area_uso_colectivo",
)


def ficha(
    lote: Lote,
    zona: Zona,
    evaluaciones: Sequence[residual.Evaluacion],
    origen_precios: str,
    sup_res: residual.SupuestosResidual,
) -> str:
    """La ficha del lote en Markdown: capacidad, precio máximo, sensibilidad, reglas y supuestos."""
    tipo = "esquina" if lote.esquina else "medianero"
    lineas = [
        f"# Lote en {zona.nombre} ({zona.codigo})",
        "",
        f"Lote: {_miles(lote.superficie)} m², frente {_miles(lote.frente, 2)} m, fondo "
        f"{_miles(lote.profundidad, 2)} m, {tipo}. Corredor: {zona.corredor or '—'}. Precios: {origen_precios}.",
        "",
        "## Capacidad",
        "",
    ]
    nombres = [e.configuracion.nombre for e in evaluaciones]
    caps = [e.capacidad for e in evaluaciones]
    filas = [
        ["Huella (planta baja), m²", *[_miles(c.huella_m2) for c in caps]],
        ["Ocupación del terreno", *[_pct(c.ocupacion) for c in caps]],
        ["m² computables (IA × superficie)", *[_miles(c.m2_computables_norma) for c in caps]],
        ["m² computables alcanzados", *[_miles(c.m2_computables) for c in caps]],
        [
            "Limita",
            *[
                {"indice": "el índice", "retiros": "los retiros", "niveles_max": "el tope"}[c.limitado_por]
                for c in caps
            ],
        ],
        ["Pisos (basamento + torre)", *[f"{c.pisos} ({c.niveles_basamento} + {c.niveles_torre})" for c in caps]],
        ["Altura, m", *[_miles(c.altura_m, 1) for c in caps]],
        ["m² vendibles (en departamentos)", *[_miles(c.m2_vendibles_usados) for c in caps]],
        ["m² construidos", *[_miles(c.m2_construidos) for c in caps]],
        ["Eficiencia efectiva", *[_pct(c.eficiencia_efectiva) for c in caps]],
        [
            "Departamentos",
            *[
                f"{c.unidades_total} (" + ", ".join(f"{u.n}×{u.dormitorios}d {u.m2:g} m²" for u in c.unidades) + ")"
                for c in caps
            ],
        ],
        [
            "Estacionamientos (tipología + visitas)",
            *[f"{c.estacionamientos.total} ({c.estacionamientos.base} + {c.estacionamientos.visitas})" for c in caps],
        ],
    ]
    lineas += _tabla(["", *nombres], filas)
    lineas += ["", "## Precio máximo de compra (método residual de factibilidad-inmobiliaria)", ""]
    pms = [e.precio_maximo for e in evaluaciones]
    filas = [
        [
            "Precio de venta promedio, USD/m²",
            *[_miles(e.parametros.precio_m2) if e.parametros is not None else "—" for e in evaluaciones],
        ],
        ["Ventas, USD", *[_miles(p.ventas) if p else "—" for p in pms]],
        ["**Precio máximo del lote, USD**", *[f"**{_miles(p.precio)}**" if p else "sin precio" for p in pms]],
        ["USD por m² de lote", *[_miles(p.precio / lote.superficie) if p else "—" for p in pms]],
        ["Incidencia en las ventas", *[_pct(p.precio / p.ventas) if p and p.ventas else "—" for p in pms]],
    ]
    lineas += _tabla(["", *nombres], filas)
    lineas += ["", "## Sensibilidad (precio máximo y cambio contra el caso base)", ""]
    filas = []
    for i, escenario in enumerate(residual.ESCENARIOS):
        fila = [escenario.nombre]
        for e in evaluaciones:
            if not e.sensibilidad:
                fila.append("—")
                continue
            s = e.sensibilidad[i]
            fila.append(f"{_miles(s.precio_maximo)} ({_pct(s.delta_pct, signo=True).replace('-', '−')})")
        filas.append(fila)
    lineas += _tabla(["", *nombres], filas)
    avisos = sorted({a for c in caps for a in c.avisos})
    if any(e.precio_maximo is None for e in evaluaciones):
        avisos.append("Sin precio de venta del corredor para alguna tipología (n < 5): no hay precio máximo")
    if avisos:
        lineas += ["", "Avisos:", *[f"- {a}" for a in avisos]]

    lineas += ["", "## Reglas usadas", ""]
    for clave in REGLAS_FICHA:
        if clave not in zona.reglas:
            continue
        regla = zona.reglas[clave]
        valor = _valor(regla.valor)
        unidad = f" {regla.unidad}" if regla.unidad else ""
        lineas.append(f"- {regla.nombre}: {valor}{unidad} ({regla.estado}; {zona.cita(clave)})")
    pendientes = zona.por_verificar()
    if pendientes:
        lineas += ["", "Por verificar:"]
        for clave in pendientes:
            regla = zona.reglas[clave]
            lineas.append(f"- {regla.nombre}: {' '.join((regla.nota or '').split())}")

    sup = evaluaciones[0].configuracion.supuestos if evaluaciones else SupuestosCapacidad()
    absorcion = (
        f"{_miles(sup_res.absorcion, 2)} unidades por mes"
        if sup_res.absorcion is not None
        else f"{_pct(sup_res.absorcion_fraccion_mes)} de las unidades por mes"
    )
    atraso = sup_res.sobrecosto_atraso_mes
    fuente_atraso = "dado" if atraso is not None else "control-obra"
    if atraso is None:
        atraso = residual.sobrecosto_atraso().fraccion_mes
    lineas += [
        "",
        "## Supuestos (no salen de la norma ni del Atlas)",
        "",
        f"- Vendible / computable: {_pct(sup.vendible_computable)}; eficiencia vendible / construido: "
        f"{_pct(sup.eficiencia)}; computable por planta: {_pct(sup.computable_por_planta)}; planta mínima "
        f"{_miles(sup.planta_minima_m2)} m²; retiros de {sup.categoria_retiro}.ª categoría hacia colindancias"
        + ("; con incentivo ecosostenible" if sup.ecosostenible else "")
        + ("; torre aislada, sin basamento" if sup.torre_aislada else "; con basamento apoyado"),
        f"- Costo de obra: USD {_miles(sup_res.costo_obra_m2)} por m² construido; plazo de obra "
        f"{sup_res.meses_obra} meses; absorción {absorcion}; tasa exigida {_pct(sup_res.tasa_exigida)} anual",
        f"- Atraso: {_pct(atraso)} del costo de obra por mes ({fuente_atraso}), además del costo financiero "
        "dentro del residual",
        f"- El resto de los parámetros, como los trae factibilidad-inmobiliaria@{residual.COMMIT_FACTIBILIDAD[:7]}",
        "",
        f"> {AVISO_LOTE}",
    ]
    return "\n".join(lineas) + "\n"
