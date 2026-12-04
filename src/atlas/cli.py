"""Línea de comandos: ``atlas humo``, ``capturar``, ``estado-hoy``, ``normalizar``, ``tipo-cambio``,
``fichas``, ``derivar``, ``corredores-borrador`` y ``exportar-web``.

Nada de lo que se imprime aquí trae avisos: solo conteos, códigos y cabeceras. ``derivar`` y
``corredores-borrador`` necesitan el extra ``derivar`` (DuckDB) y lo importan solo al usarse, para que
la captura diaria no lo necesite.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from atlas import __version__, almacen, captura, corredores, fichas, fuentes, humo, normalizar, tipo_cambio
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


def _fichas(args: argparse.Namespace) -> int:
    fuente = fuentes.cargar(args.fuentes).fuente("c21")
    if not fuente.se_lee:
        print(f"{fuente.id}: estado {fuente.estado.value}; no se lee (ver config/fuentes.yaml)", file=sys.stderr)
        return 2
    if args.pausa < fichas.PAUSA_MINIMA:
        print(f"fichas: la pausa entre pedidos no puede ser menor que {fichas.PAUSA_MINIMA} s", file=sys.stderr)
        return 2
    if args.privado.resolve().is_relative_to(args.datos.resolve()):
        print("fichas: la capa privada no puede ir dentro de --datos", file=sys.stderr)
        return 2
    lista = corredores.cargar(args.config / "corredores.geojson")
    hoy = almacen.fecha_bolivia(almacen.ahora_utc())
    with ClienteEducado(min_intervalo=args.pausa) as cliente:
        resumen = fichas.correr(args.datos, args.privado, cliente, lista, fecha=hoy, tope=args.tope)
    texto = fichas.resumen_markdown(resumen)
    print(texto)
    _al_resumen_del_job(texto)
    return fichas.CODIGO_SALIDA[resumen.estado]


def _derivar(args: argparse.Namespace) -> int:
    from atlas import derivar, lector

    if args.salida.resolve().is_relative_to(args.datos.resolve()) and not args.publico:
        print("derivar: la base local (con columnas privadas) no puede ir dentro de --datos", file=sys.stderr)
        return 2
    cache = args.cache if args.cache is not None else args.salida.parent / "cache-lector"
    try:
        resumen = derivar.derivar(
            args.datos,
            args.privado,
            args.salida,
            config=args.config,
            lector_llm=lector.crear_lector(args.lector),
            cache=cache,
            tope_llamadas=args.tope_llamadas,
            publico=args.publico,
            version_codigo=version_codigo(),
        )
    except ValueError as exc:
        print(f"derivar: {exc}", file=sys.stderr)
        return 2
    texto = derivar.resumen_markdown(resumen)
    print(texto)
    _al_resumen_del_job(texto)
    return 0


def _corredores_borrador(args: argparse.Namespace) -> int:
    import duckdb

    from atlas import corredores

    with duckdb.connect(str(args.duckdb), read_only=True) as con:
        fecha = con.execute("select valor from meta where clave = 'fecha_datos'").fetchone()
        puntos = con.execute(
            "select zona, lat, lon from avisos_actuales "
            "where coordenada_util and departamento = ? and zona is not null order by portal, id_aviso",
            [args.departamento],
        ).fetchall()
    definiciones = [d for d in corredores.CORREDORES_DEMO if d.departamento == args.departamento]
    coleccion = corredores.borrador(puntos, definiciones, fecha=fecha[0] if fecha else "")
    corredores.escribir(args.salida, coleccion)
    print(f"{len(coleccion['features'])} corredores borrador con {len(puntos)} avisos de referencia en {args.salida}")
    return 0


def _exportar_web(args: argparse.Namespace) -> int:
    from atlas import web

    if args.esquema is not None:
        args.esquema.parent.mkdir(parents=True, exist_ok=True)
        args.esquema.write_bytes(web.texto_esquema().encode("utf-8"))
        print(f"Esquema escrito en {args.esquema}")
    if args.salida is None:
        return 0 if args.esquema is not None else 2
    lista = corredores.cargar(args.config / "corredores.geojson")
    if args.ejemplo:
        datos = web.ejemplo(lista)
    elif args.duckdb is None:
        print("exportar-web: falta --duckdb (o --ejemplo)", file=sys.stderr)
        return 2
    else:
        datos = web.exportar(args.duckdb, lista, anterior=web.leer_anterior(args.anterior))
    texto = web.resumen(datos, web.escribir(args.salida, datos))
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

    p = sub.add_parser("fichas", help="descripción y hechos de la ficha de C21 de los avisos nuevos o cambiados")
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos (versiones y avistamientos)")
    p.add_argument(
        "--privado",
        required=True,
        type=Path,
        help="clon del repo del crudo: lee versiones_privadas/ y escribe fichas/ (nunca dentro de --datos)",
    )
    p.add_argument(
        "--config", type=Path, default=Path("config"), help="carpeta con corredores.geojson (solo fichas en corredores)"
    )
    p.add_argument("--tope", type=int, default=fichas.TOPE_DIARIO, help="fichas por día (por omisión 150)")
    p.add_argument("--pausa", type=float, default=fichas.PAUSA_MINIMA, help="segundos entre pedidos (mínimo 3)")
    p.add_argument("--fuentes", type=Path, default=fuentes.RUTA_POR_OMISION)
    p.set_defaults(funcion=_fichas)

    p = sub.add_parser("derivar", help="recalcula las derivadas (avisos, proyectos, oferta) en un datos.duckdb")
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos")
    p.add_argument("--privado", required=True, type=Path, help="carpeta con versiones_privadas/ (el clon del crudo)")
    p.add_argument("--salida", required=True, type=Path, help="archivo .duckdb (se reemplaza entero)")
    p.add_argument(
        "--config", type=Path, default=Path("config"), help="carpeta con corredores.geojson y proyectos.yaml"
    )
    p.add_argument(
        "--publico", action="store_true", help="sin columnas privadas (coordenada exacta, título, calle, oficina)"
    )
    p.add_argument(
        "--lector",
        choices=["auto", "simulado", "anthropic"],
        default="auto",
        help="lector de títulos: auto usa Claude solo si existe ANTHROPIC_API_KEY",
    )
    p.add_argument(
        "--cache", type=Path, default=None, help="caché del lector (por omisión, cache-lector/ junto a --salida)"
    )
    p.add_argument("--tope-llamadas", type=int, default=10, help="llamadas al modelo por corrida (por omisión 10)")
    p.set_defaults(funcion=_derivar)

    p = sub.add_parser("corredores-borrador", help="polígonos borrador de los corredores desde un datos.duckdb local")
    p.add_argument("--duckdb", required=True, type=Path, help="base local de atlas derivar")
    p.add_argument("--salida", type=Path, default=Path("config/corredores.geojson"))
    p.add_argument("--departamento", default="Santa Cruz")
    p.set_defaults(funcion=_corredores_borrador)

    p = sub.add_parser("exportar-web", help="atlas.json público para la página del sitio (contrato versión 1)")
    p.add_argument("--duckdb", type=Path, default=None, help="base de atlas derivar (local o pública)")
    p.add_argument("--salida", type=Path, default=None, help="archivo atlas.json (se reemplaza entero)")
    p.add_argument("--config", type=Path, default=Path("config"), help="carpeta con corredores.geojson")
    p.add_argument(
        "--anterior", type=Path, default=None, help="atlas.json de la corrida anterior (para la entrega reprogramada)"
    )
    p.add_argument("--ejemplo", action="store_true", help="un atlas.json sintético, con datos inventados")
    p.add_argument("--esquema", type=Path, default=None, help="escribe el JSON Schema del contrato en esta ruta")
    p.set_defaults(funcion=_exportar_web)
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
