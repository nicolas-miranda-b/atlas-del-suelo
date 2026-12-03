"""Mapa: avisos (base local) o hexágonos H3 con n y la mediana de USD/m²."""

from __future__ import annotations

import pandas as pd
import pydeck as pdk
import streamlit as st

import comun
from atlas import explorador
from atlas.explorador import Filtros

datos = comun.base()
opciones = datos.opciones()

with st.container(border=True):
    fila1 = st.columns([1.6, 1.6, 2.2, 1.2])
    operacion = fila1[0].segmented_control(
        "Operación",
        opciones["operacion"],
        default="venta" if "venta" in opciones["operacion"] else None,
        format_func=str.capitalize,
        key="mapa_operacion",
    )
    tipos = fila1[1].multiselect(
        "Tipo",
        opciones["tipo"],
        default=["departamento"] if "departamento" in opciones["tipo"] else [],
        format_func=str.capitalize,
        key="mapa_tipos",
    )
    corredores = fila1[2].multiselect(
        "Corredor",
        opciones["corredor"],
        format_func=explorador.nombre_corredor,
        placeholder="Todos (también fuera de los corredores)",
        key="mapa_corredores",
    )
    vistas = ["Hexágonos", "Avisos"] if datos.local else ["Hexágonos"]
    vista = fila1[3].segmented_control("Ver", vistas, default="Hexágonos", key="mapa_vista") or "Hexágonos"

    fila2 = st.columns([1.9, 2.3, 1.4, 1.4])
    dormitorios = fila2[0].pills(
        "Dormitorios",
        list(explorador.DORMITORIOS),
        selection_mode="multi",
        format_func=comun.dormitorios_corto,
        key="mapa_dormitorios",
    )
    etapas = fila2[1].pills(
        "Etapa", list(explorador.ETAPAS), selection_mode="multi", format_func=comun.etapa_corta, key="mapa_etapas"
    )
    m2 = fila2[2].slider("m²", 0, 500, (0, 500), step=10, key="mapa_m2", help="500 incluye todo lo de más.")
    precio = fila2[3].slider(
        "Precio (miles de USD)", 0, 1000, (0, 1000), step=10, key="mapa_precio", help="1.000 incluye todo lo de más."
    )

filtros = Filtros(
    operacion=operacion,
    tipos=tuple(tipos),
    dormitorios=tuple(dormitorios),
    etapas=tuple(etapas),
    corredores=tuple(corredores),
    m2=None if m2 == (0, 500) else (float(m2[0]), float(m2[1]) if m2[1] < 500 else 1e9),
    precio_usd=None if precio == (0, 1000) else (precio[0] * 1000.0, precio[1] * 1000.0 if precio[1] < 1000 else 1e12),
)

if vista == "Avisos":
    filas = datos.avisos(filtros)
    utiles = [f for f in filas if f["coordenada_util"]]
    tabla = pd.DataFrame(utiles)
    if tabla.empty:
        st.info("Ningún aviso con coordenada útil cumple los filtros.", icon=":material/filter_alt_off:")
        st.stop()
    tabla["color"] = [list(comun.COLORES_ETAPA.get(e, comun.COLORES_ETAPA["sin_dato"])) for e in tabla["etapa"]]
    tabla["etapa_texto"] = tabla["etapa"].map(comun.etiqueta_etapa)
    tabla["dormitorios_texto"] = tabla["dormitorios"].map(comun.etiqueta_dormitorios)
    tabla["precio_texto"] = tabla["precio_usd"].map(lambda v: comun.numero(v, prefijo="USD "))
    tabla["usd_m2_texto"] = tabla["usd_m2"].map(comun.numero)
    tabla["m2_texto"] = tabla["m2_base"].map(lambda v: comun.numero(v, 1))
    capa = pdk.Layer(
        "ScatterplotLayer",
        tabla[
            [
                "lon",
                "lat",
                "color",
                "etapa_texto",
                "dormitorios_texto",
                "precio_texto",
                "usd_m2_texto",
                "m2_texto",
                "tipo",
                "encabezado",
            ]
        ],
        get_position="[lon, lat]",
        get_fill_color="color",
        get_radius=18,
        radius_min_pixels=3,
        radius_max_pixels=9,
        stroked=True,
        get_line_color=[255, 255, 255],
        line_width_min_pixels=1,
        pickable=True,
        opacity=0.85,
        id="avisos",
    )
    tooltip = {
        "html": "<b>{encabezado}</b><br/>{tipo} · {dormitorios_texto} · {m2_texto} m²<br/>"
        "{precio_texto} · {usd_m2_texto} USD/m²<br/>Etapa: {etapa_texto}",
    }
    puntos = list(zip(tabla["lat"], tabla["lon"], strict=True))
    st.pydeck_chart(
        pdk.Deck(
            map_style=None,
            layers=[*comun.capa_corredores(), capa],
            initial_view_state=comun.vista_inicial(puntos),
            tooltip=tooltip,
        ),
        height=560,
        alt="Avisos filtrados en el mapa, coloreados por etapa",
    )
    conteo_etapas = tabla["etapa"].value_counts().to_dict()
    comun.leyenda_etapas(conteo_etapas)
    sospechosos = len(filas) - len(utiles)
    st.caption(
        f"{len(utiles)} avisos en el mapa · {sospechosos} sin coordenada útil (compartida por varias oficinas, "
        f"de varias zonas o de baja precisión) quedan fuera del mapa pero cuentan en las cifras · "
        f"corte {datos.fecha_corte}."
    )
    with st.expander("Tabla de avisos", icon=":material/table:"):
        st.dataframe(
            tabla[
                [
                    "encabezado",
                    "tipo",
                    "dormitorios_texto",
                    "m2_base",
                    "precio_usd",
                    "usd_m2",
                    "etapa_texto",
                    "corredor",
                    "url",
                ]
            ],
            column_config={
                "encabezado": "Título",
                "tipo": "Tipo",
                "dormitorios_texto": "Dormitorios",
                "m2_base": st.column_config.NumberColumn("m²", format="%.0f"),
                "precio_usd": st.column_config.NumberColumn("Precio (USD)", format="%.0f"),
                "usd_m2": st.column_config.NumberColumn("USD/m²", format="%.0f"),
                "etapa_texto": "Etapa",
                "corredor": "Corredor",
                "url": st.column_config.LinkColumn("Aviso", display_text="Abrir"),
            },
            hide_index=True,
            alt="Avisos filtrados con su precio pedido y enlace al portal",
        )
else:
    celdas = pd.DataFrame(datos.hexagonos(filtros))
    if celdas.empty:
        st.info("Ningún aviso cumple los filtros.", icon=":material/filter_alt_off:")
        st.stop()
    celdas["color"] = [list(comun.RAMPA[explorador.tramo(n)]) for n in celdas["n"]]
    capa = pdk.Layer(
        "PolygonLayer",
        celdas[["contorno", "color", "n", "usd_m2_texto", "n_precio"]],
        get_polygon="contorno",
        get_fill_color="color",
        get_line_color=[255, 255, 255],
        line_width_min_pixels=1,
        stroked=True,
        filled=True,
        opacity=0.75,
        pickable=True,
        id="hexagonos",
    )
    tooltip = {"html": "<b>{n}</b> avisos<br/>USD/m² mediana: {usd_m2_texto}<br/>con precio comparable: {n_precio}"}
    centros = [explorador.centro_de_celda(c) for c in celdas["h3_9"]]
    st.pydeck_chart(
        pdk.Deck(
            map_style=None,
            layers=[*comun.capa_corredores(), capa],
            initial_view_state=comun.vista_inicial(centros),
            tooltip=tooltip,
        ),
        height=560,
        alt="Cantidad de avisos por hexágono de unos 0,1 km², más oscuro donde hay más",
    )
    items = [
        (f"{texto} {'aviso' if texto == '1' else 'avisos'}", color)
        for texto, color in zip(explorador.tramos_texto(), comun.RAMPA, strict=True)
    ]
    comun.leyenda(items)
    st.caption(
        f"{int(celdas['n'].sum())} avisos en {len(celdas)} hexágonos H3 de resolución 9 (unos 0,1 km²) · "
        f"la mediana de USD/m² se muestra con 5 o más avisos comparables · corte {datos.fecha_corte}."
    )
    with st.expander("Tabla de hexágonos", icon=":material/table:"):
        st.dataframe(
            celdas[["h3_9", "n", "n_precio", "usd_m2_mediana"]].sort_values("n", ascending=False),
            column_config={
                "h3_9": "Celda H3",
                "n": st.column_config.NumberColumn("Avisos"),
                "n_precio": st.column_config.NumberColumn("Con precio comparable"),
                "usd_m2_mediana": st.column_config.NumberColumn("USD/m² mediana", format="%.0f"),
            },
            hide_index=True,
            alt="Avisos y mediana de USD/m² por hexágono",
        )
