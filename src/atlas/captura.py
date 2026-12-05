"""Una corrida de captura: leer, sanear, decidir si quedó completa y guardar.

Estados de una corrida:

* ``ok``: completa (todas las páginas previstas y ids únicos ≈ total declarado);
* ``parcial``: terminó sin errores pero no quedó completa (o se cortó con ``--max-paginas``);
* ``error``: se cortó por un error de red, HTTP o de forma del listado;
* ``bloqueada``: la fuente dijo que no (desafío anti-bot, 403 o ``robots.txt``). No se insiste.

Siempre se agrega una fila en ``corridas``, también cuando la corrida falla. Cada portal tiene su
lector (``c21.LectorC21``, ``remax.LectorRemax``); lo demás es común.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from atlas import almacen, c21, remax
from atlas.errores import Bloqueada, ErrorFuente
from atlas.http import ClienteEducado
from atlas.robots import VerificadorRobots
from atlas.saneado import Saneador


class EstadoCorrida(StrEnum):
    """Cómo terminó una corrida."""

    OK = "ok"
    PARCIAL = "parcial"
    ERROR = "error"
    BLOQUEADA = "bloqueada"


#: Código de salida de ``atlas capturar`` por estado.
CODIGO_SALIDA = {EstadoCorrida.OK: 0, EstadoCorrida.ERROR: 1, EstadoCorrida.BLOQUEADA: 2, EstadoCorrida.PARCIAL: 3}


@dataclass
class Corrida:
    """Resumen de una corrida: lo que va a ``corridas.parquet`` y al resumen del job."""

    portal: str
    fecha: date
    inicio: datetime
    fin: datetime
    version_codigo: str
    estado: EstadoCorrida
    completa: bool
    total_declarado: int | None
    avisos_vistos: int
    tolerancia: int
    paginas_esperadas: int
    paginas_leidas: int
    pedidos_http: int
    particion_escrita: bool
    archivo_bytes: int
    archivo_sha256: str
    detalle: str
    campos_descartados: dict[str, int]
    operaciones: list[dict[str, Any]] = field(default_factory=list)
    corrida_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def fila(self) -> dict[str, Any]:
        """La fila de ``corridas.parquet``."""
        return {
            "corrida_id": self.corrida_id,
            "portal": self.portal,
            "fecha": self.fecha,
            "inicio": self.inicio,
            "fin": self.fin,
            "version_codigo": self.version_codigo,
            "estado": self.estado.value,
            "completa": self.completa,
            "total_declarado": self.total_declarado,
            "avisos_vistos": self.avisos_vistos,
            "tolerancia": self.tolerancia,
            "paginas_esperadas": self.paginas_esperadas,
            "paginas_leidas": self.paginas_leidas,
            "pedidos_http": self.pedidos_http,
            "particion_escrita": self.particion_escrita,
            "archivo_bytes": self.archivo_bytes,
            "archivo_sha256": self.archivo_sha256,
            "detalle": self.detalle,
            "campos_descartados": [{"campo": c, "avisos": n} for c, n in sorted(self.campos_descartados.items())],
            "operaciones": self.operaciones,
        }


class _Lector(Protocol):
    resultados: list[c21.ResultadoOperacion]

    def leer(self) -> list[c21.ResultadoOperacion]: ...


def capturar_c21(
    salida: Path,
    cliente: ClienteEducado,
    *,
    version_codigo: str,
    ahora: Callable[[], datetime] = almacen.ahora_utc,
    max_paginas: int | None = None,
    progreso: bool = True,
) -> Corrida:
    """Corre una captura completa de C21 y la guarda en ``salida``."""
    saneador = c21.saneador()
    lector = c21.LectorC21(cliente, VerificadorRobots(cliente), saneador, max_paginas=max_paginas, progreso=progreso)
    return _capturar("c21", lector, saneador, c21.OPERACIONES, salida, cliente, version_codigo, ahora)


def capturar_remax(
    salida: Path,
    cliente: ClienteEducado,
    *,
    version_codigo: str,
    ahora: Callable[[], datetime] = almacen.ahora_utc,
    max_paginas: int | None = None,
    progreso: bool = True,
) -> Corrida:
    """Corre una captura completa de RE/MAX (venta, alquiler y anticrético) y la guarda en ``salida``."""
    saneador = remax.saneador()
    lector = remax.LectorRemax(
        cliente, VerificadorRobots(cliente), saneador, max_paginas=max_paginas, progreso=progreso
    )
    return _capturar("remax", lector, saneador, remax.OPERACIONES, salida, cliente, version_codigo, ahora)


#: Captura de cada portal con lector.
CAPTURAS: dict[str, Callable[..., Corrida]] = {"c21": capturar_c21, "remax": capturar_remax}


def _capturar(
    portal: str,
    lector: _Lector,
    saneador: Saneador,
    operaciones_portal: tuple[str, ...],
    salida: Path,
    cliente: ClienteEducado,
    version_codigo: str,
    ahora: Callable[[], datetime],
) -> Corrida:
    """Lee con ``lector``, decide si la corrida quedó completa y la guarda (partición y fila de corridas)."""
    inicio = ahora()
    fecha = almacen.fecha_bolivia(inicio)
    estado: EstadoCorrida | None = None
    detalle = ""
    try:
        lector.leer()
    except Bloqueada as exc:
        estado, detalle = EstadoCorrida.BLOQUEADA, exc.motivo
    except ErrorFuente as exc:
        estado, detalle = EstadoCorrida.ERROR, f"{type(exc).__name__}: {exc}"

    resultados = lector.resultados
    operaciones = [
        {
            "operacion": r.operacion,
            "total_declarado": r.total_declarado,
            "avisos_vistos": len(r.avisos),
            "paginas_esperadas": r.paginas_esperadas,
            "paginas_leidas": r.paginas_leidas,
            "brecha_particion": r.brecha_particion,
            "inalcanzables": r.inalcanzables,
            "truncada": r.truncada,
            "completa": c21.operacion_completa(r),
            "filas_repetidas": r.filas_repetidas,
            "copresentados": r.copresentados if r.filas_repetidas is not None else None,
        }
        for r in resultados
    ]
    leidas_todas = len(resultados) == len(operaciones_portal)
    completa = estado is None and leidas_todas and all(op["completa"] for op in operaciones)
    if estado is None:
        estado = EstadoCorrida.OK if completa else EstadoCorrida.PARCIAL
    declarados = [r.total_declarado for r in resultados]
    total_declarado = sum(d for d in declarados if d is not None) if declarados and None not in declarados else None
    avisos = [aviso for r in resultados for _, aviso in sorted(r.avisos.items())]

    particion_escrita, archivo_bytes, sha256 = False, 0, ""
    vigente = almacen.corrida_vigente(salida, portal, fecha)
    if avisos and almacen.al_menos_tan_completa(completa, len(avisos), vigente):
        datos = almacen.codificar_avisos(avisos)
        almacen.escribir_atomico(almacen.ruta_avisos(salida, portal, fecha), datos)
        particion_escrita, archivo_bytes, sha256 = True, len(datos), hashlib.sha256(datos).hexdigest()

    corrida = Corrida(
        portal=portal,
        fecha=fecha,
        inicio=inicio,
        fin=ahora(),
        version_codigo=version_codigo,
        estado=estado,
        completa=completa,
        total_declarado=total_declarado,
        avisos_vistos=len(avisos),
        tolerancia=sum(c21.tolerancia(d) for d in declarados if d is not None),
        paginas_esperadas=sum(r.paginas_esperadas for r in resultados),
        paginas_leidas=sum(r.paginas_leidas for r in resultados),
        pedidos_http=cliente.pedidos,
        particion_escrita=particion_escrita,
        archivo_bytes=archivo_bytes,
        archivo_sha256=sha256,
        detalle=detalle,
        campos_descartados=dict(saneador.descartados),
        operaciones=operaciones,
    )
    almacen.agregar_corrida(salida, corrida.fila())
    return corrida


def _repetidas(op: dict[str, Any]) -> str:
    """Filas repetidas y cuántas son copresentaciones (el resto es deriva del orden); «—» si no se cuentan."""
    if op.get("filas_repetidas") is None:
        return "—"
    return f"{op['filas_repetidas']} ({op.get('copresentados') or 0})"


def resumen_markdown(corrida: Corrida) -> str:
    """Resumen para el log y para el resumen del job: solo conteos, nunca avisos."""
    c = corrida
    minutos = (c.fin - c.inicio).total_seconds() / 60
    lineas = [
        f"### Captura {c.portal} · {c.fecha.isoformat()} (hora de Bolivia)",
        "",
        f"- Estado: **{c.estado.value}** · completa: {'sí' if c.completa else 'no'}",
        f"- Avisos vistos: {c.avisos_vistos} de {c.total_declarado} declarados (tolerancia ±{c.tolerancia})",
        f"- Páginas: {c.paginas_leidas} leídas de {c.paginas_esperadas} previstas · pedidos HTTP: {c.pedidos_http}",
        f"- Duración: {minutos:.1f} min · partición escrita: {'sí' if corrida.particion_escrita else 'no'}"
        + (f" ({corrida.archivo_bytes / 1024:.0f} KiB)" if corrida.particion_escrita else ""),
        f"- Código: {corrida.version_codigo}",
    ]
    if corrida.detalle:
        lineas.append(f"- Detalle: {corrida.detalle}")
    if corrida.campos_descartados:
        campos = ", ".join(f"`{c}` ({n})" for c, n in sorted(corrida.campos_descartados.items()))
        lineas.append(f"- **Campos inesperados descartados** (¿cambió la forma?): {campos}")
    lineas += [
        "",
        "| Operación | Declarados | Vistos | Páginas | Brecha | Fuera de alcance | Repetidas (copresentadas) "
        "| Completa |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for op in corrida.operaciones:
        lineas.append(
            f"| {op['operacion']} | {op['total_declarado']} | {op['avisos_vistos']} | "
            f"{op['paginas_leidas']}/{op['paginas_esperadas']} | {op['brecha_particion']} | {op['inalcanzables']} | "
            f"{_repetidas(op)} | {'sí' if op['completa'] else 'no'}{' (cortada)' if op['truncada'] else ''} |"
        )
    return "\n".join(lineas) + "\n"
