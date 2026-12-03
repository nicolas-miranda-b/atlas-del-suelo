"""Línea de comandos: ``atlas humo``, ``atlas capturar`` y ``atlas estado-hoy``.

Nada de lo que se imprime aquí trae avisos: solo conteos, códigos y cabeceras.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from atlas import __version__, almacen, captura, fuentes, humo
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
