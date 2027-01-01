# Contrato de análisis de Coastal Fusion

## Referencia y alcance

El análisis consulta grabaciones, capturas compactas y series de campaña. Cada archivo se identifica por su contenido y declara la versión con la que se generó. Los valores ausentes se conservan como tales. Cada resultado derivado documenta las fuentes, el método y la población utilizados.

Abrir, filtrar o representar datos deja intactos los originales. Las consultas permiten comprobar las decisiones de seguimiento y volver a evaluar publicaciones con otros parámetros cuando se dispone de los estados necesarios.

## Contrato de lectura

- `SourceInfo` identifica el contenido por SHA-256, tipo, versión declarada, ámbitos, capacidades y unidades. El origen derivado registra huellas de los padres y un `Method` versionado. La huella identifica bytes y procedencia, sin implicar equivalencia científica entre ficheros distintos. Un archivo movido conserva su identidad.
- `Scope` separa fuente, escenario, condición, semilla, variante, política y ejecución. Una dimensión desconocida queda vacía. `Entity` añade clase e identificador original. TR001 puede repetirse en ejecuciones diferentes. No se infiere continuidad física a partir de ese código.
- `Query` usa segundos lógicos e intervalo cerrado. Alcance omitido incluye todos los ámbitos, conjunto vacío selecciona ninguno. La visibilidad, el color y el resaltado en pantalla no alteran la selección de cálculo.
- `Publication` conserva la rejilla y la precisión original. Una fila puede carecer de publicación y tener referencia, o viceversa. Una referencia vacía, cero confirmadas, asignación vacía, cero y valor ausente son casos distintos. Solo se ofrecen estados, edades, eventos y asignaciones si existen. La disponibilidad de una columna no implica que exista valor en cada fila. No se interpolan instantes.
- `WorkControl` comunica completados, total opcional y etapa. Los controles son exclusivos de una solicitud. Si se cancela una consulta, falla la lectura o llega una respuesta de una consulta anterior, se mantiene el último resultado válido. La lectura temporal de resultados no autoriza la publicación de un resultado parcial.

### Fuentes disponibles y alcance de cada consulta

| Entrada | Lectura | Límite de interpretación |
|---|---|---|
| Escenario JSON | `ScenarioSource(path)` ofrece los objetos y sensores declarados y una copia de la configuración | Describe la situación nominal. La trayectoria simulada requiere evidencia registrada. |
| Grabación SQLite de esquema 3 | `RecordingSource(path, variant=...)` abre una variante terminada. Identifica ejecuciones, publicaciones, estados de trazas y referencias, informes, eventos y disponibilidad de cinta según el contenido | Las edades por traza pueden faltar. La tabla de evaluación de campaña no guarda el mapa de correspondencias originales. Una cinta disponible por sí sola no acredita una reproducción equivalente. |
| [Captura compacta CFC](COMPACT.md) | `CompactSource(path)` permite consultar estados, referencias, parejas y edades conservadas por publicación | No contiene los mensajes originales, las covarianzas completas ni la secuencia de incorporaciones entre publicaciones. Para investigar esas decisiones se precisa una grabación detallada. |
| Serie de lote y resumen | `analyze_batch(series, summary).source` ofrece la rejilla, correspondencias originales, identificadores, GOSPA y medias de edad con sus indicadores | Las columnas guardadas no permiten reconstruir posiciones individuales. Cada pareja va de identificador de referencia a número de traza. |
| Tablas estadísticas | `StatisticsSource(analysis, filename)` recorre las filas producidas a partir del lote validado. `verify_table(path)` contrasta cabecera, filas, celdas vacías y valores | Se conserva el soporte original. Filtrar filas del resumen deja intactos sus denominadores. En comparaciones pareadas, variante de referencia y sentido de la diferencia forman parte de la identidad. |

El siguiente ejemplo consulta una grabación cerrada por ejecución e intervalo de tiempo lógico.

```python
from coastal_fusion.analysis_contracts import Capability, Entity, Query
from coastal_fusion.analysis_sources import states
from coastal_fusion.recording_source import RecordingSource

with RecordingSource(path, variant=variant_id) as source:
    source.info.require(Capability.TRACK_STATES)
    scope = next(s for s in source.info.scopes if s.execution == execution_id)
    window = Query(frozenset({scope}), start=start_s, end=end_s)
    selected = {Entity(scope, "track", key) for key in track_ids}
    for sample in states(source, window, entities=selected):
        consume(sample.entity, sample.time, sample.state)
```

`states` recorre la selección en una sola pasada y devuelve solo los estados presentes. Para inspeccionar huecos y contribuyentes se recorre `source.publications(window)`. Para admitir varias ejecuciones se incluyen sus ámbitos y se construyen las claves en cada uno. Una capacidad es una condición necesaria de la fuente. Toda operación comprueba además la disponibilidad por ámbito e instante. Si coexisten órdenes de GOSPA distintos, consultar `gospa_parameters(scope)` antes de asignar unidades o combinar datos.

### Integridad y ciclo de vida

- El índice CSV se construye durante la validación en memoria, con un desplazamiento por bloque de escenario, condición y semilla. Cada consulta visita una vez cada bloque elegido. La huella incluye la serie y el resumen. Se verifica la huella registrada de la serie si consta. La existencia de una huella calculada localmente no certifica por sí sola el origen de un lote. Para contrastes entre archivos se requiere comprobar su procedencia y la coincidencia del contexto e instantes.
- Una grabación cerrada sin diario se abre en modo de lectura inmutable. Con WAL se copian la base y el diario en un directorio temporal privado y se reconstruye allí el índice auxiliar. Un WAL vacío no añade contenido a la identidad. Un diario de reversión pendiente impide la apertura. Coordinar la lectura con el escritor si sigue en funcionamiento. Los controles de revisión por identidad de archivo, tamaño y fecha detectan cambios ordinarios y no sustituyen al contraste de huellas.
- Las consultas son iteradores. Consumirlos dentro de la vida de la fuente. El cliente que materializa un resultado debe esperar al final de la consulta y comprobar la revisión vigente antes de sustituir la vista. Las lecturas de análisis no escriben cachés en los originales. Las ventanas asociadas a una copia temporal se cierran antes de liberarla.
- La aplicación valida cada nueva fuente en un hilo de trabajo. Los historiales y páginas emplean una conexión independiente y solicitudes revisables por panel y clase de consulta. Los identificadores de solicitud deben ser únicos entre paneles que compartan el mismo receptor. Las cargas de lotes y las exportaciones tienen progreso por etapa y cancelación cooperativa. Tras la publicación final de una exportación, la cancelación deja de ser efectiva.

## Convenciones científicas

Se conserva la configuración registrada. La referencia de contraste es c = 100 m, p = 2, α = 2. Los nuevos cálculos exigen parámetros finitos, c > 0, p ≥ 1 y 0 < α ≤ 2. La unidad del total es m y la de los costes es m^p. La descomposición aditiva por localización, omisiones y falsas se usa con α = 2. Mantener separadas las siguientes operaciones y etiquetar cada salida con método, parámetros, alcance y población.

1. **Lectura original.** Resultado y correspondencias almacenados a cada instante. Conservar empates tal como constan.
2. **Atribución.** Conservar la asignación completa. Para α = 2 una omisión cuesta c^p/2 y una pareja válida aporta su distancia elevada a p si se conoce. Las estimaciones sin pareja forman un residual global. No se reparte el total ni se inventan distancias individuales a partir de la suma.
3. **Subconjunto.** En la interfaz, marcar los objetos que se quieren incluir. Fijar primero la cohorte con las parejas válidas de la evaluación completa original. Retirar las referencias excluidas y solo sus estimaciones válidamente asociadas. Mantener las falsas residuales. Resolver de nuevo con los estados y parámetros declarados. Mostrar tamaños antes y después y residuales. Una población elegida que en t esté vacía sigue siendo evaluable frente al residual. Al desmarcar todos los objetos, la interfaz impide iniciar el cálculo.
4. **Sensibilidad.** Misma población completa y nuevo corte como primera comparación. La API también permite variar p y α con las evidencias necesarias. No cambiar retrospectivamente la correspondencia que define la serie de AoI por objeto.

Para AoI conservar los modos de traza y publicación originales. La disponibilidad original por atributo es el indicador de existencia de una edad media en la publicación. Distingue los objetos elegibles, emparejados, disponibles, sin pareja y sin atributo. Una referencia elegible presente contribuye al denominador de disponibilidad aunque no tenga pareja. Solo aporta edad si tiene pareja confirmada y atributo válido. Una ausencia no tiene edad cero. Tiempos de observación, recepción, incorporación y publicación tienen semánticas distintas.

| Estimador | Unidad con peso 1 | Soporte |
|---|---|---|
| Instantáneo | Traza u objeto elegible con valor | Publicación t y atributo conocidos |
| Vida media por traza | Una media por vida válida | Publicaciones válidas de cada vida |
| Agrupado por observación | Par elemento-publicación | Todos los pares válidos |
| Temporal discreto | Media válida de cada publicación | Rejilla registrada, sin imputar ausencias |
| Monte Carlo | Resumen de una semilla válida | Escenario, condición y variante comunes |
| Pareado | Diferencia dentro de semilla | Instantes comunes válidos, variante menos referencia |
| Serie entre ejecuciones | Un valor por semilla válida en t | n específico de cada t |

Ejemplo con A = (1, 3) y B = (9, ausente). Por par se obtiene 13/3 s, por vida 5,5 s y por publicación 4 s. Una ponderación por duración requiere un método explícito. Los resúmenes entre semillas o diferencias utilizan la desviación típica muestral y el intervalo bilateral de Student al 95 %. Una sola semilla aporta una descripción sin intervalo. Los percentiles de dispersión y el intervalo de incertidumbre de la media se distinguen. Cada método declara población, granularidad, ausencias, secuencia de agregación, ponderación, parámetros y dimensiones de agrupación compatibles, incluidas política, variante, condición, ejecución, fuente y objeto.

## Comprobación de los resultados

| Evidencia | Criterio |
|---|---|
| `tests/scientific_cases.py` | Comprobar las publicaciones de escenarios controlados con los mismos parámetros y entradas. Evaluar las decisiones y magnitudes científicas por separado de los identificadores técnicos de ejecución y del reloj de recepción. |
| `tests/analysis/test_analysis_contracts.py` | IDs homónimos aislados, 1.500 ámbitos, cero, vacío, ausencia, pesos, intervalo y cancelación al verificar huellas. |
| `tests/recording_factory.py` y `tests/batch_statistics_factory.py` | Lectura compatible con esquema 3, ejecuciones, referencias opcionales, variantes, ausencias y pares conocidos sin depender de un escenario real. |
| Pruebas de oráculos en `tests/tracking` | Conservar publicación y edades por fuente, GOSPA y detección de alteración científica. |
| Datos de otras ejecuciones | Lectura sin escritura. Comparar valores y banderas por publicación y las cuatro tablas exportadas. Separar coincidencia de entradas, igualdad de métricas y disponibilidad efectiva de estados. |
| Robustez | Ante archivo incompatible, fila inválida, cancelación, cierre o cambio de panel se conserva la última vista válida. La elección de elementos no limita la población a las filas visibles. |

## De la consulta a la figura

Las [métricas posteriores a la captura](POSTHOC_ANALYSIS.md) conservan la definición de la población, la condición de saturación, los empates y la distinción entre ausencia y conjunto vacío. En el [espacio de análisis](STUDY_WORKSPACE.md) se pueden combinar series individuales y agregadas. Ocultar una serie, resaltarla o vincular las escalas modifica la vista y conserva la selección utilizada para los cálculos.

El [compositor](FIGURE_COMPOSER.md) y los [mapas de publicación](FIGURE_MAPS.md) trabajan con una copia de la configuración aplicada. Los intervalos de cálculo y visualización se guardan por separado. El [CSV y la receta](FIGURE_FORMATS.md) identifican muestras, ausencias, soportes y fuentes. Una discrepancia en la identidad o en la proyección científica impide aceptar la regeneración. La programación nominal, la referencia grabada y los estados publicados tienen procedencias diferentes.

La [captura compacta](COMPACT.md) conserva estados por publicación. Si un lote incluye además grabaciones completas, cada combinación de adquisición y variante debe contribuir una sola vez a la población que se compara.
