"""Línea de comandos: ``atlas humo``, ``capturar``, ``estado-hoy``, ``normalizar`` y ``tipo-cambio``.

Nada de lo que se imprime aquí trae avisos: solo conteos, códigos y cabeceras.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from atlas import __version__, almacen, captura, fuentes, humo, normalizar, tipo_cambio
from atlas.errores import ErrorFuente
from atlas.http import ClienteEducado, PoliticaReintentos


def version_codigo() -> str:
    """Versión del paquete más el commit, si corre en Actions."""
    sha = os.environ.get("GITHUB_SHA", "")[:7]
    return f"{__version__}+{sha}" if sha else __version__


def _al_resumen_del_job(texto: str) -> None:
    ruta = os.environ.get("GITHUB_STEP_SUMMARY")
    if ruta:
        with open(ruta, "a", encoding="utf-8", newline="\n") as archivo:
            archivo.write(texto + "\n")


def _a_salidas_del_paso(clave: str, valor: str) -> None:
    ruta = os.environ.get("GITHUB_OUTPUT")
    if ruta:
        with open(ruta, "a", encoding="utf-8", newline="\n") as archivo:
            archivo.write(f"{clave}={valor}\n")


def _humo(_: argparse.Namespace) -> int:
    with ClienteEducado(reintentos=PoliticaReintentos(max_intentos=1)) as cliente:
        filas, paso = humo.correr(cliente)
    texto = humo.markdown(filas, paso)
    print(texto)
    _al_resumen_del_job(texto)
    return 0 if paso else 2


def _capturar(args: argparse.Namespace) -> int:
    catalogo = fuentes.cargar(args.fuentes)
    fuente = catalogo.fuente(args.portal)
    if not fuente.se_lee:
        print(f"{fuente.id}: estado {fuente.estado.value}; no se lee (ver config/fuentes.yaml)", file=sys.stderr)
        return 2
    print(f"Capturando {fuente.nombre} en {args.salida}", flush=True)
    with ClienteEducado(min_intervalo=args.pausa) as cliente:
        corrida = captura.capturar_c21(
            args.salida, cliente, version_codigo=version_codigo(), max_paginas=args.max_paginas
        )
    texto = captura.resumen_markdown(corrida)
    print(texto)
    _al_resumen_del_job(texto)
    _a_salidas_del_paso("estado", corrida.estado.value)
    return captura.CODIGO_SALIDA[corrida.estado]


def _estado_hoy(args: argparse.Namespace) -> int:
    estado = almacen.estado_hoy(args.salida, args.portal, almacen.ahora_utc())
    print(estado)
    _a_salidas_del_paso("estado", estado)
    return 0


def _normalizar(args: argparse.Namespace) -> int:
    if not (args.crudo / "crudo").is_dir():
        print(f"{args.crudo}: no tiene la carpeta crudo/", file=sys.stderr)
        return 2
    try:
        resultado = normalizar.normalizar(args.crudo, args.datos, privado=args.privado, desde=args.desde)
    except ValueError as exc:
        print(f"normalizar: {exc}", file=sys.stderr)
        return 2
    texto = normalizar.resumen_markdown(resultado)
    print(texto)
    _al_resumen_del_job(texto)
    return 0


def _tipo_cambio(args: argparse.Namespace) -> int:
    hoy = almacen.fecha_bolivia(almacen.ahora_utc())
    hasta: date = args.hasta or hoy
    desde: date = args.desde or date(hasta.year - 1, 12, 1)
    if desde > hasta:
        print("--desde es posterior a --hasta", file=sys.stderr)
        return 2
    try:
        if args.html is not None:
            fuente = f"archivo:{args.html.name}"
            cotizaciones = tipo_cambio.interpretar(args.html.read_text(encoding="utf-8"))
        else:
            with ClienteEducado(min_intervalo=tipo_cambio.PAUSA_BCB) as cliente:
                fuente, cotizaciones = tipo_cambio.descargar(cliente, desde, hasta)
    except ErrorFuente as exc:
        print(f"Tipo de cambio: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    cotizaciones = [c for c in cotizaciones if desde <= c.fecha <= hasta]
    if not cotizaciones:
        print("El BCB no devolvió cotizaciones en el período pedido.", file=sys.stderr)
        return 1
    conteos = tipo_cambio.guardar(args.datos, cotizaciones, fuente)
    texto = tipo_cambio.resumen_markdown(cotizaciones, conteos)
    print(texto)
    _al_resumen_del_job(texto)
    return 0


def construir_parser() -> argparse.ArgumentParser:
    """El parser de la línea de comandos."""
    parser = argparse.ArgumentParser(prog="atlas", description="Atlas del Suelo: captura de avisos inmobiliarios.")
    parser.add_argument("--version", action="version", version=f"atlas {__version__}")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("humo", help="dos pedidos a C21 para saber si el runner pasa")
    p.set_defaults(funcion=_humo)

    p = sub.add_parser("capturar", help="captura diaria de un portal")
    p.add_argument("--portal", required=True, choices=["c21"])
    p.add_argument("--salida", required=True, type=Path, help="carpeta raíz (crudo/ y corridas/ van adentro)")
    p.add_argument("--max-paginas", type=int, default=None, help="tope de páginas por operación (para pruebas)")
    p.add_argument("--pausa", type=float, default=3.0, help="segundos mínimos entre pedidos (por omisión 3)")
    p.add_argument("--fuentes", type=Path, default=fuentes.RUTA_POR_OMISION)
    p.set_defaults(funcion=_capturar)

    p = sub.add_parser("estado-hoy", help="completa | incompleta | falta, para la repesca")
    p.add_argument("--portal", required=True, choices=["c21"])
    p.add_argument("--salida", required=True, type=Path)
    p.set_defaults(funcion=_estado_hoy)

    p = sub.add_parser("normalizar", help="del crudo a avistamientos, versiones y corridas en el repo de datos")
    p.add_argument("--crudo", required=True, type=Path, help="clon del repo del crudo (con crudo/ y corridas/)")
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos (se publicará)")
    p.add_argument(
        "--privado",
        required=True,
        type=Path,
        help="dónde va versiones_privadas/ (en el workflow, el clon del crudo); nunca dentro de --datos",
    )
    p.add_argument(
        "--desde",
        type=date.fromisoformat,
        default=None,
        help="AAAA-MM-DD: reconstruye todos los días desde esa fecha (relleno); sin él, solo lo pendiente",
    )
    p.set_defaults(funcion=_normalizar)

    p = sub.add_parser("tipo-cambio", help="serie diaria USD/BOB del BCB a tipo_cambio/anio=AAAA/tc.parquet")
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos")
    p.add_argument(
        "--desde", type=date.fromisoformat, default=None, help="AAAA-MM-DD (por omisión, 1-dic del año anterior)"
    )
    p.add_argument("--hasta", type=date.fromisoformat, default=None, help="AAAA-MM-DD (por omisión, hoy en Bolivia)")
    p.add_argument("--html", type=Path, default=None, help="leer una página del BCB ya guardada en vez de pedirla")
    p.set_defaults(funcion=_tipo_cambio)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Punto de entrada de ``atlas``."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = construir_parser().parse_args(argv)
    codigo: int = args.funcion(args)
    return codigo


if __name__ == "__main__":
    raise SystemExit(main())
