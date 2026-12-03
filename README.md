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
alquiler), la sanea con una lista blanca y la guarda en un repositorio privado del crudo:

- `crudo/portal=c21/fecha=AAAA-MM-DD/avisos.jsonl.zst`: un aviso saneado por línea;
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

Todavía no se publican datos: la agrupación en proyectos, las derivadas y el explorador son etapas
siguientes. Cómo se recorre el portal, cuándo una corrida cuenta como completa y cómo se normaliza:
[docs/metodo.md](docs/metodo.md).

```
atlas humo                                    # dos pedidos: ¿el runner llega a C21 sin desafío?
atlas capturar --portal c21 --salida <dir>    # la captura del día
atlas estado-hoy --portal c21 --salida <dir>  # completa | incompleta | falta (para la repesca)
atlas normalizar --crudo <dir> --datos <dir> --privado <dir>  # lo pendiente; --desde reconstruye
atlas tipo-cambio --datos <dir>               # serie del BCB; --html <archivo> lee una página guardada
```

## Qué se guarda y qué nunca

| Se guarda | Nunca se guarda |
|---|---|
| Precio pedido y moneda, tipo de operación y de inmueble, m², dormitorios, baños, estacionamientos | Nombre, teléfono, correo, WhatsApp, foto o id del asesor |
| Departamento, municipio, zona; calle y coordenada (solo en privado) | Fotos (solo se guarda cuántas tiene el aviso) |
| Fechas de alta y de modificación, estado del aviso | Teléfonos o correos escritos dentro del título: se borran al leer |
| Oficina que publica (persona jurídica) y enlace a la ficha original | Cualquier campo nuevo que el portal agregue: se descarta y se cuenta |
| Las marcas del portal de precio o calle ocultos, para respetarlas al publicar | |

El saneado es por **lista blanca**: pasa solo lo que está en la lista. Los registros de las
corridas (que en un repositorio público son públicos) muestran conteos, nunca avisos.

## Fuentes

| Fuente | Estado | Por qué |
|---|---|---|
| Century 21 Bolivia | Activa (publicación a confirmar con C21) | `robots.txt` permite el listado; JSON público sin clave |
| RE/MAX Bolivia | Pendiente | La API no está ubicada todavía |
| InfoCasas | Bloqueada | Sus condiciones prohíben copiar sin permiso escrito |
| UltraCasas | Bloqueada | Respondió 403: no se insiste |

El detalle, con la base legal y la fecha en que se comprobó, está en [config/fuentes.yaml](config/fuentes.yaml).
No se evade ningún bloqueo: un desafío anti-bot o un 403 detiene la corrida.

## Fuentes y retiro

Si sos parte de un portal o publicaste un aviso y querés que no se use, escribí a
<!-- contacto --> y se retira.

## Licencia

El código es MIT ([LICENSE](LICENSE)). Los datos no se publican todavía.
