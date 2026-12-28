"""Capacidad de un lote: cuántos m² y departamentos entran con la normativa de su zona.

Un volumen simplificado y explícito, piso por piso, que se puede repetir en el navegador con las mismas
fórmulas (``docs/metodo.md`` §22). Entra un lote rectangular (superficie, frente, fondo, si es esquina)
y las reglas numéricas de su zona (:class:`Norma`, de ``config/normativa/<zona>.yaml``); salen:

* la planta de cada nivel: basamento con el retiro frontal (5 m en la planta baja, la línea de voladizo
  desde el nivel 2) y apoyo parcial a colindancias; torre en el retiro de 5 m, con retiros laterales y de
  fondo que crecen por nivel. O la **torre aislada**, sin basamento ni apoyos, que tiene otro índice;
* m² computables: el índice de aprovechamiento × la superficie, salvo que los retiros no dejen llegar;
* m² vendibles (una fracción de lo computable) y construidos (vendibles / eficiencia, y al menos lo
  computable más los estacionamientos);
* departamentos según una mezcla de tipologías, y los estacionamientos que pide la norma.

Las fracciones que no salen de la norma son **supuestos visibles** (:class:`SupuestosCapacidad`). Es un
piloto: no reemplaza un anteproyecto, una consulta al municipio ni un estudio de suelo.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal

from atlas.normativa import Zona

EPS = 1e-9
#: El cuadro de estacionamientos separa los departamentos de más y de menos de 80 m² (art. 539).
UMBRAL_ESTACIONAMIENTO_M2 = 80.0
NOMBRE_CATEGORIA = {1: "primera", 2: "segunda", 3: "tercera"}

Parte = Literal["basamento", "torre"]
Limite = Literal["indice", "retiros", "niveles_max"]


@dataclass(frozen=True)
class Norma:
    """Las reglas numéricas de una zona que usa el cálculo (todas verificadas)."""

    zona: str
    ia: float  # índice de aprovechamiento con basamento apoyado, m²/m²
    ia_torre: float  # índice con torre aislada, sin basamento, m²/m²
    rfo: float  # retiro frontal obligatorio (planta baja y torre), m
    lmc: float  # línea de voladizo del basamento, desde la línea municipal (nivel 2 en adelante), m
    niveles_basamento: int
    altura_piso: float  # m
    apoyo: float  # fracción de cada colindancia en la que el basamento se apoya
    retiro: tuple[float, float, float]  # retiro de patio de 1.ª, 2.ª y 3.ª categoría, m
    incremento: tuple[float, float, float]  # m que crece el retiro por nivel de torre, por categoría
    incentivo_eco: float  # fracción del IA que se suma si el edificio es ecosostenible
    eco_minimo: float  # superficie mínima del terreno para ese incentivo, m²
    est_mayor_80: float  # plazas por departamento de 80 m² o más
    est_menor_80: float  # plazas por departamento de menos de 80 m² (1 cada 4 o fracción)
    est_visitas: float  # fracción de los estacionamientos de la tipología
    modulo_est: float  # m² por plaza, con su circulación
    uso_colectivo: float  # fracción del terreno de uso colectivo con más de 20 unidades (art. 615)

    @classmethod
    def desde_zona(cls, zona: Zona) -> Norma:
        n = zona.numero
        return cls(
            zona=zona.id,
            ia=n("indice_aprovechamiento"),
            ia_torre=n("indice_aprovechamiento_torre_aislada"),
            rfo=n("retiro_frontal_obligatorio"),
            lmc=n("linea_maxima_construccion"),
            niveles_basamento=int(n("niveles_basamento")),
            altura_piso=n("altura_piso_a_piso"),
            apoyo=n("apoyo_colindancias_basamento"),
            retiro=(n("retiro_primera_categoria"), n("retiro_segunda_categoria"), n("retiro_tercera_categoria")),
            incremento=(n("incremento_torre_primera"), n("incremento_torre_segunda"), n("incremento_torre_tercera")),
            incentivo_eco=n("incentivo_ecosostenible"),
            eco_minimo=n("superficie_minima_ecosostenible"),
            est_mayor_80=n("estacionamiento_mayor_80"),
            est_menor_80=n("estacionamiento_menor_80"),
            est_visitas=n("estacionamiento_visitas"),
            modulo_est=n("modulo_estacionamiento"),
            uso_colectivo=n("area_uso_colectivo"),
        )

    def como_dict(self) -> dict[str, Any]:
        datos = asdict(self)
        datos["retiro"] = list(self.retiro)
        datos["incremento"] = list(self.incremento)
        return datos


@dataclass(frozen=True)
class Lote:
    """Un lote rectangular. ``fondo`` por omisión = superficie / frente. Con ``esquina``, uno de los
    lados de largo ``fondo`` da a la segunda calle."""

    superficie: float  # m²
    frente: float  # m
    fondo: float | None = None  # m
    esquina: bool = False

    def __post_init__(self) -> None:
        if self.superficie <= 0 or self.frente <= 0 or (self.fondo is not None and self.fondo <= 0):
            raise ValueError("la superficie, el frente y el fondo tienen que ser positivos")

    @property
    def profundidad(self) -> float:
        return self.fondo if self.fondo is not None else self.superficie / self.frente


@dataclass(frozen=True)
class Tipologia:
    """Un tipo de departamento de la mezcla: dormitorios (0 = monoambiente), m² y fracción de las unidades."""

    dormitorios: int
    m2: float
    participacion: float

    def __post_init__(self) -> None:
        if self.dormitorios < 0 or self.m2 <= 0 or self.participacion <= 0:
            raise ValueError("una tipología tiene dormitorios ≥ 0, m² > 0 y participación > 0")


#: Mezcla por omisión (supuesto): la del caso de la demo, departamentos de 1 a 3 dormitorios.
MEZCLA_POR_OMISION = (Tipologia(1, 55.0, 0.40), Tipologia(2, 85.0, 0.45), Tipologia(3, 115.0, 0.15))


@dataclass(frozen=True)
class SupuestosCapacidad:
    """Lo que no dice la norma. **Supuestos**, visibles en la ficha y en el JSON."""

    vendible_computable: float = 0.90  # m² vendibles / m² computables (lo computable incluye áreas comunes)
    eficiencia: float = 0.70  # m² vendibles / m² construidos (circulaciones, subsuelo y estacionamientos)
    computable_por_planta: float = 0.85  # parte de cada planta que computa en el IA (art. 414)
    planta_minima_m2: float = 150.0  # una planta más chica que esto no se construye
    categoria_retiro: int = 1  # categoría de las fachadas hacia colindancias (1.ª: dormitorios y estar)
    ecosostenible: bool = False  # suma el incentivo al IA, si el lote llega al mínimo
    torre_aislada: bool = False  # sin basamento ni apoyos; el retiro frontal queda para accesos y jardines
    niveles_max: int = 60

    def __post_init__(self) -> None:
        fracciones = (self.vendible_computable, self.eficiencia, self.computable_por_planta)
        if any(not 0 < f <= 1 for f in fracciones):
            raise ValueError("las fracciones de los supuestos van entre 0 y 1")
        if self.categoria_retiro not in (1, 2, 3):
            raise ValueError("la categoría de retiro es 1, 2 o 3")
        if self.planta_minima_m2 < 0 or self.niveles_max < 1:
            raise ValueError("planta mínima no negativa y al menos un nivel")


@dataclass(frozen=True)
class Planta:
    nivel: int
    parte: Parte
    m2: float  # superficie de la planta
    computable: float  # lo que computa en el IA (el último nivel puede usar menos que su planta)


@dataclass(frozen=True)
class Unidades:
    dormitorios: int
    m2: float
    n: int


@dataclass(frozen=True)
class Estacionamientos:
    base: int  # los de las tipologías
    visitas: int
    total: int


@dataclass(frozen=True)
class Capacidad:
    lote: Lote
    norma: Norma
    supuestos: SupuestosCapacidad
    mezcla: tuple[Tipologia, ...]
    plantas: tuple[Planta, ...]
    limitado_por: Limite
    m2_computables_norma: float  # IA (con incentivo si corresponde) × superficie
    m2_computables: float
    m2_vendibles: float  # lo computable × vendible_computable
    unidades: tuple[Unidades, ...]
    m2_vendibles_usados: float  # lo que suman los departamentos
    estacionamientos: Estacionamientos
    m2_estacionamiento: float
    m2_construidos: float
    area_uso_colectivo_m2: float  # 7 % del terreno con más de 20 unidades (art. 615), informativa
    avisos: tuple[str, ...] = field(default=())

    @property
    def huella_m2(self) -> float:
        return self.plantas[0].m2 if self.plantas else 0.0

    @property
    def ocupacion(self) -> float:
        return self.huella_m2 / self.lote.superficie

    @property
    def pisos(self) -> int:
        return len(self.plantas)

    @property
    def niveles_basamento(self) -> int:
        return sum(1 for p in self.plantas if p.parte == "basamento")

    @property
    def niveles_torre(self) -> int:
        return sum(1 for p in self.plantas if p.parte == "torre")

    @property
    def altura_m(self) -> float:
        return self.pisos * self.norma.altura_piso

    @property
    def unidades_total(self) -> int:
        return sum(u.n for u in self.unidades)

    @property
    def eficiencia_efectiva(self) -> float:
        return self.m2_vendibles_usados / self.m2_construidos if self.m2_construidos > 0 else 0.0


def normalizar_mezcla(mezcla: Sequence[Tipologia]) -> tuple[Tipologia, ...]:
    """Participaciones que suman 1 (se reparten en proporción a lo que se dio)."""
    if not mezcla:
        raise ValueError("la mezcla necesita al menos una tipología")
    total = sum(t.participacion for t in mezcla)
    return tuple(replace(t, participacion=t.participacion / total) for t in mezcla)


def planta(lote: Lote, norma: Norma, sup: SupuestosCapacidad, nivel: int) -> tuple[Parte, float]:
    """Superficie de la planta del nivel ``nivel`` (1 = planta baja). Fórmulas de ``docs/metodo.md`` §22.

    Basamento (niveles 1 a ``niveles_basamento``), con frente retirado ``rfo`` en la planta baja y ``lmc``
    desde el nivel 2 (en esquina, también sobre la segunda calle)::

        ancho = frente − (retiro frontal si es esquina);  prof = fondo − retiro frontal
        colindancias = 2 · prof + ancho  (en esquina: prof + ancho)
        planta = ancho · prof − (1 − apoyo) · colindancias · retiro de categoría

    Torre (nivel k = nivel − niveles_basamento, desde 1; en la torre aislada no hay basamento y k = nivel),
    retiro r = retiro + incremento · k::

        ancho = frente − 2 r  (en esquina: frente − rfo − r);  prof = fondo − rfo − r
        planta = ancho · prof
    """
    frente, fondo = lote.frente, lote.profundidad
    i = sup.categoria_retiro - 1
    basamento = 0 if sup.torre_aislada else norma.niveles_basamento
    if nivel <= basamento:
        frontal = norma.rfo if nivel == 1 else norma.lmc
        ancho = frente - (frontal if lote.esquina else 0.0)
        prof = fondo - frontal
        if ancho <= 0 or prof <= 0:
            return "basamento", 0.0
        colindancias = prof + ancho if lote.esquina else 2 * prof + ancho
        return "basamento", max(0.0, ancho * prof - (1 - norma.apoyo) * colindancias * norma.retiro[i])
    k = nivel - basamento
    r = norma.retiro[i] + norma.incremento[i] * k
    ancho = frente - (norma.rfo + r if lote.esquina else 2 * r)
    prof = fondo - norma.rfo - r
    return "torre", ancho * prof if ancho > 0 and prof > 0 else 0.0


def repartir(m2_vendibles: float, mezcla: Sequence[Tipologia]) -> tuple[Unidades, ...]:
    """Departamentos por tipología sin pasarse de los m² vendibles.

    ``N = ⌊vendibles / Σ pᵢ·m2ᵢ⌋``; cada tipología recibe ``⌊N·pᵢ⌋`` y las unidades que faltan para N se
    dan, de a una, a las tipologías con mayor resto (empate: la primera de la mezcla) mientras entren.
    """
    mezcla = normalizar_mezcla(mezcla)
    promedio = sum(t.participacion * t.m2 for t in mezcla)
    total = math.floor(m2_vendibles / promedio + EPS)
    cantidades = [math.floor(total * t.participacion + EPS) for t in mezcla]
    usados = sum(n * t.m2 for n, t in zip(cantidades, mezcla, strict=True))
    restos = sorted(range(len(mezcla)), key=lambda j: (-(total * mezcla[j].participacion - cantidades[j]), j))
    for j in restos:
        if sum(cantidades) >= total:
            break
        if usados + mezcla[j].m2 <= m2_vendibles + EPS:
            cantidades[j] += 1
            usados += mezcla[j].m2
    return tuple(Unidades(t.dormitorios, t.m2, n) for t, n in zip(mezcla, cantidades, strict=True))


def estacionamientos(unidades: Sequence[Unidades], norma: Norma) -> Estacionamientos:
    """Art. 539: 1 por departamento de más de 80 m², 1 cada 4 (o fracción) de los de menos, +15 % de
    visitas. Los de 80 m² exactos cuentan como grandes y las visitas se redondean hacia arriba (supuestos)."""
    grandes = sum(u.n for u in unidades if u.m2 >= UMBRAL_ESTACIONAMIENTO_M2)
    chicos = sum(u.n for u in unidades if u.m2 < UMBRAL_ESTACIONAMIENTO_M2)
    base = math.ceil(grandes * norma.est_mayor_80 - EPS) + math.ceil(chicos * norma.est_menor_80 - EPS)
    visitas = math.ceil(base * norma.est_visitas - EPS)
    return Estacionamientos(base, visitas, base + visitas)


def capacidad(
    lote: Lote,
    zona: Zona,
    mezcla: Sequence[Tipologia] = MEZCLA_POR_OMISION,
    supuestos: SupuestosCapacidad | None = None,
) -> Capacidad:
    """La capacidad del lote con la normativa de la zona."""
    return capacidad_con_norma(lote, Norma.desde_zona(zona), mezcla, supuestos, zona=zona)


def capacidad_con_norma(
    lote: Lote,
    norma: Norma,
    mezcla: Sequence[Tipologia] = MEZCLA_POR_OMISION,
    supuestos: SupuestosCapacidad | None = None,
    *,
    zona: Zona | None = None,
) -> Capacidad:
    """Lo mismo con las reglas numéricas sueltas (los casos de paridad las traen así)."""
    sup = supuestos or SupuestosCapacidad()
    mezcla = normalizar_mezcla(mezcla)
    ia = norma.ia_torre if sup.torre_aislada else norma.ia
    eco = sup.ecosostenible and lote.superficie >= norma.eco_minimo - EPS
    objetivo = ia * (1 + (norma.incentivo_eco if eco else 0.0)) * lote.superficie

    plantas: list[Planta] = []
    acumulado = 0.0
    limitado: Limite = "niveles_max"
    for nivel in range(1, sup.niveles_max + 1):
        parte, m2 = planta(lote, norma, sup, nivel)
        if m2 < sup.planta_minima_m2 or m2 <= 0:
            limitado = "retiros"
            break
        usa = min(m2 * sup.computable_por_planta, objetivo - acumulado)
        plantas.append(Planta(nivel, parte, m2, usa))
        acumulado += usa
        if acumulado >= objetivo - EPS:
            limitado = "indice"
            break

    vendibles = acumulado * sup.vendible_computable
    unidades = repartir(vendibles, mezcla) if vendibles > 0 else tuple(Unidades(t.dormitorios, t.m2, 0) for t in mezcla)
    usados = sum(u.n * u.m2 for u in unidades)
    est = estacionamientos(unidades, norma)
    m2_est = est.total * norma.modulo_est
    construidos = max(usados / sup.eficiencia, acumulado + m2_est)
    total_unidades = sum(u.n for u in unidades)
    colectiva = norma.uso_colectivo * lote.superficie if total_unidades > 20 else 0.0

    return Capacidad(
        lote=lote,
        norma=norma,
        supuestos=sup,
        mezcla=mezcla,
        plantas=tuple(plantas),
        limitado_por=limitado,
        m2_computables_norma=objetivo,
        m2_computables=acumulado,
        m2_vendibles=vendibles,
        unidades=unidades,
        m2_vendibles_usados=usados,
        estacionamientos=est,
        m2_estacionamiento=m2_est,
        m2_construidos=construidos,
        area_uso_colectivo_m2=colectiva,
        avisos=tuple(_avisos(lote, zona, norma, sup, limitado, construidos, acumulado, m2_est)),
    )


def _avisos(
    lote: Lote,
    zona: Zona | None,
    norma: Norma,
    sup: SupuestosCapacidad,
    limitado: Limite,
    construidos: float,
    computables: float,
    m2_est: float,
) -> list[str]:
    avisos = []
    if zona is not None:
        minimos = (
            ("superficie_minima_esquina" if lote.esquina else "superficie_minima_lote", lote.superficie, "m²"),
            ("frente_minimo_esquina" if lote.esquina else "frente_minimo", lote.frente, "m"),
        )
        for clave, valor, unidad in minimos:
            regla = zona.reglas.get(clave)
            if regla and regla.estado == "verificado" and valor < regla.numero - EPS:
                avisos.append(f"{regla.nombre}: {regla.numero:g} {unidad}; el lote tiene {valor:g} {unidad}")
    if sup.ecosostenible and lote.superficie < norma.eco_minimo - EPS:
        avisos.append(f"Sin incentivo ecosostenible: pide {norma.eco_minimo:g} m² de terreno")
    if limitado == "retiros":
        avisos.append("Los retiros no dejan llegar al índice de aprovechamiento: la torre se angosta antes")
    elif limitado == "niveles_max":
        avisos.append("Se cortó en el tope de niveles del cálculo")
    if computables > 0 and construidos <= computables + m2_est + EPS and m2_est > 0:
        avisos.append(
            "La eficiencia supuesta no deja lugar a los estacionamientos: se usan computables + estacionamientos"
        )
    return avisos


@dataclass(frozen=True)
class Configuracion:
    """Una alternativa para comparar lado a lado: una mezcla y unos supuestos."""

    nombre: str
    mezcla: tuple[Tipologia, ...] = MEZCLA_POR_OMISION
    supuestos: SupuestosCapacidad = field(default_factory=SupuestosCapacidad)


CONFIGURACIONES_POR_OMISION = (
    Configuracion("Compacta (1 y 2 dorm., menos de 80 m²)", (Tipologia(1, 50.0, 0.6), Tipologia(2, 75.0, 0.4))),
    Configuracion("Mixta (1 a 3 dorm.)", MEZCLA_POR_OMISION),
    Configuracion("Familiar (2 y 3 dorm., más de 80 m²)", (Tipologia(2, 95.0, 0.6), Tipologia(3, 130.0, 0.4))),
)


def leer_mezcla(texto: str) -> tuple[Tipologia, ...]:
    """``"1:55:40,2:85:45,3:115:15"`` → dormitorios:m²:participación (en % o en fracción)."""
    tipologias = []
    for parte in texto.split(","):
        trozos = parte.strip().split(":")
        if len(trozos) != 3:
            raise ValueError(f"tipología {parte!r}: se escribe dormitorios:m²:participación")
        tipologias.append(Tipologia(int(trozos[0]), float(trozos[1]), float(trozos[2])))
    return normalizar_mezcla(tipologias)
