"""Short scientific diagnostics shared by tables, plots and recipes."""
TEXT = {
    "Repeated acquisition and variant. Select one representation or group by source.":
        "Se repiten captura y variante. Selecciona una sola representación o agrupa por origen.",
    "Batch not found.": "No se encuentra el lote.",
    "The recording changed during analysis. Reload the files.": "La grabación ha cambiado. Vuelve a abrir los archivos.",
    "Invalid recording path in batch manifest.": "La ruta de grabación del manifiesto del lote es incorrecta.",
    "Missing or linked recording in batch.": "Falta una grabación en el lote o se ha sustituido por un enlace.",
    "Compact acquisition differs from batch.": "La captura del paquete compacto difiere de la del lote.",
    "Missing or duplicate execution in the mixed archive.": "Faltan ejecuciones o hay duplicados en la carpeta mixta.",
    "Invalid retention plan in batch manifest.": "El plan de conservación del lote es incorrecto.",
    "Batch evidence differs from its retention plan.": "Los archivos del lote difieren del plan de conservación.",
    "Incomplete retention plan in batch manifest.": "El plan de conservación del lote está incompleto.",
    "Invalid compact evidence in batch checkpoint.": "Los datos compactos del punto de recuperación son incorrectos.",
    "Select a published batch or compact archive folder.": "Selecciona un lote publicado o una carpeta de compactos.",
    "Unexpected linked batch manifest.": "El manifiesto del lote es un enlace.",
    "Only completed batches can be opened as compact archives.": "Solo se admiten lotes compactos terminados.",
    "Invalid compact path in batch manifest.": "La ruta del compacto en el manifiesto del lote es incorrecta.",
    "Missing or linked compact file in batch.": "Falta un compacto en el lote o se ha sustituido por un enlace.",
    "Invalid compact batch manifest.": "El manifiesto del lote compacto es incorrecto.",
    "No compact files found or duplicate package paths.": "No hay compactos en la carpeta o las rutas están repetidas.",
    "Unsupported or incomplete Coastal Fusion compact file.": "Archivo compacto de Coastal Fusion incompatible o incompleto.",
    "Truncated compact file.": "Falta parte del archivo compacto.",
    "Invalid compact manifest size.": "El tamaño del manifiesto del compacto es incorrecto.",
    "Truncated compact payload.": "Faltan datos del archivo compacto.",
    "Compact evidence failed SHA-256 verification.": "La huella SHA-256 del archivo compacto no coincide.",
    "Unsupported compact evidence schema.": "Formato de archivo compacto incompatible.",
    "Empty compact evidence.": "Archivo compacto vacío.",
    "Inconsistent compact index.": "Índice del archivo compacto incoherente.",
    "Inconsistent compact offsets.": "Desplazamientos incoherentes en el archivo compacto.",
    "Incomplete compact index.": "Índice del archivo compacto incompleto.",
    "Invalid compact evidence manifest.": "El manifiesto del compacto es incorrecto.",
    "Invalid compact execution provenance.": "Procedencia incorrecta de la ejecución compacta.",
    "Unknown compact scope.": "Ejecución desconocida en el archivo compacto.",
    "Compact evidence changed. Reload the files.": "El archivo compacto ha cambiado. Vuelve a abrir los archivos.",
    "Incomplete compact data block.": "Bloque de datos compactos incompleto.",
    "Unknown compact analysis scope.": "Ejecución de análisis desconocida en el compacto.",
    "Compact data decompression failed.": "No se han podido descomprimir los datos del paquete.",
    "Invalid compact publication grid.": "Rejilla de publicaciones incorrecta en el archivo compacto.",
    "Asynchronous reference sample.": "Muestra de referencia desincronizada.",
    "Asynchronous track sample.": "Muestra de traza desincronizada.",
    "Invalid compact track state.": "Estado de traza incorrecto en el compacto.",
    "Unexpected compact assignments.": "Asignaciones inesperadas en el compacto.",
    "Missing original campaign assignments.": "Faltan las asignaciones originales de la campaña.",
    "Invalid original compact assignment.": "Asignación original incorrecta en el compacto.",
    "A named interval requires finite, ordered endpoints.": "Indica un nombre y dos extremos finitos en orden.",
    "Duplicate selection in ": "Se ha repetido una opción en ",
    "Select one or more valid metrics.": "Selecciona una o varias métricas válidas.",
    "Unknown group or weighting unit.": "Grupo o unidad de ponderación desconocidos.",
    "Unknown analysis or population.": "Análisis o población desconocidos.",
    "Invalid execution scope.": "Ámbito de ejecución incorrecto.",
    "Interval names must be distinct.": "Los nombres de los intervalos deben ser distintos.",
    "Confidence level must be strictly between 0 and 1.": "El nivel de confianza debe estar entre 0 y 1, sin los extremos.",
    "Percentiles must be in [0, 100].": "Los percentiles deben estar entre 0 y 100.",
    "Invalid entity identifier.": "Identificador de elemento no válido.",
    "Invalid Boolean setting.": "La opción lógica tiene un valor incorrecto.",
    "No unique matching capture, clock, references and variant in the batch.":
        "El lote no identifica una única captura con reloj, referencias y variante coincidentes.",
    "The same execution was loaded twice.": "La misma ejecución se ha cargado dos veces.",
    "A comparison requires one result per seed or per seed at each publication.":
        "Para comparar elige una observación por semilla o por semilla en cada instante.",
    "Relative change requires a reference variant.": "El cambio relativo requiere una variante de referencia.",
    "Select objects for the fixed cohort.": "Selecciona los objetos de la cohorte fija.",
    "Use subset mode to vary parameters on selected objects.":
        "Para variar parámetros sobre objetos seleccionados usa la reevaluación de subconjuntos.",
    "Choose attribution for contributions by reference object.": "Elige atribución para medir contribuciones por objeto.",
    "Attribution preserves the original assignment. Select attributed costs or counts.":
        "La atribución conserva la asignación original. Selecciona costes atribuidos o recuentos.",
    "A new assignment only recalculates GOSPA, components and correspondence counts.":
        "Una nueva asignación solo recalcula GOSPA, componentes y recuentos de correspondencia.",
    "The parameter grid requires sensitivity or subset mode.":
        "La rejilla de parámetros requiere sensibilidad o reevaluación de un subconjunto.",
    "Select only GOSPA when alpha differs from 2.": "Selecciona solo GOSPA cuando α sea distinto de 2.",
    "Select individual track or object ages for this weighting.":
        "Esta ponderación requiere edades individuales por traza u objeto.",
    "Choose original population for set costs and cardinalities.":
        "Elige la población original para los costes y tamaños del conjunto.",
    "Select a track or reference population before filtering members.":
        "Elige trazas u objetos de referencia antes de filtrar elementos.",
    "Group by object only for reference ages, coverage or attribution.":
        "El agrupamiento por objeto requiere edades de referencia, cobertura o atribución.",
    "False tracks form one set residual. Use a separate panel without object grouping.":
        "Las falsas trazas forman un residual global. Usa otro panel sin agrupación por objeto.",
    "Coverage uses reference objects.": "La cobertura requiere objetos de referencia.",
    "Local track IDs cannot identify the same object across variants.":
        "Un identificador local de traza no identifica al mismo objeto en otras variantes.",
    "Changing populations, c or p requires both sets of positions.":
        "Para variar c, p o la población se necesitan posiciones de referencia y estimaciones individuales.",
    "Without positions only the total for a change of alpha is available.":
        "Sin posiciones solo se puede recalcular el total para un cambio de α.",
    "Per-object localisation requires individual positions.": "La localización por objeto requiere posiciones individuales.",
    "Recorded means unavailable. Select individual ages.": "Faltan medias grabadas. Selecciona edades individuales.",
    "Contributor counts require individual track or object data.":
        "Los recuentos de contribuyentes requieren datos individuales de traza u objeto.",
    "Individual ages require a recording or compact evidence with states.":
        "Las edades individuales requieren grabaciones o datos compactos con estados.",
    "The selected source does not identify sensor origins.": "Faltan los orígenes por sensor en los datos seleccionados.",
    "Duplicate publication in an execution.": "Hay publicaciones repetidas en una ejecución.",
    "The acquisition seed differs from the selected execution.": "La semilla de la captura difiere de la ejecución.",
    "Select existing runs from the open sources.": "Selecciona ejecuciones existentes entre los orígenes abiertos.",
    "Select the reference and at least one evaluated variant.": "Incluye la referencia y al menos una variante evaluada.",
    "An execution without a seed requires execution or publication weighting.":
        "Hay ejecuciones sin semilla. Usa ponderación por ejecución o publicación.",
    "Incompatible experimental designs. Separate sources or conditions.":
        "Los diseños son incompatibles. Separa los orígenes o las condiciones.",
    "Duplicate seed and variant. Split the sources or use execution weighting.":
        "Semilla y variante repetidas. Separa los orígenes o usa ponderación por ejecución.",
    "The compared variants have different GOSPA parameters.": "Los parámetros GOSPA de las variantes difieren.",
    "The same-time reference IDs differ between the compared variants.":
        "Las variantes tienen distintas referencias en un mismo instante.",
    "A derived observation is not representable.": "El resultado no es representable con la precisión disponible.",
    "No compatible pair. Check scenario, condition, capture, seed and variants.":
        "No hay parejas compatibles. Revisa escenario, condición, captura, semilla y variantes.",
    "No observations in the requested windows or population.":
        "No hay observaciones en las ventanas o población elegidas.",
    "Each seed can contribute only once. Split conditions, variants or sources.":
        "Cada semilla debe aportar una observación. Separa condiciones, variantes u orígenes.",
    "Excluded unmatched runs or objects. See the exclusions table.":
        "Se excluyeron ejecuciones u objetos sin pareja. Consulta las exclusiones.",
    "Some groups have no valid observations.": "Hay grupos sin observaciones válidas.",
    "Relative change is undefined for a zero reference.": "El cambio relativo no está definido con referencia cero.",
    "One valid seed gives no confidence interval.": "Una sola semilla válida no permite calcular un intervalo de confianza.",
    "GOSPA requires c > 0, p >= 1 and 0 < alpha <= 2.": "GOSPA requiere c > 0, p ≥ 1 y 0 < α ≤ 2.",
    "Invalid cache block.": "Bloque de caché no válido.",
}
