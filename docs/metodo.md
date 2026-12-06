# Método

Cómo se captura la oferta publicada, qué se guarda y cuándo una corrida cuenta como completa.
Cada sección dice en qué módulo está.

## 1. La fuente: el listado de Century 21 Bolivia (`c21.py`)

Lo comprobado el 2026-12-03 con pedidos espaciados (2,5 s) y sin desafío de Cloudflare:

| Hecho | Cómo se vio |
|---|---|
| `robots.txt` permite `/v/resultados/` y `/propiedad/` para cualquier agente; prohíbe fichas técnicas, PDF y rutas de administración | Leído entero. Tiene **dos** grupos `User-agent: *` (ver §2) y declara `Content-Signal: search=yes, ai-train=no, use=reference` |
| El listado sale como JSON agregando `?json=true` a la ruta de resultados | Página 1 de venta |
| 100 avisos por página; `totalHits` como texto con punto de miles (`"5.255"`), `totalHitsRelation: "eq"` | Página 1 |
| Orden por fecha de alta: segmento `ordenado-por_fecha-de-alta_ascendente` (y `_descendiente`, así escrito) | El filtro `ordenado-por` de la respuesta lo lista; la página 1 vino ordenada |
| **Tope de 15 páginas por consulta** (1.500 avisos). La página 16 (y la 50 y la 53) responden 404 con «Parámetro pagina incorrecto» | Páginas 15 (200), 16 (404), 50 (404), 53 (404) de venta |
| El filtro `pagina` de la respuesta lista las páginas válidas (1–15 si la consulta pasa del tope; 1–12 con 1.126 avisos) | Páginas 1 y 15 de venta; página 1 de departamentos en venta en Santa Cruz |
| Filtros por tipo y departamento como segmentos: `/tipo_departamento/operacion_venta/en-pais_bolivia/en-estado_santa-cruz/...` | Esa consulta devolvió 1.126 avisos, todos departamentos en venta en Santa Cruz |
| Volumen: venta 5.255 a las 11 h y 5.254 a las 12 h (Santa Cruz 3.926); renta 1.042 | `totalHits` y la agregación por departamento |
| Ningún campo fuera de la lista blanca ni de los descartes conocidos en 4 páginas (venta y renta) | Corrida real de prueba con `--max-paginas 2`: `campos_descartados` vacío |

Lo que **se supone** sin haberlo visto: que una consulta sin avisos responde 404 en la página 1
(se acepta también un 200 con la lista vacía); que el slug de cada departamento es el nombre en
minúsculas con guiones (`la-paz`, `santa-cruz`), como en los enlaces del sitio; que el orden de los
avisos con la misma fecha de alta es estable entre pedidos de una misma corrida.

## 2. `robots.txt` (`robots.py`)

Se usa un lector propio del RFC 9309: el de la biblioteca estándar se queda con el primer grupo
`User-agent: *` y no entiende `*` ni `$`. En el archivo de C21 el primer grupo permite todo y el
segundo prohíbe `/pdf/`, `/*/ft/`, etc.; con la biblioteca estándar esas prohibiciones no contarían.
Si `robots.txt` no se puede leer (red, 5xx, o algo que no es texto), no se asume permiso.

## 3. Recorrido (`c21.py`, `LectorC21`)

Por el tope de 15 páginas, una consulta con más de 1.500 avisos no se puede leer entera. Se parte:

1. **Operación** (venta, renta). La página 1 nacional da el **total declarado** de la operación.
2. Si pasa del tope, **por departamento** (los nueve).
3. Si un departamento pasa del tope, **por tipo de inmueble** (los que ofrece el filtro `tipo`).
4. Si una hoja (departamento × tipo) todavía pasa del tope, se lee hasta la página 15 en orden
   ascendente y lo que falta en orden descendente, con una página de solapamiento. Alcanza hasta
   3.000 avisos; lo que quede fuera se declara como `inalcanzables`.

Cada consulta se pagina por **fecha de alta ascendente**: un aviso nuevo cae al final y no corre
los que ya se leyeron. Un aviso que se retira durante la corrida corre los siguientes un lugar y
puede hacer que uno se pierda en el borde de una página; eso lo absorbe la tolerancia (§5).

Un aviso que no está en ningún departamento (por ejemplo, uno cargado fuera del país) no aparece en
ninguna parte: la diferencia entre lo que declara una consulta y la suma de sus partes se registra
como `brecha_particion`. El 3-dic la agregación por departamento sumaba 5.254 de 5.255.

Con el volumen del 3-dic, una corrida son unos 90 pedidos; a 3 s entre pedidos, entre 5 y 8 minutos.
Saneado y comprimido, un aviso ocupa unos 100 bytes: unos 0,6 MB por día y del orden de 250 MB por
año en el repo del crudo.

## 4. Saneado (`saneado.py`, lista en `c21.py`)

Lista blanca: pasa solo lo que está en `LISTA_BLANCA`. Lo demás se descarta. Los campos personales y
los de presentación (textos traducidos, formatos, miniaturas) se descartan a sabiendas; cualquier
otro campo descartado se cuenta en `campos_descartados` de la corrida, con su ruta
(`fotos.autor`), porque indica que el portal cambió de forma. Un campo de la lista que debía ser un
valor simple y llega como objeto se descarta y se cuenta como `campo (forma)`.

En los textos libres (`encabezado`, `calle`, `colonia`, `nombreAfiliado`) se quitan correos, enlaces
de WhatsApp y secuencias de 7 o más dígitos (con espacios, guiones o paréntesis). No se tocan los
números con punto o coma de miles (`1.250.000`). Un precio escrito sin separadores en el título se
perdería del texto; el precio del aviso sigue en su campo.

Las marcas `ocultarPrecioInternet`, `ocultarCalleInternet` y `ocultarNumeroInternet` se guardan
para respetarlas al publicar.

## 5. Cuándo una corrida está completa (`c21.operacion_completa`)

Una operación está completa si:

- se leyeron todas las páginas previstas (ningún error, ningún corte por `--max-paginas`), y
- la cantidad de **ids únicos** vistos difiere del total declarado en a lo sumo la **tolerancia**:
  `max(3, ⌈0,2 % del total⌉)` (3 avisos en renta, 11 en venta con el volumen del 3-dic).

La tolerancia cubre dos cosas que no son errores del lector: avisos que entran o salen durante los
minutos que dura la corrida y los pocos sin departamento que ninguna partición alcanza. Es chica a
propósito: una página perdida (100 avisos) siempre deja la corrida incompleta.

La corrida está completa si lo están venta y renta. Estados: `ok` (completa), `parcial` (terminó
pero no está completa), `error` (red, HTTP, cambio de forma) y `bloqueada` (desafío, 403 o
`robots.txt`).

## 6. Almacenamiento (`almacen.py`)

- `crudo/portal=c21/fecha=AAAA-MM-DD/avisos.jsonl.zst`: un aviso saneado por línea, claves
  ordenadas, zstd nivel 10. Cada línea lleva `_operacion` (la consulta que lo trajo).
- `corridas/fecha=AAAA-MM-DD/corridas.parquet`: una fila por corrida, también las fallidas: total
  declarado, avisos vistos, tolerancia, páginas previstas y leídas, pedidos HTTP, estado, si escribió
  la partición, tamaño y SHA-256 del archivo, versión del código, campos descartados y el detalle por
  operación.

La fecha es la de **Bolivia** (UTC−4 fijo; no hay horario de verano). Las escrituras son atómicas.
Volver a correr el mismo día no duplica: la partición se **reemplaza** solo si la corrida nueva es al
menos tan completa como la que la escribió (primero «completa», después cantidad de avisos).

## 7. Operación diaria (`.github/workflows/`)

| Workflow | Cuándo | Qué hace |
|---|---|---|
| `diario.yml` | 10:17 UTC (06:17 en Bolivia) | Captura C21 y empuja el crudo al repo privado `atlas-del-suelo-crudo`; después RE/MAX (§24) y lo empuja; normaliza, lee el tipo de cambio, pide las fichas pendientes (§19), empuja `versiones_privadas` y `fichas` al crudo y las capas públicas al repo `atlas-del-suelo-datos`; si `PUBLICAR_WEB` es `true`, exporta `web/atlas.json` (§21) |
| `diario.yml` | 16:17 UTC (12:17 en Bolivia) | Repesca: captura cada portal solo si `atlas estado-hoy --portal …` dice `falta` o `incompleta`; normaliza, lee el tipo de cambio y sigue con las fichas (hasta completar el tope del día) siempre |
| `mantener-vivo.yml` | día 3 de cada mes | Vuelve a habilitar los workflows programados (GitHub los apaga tras 60 días sin actividad) |
| `humo.yml` | a mano | Dos pedidos a cada portal para saber si el runner llega a C21 y a RE/MAX sin desafío |
| `ci.yml` | cada push y PR | ruff, formato, mypy estricto y pytest sin red |

Cada repo tiene su clave de despliegue SSH con escritura solo en él: `CRUDO_DEPLOY_KEY` para el crudo
y `DATOS_DEPLOY_KEY` para los datos, con la misma clave de host de GitHub fijada. El orden es: (1) se
empuja el crudo recién capturado, y si eso falla no se normaliza; (2) se normaliza; (3) un segundo
commit al crudo guarda `versiones_privadas/`; (4) se empujan las capas públicas al repo de datos. Si
falla (3), (4) no corre y la corrida siguiente rehace el día, porque un día sin capa privada cuenta
como pendiente; si falla (4), lo mismo con el día que falta en los datos. Los tres empujes usan
`.github/scripts/empujar.sh`, que agrega cada ruta que exista y reintenta el push tres veces.
Una corrida `parcial`, `error` o `bloqueada` marca el job
como fallido para que llegue el aviso, pero lo leído, la fila de la corrida y su normalización se
guardan igual. Normalizar es idempotente y recupera los días pendientes, así que corre en las dos
corridas aunque la repesca no capture. Si el BCB no responde, el paso del tipo de cambio avisa y el
job sigue.

## 8. Normalización (`normalizar.py`, `huella.py`)

`atlas normalizar --crudo <clon del crudo> --datos <clon de datos> --privado <dir> [--desde AAAA-MM-DD]`
escribe, por portal y día:

| Capa | Dónde | Una fila por | Se publica (etapa 4) |
|---|---|---|---|
| `avistamientos/portal=/fecha=/parte.parquet` | repo de datos | aviso visto ese día | Sí |
| `versiones/portal=/fecha=/parte.parquet` | repo de datos | aviso cuyo contenido cambió respecto de su versión anterior | Sí |
| `corridas/fecha=/corridas.parquet` | repo de datos | corrida (copia exacta del crudo) | Sí |
| `tipo_cambio/anio=/tc.parquet` | repo de datos | día (ver §9) | Sí |
| `versiones_privadas/portal=/fecha=/parte.parquet` | `--privado`: en el workflow, el **repo del crudo** | la misma versión, con lo que nunca se publica | **Nunca** |

**Columnas.**

- `avistamientos`: `fecha`, `portal`, `id_aviso`, `operacion`, `hash_listado`, `hash_contenido`,
  `precio`, `moneda`, `id_corrida`.
- `versiones`: `fecha`, `portal`, `id_aviso`, `hash_contenido`, `receta_hash`, `operacion`
  (venta, alquiler o anticretico), `operacion_portal`, `tipo` (casa, departamento, terreno, local,
  oficina, galpon, edificio, rural u otro), `tipo_portal`, `precio`, `moneda`, `precio_oculto`,
  `expensas`, `expensas_incluidas`, `m2_terreno`, `m2_construidos`, `dormitorios`, `banos`,
  `estacionamientos`, `departamento`, `municipio`, `zona`, `h3_9`, `calidad_geo`, `calle_oculta`,
  `estado_portal`, `exclusiva`, `id_oficina`, `fecha_alta_portal`, `fecha_modificacion_portal`,
  `n_fotos`, `url`, `id_corrida`.
- `versiones_privadas`: `fecha`, `portal`, `id_aviso`, `hash_contenido`, `lat`, `lon`, `calle`,
  `encabezado`, `precio_portal`, `nombre_oficina`. Se une con `versiones` por
  `(portal, id_aviso, fecha)`.

**Lo privado nunca entra al repo de datos.** La coordenada exacta, la calle, el título libre, el
precio que el portal oculta y el nombre de la oficina viven solo en `versiones_privadas`, que se
escribe en la carpeta `--privado`. En el workflow esa carpeta es el clon del repo del crudo, privado
para siempre, junto al crudo del que sale. El repo de datos lleva solo capas públicas desde el
primer commit, así que en la etapa 4 se puede hacer público tal cual, sin reescribir su historia.
`atlas normalizar` se niega a escribir lo privado dentro de la carpeta de datos, y las pruebas
comprueban que ningún parquet del árbol de datos tiene una columna privada. Lo público lleva la
celda H3 de resolución 9 (unos 0,1 km²) en lugar de la coordenada. La capa privada se reconstruye
entera desde el crudo con `--desde`.

**Huellas.** Las dos son los primeros 16 hex del SHA-256 de un JSON canónico del aviso saneado:
claves ordenadas, textos con los espacios colapsados y en minúsculas (`casefold`), números escritos
como texto iguales al número, floats redondeados a 7 decimales, y un campo nulo o vacío igual a uno
ausente. `hash_listado` toma el aviso entero; `hash_contenido` deja afuera lo que cambia solo:
`fechaModificacion`, `fotos` (el conteo) y `_operacion` (la consulta que lo trajo); los contadores de
visitas ni siquiera pasan la lista blanca. La receta entera está en `huella.RECETA` y su huella va en
cada versión (`receta_hash`): una versión nueva se escribe si cambia `hash_contenido` **o** la receta.
Si se cambia la receta, hay que reconstruir con `--desde` el primer día; si no, el día siguiente
aparece como si todos los avisos hubieran cambiado (fácil de ver por el `receta_hash` nuevo).

`hash_contenido` incluye el título, la calle y la coordenada: un cambio solo en eso crea una versión
cuyas columnas públicas pueden ser iguales a las de la anterior. `fecha_modificacion_portal` y
`n_fotos` quedan como estaban el día de la versión.

**Qué días se procesan.** Con `--desde`, todos los del crudo desde esa fecha (relleno). Sin `--desde`,
desde el primer día del crudo que falta en los datos, que no tiene su `versiones_privadas` en la
carpeta privada, o cuya partición la escribió otra corrida (una repesca que dejó una corrida más
completa). La última versión conocida de cada aviso sale de las versiones de los días anteriores al
primero que se procesa. Volver a correr sobre los mismos días reescribe los mismos bytes: no duplica
nada. En cada día se escriben primero las versiones privadas y públicas, y al final los
avistamientos, que marcan el día como hecho.

**Corridas: copia, no referencia.** `corridas/` se copia byte a byte del crudo (todos los días cuyo
archivo cambió, también los días sin partición de avisos, como un `bloqueada`). Así las derivadas y
el repo de datos no dependen del repo del crudo, y una repesca que agrega una fila vuelve a copiar
el archivo. Para saber si un avistamiento puede contar como ausencia se une
`avistamientos.id_corrida` con `corridas.corrida_id` → `completa`: una corrida incompleta se
normaliza igual, pero las derivadas (etapa 3) no cuentan como retirado un aviso que no apareció en
ella.

**Reglas de normalización (C21).**

| Campo | Regla |
|---|---|
| `operacion` | `venta` → venta, `renta` → alquiler. C21 no tiene la operación anticrético: esos avisos van como venta o renta y lo dicen en el título. Si el título dice «anticrético» y no habla de venta ni alquiler, la operación es `anticretico` (109 avisos el 3-dic; los «en venta o anticrético» quedan en venta) |
| `tipo` | departamento y penthouse → departamento; casa, casa en condominio y quinta → casa; oficinas → oficina; depósito y tinglado → galpon; edificio y hotel → edificio; rural, rancho, ganaderas y agrícolas → rural; cochera, colegio, proyecto y lo desconocido → otro. `tipo_portal` guarda el original |
| `precio` | Número mayor que cero. **Si el portal lo oculta** (`ocultarPrecioInternet`, 19 avisos el 3-dic, que igual traen el precio) queda nulo en lo público y el valor va a `versiones_privadas.precio_portal` |
| `moneda` | `USD` o `BOB`. No se usa `precios.vista`: C21 convierte los precios en bolivianos a dólares con 6,96 fijo, que ya no es el oficial (§9) |
| `m2_*` | En m² según `unidadDeMedida` (`ha` × 10.000). Los 3 avisos en `sqft` traen valores que solo tienen sentido en m² y se toman así. Cero es «sin dato» |
| `dormitorios` | `recamaras` tal cual. C21 carga el monoambiente como 1 dormitorio |
| `zona` | `colonia` y, si está vacía, `municipio`. En Santa Cruz `colonia` viene siempre vacía y `municipio` trae la zona («Norte», «Equipetrol», «Urubo»); en La Paz `colonia` trae la macrozona («Sur») y `municipio` el barrio o la ciudad |
| `calidad_geo` | `sin_coordenada`, `fuera_de_bolivia`, `baja_precision` (3 decimales o menos en las dos) u `ok`. Solo mira el aviso: las banderas que dependen de los demás (coordenada compartida por muchas oficinas, centroide de zona) cambian sin que el aviso cambie y son de las derivadas |
| `h3_9` | Celda H3 de resolución 9 si la coordenada sirve |

## 9. Tipo de cambio (`tipo_cambio.py`)

`atlas tipo-cambio --datos <dir> [--desde] [--hasta] [--html <archivo>]` lee la consulta «Tipo de
cambio - información por períodos» del Banco Central de Bolivia
(`https://www.bcb.gob.bo/librerias/indicadores/dolar/periodos.php`, un GET con `sdd`, `smm`, `saa`,
`edd`, `emm`, `eaa` y `qlist=1`) y guarda `tipo_cambio/anio=AAAA/tc.parquet` con `fecha`, `compra`,
`venta`, `oficial`, `bob_por_usd`, `regimen` y `fuente`. Lo comprobado el 2026-12-03:

- `robots.txt` del BCB permite esa ruta y pide `Crawl-delay: 10`. Se hace **un** pedido por corrida
  (más el `robots.txt`), con 11 s entre pedidos y el mismo User-Agent genérico de la captura.
- La página trae dos tablas. Hasta el **26-jun-2026**, compra y venta por día hábil (6,86 y 6,96).
  Desde el **27-jun-2026**, un único «Tipo de Cambio Oficial del dólar Estadounidense», todos los
  días: 9,73 ese día y 12,03 el 3-dic-2026. La página del BCB fecha el cambio el 27 de junio.
- La primera lectura cubre del 2025-12-01 al 2026-12-03: 21 días de 2025 y 277 de 2026. El primer día
  hábil de 2026 con dato es el 5 de enero; para los días sin dato se usa el último anterior.

`bob_por_usd` es el valor para pasar a dólares un precio pedido en bolivianos: el oficial único
desde el 27-jun-2026 y, antes, el de venta. Por omisión se pide desde el 1-dic del año anterior hasta
hoy, y lo ya guardado se conserva (un día que vuelve a venir se reemplaza). `--html` lee una página
ya guardada en vez de pedirla: sirve si el BCB no responde desde el runner y para las pruebas, que
usan una página sintética (`tests/bcb_falso.py`) con montos inventados.

## 10. Texto con «�» en las mediciones del 3-dic

Al medir el crudo del 3-dic aparecieron textos como «Macoror�» y «Potos�». No vienen así de C21 ni
los rompe el lector: el crudo del 3-dic es UTF-8 válido, no contiene ningún carácter de reemplazo
(U+FFFD) y dice «Macororó» y «Potosí». `httpx` decodifica el JSON desde los bytes
(`json.loads(content)`, UTF-8) y `almacen.codificar_avisos` escribe UTF-8 con `ensure_ascii=False`.
El «�» lo produce la consola: en Windows, un `python` que imprime a una tubería de Git Bash usa
cp1252, y la terminal UTF-8 muestra la «ó» (0xF3) como «�». `atlas` ya pasa su salida a UTF-8; para
scripts sueltos, `python -X utf8` (o `PYTHONUTF8=1`). El crudo del 3-dic no tiene ese defecto.

## 11. Derivadas (`derivar.py`)

`atlas derivar --datos <clon de datos> --privado <carpeta con versiones_privadas> --salida <archivo.duckdb>
[--config config/] [--publico] [--lector auto|simulado|anthropic] [--cache <dir>] [--tope-llamadas 10]`
recalcula entera una base DuckDB desde las capas normalizadas. No escribe nada en las capas: es
idempotente y determinista (mismas capas, misma caché del lector y mismo `config/` → mismas filas).
La base se escribe en un archivo temporal y reemplaza a la anterior al final. Imprime solo conteos.

| Tabla | Una fila por | Qué lleva |
|---|---|---|
| `avisos_actuales` | aviso | última versión, estado (`activo`, `ausente`, `retirado`), precio en USD y USD/m², dormitorios corregidos, lo leído del título, banderas, corredor y proyecto |
| `episodios` | tramo de presencia de un aviso | inicio, fin, días visto y si terminó en retiro |
| `historial_precios` | cambio de precio o de moneda | precio en la moneda del aviso, en USD con el tipo de cambio de ese día y la variación |
| `proyectos` | proyecto | la ficha (§14) |
| `unidades_proyecto` | aviso asignado a un proyecto | por qué se unió, estado, tipología, m² y precio |
| `oferta_corredor_mes` | corredor × mes × operación × tipo × (dormitorios o etapa) | n, participación, mediana y p10/p90 de USD/m², precio y m² medianos, fecha de corte |
| `meta` | clave | fecha de los datos, última corrida completa, versiones (esquema, código, reglas, prompt, receta), lector, tipo de cambio usado, corredores, fuente y aviso |

El esquema completo, tabla por tabla, está en `CLAUDE.md`.

**Precio en dólares.** Se convierte con `tipo_cambio.bob_por_usd` del último día publicado en o antes
del día en que se vio el precio (el último día visto, en `avisos_actuales`; el día del cambio, en
`historial_precios`). Nunca `precios.vista` (§8). `usd_m2` usa los m² construidos, o los del terreno
para terreno y rural.

**Dormitorios.** C21 carga el monoambiente como 1 dormitorio. Si el título dice monoambiente, manda el
título (`dormitorios = 0`, categoría `mono`); después el portal; si el portal no tiene dato, la regla
y, al final, el modelo. `dormitorios_por` dice de dónde salió.

**Coordenada útil.** Una coordenada con `calidad_geo = ok` deja de ser útil si en el mismo punto (a 5
decimales) publican **3 o más oficinas** (`compartida_por_oficinas`: un centroide, no un edificio) o
avisos de **2 o más zonas** del portal (`varias_zonas`). El 3-dic, entre los departamentos en venta,
eran 69 en Equipetrol y 51 en Zona Norte. Esos avisos cuentan en las cifras de su corredor (por la
etiqueta del portal) pero no se agrupan en proyectos ni se dibujan como punto.

**Banderas** (solo venta, solo para no mezclar errores en las medianas):

- `bandera_terreno_usd_m2`: un terreno con precio total menor a USD 5.000 casi siempre publica el
  precio por m².
- `bandera_moneda_dudosa`: el USD/m² cae fuera de 250–6.000 en la moneda declarada y dentro si se lee
  en la otra (un precio en dólares rotulado en bolivianos, o al revés).
- `bandera_usd_m2_fuera_de_rango`: fuera de 250–6.000 sin esa explicación.
- `bandera_salto_absurdo`: el aviso tuvo un cambio de precio en la misma moneda por más de ×5 o menos
  de ×0,2 (ver abajo).
- `apto_agregados`: tiene USD/m² y ninguna bandera. Solo esos entran en medianas y percentiles. Tras un
  salto absurdo, el aviso sigue apto solo si el rango 250–6.000 confirma su precio actual (venta de algo
  construido); si el rango no aplica (terreno, alquiler), queda fuera: no hay cómo saber cuál de los dos
  precios es el bueno.

**Salto absurdo.** Del 3 al 4-dic hubo 3 cambios de precio en la misma moneda con una mediana de
+97.000 % (un precio ×1.000 y su corrección): son errores de tipeo, no rebajas ni alzas. En
`historial_precios`, un cambio con razón mayor que 5 o menor que 0,2 (`RAZON_SALTO_ABSURDO`) es el
evento `salto_absurdo`, nunca `baja` ni `sube`; no cuenta en los cambios de precio que se publican (§20).
`historial_precios.precio_plausible` dice si el USD/m² de cada versión cae en 250–6.000 (nulo si no es
venta de algo construido), y en la oferta por mes una observación con USD/m² fuera de ese rango no
entra aunque el aviso ya se haya corregido.

Los umbrales salen de la distribución del 3-dic (constantes al principio de `derivar.py`).

**Oferta por corredor y mes.** Para cada aviso y mes se toma el precio del último día en que se vio
ese mes; los atributos (tipo, dormitorios, etapa, corredor) son los de la versión actual. Cada fila es
un segmento: dormitorios con todas las etapas, o etapa con todos los dormitorios, y el total
(`todos`/`todas`). `participacion` es la parte del segmento sobre el total del corredor, mes,
operación y tipo. **Con n < 5 avisos aptos las cifras quedan nulas y `oculto = true`**.

## 12. Retiro

Un aviso está `activo` si apareció en la última corrida completa; `ausente` si no apareció pero
todavía no pasaron 3 corridas completas sin verlo; `retirado` cuando pasan **3 corridas completas
seguidas** sin verlo (`fecha_retiro` es la tercera). Una corrida incompleta, o un día sin corrida, no
cuenta ni a favor ni en contra: si el aviso no apareció en ella, sigue igual. Si un aviso retirado
vuelve a aparecer, abre otro episodio y vuelve a `activo`. Con un solo día de datos (3-dic) todos los
avisos están activos.

## 13. Lectura de los títulos y de las fichas (`encabezados.py`, `lector.py`)

Se lee el **título** (`encabezado`, en `versiones_privadas`) de todos los avisos y, desde la etapa 4, la
**descripción de la ficha** de los que la tienen (§19). Primero reglas sobre el título, después reglas
sobre la descripción y, solo para lo que las reglas no resuelven, un modelo de lenguaje. Cada dato dice
de dónde salió (`etapa_por`, `entrega_por`, `nombre_por`, `pisos_por`: `regla` = título, `ficha`,
`modelo`), y el título manda sobre la ficha.

**Reglas** (`VERSION_REGLAS`): dormitorios («2 dorm.», «3D», «dos suites», «monoambiente» → 0; «de 1 y
2 dormitorios» no se adivina: `varias_tipologias`), etapa (preventa, en obra, a estrenar o entrega
inmediata, usado; por prioridad), nombre (después de «edificio», «condominio», «torre»…, entre comillas,
antes de una marca como «Tower» o «Residence», o un tramo del título separado por guiones o barras
con palabras propias), entrega (mes y año después de «entrega») y pisos del edificio («edificio de 18
pisos», de 4 a 60; «casa de 2 plantas» habla de la unidad). Un nombre que es un lugar del portal (zona,
municipio, departamento) no cuenta como nombre de edificio.

**Reglas sobre la descripción** (`leer_descripcion`): etapa, entrega, pisos y nombre, no dormitorios (una
descripción suele hablar de varias unidades). El nombre se busca línea por línea, solo con las formas
fuertes (palabra de edificio, comillas, marca) y con mayúscula inicial en cada palabra: en un texto
largo, «el proyecto que combina diseño» no es un nombre. Los niveles construidos que trae la ficha
mandan sobre los pisos leídos en su texto. El 3-dic, de 314
departamentos en venta rotulados Equipetrol, la regla coincidió con el portal en 96 de 100 donde los
dos tenían dormitorios; en Norte, 187 de 190.

**Qué va al modelo.** Los candidatos a proyecto (venta de departamento o casa en condominio) cuyo
nombre o dormitorios no resolvieron las reglas (del título ni de la descripción). Si hay ficha, va el
título con la descripción recortada a 1.500 caracteres («Título: …», «Descripción: …»), con la misma caché
(otra clave, porque el texto cambia) y el mismo tope. Cuando la regla leyó algo, eso queda: el
modelo solo completa lo que falta. Se ordenan por prioridad (primero lo que cae en un corredor,
después lo activo) y se cortan con un **tope de llamadas por corrida** (`--tope-llamadas`, 10 por
omisión, de a 20 títulos). Lo que queda afuera sale con `lectura_pendiente = true` y se lee en la
corrida siguiente.

**El puerto `LectorLLM`.** Dos implementaciones:

- `LectorSimulado` (por omisión y en las pruebas): determinista, no inventa nada (devuelve lecturas
  vacías) y no sale a la red.
- `LectorAnthropic`: Claude Haiku 5.5 (`claude-haiku-5-5`) con salida estructurada (Pydantic). Se usa
  solo si existe `ANTHROPIC_API_KEY` y está instalado el extra `llm`; si no, el simulado.

Cuidados: antes de enviar se borran teléfonos y correos del título (`sin_contactos`); los títulos van
como datos delimitados (`<aviso indice="N">…</aviso>`, escapados) y el prompt dice que nunca son
instrucciones; el esquema de salida no tiene ningún campo de precio ni de m²: **el modelo no fija
precios ni inventa cifras**; ante la duda, nulo. Cada lectura se guarda en una caché en disco (`--cache`,
por omisión `cache-lector/` junto a la base) por hash del título y versión del prompt
(`VERSION_PROMPT`): un título ya leído no se vuelve a pagar. `extraido_por` dice si lo leído salió de
la `regla`, del `modelo` o del `simulado`.

El 3-dic: 1.839 títulos candidatos en el país; las reglas resolvieron 575 y quedan 1.264 para el
modelo (996 títulos distintos). En Equipetrol (350 departamentos en venta dentro del polígono), la regla
leyó el nombre de 137 y todo lo necesario de 123; 227 van al modelo. En Zona Norte (510), 191 y 167;
343 al modelo. La regla de entrega casi no sirve todavía: solo 19 títulos dicen «entrega».

## 14. Proyectos (`proyectos.py`, `config/proyectos.yaml`)

Un proyecto es un edificio o condominio armado con los avisos que lo publican.

**Candidatos.** Venta de departamento o de casa en condominio con coordenada útil (§11). Dos
candidatos se comparan si están a ≤ 40 m o en la misma celda H3 de resolución 11; con exactamente el
mismo nombre normalizado, hasta 150 m (el 3-dic las oficinas ubicaban el mismo edificio con 40 a
150 m de diferencia y un edificio quedaba partido en cuatro).

**Confirmación.** Se unen si tienen el mismo nombre normalizado (sin acentos, minúsculas, sin
«edificio», «torre», «condominio»…), o si a uno le falta el nombre y los publica la misma oficina, a
≤ 40 m, con USD/m² compatibles (a lo sumo 30 % de diferencia; sin precio, la misma coordenada exacta).
Dos nombres distintos nunca se unen, ni por transitividad.

**Lo que no se fuerza.** Un grupo sin nombre queda **sin asignar** (`sin_nombre`), aunque sean varios
avisos juntos de una oficina. Una coordenada sospechosa queda sin asignar
(`coordenada_sospechosa`). El mismo nombre en grupos que no llegaron a unirse no se une: si quedan a
menos de 2 km se marcan `nombre_repetido_lejos` para revisarlos (más lejos, es otro edificio que se
llama igual).

**Registro curado** (`config/proyectos.yaml`, validado con Pydantic). Manda sobre lo automático: alias
(otros nombres del mismo proyecto), `avisos_unir` y `avisos_separar` (`portal:id`), etapa, entrega,
pisos y unidades totales, cada dato con su `fuente` (URL) y `fecha`. Hoy está vacío, con un ejemplo
comentado: no se cargan datos de proyectos reales sin una fuente.

**Ficha** (`proyectos`): nombre, corredor, etapa y entrega con su fuente (`encabezado` o `registro`),
tipologías («mono: 7 · 1: 5 · 2: 2»), rango de m², USD/m² mediana, mínima y máxima (avisos aptos),
rango de precio, unidades anunciadas, disponibles (vistas en la última corrida completa) y activas,
primera y última vez, oficinas, celda H3 y un enlace a un aviso de ejemplo.

**Límite.** *Unidades anunciadas no es inventario.* Un proyecto con 20 avisos puede tener 200
departamentos (o vender 20 de los 20). Varias oficinas pueden publicar la misma unidad, y un aviso
puede ser un modelo con varias unidades.

El 3-dic: 387 proyectos en el país; 74 en Equipetrol y 139 en Zona Norte (24 y 30 con al menos dos
avisos). De los departamentos en venta de los dos corredores (860), 298 quedaron en un proyecto, 442
sin asignar por falta de nombre y 120 por coordenada sospechosa.

## 15. Corredores (`corredores.py`, `config/corredores.geojson`)

Un aviso va al corredor cuyo polígono contiene su coordenada (`corredor_por = poligono`). Si la
coordenada no sirve, se usa la etiqueta de zona del portal (`corredor_por = etiqueta`). Una coordenada
buena fuera de todo polígono no tiene corredor: los polígonos mandan.

Los polígonos de esta etapa son **borradores** (`estado: borrador`) y los genera `atlas
corredores-borrador --duckdb <base local>`: cada celda H3 de resolución 8 (unos 0,7 km²) va a la zona
del portal con más avisos de coordenada útil en ella (entre todas las zonas del departamento); se
toman las celdas de la zona con al menos 2 avisos, se rellenan los huecos rodeados, se quedan los
grupos que pesan al menos 10 % y se toma el contorno exterior. Los vértices son vértices de hexágonos
redondeados a 4 decimales: ninguno es la coordenada de un aviso. No hace falta una biblioteca de
geometría (no se agregó `shapely`): la unión es de celdas y el punto en polígono es par-impar.
Corredores: Equipetrol, Zona Norte y Urubó como control. Los tiene que revisar una persona; el
explorador los dibuja. Desde el 5-dic-2026 hay cuatro más, en tres ciudades (§26).

## 16. Local y público

La base local lleva columnas privadas para el explorador y nunca se publica ni se commitea
(`.gitignore` excluye `*.duckdb` y `cache-lector/`). `atlas derivar` se niega a escribir la base local
dentro de la carpeta de datos. Con `--publico` escribe las mismas tablas **sin**:

| Tabla | Columnas que se cortan |
|---|---|
| `avisos_actuales` | `lat`, `lon`, `calle`, `encabezado`, `precio_portal`, `nombre_oficina`, `nombre_extraido`, `nombre_norm` |
| `proyectos` | `lat`, `lon`, `nombres_oficinas` |

La ubicación pública es la celda H3 de resolución 9 (`h3_9`). El nombre del proyecto sí va (es lo
que el título anuncia); el título entero no. Una prueba comprueba que la base pública no tiene esas
columnas ni sus valores. Qué se publica y cómo es la etapa 4.

## 17. Explorador local (`app/`, `explorador.py`)

`streamlit run app/Inicio.py -- --duckdb <ruta>` (o la variable `ATLAS_DUCKDB`) abre la base **solo
para leer**, con la local o con la pública. Tres páginas: Mapa (avisos, con la base local, o hexágonos
H3 con n y mediana de USD/m²), Proyectos (tabla, mapa por etapa y ficha con el enlace a cada aviso) y
Corredores (dos corredores en el mismo segmento y rango de m²). Todas dicen «Precio pedido, no de
cierre», la fuente y la fecha, y avisan si los datos tienen más de 48 h. Las cifras con n < 5 se
ocultan, como en `oferta_corredor_mes`.

## 18. Lo que no hace todavía

Publicar (la variable `PUBLICAR_WEB` no existe todavía y el repo de datos es privado), la página del
sitio con la ficha imprimible y una lista de exclusión para los retiros (hoy se hacen a mano, ver
`FUENTES.md`). Las fichas de RE/MAX (§24.6). Lote y normativa: un piloto con dos fajas (§22).

## 19. Fichas (`fichas.py`, `atlas fichas`)

El listado no trae descripción. Para leer etapa, entrega y nombre en los avisos cuyo título no los dice
se pide la **ficha** de cada aviso, con un tope por día.

**Lo comprobado el 2026-12-04** con 5 pedidos (2 al `robots.txt` y 3 a fichas), espaciados 2,5 s y sin
desafío de Cloudflare:

| Hecho | Cómo se vio |
|---|---|
| La ficha que ve una persona (`/propiedad/{id}_{slug}`) arma sus datos con JavaScript, pero la misma ruta con `?json=true` responde `application/json` con los datos, como el listado | Ficha de un departamento en venta |
| `robots.txt` permite `/propiedad/` (también con la consulta) | Leído con el lector propio (§2) |
| El aviso se busca por el número: el slug no importa | Un id viejo con un slug inventado devolvió su ficha (`status: cancelada`, `enInternet: false`) |
| `entity` trae `descripcion` (unos 500 caracteres, con saltos de línea, a veces con la calle y el precio), `edad` (año de construcción), `pisoEnQueSeEncuentra`, `nivelesConstruidos`, `numeroElevadores`, `idDesarrollo` (vacío en lo visto), `status` y `amenities` (amenidades marcadas) | Dos fichas, una en preventa con la entrega anunciada (mes y año) en la descripción |
| La respuesta trae **muchos datos personales** del asesor y de la oficina (nombre, teléfonos, correos, WhatsApp, foto, dirección) y una clave de reCAPTCHA del formulario de contacto | Las mismas fichas |

Lo que **se supone**: que la ficha de un aviso retirado responde igual que la de uno cancelado (o 404,
que se cuenta como «ya no está»), y que `nivelesConstruidos` son los pisos del edificio.

**Qué se guarda.** Lista blanca (`CAMPOS_ENTIDAD`, `AMENIDADES`): id, fecha, estado del aviso en el
portal, la descripción sin teléfonos, correos ni enlaces (una línea por renglón, hasta 4.000
caracteres), año de construcción, piso, niveles del edificio, ascensores, estacionamientos, id de
desarrollo y amenidades. Nada del asesor ni de la oficina, ni fotos ni planos. Va a la **capa
privada**, en el repo del crudo: `fichas/portal=c21/fecha=AAAA-MM-DD/fichas.jsonl.zst`. `atlas fichas`
se niega a escribirla dentro de la carpeta de datos.

**Qué fichas se piden.** Avisos de venta de departamento o casa en condominio, vistos en el último día
capturado, dentro de un corredor (con la misma regla de coordenada útil que las derivadas, §11 y §15) y
**nuevos o con cambio de contenido** (sin ficha, o con una versión posterior a su última ficha).
Prioridad: primero los que nunca tuvieron ficha, después los de título sin nombre o sin etapa, los
cambios más recientes y por id. **Tope diario** (`--tope`, 150): cuenta las fichas ya guardadas ese día,
así que la repesca no pide de más. Al menos 3 s entre pedidos (`--pausa` no acepta menos). Un desafío,
un 403 o un `robots.txt` que prohíbe detienen la corrida (estado `bloqueada`); tres errores seguidos la
detienen (`error`). Lo leído hasta ahí se guarda siempre. Solo se imprimen conteos.

**Relleno del 4-dic** (local, con el tope por omisión): 1.160 pendientes antes de corregir la regla del
corredor; 150 pedidas en unos 8 minutos, 149 guardadas, una que ya no estaba. Quedan 992 (Zona Norte
576, Equipetrol 322, Urubó 94): con 150 por día, **unos 7 días más** para cubrir los tres corredores,
más los pocos avisos nuevos o cambiados de cada día. En los 149 avisos con ficha, comparado con leer
solo el título:

| | Solo título | Título y ficha |
|---|---|---|
| Etapa | 18 | 33 |
| Entrega anunciada (mes/año) | 0 | 19 |
| Nombre del edificio | 34 | 77 |
| En un proyecto | 34 | 66 |
| Pisos del edificio | 0 | 47 |

Lo que la ficha no resuelve sigue en el modelo de lenguaje, que hoy es el simulado (sin clave).

## 20. Exportación para el sitio (`web.py`, `atlas exportar-web`)

`atlas exportar-web --duckdb <base> --salida <atlas.json> [--config config/] [--anterior <atlas.json>]`
escribe el JSON que lee la página `/proyectos/atlas/` del sitio. El contrato (versión 1) es el modelo
Pydantic `AtlasWeb`; el JSON se valida antes de escribirse y el mismo esquema está en
`docs/atlas-web.schema.json` (`--esquema <ruta>` lo regenera; una prueba comprueba que coinciden). Los
cambios futuros solo agregan claves. JSON compacto; 260 KB con los datos del 4-dic.

- **Solo columnas públicas**, sirva la base local o la pública: nada de títulos, calles, descripciones,
  nombres de oficinas ni coordenadas exactas. La ubicación de un proyecto es el **centro de su celda H3
  de resolución 9**, a 4 decimales. El enlace a la ficha pierde del slug las secuencias de 7 o más
  dígitos (un teléfono en el título).
- `proyectos`: los de un corredor, con su id de la base (`p-` + hash del nombre y de la celda de
  resolución 8 del primer aviso: estable mientras el grupo no cambie), etapa y entrega con su fuente
  (`titulo`, `ficha`, `registro`, `modelo`), unidades anunciadas y disponibles, cuántas oficinas
  publican y la mediana de USD/m² (nula con menos de 5 precios).
- `unidades`: departamentos en venta activos dentro de un corredor, para los comparables. La etapa es
  la del aviso o, si no la dice, la del proyecto.
- `oferta_corredor`: por corredor y mes, n, p10/mediana/p90 de USD/m² y la mezcla por dormitorios y por
  etapa; con n < 5 todo eso es nulo.
- `cambios`: los últimos 60 días, más recientes primero, como mucho 200: `nuevo_proyecto` (primera vez
  visto después del primer día de captura), `cambio_precio` (solo `baja` o `sube` con precio
  plausible: nunca un salto absurdo), `deja_de_verse` (todos sus avisos retirados; no es una venta) y
  `entrega_reprogramada` (la entrega cambió respecto del `atlas.json` anterior, `--anterior`; un
  ejemplo nunca sirve de anterior).
- `calidad`: unidades sin proyecto, sin dormitorios y sin etapa, proyectos con entrega, coordenadas
  sospechosas, y además (agregadas al contrato) unidades con ficha y saltos absurdos excluidos.

`--ejemplo` arma un `atlas.json` **sintético** y determinista (`"ejemplo": true`): proyectos, nombres
(inequívocamente ficticios: «Edificio de ejemplo E-01», «Condominio de ejemplo Z-07»), precios y cambios inventados sobre los polígonos de `config/corredores.geojson`, sin
enlaces. Está en `outputs/web/atlas-ejemplo.json` para que el sitio trabaje mientras no se publique.

## 21. Publicación (apagada)

En `diario.yml`, si la variable de repo `PUBLICAR_WEB` vale `true`, después de empujar los datos se
deriva la base en el disco del runner (`$RUNNER_TEMP`: lleva columnas privadas y nunca sale de ahí), se
exporta `atlas.json` contra el anterior y se empuja a `web/atlas.json` del **repo de datos** (privado
por ahora). Nunca se sube como artefacto ni como Release: en un repo público serían públicos (una
prueba lo comprueba en todos los workflows). La caché del lector vive en el runner y se pierde: mientras
el lector sea el simulado no importa; con una clave de LLM habrá que guardarla en el crudo.

## 22. Piloto de lote (`normativa.py`, `lote.py`, `residual.py`, `lote_web.py`, `atlas lote`)

Cuánto se puede construir en un lote rectangular con la normativa de su zona, cuánto se vende con los
precios del corredor y cuánto se puede pagar por él. **No reemplaza una consulta al municipio ni un
estudio de suelo.** La normativa, qué está verificado y qué no, está en `docs/normativa.md`.

```
atlas lote --zona f1-segundo-anillo --superficie 600 --frente 20 [--fondo 30] [--esquina]
           [--mezcla 1:55:40,2:85:45,3:115:15] [--comparar] [--atlas-json outputs/web/atlas-ejemplo.json]
           [--precio-m2 1:1650,2:1600] [--costo-obra 480] [--absorcion 2] [--meses-obra 24] [--tasa 0.20]
           [--eficiencia 0.70] [--vendible-computable 0.90] [--categoria-retiro 1] [--ecosostenible]
```

imprime la ficha en Markdown: capacidad, precio máximo y sensibilidad de cada configuración lado a lado
(`--comparar` suma la compacta, la mixta y la familiar), las reglas usadas con su cita, lo que está por
verificar y los supuestos. Los precios salen del `atlas.json` dado (por omisión el ejemplo sintético, y
la ficha lo dice) o de `--precio-m2`. Necesita el extra `lote`.

Las fórmulas de abajo son las del código, en el orden en que se aplican, para repetirlas en TypeScript.
`EPS = 1e-9`. Los casos de paridad (`casos_paridad`) traen entradas y salidas: la implementación de la
página tiene que dar lo mismo con estas **tolerancias**: m² y fracciones con los mismos decimales que el
JSON (2 en m², 4 en ocupación y eficiencia), enteros iguales, y el precio máximo a ±1 USD.

### 22.1 Entradas

- **Lote**: `S` (m²), `F` frente (m), `P` fondo (`S / F` si no se da), `esquina` (uno de los lados de
  largo `P` da a la segunda calle).
- **Norma** (de las reglas verificadas de la zona; los casos de paridad la traen completa en `norma`):
  `ia`, `rfo` (5), `lmc` (3), `nb` niveles de basamento (6), `h` altura de piso (3,4), `apoyo` (0,7),
  `retiro[3]` (3,5; 3; 2), `incremento[3]` (0,25; 0,2; 0,15), `incentivo_eco`, `est_mayor_80` (1),
  `est_menor_80` (0,25), `est_visitas` (0,15), `modulo_est` (25), `uso_colectivo` (0,07).
- **Supuestos de capacidad**: `vc` vendible/computable (0,90), `ef` eficiencia vendible/construido
  (0,70), `cp` computable por planta (0,85), `pmin` planta mínima (150 m²), `cat` categoría de retiro
  (1), `eco` (no), `nmax` niveles (60).
- **Mezcla**: tipologías `(dᵢ dormitorios, mᵢ m², pᵢ participación)`; las participaciones se normalizan
  a suma 1.

### 22.2 Planta de cada nivel `n` (1 = planta baja), `c = cat − 1`

Basamento (`n ≤ nb`):

```
frontal      = rfo si n ≤ 2, si no lmc
ancho        = F − (frontal si esquina, si no 0)
prof         = P − frontal
si ancho ≤ 0 o prof ≤ 0: planta = 0
colindancias = prof + ancho si esquina, si no 2·prof + ancho
planta       = máx(0, ancho·prof − (1 − apoyo)·colindancias·retiro[c])
```

Torre (`n > nb`), `k = n − nb` (por verificar: desde 1 en el primer nivel de torre):

```
r     = retiro[c] + incremento[c]·k
ancho = F − lmc − r si esquina, si no F − 2·r
prof  = P − lmc − r
planta = ancho·prof si ancho > 0 y prof > 0, si no 0
```

El 30 % sin apoyo se descuenta como una franja de patio de ancho `retiro[c]` a lo largo de las
colindancias (dos laterales y el fondo; en esquina, una lateral y el fondo).

### 22.3 Volumen

```
objetivo = ia·(1 + (incentivo_eco si eco, si no 0))·S
acumulado = 0; limitado = "niveles_max"
para n = 1 … nmax:
    planta = planta(n)
    si planta < pmin o planta ≤ 0: limitado = "retiros"; cortar
    usa = mín(planta·cp, objetivo − acumulado)        → plantas[n] = (parte, planta, usa)
    acumulado += usa
    si acumulado ≥ objetivo − EPS: limitado = "indice"; cortar
m2_computables = acumulado
huella = planta del nivel 1;  ocupacion = huella / S
pisos = cantidad de plantas;  altura = pisos·h
```

### 22.4 Departamentos, estacionamientos y m²

```
vendibles = m2_computables·vc
promedio  = Σ pᵢ·mᵢ
N  = ⌊vendibles / promedio + EPS⌋
nᵢ = ⌊N·pᵢ + EPS⌋;  usados = Σ nᵢ·mᵢ
orden: por resto (N·pᵢ − nᵢ) de mayor a menor, empate la primera de la mezcla
para j en orden: si Σ nᵢ ≥ N cortar; si usados + mⱼ ≤ vendibles + EPS: nⱼ += 1; usados += mⱼ
m2_vendibles_usados = usados

grandes = Σ nᵢ con mᵢ ≥ 80;  chicos = Σ nᵢ con mᵢ < 80
base    = ⌈grandes·est_mayor_80 − EPS⌉ + ⌈chicos·est_menor_80 − EPS⌉
visitas = ⌈base·est_visitas − EPS⌉;  plazas = base + visitas
m2_estacionamiento = plazas·modulo_est

m2_construidos = máx(usados / ef, m2_computables + m2_estacionamiento)
eficiencia_efectiva = usados / m2_construidos
area_uso_colectivo = uso_colectivo·S si Σ nᵢ > 20, si no 0   (informativa)
```

Avisos: superficie o frente por debajo del mínimo verificado (`superficie_minima_*`, `frente_minimo_*`,
los de esquina si es esquina), límite por retiros o por el tope de niveles, y cuando el máximo de los
construidos es el de computables + estacionamientos (la eficiencia supuesta no deja lugar a los
estacionamientos).

### 22.5 Precio máximo (método residual de `factibilidad-inmobiliaria`)

No se reimplementa: `residual.py` arma los `Parametros` de `inmobiliario.config` (commit fijado en el
extra `lote`) y llama a `inmobiliario.flujos.precio_maximo_terreno`, que busca el precio del terreno que
deja el **VAN del capital propio en cero a la tasa exigida** (flujos mensuales con preventa, crédito
constructor, IT e IUE; forma cerrada y, si no aplica, bisección). Lo que pone el Atlas:

```
precio_terreno     = 0 (no cambia la respuesta)
superficie_lote_m2 = S
unidades           = Σ nᵢ
m2_vendibles       = m2_vendibles_usados
m2_construidos     = m2_construidos
precio_m2          = Σ nᵢ·mᵢ·Pr(dᵢ) / Σ nᵢ·mᵢ
costo_obra_m2      = 480 (supuesto)
absorcion          = unidades·2/60 por mes (supuesto: 30 meses de venta), o la dada
meses_obra         = 24;  tasa_exigida = 0,20 (supuestos)
```

El resto de los `Parametros` quedan como los trae `factibilidad-inmobiliaria` y se listan, con su
rótulo, en `lote_supuestos.precio_maximo`.

`Pr(d)`, precio de venta por tipología: la **mediana de USD/m²** (`um2`) de las `unidades` de
`atlas.json` del corredor de la zona con `d` dormitorios (4 o más van juntos), si hay al menos 5; si no,
la mediana del corredor entero (al menos 5); si no, no hay precio máximo. Es precio **pedido**, no de
cierre.

Ventas = `flujos(p).indicadores.ingresos` (suma de los contratos). Incidencia = precio máximo / ventas.

### 22.6 Sensibilidad

```
costo_obra_m2' = costo_obra_m2·costo·(1 + g·meses_atraso)
precio_m2'     = precio_m2·precio
meses_obra'    = meses_obra + meses_atraso
```

Escenarios: costos ×1,10 y ×1,20; precio ×0,90 y ×0,85; atraso de 3 y 6 meses. `g`, gastos generales de
obra por mes de atraso como fracción del costo directo, sale de `control-obra` (commit fijado):
`gastos_generales_bs_sem·52/12 / presupuesto_total` de su obra = 40.000·52/12 / 19.880.000 ≈ 0,87 % por
mes (supuestos de ese repositorio). El atraso además corre la entrega, las escrituras, los gastos y los
intereses dentro del residual.

### 22.7 Claves en `atlas.json` (aditivas: el contrato sigue en versión 1)

- `normativa`: por zona, id, nombre, código, corredor, ubicación, a qué lotes aplica, aviso y las
  reglas (clave, nombre, valor, unidad, estado, `verificado_el`, cita corta, URL del PDF y nota).
- `lote_supuestos`: aviso, los supuestos de capacidad y de precio máximo (cada uno con valor, unidad y
  fuente o «supuesto»), los escenarios y las dependencias con su commit.
- `lotes_ejemplo`: 4 lotes **hipotéticos** (`"hipotetico": true`; no son avisos ni terrenos reales),
  dos por faja, medianero y esquina, con la capacidad, el precio máximo y la sensibilidad de las tres
  configuraciones, con los precios del corredor del mismo JSON.
- `casos_paridad`: 10 de `"tipo": "capacidad"` (lote, norma, mezcla, supuestos → salida completa, con
  las plantas) y 8 de `"tipo": "precio_maximo"` (`parametros` completos de `factibilidad-inmobiliaria`
  → precio máximo, método y ventas). Las pruebas del repo los recalculan desde sus entradas.

Sin `config/normativa` (o con `--sin-lote`) las cuatro claves van nulas.

## 23. Cobertura (`cobertura.py`, `config/cobertura.yaml`, `atlas cobertura`)

Para la ficha de comité: **qué parte del mercado ve el Atlas**. No hay un padrón público de
departamentos en venta en Santa Cruz contra el que contar, así que se compara lo que el Atlas ve con las
dos magnitudes oficiales o gremiales que se publican: la superficie de los permisos de construcción
(INE) y la superficie en obra del Censo de Obras (CADECOCRUZ). Son magnitudes distintas de la del Atlas,
y por eso la salida es una **razón de orden de magnitud con su explicación, nunca un porcentaje de
cobertura**.

```
atlas cobertura [--duckdb datos.duckdb] [--cifras config/cobertura.yaml]
```

imprime la ficha (solo conteos y m²): lo que ve el Atlas, las cifras cargadas con su estado y su
ubicación, las razones y los límites. Sin `--duckdb`, solo las cifras. `atlas exportar-web` agrega la
clave `cobertura` si existe `config/cobertura.yaml` (`--sin-cobertura` la deja nula).

### 23.1 Las cifras (`config/cobertura.yaml`)

Se cargan a mano, como la normativa: valor, unidad (`m2`, `obras`, `permisos`, `porcentaje`), magnitud
(`flujo_anual`, `flujo_parcial`, `stock`, `participacion`), período, ámbito, qué cubre, si es preliminar,
documento (título, editor, URL, página que lo enlaza, sha256 del archivo leído si se descargó), ubicación
exacta (hoja y celda, página, párrafo), fecha de consulta y estado:

- `verificado`: se leyó en el documento original; exige valor, `verificado_el` y ubicación;
- `por_verificar`: se leyó en prensa o en una página que cita el documento; si tiene valor, la nota dice
  por qué no está verificado.

**Solo cifras publicadas.** Nada se reconstruye de datos que el INE no publica (los microdatos de
permisos por destino y tipo de vivienda no están en los cuadros) y nada que pida registro. Los archivos
leídos no van al repositorio.

Lo cargado (consultado el 5-dic-2026):

| Fuente | Qué da | Estado |
|---|---|---|
| INE, Anuario Estadístico 2024, cuadro 4.06.01.01 (xlsx) | m² registrados en permisos por municipio, 2015-2024: Santa Cruz de la Sierra, conurbación de Santa Cruz, La Paz, El Alto, Cercado (Cochabamba) | verificado (hoja y celda) |
| INE, superficie por tipo de trámite según año y mes, 2008-2026 (xls) | total de los 24 municipios informantes, 2025 y enero-septiembre de 2026; sin ciudades | verificado (hoja y celda) |
| CADECOCRUZ, Informe CEED 81 (23-sep-2026) | Santa Cruz concentra «alrededor del 40 %» de los m² autorizados del país | verificado (página) |
| Censo de Obras 2024 del Observatorio Urbano de CADECOCRUZ, por prensa | 1.054.904 m² en 2.036 obras en construcción en el área metropolitana | por verificar |
| Censo de Obras 2021, por una nota reproducida en el sitio de CADECOCRUZ | 1.011.615 m² en la zona metropolitana | por verificar |

Lo que **no** se consiguió: el cuadro del INE por ciudad capital y conurbación según año y mes
(2004-2020) enlaza a un archivo que ya no existe (404); el INE no publica la serie mensual por municipio
ni separa en sus cuadros la vivienda multifamiliar o la obra nueva; el informe del Censo de Obras no está
publicado en línea (solo sus cifras en prensa), y no hay una fuente pública y citable de oferta de
departamentos nuevos en Santa Cruz (cámaras, municipio o estudios de acceso libre). Una nota de prensa
de 2022 da cifras municipales de permisos (1.966.700 m² en 2019) que no coinciden con las del INE
(292.377 m²): se usa la del INE. Las cifras del INE de 2022 en adelante son preliminares.

### 23.2 Lo que ve el Atlas (`cobertura.medir`)

En la base de `atlas derivar` (local o pública), en `avisos_actuales`: departamentos en venta, activos,
con etapa `preventa`, `en_obra` o `a_estrenar`, del ámbito. C21 llama «municipio» a la zona de la
ciudad (Norte, Equipetrol…), no al municipio: el ámbito es la lista de zonas del portal de
`ambito_atlas.zonas_portal` en el departamento de Santa Cruz (sin Urubó, que es Porongo). RE/MAX trae el
municipio de verdad (§24.5): sus avisos cuentan si su `municipio` es `ambito_atlas.municipio_oficial`.
RE/MAX no trae título en el listado, así que sus avisos quedan sin etapa (se informan). Se suman los
`m2_construidos` entre 15 y 1.000 m²; un aviso fuera de ese rango o sin m² cuenta como aviso, no en los
m². Los avisos sin etapa y los usados no cuentan, pero se informan.

Si la base marca repetidos entre portales, cada inmueble cuenta una vez: la columna `duplicado_de` lleva
el id del aviso que se conserva (`c21:<id>`, §25) y es nula si el aviso no es un duplicado; los no nulos
no cuentan. Sin esa
columna cada aviso cuenta una vez por portal, y la ficha lo dice.

### 23.3 La razón (`cobertura.comparar`)

Se compara con las cifras marcadas `comparar` que son m² de un flujo anual del mismo municipio o de un
stock; primero las verificadas. Con `A` = m² del Atlas y `C` = m² de la cifra:

```
razón  = A / C                      (3 cifras significativas)
orden  = si razón < 1: «≈ 1/N» con N en {2, 3, 4, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 200, 500, 1000}
                       el más cercano en escala logarítmica, mín |ln(razón·N)| («≈ 1 vez» si N = 1 gana)
         si razón ≥ 1: «≈ N veces», N = razón a 1 cifra significativa
         0,040 → «≈ 1/25»; 0,17 → «≈ 1/5»; 0,018 → «≈ 1/50»; 12 → «≈ 10 veces»
meses  = 12 · razón                 (solo contra un flujo anual: a cuántos meses de permisos equivale)
tope   = (A + m² de los avisos sin etapa) / C   (si todos los sin etapa fueran nuevos)
```

La explicación de cada razón dice qué se compara y por qué no es un porcentaje: el Atlas mide un **stock**
(lo anunciado hoy: solo departamentos, m² de la unidad, de proyectos aprobados en distintos años) y el
permiso un **flujo** (lo aprobado en un año: todo uso, superficie construida con áreas comunes, con
ampliaciones, remodelaciones y regularizaciones). Contra el censo los dos son stock, pero el censo cuenta
obras de todo uso en un ámbito más grande y de otra fecha. Si la cifra es preliminar o está por
verificar, la explicación lo dice. Si no hay ninguna cifra comparable, la salida lo dice en vez de dar
una razón.

Ejemplo sintético: con 6 avisos nuevos que suman 300 m² en un municipio ficticio que registró
10.000 m² de permisos en un año, la razón es 0,03 (≈ 1/30): unos 0,4 meses de permisos.

### 23.4 Límites

- Un aviso no es una unidad: puede ofrecer varias tipologías y un proyecto puede anunciar solo parte
  de sus unidades.
- Los bordes de las zonas «Norte» y «Este» del portal pueden caer en Warnes o Cotoca; el portal no lo
  distingue.
- Lo que se vende sin portal (directo de la constructora, redes sociales) no está; mientras se lea un
  solo portal, la razón es la de ese portal.
- Las cifras oficiales se actualizan con rezago (el anuario 2024 es el último publicado al 5-dic-2026) y
  las preliminares cambian.

### 23.5 Clave `cobertura` en `atlas.json` (aditiva: el contrato sigue en versión 1)

`aviso`, `fecha_datos`, `ambito`, `zonas_portal`; `atlas` (portales, avisos, m², por etapa, avisos sin
m², sin etapa y sus m², con varias tipologías, repetidos descontados o nulo si la base no los marca);
`cifras` (todas, con valor, unidad, magnitud, período, ámbito, qué cubre, estado, fuente, URL, ubicación,
fecha de consulta y nota); `comparaciones` (cifra, estado, razón, orden, meses, razón con los sin etapa y
explicación); `sin_comparable` y `limites`. En el ejemplo sintético la oferta es la de las unidades
inventadas y el aviso empieza con «EJEMPLO SINTÉTICO»; las cifras oficiales son las reales. Sin
`config/cobertura.yaml` la clave va nula.

## 24. Segunda fuente: RE/MAX Bolivia (`remax.py`)

### 24.1 La fuente (medido el 5-dic-2026, con 13 pedidos espaciados)

| Dato | Valor |
|---|---|
| Sitio | `https://remax.bo`, Laravel con Inertia.js, nginx; sin Cloudflare ni desafío visibles |
| `robots.txt` | `User-agent: *` / `Allow: /`, con sitemap; no se encontraron términos de uso |
| Listado | `/search/venta`, `/search/alquiler`, `/search/anticretico`, `?order[0]=4&page=N` (§24.7) |
| Estado de la página | En el HTML, atributo `data-page` del `<div id="app">` (JSON escapado): `component` = `Busqueda/Index`, `props`, `url`, `version` |
| Avisos | `props.listingsData`: paginador de Laravel (`current_page`, `last_page`, `per_page` = 20, `total`, `data`) |
| Totales | venta 4.701 (236 páginas), alquiler 922 (47), anticrético 99 (5); suman los 5.722 de `/search` (anticrético declaraba 100 horas después) |
| Tope | Ninguno en estas rutas: la página 236 de venta trae el aviso 4.701. `/search/venta/departamento` declara 1.100 |
| Fuera de rango | 200 con `data` vacío (no un 404) |
| Orden | Sin parámetro, por `quality_score` descendente (se mueve). Con `order[0]=4`, por fecha de alta ascendente (§24.7) |
| Peso | Página 1 en HTML: unos 690 KB; una página por Inertia (recarga parcial): unos 500 KB; 1 a 2 s del servidor |
| Moneda | Los ~190 avisos vistos (de las tres operaciones) traían `currency_id` = 2 y `amount` = `price_in_dollars`: USD |

Una ruta filtrada (`/search/venta/departamento/santa-cruz-de-la-sierra`) declaró exactamente 500 avisos.
No se sabe si es casualidad o un tope de las búsquedas filtradas: por eso el lector **no usa filtros**
y recorre cada operación entera, donde el total sí cuadra con lo que se lee.

### 24.2 Recorrido (`LectorRemax`)

La página 1 de cada operación se pide como la pide un navegador que entra al sitio: HTML, de donde se
lee `data-page`. Las siguientes, como las pide el mismo navegador al pasar de página: con las cabeceras
del protocolo de Inertia (`X-Inertia: true`, `X-Inertia-Version` con la versión leída) y la recarga
parcial documentada (`X-Inertia-Partial-Component: Busqueda/Index`, `X-Inertia-Partial-Data:
listingsData`), que devuelve solo el JSON de la página sin el resto de las props. Si los recursos del
sitio cambiaron, el servidor responde 409 con `X-Inertia-Location`, que en el protocolo significa
«recargá en HTML»: el lector repite ese pedido en HTML y sigue con la versión nueva. Un HTML sin
`data-page`, un componente distinto, un paginador con otra forma, un `current_page` que no es el
pedido o un `last_page` que no cuadra con `total` son `FormaCambiada` (la corrida termina en `error`).

Si durante la corrida `last_page` crece (entraron avisos), el lector sigue hasta la nueva última
página. Los avisos se identifican por `id` y un id ya visto no se repite.

**Probado contra el sitio** (5-dic, 3 de los 13 pedidos): `robots.txt` y las páginas 1 (HTML) y 2
(Inertia parcial) de anticrético con el lector de este repo. 40 avisos únicos, ninguna recarga por
409, ningún campo inesperado descartado, los 40 en USD y con coordenada y oficina. La corrida entera
no se corrió a mano: corre en Actions.

**Pedidos y minutos por día.** Unas 290 páginas (236 + 47 + 5, más `robots.txt`) a 4 s entre pedidos
(`remax.PAUSA`; las páginas pesan ~25 veces más que las de C21): **20 a 30 minutos y unos 130 MB** por
corrida. Reintentos solo ante 500, 502, 503 y 504; un **429 no se reintenta**: detiene la corrida
(`bloqueada`), igual que un 403 o un desafío. La captura de RE/MAX va después de la de C21 en
`diario.yml`, con su propio empuje y un tope de 40 minutos dentro del paso (§7).

**Completa.** La regla de C21 (§5) con una diferencia: el total de RE/MAX cuenta **filas** y un aviso
copresentado ocupa dos (§24.7). Una operación está completa si se leyeron todas las páginas previstas y
los ids únicos **más las copresentaciones** quedan a lo sumo a la tolerancia del total declarado (10 en
venta, 3 en alquiler y anticrético). Una fila que repite la misma presentación de un aviso ya visto es
deriva del orden y no suma: si son muchas, la corrida queda `parcial`, no se arregla en silencio.

### 24.3 Saneado (`remax.LISTA_BLANCA`)

Pasa solo: `id`, `key` (UUID del aviso), `slug` (el enlace a la ficha, ver abajo), precio (`amount`, `currency_id`, `price_in_dollars`,
`exchange_rate_amount`, `updated_at`), `hidden_price`, `price_type_id`, operación, área y estado del
aviso (`{id, name}`), `listing_information` (dormitorios, baños, ambientes, m² construidos y de terreno,
subtipo), `location` (latitud, longitud, `first_address`, `second_address`, zona, ciudad, provincia,
departamento), `date_of_listing`, `quality_score` y la oficina (`agent.office`: `id`, `office_id`,
`name`; es la franquicia, persona jurídica, como la oficina de C21).

Se descartan sin contarlos como forma nueva (`CAMPOS_PERSONALES` y `CAMPOS_DE_PRESENTACION`): todo
el asesor (`agent.id`, `agent_internal_id`, `license_number`, `image_url`, `user` con nombre, teléfono,
correo y WhatsApp, `presentation_agent`), el **`MLSID`** (es `{código interno del asesor}-{n}`), las
fotos (`multimedias`,
`default_imagen`: solo se cuenta cuántas hay, en `_fotos`) y los ids internos repetidos. Cualquier otro
campo se descarta y se cuenta en `campos_descartados`. Las calles y el nombre de la oficina pasan por
`sin_contactos`; las calles y la coordenada exacta van solo a lo privado, como en C21.

**El slug sí pasa** (decisión explícita del 5-dic-2026): arma el enlace a la ficha,
`url = https://remax.bo/propiedad/{slug}`, que se guarda y se publica en `unidades[].url` como el de
C21. El slug termina con el código MLS (`{código interno del asesor}-{n}`): ese código va dentro del
enlace público, tal como lo muestra el sitio, pero el `MLSID` no se guarda como campo aparte. Un slug
que no tiene la forma esperada (palabras en minúsculas con guiones) deja `url` nulo. Al publicar,
`url_publica` quita las secuencias de 7 o más dígitos de las palabras (un teléfono en el título) y deja
el código MLS del final, sin el cual el enlace no funciona.

### 24.4 Huella

`hash_contenido` de RE/MAX deja fuera, además de `_operacion` y `_fotos`, `quality_score` (cambia solo),
`price.updated_at`, `price.price_in_dollars` y `price.exchange_rate_amount` (el portal los recalcula
con su tipo de cambio) y el `slug`: sale del título y de la zona, y si el portal lo rehace al editar el
título no cambió nada del inmueble, así que no abre una versión nueva. El costo: `url` viene de la
última versión, y un slug rehecho sin otro cambio deja el enlace viejo hasta la siguiente versión del
aviso (si RE/MAX no redirige el slug viejo, ese enlace no abre). Tiene su propia receta (`huella.RECETA_HASH_REMAX`); la de C21 no cambia
(`f2167c10ad9e69c7`), así que sus versiones guardadas siguen valiendo.

### 24.5 Normalización (`normalizar_aviso_remax`)

| Campo común | De RE/MAX |
|---|---|
| `operacion` | `transaction_type.name`: venta, alquiler, anticrético |
| `tipo` | Por palabras del subtipo, en orden: garaje/baulera/parqueo → otro; monoambiente, estudio, departamento, penthouse, dúplex, loft → departamento; casa, quinta, condominio → casa; terreno, lote → terreno; oficina, consultorio → oficina; galpón, depósito, industrial → galpon; edificio, hotel → edificio; local, comercial, tienda → local; agrícola, ganadera, finca, rural → rural. «Terreno Comercial» es terreno y «Condominio / Departamento», departamento |
| `tipo_portal` | El subtipo sin tildes, con `_` (`estudio_monoambiente`) |
| `dormitorios` | `number_bedrooms`; «Estudio/Monoambiente» es 0 (el portal dice 1); un 0 en departamento o casa es nulo (sin dato) |
| `precio`, `moneda` | `amount`; `currency_id` 2 → USD; un id no visto se deduce de `amount / price_in_dollars` (≈ 1 → USD; ≈ el tipo de cambio de RE/MAX → BOB). El tipo de cambio de RE/MAX **nunca convierte**: la conversión usa el del BCB del día (§9) |
| `precio_oculto` | `hidden_price`: con `true`, el precio no se publica (queda en `precio_portal`, privado) |
| `m2_construidos`, `m2_terreno` | `construction_area_m`, `land_m2` (0 es nulo) |
| `departamento`, `municipio`, `zona` | `state`, `city` (el municipio de verdad), `zone`; «Equipetrol/NorOeste» → Equipetrol, «Urubó» → Urubo |
| `estado_portal` | `status_listing.name` («Activa», «Venta Aceptada/Vendida», «Alquilado», «Anticrético Realizado», «Oferta/Reserva»…) |
| `id_oficina` | `remax-{office_id}`: nunca choca con una oficina de C21 |
| `fecha_alta_portal` | `date_of_listing` |
| `url` | `https://remax.bo/propiedad/{slug}` (nulo si el slug no tiene su forma) |
| `encabezado`, `expensas`, `estacionamientos` | Nulos: el listado no los trae |
| *(privado)* | `lat`, `lon` (texto → número), `calle` (`first_address / second_address`), `nombre_oficina` |

**Zona y municipio en las dos fuentes.** En Santa Cruz, C21 trae la zona de la ciudad («Norte»,
«Equipetrol», «Urubo») en su campo `municipio`, y la normalización la pasa a `zona`. RE/MAX trae el
municipio en `city` y la zona en `zone` («Norte», «Equipetrol/NorOeste», «Las Palmas»…). La columna
que se compara entre portales y que usan los corredores es `zona`; `municipio` no se compara.

**No disponible.** RE/MAX deja en el listado avisos que ya marcó vendidos, alquilados o reservados. En
las derivadas quedan con `bandera_no_disponible`, fuera de `apto_agregados`, de la oferta y de las
unidades de `atlas.json`. No es una venta confirmada: es lo que dice el portal. La salida de un aviso
sigue sin contarse como venta.

**Proyectos.** El listado de RE/MAX no trae título, así que sus avisos quedan sin nombre (`sin_nombre`)
y solo entran a un proyecto por el registro curado (§14). Las banderas de coordenada (compartida por
oficinas, varias zonas) se miran dentro de cada portal: cada uno ubica y nombra las zonas a su modo.

### 24.6 La ficha (mirada una vez, no se lee)

Se miró una sola ficha el 5-dic (`/propiedad/{slug}`, HTML de ~80 KB, componente `Listings/Show`;
`seoData.robots` = «index, follow»). Trae: título del aviso, `description_website` y
`marketing_description` (texto libre largo), `location_information`, `features` (amenidades marcadas,
p. ej. «Edificio Nuevo»), `project_id` (nulo en la vista), `contract_type` («Exclusiva»),
`first_upload_date`, `contract_end_date`, las fotos y **muchos datos del asesor** (nombre, teléfonos,
correo, foto, matrícula). Hay también `/propiedad/json/{key}` (~4 KB de JSON, por el UUID `key`, sin el
código del asesor en la ruta), sin la descripción pero con los datos del asesor. Leer fichas de RE/MAX
(el título serviría para los proyectos) queda para después: haría falta su propia lista blanca.

### 24.7 Orden y filas repetidas (5-dic-2026)

**Lo que pasó.** La primera corrida real (5-dic, 19 minutos) quedó `parcial`: en venta, 4.640 ids
únicos de 4.711 declarados con las 236 páginas leídas. Es decir, unas 71 filas repetían un aviso ya visto.

**Por qué.** Con 6 pedidos de prueba espaciados (5-dic), aparecieron dos causas:

- **Filas por presentación.** El listado tiene una fila por cada presentación del aviso: uno que
  presentan dos asesores sale dos veces seguidas. Las dos filas son iguales salvo en el tipo de
  presentación y en el asesor. El total y `last_page` cuentan esas filas: la página siguiente a la
  última vino vacía, así que no queda nada sin leer. En la página 235 de venta (por fecha de alta)
  había 3 avisos en dos filas cada uno.
- **El orden por defecto se mueve.** Sin parámetro, el listado va por `quality_score`, un puntaje que el
  portal recalcula. Un aviso puede cambiar de página entre dos pedidos y verse dos veces o ninguna.

**Orden elegido: `order[0]=4`**, la opción «Más antiguas» del buscador del sitio: fecha de alta
ascendente, el mismo criterio que C21, con lo nuevo al final. La página 235 de venta tenía 15 avisos con
la misma fecha de alta. Pedida dos veces con un minuto entre medio, vino idéntica (mismos ids, mismo
orden): los empates salieron estables. `order[1]=1` (precio ascendente, que el buscador deja combinar
con la fecha) no sirve de desempate: la misma página vino ordenada por precio (2,8 a 4,9 millones de
USD, con fechas de 2025 y 2026 mezcladas), o sea que el precio pasa a mandar, y un precio que cambia
movería el aviso. No se usa.

**Diagnóstico en cada corrida.** El lector cuenta, por operación, las `filas_repetidas` (filas de un
aviso ya visto) y, entre ellas, los `copresentados` (filas con otra presentación del mismo aviso). Para
distinguirlas usa una huella, solo en memoria, del tipo de presentación y del asesor que la presenta; el
asesor nunca se guarda. La diferencia, repetidas menos copresentados, es la deriva del orden. Los dos
conteos van en `corridas.operaciones` (columnas agregadas, nulas en las corridas anteriores y en C21) y
en el resumen del log («Repetidas (copresentadas)»). Solo se registran conteos.

## 25. La misma unidad en dos portales (`duplicados.py`)

Un departamento puede estar publicado en C21 y en RE/MAX a la vez (dos agencias, o el propietario con
las dos). Sin cuidado, contaría dos veces en la oferta del corredor y en las unidades de un proyecto.

**Regla.** Dos avisos de **portales distintos** son la misma unidad si se cumplen todas: misma operación
y tipo normalizados; los mismos dormitorios (ya corregidos; nulo solo con nulo); coordenadas exactas a
≤ **25 m**; m² base (construidos, o de terreno en terreno y rural) a **±2 %**; precio en USD (con el tipo
de cambio del BCB) a **±3 %**; y períodos de publicación (primera a última vez) que se tocan. Los
vecinos se buscan por celda H3 de resolución 9 y su anillo. Cada aviso se empareja a lo sumo con uno: se
toman primero los pares más cercanos y de precio más parecido.

**Cuál se conserva.** El de C21 (`duplicados.PRIORIDAD`): trae título y ficha, así que nombra
proyectos y etapas; un RE/MAX sin título no aporta eso. El otro queda con `duplicado_de` =
`c21:<id_aviso>`, y los dos con `posible_duplicado`. **Ninguna fila se borra**: el de RE/MAX sigue en
`avisos_actuales` (con su historial y episodios), pero no cuenta en `oferta_corredor_mes`, no se agrupa
en un proyecto (`motivo_sin_asignar` = `duplicado_entre_portales`) y no va a las unidades de
`atlas.json` (`calidad.duplicados_entre_portales` dice cuántos quedaron fuera). Cualquier otro
consumidor (la cobertura, por ejemplo) descuenta las filas con `duplicado_de` no nulo.

**Es conservadora.** Las oficinas ubican el mismo edificio con 40 a 150 m de diferencia (§14), y una
oficina de RE/MAX redondea el precio de otro modo: muchos duplicados reales no se marcan y la oferta
puede contar de más. Una marca de más contaría de menos, que es peor para quien decide. Los umbrales
van en `meta.duplicados_umbrales`. Dos unidades iguales del mismo edificio, del mismo precio, publicadas
una en cada portal, son indistinguibles de una unidad publicada dos veces: se marcan como duplicado.

**En `atlas.json`** (cambios solo aditivos, el contrato sigue en versión 1): cada unidad lleva `f`
(portal: `c21` o `remax`); `calidad` suma `duplicados_entre_portales` y `no_disponibles_excluidas`; el
aviso nombra las dos fuentes y dice que una unidad en los dos portales se cuenta una vez.

## 26. Corredores en varias ciudades (5-dic-2026)

Cuatro corredores borrador nuevos: uno más en Santa Cruz, el primero de La Paz y dos en Cochabamba. Los
tres de antes (Equipetrol, Zona Norte, Urubó) **no se tocaron**: Zona Norte espera los límites que dibuje
una persona.

### 26.1 Criterio

Se midió con una base local de `atlas derivar` con los datos del 5-dic-2026 (los dos portales). La unidad
es el **departamento en venta activo**, sin los que el portal marca vendidos o reservados y contando
**una vez** la unidad publicada en los dos portales (§25). Se mide dentro del polígono (o por la
etiqueta, si la coordenada no sirve), igual que `oferta_corredor_mes`.

- **Umbral: al menos 80 departamentos** en el corredor (`corredores.UMBRAL_PROPUESTA`). Con menos, la
  mediana por tipología (dormitorios) ya cae seguido bajo n = 5 y se oculta.
- Las etiquetas de los dos portales que hablan del mismo lugar van al mismo corredor. Se vio celda por
  celda (H3 de resolución 8) qué etiqueta del otro portal manda donde está cada una.
- Un corredor es un lugar continuo: una zona que suma 80 entre pedazos sueltos no califica.

### 26.2 Los corredores nuevos

Conteos redondeados a la decena; medianas de USD/m² pedidos (no de cierre) redondeadas a la decena.
«Etapa nueva» es preventa, en obra o a estrenar, y solo sale del título o de la ficha de C21: el listado
de RE/MAX no trae título, así que en Cochabamba, donde RE/MAX pesa más, la etapa de casi todo es «sin dato».

| Corredor (id) | Ciudad | Etiquetas de los portales | C21 | RE/MAX | Una vez | Etapa nueva | USD/m² |
|---|---|---|---:|---:|---:|---:|---:|
| Zona Oeste (`zona-oeste`) | Santa Cruz de la Sierra | Oeste, Las Palmas, Roca y Coronado, Urbari, Pirai, La Cuchilla | 100 | 80 | 170 | 30 | 1.190 |
| Zona Sur (La Paz) (`la-paz-zona-sur`) | La Paz | Sur, Achumani, Calacoto, San Miguel, Cota Cota, Irpavi (y 10 barrios más de la zona) | 140 | 70 | 200 | 30 | 970 |
| Zona Norte (Cochabamba) (`cochabamba-norte`) | Cochabamba | Norte, Cala Cala, Queru Queru, Queru Queru Alto, Temporal, Muyurina, Tupuraya, Aranjuez | 60 | 220 | 260 | 40 | 1.100 |
| Sarco (Cochabamba) (`cochabamba-sarco`) | Cochabamba | Sarco, Condebamba, Mayorazgo | 10 | 110 | 120 | < 5 | 1.050 |

C21 y RE/MAX son avisos activos de cada portal (con repetidos y no disponibles); «una vez» es lo que
cuenta. Para comparar, con la misma medición: Equipetrol 600 (1.530 USD/m²), Zona Norte 700 (1.160) y
Urubó 70 (1.390). La lista completa de etiquetas está en `config/corredores.geojson` y en
`corredores.CORREDORES_PROPUESTOS`.

### 26.3 Lo que no pasó

| Zona | Departamentos (una vez) | Por qué no |
|---|---:|---|
| Santa Cruz, Centro (con Casco Viejo y Los Pozos de RE/MAX) | ≈ 60 | Bajo el umbral |
| Santa Cruz, Sur y Este | ≈ 30 cada una | Bajo el umbral; además, muy extendidas |
| Santa Cruz, Sirari (RE/MAX) | ≈ 90 | Casi todos sus avisos caen dentro de Equipetrol: es parte de ese corredor, no otro |
| La Paz, Sopocachi | ≈ 30 | Bajo el umbral |
| La Paz, Centro, Miraflores y Obrajes | ≈ 10 cada una | Bajo el umbral |
| La Paz, Calacoto y San Miguel aparte de la Zona Sur | < 80 | No da para partir la Zona Sur en dos |
| Cochabamba, Tiquipaya y Colcapirhua (oeste) | ≈ 100 en tres pedazos | Ningún pedazo llega a 40; son dos municipios distintos |
| Cochabamba, Centro | ≈ 30 | Bajo el umbral |
| Sucre, Tarija, Trinidad, Oruro, Potosí | ≈ 50 o menos por ciudad entera | Bajo el umbral |

### 26.4 Cómo se dibujan (`corredores.borrador`, `corredores.completar`)

El mismo método de §15, con dos cambios aditivos:

- **Etiquetas juntas.** Un corredor tiene una etiqueta principal y otras (`DefinicionBorrador.otras`):
  para la mayoría de cada celda cuentan como una sola zona. Sin esto, «Norte» de C21 y «Cala Cala» de
  RE/MAX se repartirían las celdas que comparten y las perdería contra cualquier tercera.
- **Lo ya dibujado no se pisa.** `atlas corredores-borrador` ahora **conserva** los corredores que ya
  están en el archivo, byte a byte, y solo agrega los de `corredores.DEFINICIONES` que faltan (con
  `--rehacer` los vuelve a derivar; `--departamento` limita a uno). Las celdas que tocan un corredor ya
  dibujado (la celda achicada un 10 %: su centro, sus vértices y sus lados) quedan fuera del borrador
  nuevo, y si el borrador lo rodea, conserva ese hueco. Con un corredor dibujado a mano puede quedar a lo
  sumo una astilla de unos 40 m en el borde; con uno de hexágonos, ninguna.

Cada corredor nuevo lleva `departamento`, una propiedad nueva `ciudad` (la ciudad o el área urbana) y la
fecha 2026-12-05. Los tres de antes no llevan `ciudad` (no se tocaron): en el código vale nulo.

### 26.5 Varias ciudades en el código

- **Asignación.** Con coordenada útil manda el polígono, diga lo que diga el departamento del aviso; la
  etiqueta solo vale dentro del departamento del corredor («Norte» de Cochabamba nunca cae en la Zona
  Norte de Santa Cruz).
- **`atlas.json`** (contrato versión 1, solo claves nuevas): cada corredor lleva `departamento` y
  `ciudad`, para que el sitio filtre. `atlas exportar-web --departamento <d>` (se repite) exporta solo los
  corredores de esos departamentos, con sus proyectos, unidades, oferta y cambios. Las unidades con más
  de 10 dormitorios van con `d` nulo (ver §26.6).
- **Ejemplo sintético.** Prefijos de id y siglas de nombre sin repetir entre corredores
  (`web.siglas_ejemplo`; los de antes no cambian), y la cobertura del ejemplo cuenta solo las unidades del
  departamento de su ámbito.
- **Lo que sigue siendo solo de Santa Cruz.** La **normativa** y el **piloto de lote** (§22: dos fajas de
  Santa Cruz de la Sierra, cada una atada a un corredor de esa ciudad) y la **cobertura** (§23: su ámbito
  es el municipio de Santa Cruz de la Sierra, por departamento y zonas). Ningún corredor de La Paz o de
  Cochabamba tiene normativa. El **tipo de cambio** es el oficial del BCB, el mismo en todo el país.
- **Fichas.** `atlas fichas` pide la ficha de los avisos de C21 dentro de un corredor: desde ahora también
  en los cuatro nuevos, con el mismo tope diario, así que la cola tarda más en ponerse al día.

### 26.6 Calidad de las etiquetas de zona

- **C21 no trae ciudad.** La zona viene en `colonia` o, si falta, en `municipio` (que no es el
  municipio). En La Paz mezcla una zona amplia («Sur») con barrios («Achumani», «Calacoto»…) y a veces
  pone la ciudad como zona («La Paz», unos 40 avisos de todo tipo repartidos por toda la ciudad).
- **Las dos fuentes no se corresponden una a una.** En Cochabamba C21 dice «Norte» u «Oeste» donde
  RE/MAX nombra barrios (Sarco, Cala Cala, Queru Queru…); en Santa Cruz RE/MAX parte la Zona Norte de C21
  en una docena de zonas con nombres de avenidas y anillos. El borde entre Sarco y la Zona Norte de
  Cochabamba lo decide la mayoría de cada celda, no una etiqueta.
- **«Oeste» de RE/MAX en Santa Cruz** cruza el río: alrededor de un cuarto de sus avisos cae en el
  polígono del Urubó.
- **Departamento equivocado.** Unos pocos avisos de C21 dicen «Beni» con coordenada en la Zona Norte de
  Santa Cruz (el polígono manda: cuentan ahí). El mismo departamento se escribe «Potosí» o «Potosi» según
  el portal.
- **Edificios como departamentos.** RE/MAX llama «Hotel/Edificio de apartamentos» y «Edificio de
  apartamentos entero» a edificios enteros, y la normalización (§24.5) los deja como `departamento`
  porque contienen «apartamento»: unos 30 avisos activos, con hasta cientos de «dormitorios». Dos ya
  estaban en Equipetrol y en Zona Norte y hacían fallar `atlas exportar-web` con los datos reales (el
  contrato admite hasta 10 dormitorios). Aquí solo se corta en la exportación (`d` nulo); corregir el tipo es de
  la normalización y pide renormalizar.

### 26.7 Qué falta revisar a mano

- Los cuatro polígonos, sobre el mapa. La Zona Sur de La Paz es grande (unos 34 km²) y despareja
  (Calacoto y San Miguel piden más por m² que Achumani o Irpavi): partirla cuando el volumen alcance.
  El borde sur de la Zona Oeste de Santa Cruz y el borde entre Sarco y la Zona Norte de Cochabamba.
- Sumar a los corredores de antes las etiquetas de RE/MAX que caen en ellos (Sirari en Equipetrol; las
  zonas de RE/MAX dentro de Zona Norte) y su `ciudad`, cuando se redibuje Zona Norte.
- Los nombres: «Zona Oeste» en Santa Cruz es como la llama C21; puede que convenga un nombre de barrio.
- El tipo de los edificios enteros de RE/MAX (§26.6).
