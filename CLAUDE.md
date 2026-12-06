# Atlas del Suelo: reglas del repositorio

Captura diaria de avisos inmobiliarios públicos de Bolivia. Este repositorio es **público**: el
código, los issues y los logs de Actions los puede leer cualquiera. Todo se escribe en español.

## Reglas duras

1. **No se evade nada.** Un desafío anti-bot, un CAPTCHA, un 403 o un `robots.txt` que prohíbe
   detienen la corrida (`bloqueada`). No se cambia el User-Agent para pasar, no se rotan IPs ni
   se usan navegadores automatizados para resolver desafíos. Un bloqueo es un «no» hasta hablar
   con el portal.
2. **Lista blanca.** De cada aviso pasa solo lo que está en la lista (`LISTA_BLANCA` en
   `src/atlas/c21.py` y en `src/atlas/remax.py`). Un campo nuevo se descarta y se cuenta en `campos_descartados`. Agregar
   un campo a la lista es una decisión explícita, con motivo, nunca para «ver qué trae».
3. **Nada personal.** Nunca se guardan nombre, teléfono, correo, WhatsApp, foto ni id de asesores.
   En RE/MAX tampoco el código MLS como campo aparte (lleva el código interno del asesor); el slug sí
   se guarda, porque es el enlace público a la ficha (decisión del 5-dic-2026).
   Los teléfonos y correos dentro de textos libres se quitan al leer (`sin_contactos`).
4. **Nunca imprimir el crudo.** Ni en logs, ni en el resumen del job, ni como artefacto de Actions,
   ni en un issue. Se imprimen conteos, códigos HTTP y cabeceras (`server`, `cf-ray`, `content-type`).
5. **Fixtures sintéticos.** Ninguna respuesta real de un portal va a `tests/` ni a un commit. Los
   datos de prueba se inventan (`tests/c21_falso.py`, `tests/remax_falso.py`) con la forma observada.
6. **Pedidos medidos.** Un pedido por vez, con al menos 3 s entre pedidos en las corridas y 2 s en
   las pruebas a mano. Las pruebas automáticas no salen a la red (guardián en `tests/conftest.py`).
7. **Fuentes según el catálogo.** Solo se lee lo que `config/fuentes.yaml` marca `activa`, comprobado
   y con lector. InfoCasas y UltraCasas están bloqueadas: no se tocan sin permiso escrito.
8. **Nada de empresas ajenas.** Ni datos, ni código, ni nombres de clientes o empleadores del autor.
9. **Una vez publicado, nunca se empuja a `main` sin PR.** CI (ruff, formato, mypy estricto, pytest)
   tiene que estar en verde.

## Cómo se trabaja

- Python 3.12, paquete `atlas` en `src/atlas/`; todo corre con `atlas <comando>` (no hay `make`).
- Verificar antes de commitear: `ruff check .`, `ruff format --check .`, `mypy`, `pytest`.
- Versiones fijadas con `==` en `pyproject.toml`. Archivos con fin de línea LF.
- Lo capturado vive en el repo privado `atlas-del-suelo-crudo`, nunca aquí (`.gitignore` lo excluye).
  Lo normalizado vive en el repo `atlas-del-suelo-datos` (privado hoy, público en la etapa 4). Solo el
  workflow empuja a esos dos.
- Coordenada exacta, calle, título libre, precio oculto y nombre de oficina van solo en
  `versiones_privadas`, que se escribe en el repo del crudo (`--privado`), **nunca** en el de datos.
  Ninguna capa del repo de datos lleva esas columnas (ver `docs/metodo.md` §8).
- La descripción de las fichas (`atlas fichas`) va solo a `fichas/` del repo del crudo, con su propia
  lista blanca (`CAMPOS_ENTIDAD`, `AMENIDADES` en `src/atlas/fichas.py`): la ficha trae nombre, teléfonos,
  correos y foto del asesor y de la oficina, y nada de eso pasa. Tope diario y ≥ 3 s entre pedidos; no
  se piden `/ft/`, `/ds/`, `/pdf/` ni `/fichaTecnica` (`docs/metodo.md` §19).
- Fichas de RE/MAX (`atlas fichas --portal remax`, `src/atlas/fichas_remax.py`): además el **título**, que
  su listado no trae; también solo en `fichas/` del crudo. Lista blanca de `props.listing` (`title`,
  descripciones, estado, `project_id`, `AMENIDADES`); `CAMPOS_CONOCIDOS` es lo visto, y un campo nuevo se
  descarta y se cuenta. Tope de 100 por día, ≥ 4 s, un 429 detiene. Un slug que no existe redirige a
  **otro aviso**: se acepta la ficha solo si `listing.id` es el pedido (`docs/metodo.md` §24.8).
- `atlas.json` (`atlas exportar-web`, `src/atlas/web.py`) es público: contrato versión 1 en el modelo
  `AtlasWeb`, que solo puede **agregar** claves. Si cambia, regenerar el esquema con
  `atlas exportar-web --esquema docs/atlas-web.schema.json` y el ejemplo con
  `atlas exportar-web --ejemplo --salida outputs/web/atlas-ejemplo.json` (las pruebas comparan los dos).
  El `atlas.json` real nunca va a un commit de este repo; se publica solo si la variable de repo
  `PUBLICAR_WEB` vale `true`, al repo de datos, nunca como artefacto ni Release.
- Para mirar el crudo a mano en Windows, `python -X utf8`: sin eso la consola muestra «ó» como «�».
- Método y criterios de completitud: `docs/metodo.md`.
- Extras: `pip install -e .` es la captura; `.[derivar]` agrega DuckDB, `.[llm]` el SDK de Anthropic,
  `.[app]` Streamlit, pydeck y pandas, `.[lote]` el método residual y el atraso de obra; `.[dev]` trae
  todo. Las pruebas nunca llaman a un LLM real
  (`conftest.py` borra `ANTHROPIC_API_KEY`): el lector por omisión es el simulado.
- La base local de `atlas derivar` (sin `--publico`) lleva columnas privadas: nunca va a un commit, a
  `tests/` ni a una captura commiteada. Fixtures de derivadas: `tests/datos_falsos.py`.
- **Piloto de lote** (`docs/metodo.md` §22, `docs/normativa.md`). La normativa está en
  `config/normativa/<zona>.yaml`: **nunca una cifra normativa sin artículo y página**; lo que no tiene
  cita exacta va `por_verificar` y, si el cálculo le pone un valor, la nota dice que es un supuesto. Los
  PDF del municipio no se commitean (se citan con URL, página y sha256). Los lotes de ejemplo son
  hipotéticos (nunca un aviso ni un terreno real). El extra `.[lote]` trae `factibilidad-inmobiliaria`
  y `control-obra` **fijados a un commit** (`residual.COMMIT_*` y `pyproject.toml` tienen que coincidir;
  una prueba lo comprueba); no se copia su código, se adapta (`residual.py`). Solo el paso de publicación
  del workflow diario lo instala. Si cambia algo del lote, regenerar el ejemplo y el esquema.

## Comandos

`humo`, `capturar`, `estado-hoy`, `normalizar`, `tipo-cambio`, `fichas` (solo con el extra base),
`derivar`, `corredores-borrador`, `exportar-web` (con el extra `derivar`; con `lote`, suma las claves
del piloto) y `cobertura` (con el extra `derivar`), y `lote` (con el extra `lote`). Ver el README.

**Cobertura** (`docs/metodo.md` §23): las cifras oficiales y gremiales van a mano en
`config/cobertura.yaml`, cada una con hoja y celda o página, fecha de consulta y estado (`verificado`
solo si se leyó en el documento original). **Nunca una cifra reconstruida** de datos que el INE no
publica. La salida es una razón de orden de magnitud, nunca un «porcentaje de cobertura».

## Esquema de `datos.duckdb` (`atlas derivar`, `VERSION_ESQUEMA = 1`)

Se recalcula entera en cada corrida (`docs/metodo.md` §11–16). Las columnas marcadas *(privada)* no
existen en la versión `--publico`.

**`avisos_actuales`** (una fila por aviso, clave `portal, id_aviso`)

| Grupo | Columnas |
|---|---|
| Identidad | `portal`, `id_aviso`, `url` |
| Ciclo | `estado` (`activo`, `ausente`, `retirado`), `primera_vez`, `ultima_vez`, `dias_visto`, `en_ultima_completa`, `completas_sin_ver`, `fecha_retiro`, `fecha_version` |
| Inmueble | `operacion`, `tipo`, `tipo_portal`, `m2_construidos`, `m2_terreno`, `m2_base`, `banos`, `estacionamientos`, `fecha_alta_portal`, `fecha_modificacion_portal`, `id_oficina` |
| Lugar | `departamento`, `municipio`, `zona`, `corredor`, `corredor_por` (`poligono`, `etiqueta`), `h3_9`, `calidad_geo`, `coordenada_util`, `motivo_coordenada` (`compartida_por_oficinas`, `varias_zonas`, `sin_coordenada`, `baja_precision`…), `avisos_en_coordenada`, `oficinas_en_coordenada` |
| Precio | `precio`, `moneda`, `precio_oculto`, `fecha_tc`, `bob_por_usd`, `precio_usd`, `usd_m2` |
| Dormitorios | `dormitorios_portal`, `dormitorios` (corregido; 0 = monoambiente), `categoria_dormitorios` (`mono`, `1`, `2`, `3`, `4+`), `dormitorios_por` (`regla`, `portal`, `modelo`), `varias_tipologias` |
| Título y ficha | `etapa` (`preventa`, `en_obra`, `a_estrenar`, `usado`), `etapa_por`, `entrega_anio`, `entrega_mes`, `entrega_por`, `pisos` (del edificio), `pisos_por`, `ficha_fecha`, `nombre_por` (los `_por`: `regla` = título, `ficha` = descripción o dato de la ficha, `modelo`), `extraido_por` (`regla`, `modelo`, `simulado`), `lectura_pendiente` |
| Calidad | `bandera_moneda_dudosa`, `bandera_terreno_usd_m2`, `bandera_usd_m2_fuera_de_rango`, `bandera_salto_absurdo`, `bandera_no_disponible` (el portal lo marca vendido, alquilado o reservado), `apto_agregados` |
| Dos portales | `posible_duplicado` (la misma unidad está en otro portal), `duplicado_de` (`portal:id_aviso` del aviso que cuenta, o nulo si este es el que cuenta o no tiene par; `docs/metodo.md` §25) |
| Proyecto | `id_proyecto`, `motivo_union`, `motivo_sin_asignar` (`sin_nombre`, `coordenada_sospechosa`, `no_es_candidato`, `duplicado_entre_portales`, `separado_por_registro`) |
| *(privada)* | `lat`, `lon`, `calle`, `encabezado`, `precio_portal`, `nombre_oficina`, `nombre_extraido`, `nombre_norm` |

**`episodios`**: `portal`, `id_aviso`, `episodio`, `inicio`, `fin`, `dias_visto`, `retirado`,
`fecha_retiro`. Un episodio se corta tras 3 corridas completas sin ver el aviso.

**`historial_precios`**: `portal`, `id_aviso`, `fecha`, `precio`, `moneda`, `precio_anterior`,
`moneda_anterior`, `evento` (`primero`, `baja`, `sube`, `salto_absurdo`, `cambio_moneda`, `oculto`,
`visible`), `variacion_pct`, `bob_por_usd`, `precio_usd`, `usd_m2`, `precio_plausible` (USD/m² en 250–6.000;
nulo si no es venta de algo construido).

**`proyectos`** (clave `id_proyecto`: `p-…` automático, `r-<id>` del registro): `nombre`,
`nombre_norm`, `origen` (`automatico`, `registro`), `corredor`, `etapa`, `etapa_fuente` (`encabezado`, `ficha`,
`registro`, `modelo`; igual `entrega_fuente` y `pisos_fuente`), `etapa_url`,
`entrega_anio`, `entrega_mes`, `entrega_fuente`, `entrega_url`, `entrega_avisos`, `pisos`, `pisos_fuente`,
`unidades_totales`, `registro_fecha`, `tipologias`, `n_mono`, `n_1d`, `n_2d`, `n_3d`, `n_4d_mas`,
`n_dorm_sin_dato`, `m2_min`, `m2_max`, `usd_m2_mediana`, `usd_m2_min`, `usd_m2_max`, `precio_usd_min`,
`precio_usd_max`, `n_precios`, `unidades_anunciadas`, `unidades_disponibles`, `unidades_activas`,
`primera_vez`, `ultima_vez`, `oficinas` (ids), `n_oficinas`, `nombre_repetido_lejos`, `h3_9`,
`url_ejemplo`; *(privadas)* `lat`, `lon`, `nombres_oficinas`. Unidades anunciadas no es inventario.

**`unidades_proyecto`**: `id_proyecto`, `portal`, `id_aviso`, `motivo_union` (`nombre`, `oficina`,
`registro`), `estado`, `en_ultima_completa`, `categoria_dormitorios`, `m2_construidos`, `precio`,
`moneda`, `precio_usd`, `usd_m2`, `apto_agregados`, `etapa`, `id_oficina`, `primera_vez`, `ultima_vez`,
`url`.

**`oferta_corredor_mes`**: `corredor`, `mes` (`AAAA-MM`), `operacion`, `tipo`, `dormitorios` (o
`todos`), `etapa` (o `todas`), `n_avisos`, `n` (aptos), `participacion`, `oculto` (n < 5),
`usd_m2_mediana`, `usd_m2_p10`, `usd_m2_p90`, `precio_usd_mediana`, `m2_mediana`, `fecha_corte`. Con
`oculto` las cifras son nulas. No cuentan los avisos con `duplicado_de` ni con `bandera_no_disponible`.

**`meta`** (`clave`, `valor`): `fecha_datos`, `ultima_corrida_completa`, `version_esquema`,
`version_codigo`, `version_reglas`, `version_prompt`, `receta_hash`, `lector`, `publico`, `fuente`,
`aviso`, `tipo_cambio_fecha`, `tipo_cambio_bob_por_usd`, `tipo_cambio_fuente`, `corredores`,
`n_minimo_agregados`, `corridas_para_retiro`, `recetas` (huella de cada portal), `portales`,
`duplicados_entre_portales`, `duplicados_umbrales`.
