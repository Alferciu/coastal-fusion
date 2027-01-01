"""English and Spanish presentation for the headless evaluator CLI."""

from argparse import ArgumentParser, HelpFormatter


_SPANISH = {
    "Capture SAPIENT once, then evaluate Coastal Fusion policies headlessly.":
        "Captura SAPIENT una vez y evalúa las políticas de Coastal Fusion sin interfaz gráfica.",
    "Scenario JSON. Required for a new capture.":
        "Escenario en formato JSON. Se requiere para una captura nueva.",
    "Seeds and inclusive ascending ranges. Defaults to the scenario seed.":
        "Semillas y rangos ascendentes inclusivos. Por defecto se usa la semilla del escenario.",
    "Cycle periods. Immediate and available groups run once per seed. Default: 1 2 5 10.":
        "Periodos de los ciclos. Inmediato y grupos disponibles se ejecutan una vez por semilla. Valores por defecto: 1 2 5 10.",
    "Receiver-side wait for available groups. Default: {wait:g}. Resume reuses the recorded wait when available.":
        "Espera del receptor para grupos disponibles. Valor por defecto: {wait:g}. Al reanudar, se usa la espera registrada si está disponible.",
    "Pacing factor of the simulated capture. Default: 10.":
        "Factor de velocidad de la captura simulada. Valor por defecto: 10.",
    "Set the number of concurrent workers. Use 1 for serial execution. Default: automatic.":
        "Fija el número de procesos simultáneos. Usa 1 para ejecutar en serie. Por defecto, la selección es automática.",
    "Language of help and console messages. Default: en.":
        "Idioma de la ayuda y los mensajes de consola. Valor por defecto: en.",
    "Show this help message and exit.":
        "Muestra esta ayuda y sale.",
    "New batch directory. Relative paths start at the working directory.":
        "Carpeta nueva del lote. Las rutas relativas parten de la carpeta de trabajo.",
    "New batch directory. Relative paths start at the default batch directory.":
        "Carpeta nueva del lote. Las rutas relativas parten de la carpeta de lotes predeterminada.",
    "Compare one seed at 1x and 10x, then replay the 10x capture.":
        "Compara una semilla a 1× y 10× y reproduce la captura a 10×.",
    "Capture inputs and reference without replaying variants.":
        "Captura las entradas y la referencia sin reproducir las variantes.",
    "Process variants from an existing capture without running the Simulator again.":
        "Procesa las variantes de una captura existente sin volver a ejecutar el Simulador.",
    "Continue a batch in its original directory using its recorded settings and verified checkpoints.":
        "Continúa un lote en su carpeta original con los ajustes guardados y los puntos de guardado verificados.",
    "Keep the series and batch summary. Discard verified unselected SQLite files.":
        "Conserva las series y el resumen del lote. Elimina los SQLite verificados que no hayas seleccionado.",
    "Keep full SQLite instead of series or compact for a selected run, e.g. 41:baseline. Repeatable.":
        "En modo de series o compacto, conserva el SQLite de la ejecución elegida, por ejemplo 41:baseline. Puede repetirse.",
    "Retention for a new batch: compact publication states (default), full SQLite, or series only.":
        "Conservación del lote nuevo. Estados compactos (compact, por defecto), SQLite completo (full) o solo series (series).",
    "SQLite selection requires series or compact retention.":
        "Para seleccionar SQLite, elige el perfil de series o el compacto.",
    "Retention profiles apply only to new full batches.":
        "Los perfiles de conservación solo se aplican a lotes nuevos.",
    "Saving and verifying compact evidence": "Guardando y comprobando la evidencia compacta",
    "Keep a full SQLite for every condition of the selected seed or seed range. Repeatable.":
        "Conserva un SQLite completo para todas las condiciones de la semilla o intervalo indicado. Puede repetirse.",
    "Save a preview to a new JSON file. Requires --describe-condition.":
        "Guarda la vista previa en un JSON nuevo. Requiere --describe-condition.",
    "Test worker startup without capturing data. Requires --describe-condition.":
        "Comprueba los procesos auxiliares sin adquirir datos. Requiere --describe-condition.",
    "Use --describe-condition to check workers or save a plan preview.":
        "Usa --describe-condition para comprobar los procesos o guardar una vista previa del plan.",
    "Check build-info.json, the executable and its scientific dependencies.":
        "Revisa build-info.json, el ejecutable y sus dependencias científicas.",
    "The campaign worker check failed.": "Falló la comprobación de los procesos auxiliares.",
    "The saved campaign plan has changed or is incomplete.":
        "El plan guardado de la campaña ha cambiado o está incompleto.",
    "Inconsistent batch retention plan.": "El plan de conservación del lote es incoherente.",
    "Verified {n}/{total} · {condition} · seed {seed}":
        "Verificadas {n}/{total} · {condition} · semilla {seed}",
    "Reuse a matching completed 1x control capture in --pilot.":
        "Reutiliza en --pilot una captura de control completa a 1× con la misma configuración.",
    "With --resume, retry only this stored variant.":
        "Con --resume, repite únicamente esta variante guardada.",
    "Also summarise this inclusive interval in simulated seconds. Repeat for more windows.":
        "Añade un resumen para este intervalo inclusivo en segundos simulados. Puede repetirse para incluir más intervalos.",
    "Print the effective condition and run settings without creating a capture.":
        "Muestra la condición y los ajustes efectivos sin crear una captura.",
    "Add an input condition to the batch. Repeat for each condition, e.g. baseline or radar-noise-scale=2.":
        "Añade una condición de entrada al lote. Repite la opción para cada condición, por ejemplo baseline o radar-noise-scale=2.",
    "Radar bearing_std_deg and range_std_m, including registered uncertainty":
        "Escala bearing_std_deg y range_std_m del radar, incluida la incertidumbre registrada.",
    "Sensor channel_loss_probability, excluding generation losses and blackouts":
        "Escala channel_loss_probability. Las pérdidas de generación y los cortes conservan su configuración.",
    "Sensor delay, delay_jitter and delay_windows[].delay, excluding send_delay":
        "Escala delay, delay_jitter y delay_windows[].delay. El valor de send_delay se conserva.",
    "Seconds added to sensor delay and delay_windows[].delay, excluding jitter and send_delay":
        "Suma segundos a delay y delay_windows[].delay. La variación y send_delay conservan sus valores.",
    "Sensor delay_jitter amplitude only, excluding nominal delay and programmed delays":
        "Escala solo la amplitud de delay_jitter. El retardo nominal y los retardos programados conservan sus valores.",
    "Provide a scenario JSON for a new capture or use --resume-batch DIRECTORY.":
        "Indica un escenario JSON para una captura nueva o usa --resume-batch CARPETA.",
    "Resume uses the scenario stored in the recording.":
        "La reanudación usa el escenario guardado en la grabación.",
    "Workers must be a positive integer.":
        "El número de procesos debe ser un entero positivo.",
    "Workers apply to full batches, including --resume-batch.":
        "La opción --workers se aplica a los lotes completos, incluida su reanudación con --resume-batch.",
    "Resume a batch with its recorded settings; only --workers can be overridden.":
        "Los lotes se reanudan con sus ajustes registrados. Solo puedes cambiar --workers.",
    "Use repeated --condition options or a single-condition control.":
        "Usa --condition para cada condición del lote o elige un ajuste para una condición individual.",
    "--condition applies to full batches or previews, not single-capture modes.":
        "Usa --condition para lotes completos o para consultar sus ajustes antes de la captura.",
    "Invalid condition {token!r}. Use baseline or CONTROL=VALUE.":
        "La condición {token!r} no es válida. Usa baseline o CONTROL=VALOR.",
    "Condition requested more than once: {condition}.":
        "La condición {condition} se ha pedido más de una vez.",
    "SQLite selections must match a requested condition and seed.":
        "Las grabaciones SQLite seleccionadas deben corresponder a una condición y una semilla solicitadas.",
    "Cycle periods must be distinct.": "Los periodos de los ciclos deben ser distintos.",
    "Cycle interval must be between 0.1 and 60 seconds, with at most six decimals.":
        "El periodo de ciclo debe estar entre 0,1 y 60 segundos y tener como máximo seis decimales.",
    "Capture rate must be positive and finite.":
        "El factor de velocidad de captura debe ser positivo y finito.",
    "Group wait must be between 0.001 and 60 seconds with at most six decimals.":
        "La espera de grupo debe estar entre 0,001 y 60 segundos y tener como máximo seis decimales.",
    "The pilot uses one seed and compares 1x with 10x.":
        "La prueba piloto usa una semilla y compara las capturas a 1× y 10×.",
    "--baseline is valid only with --pilot.": "La opción --baseline se usa únicamente con --pilot.",
    "--retry-variant requires --resume.": "La opción --retry-variant requiere --resume.",
    "A condition preview requires a scenario and its control, not a stored capture.":
        "Para consultar la condición antes de la captura, indica un escenario y su ajuste de entrada.",
    "Resume uses an existing capture and its stored seed and input conditions.":
        "La reanudación usa la captura existente, su semilla y sus condiciones de entrada guardadas.",
    "Statistics-only requires a new capture with variant processing.":
        "El modo estadístico requiere una captura nueva con procesamiento de variantes.",
    "SQLite selection is available in statistics-only mode.":
        "La selección de grabaciones SQLite está disponible en modo estadístico.",
    "SQLite selections must be distinct.": "Indica cada selección de SQLite una sola vez.",
    "Evaluation windows must be distinct.": "Indica cada intervalo de evaluación una sola vez.",
    "Invalid value for --{option}: {factor}.": "El valor {factor} de --{option} no es válido.",
    "Invalid seed or range: {token}.": "La semilla o el rango {token} no es válido.",
    "Seeds must be in [0, 2**32 - 1] and ranges must ascend.":
        "Las semillas deben estar entre 0 y 2**32 - 1 y los rangos deben ser ascendentes.",
    "Not enough available memory to expand the seed list.": "No hay memoria disponible para expandir la lista de semillas.",
    "Seeds must be distinct.": "Las semillas deben ser distintas.",
    "Invalid evaluation window: {interval}.": "El intervalo de evaluación {interval} no es válido.",
    "Evaluation windows must have finite nonnegative endpoints in ascending order.":
        "Los extremos de los intervalos de evaluación deben ser finitos, no negativos y ascendentes.",
    "SQLite selection must use SEED:CONDITION, e.g. 41:baseline.":
        "Selecciona la grabación SQLite con el formato SEMILLA:CONDICIÓN, por ejemplo 41:baseline.",
    "{control} did not change any configured enabled sensor.":
        "El ajuste {control} no modificó ningún sensor activado.",
    "Future observation used for {field} at {time} s.":
        "Se usó una observación futura para {field} en el instante {time} s.",
    "No independent truth evaluation for the publication at {time} s.":
        "Falta la evaluación con referencia independiente para la publicación a los {time} s.",
    "Publication and reference were not evaluated at the same time: {time} s.":
        "La publicación y la referencia no coinciden en el instante de evaluación {time} s.",
    "Incomplete evaluation grid: {samples} publications, expected {expected}.":
        "La rejilla de evaluación tiene {samples} publicaciones de las {expected} esperadas.",
    "Resume requires a completed campaign capture.":
        "La reanudación requiere una captura de campaña completa.",
    "An evaluation window is outside the common grid (0 to {stop:g} s).":
        "Hay un intervalo de evaluación fuera de la rejilla común de 0 a {stop:g} s.",
    "Close recording readers before finalizing {path}.":
        "Cierra las aplicaciones que estén leyendo la grabación {path} antes de finalizarla.",
    "The 1x control must have the same seed and effective scenario.":
        "El control a 1× debe tener la misma semilla y el mismo escenario efectivo.",
    "Seed {seed} · {detail}": "Semilla {seed} · {detail}",
    "capture {rate:g}x": "captura a {rate:g}×",
    "Immediate": "Inmediato",
    "Available groups · {period:g} s": "Por grupos disponibles · {period:g} s",
    "Cycles · {period:g} s": "Por ciclos · {period:g} s",
    "The variants did not use an equal reference and evaluation grid.":
        "Las variantes no usaron la misma referencia y rejilla de evaluación.",
    "This evaluation tool cannot resume the batch format.":
        "Esta versión del evaluador no admite el formato del lote para reanudarlo.",
    "Resume with the source build and scientific dependencies recorded for this batch.":
        "Para reanudar, usa las fuentes y las dependencias científicas registradas en este lote.",
    "The batch export directory is incomplete: {path}.":
        "La carpeta de exportación del lote {path} está incompleta.",
    "Batch published. Export failed. Use --resume-batch to retry. {error}":
        "Resultados del lote guardados. Falló la exportación. Usa --resume-batch para reintentar. {error}",
    "Warning · Results and exports saved. Temporary cleanup pending at {path}. "
    "Use --resume-batch to retry. {error}":
        "Aviso · Resultados y exportaciones guardados. Queda pendiente la limpieza de temporales en {path}. "
        "Usa --resume-batch para reintentar. {error}",
    "Incomplete or invalid seed checkpoint.": "Punto de guardado de la semilla incompleto o no válido.",
    "Batch · {pending} pending seed(s) · {workers} initial worker(s)":
        "Lote · Semillas pendientes {pending} · Procesos iniciales {workers}",
    "Batch · {pending} pending condition/seed combination(s) · {workers} initial worker(s)":
        "Lote · {pending} combinaciones pendientes · {workers} procesos iniciales",
    "Automatic": "Automático",
    "Manual": "Manual",
    "Batch completed · {count} seeds verified.":
        "Lote completado · Semillas verificadas {count}.",
    "Batch completed · {count} condition/seed combinations verified.":
        "Lote completado. Se han verificado {count} combinaciones de condición y semilla.",
    "{verified}/{total} seeds verified. Use --resume-batch \"{folder}\" to continue. {details}":
        "Semillas verificadas {verified} de {total}. Usa --resume-batch \"{folder}\" para continuar. {details}",
    "{verified}/{total} condition/seed combinations verified. Use --resume-batch \"{folder}\" to continue. {details}":
        "Se han verificado {verified} de {total} combinaciones. Usa --resume-batch \"{folder}\" para continuar. {details}",
    "{condition} / seed {seed} · {detail}":
        "{condition} / semilla {seed} · {detail}",
    "SQLite selections must match a requested seed and the active condition ({condition}).":
        "Las grabaciones SQLite seleccionadas deben corresponder a una semilla solicitada y a la condición activa ({condition}).",
    "Evaluation interrupted. Use --resume-batch with the same batch directory to continue a full batch.":
        "Evaluación interrumpida. Usa --resume-batch con la misma carpeta para continuar el lote.",
    "Evaluation failed: {error}": "Falló la evaluación. {error}",
    "The batch series failed its final integrity check.":
        "Las series del lote no superaron la comprobación final de integridad.",
    "The series CSV differs from the exported SQLite rows.":
        "El CSV de series no coincide con los registros exportados de SQLite.",
    "The selected file or directory was not found: {path}.":
        "No se encontró el archivo o la carpeta {path}.",
    "The destination already exists: {path}.":
        "El destino {path} ya existe.",
    "Unexpected linked batch path: {path}": "La ruta del lote {path} es un enlace inesperado.",
    "Another process is using {path}.": "Otro proceso está usando {path}.",
    "This batch already has a saved execution plan.":
        "El lote ya tiene un plan de ejecución guardado.",
    "No resumable campaign plan was found in {folder}.":
        "No hay un plan que permita reanudar la campaña en {folder}.",
    "Invalid campaign seed: {seed!r}": "La semilla de campaña {seed!r} no es válida.",
    "Invalid campaign condition: {condition!r}": "La condición de campaña {condition!r} no es válida.",
    "A batch plan must have unique conditions and seeds.":
        "El plan del lote debe contener condiciones y semillas distintas.",
    "Invalid checkpoint attempt for seed {seed}.":
        "El intento guardado para la semilla {seed} no es válido.",
    "Invalid checkpoint for seed {seed}.":
        "El punto de guardado de la semilla {seed} no es válido.",
    "Unexpected seed recording path: {path}": "La ruta de grabación {path} no corresponde a la semilla.",
    "The published series differs from its manifest.":
        "Las series publicadas no coinciden con el manifiesto.",
    "The published recording for seed {seed} is incomplete.":
        "La grabación publicada para la semilla {seed} está incompleta.",
    "Only one verified run per requested condition and seed can be published.":
        "Solo se puede publicar una ejecución verificada por combinación de condición y semilla solicitada.",
    "Seed {seed} changed after validation.":
        "La ejecución de la semilla {seed} cambió después de la validación.",
    "The series header for seed {seed} changed after validation.":
        "La cabecera de las series de la semilla {seed} cambió después de la validación.",
    "The series for seed {seed} changed after validation.":
        "Las series de la semilla {seed} cambiaron después de la validación.",
    "The recording destination already exists: {path}":
        "El destino de la grabación {path} ya existe.",
    "Worker checkpoints must remain until the batch has been published.":
        "Los puntos de guardado de los procesos deben mantenerse hasta que se publique el lote.",
    "Unexpected file in worker attempt: {path}":
        "El intento de un proceso contiene un archivo inesperado en {path}.",
    "Worker counts must be positive and pending jobs cannot be negative.":
        "El número de procesos debe ser positivo y el número de trabajos pendientes no puede ser negativo.",
    "The worker plan does not match the job queue.":
        "El plan de procesos no coincide con la cola de trabajos.",
}


def message(language, source, /, **values):
    template = _SPANISH.get(source, source) if language == "es" else source
    return template.format(**values) if values else template


class _LocalizedError:
    def __init__(self, source, values=None, /, **fields):
        # Exception arguments keep the template and its values pickleable.
        super().__init__(source, fields if values is None else values)

    def __str__(self):
        return self.localized("en")

    def localized(self, language):
        source, values = self.args
        return message(language, source, **values)


class CampaignError(_LocalizedError, ValueError):
    """Evaluator error with stable English text in persisted diagnostics."""


class CampaignRuntimeError(_LocalizedError, RuntimeError):
    """Localizable runtime error raised during batch processing."""


def display_error(language, error):
    if isinstance(error, _LocalizedError):
        return error.localized(language)
    if language == "es":
        if isinstance(error, FileNotFoundError) and error.filename:
            return message(language, "The selected file or directory was not found: {path}.", path=error.filename)
        if isinstance(error, FileExistsError) and error.filename:
            return message(language, "The destination already exists: {path}.", path=error.filename)
    return message(language, str(error) or type(error).__name__)


class _SpanishHelpFormatter(HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        super().add_usage(usage, actions, groups, prefix="uso: " if prefix is None else prefix)

    def start_section(self, heading):
        super().start_section({
            "positional arguments": "argumentos posicionales",
            "options": "opciones",
        }.get(heading, heading))


class CampaignParser(ArgumentParser):
    def __init__(self, language, **kwargs):
        self.language = language
        if language == "es":
            kwargs["formatter_class"] = _SpanishHelpFormatter
        super().__init__(add_help=False, **kwargs)
        self.add_argument("-h", "--help", action="help",
                          help=message(language, "Show this help message and exit."))

    def error(self, detail):
        if self.language == "es":
            if detail.startswith("argument "):
                detail = "argumento " + detail.removeprefix("argument ")
            for source, translated in (
                ("unrecognized arguments:", "argumentos no reconocidos:"),
                ("the following arguments are required:", "faltan estos argumentos:"),
                ("expected one argument", "se esperaba un argumento"),
                ("expected at least one argument", "se esperaba al menos un argumento"),
                ("invalid int value:", "entero no válido:"),
                ("invalid float value:", "número no válido:"),
                ("invalid choice:", "opción no válida:"),
                ("choose from", "elige entre"),
                ("not allowed with argument", "es incompatible con el argumento"),
            ):
                detail = detail.replace(source, translated)
        super().error(detail)


def selected_language(argv):
    # Read the presentation option before argparse handles an early --help.
    parser = ArgumentParser(add_help=False)
    parser.add_argument("--language", default="en")
    return "es" if parser.parse_known_args(argv)[0].language == "es" else "en"
