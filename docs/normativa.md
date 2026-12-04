# Normativa del piloto de lote

> **No reemplaza una consulta al municipio ni un estudio de suelo.** Es un piloto: un volumen
> simplificado con reglas citadas y supuestos visibles, para comparar lotes y configuraciones, no para
> aprobar un proyecto.

## De dónde sale

El **Código de Urbanismo y Obras** del Gobierno Autónomo Municipal de Santa Cruz de la Sierra (texto
ordenado hasta la Ley Autonómica Municipal 1869/2026), en el sitio del municipio:

| Documento | URL | PDF | sha256 |
|---|---|---|---|
| Tomo II (usos y fraccionamiento) | <https://www.gmsantacruz.gob.bo/pdf/Codigo_de_Urbanismo_y_Obras_TOMO_II.pdf> | 63 páginas, creado el 2026-04-29 | `afb4146d…d325c228` |
| Tomo III (edificación) | <https://www.gmsantacruz.gob.bo/pdf/Codigo_de_Urbanismo_y_Obras_TOMO_III.pdf> | 309 páginas, creado el 2026-04-30 | `9e30c647…7c3a4ffc0928` |

Los PDF **no se guardan en el repo** (son de terceros): cada regla cita el documento, el artículo y la
página del PDF (y la impresa cuando no coincide: en el Tomo II la impresa es la del PDF menos 1). El
sha256 completo de cada uno está en los YAML. Se bajaron una vez, el 2026-12-04, y se leyeron con
`pypdf`; los cuadros de cada zona (arts. 432 y 434) son **imágenes** dentro del PDF y se leyeron
mirándolas.

Las reglas están en `config/normativa/<zona>.yaml`, con un esquema Pydantic (`src/atlas/normativa.py`):
valor, unidad, fuentes (documento, artículo, página del PDF), `verificado_el` y
`estado: verificado | por_verificar`. El esquema rechaza una regla verificada sin valor, sin fecha o sin
cita; una por verificar con valor tiene que decir que es un supuesto; y el cálculo solo arranca si todas
las reglas que usa están verificadas y son números.

## Las dos zonas cargadas

Se eligieron dos **fajas** porque el texto del Código las define por el frente del lote (Tomo II,
art. 220), sin depender de un plano:

| Zona | Corredor del Atlas | Qué lotes | IA |
|---|---|---|---|
| `f1-segundo-anillo`: F1, faja perimetral de uso mixto del 2.º anillo | Equipetrol | Con frente al 2.º anillo, a cualquiera de los dos lados (art. 220, inc. 1) | 12 |
| `f3-cristo-redentor`: F3, faja de uso mixto de alta densidad | Zona Norte | Con frente a la Av. Cristo Redentor entre el 2.º y el 8.º anillo (art. 220, inc. 3) | 14 |

Un lote del interior de Equipetrol, o con frente al 3.er o al 4.º anillo, es **otra zona** (Z4.1, F4,
F2.1 o F3) y no está cargado. No se encontró una ley municipal propia de Equipetrol posterior al texto
ordenado; las leyes que lo modificaron antes ya están dentro del texto, y no se leyeron por separado.

## Qué está verificado (2026-12-04)

En las dos zonas, salvo donde se indica:

| Regla | F1 | F3 | Fuente (Tomo III salvo que diga otra cosa) |
|---|---|---|---|
| Uso de suelo | mixto | mixto | art. 432 (F1) / 434 (F3), p. 59 / 69; Tomo II art. 316, p. 41 (impresa 40) |
| Índice de aprovechamiento | 12 | 14 (10 fuera del 8.º anillo) | arts. 432 / 434; art. 413, p. 25 |
| Qué computa en el IA | superficie útil y áreas comunes cerradas; no balcones, circulación común cerrada, ascensores, subsuelo ni parqueos | igual | art. 414, p. 28 |
| Condición de servicios básicos | — | previa verificación de agua, alcantarillado, electricidad y pavimento | art. 413, nota 2, p. 26 |
| Retiro frontal obligatorio (niveles 1 y 2) | 5 m | 5 m | arts. 432 / 434; art. 382, inc. 2, p. 11 |
| Línea máxima de construcción (nivel 3 en adelante) | 3 m | 3 m | arts. 432 / 434; art. 406, inc. 1, p. 21 |
| Esquina: el retiro frontal va en cada frente | sí | sí | art. 383, inc. 3, p. 11 |
| Niveles del basamento | 6 | 6 | arts. 432 / 434; art. 410, p. 23 |
| Altura de piso a piso | 3,40 m | 3,40 m | arts. 432 / 434 |
| Apoyo a colindancias hasta el basamento | 70 % | 70 % | arts. 432 / 434; art. 410, p. 23; art. 404, inc. 3, p. 21 |
| Apoyo del subsuelo | 100 % | 100 % | art. 404, inc. 1, p. 20 |
| Retiro de patio de 1.ª / 2.ª / 3.ª categoría hasta el basamento | 3,50 / 3,00 / 2,00 m | igual | arts. 432 / 434; arts. 452 (p. 90), 455 y 458 (p. 91); categorías en art. 442, p. 85 |
| Incremento del retiro por nivel de torre | 0,25 / 0,20 / 0,15 m | igual | ídem |
| Altura máxima | la definen el IA y los retiros | igual | arts. 432 / 434; art. 413, p. 25; art. 408, p. 22 |
| Certificación de altura de la DGAC | UV 6, 7 y 8 frentistas al 2.º anillo | — | cuadro F1, p. 59 |
| Factor de ocupación del suelo | el cuadro no lo fija | igual | art. 401, p. 20 |
| Incentivo ecosostenible (suma al IA) | 30 % | 20 % | arts. 432 / 434; art. 356, incs. 5 y 6, p. 5 |
| Volumen adicional en la cubierta | 50 % de la cubierta | igual | art. 615, inc. 5, p. 140 |
| Superficie / frente mínimos | 450 m² / 10 m | 1.000 m² / — | Tomo II, art. 311, p. 37 (impresa 36) / p. 38 (impresa 37) |
| Superficie / frente mínimos en esquina | 600 m² / 15 m | — | Tomo II, art. 311, p. 37 |
| Estacionamientos | 1 por depto. de más de 80 m²; 1 cada 4 (o fracción) de los de menos; +15 % de visitas | igual | art. 539, p. 114 |
| Módulo por plaza (con circulación) | 25 m² | 25 m² | art. 531, inc. 10, p. 109 |
| Área de uso colectivo con más de 20 unidades | 7 % del terreno | igual | art. 615, inc. 2, p. 140 |

## Qué queda por verificar

| Regla | Por qué | Qué hace el cálculo |
|---|---|---|
| Desde qué nivel se cuenta el «N.º nivel torre» | El cuadro escribe «3,50 + (0,25 × N.º nivel torre)» y no dice si es el nivel dentro de la torre o el del edificio | Cuenta desde 1 en el primer nivel sobre el basamento (si fuera el del edificio, los retiros serían mayores y la torre más chica) |
| Departamentos de 80 m² exactos | El art. 539 dice «más de 80» y «menores a 80» | 1 plaza por departamento (supuesto conservador) |
| Redondeo de las visitas | El art. 539 no lo dice | Hacia arriba |
| Frente mínimo de F3 | El art. 311 solo fija la superficie para F3 | Sin aviso de frente |
| Si un lote concreto es F1 o F3 | El límite exacto está en el plano de zonificación del Plan de Ordenamiento, que **no está en texto** (Tomo II, arts. 209 y 220, p. 9, impresa 8; Tomo III, art. 409, p. 22) | Se supone que el lote tiene frente a la vía de la faja |
| Reglamento de Edificios Ecosostenibles | No se leyó | El incentivo solo se aplica si se pide (`--ecosostenible`) |
| Certificación de la DGAC (F1) | El piloto no sabe en qué UV está el lote | Lo avisa; no limita la altura |

## Lo que el piloto no modela

Lotes irregulares (solo rectángulos), retiros por servidumbres o ensanches de vía, el volumen adicional en
la cubierta, subsuelos (los estacionamientos se suman como m² construidos), ochavas de esquina, la
altura que pueda fijar la DGAC, y cualquier norma que no esté en los dos tomos (ambiental, de
bomberos, de accesibilidad). Las fórmulas exactas están en `docs/metodo.md` §22.
