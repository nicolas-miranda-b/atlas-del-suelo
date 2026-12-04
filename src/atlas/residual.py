"""Precio máximo de compra de un lote: el método residual de ``factibilidad-inmobiliaria``.

No se copia código: ``factibilidad-inmobiliaria`` es una dependencia fijada a un commit (extra ``lote``)
y este módulo es un adaptador fino que arma sus :class:`inmobiliario.config.Parametros` con lo que sale
del lote y del Atlas, y llama a :func:`inmobiliario.flujos.precio_maximo_terreno` (el precio del terreno
que deja el VAN del capital propio en cero a la tasa exigida, con flujos mensuales, preventa, crédito
constructor, IT e IUE).

Qué cambia respecto de los supuestos simulados de ese repositorio:

* la mezcla (``TIPOLOGIAS``) sale de la capacidad del lote (:mod:`atlas.lote`): unidades, m² vendibles y
  m² construidos;
* el precio de venta por m² sale del corredor: la **mediana de USD/m² del Atlas por tipología**
  (dormitorios) de los departamentos en venta activos; con menos de 5 avisos en la tipología, la del
  corredor entero; es precio pedido, no de cierre;
* costo de obra, absorción, plazo y tasa exigida son **supuestos visibles** (:class:`SupuestosResidual`);
  el resto de los parámetros quedan como los trae ``factibilidad-inmobiliaria`` y se listan con su rótulo.

Sensibilidad: costos +10 % y +20 %, precio de venta −10 % y −15 %, obra 3 y 6 meses más larga. El atraso
corre dentro del residual (la entrega y las escrituras se corren, siguen los gastos generales y los
intereses) y además encarece la obra con los gastos generales de obra por mes que salen de
``control-obra`` (:func:`sobrecosto_atraso`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, fields, replace
from statistics import median
from typing import Any, Literal

from atlas.lote import Capacidad, Configuracion, Lote, capacidad
from atlas.normativa import Zona

REPO_FACTIBILIDAD = "nicolas-miranda-b/factibilidad-inmobiliaria"
COMMIT_FACTIBILIDAD = "9d064d152ee295819571c6983da84d2c4ad292a0"
REPO_CONTROL_OBRA = "nicolas-miranda-b/control-obra"
COMMIT_CONTROL_OBRA = "4d1ccfdf755ed40dd776f83ea372656e4a8cb071"
SEMANAS_POR_MES = 52 / 12
N_MINIMO = 5

FuentePrecio = Literal["tipologia", "corredor", "manual", "sin_dato"]


class FaltaExtraLote(ImportError):
    """Falta el extra ``lote`` (``pip install -e .[lote]``)."""


def _inmobiliario() -> tuple[Any, Any, Any, Any]:
    try:
        from inmobiliario import config, flujos
    except ImportError as error:  # pragma: no cover - depende de lo instalado
        raise FaltaExtraLote("el precio máximo necesita el extra lote: pip install -e '.[lote]'") from error
    return config.Parametros, flujos.precio_maximo_terreno, flujos.flujos, config.DESCRIPCIONES


@dataclass(frozen=True)
class SobrecostoAtraso:
    """Gastos generales de obra por mes de atraso, en fracción del costo directo (de ``control-obra``)."""

    fraccion_mes: float
    gastos_generales_bs_sem: float
    costo_directo_bs: float
    fuente: str


def sobrecosto_atraso() -> SobrecostoAtraso:
    """Los gastos generales de obra por semana sobre el costo directo de la obra de ``control-obra``.

    Allí una semana más de obra cuesta los gastos generales (dirección técnica, residente, obrador, grúa,
    seguros) aparte del costo directo de las partidas; aquí se pasa a meses (52/12 semanas) y a fracción del
    costo directo, para sumarlo al costo de obra del residual por cada mes de atraso. La multa del contrato
    no entra: la cobra el desarrollador, no la paga. Son **supuestos** de ese repositorio.
    """
    try:
        from obra.config import SupuestosCosto
        from obra.red import obra
    except ImportError as error:  # pragma: no cover - depende de lo instalado
        raise FaltaExtraLote("el atraso necesita el extra lote: pip install -e '.[lote]'") from error
    semanal = float(SupuestosCosto().gastos_generales_bs_sem)
    directo = float(obra().presupuesto_total)
    return SobrecostoAtraso(
        fraccion_mes=semanal * SEMANAS_POR_MES / directo,
        gastos_generales_bs_sem=semanal,
        costo_directo_bs=directo,
        fuente=(
            f"control-obra@{COMMIT_CONTROL_OBRA[:7]}: gastos generales de obra Bs {_miles(semanal)} por semana "
            f"(SupuestosCosto) sobre un costo directo de Bs {_miles(directo)} (red de la obra), × 52/12; supuestos "
            "de ese repositorio"
        ),
    )


def _miles(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


#: La absorción de factibilidad-inmobiliaria (2 unidades por mes en un edificio de 60), como fracción de
#: las unidades: con ella todo proyecto tarda lo mismo en venderse (30 meses), sea del tamaño que sea.
ABSORCION_FRACCION = 2.0 / 60


@dataclass(frozen=True)
class SupuestosResidual:
    """Lo que el residual no saca del Atlas ni de la norma. **Supuestos**, visibles."""

    costo_obra_m2: float = 480.0  # USD por m² construido (el supuesto de factibilidad-inmobiliaria)
    absorcion_fraccion_mes: float = ABSORCION_FRACCION  # fracción de las unidades que se vende por mes
    absorcion: float | None = None  # unidades por mes; si se da, manda sobre la fracción
    meses_obra: int = 24
    tasa_exigida: float = 0.20  # anual efectiva sobre el capital propio
    sobrecosto_atraso_mes: float | None = None  # None: el de control-obra

    def __post_init__(self) -> None:
        absorcion = self.absorcion if self.absorcion is not None else self.absorcion_fraccion_mes
        if self.costo_obra_m2 <= 0 or absorcion <= 0 or self.meses_obra < 1:
            raise ValueError("costo, absorción y plazo de obra tienen que ser positivos")


@dataclass(frozen=True)
class PrecioTipologia:
    dormitorios: int
    usd_m2: float | None
    n: int
    fuente: FuentePrecio


def _categoria(d: int) -> int:
    return min(d, 4)


def precios_del_corredor(
    unidades: Iterable[Mapping[str, Any]], corredor: str, dormitorios: Iterable[int], *, n_minimo: int = N_MINIMO
) -> dict[int, PrecioTipologia]:
    """Mediana de USD/m² por tipología en el corredor (``unidades`` con las claves de ``atlas.json``).

    Con menos de ``n_minimo`` avisos con USD/m² en la tipología se usa la mediana del corredor entero; si
    tampoco llega, el precio queda nulo (``sin_dato``) y no hay precio máximo.
    """
    del_corredor = [u for u in unidades if u.get("c") == corredor and u.get("um2")]
    todos = [float(u["um2"]) for u in del_corredor]
    salida = {}
    for d in sorted(set(dormitorios)):
        propios = [
            float(u["um2"]) for u in del_corredor if u.get("d") is not None and _categoria(u["d"]) == _categoria(d)
        ]
        if len(propios) >= n_minimo:
            salida[d] = PrecioTipologia(d, median(propios), len(propios), "tipologia")
        elif len(todos) >= n_minimo:
            salida[d] = PrecioTipologia(d, median(todos), len(todos), "corredor")
        else:
            salida[d] = PrecioTipologia(d, None, len(propios), "sin_dato")
    return salida


def precio_m2_promedio(cap: Capacidad, precios: Mapping[int, float]) -> float:
    """Precio de lista promedio ponderado por m² vendibles: Σ nᵢ·m2ᵢ·Pᵢ / Σ nᵢ·m2ᵢ."""
    vendidos = sum(u.n * u.m2 for u in cap.unidades)
    return sum(u.n * u.m2 * precios[u.dormitorios] for u in cap.unidades) / vendidos


def parametros(
    cap: Capacidad, precios: Mapping[int, float], sup: SupuestosResidual | None = None, precio_terreno: float = 0.0
) -> Any:
    """Los ``Parametros`` de ``factibilidad-inmobiliaria`` para el lote (el resto, como los trae ese repo)."""
    parametros_cls, _, _, _ = _inmobiliario()
    sup = sup or SupuestosResidual()
    if cap.unidades_total <= 0:
        raise ValueError("el lote no da para ningún departamento")
    return parametros_cls(
        precio_terreno=precio_terreno,
        superficie_lote_m2=cap.lote.superficie,
        unidades=cap.unidades_total,
        m2_vendibles=cap.m2_vendibles_usados,
        m2_construidos=cap.m2_construidos,
        precio_m2=precio_m2_promedio(cap, precios),
        costo_obra_m2=sup.costo_obra_m2,
        absorcion=absorcion(cap.unidades_total, sup),
        meses_obra=sup.meses_obra,
        tasa_exigida=sup.tasa_exigida,
    )


def absorcion(unidades: int, sup: SupuestosResidual) -> float:
    """Unidades por mes: la dada, o ``unidades × absorcion_fraccion_mes``."""
    return sup.absorcion if sup.absorcion is not None else unidades * sup.absorcion_fraccion_mes


def como_dict(p: Any) -> dict[str, Any]:
    """Los ``Parametros`` como diccionario plano (lo que va a los casos de paridad)."""
    datos: dict[str, Any] = asdict(p)
    return datos


def desde_dict(datos: Mapping[str, Any]) -> Any:
    parametros_cls, _, _, _ = _inmobiliario()
    return parametros_cls(**datos)


@dataclass(frozen=True)
class PrecioMaximo:
    precio: float  # USD; negativo si ni regalado el lote alcanza la tasa exigida
    metodo: str  # "cerrado" o "biseccion" (de factibilidad-inmobiliaria)
    ventas: float  # suma de los contratos (USD)


def precio_maximo(p: Any) -> PrecioMaximo:
    _, resolver, flujos, _ = _inmobiliario()
    pm = resolver(p)
    ventas = flujos(p, calcular_tir=False).indicadores.ingresos
    return PrecioMaximo(float(pm.precio), str(pm.metodo), float(ventas))


@dataclass(frozen=True)
class Escenario:
    clave: str
    nombre: str
    costo: float = 1.0  # multiplica el costo de obra
    precio: float = 1.0  # multiplica el precio de venta
    meses_atraso: int = 0  # se suman al plazo de obra


ESCENARIOS: tuple[Escenario, ...] = (
    Escenario("costo_10", "Costos +10 %", costo=1.10),
    Escenario("costo_20", "Costos +20 %", costo=1.20),
    Escenario("precio_10", "Precio de venta −10 %", precio=0.90),
    Escenario("precio_15", "Precio de venta −15 %", precio=0.85),
    Escenario("atraso_3", "Obra 3 meses más larga", meses_atraso=3),
    Escenario("atraso_6", "Obra 6 meses más larga", meses_atraso=6),
)


def aplicar(p: Any, escenario: Escenario, sobrecosto_mes: float) -> Any:
    """``costo_obra_m2 × costo × (1 + sobrecosto_mes × meses)``, ``precio_m2 × precio``, ``meses_obra + meses``."""
    return replace(
        p,
        costo_obra_m2=p.costo_obra_m2 * escenario.costo * (1 + sobrecosto_mes * escenario.meses_atraso),
        precio_m2=p.precio_m2 * escenario.precio,
        meses_obra=p.meses_obra + escenario.meses_atraso,
    )


@dataclass(frozen=True)
class ResultadoEscenario:
    escenario: Escenario
    precio_maximo: float
    metodo: str
    delta: float  # contra el caso base, USD
    delta_pct: float | None  # contra el caso base, fracción (None si el base es 0 o negativo)


def sensibilidad(
    p: Any, base: PrecioMaximo, sobrecosto_mes: float, escenarios: Sequence[Escenario] = ESCENARIOS
) -> list[ResultadoEscenario]:
    salida = []
    for escenario in escenarios:
        pm = precio_maximo(aplicar(p, escenario, sobrecosto_mes))
        delta = pm.precio - base.precio
        salida.append(
            ResultadoEscenario(escenario, pm.precio, pm.metodo, delta, delta / base.precio if base.precio > 0 else None)
        )
    return salida


@dataclass(frozen=True)
class Evaluacion:
    """Un lote con una configuración: capacidad, precios del corredor, precio máximo y sensibilidad."""

    configuracion: Configuracion
    capacidad: Capacidad
    precios: dict[int, PrecioTipologia]
    parametros: Any | None
    precio_maximo: PrecioMaximo | None
    sensibilidad: list[ResultadoEscenario]


def evaluar(
    lote: Lote,
    zona: Zona,
    configuracion: Configuracion,
    precios: Mapping[int, PrecioTipologia],
    supuestos: SupuestosResidual | None = None,
) -> Evaluacion:
    sup = supuestos or SupuestosResidual()
    cap = capacidad(lote, zona, configuracion.mezcla, configuracion.supuestos)
    propios = {d: precios[d] for d in sorted({u.dormitorios for u in cap.unidades})}
    if cap.unidades_total <= 0 or any(p.usd_m2 is None for p in propios.values()):
        return Evaluacion(configuracion, cap, propios, None, None, [])
    valores = {d: float(p.usd_m2) for d, p in propios.items() if p.usd_m2 is not None}
    params = parametros(cap, valores, sup)
    base = precio_maximo(params)
    sobrecosto = sup.sobrecosto_atraso_mes
    if sobrecosto is None:
        sobrecosto = sobrecosto_atraso().fraccion_mes
    return Evaluacion(configuracion, cap, propios, params, base, sensibilidad(params, base, sobrecosto))


def supuestos_de_factibilidad() -> list[tuple[str, str, Any, str, str]]:
    """(clave, nombre, valor, unidad, rótulo) de los parámetros que quedan como los trae ese repo."""
    parametros_cls, _, _, descripciones = _inmobiliario()
    propios = {
        "precio_terreno",
        "superficie_lote_m2",
        "unidades",
        "m2_vendibles",
        "m2_construidos",
        "precio_m2",
        "costo_obra_m2",
        "absorcion",
        "meses_obra",
        "tasa_exigida",
    }
    defecto = parametros_cls()
    salida = []
    for campo in fields(defecto):
        if campo.name in propios:
            continue
        nombre, unidad, rotulo = descripciones[campo.name]
        salida.append((campo.name, str(nombre), getattr(defecto, campo.name), str(unidad), str(rotulo)))
    return salida
