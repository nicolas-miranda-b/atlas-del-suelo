"""Explorador local del Atlas del Suelo.

    streamlit run app/Inicio.py -- --duckdb <ruta a datos.duckdb>

o con la variable ``ATLAS_DUCKDB``. Abre la base solo para leer.
"""

from __future__ import annotations

import streamlit as st

import comun

st.set_page_config(layout="wide")

pagina = st.navigation(
    [
        st.Page(
            "app_pages/mapa.py",
            title="Mapa",
            icon=":material/map:",
            default=True,
            help="Avisos o hexágonos con la mediana de USD/m². Filtros por operación, tipo, dormitorios, "
            "m², etapa y precio.",
        ),
        st.Page(
            "app_pages/proyectos.py",
            title="Proyectos",
            icon=":material/apartment:",
            help="Edificios y condominios armados con los avisos: tabla, mapa por etapa y ficha con el "
            "enlace a cada aviso original.",
        ),
        st.Page(
            "app_pages/corredores.py",
            title="Corredores",
            icon=":material/compare_arrows:",
            help="Dos corredores lado a lado en el mismo segmento y rango de m²: USD/m², precio total, "
            "dormitorios y etapa.",
        ),
    ],
    position="top",
)

datos = comun.base()
st.title(f"Atlas del Suelo · {pagina.title}")
comun.cabecera(datos)
pagina.run()
