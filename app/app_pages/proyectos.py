"""Proyectos: tabla, mapa por etapa y ficha con el enlace a cada aviso original."""

from __future__ import annotations

import pandas as pd
import pydeck as pdk
import streamlit as st

import comun
from atlas import explorador

datos = comun.base()
opciones = datos.opciones()
por_omision = [c for c in ("equipetrol", "zona-norte") if c in opciones["corredor"]]

with st.container(border=True):
    columnas = st.columns([2.4, 3, 1.2])
    corredores = columnas[0].multiselect(
        "Corredor",
        opciones["corredor"],
        default=por_omision,
        format_func=explorador.nombre_corredor,
        placeholder="Todos",
        key="proyectos_corredores",
    )
    etapas = columnas[1].pills(
        "Etapa",
        list(explorador.ETAPAS),
        selection_mode="multi",
        format_func=comun.etapa_corta,
        key="proyectos_etapas",
    )
    minimo = columnas[2].number_input("Mínimo de avisos", 1, 50, 2, key="proyectos_minimo")

filas = datos.proyectos(tuple(corredores), tuple(etapas), int(minimo))
st.caption(
    "Unidades anunciadas: avisos de venta del proyecto en el portal, **no** su inventario. "
    f"{len(filas)} proyectos · corte {datos.fecha_corte}."
)
if not filas:
    st.info("Ningún proyecto cumple los filtros.", icon=":material/filter_alt_off:")
    st.stop()

tabla = pd.DataFrame(filas)
tabla["corredor_texto"] = tabla["corredor"].map(explorador.nombre_corredor)
tabla["etapa_texto"] = tabla["etapa"].map(comun.etiqueta_etapa)
tabla["entrega"] = [
    "" if pd.isna(a) else (f"{int(a)}-{int(m):02d}" if not pd.isna(m) else str(int(a)))
    for a, m in zip(tabla["entrega_anio"], tabla["entrega_mes"], strict=True)
]
tabla["m2_rango"] = [
    f"{comun.numero(lo)} a {comun.numero(hi)}" if not pd.isna(lo) else "—"
    for lo, hi in zip(tabla["m2_min"], tabla["m2_max"], strict=True)
]

mapa, lista = st.columns([2, 3])
with lista:
    evento = st.dataframe(
        tabla[
            [
                "nombre",
                "corredor_texto",
                "etapa_texto",
                "entrega",
                "unidades_anunciadas",
                "unidades_disponibles",
                "tipologias",
                "m2_rango",
                "usd_m2_mediana",
                "n_precios",
                "n_oficinas",
            ]
        ],
        column_config={
            "nombre": st.column_config.TextColumn("Proyecto", pinned=True),
            "corredor_texto": "Corredor",
            "etapa_texto": "Etapa",
            "entrega": "Entrega",
            "unidades_anunciadas": st.column_config.NumberColumn("Avisos", help="Unidades anunciadas, no inventario"),
            "unidades_disponibles": st.column_config.NumberColumn(
                "Disponibles", help="Vistos en la última corrida completa"
            ),
            "tipologias": "Tipologías",
            "m2_rango": "m²",
            "usd_m2_mediana": st.column_config.NumberColumn("USD/m² mediana", format="%.0f"),
            "n_precios": st.column_config.NumberColumn("n precios", help="Avisos con USD/m² comparable"),
            "n_oficinas": st.column_config.NumberColumn("Oficinas"),
        },
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key="proyectos_tabla",
        height=480,
        alt="Proyectos con sus avisos, etapa, tipologías y USD/m²; elegí uno para ver su ficha",
    )

with mapa:
    en_mapa = tabla.dropna(subset=["lat", "lon"]).copy()
    en_mapa["color"] = [list(comun.COLORES_ETAPA.get(e, comun.COLORES_ETAPA["sin_dato"])) for e in en_mapa["etapa"]]
    en_mapa["radio"] = en_mapa["unidades_anunciadas"].map(lambda n: 25 + 12 * n**0.5)
    capa = pdk.Layer(
        "ScatterplotLayer",
        en_mapa[["lon", "lat", "color", "radio", "nombre", "unidades_anunciadas", "etapa_texto", "tipologias"]],
        get_position="[lon, lat]",
        get_fill_color="color",
        get_radius="radio",
        radius_min_pixels=4,
        stroked=True,
        get_line_color=[255, 255, 255],
        line_width_min_pixels=1,
        pickable=True,
        opacity=0.9,
        id="proyectos",
    )
    puntos = list(zip(en_mapa["lat"], en_mapa["lon"], strict=True))
    st.pydeck_chart(
        pdk.Deck(
            map_style=None,
            layers=[*comun.capa_corredores(), capa],
            initial_view_state=comun.vista_inicial(puntos, zoom=12),
            tooltip={"html": "<b>{nombre}</b><br/>{unidades_anunciadas} avisos · {etapa_texto}<br/>{tipologias}"},
        ),
        height=480,
        alt="Proyectos en el mapa, coloreados por etapa y más grandes con más avisos",
    )
    comun.leyenda_etapas(tabla["etapa"].value_counts().to_dict())
    if not datos.local:
        st.caption("Base pública: cada proyecto se ubica en el centro de su celda H3 de resolución 9.")

seleccion = evento.selection.rows
proyecto = tabla.iloc[seleccion[0] if seleccion else 0]
st.subheader(str(proyecto["nombre"]))
if not seleccion:
    st.caption("Ficha del primer proyecto de la tabla: elegí otro con la casilla de la izquierda de cada fila.")

with st.container(horizontal=True):
    st.metric("Avisos", int(proyecto["unidades_anunciadas"]), border=True, help="Unidades anunciadas, no inventario")
    st.metric(
        "Disponibles",
        int(proyecto["unidades_disponibles"]),
        border=True,
        help="Avisos vistos en la última corrida completa",
    )
    st.metric(
        "USD/m² mediana",
        comun.numero(None if pd.isna(proyecto["usd_m2_mediana"]) else float(proyecto["usd_m2_mediana"])),
        border=True,
        help=f"Sobre {int(proyecto['n_precios'])} avisos con precio comparable. Precio pedido, no de cierre.",
    )
    st.metric("m²", proyecto["m2_rango"], border=True)

fuente_etapa = proyecto["etapa_fuente"] or "sin fuente"
fuente_entrega = proyecto["entrega_fuente"] or "sin fuente"
ficha = {
    "Corredor": proyecto["corredor_texto"],
    "Etapa": f"{proyecto['etapa_texto']} (de: {fuente_etapa})",
    "Entrega": f"{proyecto['entrega'] or 'sin dato'} (de: {fuente_entrega})",
    "Tipologías": proyecto["tipologias"] or "sin dato",
    "Precio pedido (USD)": (
        f"{comun.numero(proyecto['precio_usd_min'])} a {comun.numero(proyecto['precio_usd_max'])}"
        if not pd.isna(proyecto["precio_usd_min"])
        else "sin dato"
    ),
    "Oficinas": str(int(proyecto["n_oficinas"]))
    + (f": {proyecto['nombres_oficinas']}" if datos.local and proyecto.get("nombres_oficinas") else ""),
    "Visto": f"del {proyecto['primera_vez']} al {proyecto['ultima_vez']}",
    "Armado": "registro curado" if proyecto["origen"] == "registro" else "automático (nombre y cercanía)",
}
if proyecto["nombre_repetido_lejos"]:
    ficha["Revisar"] = "hay otro grupo con el mismo nombre a menos de 2 km"
st.table(ficha, border="horizontal", width="content")

unidades = pd.DataFrame(datos.avisos_de_proyecto(str(proyecto["id_proyecto"])))
unidades["dormitorios"] = unidades["dormitorios"].map(comun.etiqueta_dormitorios)
unidades["etapa"] = unidades["etapa"].map(comun.etiqueta_etapa)
columnas_unidades = [
    "dormitorios",
    "m2_construidos",
    "precio_usd",
    "usd_m2",
    "apto_agregados",
    "etapa",
    "estado",
    "ultima_vez",
    "url",
]
if datos.local:
    columnas_unidades.insert(0, "encabezado")
st.dataframe(
    unidades[columnas_unidades],
    column_config={
        "encabezado": "Título",
        "dormitorios": "Dormitorios",
        "m2_construidos": st.column_config.NumberColumn("m²", format="%.1f"),
        "precio_usd": st.column_config.NumberColumn("Precio pedido (USD)", format="%.0f"),
        "apto_agregados": st.column_config.CheckboxColumn(
            "Comparable", help="Sin banderas de moneda o de USD/m² fuera de rango: entra en las medianas"
        ),
        "usd_m2": st.column_config.NumberColumn("USD/m²", format="%.0f"),
        "etapa": "Etapa",
        "estado": "Estado",
        "ultima_vez": st.column_config.DateColumn("Visto por última vez"),
        "url": st.column_config.LinkColumn("Aviso original", display_text="Abrir en el portal"),
    },
    hide_index=True,
    alt="Avisos del proyecto elegido con su precio pedido y enlace al portal",
)
