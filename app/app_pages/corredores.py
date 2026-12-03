"""Corredores: dos corredores lado a lado en el mismo segmento y rango de m²."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

import comun
from atlas import explorador
from atlas.explorador import Filtros, ResumenCorredor

datos = comun.base()
opciones = datos.opciones()
lista = opciones["corredor"]
if len(lista) < 2:
    st.info("Hacen falta al menos dos corredores en la base (config/corredores.geojson).", icon=":material/info:")
    st.stop()

with st.container(border=True):
    fila1 = st.columns(4)
    primero = fila1[0].selectbox(
        "Corredor A",
        lista,
        index=lista.index("equipetrol") if "equipetrol" in lista else 0,
        format_func=explorador.nombre_corredor,
        key="corredores_a",
    )
    restantes = [c for c in lista if c != primero]
    segundo = fila1[1].selectbox(
        "Corredor B",
        restantes,
        index=restantes.index("zona-norte") if "zona-norte" in restantes else 0,
        format_func=explorador.nombre_corredor,
        key="corredores_b",
    )
    operacion = (
        fila1[2].segmented_control(
            "Operación", opciones["operacion"], default="venta", format_func=str.capitalize, key="corredores_operacion"
        )
        or "venta"
    )
    tipo = fila1[3].selectbox(
        "Tipo",
        opciones["tipo"],
        index=opciones["tipo"].index("departamento") if "departamento" in opciones["tipo"] else 0,
        format_func=str.capitalize,
        key="corredores_tipo",
    )
    fila2 = st.columns([2, 3])
    m2 = fila2[0].slider("Rango de m²", 0, 400, (30, 150), step=5, key="corredores_m2")
    dormitorios = fila2[1].pills(
        "Dormitorios",
        list(explorador.DORMITORIOS),
        selection_mode="multi",
        format_func=comun.dormitorios_corto,
        key="corredores_dormitorios",
        help="Sin elegir, todos.",
    )

filtros = Filtros(
    operacion=operacion,
    tipos=(tipo,),
    dormitorios=tuple(dormitorios),
    m2=(float(m2[0]), float(m2[1])),
)
resumenes = datos.comparar(filtros, (primero, segundo))
segmento = f"{tipo} en {operacion}, {m2[0]} a {m2[1]} m²" + (
    f", {', '.join(comun.etiqueta_dormitorios(d).lower() for d in dormitorios)}" if dormitorios else ""
)
st.caption(f"Segmento: {segmento} · avisos activos · corte {datos.fecha_corte}.")


def tarjeta(resumen: ResumenCorredor) -> None:
    with st.container(border=True, height="stretch"):
        st.subheader(explorador.nombre_corredor(resumen.corredor))
        if resumen.oculto:
            st.info(
                f"{resumen.n} avisos con precio comparable (de {resumen.n_avisos}): con menos de 5 no se "
                "muestran cifras.",
                icon=":material/visibility_off:",
            )
            return
        with st.container(horizontal=True):
            st.metric("USD/m² mediana", comun.numero(resumen.usd_m2_mediana))
            st.metric("USD/m² p10 a p90", f"{comun.numero(resumen.usd_m2_p10)} a {comun.numero(resumen.usd_m2_p90)}")
        with st.container(horizontal=True):
            st.metric("Precio total mediano", comun.numero(resumen.precio_usd_mediana, prefijo="USD "))
            st.metric("m² mediano", comun.numero(resumen.m2_mediana, 1))
        st.caption(
            f"n = {resumen.n} avisos con precio comparable (de {resumen.n_avisos} en el segmento) · "
            f"precio pedido, no de cierre · corte {datos.fecha_corte}."
        )


columnas = st.columns(2)
for columna, resumen in zip(columnas, resumenes, strict=True):
    with columna:
        tarjeta(resumen)


def barras(filas: list[dict[str, Any]], titulo: str, alt: str) -> None:
    tabla = pd.DataFrame(filas)
    nombres = [c for c in tabla.columns if c != "categoria"]
    st.markdown(f"**{titulo}**")
    st.echarts_chart(
        {
            "legend": {"top": 0},
            "grid": {"top": 36, "left": 8, "right": 8, "bottom": 8, "containLabel": True},
            "tooltip": {"trigger": "axis", "valueFormatter": "percent"},
            "dataset": {"source": tabla},
            "xAxis": {"type": "category", "axisLabel": {"interval": 0}},
            "yAxis": {"type": "value", "axisLabel": {"formatter": "percent"}},
            "series": [
                {
                    "type": "bar",
                    "name": n,
                    "encode": {"x": "categoria", "y": n},
                    "barMaxWidth": 28,
                    "itemStyle": {"color": color},
                }
                for n, color in zip(nombres, comun.COLORES_SERIE, strict=False)
            ],
        },
        height=320,
        alt=alt,
    )


ns = " y ".join(f"{explorador.nombre_corredor(r.corredor)} n = {r.n_avisos}" for r in resumenes)
izquierda, derecha = st.columns(2)
with izquierda:
    barras(
        explorador.mezcla(resumenes, "dormitorios", explorador.DORMITORIOS_CORTOS),
        "Mezcla por dormitorios",
        "Participación de cada tipología de dormitorios en la oferta de los dos corredores",
    )
    st.caption(f"Parte de los avisos del segmento ({ns}) · corte {datos.fecha_corte}.")
with derecha:
    barras(
        explorador.mezcla(resumenes, "etapas", explorador.ETAPAS_CORTAS),
        "Oferta por etapa",
        "Participación de preventa, en obra, a estrenar y usado en la oferta de los dos corredores",
    )
    st.caption(f"Etapa leída del título; «sin dato» cuando el título no la dice ({ns}) · corte {datos.fecha_corte}.")

with st.expander("Tabla de la comparación", icon=":material/table:"):
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Corredor": explorador.nombre_corredor(r.corredor),
                    "Avisos en el segmento": r.n_avisos,
                    "Con precio comparable": r.n,
                    "USD/m² mediana": r.usd_m2_mediana,
                    "USD/m² p10": r.usd_m2_p10,
                    "USD/m² p90": r.usd_m2_p90,
                    "Precio total mediano (USD)": r.precio_usd_mediana,
                    "m² mediano": r.m2_mediana,
                }
                for r in resumenes
            ]
        ),
        column_config={
            c: st.column_config.NumberColumn(format="%.0f")
            for c in ("USD/m² mediana", "USD/m² p10", "USD/m² p90", "Precio total mediano (USD)", "m² mediano")
        },
        hide_index=True,
        alt="Cifras de los dos corredores comparados",
    )
