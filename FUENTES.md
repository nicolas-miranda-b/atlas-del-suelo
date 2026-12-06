# Fuentes y retiro

Qué lee el Atlas del Suelo de cada portal, con qué base, qué se publica y cómo pedir que algo se
retire. El detalle técnico de cada fuente, con la fecha en que se comprobó, está en
[config/fuentes.yaml](config/fuentes.yaml); el método, en [docs/metodo.md](docs/metodo.md).

> **Precio pedido, no de cierre.** Todo precio que sale de aquí es el que pide el aviso. No es el
> precio al que se vendió ni una tasación.

## Estado de cada fuente

| Fuente | Estado | Se publica lo derivado | Comprobado |
|---|---|---|---|
| Century 21 Bolivia (c21.com.bo) | Activa | A confirmar con C21 antes de publicar | 2026-12-03 (listado) y 2026-12-04 (fichas) |
| RE/MAX Bolivia (remax.bo) | Activa (listado y fichas) | A confirmar con RE/MAX antes de publicar | 2026-12-05 (listado) y 2026-12-06 (fichas) |
| InfoCasas | Bloqueada: no se lee | No | 2026-12-03 |
| UltraCasas | Bloqueada: no se lee | No | 2026-12-03 |
| Banco Central de Bolivia (tipo de cambio) | Activa, de referencia | Sí (la serie oficial) | 2026-12-03 |
| Municipio de Santa Cruz de la Sierra (Código de Urbanismo y Obras) | De referencia, citada | Sí: reglas con artículo y página (los PDF, no) | 2026-12-04 |

Una fuente bloqueada no se reintenta ni se evade: solo se vuelve a mirar con permiso escrito.

## Qué se recolecta de cada portal y qué no

### Century 21 Bolivia

**Base.** Su `robots.txt` permite el listado (`/v/resultados/`) y las fichas (`/propiedad/`) a
cualquier agente, y prohíbe las fichas técnicas, los PDF y las rutas de administración (`/ft/`,
`/ds/`, `/pdf/`, `/fichaTecnica`, `/propiedades/pdf/`...): esas rutas nunca se piden. El listado y la
ficha se sirven como JSON público, sin clave ni sesión. El mismo `robots.txt` declara
`Content-Signal: search=yes, ai-train=no, use=reference`: no se entrena ningún modelo con estos datos.
Antes de publicar se le escribe a C21.

**Cómo se pide.** Un pedido por vez, con al menos 3 s entre pedidos, con un User-Agent que dice qué es
el programa. Un desafío anti-bot, un 403 o un `robots.txt` que prohíbe detienen la corrida: no se
cambia de User-Agent, no se rotan IPs ni se usan navegadores para resolver desafíos.

| Se lee | Qué se guarda | Qué no se guarda nunca |
|---|---|---|
| **Listado** (una vez por día, todo el país, venta y alquiler) | Por lista blanca: precio pedido y moneda, operación, tipo, m², dormitorios, baños, estacionamientos, departamento, municipio y zona, coordenada y calle (solo en privado), fechas de alta y de modificación, estado, oficina que publica (persona jurídica), enlace a la ficha, título (solo en privado) y las marcas de precio o calle ocultos | Nombre, teléfono, correo, WhatsApp, foto o id del asesor; fotos (solo cuántas tiene); cualquier campo nuevo que el portal agregue (se descarta y se cuenta) |
| **Ficha** (solo avisos de departamento o casa en condominio en venta, nuevos o cambiados, dentro de un corredor estudiado; hasta 150 por día) | Por lista blanca: la descripción sin teléfonos, correos ni enlaces (solo en privado), el año de construcción, el piso, los niveles del edificio, los ascensores y las amenidades marcadas | Todo lo del asesor y de la oficina que la ficha trae (nombre, teléfonos, correos, WhatsApp, foto, dirección de la oficina), las fotos y los planos |

Los teléfonos y correos escritos dentro de un texto libre (título o descripción) se borran al leer.

### RE/MAX Bolivia

**Base.** Su `robots.txt` dice `User-agent: *` / `Allow: /` y declara el sitemap. No se encontraron
términos de uso (ni en el sitio, ni en el sitemap, ni en el código de la página). El listado es la
página pública del buscador (`/search/venta`, `/search/alquiler`, `/search/anticretico`), sin clave ni
sesión: el sitio está hecho con Laravel e Inertia.js, que manda el estado de la página como JSON dentro
del HTML, y las páginas siguientes se piden como las pide el navegador (con las cabeceras de Inertia).
Antes de publicar se le escribe a RE/MAX Bolivia.

**Cómo se pide.** Un pedido por vez, con al menos 4 s entre pedidos (las páginas pesan unos 500 KB),
con el mismo User-Agent del programa. Un desafío anti-bot, un 403, un 429 o un `robots.txt` que
prohíbe detienen la corrida, que queda incompleta: no se reintenta un 429, no se cambia de User-Agent,
no se rotan IPs ni se usan navegadores.

| Se lee | Qué se guarda | Qué no se guarda nunca |
|---|---|---|
| **Listado** (una vez por día, todo el país, venta, alquiler y anticrético; unas 290 páginas) | Por lista blanca: precio pedido y moneda, la marca de precio oculto, operación, tipo, m² construidos y de terreno, dormitorios, baños, estado del aviso («Activa», «Vendida», «Alquilado», «Reserva»...), departamento, ciudad y zona, coordenada y calles (solo en privado), fecha de alta, oficina que publica (franquicia: id y nombre, el nombre solo en privado), el enlace a la ficha (el `slug`, que termina con el código MLS del aviso) y el tipo de cambio que muestra el portal (solo para auditar: nunca se usa para convertir) | Nombre, teléfono, correo, WhatsApp, matrícula, foto, id o código interno del asesor como datos aparte; el **código MLS** como campo aparte; fotos y videos (solo cuántos hay); cualquier campo nuevo que el portal agregue (se descarta y se cuenta) |
| **Ficha** (`/propiedad/{slug}`, la misma página que ve una persona; solo avisos de departamento o casa en condominio en venta, nuevos o cambiados, dentro de un corredor estudiado; hasta 100 por día, 4 s entre pedidos) | Por lista blanca: el **título** del aviso (el listado no lo trae: de él sale el nombre del edificio) y la descripción, sin teléfonos, correos ni enlaces (los dos solo en privado), el estado del aviso, el id de proyecto del portal y las amenidades marcadas del edificio o la unidad | Todo lo del asesor que la ficha trae (nombre, teléfono, correo, WhatsApp, matrícula, foto, código interno), las fotos y videos, el tipo y las fechas del contrato con el asesor; cualquier campo nuevo (se descarta y solo se cuenta su nombre) |

El enlace a la ficha de RE/MAX (`https://remax.bo/propiedad/{slug}`) termina con el código MLS del
aviso, que empieza con el código interno del asesor en el portal: va dentro del enlace público, como lo
muestra el propio sitio, y nunca como dato aparte ni unido a un nombre. Se guardó por decisión explícita
(5-dic-2026) para que cada unidad enlace al aviso original, igual que en C21. Una unidad publicada en los
dos portales se cuenta una vez (`docs/metodo.md` §25).

De la ficha de RE/MAX solo llegan a lo público hechos derivados, con su fuente: el nombre del proyecto
que el título anuncia (y su clave normalizada), la etapa, la entrega anunciada y los pisos del edificio
cuando el título o la descripción los dicen. El título y la descripción enteros, nunca. Un mismo edificio
anunciado en C21 y en RE/MAX con el mismo nombre queda en un solo proyecto (`docs/metodo.md` §24.8).

### InfoCasas

Sus condiciones de uso prohíben copiar la información a otra página sin permiso escrito. **No se lee
nada.** Se le pide permiso por correo.

### UltraCasas

Respondió 403 a todo. Un 403 es un no: **no se lee nada**, no se insiste ni se evade; se le escribe.

### Banco Central de Bolivia

La serie diaria oficial del tipo de cambio, para pasar a dólares los precios en bolivianos. Un pedido
por día, respetando el `Crawl-delay` de su `robots.txt`.

### Municipio de Santa Cruz de la Sierra (normativa)

Los Tomos II y III del Código de Urbanismo y Obras, publicados en PDF en el sitio del municipio, para
el piloto de lote. Se bajaron **una vez** (2026-12-04), no se leen en las corridas y **no se guardan en
el repositorio** (son de terceros): cada regla de `config/normativa/` cita la URL, el artículo y la
página, y el YAML guarda el sha256 del PDF leído. Qué se verificó y qué no:
[docs/normativa.md](docs/normativa.md). No reemplaza una consulta al municipio.

## Qué se publica y qué nunca

| Se publica (página y datos públicos) | Solo en privado (nunca se publica) | Nunca se guarda |
|---|---|---|
| Precio pedido y moneda, tipo, m², dormitorios, etapa, zona y corredor | Coordenada exacta | Datos de asesores |
| Celda H3 de resolución 9 (unos 0,1 km²) en vez de la coordenada | Calle | Fotos |
| Fechas (alta en el portal, primera y última vez visto) | Título del aviso | Teléfonos y correos escritos en textos |
| El proyecto al que pertenece el aviso (nombre que anuncia, etapa y entrega con su fuente) | Descripción de la ficha | Campos que no están en la lista blanca |
| Cuántas oficinas publican un proyecto (el número) | Nombre de la oficina | |
| El enlace a la ficha original (sin números de teléfono en la dirección) | Precio que el portal oculta | |

Se respetan las marcas de C21: un precio que el portal oculta no se publica. Los agregados con menos de
5 avisos no se muestran.

## Unidades anunciadas, disponibilidad verificada y ventas confirmadas

Son tres cosas distintas y siempre se muestran por separado:

- **Unidades anunciadas.** Lo que dicen los avisos o el desarrollador. Cuenta avisos, no
  departamentos: dos unidades iguales del mismo edificio en dos avisos no se distinguen de una unidad
  publicada dos veces, y varias oficinas pueden publicar la misma unidad. **No es inventario.**
- **Disponibilidad verificada.** Avisos vistos en la última corrida completa. Dice que el aviso sigue
  publicado, no que la unidad siga a la venta.
- **Ventas confirmadas.** Solo con evidencia pública citada. Casi siempre está vacío, y la página lo
  dice. **La salida de un aviso no se cuenta como venta**: un aviso se da por retirado tras 3 corridas
  completas sin verlo, y eso solo dice que dejó de publicarse.

## Cómo pedir el retiro

**De un aviso.** Si publicaste un aviso (o sos el dueño del inmueble) y no querés que aparezca, escribí
a [nicolasmbast@gmail.com](mailto:nicolasmbast@gmail.com) con el enlace del aviso o su número. Se saca de la página y de los datos públicos
en la corrida siguiente a la respuesta, y no se vuelve a mostrar aunque siga publicado en el portal.

**De una fuente.** Si sos parte de un portal y no querés que se lea, escribí a [nicolasmbast@gmail.com](mailto:nicolasmbast@gmail.com). La
fuente pasa a «bloqueada» en `config/fuentes.yaml` (deja de leerse desde la corrida siguiente) y lo
derivado de ella se saca de la página y de los datos públicos.

**Un dato equivocado.** Si un proyecto aparece con un nombre, una etapa o una entrega que no
corresponde, escribí a [nicolasmbast@gmail.com](mailto:nicolasmbast@gmail.com) con la fuente correcta (la página del desarrollador, por
ejemplo). El registro curado (`config/proyectos.yaml`) manda sobre lo leído en los avisos.
