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
| `diario.yml` | 10:17 UTC (06:17 en Bolivia) | Captura y empuja el crudo al repo privado `atlas-del-suelo-crudo` |
| `diario.yml` | 16:17 UTC (12:17 en Bolivia) | Repesca: corre solo si `atlas estado-hoy` dice `falta` o `incompleta` |
| `mantener-vivo.yml` | día 3 de cada mes | Vuelve a habilitar los workflows programados (GitHub los apaga tras 60 días sin actividad) |
| `humo.yml` | a mano | Dos pedidos para saber si el runner llega a C21 sin desafío |
| `ci.yml` | cada push y PR | ruff, formato, mypy estricto y pytest sin red |

El paso de empuje usa una clave de despliegue SSH (secreto `CRUDO_DEPLOY_KEY`) con escritura solo en
el repo del crudo. Una corrida `parcial`, `error` o `bloqueada` marca el job como fallido para que
llegue el aviso, pero lo leído y la fila de la corrida se guardan igual.

## 8. Lo que no hace todavía

Normalización, historial de versiones de cada aviso, tipo de cambio, agrupación en proyectos,
lectura de descripciones y explorador: son las etapas siguientes y leen este crudo.
