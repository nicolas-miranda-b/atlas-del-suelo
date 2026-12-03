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
| `diario.yml` | 10:17 UTC (06:17 en Bolivia) | Captura y empuja el crudo al repo privado `atlas-del-suelo-crudo`; normaliza, lee el tipo de cambio, empuja `versiones_privadas` al crudo y las capas públicas al repo `atlas-del-suelo-datos` |
| `diario.yml` | 16:17 UTC (12:17 en Bolivia) | Repesca: captura solo si `atlas estado-hoy` dice `falta` o `incompleta`; normaliza y lee el tipo de cambio siempre |
| `mantener-vivo.yml` | día 3 de cada mes | Vuelve a habilitar los workflows programados (GitHub los apaga tras 60 días sin actividad) |
| `humo.yml` | a mano | Dos pedidos para saber si el runner llega a C21 sin desafío |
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

## 11. Lo que no hace todavía

Derivadas (`avisos_actuales`, episodios, historial de precios, proyectos), banderas de calidad que
dependen de varios avisos, conversión a dólares, lectura de descripciones con LLM y explorador: son
la etapa 3 y leen estas capas.
