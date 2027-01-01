# Evaluación de publicaciones archivadas

En la interfaz, **Objetos incluidos en el cálculo** es una selección inclusiva. En los ejemplos de la API, `ObjectSelection({obj}, exclude=True)` especifica el complemento. Para obtener la misma selección en la interfaz, desmarca solo ese objeto y conserva los demás. Consulta [las gráficas de grabación](STUDY_WORKSPACE.md) o [el análisis de campañas](CAMPAIGN_ANALYSIS.md).

La API de análisis permite obtener resultados derivados de las publicaciones registradas sin abrir la interfaz gráfica. Mantiene los valores y los indicadores de disponibilidad originales. El [contrato de análisis](ANALYSIS_CONTRACT.md) define las identidades y el soporte temporal.

## Elección de la fuente

| Entrada | Qué se puede obtener | Qué exige evidencia adicional |
|---|---|---|
| `analyze_batch(series, summary).source` | Columnas originales, parejas, coste de omisiones por objeto, cobertura, cambios de ID y variación de α a c y p fijos | Posiciones, identidad de cada falsa, edades individuales y cambios de población, c o p |
| `RecordingSource(path, variant=...)` | Estados guardados y edades. Si hay ambas poblaciones, evaluación espacial y nueva asignación completa | La asignación original en caso de empate requiere las parejas archivadas |
| `AlignedSource(recording, batch, batch_scope)` | Estados y parejas del CSV de la misma adquisición y variante. Conserva ambas huellas en `info.parents` | La evidencia agregada por sí sola no certifica dos capturas distintas |

La unión requiere una variante completada con una ejecución, ámbito compatible, las mismas configuraciones y huellas de mensajes, reloj y referencias. La condición ausente en la grabación se toma del ámbito explícito del lote tras verificarlo. Se cotejan tiempos, presencia, identificadores, recuentos, valores e indicadores. Un error invalida el resultado entero. Una coincidencia de nombres, semillas o rutas no basta. La firma de adquisición usa los metadatos declarados. La integridad de archivos que se vayan a emplear como evidencia se comprueba además con su manifiesto de confianza.

Las consultas admiten `Query` con ámbitos e intervalo cerrado y `WorkControl` con progreso y cancelación. Hay que consumir cada iterador hasta el final antes de aceptar sus resultados. Un error tardío puede señalar que una rejilla estaba incompleta, que cambió la fuente o que se canceló el trabajo. Mantener abierta la grabación durante la consulta. La unión indexa las filas CSV de una variante y del intervalo elegido. El proveedor de lote procesa por semilla.

## Uso en una aplicación

El llamante elige un ámbito de `batch.info.scopes` y los identificadores reales de objeto dentro del ámbito derivado. Esta función ilustra las dos operaciones sobre la misma publicación. Consume un solo flujo de estados y cierra su lectura al terminar.

```python
from coastal_fusion.analysis_alignment import AlignedSource
from coastal_fusion.analysis_contracts import Entity, Query
from coastal_fusion.posthoc import ObjectSelection, attribute, cohorts, parameter_grid, sensitivity
from coastal_fusion.posthoc_series import age_at, observations, original_observations
from coastal_fusion.posthoc_statistics import summarize
from coastal_fusion.recording_source import RecordingSource


def compare(path, batch, key, object_id, start, end, cutoffs, control):
    grid = parameter_grid(cutoffs=cutoffs)
    with RecordingSource(path, variant=key.variant, control=control) as archive:
        joined = AlignedSource(archive, batch, key)
        obj = Entity(joined.scope, "object", object_id)
        only = ObjectSelection({obj})
        without = ObjectSelection({obj}, exclude=True)
        for fixed in cohorts(joined, Query(start=start, end=end), control=control):
            yield (
                fixed.row.time,
                attribute(fixed, only),
                tuple(sensitivity(fixed, grid, control=control)),
                tuple(sensitivity(fixed, grid, selection=without, control=control)),
                age_at(fixed, kind="object", entities={obj}),
            )
```

Para reproducir una métrica guardada se puede consultar directamente la columna. El siguiente ejemplo exige variantes de un mismo diseño y una referencia común. Cada semilla aporta una diferencia media, con signo variante menos referencia. Una banda de percentiles describe la dispersión de esas diferencias.

```python
def paired_summary(batch, scopes, baseline, start, end, control):
    rows = original_observations(
        batch, ("gospa", "aoi_position_s", "availability_position"),
        Query(frozenset(scopes), start, end), control=control,
    )
    return summarize(rows, weighting="paired", baseline=baseline,
                     percentiles=(5, 50, 95), control=control)
```

Los resultados mantienen `Scope`, tiempo lógico, `Method` y datos por entidad. `observations(points, field)` proyecta series de `Evaluation`, `Attribution` o `AoIPoint`. Cada configuración de la rejilla tiene su propia serie. `Observation.record()` produce una fila serializable que incluye unidad, elegibilidad, causa de ausencia y contribuyentes cuando constan. Conservar también la procedencia de la fuente, la consulta y las estructuras de detalle para auditar cambios de pareja o examinar cada asignación. El filtrado de pantalla y el resaltado quedan fuera del cálculo.

## GOSPA

- El resultado publicado se lee directamente. Para contrastes, `cohorts` usa c y p de la ejecución y α = 2 en la correspondencia completa. Las grabaciones ordinarias con `cutoff` aplicaban ese α implícito. Se exige una pareja por referencia como máximo, sin repetir estimaciones. Si existen posiciones, se comprueba la optimalidad de las parejas conservadas. Sin ellas se validan los costes y límites comprobables. Cuando faltan parejas pero hay estados, el origen se marca `reconstructed`.
- `attribute` conserva la asignación. Cada objeto presente aporta dᵖ si tiene pareja o cᵖ/2 si se omite. La contribución de localización de una pareja sin posición es desconocida. Las falsas quedan en el residual global, con identificadores solo cuando se conocen. Elegir un objeto para atribución conserva el residual entero.
- `sensitivity` sin selección evalúa el conjunto completo. Con `ObjectSelection` usa la cohorte completa original fija y elimina las referencias excluidas y únicamente sus parejas válidas. Resuelve de nuevo para cada combinación. Las falsas residuales son elegibles y pueden convertirse en parejas. `changes` registra el ID anterior y el nuevo por objeto retenido, incluidas altas y pérdidas de pareja. `original_references`, `original_estimates`, `references`, `estimates` y `residual_ids` distinguen las poblaciones. Una selección vacía se rechaza. Si en un instante no queda ninguna referencia seleccionada, las estimaciones restantes se evalúan frente al vacío.
- `posthoc_gospa.evaluate` usa posiciones horizontales en metros, índices 0 y 2 del estado. Requiere c > 0, p ≥ 1 y 0 < α ≤ 2 finitos. Minimiza la suma de min(d,c)ᵖ sobre la inyección del conjunto menor en el mayor y añade |m−n| cᵖ/α. El total es la raíz p-ésima en m. Solo para α = 2 se exponen los tres costes aditivos en mᵖ y la tasa de emparejamiento. Las distancias d ≥ c saturan. El solutor de SciPy recibe filas y columnas en orden léxico de ID, sin alterar los costes para desempatar. Para la atribución se respeta el empate guardado aunque otra solución tenga otros componentes. El completado de una inyección saturada al comprobar parejas guardadas es contable.
- `alpha_only` ajusta la potencia del total registrado en |m−n| cᵖ (1/α nuevo − 1/α original). Si m = n el total permanece idéntico. Se rechazan resultados incompatibles con las cardinalidades y rangos sin precisión suficiente. El CSV no permite cambiar c o p ni resolver un subconjunto.
- La rejilla es el producto de los cortes, órdenes y valores de α elegidos. El evaluador también acepta tuplas de configuraciones concretas. Se usa aritmética de doble precisión y se rechazan potencias o costes irrepresentables. La matriz de asignación consume memoria proporcional al producto de ambas cardinalidades. La cancelación es cooperativa entre publicaciones y evaluaciones, sin interrupción interna de una llamada al solutor.

## Edades, disponibilidad y correspondencias

`aoi_at` recibe una publicación. `age_at` añade la procedencia y los parámetros de la cohorte a las vistas por objeto. Los atributos son `position`, `radar_position`, `ais_position`, `ais_identity` y `eoir_classification`. Mantener separadas tres lecturas.

| Modo | Población y resultado |
|---|---|
| `original` | Media registrada e indicador binario de que la publicación tiene alguna edad disponible. El recuento individual de posición conjunta solo se deduce si las banderas lo corroboran. |
| `track` | Trazas seleccionadas presentes. Por defecto todas las confirmadas, incluidas predichas y perdidas mientras sigan publicadas. El filtro `states` permite incluir expresamente candidatas. |
| `object` | Referencias seleccionadas presentes. Cada una aporta a lo sumo la edad de su pareja confirmada en ese instante. Se conserva el ID de la traza y su estado. Los cambios de parámetros de sensibilidad no afectan a la correspondencia. |

La media condicional usa las edades disponibles. Un cero observado cuenta. Una ausencia no se imputa. La cobertura por objeto divide emparejadas entre elegibles. La disponibilidad divide disponibles entre elegibles, incluidas las referencias sin pareja. Con denominador cero la proporción queda ausente. `availability_summary` distingue el promedio de proporciones válidas, la razón de sumas y la fracción de publicaciones con atributo. Los datos con cobertura pero sin edades conservan sus recuentos de parejas. Los orígenes por sensor deben poder identificarse a partir del soporte registrado o de un mapa explícito `sensor_kinds`.

`correspondence_events` detecta inicio, cambio, omisión, retorno y retorno con otro ID. Se introduce el periodo real de publicación. Una discontinuidad de reloj, publicación ausente o referencia ausente corta la continuidad. Las observaciones por objeto son discretas. Para trayectorias temporales de edad de trazas, `track_evolution` reutiliza `reconstruct_aoi` con las incorporaciones aceptadas y bajas reales de **una misma ejecución**, proporcionadas desde su inicio hasta el límite conocido. Admite la media de una selección de confirmadas o una traza individual con su etapa candidata. Las discontinuidades conservan puntos con tiempo repetido. Una recepción o una observación sin incorporación nunca autoriza un salto. Sin registro de eventos suficiente se usan los puntos publicados.

## Denominadores estadísticos

`summarize` consume bloques contiguos por fuente, escenario, condición y semilla. Cada métrica conserva definición y unidad. Las variantes, políticas y ejecuciones se mantienen separadas. `by_entity=True` añade agrupación local por objeto o vida. Una agrupación entre grabaciones requiere declarar el mapa de ámbitos a una huella común mediante `cohort` tras comprobar el diseño. No se agrupan identificadores locales homónimos de ejecuciones distintas.

| `weighting` | Unidad con peso uno |
|---|---|
| `instant` | Miembro elegible con valor en t |
| `observation` | Par miembro e instante con valor |
| `life` | Media válida de cada vida o entidad |
| `publication` | Media válida de cada instante registrado, sin interpolar ni ponderar por duración |
| `seed` | Media de las publicaciones válidas de una semilla |
| `seed_series` | Media de cada semilla válida en t |
| `paired` | Diferencia dentro de cada semilla sobre instantes comunes válidos |

Usar `observations(points, "age")` para valores individuales y `"mean"` para medias de publicación. Los campos `n` y `potential` se refieren a la última unidad de ponderación. `seed_samples` registra el soporte temporal de cada media o par. Las vistas por semilla dan desviación muestral e IC bilateral de Student al 95 % a partir de dos unidades válidas. Los intervalos son individuales o puntuales, sin corrección simultánea. Los percentiles lineales se calculan sobre los valores válidos de la misma población. Ningún ajuste de dibujo entra en esos cálculos.
