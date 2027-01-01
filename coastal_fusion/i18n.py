"""Small explicit UI catalogue; internal protocol and configuration keys stay English."""

from __future__ import annotations

import re
from string import Formatter

from PySide6 import QtCore, QtGui, QtWidgets


class _Signals(QtCore.QObject):
    language_changed = QtCore.Signal(str)


signals = _Signals()
_language = "es_ES"
_catalogue: dict[str, str] = {}
_settings_enabled = True


def register_translations(mapping: dict[str, str]) -> None:
    _catalogue.update(mapping)


def language() -> str:
    return _language


def tr(text: str, **values) -> str:
    return translate_for(text, _language, **values)


class _SpanishFormatter(Formatter):
    """Localise only formatted numeric fields, never literal identifiers or user text."""

    def format_field(self, value, format_spec):
        rendered = super().format_field(value, format_spec)
        if format_spec.endswith(("g", "f", "G", "F")):
            return rendered.replace(".", ",")
        return rendered


_spanish_formatter = _SpanishFormatter()


def translate_for(text: str, code: str, **values) -> str:
    """Translate for an export without changing UI state, signals or settings."""
    if code not in {"es_ES", "en_GB"}:
        raise ValueError("Unsupported interface language.")
    translated = (_catalogue.get(text) or _translate_message(text)) if code == "es_ES" else text
    if not values:
        return translated
    if code == "es_ES":
        return _spanish_formatter.vformat(translated, (), values)
    return translated.format(**values)


def _translate_label(label: str) -> str:
    """Translate a known human label while preserving custom names and IDs."""
    if label in _catalogue:
        return _catalogue[label]
    for prefix, translated in (("Tracking ", "Seguimiento: "), ("Live ", "Live: "),
                               ("Delay window ", "Ventana de retardo: ")):
        if label.startswith(prefix):
            return translated + _catalogue.get(label[len(prefix):], label[len(prefix):])
    head, separator, tail = label.rpartition(": ")
    if separator:
        return head + separator + _catalogue.get(tail, tail)
    return label


def _translate_message(text: str) -> str:
    """Localize our dynamic diagnostics; stored messages and protobuf stay intact."""
    if text.startswith("Choose a path inside "):
        return "Elige una ubicación dentro de " + text.removeprefix("Choose a path inside ")
    for pattern, description in (
        (r"(.+) must be a nonnegative finite number or blank\.", r"\1 debe ser un número finito no negativo o quedar vacío."),
        (r"Duplicated scenario/condition/seed in the summary: (.+)\.", r"Combinación repetida de escenario, condición y semilla en el resumen (\1)."),
        (r"Missing series columns: (.+)\.", r"Faltan las columnas \1 en la serie."),
        (r"Unexpected number of fields in series row (\d+)\.", r"Número inesperado de campos en la fila \1 de la serie."),
        (r"Repeated or unregistered series group (.+)\.", r"Grupo de series repetido o sin registrar (\1)."),
        (r"Unknown completed variant (.+) in (.+)\.", r"Variante completada desconocida \1 en \2."),
        (r"Series and configuration disagree on (.+)\.", r"La serie y la configuración difieren en \1."),
        (r"The series lacks a completed variant in (.+)\.", r"Falta una variante completada en la serie \1."),
        (r"Choose a new results directory: (.+)\.", r"Elige una carpeta nueva para los resultados. Ya existe \1."),
    ):
        match = re.fullmatch(pattern, text)
        if match:
            return match.expand(description)
    # Prefixes recurse only over the shorter cause; technical identifiers and
    # numeric values captured by these patterns are reproduced verbatim.
    for prefix, replacement in (("Invalid configuration: ", "Configuración inválida: "),
                                ("Invalid JSON: ", "JSON inválido: "),
                                ("Source message validation failed: ", "Validación del mensaje en origen fallida: ")):
        if text.startswith(prefix):
            return replacement + translate_for(text[len(prefix):], "es_ES")
    label_patterns = (
        (r"(.+) must be a finite number\.", "debe ser un número finito."),
        (r"(.+) must be finite\.", "debe ser finito."),
        (r"(.+) must be greater than zero\.", "debe ser mayor que cero."),
        (r"(.+) must be a UUID\.", "debe ser un UUID."),
        (r"(.+) must use canonical UUID notation\.", "debe utilizar la notación UUID canónica."),
        (r"(.+) is not a valid protobuf timestamp\.", "no es una marca temporal protobuf válida."),
        (r"(.+) is mandatory\.", "es obligatorio."),
        (r"(.+) contains an unknown or unspecified enum\.", "contiene un valor enumerado desconocido o sin especificar."),
        (r"(.+) must not be empty\.", "no puede estar vacío."),
        (r"(.+) must be a canonical ULID\.", "debe ser un ULID canónico."),
    )
    for pattern, description in label_patterns:
        match = re.fullmatch(pattern, text)
        if match:
            return _translate_label(match[1]) + " " + description
    match = re.fullmatch(r"(.+) must be (at least|at most) (.+)\.", text)
    if match:
        return _translate_label(match[1]) + (" debe ser al menos " if match[2] == "at least" else " debe ser como máximo ") + match[3] + "."
    match = re.fullmatch(r"Observation origin (.+) precedes processed origin (.+)\.", text)
    if match:
        return f"El origen de observación {match[1]} es anterior al origen procesado {match[2]}."
    match = re.fullmatch(r"Identical AIS broadcast already incorporated as (.+)\.", text)
    if match:
        return f"La misma transmisión AIS ya se incorporó mediante el informe {match[1]}."
    match = re.fullmatch(r"Frame length must be between 1 and (\d+) bytes\.", text)
    if match:
        return f"La longitud del mensaje debe estar entre 1 y {match[1]} bytes."
    match = re.fullmatch(r"TCP connection closed with (\d+) frame bytes missing\.", text)
    if match:
        return f"La conexión TCP se cerró cuando faltaban {match[1]} bytes del mensaje."
    for prefix, replacement in (("Unsupported sensor kind: ", "Tipo de sensor no admitido: "),
                                ("Unsupported scenario motion limit: ", "Límite del modelo de movimiento no admitido: "),
                                ("Unsupported live motion limit: ", "Límite de movimiento Live no admitido: "),
                                ("Invalid isoformat string: ", "Formato de fecha y hora inválido: ")):
        if text.startswith(prefix):
            return replacement + text[len(prefix):]
    match = re.fullmatch(r"Simulated (RADAR|AIS|EOIR) (\d+)", text)
    if match:
        return {"RADAR": "Radar simulado", "AIS": "Receptor AIS simulado", "EOIR": "EO/IR simulado"}[match[1]] + " " + match[2]
    match = re.fullmatch(r"(.+): line (\d+) column (\d+) \(char (\d+)\)", text)
    if match:
        cause = {"Expecting value": "Se esperaba un valor",
                 "Expecting property name enclosed in double quotes": "Se esperaba un nombre de propiedad entre comillas dobles",
                 "Expecting ':' delimiter": "Se esperaba el delimitador ':'",
                 "Expecting ',' delimiter": "Se esperaba el delimitador ','",
                 "Extra data": "Hay datos adicionales",
                 "Unterminated string starting at": "Hay una cadena sin cerrar que comienza en",
                 "Invalid \\escape": "Hay una secuencia de escape inválida",
                 "Invalid control character at": "Hay un carácter de control inválido en"}.get(match[1], match[1])
        return f"{cause}: línea {match[2]}, columna {match[3]} (carácter {match[4]})"
    return text


def settings() -> QtCore.QSettings:
    from .project_paths import configuration_directory, require_within

    filename = require_within("preferences.ini", configuration_directory())
    return QtCore.QSettings(str(filename), QtCore.QSettings.Format.IniFormat)


def configure_qt_settings() -> None:
    from .project_paths import configuration_directory

    destination = str(configuration_directory())
    ini = QtCore.QSettings.Format.IniFormat
    QtCore.QSettings.setDefaultFormat(ini)
    QtCore.QSettings.setPath(ini, QtCore.QSettings.Scope.UserScope, destination)
    QtCore.QSettings.setPath(ini, QtCore.QSettings.Scope.SystemScope, destination)
    QtCore.QCoreApplication.setOrganizationName("CoastalFusion")
    QtCore.QCoreApplication.setApplicationName("Coastal Fusion")


def set_language(value: str, persist: bool = True) -> None:
    global _language
    if value not in {"es_ES", "en_GB"}:
        raise ValueError("Unsupported interface language.")
    changed = value != _language
    _language = value
    if persist and _settings_enabled:
        settings().setValue("language", value)
    if changed:
        signals.language_changed.emit(value)


def restore_language() -> None:
    value = settings().value("language", "es_ES")
    set_language(value if value in {"es_ES", "en_GB"} else "es_ES", persist=False)


def _source(item, key: str, current: str) -> str:
    name = "translation_" + key
    original = item.property(name)
    if original is None:
        item.setProperty(name, current)
        return current
    return original


def translate_widget_tree(root: QtWidgets.QWidget) -> None:
    """Translate static Qt labels without translating user-edited values or IDs."""
    widgets = [root, *root.findChildren(QtWidgets.QWidget)]
    locale = QtCore.QLocale(_language)
    flags = QtCore.QLocale.NumberOption
    locale.setNumberOptions(flags.OmitGroupSeparator | flags.RejectGroupSeparator)
    for widget in widgets:
        if isinstance(widget, QtWidgets.QDoubleSpinBox) and widget.locale() != locale:
            with QtCore.QSignalBlocker(widget):
                widget.setLocale(locale)
        if widget.toolTip() and not widget.property('dynamic_tooltip'):
            widget.setToolTip(tr(_source(widget, "tooltip", widget.toolTip())))
        if isinstance(widget, (QtWidgets.QAbstractButton, QtWidgets.QLabel)):
            if not widget.property("dynamic_text"):
                widget.setText(tr(_source(widget, "text", widget.text())))
        if isinstance(widget, (QtWidgets.QDockWidget, QtWidgets.QToolBar)):
            title = _source(widget, "title", widget.windowTitle())
            action = widget.toggleViewAction()
            # Qt changes the shared action text when its owner's title changes.
            # Pin the canonical title first so the later action pass cannot
            # mistake an already translated Spanish label for its source.
            action.setProperty("translation_text", title)
            if action.toolTip() == action.text():
                action.setProperty("translation_tooltip", title)
            widget.setWindowTitle(tr(title))
        elif isinstance(widget, QtWidgets.QDialog):
            widget.setWindowTitle(tr(_source(widget, "title", widget.windowTitle())))
        elif isinstance(widget, QtWidgets.QGroupBox):
            widget.setTitle(tr(_source(widget, "title", widget.title())))
        if isinstance(widget, QtWidgets.QLineEdit):
            widget.setPlaceholderText(tr(_source(widget, "placeholder", widget.placeholderText())))
        if isinstance(widget, QtWidgets.QTabWidget):
            for index in range(widget.count()):
                page = widget.widget(index)
                widget.setTabText(index, tr(_source(page, "tab", widget.tabText(index))))
        if isinstance(widget, QtWidgets.QComboBox):
            widget.setPlaceholderText(tr(_source(widget, "placeholder", widget.placeholderText())))
        if isinstance(widget, QtWidgets.QComboBox) and not widget.property('literal_combo_items'):
            blocker = QtCore.QSignalBlocker(widget)
            for index in range(widget.count()):
                role = int(QtCore.Qt.ItemDataRole.UserRole) + 41
                original = widget.itemData(index, role)
                if original is None:
                    original = widget.itemText(index)
                    widget.setItemData(index, original, role)
                widget.setItemText(index, tr(original))
            del blocker
        if isinstance(widget, QtWidgets.QTableWidget):
            if widget.property('header_keys'):
                widget.setHorizontalHeaderLabels([tr(key) for key in widget.property('header_keys')])
                continue
            for index in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(index)
                if item is not None:
                    role = int(QtCore.Qt.ItemDataRole.UserRole) + 41
                    original = item.data(role) or item.text()
                    item.setData(role, original)
                    item.setText(tr(original))
    for action in root.findChildren(QtGui.QAction):
        if not action.property('literal_action_text') and not action.property('dynamic_text'):
            action.setText(tr(_source(action, "text", action.text())))
        if action.toolTip() and not action.property('dynamic_tooltip'):
            action.setToolTip(tr(_source(action, "tooltip", action.toolTip())))


register_translations({
    "An entity needs a kind and a local identifier.": "Cada entidad necesita un tipo y un identificador local.",
    "Reversed query interval.": "El inicio de la consulta es posterior al final.",
    "Duplicate grouping dimension or method parameter.": "Se repite una dimensión de agrupación o un parámetro del método.",
    "Scope belongs to another data source.": "La selección pertenece a otra fuente de datos.",
    "Duplicate analysis scope.": "Se repite un ámbito de análisis.",
    "Derived results require parents and a method together.": "Los resultados derivados necesitan tanto las fuentes de origen como el método empleado.",
    "Invalid confirmed track count.": "El número de trazas confirmadas no es válido.",
    "Absent publication carries data.": "Hay datos para una publicación ausente.",
    "Assignments require both populations.": "Las asignaciones requieren ambas poblaciones.",
    "Snapshot and publication disagree.": "La instantánea y la publicación no coinciden.",
    "Duplicate reference identifier.": "Se repite un identificador de referencia.",
    "Reference identifiers and states disagree.": "Los identificadores y los estados de referencia no coinciden.",
    "Non-finite measurement.": "El valor medido no es finito.",
    "Incomplete statistical method.": "Faltan datos del método estadístico.",
    "Unknown Analysis query.": "Consulta de análisis desconocida.",
    "The Analysis query worker did not stop.": "El proceso de consulta de análisis sigue activo.",
    "Batch results are not ready to export.": "Los resultados del lote aún no están listos para exportarse.",
    "Publication and reference flags must be 0 or 1.": "Los indicadores de publicación y de referencia deben valer 0 o 1.",
    "confirmed_tracks must be an integer.": "El campo confirmed_tracks debe contener un número entero.",
    "A missing publication cannot carry metrics or tracks.": "Una publicación ausente no puede contener métricas ni trazas.",
    "GOSPA requires the same-time reference.": "GOSPA requiere una referencia del mismo instante.",
    "Invalid same-time assignment of confirmed tracks to reference.": "La asignación de trazas confirmadas a la referencia de ese instante no es válida.",
    "Invalid recorded GOSPA parameters.": "Los parámetros GOSPA registrados no son válidos.",
    "Publication period and cycle phase must be recorded.": "Es necesario registrar el periodo de publicación y la fase del ciclo.",
    "The expected series row count must be a nonnegative integer.": "El número esperado de filas de la serie debe ser un entero no negativo.",
    "Paired variants must share the same reference at each recorded instant.": "Las variantes emparejadas deben compartir la referencia en cada instante registrado.",
    "The batch has no completed series to analyze.": "El lote no contiene series completas para analizar.",
    "The reference must contain distinct truth identifiers.": "Los identificadores de los objetos de referencia deben ser únicos.",
    "A missing reference cannot contain truth identifiers.": "Una referencia ausente no puede incluir identificadores de objetos.",
    "Assignments require both a publication and a reference.": "Las asignaciones requieren una publicación y una referencia.",
    "An AoI value disagrees with its availability flag.": "Un valor de AoI no coincide con su indicador de disponibilidad.",
    "A run requires scenario and condition identifiers.": "Cada ejecución necesita identificadores de escenario y de condición.",
    "A run requires an integer seed.": "Cada ejecución necesita una semilla entera.",
    "Rows of one condition disagree on their effective parameters.": "Las filas de una misma condición tienen parámetros efectivos distintos.",
    "Repeated series column name.": "Hay un nombre de columna repetido en la serie.",
    "The series lacks rows for a completed run.": "Faltan filas de una ejecución completada en la serie.",
    "The series row count differs from the batch summary.": "El número de filas de la serie no coincide con el resumen del lote.",
    "Unknown batch scope.": "Ámbito del lote desconocido.",
    "Variants use different GOSPA parameters.": "Las variantes utilizan parámetros GOSPA distintos.",
    "Invalid recorded processing policy.": "La política de procesamiento registrada no es válida.",
    "A variant requires an identifier.": "Cada variante necesita un identificador.",
    "Duplicated temporal variant in a scenario, condition and seed.": "Se repite una variante temporal para el mismo escenario, condición y semilla.",
    "One variant changes its processing parameters across seeds.": "Una variante cambia sus parámetros de procesamiento entre semillas.",
    "A variant must have one row per distinct publication instant.": "Cada variante debe tener una sola fila por instante de publicación.",
    "A result is outside the common publication grid.": "Hay un resultado fuera de la rejilla común de publicación.",
    "Unknown event category.": "Categoría de evento desconocida.",
    "The requested campaign variant is not complete.": "La variante solicitada de la campaña está incompleta.",
    "This recording has no supported causal input tape.": "La grabación carece de una secuencia de entradas causales compatible.",
    "A capture with recorded inputs cannot change its coordinate frame.": "Una captura con entradas registradas debe conservar el sistema de coordenadas original.",
    "The capture has no causal input context.": "La captura carece del contexto de entradas causales.",
    "An archived recording must have no outstanding SQLite journal.": "Una grabación archivada no puede tener un registro de transacciones de SQLite pendiente.",
    "Unsupported recording format.": "Formato de grabación incompatible.",
    "The causal input tape references a missing SAPIENT frame.": "Falta un mensaje SAPIENT en la secuencia de entradas causales.",
    "Unknown report category.": "Categoría de informe desconocida.",
    "Closed recording.": "La grabación está cerrada.",
    "Snapshot and evaluation grids disagree.": "Las rejillas temporales de instantáneas y evaluación no coinciden.",
    "Unknown recording scope.": "Ámbito de grabación desconocido.",
    "Reference outside recorded execution intervals.": "Hay una referencia fuera de los intervalos de ejecución registrados.",
    "Cannot export": "No se pudo exportar",
    "Recording name": "Nombre de grabación",
    "Compact controls": "Controles compactos",
    "Hide file actions and recording details. Clear to show them again.":
        "Oculta las acciones de archivo y los detalles de la grabación. Desmarca para volver a verlos.",
    "Compare completed runs and their statistics without starting a campaign.": "Compara las ejecuciones completadas y sus estadísticas sin iniciar una campaña.",
    "Open a saved figure composition and check its data sources.": "Abre una composición de figuras guardada y comprueba sus fuentes de datos.",
    "Cannot open recording": "No se pudo abrir la grabación",
    "Edit scenario": "Editar escenario",
})

register_translations({
    "Publication period (s)": "Periodo de publicación (s)",
    "Cycle interval must be between 0.1 and 60 seconds, with at most six decimals.":
        "El intervalo del ciclo debe estar entre 0,1 y 60 segundos, con hasta seis decimales.",
    "Radar thresholds require increasing integer sweep counts from 1 to 999.":
        "Los plazos del radar requieren cantidades enteras y crecientes de barridos entre 1 y 999.",
    "The AIS LOST window must be between 0.1 and 10 seconds.":
        "La duración máxima de LOST en AIS debe estar entre 0,1 y 10 segundos.",
    "The DROP marker duration must be between 1 and 10 seconds.":
        "La duración de la marca DROP debe estar entre 1 y 10 segundos.",
    "Velocity errors require a velocity measurement.": "Los errores de velocidad requieren una medida de velocidad.",
    "Only AIS reports velocity in this subset.": "En este subconjunto solo AIS comunica velocidad.",
    "AIS velocity errors cannot be negative.": "Los errores de velocidad AIS no pueden ser negativos.",
    "Publication time": "Instante de publicación",
    "Declared status can change Class A reporting intervals. Vessel movement is configured separately.":
        "El estado declarado puede cambiar el intervalo de informes de clase A. El movimiento se configura por separado.",
    "LOST from": "LOST desde",
    "Deletion deadline": "Plazo de eliminación",
    "A received admissible measure awaiting group closure can defer deletion.":
        "Una medida admisible que espera el cierre de su grupo puede aplazar la eliminación.",
    "Maximum update interval must be finite, positive and at most 86400 seconds.":
        "La cadencia máxima debe ser finita, positiva y no superar 86400 segundos.",
    "Maximum update interval must be finite and positive.":
        "La cadencia máxima debe ser finita y positiva.",
    "Cancel": "Cancelar",
    "Simulation pace must be between 0.1 and 10.": "El ritmo de simulación debe estar entre 0,1 y 10.",
    "  Ready · calculate or open a run": "Listo · calcula o abre un resultado",
    "  CALCULATION · running experiment": "CÁLCULO · ejecutando experimento",
    "  CALCULATION · cancellation requested": "CÁLCULO · cancelación solicitada",
    "  CALCULATION · failed": "CÁLCULO · error", "  CALCULATION · cancelled · previous replay preserved": "CÁLCULO · cancelado · se conserva la reproducción anterior",
    "  CALCULATION · cancelling before closing": "CÁLCULO · cancelando antes de cerrar",
    "  PLAYBACK · paused": "REPRODUCCIÓN · en pausa", "  PLAYBACK · playing": "REPRODUCCIÓN · en marcha",
    "  PLAYBACK · end of run": "REPRODUCCIÓN · fin de la ejecución",
    "PLAYBACK · {state} · {run}": "REPRODUCCIÓN · {state} · {run}",
    "No snapshots available in this run.": "Esta ejecución no contiene salidas publicadas.",
    "0 reports at replay time": "0 informes en este instante", "{count} reports at replay time": "{count} informes en este instante",
    "No track selected at this instant.": "No hay ninguna traza seleccionada en este instante.",
    "Speed {speed:.2f} m/s ({knots:.2f} kn) · course {course:.1f}°": "Velocidad {speed:.2f} m/s ({knots:.2f} kn) · rumbo {course:.1f}°",
    "Last kinematic observation {origin:.2f} s · internal epoch {epoch:.2f} s · AoI {age:.2f} s": "Última observación cinemática {origin:.2f} s · instante interno {epoch:.2f} s · AoI {age:.2f} s",
    "Sources: {sources}": "Fuentes: {sources}", "Identity {value} · {source} · AoI {age} s": "Identidad {value} · {source} · AoI {age} s",
    "Class {value} · {source} · AoI {age} s · confidence {confidence}": "Clase {value} · {source} · AoI {age} s · confianza {confidence}",
    "GOSPA {distance:.2f} m · costs ({units}): location {location:.2f} / missed {missed:.2f} / false {false:.2f} · position AoI {age} s":
        "GOSPA {distance:.2f} m · costes ({units}): posición {location:.2f} / omisiones {missed:.2f} / falsas {false:.2f} · AoI de posición {age} s",
    "Tracks {confirmed} confirmed / {candidates} candidates · reference {truth} · received {received} / admitted {admitted} / rejected {rejected} / lost {lost}":
        "Trazas {confirmed} confirmadas / {candidates} candidatos · referencia {truth} · recibidas {received} / admitidas {admitted} / rechazadas {rejected} / pérdidas {lost}",
    "Report identifier": "Identificador del informe", "Emitting node": "Nodo emisor", "Central track": "Traza central",
    "Experiment and map exported to {folder}": "Experimento y mapa exportados a {folder}",
    "The experiment could not be completed.": "No se ha podido completar el experimento.",
    "Open saved experiment": "Abrir experimento guardado", "Export current map": "Exportar el mapa actual",
    "Export experiment JSON, CSV and current map PNG": "Exportar experimento JSON, CSV, gráficas y mapa PNG",
    "registration": "registro", "registration_ack": "aceptación del registro", "status_report": "informe de estado",
    "track_expired": "traza caducada", "received": "recibido", "expired": "caducada",
    "Validate / apply JSON": "Validar / aplicar JSON", "JSON modified · validate/apply before editing common controls.": "JSON modificado · valida antes de utilizar los controles generales.",
    "Calculate": "Calcular", "Stop calculation": "Detener cálculo",
    "Open saved run…": "Abrir resultado…", "Export JSON / CSV / PNG…": "Exportar resultados…",
    "Map PNG…": "Guardar mapa PNG…", "Auto fit": "Ajustar vista",
    "Experiment": "Experimento", "Experiment configuration": "Configuración del experimento",
    "Advanced settings": "Configuración avanzada",
    "Load scenario": "Cargar escenario", "Common": "General", "Sensors": "Sensores",
    "Scenario": "Escenario", "Duration (s)": "Duración (s)", "Fusion period (s)": "Periodo de fusión (s)",
    "Random seed": "Semilla aleatoria", "Confirmation hits": "Instantes para confirmar",
    "Track timeout (s)": "Caducidad de traza (s)", "On": "Activo", "Kind": "Tipo", "Name": "Nombre",
    "Period s": "Periodo s", "Bearing σ °": "Acimut σ °", "Range σ m": "Distancia σ m",
    "Position σ m": "Posición σ m", "Sensor loss": "Pérdida fuente", "Channel loss": "Pérdida canal",
    "Send delay s": "Espera de envío s", "Link delay s": "Retardo de enlace s", "Jitter s": "Variación s",
    "Candidates": "Candidatos", "Confirmed": "Confirmadas", "Predictions": "Predicciones",
    "Velocity": "Velocidad", "History": "Historial", "Play": "Reproducir", "Pause": "Pausa",
    "◀ Step": "◀ Paso", "Step ▶": "Paso ▶", "Evaluation mode · show ground truth": "Evaluación · mostrar realidad simulada",
    "Tracks / evidence / evaluation": "Trazas, informes y evaluación", "Track": "Traza", "State": "Estado",
    "Speed m/s": "Velocidad m/s", "Course °": "Rumbo °", "Identity": "Identidad", "Class": "Clase",
    "Track history": "Historial de traza", "Observations": "Observaciones", "Source": "Fuente",
    "Observed": "Observación", "Received": "Recepción", "Incorporated": "Incorporación", "Values": "Valores",
    "Observation": "Observación", "Reception": "Recepción", "Incorporation": "Incorporación", "Decision": "Decisión",
    "East m": "Este m", "North m": "Norte m", "East": "Este", "North": "Norte", "Time": "Tiempo",
    "Mean position AoI": "AoI media de posición", "All kinds": "Todos los tipos", "All sources": "Todas las fuentes",
    "Filter status / association / report": "Filtrar estado, asociación o informe",
    "Report": "Informe", "t observe": "t observación", "t send": "t envío", "t receive": "t recepción",
    "t incorporate": "t incorporación", "Status": "Estado", "Association": "Asociación", "Message": "Mensaje",
    "Details": "Detalles", "Object reports": "Informes de objetos", "Bootstrap / status / ACK": "Registro, estado y ACK",
    "Selected SAPIENT message": "Mensaje SAPIENT seleccionado", "SAPIENT reception and fusion log": "Registro SAPIENT y fusión",
    "Select a track to inspect its available history.": "Selecciona una traza para consultar su historial disponible.",
    "No experiment loaded": "No hay un experimento cargado", "No published cycles": "No hay ciclos publicados",
    "confirmed": "confirmada", "candidate": "candidato", "coasting": "en predicción", "associated": "asociada",
    "new_candidate": "inicia candidato", "candidate_update": "actualiza candidato", "confirmed_update": "actualiza traza confirmada",
    "attribute_update": "actualiza atributo", "unassociated": "sin asociación", "ambiguous": "ambigua",
    "incorporated": "incorporada", "pending_fusion": "pendiente de fusión", "generated": "generada",
    "in_transit": "en tránsito", "queued": "en cola", "invalid": "inválida", "invalid_source": "inválida en origen",
    "rejected_out_of_sequence": "rechazada por antigüedad", "dropped_generation": "pérdida de fuente",
    "dropped_channel": "pérdida de canal", "pending_outside_interval": "pendiente fuera del intervalo",
    "duplicate_ais": "transmisión AIS repetida", "Small boat": "Embarcación pequeña", "Large ship": "Buque grande",
    "Calculation failed": "Error de cálculo", "Cannot start calculation": "No se puede iniciar el cálculo",
    "Cannot open saved run": "No se puede abrir el resultado", "Cannot export experiment": "No se puede exportar el experimento",
    "Cannot export image": "No se puede exportar la imagen", "Cannot load configuration": "No se puede cargar la configuración",
    "Cannot save configuration": "No se puede guardar la configuración", "Load JSON…": "Abrir JSON…", "Save JSON…": "Guardar JSON…",
    "Apply JSON": "Aplicar JSON", "Save scenario": "Guardar escenario", "Scenario JSON (*.json)": "Escenario JSON (*.json)",
    "Run JSON (*.json)": "Resultado JSON (*.json)", "PNG image (*.png)": "Imagen PNG (*.png)",
    "Configuration valid · changes affect the next calculation.": "Configuración válida · los cambios se aplican al siguiente cálculo.",
    "Coordinates: local east / north in metres.\nAngles, vessel paths, coverage and advanced controls are available in JSON.":
        "Coordenadas locales este/norte en metros.\nEl editor gráfico permite configurar sensores, embarcaciones y rutas.",
    "LOCAL COASTAL PICTURE · ENU": "SITUACIÓN COSTERA · ENU",
    "● Radar   ■ AIS   / EO/IR   ◇ Candidate   ● Confirmed   ··· Prediction": "● Radar   ■ AIS   / EO/IR   ◇ Candidato   ● Confirmada   ··· Predicción",
    "Map: drag to pan · wheel to zoom · Auto fit restores the visible picture": "Mapa: arrastra para desplazar · rueda para ampliar · Ajustar vista para centrar",
})


register_translations({
    "Coastal baseline": "Escenario básico", "Coastal radar": "Radar",
    "AIS receiver": "Receptor AIS", "EO/IR station": "Estación EO/IR",
    "Visual reference line": "Línea de referencia visual",
    "Age of information (s)": "Antigüedad de la información (s)",
    "Age of information": "Antigüedad de la información", "Simulated time": "Tiempo simulado",
    "Count": "Cantidad", "Simulated time (s)": "Tiempo simulado (s)",
    "Reference objects": "Objetos de referencia", "Position": "Posición",
    "position": "posición",
    "AIS identity": "Identidad AIS", "EO/IR class": "Clase EO/IR",
    "completed": "completado", "cancelled": "cancelado", "failed": "fallido",
    "running": "en marcha", "paused": "en pausa", "duplicate": "recepción AIS repetida",
    "admitted": "admitida", "updated": "actualizada", "dropped": "perdida", "lost": "perdida",
    "sensor_lost": "pérdida de fuente", "channel_lost": "pérdida de canal",
    "source_to_receiver": "fuente a receptor", "receiver_to_source": "receptor a fuente",
    "radar": "radar", "ais": "AIS", "eoir": "EO/IR",
    "Copy full value": "Copiar valor completo", "Copy": "Copiar",
    "Coastal Fusion help": "Ayuda de Coastal Fusion",
    "Coastal Fusion · SAPIENT operational picture": "Coastal Fusion · situación marítima SAPIENT",
    "Invalid configuration": "Configuración inválida",
    "Invalid configuration: {error}": "Configuración inválida: {error}",
    "Invalid JSON: {error}": "JSON inválido: {error}",
    "Scenario settings are valid.": "La configuración del escenario es válida.",
    "Review the scenario settings before running.": "Revisa la configuración del escenario antes de ejecutarlo.",
    "New scenario": "Nuevo escenario", "Open scenario": "Abrir escenario", "Save scenario as": "Guardar escenario como",
    "Point": "Punto", "Loop route": "Repetir ruta",
    "Latitude and longitude define the public local ENU origin.": "La latitud y la longitud definen el origen público del plano ENU local.",
    "Heading is clockwise from true north; zero points north.": "El rumbo se mide en sentido horario desde el norte verdadero; cero apunta al norte.",
    "Unavailable sources do not generate reports.": "Las fuentes no disponibles no generan informes.",
    "Sensor errors describe simulated measurement uncertainty.": "Los errores del sensor describen la incertidumbre de las medidas simuladas.",
    "Select a sensor or vessel first.": "Selecciona primero un sensor o una embarcación.",
    "Click the map to place the selected object.": "Haz clic en el mapa para colocar el objeto seleccionado.",
    "Click the map to add route waypoints. Select another tool to finish.": "Haz clic en el mapa para añadir puntos de paso. Selecciona otra herramienta para terminar.",
    "Click the map to add points, then finish the shape.": "Haz clic en el mapa para añadir puntos y después termina la figura.",
    "A line needs at least two points; a polygon needs at least three.": "Una línea necesita al menos dos puntos y un polígono, al menos tres.",
    "Example scenarios are read-only. Save a copy outside the examples folder.": "Los escenarios de ejemplo son de solo lectura. Guarda una copia fuera de su carpeta.",
    "The destination already exists. Choose another path or explicitly allow replacement.": "El destino ya existe. Elige otra ruta o autoriza expresamente su sustitución.",
    "Duration": "La duración", "Fusion period": "El periodo de fusión", "Fusion start": "El inicio de fusión",
    "Truth integration step": "El paso de integración de la realidad", "Recorded interval end": "El final del intervalo registrado",
    "Origin latitude": "La latitud del origen", "Origin longitude": "La longitud del origen", "Origin height": "La altura del origen",
    "Tracking process noise": "El ruido de proceso del seguimiento", "GOSPA order": "El orden de GOSPA", "GOSPA cutoff": "El corte de GOSPA",
    "Circle radius": "El radio del círculo",
    "A circle requires one centre point.": "Un círculo requiere un único punto central.",
    "Control time": "El instante del control", "Field of view": "La apertura del campo de visión",
    "Truth process noise": "El ruido de movimiento simulado", "Vessel birth time": "El instante de creación de la embarcación",
    "Target east": "La coordenada este del destino", "Target north": "La coordenada norte del destino",
    "Course": "El rumbo", "Control speed": "La velocidad del control",
    "Blackout start": "El inicio de la ausencia", "Blackout end": "El final de la ausencia",
    "Vessel state": "El estado de la embarcación", "Waypoint east": "La coordenada este del punto de paso",
    "Waypoint north": "La coordenada norte del punto de paso", "Waypoint speed": "La velocidad del tramo",
    "Manoeuvre time": "El instante de maniobra", "East velocity": "La velocidad hacia el este", "North velocity": "La velocidad hacia el norte",
    "Annotation coordinate": "La coordenada de la anotación",
    "gate": "umbral de asociación", "timeout": "plazo de caducidad", "initial_velocity_std": "incertidumbre inicial de velocidad",
    "eoir_gate": "umbral angular EO/IR", "max_speed": "velocidad máxima", "max_acceleration": "aceleración máxima",
    "max_turn_rate_deg": "velocidad máxima de giro", "start": "inicio", "end": "final", "delay": "retardo",
    "east": "posición este", "north": "posición norte", "heading_deg": "orientación",
    "period": "periodo", "max_range_m": "alcance máximo", "fov_deg": "apertura",
    "bearing_std_deg": "incertidumbre angular", "range_std_m": "incertidumbre de distancia", "position_std_m": "incertidumbre de posición",
    "offset": "desfase inicial", "send_delay": "espera de envío", "delay_jitter": "variación del retardo",
    "loss_probability": "probabilidad de pérdida en la fuente", "channel_loss_probability": "probabilidad de pérdida en el canal",
    "classification_accuracy": "probabilidad de clasificación correcta", "classification_confidence": "confianza de clasificación comunicada",
    "The simulation epoch must include a UTC offset.": "La época de la simulación debe incluir el desfase respecto a UTC.",
    "A scenario name is required.": "El escenario necesita un nombre.",
    "The configuration exceeds 500000 time steps; shorten the run or increase the periods.": "La configuración supera 500000 pasos temporales; reduce la duración o aumenta los periodos.",
    "Seed must be an integer in [0, 2**32).": "La semilla debe ser un entero en [0, 2**32).",
    "Interactive mode must be a boolean.": "El modo interactivo debe ser un valor booleano.",
    "Map settings and annotations have invalid types.": "La configuración del mapa o las anotaciones tienen tipos inválidos.",
    "Scenario maps use the packaged Iberian atlas.": "Los escenarios utilizan el atlas ibérico incluido en la aplicación.",
    "Interactive controls must be a list.": "Los controles interactivos deben ser una lista.",
    "At least one source must be enabled.": "Debe haber al menos una fuente activa.",
    "Source IDs must be unique.": "Los identificadores de las fuentes deben ser únicos.",
    "Truth IDs must be unique.": "Los identificadores de las embarcaciones simuladas deben ser únicos.",
    "Confirmation requires at least one distinct observation instant.": "La confirmación requiere al menos un instante de observación distinto.",
    "An annotation requires a supported kind.": "La anotación necesita un tipo admitido.",
    "An annotation has too few points.": "La anotación no tiene suficientes puntos.",
    "Unsupported interactive control action.": "Acción de control interactivo no admitida.",
    "A control requires a vessel ID.": "El control necesita un identificador de embarcación.",
    "Visibility control requires a boolean.": "El control de visibilidad necesita un valor booleano.",
    "Each sensor needs a name and a supported kind.": "Cada sensor necesita un nombre y un tipo admitido.",
    "Each vessel requires an ID and four initial state components.": "Cada embarcación necesita un identificador y cuatro componentes del estado inicial.",
    "Initial vessel speed exceeds the configured Live limit.": "La velocidad inicial de la embarcación supera el límite Live configurado.",
    "A declared MMSI must contain nine digits.": "El MMSI declarado debe contener nueve dígitos.",
    "Unsupported vessel classification.": "Clasificación de embarcación no admitida.",
    "Loop route must be a boolean.": "La repetición de la ruta debe indicarse mediante un valor booleano.",
    "Choose waypoints or timed manoeuvres for a vessel, not both.": "Elige puntos de paso o maniobras temporizadas para la embarcación, no ambos.",
    "Annotation points require east and north coordinates.": "Los puntos de las anotaciones necesitan coordenadas este y norte.",
    "Create control requires a vessel configuration.": "El control de creación necesita la configuración de una embarcación.",
    "Created vessel and control identifiers differ.": "Los identificadores de la embarcación creada y del control no coinciden.",
    "Blackout windows require start and end.": "Los periodos de ausencia necesitan un inicio y un final.",
    "Delay window end precedes its start.": "El final de una ventana de retardo es anterior a su inicio.",
    "Each waypoint must be an object.": "Cada punto de paso debe ser un objeto de configuración.",
    "Waypoint speed exceeds the configured Live limit.": "La velocidad del tramo supera el límite Live configurado.",
    "The target simulated time must be finite.": "El instante simulado solicitado debe ser finito.",
    "An experiment session cannot move its clock backwards.": "El reloj de una sesión experimental no puede retroceder.",
    "A detection frame did not contain an observation.": "El mensaje de detección no contenía una observación.",
    "Duplicate source/report identifier.": "Identificador de fuente e informe repetido.",
    "The receiver rejected source registration.": "El receptor ha rechazado el registro de la fuente.",
    "Configured source loss or blackout.": "Pérdida en origen o periodo de ausencia configurado.",
    "Transmission is scheduled after the evaluated interval.": "El envío está programado después del intervalo evaluado.",
    "Configured application-level channel loss.": "Pérdida de mensaje configurada en el canal de la aplicación.",
    "Reception is scheduled after the evaluated interval.": "La recepción está programada después del intervalo evaluado.",
    "An interactive control references an unknown vessel.": "Un control interactivo hace referencia a una embarcación desconocida.",
    "Route has too many segment crossings within one truth step.": "La ruta recorre demasiados tramos en un paso de integración de la realidad.",
    "A created vessel ID already exists.": "El identificador de la embarcación creada ya existe.",
    "The Live session has ended.": "La sesión Live ha terminado.",
    "Select an existing simulated vessel first.": "Selecciona primero una embarcación simulada existente.",
    "The simulated vessel ID already exists.": "El identificador de la embarcación simulada ya existe.",
    "Control speed must be finite and nonnegative.": "La velocidad del control debe ser finita y no negativa.",
    "The new vessel configuration must use its control identifier.": "La configuración de la nueva embarcación debe utilizar el identificador de su control.",
    "A tracking group must share source, kind and observation origin.": "Las observaciones de un grupo de seguimiento deben compartir fuente, tipo e instante de observación.",
    "Observation kind does not match its source context.": "El tipo de observación no coincide con el contexto de su fuente.",
    "Observation origin is later than its receiving cycle.": "El instante de observación es posterior al ciclo que lo incorpora.",
    "Observation origin precedes the internal tracking clock.": "El instante de observación es anterior al reloj interno del seguimiento.",
    "Snapshot time precedes the internal tracking clock.": "El instante de la salida es anterior al reloj interno del seguimiento.",
    "Kinematic association by global Mahalanobis assignment.": "Asociación cinemática mediante asignación global con distancia de Mahalanobis.",
    "Unassigned kinematic report initiated a track.": "Un informe cinemático sin asociación ha iniciado un candidato.",
    "Several confirmed tracks are compatible with the bearing.": "Varias trazas confirmadas son compatibles con la dirección observada.",
    "No confirmed track is compatible with the bearing.": "Ninguna traza confirmada es compatible con la dirección observada.",
    "Unique compatible confirmed track; classification attribute incorporated.": "Existe una única traza confirmada compatible; se ha incorporado su clasificación.",
    "Unique compatible confirmed track; no classification supplied.": "Existe una única traza confirmada compatible; el informe no aporta clasificación.",
    "Unique compatible confirmed track; no classification was reported.": "Existe una única traza confirmada compatible; el informe no aporta clasificación.",
    "Frame payload must be bytes.": "El contenido del mensaje debe ser una secuencia de bytes.",
    "Read size must not be negative.": "El tamaño de lectura no puede ser negativo.",
    "TCP channels require a nonempty set of unique source IDs.": "Los canales TCP necesitan un conjunto no vacío de identificadores de fuente únicos.",
    "TCP network cannot be opened more than once.": "La red TCP no puede abrirse más de una vez.",
    "TCP network is not open.": "La red TCP no está abierta.",
    "A TCP reader did not stop during cleanup.": "Un lector TCP no se ha detenido al cerrar la sesión.",
    "Unknown TCP source ID.": "Identificador de fuente TCP desconocido.",
    "TCP reader failed while receiving a frame.": "El lector TCP ha fallado durante la recepción de un mensaje.",
    "TCP peer closed the persistent channel.": "El otro extremo TCP ha cerrado el canal persistente.",
    "TCP frame transfer failed or exceeded its technical timeout.": "La transferencia TCP ha fallado o ha superado su tiempo límite técnico.",
    "Unsupported experiment format version.": "Versión del formato de experimento no admitida.",
    "Tile provider must be an HTTPS z/x/y template.": "El proveedor cartográfico debe ser una plantilla HTTPS z/x/y.",
    "The tile provider returned an invalid or oversized PNG.": "El proveedor cartográfico ha devuelto un PNG inválido o demasiado grande.",
    "badly formed hexadecimal UUID string": "El UUID tiene un formato hexadecimal inválido",
})


register_translations({
    "Registration coordinate units and datum do not match the declared sensor geometry.": "Las unidades y el datum del registro no coinciden con la geometría declarada del sensor.",
    "This subset requires WGS84 ellipsoidal degree/metre locations.": "Este subconjunto necesita posiciones WGS84 elipsoidales en grados y metros.",
    "Geographic location is outside valid longitude/latitude bounds.": "La posición geográfica está fuera de los límites válidos de longitud y latitud.",
    "This subset requires degree/metre bearings relative to true north.": "Este subconjunto necesita direcciones en grados y distancias en metros respecto al norte verdadero.",
    "A true-north azimuth in [0, 360) is required.": "Se necesita un acimut respecto al norte verdadero en [0, 360).",
    "Range must not be negative.": "La distancia no puede ser negativa.",
    "Registration must declare exactly one supported sensor kind.": "El registro debe declarar exactamente un tipo de sensor admitido.",
    "The source registry accepts registration, status and detections only.": "El registro de fuentes solo acepta mensajes de registro, estado y detección.",
    "A nonnegative integer sequence is required.": "Se necesita una secuencia de enteros no negativos.",
    "An ID domain is required.": "Se necesita un dominio de identificadores.",
    "Timestamp is outside the ULID interval.": "La marca temporal está fuera del intervalo ULID.",
    "Observation shape does not match its sensor kind.": "Las dimensiones de la observación no coinciden con su tipo de sensor.",
    "Only AIS reports an MMSI in this subset.": "En este subconjunto solo AIS comunica un MMSI.",
    "A nonempty protobuf payload below 4 MiB is required.": "Se necesita un mensaje protobuf no vacío de menos de 4 MiB.",
    "Observation, transmission and reception times are out of order.": "Los instantes de observación, envío y recepción no están ordenados.",
    "Detection source does not match its registered context.": "La fuente de la detección no coincide con su contexto registrado.",
    "Message is from an unknown source.": "El mensaje procede de una fuente desconocida.",
    "Source must register before sending status or detections.": "La fuente debe registrarse antes de enviar estados o detecciones.",
    "Only EO/IR reports classifications in this subset.": "En este subconjunto solo EO/IR comunica clasificaciones.",
    "Classification confidence requires a classification.": "La confianza de clasificación necesita una clasificación asociada.",
    "Unsupported ICD version.": "Versión ICD no admitida.", "Status interval must be positive.": "El intervalo de estado debe ser positivo.",
    "Malformed SAPIENT protobuf payload.": "El mensaje protobuf SAPIENT tiene un formato incorrecto.",
    "Registered sensor kind differs from the public source configuration.": "El tipo de sensor registrado difiere de la configuración pública de la fuente.",
    "Status mode was not declared in registration.": "El modo del estado no se ha declarado en el registro.",
    "Source must send status before detections.": "La fuente debe enviar su estado antes de las detecciones.",
    "Mode settle time must not be negative.": "El tiempo de estabilización del modo no puede ser negativo.",
    "This subset reports independent detections without local tracking.": "Este subconjunto comunica detecciones independientes sin seguimiento local.",
    "This subset does not advertise task command support.": "Este subconjunto no anuncia la aceptación de órdenes de tareas.",
    "Registration must declare its detection geometry.": "El registro debe declarar la geometría de sus detecciones.",
    "Registration acknowledgement requires a destination.": "La aceptación del registro necesita un destinatario.",
    "Detection geometry does not match its registered sensor kind.": "La geometría de la detección no coincide con el tipo de sensor registrado.",
    "AIS registration must declare id as MMSI.": "El registro AIS debe declarar el campo id como MMSI.",
    "Status must carry the public node position and orientation.": "El estado debe incluir la posición y la orientación públicas del nodo.",
    "This subset uses a range/bearing field of view.": "Este subconjunto utiliza un campo de visión definido por distancia y dirección.",
    "Status field of view needs a valid horizontal extent.": "El campo de visión del estado necesita una apertura horizontal válida.",
    "Status field of view needs a positive range.": "El campo de visión del estado necesita un alcance positivo.",
    "Message type is outside the implemented SAPIENT subset.": "El tipo de mensaje queda fuera del subconjunto SAPIENT implementado.",
    "EO/IR registration must declare both supported vessel classes.": "El registro EO/IR debe declarar las dos clases de embarcación admitidas.",
    "Declared AIS id must be a nine-digit MMSI with a location.": "El campo id declarado por AIS debe ser un MMSI de nueve dígitos acompañado de una posición.",
    "Detection confidence must be in [0, 1].": "La confianza de la detección debe estar en [0, 1].",
    "This subset uses a single reported classification.": "Este subconjunto utiliza una sola clasificación comunicada.",
    "This subset reports horizontal bearings without an elevation measurement.": "Este subconjunto comunica direcciones horizontales sin una medida de elevación.",
    "Classification requires an azimuth-only EO/IR report and a declared class.": "La clasificación necesita un informe EO/IR de solo acimut y una clase declarada.",
    "Classification confidence must be in [0, 1].": "La confianza de la clasificación debe estar en [0, 1].",
    "Sensor profile identifier must be text.": "El identificador del perfil de sensor debe ser texto.",
    "Arrival-stop control requires a boolean.": "La orden de llegada con parada requiere un valor booleano.",
    "Vessel display name must be text.": "El nombre de la embarcación debe ser texto.",
    "Per-source vessel availability must be boolean.": "La disponibilidad por fuente debe ser un valor booleano.",
    "Scenario motion limits must be an object.": "Los límites del modelo de movimiento deben ser un objeto.",
    "Initial vessel speed exceeds the scenario maximum speed.": "La velocidad inicial de la embarcación supera la velocidad máxima del escenario.",
    "Waypoint speed exceeds the scenario maximum speed.": "La velocidad del tramo supera la velocidad máxima del escenario.",
    "Motion max_speed": "Velocidad máxima del modelo",
    "Motion max_acceleration": "Aceleración máxima del modelo",
    "Motion max_turn_rate_deg": "Velocidad máxima de giro del modelo",
    "Unsupported simulated AIS class.": "Clase AIS simulada no admitida.",
    "Unsupported AIS navigation status.": "Estado de navegación AIS no admitido.",
    "Unsupported route end behaviour.": "Comportamiento de fin de ruta no admitido.",
    "Availability requires a source kind and a boolean.": "La disponibilidad requiere un tipo de fuente y un valor booleano.",
    "Source availability requires a boolean.": "La disponibilidad de la fuente requiere un valor booleano.",
    "The requested truth time is outside the retained history.": "El instante solicitado queda fuera del historial de referencia conservado.",
    "Simulated motion exceeded finite numeric representation; reduce the numeric magnitudes.": "El movimiento simulado ha superado la representación numérica finita; reduce las magnitudes numéricas.",
    "Tracking retention must keep at least two states.": "El historial de seguimiento debe conservar al menos dos estados.",
    "Temporal mode must be reference or available.": "El modo temporal debe ser reference o available.",
    "Temporal mode must be reference, available or immediate.": "El modo temporal debe ser reference, available o immediate.",
    "Immediate processing does not use a cycle interval or a group wait.": "El procesamiento inmediato no utiliza intervalo de ciclo ni espera de grupo.",
    "Immediate processing uses neither --cycle nor --group-wait.": "El procesamiento inmediato no utiliza --cycle ni --group-wait.",
    "An immediate report must belong to the current reception instant.": "El informe debe pertenecer al instante de recepción actual para el procesamiento inmediato.",
    "An immediate cohort must be released at its reception instant.": "Los informes simultáneos se incorporan en el instante de recepción con el procesamiento inmediato.",
    "Observation origin is later than complete reception.": "El instante de observación es posterior a la recepción completa.",
    "Native tracking did not expose every report decision.": "El seguimiento nativo no ha proporcionado la decisión de cada informe.",
})
