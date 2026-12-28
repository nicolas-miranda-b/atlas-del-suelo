# Atlas del Suelo

[![CI](https://github.com/nicolas-miranda-b/atlas-del-suelo/actions/workflows/ci.yml/badge.svg)](https://github.com/nicolas-miranda-b/atlas-del-suelo/actions/workflows/ci.yml)

En Bolivia no hay una base histórica de la oferta inmobiliaria: los portales muestran lo que está
publicado hoy y lo de ayer se pierde. Este proyecto captura cada día los avisos públicos, los sanea
y guarda una foto por día, para armar después la historia de precios y de proyectos por corredor.

**Para quién.** Gerencias de desarrollo y comités de inversión de constructoras e inmobiliarias que
deciden dónde lanzar su próximo proyecto, con qué mezcla de unidades y contra qué oferta competirán.

> **Precio pedido, no de cierre.** Todo precio que salga de aquí es el que pide el aviso. No es el
> precio al que se vendió ni una tasación.

## Estado

**Etapa 2: normalización.** Una corrida diaria lee Century 21 Bolivia en todo el país (venta y
alquiler) y, desde el 5-dic-2026, RE/MAX Bolivia (venta, alquiler y anticrético), la sanea con una lista blanca y la guarda en un repositorio privado del crudo:

- `crudo/portal={c21,remax}/fecha=AAAA-MM-DD/avisos.jsonl.zst`: un aviso saneado por línea;
- `corridas/fecha=AAAA-MM-DD/corridas.parquet`: una fila por corrida, con el total que declara el
  portal, los avisos vistos y si la corrida quedó completa.

Después la normaliza en otro repositorio, de datos (privado por ahora, pensado para publicarse), en
capas Parquet de solo agregar:

- `avistamientos/`: cada aviso visto cada día;
- `versiones/`: una fila cada vez que cambia el contenido de un aviso (no los contadores), con
  operación, tipo, precio, m², dormitorios, zona y celda H3;
- `corridas/`: copia de la del crudo, para saber qué días se vieron completos;
- `tipo_cambio/`: la serie diaria USD/BOB oficial del Banco Central de Bolivia.

La coordenada exacta, la calle y el título de cada versión, que nunca se publican, quedan aparte en
`versiones_privadas/`, dentro del repositorio del crudo.

**Etapa 3: derivadas, proyectos y explorador (local).** `atlas derivar` arma una base DuckDB con los
avisos actuales (activo, ausente o retirado tras 3 corridas completas sin verlo), el precio en dólares
con el tipo de cambio del día, el historial de precios, los **proyectos** (edificios y condominios
armados con los avisos que los publican) y la oferta por corredor y mes. Los títulos se leen con reglas
y, para lo que las reglas no resuelven, con un modelo de lenguaje opcional que nunca fija precios.
Los corredores (Equipetrol, Zona Norte y Urubó como control) son polígonos borrador en
[config/corredores.geojson](config/corredores.geojson).

**Etapa 4: fichas y datos para el sitio.** `atlas fichas` lee, con un tope diario, la ficha de los
avisos nuevos o cambiados dentro de un corredor: la descripción (que queda en privado) completa la etapa,
la entrega anunciada, el nombre del edificio y los pisos que el título no dice. `atlas exportar-web`
arma el `atlas.json` que lee la página del sitio, solo con columnas públicas (contrato en
[docs/atlas-web.schema.json](docs/atlas-web.schema.json); un ejemplo sintético en
[outputs/web/atlas-ejemplo.json](outputs/web/atlas-ejemplo.json)). Un salto de precio absurdo (un error
de tipeo) no cuenta como rebaja ni alza.

**Etapa 5: piloto de lote.** `atlas lote` dice cuánto se puede construir en un lote de dos fajas de
Santa Cruz (F1, 2.º anillo, en Equipetrol; F3, Av. Cristo Redentor, en Zona Norte), con la normativa
del Código de Urbanismo y Obras citada artículo por artículo ([docs/normativa.md](docs/normativa.md)):
huella, pisos, m² computables, vendibles y construidos, departamentos por mezcla y estacionamientos.
Con los precios del corredor del Atlas, calcula el precio máximo que se puede pagar por el lote con el
método residual de [factibilidad-inmobiliaria](https://github.com/nicolas-miranda-b/factibilidad-inmobiliaria)
y su sensibilidad a costos, precios y atrasos (el costo del atraso sale de
[control-obra](https://github.com/nicolas-miranda-b/control-obra)). Los supuestos (eficiencia, costo de
obra, absorción) están a la vista. **No reemplaza una consulta al municipio ni un estudio de suelo.**

```
pip install -e ".[lote]"
atlas lote --zona f1-segundo-anillo --superficie 600 --frente 20 --comparar
```

**Etapa 6: cobertura.** `atlas cobertura` dice qué parte del mercado ve el Atlas: los m² de
departamentos nuevos (preventa, en obra, a estrenar) anunciados en el municipio de Santa Cruz de la
Sierra contra la superficie de los permisos de construcción del INE y el Censo de Obras de CADECOCRUZ,
cargados a mano con hoja y celda o página en [config/cobertura.yaml](config/cobertura.yaml). Es una
razón de orden de magnitud con su explicación, no un porcentaje: lo anunciado hoy es un stock y los
permisos, un flujo anual de todo uso ([docs/metodo.md](docs/metodo.md) §23).

Todavía no se publican datos. Qué se lee de cada portal, qué se publica y cómo pedir un retiro:
[FUENTES.md](FUENTES.md). Cómo se recorre el portal, cuándo una corrida cuenta como completa, cómo se
normaliza, cómo se agrupan los proyectos y sus límites: [docs/metodo.md](docs/metodo.md).

```
atlas humo --portal c21                       # dos pedidos: ¿el runner llega al portal sin desafío? (c21 | remax)
atlas capturar --portal c21 --salida <dir>    # la captura del día (c21 | remax)
atlas estado-hoy --portal c21 --salida <dir>  # completa | incompleta | falta (para la repesca)
atlas normalizar --crudo <dir> --datos <dir> --privado <dir>  # lo pendiente; --desde reconstruye
atlas tipo-cambio --datos <dir>               # serie del BCB; --html <archivo> lee una página guardada
atlas fichas --datos <dir> --privado <dir>    # fichas de avisos nuevos o cambiados en un corredor (150 por día)
atlas derivar --datos <dir> --privado <dir> --salida datos.duckdb  # --publico: sin columnas privadas
atlas corredores-borrador --duckdb datos.duckdb                     # redibuja los polígonos borrador
atlas exportar-web --duckdb datos.duckdb --salida atlas.json        # JSON público del sitio; --ejemplo: sintético
atlas lote --zona f3-cristo-redentor --superficie 1000 --frente 25  # capacidad y precio máximo de un lote
atlas controlar --datos <dir>                   # volumen, contenido y frescura contra los días anteriores
atlas gaceta                                    # normas de construcción nuevas en la Gaceta Municipal
atlas cobertura --duckdb datos.duckdb                               # oferta nueva vista contra permisos y censos
```

### Explorador local

```
pip install -e ".[app]"
streamlit run app/Inicio.py -- --duckdb <ruta a datos.duckdb>
```

(o `ATLAS_DUCKDB=<ruta> streamlit run app/Inicio.py`). Abre la base solo para leer. Tres páginas:
**Mapa** (avisos o hexágonos con la mediana de USD/m², con filtros), **Proyectos** (tabla, mapa por
etapa y ficha con el enlace a cada aviso original) y **Corredores** (dos corredores en el mismo
segmento y rango de m²). Cifras con menos de 5 avisos, ocultas.

## Qué se guarda y qué nunca

| Se guarda | Nunca se guarda |
|---|---|
| Precio pedido y moneda, tipo de operación y de inmueble, m², dormitorios, baños, estacionamientos | Nombre, teléfono, correo, WhatsApp, foto o id del asesor |
| Departamento, municipio, zona; calle y coordenada (solo en privado) | Fotos (solo se guarda cuántas tiene el aviso) |
| Fechas de alta y de modificación, estado del aviso | Teléfonos, correos o usuarios de redes escritos dentro del título o la descripción, y el nombre o la firma del asesor en la descripción: se borran al leer |
| Descripción de la ficha, año de construcción, pisos y amenidades (la descripción, solo en privado) | Lo del asesor y la oficina que trae la ficha |
| Oficina que publica (persona jurídica) y enlace a la ficha original | Cualquier campo nuevo que el portal agregue: se descarta y se cuenta |
| Las marcas del portal de precio o calle ocultos, para respetarlas al publicar | |

El saneado es por **lista blanca**: pasa solo lo que está en la lista. Los registros de las
corridas (que en un repositorio público son públicos) muestran conteos, nunca avisos.

## Fuentes

| Fuente | Estado | Por qué |
|---|---|---|
| Century 21 Bolivia | Activa (publicación a confirmar con C21) | `robots.txt` permite el listado; JSON público sin clave |
| RE/MAX Bolivia | Activa desde el 5-dic-2026 (publicación a confirmar con RE/MAX) | `robots.txt` permite todo; el listado es la página pública del buscador (Inertia.js), sin clave |
| InfoCasas | Bloqueada | Sus condiciones prohíben copiar sin permiso escrito |
| UltraCasas | Bloqueada | Respondió 403: no se insiste |

El detalle, con la base legal y la fecha en que se comprobó, está en [config/fuentes.yaml](config/fuentes.yaml).
No se evade ningún bloqueo: un desafío anti-bot o un 403 detiene la corrida.

## Fuentes y retiro

Qué se lee de cada portal y con qué base, qué se publica y qué nunca, y cómo pedir el retiro de un aviso
o de una fuente: [FUENTES.md](FUENTES.md).

## Licencia

El código es MIT ([LICENSE](LICENSE)). Los datos no se publican todavía.
