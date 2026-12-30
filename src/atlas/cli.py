"""Línea de comandos: ``atlas humo``, ``capturar``, ``estado-hoy``, ``normalizar``, ``tipo-cambio``,
``fichas``, ``resanear-fichas``, ``derivar``, ``corredores-borrador``, ``exportar-web``, ``lote``,
``controlar`` y ``gaceta``.

Nada de lo que se imprime aquí trae avisos: solo conteos, códigos y cabeceras. ``derivar`` y
``corredores-borrador`` necesitan el extra ``derivar`` (DuckDB) y lo importan solo al usarse, para que
la captura diaria no lo necesite. ``lote`` (y las claves del lote de ``exportar-web``) necesitan el extra
``lote`` (``factibilidad-inmobiliaria`` y ``control-obra`` fijados a un commit).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from atlas import (
    __version__,
    almacen,
    captura,
    controles,
    corredores,
    disponibles,
    fichas,
    fuentes,
    gaceta,
    humo,
    normalizar,
    publicacion,
    remax,
    tipo_cambio,
)
from atlas import cobertura as cobertura_modulo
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


def _humo(args: argparse.Namespace) -> int:
    with ClienteEducado(reintentos=PoliticaReintentos(max_intentos=1)) as cliente:
        filas, paso = humo.correr(cliente, args.portal)
    texto = humo.markdown(filas, paso, args.portal)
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
    # RE/MAX: páginas pesadas, pausa mayor por omisión, y un 429 no se reintenta (detiene la corrida).
    pausa = args.pausa if args.pausa is not None else (remax.PAUSA if fuente.id == "remax" else 3.0)
    reintentos = remax.REINTENTOS if fuente.id == "remax" else PoliticaReintentos()
    with ClienteEducado(min_intervalo=pausa, reintentos=reintentos) as cliente:
        corrida = captura.CAPTURAS[fuente.id](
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


def _obligatorias(args: argparse.Namespace) -> list[str]:
    return disponibles.obligatorias(fuentes.cargar(args.fuentes))


def _controlar(args: argparse.Namespace) -> int:
    hoy = almacen.fecha_bolivia(almacen.ahora_utc())
    # Primero lo que tiene que estar, según el catálogo; después lo que hay, contra su propia historia.
    estados = disponibles.mirar(args.datos, _obligatorias(args), args.fecha or hoy)
    alertas = disponibles.alertas(estados, args.fecha or hoy) + controles.revisar(args.datos, hoy, args.fecha)
    texto = controles.resumen_markdown(alertas)
    print(texto)
    _al_resumen_del_job(texto)
    return 4 if alertas else 0


def _publicable(args: argparse.Namespace) -> int:
    """Decide antes de exportar. Sale con 0 también si no se publica: el último paso del job lo pone en rojo."""
    hoy = almacen.fecha_bolivia(almacen.ahora_utc())
    ruta, completos = args.datos / "web" / "estado.json", controles.dias_completos(args.datos)
    esperadas = _obligatorias(args)
    if args.verificar:
        faltan = publicacion.portales_que_faltan(args.verificar, esperadas)
        for problema in faltan:
            print(f"::error::atlas.json no reemplaza al anterior: {problema}")
        return 1 if faltan else 0
    estados = disponibles.mirar(args.datos, esperadas, hoy)
    if args.hecho:
        publicacion.anotar(ruta, hoy, completos, None, publicada=True, fuentes=estados)
        return 0
    capturas: dict[str, tuple[bool, str]] = {}
    for texto in args.captura:
        portal, corrio, codigo = ([*texto.split(":"), "", ""])[:3]
        capturas[portal] = (corrio == "true", codigo)
    decision = publicacion.decidir(
        args.controles, capturas, publicacion.fecha_de(publicacion.leer_estado(ruta), "publicacion"), hoy, estados
    )
    estado = publicacion.anotar(ruta, hoy, completos, decision, fuentes=estados)
    texto = publicacion.resumen_markdown(decision, estado, hoy)
    print(texto)
    _al_resumen_del_job(texto)
    _a_salidas_del_paso("publicar", "true" if decision.publicar else "false")
    _a_salidas_del_paso("motivos", "; ".join(decision.motivos))
    _a_salidas_del_paso("atraso", str(publicacion.atrasada(estado, hoy) or ""))
    return 0


def _gaceta(args: argparse.Namespace) -> int:
    config = gaceta.cargar(args.config)
    normas: list[gaceta.Norma] = []
    leidas: dict[str, int] = {}
    try:
        with ClienteEducado() as cliente:
            for lista in config.listas:
                de_la_lista = gaceta.descargar(cliente, lista)
                leidas[lista.tipo] = len(de_la_lista)
                normas += de_la_lista
    except ErrorFuente as exc:
        print(f"Gaceta: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    nuevas = gaceta.sin_revisar(normas, config.revisadas)
    if args.avisos is not None:
        args.avisos.mkdir(parents=True, exist_ok=True)
        for norma in nuevas:
            (args.avisos / f"{norma.clave}.md").write_text(gaceta.aviso_markdown(norma), encoding="utf-8", newline="\n")
    texto = gaceta.resumen_markdown(leidas, nuevas)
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


def _resanear_fichas(args: argparse.Namespace) -> int:
    if not (args.privado / "fichas").is_dir():
        print(f"{args.privado}: no tiene la carpeta fichas/", file=sys.stderr)
        return 2
    print(fichas.resumen_resaneado(fichas.resanear(args.privado, escribir=args.escribir)))
    return 0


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
    zonas = None
    carpeta = args.normativa or args.config / "normativa"
    if not args.sin_lote and carpeta.is_dir():
        from atlas import normativa

        zonas = normativa.cargar(carpeta)
    cobertura = _cargar_cobertura(args)
    try:
        if args.ejemplo:
            datos = web.ejemplo(lista, zonas=zonas, cobertura=cobertura)
        elif args.duckdb is None:
            print("exportar-web: falta --duckdb (o --ejemplo)", file=sys.stderr)
            return 2
        else:
            datos = web.exportar(
                args.duckdb, lista, anterior=web.leer_anterior(args.anterior), zonas=zonas, cobertura=cobertura
            )
    except ImportError as error:
        print(f"exportar-web: {error} (o --sin-lote)", file=sys.stderr)
        return 2
    texto = web.resumen(datos, web.escribir(args.salida, datos))
    print(texto)
    _al_resumen_del_job(texto)
    return 0


def _cargar_cobertura(args: argparse.Namespace) -> cobertura_modulo.Cobertura | None:
    """``config/cobertura.yaml`` (o ``--cobertura``), si existe y no se pidió ``--sin-cobertura``."""
    ruta = args.cobertura or args.config / "cobertura.yaml"
    if args.sin_cobertura or not ruta.is_file():
        return None
    return cobertura_modulo.cargar(ruta)


def _cobertura(args: argparse.Namespace) -> int:
    if not args.cifras.is_file():
        print(f"cobertura: no existe {args.cifras}", file=sys.stderr)
        return 2
    try:
        datos = cobertura_modulo.cargar(args.cifras)
    except ValueError as error:
        print(f"cobertura: {args.cifras}: {error}", file=sys.stderr)
        return 2
    oferta = None
    if args.duckdb is not None:
        if not args.duckdb.is_file():
            print(f"cobertura: no existe {args.duckdb}", file=sys.stderr)
            return 2
        oferta = cobertura_modulo.medir(args.duckdb, datos.ambito_atlas)
    texto = cobertura_modulo.ficha(oferta, datos)
    print(texto)
    _al_resumen_del_job(texto)
    return 0


def _lista(texto: str | None) -> dict[int, float]:
    """``"1:1650,2:1600"`` → {1: 1650.0, 2: 1600.0}."""
    if not texto:
        return {}
    pares = (parte.split(":") for parte in texto.split(","))
    return {int(d): float(v) for d, v in pares}


def _lote(args: argparse.Namespace) -> int:
    import json
    from dataclasses import replace

    from atlas import lote, lote_web, normativa, residual

    zonas = normativa.cargar(args.normativa)
    if args.zona not in zonas:
        print(f"lote: zona {args.zona!r} desconocida; hay: {', '.join(zonas)}", file=sys.stderr)
        return 2
    zona = zonas[args.zona]
    try:
        terreno = lote.Lote(args.superficie, args.frente, args.fondo, args.esquina)
        mezcla = lote.leer_mezcla(args.mezcla) if args.mezcla else lote.MEZCLA_POR_OMISION
        sup_cap = lote.SupuestosCapacidad(
            vendible_computable=args.vendible_computable,
            eficiencia=args.eficiencia,
            categoria_retiro=args.categoria_retiro,
            ecosostenible=args.ecosostenible,
            torre_aislada=args.torre_aislada,
        )
        sup_res = residual.SupuestosResidual(
            costo_obra_m2=args.costo_obra,
            absorcion=args.absorcion,
            meses_obra=args.meses_obra,
            tasa_exigida=args.tasa,
        )
        manuales = _lista(args.precio_m2)
    except ValueError as error:
        print(f"lote: {error}", file=sys.stderr)
        return 2
    configuraciones = [lote.Configuracion("Elegida" if args.mezcla else "Mixta (1 a 3 dorm.)", mezcla, sup_cap)]
    if args.comparar:
        configuraciones += [
            replace(c, supuestos=sup_cap) for c in lote.CONFIGURACIONES_POR_OMISION if c.mezcla != mezcla
        ]
    dormitorios = {t.dormitorios for c in configuraciones for t in c.mezcla}
    unidades: list[dict[str, object]] = []
    origen = "dados a mano"
    if args.atlas_json is not None and args.atlas_json.is_file():
        datos = json.loads(args.atlas_json.read_text(encoding="utf-8"))
        unidades = datos.get("unidades", [])
        origen = f"mediana del corredor en {args.atlas_json.name} al {datos.get('fecha_datos')}"
        if datos.get("ejemplo"):
            origen += " (EJEMPLO SINTÉTICO: precios inventados)"
    precios = residual.precios_del_corredor(unidades, zona.corredor or "", dormitorios)
    for d, valor in manuales.items():
        precios[d] = residual.PrecioTipologia(d, valor, 0, "manual")
    faltan = [d for d in sorted(dormitorios) if d not in precios or precios[d].usd_m2 is None]
    if faltan:
        print(f"lote: sin precio de venta para {faltan} dormitorios (usar --precio-m2 d:usd)", file=sys.stderr)
    try:
        evaluaciones = [residual.evaluar(terreno, zona, c, precios, sup_res) for c in configuraciones]
    except ImportError as error:
        print(f"lote: {error}", file=sys.stderr)
        return 2
    print(lote_web.ficha(terreno, zona, evaluaciones, origen, sup_res))
    return 0


def residual_defecto(campo: str) -> float:
    from atlas.residual import SupuestosResidual

    valor: float = getattr(SupuestosResidual(), campo)
    return valor


def construir_parser() -> argparse.ArgumentParser:
    """El parser de la línea de comandos."""
    parser = argparse.ArgumentParser(prog="atlas", description="Atlas del Suelo: captura de avisos inmobiliarios.")
    parser.add_argument("--version", action="version", version=f"atlas {__version__}")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("humo", help="dos pedidos (robots.txt y el listado) para saber si el runner pasa")
    p.add_argument("--portal", choices=sorted(captura.CAPTURAS), default="c21")
    p.set_defaults(funcion=_humo)

    p = sub.add_parser("capturar", help="captura diaria de un portal")
    p.add_argument("--portal", required=True, choices=sorted(captura.CAPTURAS))
    p.add_argument("--salida", required=True, type=Path, help="carpeta raíz (crudo/ y corridas/ van adentro)")
    p.add_argument("--max-paginas", type=int, default=None, help="tope de páginas por operación (para pruebas)")
    p.add_argument(
        "--pausa", type=float, default=None, help="segundos mínimos entre pedidos (por omisión 3; RE/MAX, 4)"
    )
    p.add_argument("--fuentes", type=Path, default=fuentes.RUTA_POR_OMISION)
    p.set_defaults(funcion=_capturar)

    p = sub.add_parser("estado-hoy", help="completa | incompleta | falta, para la repesca")
    p.add_argument("--portal", required=True, choices=sorted(captura.CAPTURAS))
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

    p = sub.add_parser(
        "controlar", help="volumen, contenido y frescura del día contra los anteriores; sale con 4 si falla"
    )
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos")
    p.add_argument(
        "--fecha", type=date.fromisoformat, default=None, help="AAAA-MM-DD (por omisión, el último completo)"
    )
    p.add_argument("--fuentes", type=Path, default=fuentes.RUTA_POR_OMISION, help="qué fuentes son obligatorias")
    p.set_defaults(funcion=_controlar)

    p = sub.add_parser("publicable", help="decide si atlas.json se publica hoy y anota web/estado.json")
    p.add_argument("--datos", required=True, type=Path, help="clon del repo de datos")
    p.add_argument("--controles", default="", help="código de salida de «atlas controlar»")
    p.add_argument("--captura", action="append", default=[], help="portal:corrió:código, p. ej. c21:true:0")
    p.add_argument("--verificar", type=Path, default=None, help="atlas.json nuevo: sale con 1 si le falta un portal")
    p.add_argument("--hecho", action="store_true", help="anota que atlas.json se exportó bien")
    p.add_argument("--fuentes", type=Path, default=fuentes.RUTA_POR_OMISION, help="qué fuentes son obligatorias")
    p.set_defaults(funcion=_publicable)

    p = sub.add_parser("gaceta", help="normas de construcción nuevas en la Gaceta Municipal de Santa Cruz")
    p.add_argument("--config", type=Path, default=gaceta.RUTA_CONFIG, help="listas y normas ya revisadas")
    p.add_argument("--avisos", type=Path, default=None, help="carpeta donde dejar un aviso .md por norma sin revisar")
    p.set_defaults(funcion=_gaceta)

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

    p = sub.add_parser(
        "resanear-fichas", help="quita firmas y contactos de las fichas ya guardadas; sin --escribir solo cuenta"
    )
    p.add_argument("--privado", required=True, type=Path, help="clon del repo del crudo (con fichas/)")
    p.add_argument("--escribir", action="store_true", help="reescribe los archivos (no la historia de git)")
    p.set_defaults(funcion=_resanear_fichas)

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
    p.add_argument(
        "--normativa", type=Path, default=None, help="carpeta de normativa (por omisión, <config>/normativa)"
    )
    p.add_argument("--sin-lote", action="store_true", help="sin las claves del piloto de lote")
    p.add_argument(
        "--cobertura", type=Path, default=None, help="cifras de cobertura (por omisión, <config>/cobertura.yaml)"
    )
    p.add_argument("--sin-cobertura", action="store_true", help="sin la clave cobertura")
    p.set_defaults(funcion=_exportar_web)

    p = sub.add_parser("lote", help="ficha de un lote: capacidad, precio máximo y sensibilidad (extra lote)")
    p.add_argument("--zona", required=True, help="id de config/normativa (f1-segundo-anillo, f3-cristo-redentor)")
    p.add_argument("--superficie", required=True, type=float, help="m²")
    p.add_argument("--frente", required=True, type=float, help="m")
    p.add_argument("--fondo", type=float, default=None, help="m (por omisión, superficie / frente)")
    p.add_argument("--esquina", action="store_true", help="lote de esquina")
    p.add_argument("--mezcla", default=None, help="dormitorios:m²:participación, p. ej. 1:55:40,2:85:45,3:115:15")
    p.add_argument("--comparar", action="store_true", help="agrega las mezclas por omisión, lado a lado")
    p.add_argument(
        "--atlas-json",
        type=Path,
        default=Path("outputs/web/atlas-ejemplo.json"),
        help="atlas.json de donde salen los precios del corredor (por omisión, el ejemplo sintético)",
    )
    p.add_argument("--precio-m2", default=None, help="USD/m² a mano por dormitorios, p. ej. 1:1650,2:1600")
    p.add_argument("--costo-obra", type=float, default=residual_defecto("costo_obra_m2"), help="USD/m² construido")
    p.add_argument("--absorcion", type=float, default=None, help="unidades por mes (por omisión, 1/30 de las unidades)")
    p.add_argument("--meses-obra", type=int, default=residual_defecto("meses_obra"))
    p.add_argument("--tasa", type=float, default=residual_defecto("tasa_exigida"), help="tasa exigida anual")
    p.add_argument("--eficiencia", type=float, default=0.70, help="m² vendibles / m² construidos")
    p.add_argument("--vendible-computable", type=float, default=0.90, help="m² vendibles / m² computables")
    p.add_argument("--categoria-retiro", type=int, choices=[1, 2, 3], default=1)
    p.add_argument("--ecosostenible", action="store_true", help="suma el incentivo ecosostenible al IA")
    p.add_argument("--torre-aislada", action="store_true", help="torre sin basamento ni apoyos (otro índice)")
    p.add_argument("--normativa", type=Path, default=Path("config/normativa"))
    p.set_defaults(funcion=_lote)

    p = sub.add_parser("cobertura", help="oferta nueva que ve el Atlas contra permisos y censos (orden de magnitud)")
    p.add_argument("--duckdb", type=Path, default=None, help="base de atlas derivar; sin ella, solo las cifras")
    p.add_argument("--cifras", type=Path, default=cobertura_modulo.RUTA_POR_OMISION, help="config/cobertura.yaml")
    p.set_defaults(funcion=_cobertura)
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
