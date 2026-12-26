# Cómo evaluar dos departamentos para renta en Santa Cruz

Propuesta inicial para [la investigación de Atlas #14](https://github.com/nicolas-miranda-b/atlas-del-suelo/issues/14). Este documento propone pruebas. No declara funcionalidades implementadas. Las dos unidades son ficticias.

## La decisión del piloto

Comparar departamentos terminados de un dormitorio, en alquiler residencial de largo plazo, con parqueo y amoblamiento identificados. Empezar con Equipetrol y Zona Norte como polígonos provisionales. Separar preventa, alquiler temporal y anticrético. La salida es una ficha con **precio máximo condicionado, rango de alquiler, evidencia, escenario adverso y causas para desistir**. Contemplar la alternativa de esperar.

### Qué muestran los casos publicados

|Referencia|Qué hace y qué conviene probar|Qué queda sin demostrar|
|---|---|---|
|[Generali Real Estate](https://www.generali.com/info/discovering-generali/all/2024/Generali-Real-Estate-s-City-Forward-a-geospatial-tool-for-precise-and-reliable-market-predictions) y [Precisely](https://www.precisely.com/resource-center/customer-story/generali-real-estate-uncovers-additional-value-across-the-industry/)|City Forward combina imágenes, SIG, movilidad y puntos de interés. Separar accesibilidad a empleos, cambios físicos y aperturas comerciales.|El desempeño comercial publicado carece del detalle necesario para trasladarlo al error de precio en Bolivia.|
|[UBS](https://www.ubs.com/sg/en/assetmanagement/insights/asset-class-perspectives/real-estate/articles/ai-edge.html)|Cruza fundamentos, series operativas y datos alternativos para estudiar sectores y mercados. Separar selección de mercado y valoración de unidad.|Seleccionar una ciudad no determina qué piso comprar.|
|[Invitation Homes, 10-K 2025](https://www.sec.gov/Archives/edgar/data/1687229/000168722926000016/invh-20251231.htm)|El equipo de compras incorpora experiencia de mantenimiento, reforma y gestión. Empiezan a promover unidades entre 30 y 45 días antes de su desocupación prevista.|La anticipación óptima local requiere medir días vacíos y concesiones.|
|[Roofstock](https://www.roofstock.com/institutional/acquisitions) y [gestión](https://www.roofstock.com/institutional/asset-management)|Integra comparables, condiciones de compra, presupuesto, operación y evaluación de mantener o vender.|Una cartera de casas de EE. UU. no calibra las expensas de una torre.|
|[QuintoAndar](https://www.quintoandar.com.br/newsroom/metodologia-do-indice-de-aluguel-quintoandar-imovelweb/) y [Assetplan](https://www.assetplan.cl/ventas)|En Brasil el índice combina anuncios y contratos por zona y dormitorios. El ejemplo chileno calcula rendimiento bruto con arriendo vigente y explicita exclusiones.|La renta bruta no mide el efectivo recibido por el dueño.|
|[Colliers Utah y Esri](https://www.esri.com/en-us/lg/industry/real-estate/stories/colliers-utah-case-study)|Mapean proyectos futuros, con sus etapas. Probar unidades de una misma tipología por fecha esperada de entrega.|Un permiso no equivale a un departamento construido o disponible.|
|[JLL](https://www.jll.com/en-us/services/value-risk/valuations) y [ARGUS Enterprise](https://www.altusgroup.com/solutions/argus-enterprise/)|La primera describe selección asistida de comparables. El segundo modela contratos y supuestos de salida. Registrar evidencia y supuestos por separado.|La capacidad de un proveedor no demuestra que lo use una gestora concreta.|
|[BREIT ante la SEC](https://www.sec.gov/Archives/edgar/data/1662972/000162828026023637/blackstonerealestateposam.htm)|En febrero de 2026 divulgó por sector descuento, capitalización de salida y sensibilidad. Para vivienda en renta, elevar la tasa de salida 0,25 puntos bajaba 2,7% su valoración hipotética.|Ni esas tasas ni esa sensibilidad son parámetros de Santa Cruz.|

## Datos e implementación mínima

Mantener las capturas y derivadas de [Atlas](https://github.com/nicolas-miranda-b/atlas-del-suelo/blob/main/docs/metodo.md). Conservar el umbral de publicación y la lista blanca. El mínimo para publicar un agregado no acredita precisión. No modificar la extracción ni el contrato web hasta validar el experimento.

|Entidad propuesta|Campos y consistencia|Control requerido|
|---|---|---|
|Observación de oferta|ID de versión, fecha de observación, fecha de disponibilidad, operación, moneda original, superficie útil o vendible, m² de parqueo, muebles y expensas.|Solo comparar unidades equivalentes. Datos faltantes distintos de cero. Aislar capturas incompletas.|
|Unidad y edificio|Identificadores separados de los anuncios, vínculo probable y motivo, historial de cambios, confianza espacial.|Revisar pares dudosos con muestra etiquetada y medir falsas fusiones y duplicados. Varias unidades idénticas de una torre pueden ser reales.|
|Evento verificado|Renta firmada y efectiva, concesiones, fecha de disponibilidad, entrada y salida, mes de cobro, gasto del dueño y fuente autorizada.|Registro privado separado. El retiro de un anuncio no confirma operación. Un anuncio activo al corte aporta observación parcial de duración.|
|Oferta futura|ID de proyecto, tipología, unidades, hito, fecha prevista y real, fuente, fecha de actualización, confianza.|Distinguir anunciado, aprobado, iniciado, entregado y ofrecido en alquiler. No acumular etapas del mismo proyecto.|
|Corte de análisis|Fecha de decisión, versión de reglas, datos disponibles entonces, motivo de exclusión de comparables, moneda y tipo de cambio aplicado.|Reconstruir la ficha sin información posterior. No exportar ubicaciones precisas ni originales comerciales.|

**Flujo de trabajo.** Parquet para las instantáneas → DuckDB para filtros y agregados → Python para caja y evaluación → ficha privada y exportación agregada a revisión. Vincular [Censo H3](https://github.com/nicolas-miranda-b/censo-h3-bolivia) con los [corredores](https://github.com/nicolas-miranda-b/atlas-del-suelo/blob/c8b055482f120b65cb9457f02c8b76ddd86f809c/config/corredores.geojson) por centro de celda H3 de resolución 8. No unir ID de resolución 9 y 8 como si fueran iguales. Probar tiempos de red con [Geomodelo Retail](https://github.com/nicolas-miranda-b/geomodelo-retail). Empezar con inspección en QGIS. Evaluar PostGIS cuando se necesiten escrituras concurrentes o consultas que no respondan al volumen real.

La primera etapa propone **cero licencias incrementales** y cómputo local. Esto excluye trabajo humano, almacenamiento, operaciones y derechos sobre datos. Medir por ficha los minutos de revisión, fracción de contratos confirmados, costo de datos permitido y tiempo de cómputo. No contratar fuentes sin cobertura, licencia comercial, cotización y valor incremental medido.

## Cómo saber si aporta una tecnología

1. Fijar la tarea. Para una unidad vacía, pronosticar renta efectiva firmada en la siguiente colocación. Para una compra, estimar precio total de cierre. Para valorización, medir cambio a 12 y 24 meses de un segmento comparable. Mantener tres objetivos separados. Sin cierres, reportar solo comportamiento de oferta.
2. Base simple. Misma zona, operación, estado, tipología y parqueo. Priorizar edificio y fecha próximos. Usar mediana y dispersión del conjunto, enseñar qué se descartó. Si se amplía la ventana, declarar el cambio. Nunca confundir dispersión de anuncios con intervalo de predicción.
3. Probar regresión hedónica del logaritmo del precio total con superficie, antigüedad, piso, dormitorios, estado, parqueo, edificio, fecha y localización. Ajustar por retransmisión a niveles si se estima media. Probar árboles de gradiente con suficientes observaciones. [Guía del FMI](https://www.imf.org/-/media/files/data/guides/rppi/rppi-guide.pdf), [ventas repetidas FHFA](https://www.fhfa.gov/faqs/hpi) y [pronóstico de Zillow](https://www.zillow.com/research/open-market-forecasting-methodology/).
4. Reservar meses más recientes y edificios completos fuera del ajuste. Para predecir 12 meses adelante, usar etiquetas cuyo horizonte terminó antes de cada fecha de entrenamiento. Añadir grupos de variables de uno en uno. Medir error absoluto mediano en moneda, sesgo por zona, cobertura y ancho del intervalo del 80%, y decisiones de compra que cambian. [Validación por grupos y tiempo](https://scikit-learn.org/stable/modules/cross_validation.html).
5. Aceptar complejidad solo si mejora frente a la base en cortes posteriores y edificios inéditos. La propuesta a discutir antes del ensayo es exigir al menos 10% de reducción relativa del error mediano en dos cortes consecutivos, sin sesgo material nuevo ni peor cobertura. Reportar incertidumbre por edificio. Si la muestra no permite resolver, mantener revisión manual.

### Prueba satelital acotada

Usar [MapBiomas Bolivia](https://bolivia.mapbiomas.org/iniciativas-y-productos/cobertura-y-uso-del-suelo/cobertura/) para contexto histórico, [Sentinel-2](https://www.esa.int/missions/about-us/directorates/earth-observation-programmes/copernicus/sentinel-2) y [Dynamic World](https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_DYNAMICWORLD_V1) para revisar cambios. Comparar la misma estación, enmascarar nubes y exigir persistencia. Revisar polígonos de suelo desnudo, vías y crecimiento construido en fechas distintas. Muestrear también lugares sin alerta para medir omisiones. Antes de pagar por [detección de cambios](https://docs.planet.com/data/analytic-feeds/road-building-change-detection/), medir precisión y exhaustividad contra visitas o hitos documentados y adelanto en días frente a las fuentes actuales. Luego comprobar aporte a la predicción de renta o entregas. Una imagen no prueba pisos, autorización, ocupación, propietario, demanda ni apreciación.

Contrastar [permisos del INE](https://anda.ine.gob.bo/index.php/catalog/215) y [obras de Cadecocruz](https://cadecocruz.org.bo/index.php?nw=13297&op=51) por periodo y cobertura. Los permisos pueden incluir regularización. Para desarrollo, añadir [norma municipal](https://www.gmsantacruz.gob.bo/pdf/Codigo_de_Urbanismo_y_Obras_TOMO_II.pdf), [valor residual](https://github.com/nicolas-miranda-b/factibilidad-inmobiliaria) y [riesgo de atraso](https://github.com/nicolas-miranda-b/control-obra) solo cuando la decisión dependa del terreno o de la entrega futura. Validar la regla aplicable al predio, sus condicionantes y vigencia antes de modelar m² vendibles.

## Prueba financiera reproducible

USD nominales, años vencidos, compra al contado, antes de impuesto a rentas y ganancias. Los costos fijos incluyen cargos del dueño. Supuestos enteramente simulados. Aplicar el mismo rendimiento mínimo de 8,5%, costo de compra de 3,5%, venta de 4%, capitalización de salida de 6,2% y crecimiento de gastos y reposiciones de 3% a ambos.

|Entrada o resultado|A|B|
|---|---:|---:|
|Precio de compra|98.000|110.000|
|Alquiler mensual potencial|720|740|
|Adecuación inicial|5.000|1.500|
|Vacancia e incobrables|14%|5%|
|Administración sobre cobros|8%|6%|
|Fijos y reposiciones, año 1|1.550 y 520|850 y 350|
|Aumento anual de renta|2%|2,5%|
|Desembolso inicial|106.430|115.350|
|Renta bruta / precio|8,82%|8,07%|
|Ingreso operativo neto del año 1|5.285,97|7.079,84|
|Caja anual después de reposiciones|4.765,97|6.729,84|
|Caja del año 1 / desembolso|4,48%|5,83%|
|VAN|−27.886,20|−5.387,38|
|TIR anual|1,44%|7,35%|
|Precio máximo con salida al 6,2%|71.056,82|104.794,80|
|Precio máximo con salida al 7,2%|63.110,42|93.758,73|

~~~text
NOI(t) = 12 × renta(t) × (1 − vacancia) × (1 − administración) − fijos(t)
caja(t) = NOI(t) − reposiciones(t)
venta_neta(5) = NOI(6) × (1 − gasto_venta) / tasa_salida
VP = suma de caja(t) / (1 + descuento)^t, t = 1..5, más venta_neta(5) / (1 + descuento)^5
VAN = VP − precio × (1 + gasto_compra) − adecuación
precio_máximo = (VP − adecuación) / (1 + gasto_compra)
~~~

La TIR anula el VAN. Sumar la venta una sola vez. El año 6 solo valora la salida. El límite es un precio de inversión condicionado, que se debe contrastar con ventas independientes. En el ejemplo A gana en bruto y B en caja, pero ninguno alcanza el objetivo al precio evaluado. [Marco de valoración de RICS](https://www.rics.org/profession-standards/rics-standards-and-guidance/sector-standards/valuation-standards/discounted-cash-flow-valuation).

**Controles para implementación.** Reponer el precio máximo sin redondear debe producir VAN cero. Probar vacancia cero, dato faltante, tasa de salida nula, NOI terminal negativo, costo de venta duplicado y duplicados entre portales. Tolerancia de USD 0,01 en importes y 0,01 puntos porcentuales en tasas frente a la tabla. Si falta un insumo crítico, detener el cálculo afectado. Una TIR ambigua requiere revisar el perfil de flujos.

## Orden de trabajo propuesto

|Orden|Entregable|Criterio para pasar|
|---|---|---|
|1. Evidencia|Diccionario, permisos de uso y conjunto sintético con casos límite.|Se puede reconstruir cualquier cifra y distinguir falta de evidencia de valor cero.|
|2. Comparación|Dos fichas y una hoja de contraste con revisión de un segundo analista.|Reproduce los cálculos y explica por qué rechazar ambas compras es posible.|
|3. Seguimiento|Registro separado de predicción, decisión, resultado, fecha y desviación.|El equipo mide sesgo y causas sin seleccionar solo los casos exitosos.|
|4. Experimentos|Red vial, oferta futura, sensores y aprendizaje automático, por separado.|Publicar costo incremental, cobertura y error frente al método sencillo. Mantener solo mejoras defendibles.|

### Preguntas para la segunda investigación

- ¿Qué fuente local permite verificar rentas firmadas, concesiones, cierres y tiempos con derechos de uso claros?
- ¿Qué cambia más el precio máximo, el rango plausiblemente observado de expensas, la vacancia, la tasa de salida o los retrasos de competidores?
- ¿Cuál es el primer caso donde tiempos de viaje o satélite cambian una decisión y luego se comprueba que la mejoran?
- ¿Qué campos existentes se pueden reutilizar sin migrar el esquema público, qué queda en privado y cuánto cuesta mantener el sistema?

Registrar las diferencias en el issue con fuente, prueba, costo y resolución propuesta. La selección final sigue abierta hasta contrastar ambas investigaciones.

## Anexo de tecnología para la revisión conjunta

### Experimento geoespacial y presupuesto

- [DuckDB y Parquet](https://duckdb.org/docs/stable/data/parquet/overview) permiten leer las columnas pertinentes y aplicar filtros al escaneo. Empezar con cortes por fecha y operación. Guardar el identificador del corte, versión de reglas y resultado para cada predicción.
- Al combinar resoluciones, [H3 advierte que la contención geométrica entre padre e hijos es aproximada](https://h3geo.org/docs/library/containment/). Comparar asignación por centro, intersección con el corredor y bandas de borde. Las geometrías de revisión quedan fuera de la exportación pública.
- Usar [QGIS](https://www.qgis.org/project/overview/) para la revisión local. Cotizar [PostGIS](https://postgis.net/docs/en/postgis_introduction.html) cuando consultas espaciales concurrentes y permisos de varios editores lo justifiquen. Medir tiempo de respuesta, costo de operación y respaldo antes de migrar.
- Separar derecho de uso de datos, procesamiento y publicación derivada. Verificar las [condiciones de Copernicus](https://dataspace.copernicus.eu/terms-and-conditions). [Google Earth Engine](https://developers.google.com/earth-engine/guides/access) exige proyecto comercial para uso comercial. Evitar presupuestar ese cómputo como gratuito en una actividad de pago.
- Como alternativa, el piloto puede procesar localmente extractos autorizados de dos áreas pequeñas y revisar las alertas en QGIS. Comparar el costo por hallazgo confirmado de **cada** fuente, incluyendo tiempo del analista. Si no hay hallazgos confirmados, reportar el gasto y cero confirmaciones, sin dividir por cero.

### Especificación verificable de la prueba

Una fila por unidad, fecha de corte y modelo. Campos mínimos propuestos para una tabla **privada** de evaluación. Nunca exponer las claves de enlace originales o datos personales.

~~~text
unidad_anonima | edificio_anonimo | fecha_corte | horizonte | fecha_disponible
objetivo | moneda | tipo_de_superficie | calidad_de_dato | fuente_autorizada
modelo | version_datos | p10 | p50 | p90 | fecha_resultado | valor_confirmado
estado_del_resultado | costo_por_caso | minutos_revision | motivo_abstencion
~~~

Contrastar en los mismos casos observables. Mostrar por separado cobertura, abstenciones y pérdidas de seguimiento. Como control, repetir el cálculo excluyendo cada torre dominante y separar pronósticos con y sin el precio pedido. Registrar si la nueva información cambia el precio máximo, el orden entre A y B o la decisión de esperar. La precisión del detector de obras y el error del alquiler son dos evaluaciones distintas.

### Sistemas de gestión que solo conviene evaluar a otra escala

[ROCO según Yardi](https://www.yardi.com/apac/client-story/roco-management-llc-on-yardi-investment-manager/) combina Voyager, Investment Accounting e Investment Manager. [Foxfield según Juniper Square](https://www.junipersquare.com/customers/foxfield) vincula relaciones con inversores, documentos, firmas e informes. Son casos comunicados por proveedores. El piloto solo necesita un registro privado de decisiones, documentación de soporte y conciliación del presupuesto con lo realizado. La contabilidad de participaciones y los portales para inversores no forman parte del piloto.
