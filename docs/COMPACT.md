# Conservación de campañas y formato compacto de Coastal Fusion

Una captura corresponde a una combinación de escenario, condición y semilla. Cada captura se procesa con varias políticas y ajustes temporales. El perfil de conservación decide qué se guarda al terminar la tarea. Los cálculos de seguimiento, evaluación y exportación de las series son los mismos en los tres perfiles.

Para repetir el [estudio de Cartagena](REPRODUCIBILIDAD.md), usa el escenario definitivo de 915 s y conserva en SQLite la semilla 6200 en las cinco condiciones. El ejemplo de línea de comandos de esta página usa otro escenario y otras semillas.

## Elegir qué conservar

| Capacidad después de la campaña | Series y resúmenes | Estados compactos por publicación | SQLite completo y series |
|---|---|---|---|
| Series originales, diferencias pareadas y estadísticas de lote | Sí | Sí | Sí |
| GOSPA publicado y costes originales por publicación | Sí | Sí | Sí |
| Objetos presentes, parejas originales y cambios de traza por objeto | Sí, con las columnas de correspondencia | Sí | Sí |
| AoI media y marcas de disponibilidad publicadas | Sí | Sí | Sí |
| Cobertura de objetos según las parejas conservadas | Sí | Sí | Sí |
| Recalcular parejas con otro corte u orden de GOSPA | Sin posiciones | Sí | Sí |
| Atribuir costes de localización a objetos y reevaluar subconjuntos | Sin posiciones | Sí | Sí |
| AoI individual, población elegible y disponibilidad por atributo | Faltan edades individuales | Sí, en la rejilla publicada | Sí, según el contenido de la grabación |
| Consultar informes, eventos, incorporaciones asíncronas o covarianzas | No | No | Cuando están registrados |
| Reprocesar las observaciones con otra política | No | No | Con una captura de entrada compatible |

- **Series y resúmenes** (`series`) minimiza la ocupación. Una media guardada no determina las edades individuales. Una marca de disponibilidad positiva tampoco determina cuántos miembros disponían del atributo.
- **Estados compactos por publicación** (`compact`) es el perfil predeterminado para lotes nuevos. Conserva también un archivo `.cfc` por captura. Permite reevaluar los conjuntos de estados ya obtenidos. Una consulta con otros parámetros de GOSPA conserva las trayectorias publicadas.
- **SQLite completo** (`full`) conserva todas las grabaciones. Para recuperar las parejas exactas en caso de empate, conserva también las series y el resumen del lote.
- **Conservación mixta**. Los perfiles `series` y `compact` admiten semillas completas para todas las condiciones y excepciones puntuales de tipo `SEMILLA:CONDICIÓN`. Una excepción conserva la grabación completa y su serie. La aplicación evita generar un segundo paquete compacto para esa misma captura.

La tabla describe lotes completos. La aplicación comprueba las capacidades de cada origen y las variantes realmente disponibles. Una grabación individual o una captura con variantes interrumpidas pueden ofrecer menos información.

## Desde la interfaz

Abre **Herramientas → Campaña experimental…** para elegir el escenario, las condiciones y las semillas. El diálogo admite español e inglés. Los procesos auxiliares comprueban la versión del programa, la huella y las dependencias científicas. Consulta también la [guía de ejecución desde el código fuente](BATCH_RESULTS.md).

1. Elige **Nuevo lote**, un escenario JSON y una carpeta de destino nueva con permiso de escritura. Las rutas relativas del diálogo parten de la raíz de la instalación.
2. Escribe las semillas como números o intervalos inclusivos separados por espacios. Deja el campo vacío para usar la semilla del escenario. Indica los procesos o deja la selección automática. Los recursos disponibles condicionan cuántos pueden ejecutarse en paralelo.
3. La condición `baseline` conserva los valores de partida. Para añadir un control elige la magnitud, escribe su valor y pulsa **Añadir condición**. Cada especificación define una condición independiente. Indica periodos de ciclo, espera de grupo, velocidad de captura y ventanas opcionales de resumen en segundos. Separa los valores con espacios. En español puedes escribir coma o punto decimal. Los identificadores y los archivos de datos mantienen su formato interoperable.
4. Elige el perfil. Para conservar una semilla en todos los casos, por ejemplo, selecciona **Estados compactos por publicación**, escribe `41:45` en **Selección de semillas** y `41` en **Semillas completas (todas las condiciones)**. **Comprobar plan** valida sin crear el lote. Con dos condiciones, la vista previa indicará diez capturas, dos grabaciones completas y ocho compactos, todos con series y resúmenes. Si quieres conservar también la base de la semilla 42, copia el identificador de condición de la vista previa y escribe `42:baseline` en **Excepciones por condición**. Vuelve a comprobar que hay tres grabaciones completas y siete compactos.
5. **Ejecutar lote** vuelve a comprobar el plan y pide confirmación. Revisa el destino, las condiciones, las variantes y el reparto de archivos. Puedes cancelar antes de iniciar. El registro de progreso aparece debajo del formulario. **Pausar tras las capturas activas** deja finalizar las tareas ya enviadas y conserva los puntos de reanudación. Si eran las últimas tareas, el lote puede terminar. El diálogo y la aplicación esperan al cierre del proceso antes de salir.
6. Para seguir un trabajo interrumpido, selecciona **Reanudar lote guardado** y su carpeta original. Conserva `.campaign-work`. Se utiliza el plan guardado, incluida la conservación elegida, con la misma versión de código y dependencias científicas. Puedes cambiar el número de procesos.

## Consultar un lote mixto

En **Análisis → Abrir campaña… → Estados conservados…**, selecciona `campaign-summary.json` para consultar las ejecuciones con estados. El programa comprueba los paquetes del resumen e incorpora también las excepciones SQLite, vinculadas a sus series para recuperar las condiciones y correspondencias originales. Si trasladas el lote, conserva su estructura y comprueba la apertura antes de retirar la copia anterior. Un manifiesto puede incluir rutas locales. Revisa sus metadatos antes de distribuirlo. La ausencia de una excepción o una discrepancia en la adquisición impide abrir el conjunto como lote mixto completo.

Para consultar todas las series, incluidas las de capturas sin estados, elige el manifiesto en **Abrir campaña… → Resultados agregados…**. Para comparar archivos `.sqlite` o `.cfc` usa **Abrir campaña… → Comparar capturas…**. **Abrir captura compacta…** abre un solo `.cfc` y **Abrir grabación…** un `.sqlite` con su reproducción. Un SQLite sin vincular puede carecer de condición. Si el mismo par de captura y variante aparece en varias representaciones, una advertencia lo señala. Selecciona una sola representación para el cálculo o agrupa por origen para contrastarlas por separado. Ocultar una curva mantiene su selección estadística. Una copia de la misma captura no aporta una ejecución independiente.

## Desde la línea de comandos

Este ejemplo para PowerShell solo comprueba el plan desde la instalación fuente. Define dos condiciones, cinco semillas y una semilla completa. El resultado previsto son diez capturas, dos SQLite y ocho paquetes compactos.

```powershell
$python = '.\.venv\Scripts\python.exe'
$evaluate = '.\evaluation\evaluate.py'
$scenario = '.\scenarios\Examples\cartagena_evaluacion_integral.json'
$batch = '.\results\example-compact'
& $python -B $evaluate $scenario --language es --seeds 41:45 --condition baseline --condition radar-noise-scale=2 --retention compact --keep-sqlite-seed 41 --output $batch --describe-condition
```

Para comprobar además los procesos y guardar el plan sin iniciar capturas, mantén `--describe-condition` y añade `--check-workers --plan-file plan.json`. Elige un destino nuevo con permiso de escritura. El plan JSON incluye los procesos que validaron la configuración y las excepciones concretas de cada semilla. Los dos últimos argumentos de comprobación requieren `--describe-condition`. Los comandos admiten el punto decimal y las excepciones puntuales con `--keep-sqlite 42:baseline`.

Para lanzar una campaña nueva se omite `--describe-condition`. Para reanudarla se emplea `--resume-batch` con el directorio, sin volver a especificar el escenario ni la conservación. `--statistics-only` mantiene su significado anterior y equivale a `--retention series`. El programa rechaza su uso simultáneo con `--retention`, las excepciones repetidas o ajenas al plan y las excepciones del perfil `full`. Los perfiles se aplican al lote nuevo con procesamiento de variantes. El modo piloto, la captura aislada y la reanudación de una sola grabación conservan sus propios contratos.

## Publicación y recuperación

El lote conserva `series.csv` y `campaign-summary.json`. El resumen declara `retention`, `keep_sqlite` y una entrada por captura en `runs`. En una captura compacta, `runs[i].compact` registra la ruta relativa `compact/<condición>/seed-<semilla>.cfc`, versión de formato, huella SHA-256 del archivo completo, bytes, filas, variantes, verificación y tiempo empleado. En una excepción, `recording` señala la grabación completa. El campo heredado `statistics_only` señala el perfil de series.

Cada proceso genera su SQLite de trabajo y sus series. Tras cerrar y consolidar SQLite, el escritor consume los estados guardados y las parejas que acaba de exportar el evaluador. Escribe el paquete temporal junto al destino, sincroniza el archivo, valida su huella, relee todas sus publicaciones y comprueba el número de filas. Solo entonces queda disponible el paquete. Antes de retirar el SQLite temporal de una tarea completada se guarda su punto de reanudación. Un fallo de escritura o comprobación deja la tarea sin validar. La limpieza solo actúa en los intentos propios del ejecutor.

La consolidación comprueba cada recibo, las variantes, la adquisición y la serie. Mueve los archivos en el mismo sistema de archivos y publica el resumen después de la serie. La reanudación reconoce un paquete ya movido si el proceso se interrumpió antes de comprometer el resumen. No acepta una copia distinta con el mismo nombre. Nunca uses las carpetas privadas de trabajo como archivos de evidencia.

El plan de reanudación se guarda con una huella SHA-256 de su contenido. Si se detectan cambios, una versión incompatible o un archivo incompleto, conserva la carpeta y revisa el aviso antes de iniciar otro lote. La huella comprueba integridad y no certifica la identidad del autor.

Para calcular el espacio de trabajo, añade al tamaño ya retenido por tareas terminadas la suma del SQLite, sus auxiliares, la serie privada y el compacto en escritura de **cada tarea simultánea**. Durante la consolidación coexisten las series privadas y el CSV final. Reserva espacio para la mayor de esas dos etapas, los archivos de recuperación, los índices y posibles intentos interrumpidos. El tamaño final de un compacto por sí solo subestima el espacio de trabajo. Reducir el número de procesos reduce el máximo de tareas simultáneas.

## Especificación de `.cfc`, esquema 1

Cada archivo contiene una adquisición y una o varias variantes terminadas. La codificación es portable y no ejecuta código almacenado. La implementación de referencia está en [compact_source.py](../coastal_fusion/compact_source.py).

| Orden en el archivo | Contenido |
|---|---|
| Cabecera | Los diez bytes ASCII `CF-COMPACT` y el byte `0x01` |
| Bloques | Flujos zlib independientes con matrices JSON UTF-8. El escritor usa nivel 5 y agrupa hasta 128 instantes por bloque. Este tamaño afecta a la lectura, sin limitar la población ni el número de instantes |
| Manifiesto | JSON UTF-8 sin comprimir. Contiene `schema`, `version` del productor original, `scenario`, `condition`, `seed`, `parents`, `units`, `fields`, `campaign_capture`, `campaign_configuration`, `references` y `variants` |
| Longitud | Entero de 8 bytes sin signo en orden de menor a mayor peso que expresa la longitud del manifiesto en bytes |
| Integridad | 32 bytes de SHA-256 calculado desde la cabecera hasta la longitud inclusive. El recibo externo calcula una segunda huella sobre todo el archivo, incluidos estos 32 bytes |

`references` y cada `variants[i].blocks` son índices de bloques. Cada entrada contiene `[primer_instante, último_instante, número_de_filas, desplazamiento_absoluto, bytes_comprimidos]`. Cada variante guarda además `execution` y su ficha `campaign_variant`, con identificación, política y configuración efectiva. Se comprueba que las variantes tengan los mismos instantes y exactamente las mismas referencias antes de compartir los bloques de referencia. Se conservan las configuraciones efectivas de variante para verificar su procedencia sin inferirla del nombre.

### Contenido de los bloques

- **Referencia**. Cada fila es `[instante, objetos]`. Cada objeto contiene `[truth_id, estado, clase, identidad, execution_id]`. Una referencia ausente se codifica como `null` y una referencia registrada sin objetos como `[]`.
- **Variante**. La fila en la misma posición contiene `[confirmadas, parejas, valores, publicación]`. Las parejas son listas `[truth_id, número_de_traza]` de la asignación original. Una asignación vacía es `[]` y una no disponible es `null`. Una publicación ausente es `null` e impide asignar parejas.
- **Valores**. El orden figura en `fields`. Tras `gospa`, `localisation`, `missed` y `false` se incluye una pareja de campos `aoi_<atributo>_s` y `availability_<atributo>` para cada atributo publicado. Los cinco atributos del esquema son posición, posición radar, posición AIS, identidad AIS y clasificación EO/IR.
- **Publicación**. Contiene `[trazas, último_procesamiento, tiempo_local, candidatas, recibidos, admitidos, rechazados, descartados]`.
- **Traza**. Contiene, por orden, número, confirmación, estado lógico, vector cinemático, tiempo interno, última actualización cinemática, impactos distintos, fuentes, AoI de posición, identidad, fuente de identidad, instante de identidad, AoI de identidad, clase, fuente de clase, instante de clase, AoI de clase, confianza de clase, indicador de predicción y lista de orígenes `[sensor, instante_de_origen, tipo]`. Se conservan las candidatas para poder explicitar la población elegida.
- **Precisión**. Los estados tienen el orden `[este, velocidad_este, norte, velocidad_norte]`. Las posiciones se miden en metros, las velocidades en m/s y los tiempos y edades en segundos. Los costes de GOSPA se expresan en m elevado a `p`. El JSON conserva la representación decimal de ida y vuelta de los números originales de punto flotante. No hay cuantización, interpolación temporal ni reducción a 32 bits. Se rechazan números no finitos al generar el paquete. Ausencia, cero y valor lógico falso se conservan por separado.

### Procedencia e interpretación

`parents` identifica el SQLite de origen y, en una conversión de archivo verificada, también el lote del que se recuperaron las parejas. Si un SQLite tiene un WAL no vacío, la huella de origen combina las huellas binarias del archivo y su WAL según `RecordingSource`. La apertura por manifiesto compara los recibos y rechaza rutas externas o enlazadas. Las huellas permiten detectar alteraciones accidentales. La autenticidad exige conservar una referencia de confianza a las huellas originales.

El análisis discreto usa la rejilla registrada. Para GOSPA se distinguen los objetos presentes y las estimaciones confirmadas. La descomposición en localización, omisiones y falsas trazas corresponde a `alpha = 2`. En una reevaluación por subconjunto se retiran los objetos excluidos y sus estimaciones emparejadas en la asignación original, se mantienen las estimaciones residuales y se optimiza de nuevo el conjunto restante. Las parejas originales se conservan por separado de las recalculadas.

En AoI por traza, la población por defecto incluye las confirmadas según el indicador almacenado. En AoI por objeto incluye las referencias presentes y usa la pareja original del instante. La edad media se calcula sobre edades disponibles. Disponibilidad divide miembros con edad entre elegibles y cobertura divide referencias emparejadas entre presentes. Si falta el denominador, el cociente queda ausente. El análisis distingue una media de cocientes por publicación de un cociente de sumas. Los cambios de identificador de traza y la identidad comunicada son observaciones diferentes.

El formato omite los mensajes originales, las matrices de covarianza, el detalle de mantenimiento, los eventos de incorporación entre publicaciones, los soportes cinemáticos completos y la secuencia causal. No permite reconstruir de forma general los intervalos continuos de AoI, el momento exacto de una intervención entre muestras ni la respuesta del filtro a observaciones distintas. Para esas consultas se debe haber conservado la grabación completa compatible.

## Lectura programática

```python
from pathlib import Path
from coastal_fusion.analysis_contracts import Query
from coastal_fusion.compact_source import CompactSource, compact_paths

for path in compact_paths(Path("results/example-compact")):
    with CompactSource(path) as source:
        for scope in source.info.scopes:
            query = Query(frozenset({scope}), 10.0, 20.0)
            for publication in source.publications(query):
                print(scope.variant, publication.time, dict(publication.values)["gospa"])
```

Las consultas de intervalo son inclusivas. El lector comprueba la huella al abrir y detecta cambios de archivo entre consultas. Solo descomprime los bloques que se solapan con el intervalo y las variantes elegidas. `WorkControl` permite cancelar la apertura, la escritura o la lectura. El escritor `write_compact` exige una única fuente de correspondencias, bien `continuity` de la ejecución o bien `batch` verificado con la lista de variantes terminadas. La segunda modalidad comprueba la adquisición, las configuraciones y cada publicación del lote frente al SQLite antes de guardar. Ninguna modalidad sustituye un archivo preexistente.
