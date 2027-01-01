"""Three desktop workspaces consuming independent, data-only application services.

The console never constructs a world or a source simulator. The simulator owns
truth and sends its public products through TCP. Analysis reads stored outputs.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict
import math
from collections import OrderedDict
from pathlib import Path
import sqlite3
from threading import Lock
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .config import (CONSOLE_PUBLICATION_PERIOD, DEFAULT_REFERENCE_CYCLE_INTERVAL,
                     MAX_REFERENCE_CYCLE_INTERVAL, MIN_REFERENCE_CYCLE_INTERVAL, ScenarioConfig, SensorConfig)
from .configuration_panel import ConfigurationEditor
from .compact_dialog import CampaignDialog
from .desktop_controls import PresentationDialog, load_presentation, save_presentation
from .dock_panel import DockPanel
from .edit_helpers import PresentationAliases
from .identity import next_test_mmsi
from .provenance import source_provenance
from .report_details import open_report_detail, report_status_label
from .source_connections import SourceConnectionsTable, source_time, STATE_HELP, TECHNICAL_ERROR_HELP
from .analysis_controls import TimeText, format_age, format_time
from . import __version__
from .help_dialog import HelpDialog
from .i18n import register_translations, restore_language, set_language, signals, tr, translate_widget_tree
from . import i18n
from .map_credits import show_map_credits
from .map_view import MapWidget
from .presentation_units import course_degrees, format_course, format_speed, speed_from_mps
from .presentation import report_at_time
from .project_paths import data_root, individual_recordings_directory, preferred_directory
from .scenario_catalog import LibraryComboBox, ScenarioCatalog
from .scenario_editor import ScenarioEditor
from .recording_dialog import RecordingManagerDialog
from .inspector_panel import InspectorPanel
from .element_inspector import (ais_cadence_row, ais_class_row, horizontal_major_axis_std, inspector_row,
                                inspector_section, internal_track_rows, latest_reported_ais_class,
                                maintenance_summary, sensor_support_row, source_header, source_observation_row)
from .geographic_formats import display_coordinate_format, format_position
from .rc_analysis import UnifiedAnalysis as AnalysisPane
from .desktop_views import _button, _public_config
from .vessel_creation_dialog import VesselCreationDialog
from .annotation_tools import AnnotationDraft
from .geometry import enu_to_wgs84
from .live_reference import reference_in_frame
from .geographic_formats import geographic_to_enu
from .scenario_origin import ScenarioOriginDialog
from .sapient_measurement import original_sapient_measurement
from .temporal import DEFAULT_DATA_GROUP_WAIT

register_translations({
    "Could not save the simulated reference.": "No se ha podido guardar la referencia simulada.",
    "Calculating GOSPA for the closed recording…": "Calculando GOSPA para la grabación cerrada…",
    "GOSPA saved for {count} publications.": "GOSPA guardado para {count} publicaciones.",
    "Could not save GOSPA for {recording}.": "No se ha podido guardar GOSPA para {recording}.",
    'Edit': 'Edición', 'Undo scenario': 'Deshacer escenario', 'Redo scenario': 'Rehacer escenario',
    'Confirmation': 'Confirmación',
    'Calculated distance to track': 'Distancia calculada a la traza',
    'Used to update the track': 'Utilizadas para actualizar la traza',
    'Other receivers of the same AIS product': 'Otros receptores del mismo producto AIS',
    'Duplicate receptions: {count}': 'Recepciones duplicadas: {count}',
    'No track or attribute update': 'Sin actualización de la traza ni de sus atributos',
    'When the Console resolved the report.': 'Cuando la Consola resolvió el informe.',
    'Horizontal position standard deviation, major axis.': 'Desviación típica de la posición horizontal en el eje mayor.',
    'Associated reports': 'Informes asociados',
    '{count} associated reports · Double-click to inspect': '{count} informes asociados · Doble clic para consultar',
    'Source details…': 'Detalle de la fuente…',
    'Accepted': 'Aceptado', 'Pending': 'Pendiente', 'Rejected': 'Rechazado',
    'Last kinematic observation': 'Última observación cinemática',
    'State projected to publication': 'Estado proyectado a la publicación',
    'Angles in degrees; distances in metres when present.':
        'Ángulos en grados; distancias en metros cuando están presentes.',
    'Azimuth is referenced to true north.': 'El acimut toma como referencia el norte verdadero.',
    'Latitude and longitude in degrees; height in metres when present.':
        'Latitud y longitud en grados; altura en metros cuando está presente.',
    'WGS84 ellipsoidal reference.': 'Referencia al elipsoide WGS84.',
    'Received geometry and published estimate at the reference instant; not a sensor range measurement.':
        'Geometría recibida y estimación publicada en el instante indicado; no es una medida de distancia del sensor.',
    'Full source timestamps are available in its Inspector details.':
        'Las marcas temporales completas están en el detalle de la fuente del Inspector.',
    'EO/IR reports azimuth only; range is not measured.':
        'EO/IR comunica solo el acimut; no mide distancia.',
    'Decoded bearing (radians from east)': 'Demora interna (radianes desde el este)',
    'Physical local reception when recorded; otherwise relative session time. Hover for date, UTC offset and age.':
        'Recepción física local cuando está registrada; en otro caso, tiempo relativo de sesión. Consulta fecha, desfase UTC y antigüedad en la ayuda.',
    'Pause the shared clock, including tracking maintenance after the simulator ends.':
        'Pausa el reloj compartido, incluido el mantenimiento de trazas tras terminar el simulador.',
    'Finish the active experiment before changing processing mode.':
        'Finaliza el experimento activo antes de cambiar el modo de procesamiento.',
    'Console processing mode or publication period differs from the simulator execution.':
        'El modo de procesamiento o el periodo de publicación de la Consola difiere del Simulador.',
    'About Coastal Fusion': 'Acerca de Coastal Fusion',
    'Add an enabled sensor to run the scenario.': 'Añade un sensor habilitado para ejecutar el escenario.',
    'Edit velocity vector': 'Editar vector de velocidad',
    'Cancel velocity edit': 'Cancelar edición de velocidad', 'Cancel route': 'Cancelar trazado de ruta',
    'The initial vector is edited. An active route or a command at time zero can set the movement at execution start.':
        'Se edita el vector inicial. Una ruta activa o una orden en el instante cero pueden fijar el movimiento al iniciar la ejecución.',
    'Workspaces': 'Espacios de trabajo',
    'Cancel vessel creation': 'Cancelar creación de embarcación',
    'Experiment': 'Experimento',
    'Pause experiment': 'Pausar experimento',
    'Continue experiment': 'Continuar experimento',
    'Pauses the simulator and the shared experimental clock. Analysis playback is independent.':
        'Pausa el Simulador y el reloj experimental compartido. La reproducción de Análisis es independiente.',
    'Normal mode · 1×': 'Modo normal · 1×',
    'Test mode · Acceleration available': 'Modo pruebas · Aceleración disponible',
    'Select the scenario origin': 'Selecciona el origen del escenario',
    'Select the scenario origin before creating objects.': 'Selecciona el origen del escenario antes de crear objetos.',
    'Select origin · Click the map · Esc: cancel': 'Seleccionar origen · Haz clic en el mapa · Esc: cancelar',
    'Cancel origin selection': 'Cancelar selección de origen',
    'Cancel measurement': 'Cancelar medición',
    'Cancel annotation': 'Cancelar anotación',
    'Cancel active tool': 'Cancelar herramienta activa',
    'Cancel placement': 'Cancelar colocación',
    'Received sensor coverage': 'Cobertura comunicada por sensores',
    'Coverage comes from received SAPIENT StatusReports; it does not change tracking.':
        'La cobertura procede de StatusReport SAPIENT recibidos; no modifica el seguimiento.',
    'Original SAPIENT measurement': 'Medida SAPIENT original',
    'Decoded geometry': 'Geometría interpretada',
    'Azimuth': 'Acimut', 'Range': 'Distancia', 'Latitude': 'Latitud', 'Longitude': 'Longitud',
    'Ellipsoidal height': 'Altura elipsoidal', 'Coordinate system': 'Sistema de coordenadas',
    'Datum': 'Datum', 'Decimal degrees': 'Grados decimales',
})


register_translations({
    'Historical sources':'Histórico de fuentes',
    'No historical sources.':'No hay fuentes históricas.',
    'Last report':'Último informe', 'No data':'Sin datos',
    'Open demonstration scenario':'Abrir escenario de demostración',
    'Go to port or area…':'Ir a puerto o zona…', 'Port or area':'Puerto o zona',
    'Create vessels in Simulator while it is stopped.':'Crea las embarcaciones en el Simulador detenido.',
    'Annotation label (optional)':'Etiqueta de la anotación (opcional)',
    'Source report change queued for the next simulation step.':'El cambio de informes se aplica en el siguiente avance de la simulación.',
    'Recording name (optional)':'Nombre de grabación (opcional)', 'Test mode':'Modo pruebas',
    'Defined duration':'Duración definida', 'Continuous':'Continua', 'Repeat scenario':'Repetir escenario',
    'Stop reception and simulator before changing test mode.':'Detén la recepción y el simulador para cambiar de modo.',
    'Stop reception and the simulator to change mode. Normal mode uses 1×; test mode permits acceleration and one recording per execution.':'Detén la recepción y el simulador para cambiar de modo. El modo normal utiliza 1×; pruebas permite acelerar y graba cada ejecución por separado.',
    'Test mode speed for the simulator and its tracking maintenance after emission.':
        'Velocidad del modo pruebas para el Simulador y el mantenimiento tras la emisión.',
    'Go to coastal area…':'Ir a zona marítima…', 'Coastal area':'Zona marítima',
    'Detach simulator':'Desacoplar Simulador', 'Detach analysis':'Desacoplar Análisis',
    'New scenario':'Nuevo escenario',
    'Scenario parameters…':'Parámetros del escenario…',
    'Scenario parameters':'Parámetros del escenario',
    'Workspace windows':'Ventanas',
    'Dock simulator':'Reacoplar Simulador',
    'Dock analysis':'Reacoplar Análisis',
    'Reset analysis panels':'Restablecer paneles de Análisis',
    'F6 · Pause the shared clock, including tracking maintenance after the simulator ends.':
        'F6 · Pausa el reloj compartido, incluido el mantenimiento de trazas tras terminar el Simulador.',
    'F6 · Continue the shared experiment clock.':
        'F6 · Reanuda el reloj compartido del experimento.',
    'F6 is available while the simulator runs or tracking maintenance continues.':
        'F6 está disponible durante la simulación y el mantenimiento de trazas.',
    'Stop the simulator to edit its initial configuration.':'Detén el simulador para editar su configuración inicial.',

    'Session name (optional)':'Nombre de sesión (opcional)', 'Surveillance session':'Sesión de vigilancia',
    'New session…':'Crear nueva sesión…', 'Close session':'Cerrar sesión', 'Whole session':'Toda la sesión',
    'Execution':'Ejecución', 'Executions':'Ejecuciones', 'Session time':'Tiempo de sesión',
    'Local time':'Tiempo local', 'Created':'Creación', 'Creation time unavailable':'Creación no registrada',
    'Localiz.':'Localiz.', 'Omissions':'Omisiones', 'False':'Falsas',
    'Track numbers exhausted. Existing tracks continue; create a new surveillance session to initiate new tracks.':'Numeración de trazas agotada. El seguimiento existente continúa; crea una nueva sesión de vigilancia para iniciar trazas nuevas.',
    'Geography preview; Apply confirms and Discard restores the scenario.':'Previsualización geográfica: Aplicar confirma y Descartar restaura el escenario.',
    "File": "Archivo", "View": "Vista", "Tools": "Herramientas", "Settings": "Configuración",
    "Automatic clock": "Reloj automático", "Start": "Iniciar", "Resume": "Reanudar", "Restart": "Reiniciar",
    "Use this tool in the Simulator workspace.": "Utiliza esta herramienta en el espacio Simulador.",
    "LOST duration (s)": "Duración de LOST (s)",
    "Centre plots": "Recentrar gráficas", "AoI track": "Traza para AoI",
    "All confirmed tracks (mean)": "Todas las confirmadas (media)",
    "Recorded truth is an evaluation overlay. It does not modify stored tracks or metrics.": "La referencia verdadera grabada es una superposición de evaluación. No modifica trazas ni métricas almacenadas.",
    "Final simulation state. Select an editor object or tool to edit the initial scenario.": "Estado final de la simulación. Selecciona un objeto o una herramienta del editor para editar el escenario inicial.",
    "Localisation cost": "Contribución de localización", "Missed cost": "Contribución de no detectados",
    "False-track cost": "Contribución de falsas trazas",
    "Waiting for receiver": "Esperando receptor", "connected": "Conectado", "reconnecting": "reconectando",
    "Last publication": "Última publicación",
    "Type": "Tipo", "Source": "Fuente", "Track": "Traza", "Report": "Informe",
    "Help": "Ayuda", "Panels": "Paneles", "Language": "Idioma", "Exit": "Salir",
    "Open scenario…": "Abrir escenario…", "Save scenario as…": "Guardar escenario como…",
    "Auto fit": "Ajustar vista", "Create vessel…": "Crear embarcación…",
    "Create simulated vessel": "Crear embarcación simulada", "Cancel": "Cancelar",
    "Measure distance and bearing": "Medir distancia y demora",
    "Presentation preferences…": "Preferencias de presentación…", "Advanced settings": "Configuración avanzada",
    "Simulated vessel": "Embarcación simulada", "Visible for sensors": "Visible para sensores",
    "prepared": "preparado", "running": "en ejecución", "paused": "en pausa", "completed": "completado",
    "stopped": "detenido", "failed": "fallido", "Expired at": "Caducidad", "Event": "Evento", "Details": "Detalles",
    "Surveillance console": "Consola de vigilancia", "Simulator": "Simulador", "Analysis": "Análisis",
    "Activate reception": "Activar recepción", "Stop reception": "Detener recepción",
    "Waiting for sources": "Esperando fuentes", "Reception stopped": "Recepción detenida",
    "Source connections": "Conexiones de fuentes", "Track properties": "Propiedades de la traza",
    "Simulator control": "Control del simulador", "Open full editor": "Abrir editor completo",
    "Fixed duration": "Duración fija", "Continuous simulation": "Simulación continua",
    "Start simulator": "Iniciar simulador", "Pause simulator": "Pausar simulador",
    "Continue simulator": "Continuar simulador", "Stop simulator": "Detener simulador",
    "Restart simulator": "Reiniciar simulador", "Simulated clock": "Reloj simulado",
    "Real-time sources": "Fuentes de tiempo real", "Data port": "Puerto de datos",
    "Show simulated reality": "Mostrar realidad simulada", "No local simulation": "Sin simulación local",
    "Open recording…": "Abrir grabación…", "Export recording…": "Exportar grabación…",
    "Open compact capture…": "Abrir captura compacta…", "Open campaign…": "Abrir campaña…",
    "Open saved figure…": "Abrir figura guardada…",
    "Aggregate results…": "Resultados agregados…", "Retained states…": "Estados conservados…",
    "Compare captures…": "Comparar capturas…",
    "No recording loaded": "No hay ninguna grabación abierta",
    "Reports": "Informes", "Metrics": "Métricas", "Property": "Propiedad", "Value": "Valor",
    "Origin": "Procedencia", "Age": "Antigüedad", "Connection": "Conexión", "Registration": "Registro",
    "{time} · {age} ago": "{time} · hace {age}",
    "Last reception": "Última recepción", "Received": "Recibidos", "Rejected": "Rechazados",
    "No navigation status reported": "No comunicado",
    "Navigation status reported by this source for the track's MMSI.":
        "Estado de navegación comunicado por esta fuente para el MMSI de la traza.",
    "Technical error": "Error técnico", "No reference": "Sin referencia",
    "All tracks": "Todas las trazas", "Report page": "Página de informes",
    "Generate seed": "Generar semilla", "Advanced settings…": "Configuración avanzada…",
    "Apply course and speed": "Aplicar rumbo y velocidad", "Stop vessel": "Detener embarcación",
    "Guide on map": "Guiar en el mapa", "All sources": "Todas las fuentes",
    "Reception is independent of simulator playback.": "La recepción funciona independientemente de la ejecución del simulador.",
    "Only simulated reality is changed by these controls.": "Estos controles modifican únicamente la realidad simulada.",
    "A local simulator is not running.": "No hay un simulador local en ejecución.",
    "Activate the console in simulated-clock mode first.": "Activa primero la Consola con reloj simulado.",
    "Stop the simulator before changing the scenario.": "Detén el simulador antes de cambiar el escenario.",
    "Apply or revert the advanced JSON draft first.": "Aplica o descarta primero el borrador JSON avanzado.",
    "Advanced Console settings…": "Configuración avanzada de la Consola…",
    "Processing policy": "Política de procesamiento",
    "By available groups (available)": "Por grupos disponibles (available)",
    "By cycles (reference)": "Por ciclos (reference)",
    "Immediate processes complete reports without a scheduled wait. Available groups wait for the group window. Cycles wait for the next processing boundary.": "Inmediato procesa los informes completos sin espera programada. Por grupos disponibles espera al cierre de la ventana del grupo. Por ciclos espera al siguiente corte de procesamiento.",
    "Cycle interval (s)": "Intervalo del ciclo (s)",
    "Time between processing cycles, in seconds. Publications remain at 1 s.": "Tiempo entre ciclos de procesamiento, en segundos. La publicación se mantiene en 1 s.",
    "Group wait (s)": "Espera del grupo (s)",
    "Time from the first complete valid reception of a source and origin to the group's admission deadline.":
        "Tiempo desde la primera recepción completa y válida de una fuente y origen hasta el límite de admisión del grupo.",
    "Scenarios folder…": "Carpeta de escenarios…", "Choose scenarios folder": "Elegir carpeta de escenarios",
    "Open another scenario…": "Abrir otro escenario…", "Choose a scenario": "Elegir escenario",
    "Open a scenario from the configured folder.": "Abre un escenario de la carpeta configurada.",
    "Positions and evaluations are published every second with all policies.": "Las posiciones y las evaluaciones se publican cada segundo con todas las políticas.",
    "Tracks are published every second with all policies.": "Las trazas se publican cada segundo con todas las políticas.",
    "Stop Console reception before changing the processing policy.": "Detén la recepción de la Consola para cambiar la política de procesamiento.",
    "Test mode active": "Modo pruebas activo",
    "Test mode allows faster simulation and a separate recording per exercise. Change it with the Simulator and reception stopped.": "El modo pruebas permite acelerar la simulación y separar la grabación de cada ejercicio. Cámbialo con el Simulador y la recepción detenidos.",
    "Cannot change clock mode during reception.": "No se puede cambiar el reloj durante la recepción.",
    "Waiting for a local simulator clock; no observations are assumed.": "Esperando el reloj de un simulador local; no se suponen observaciones.",
    "Position AoI": "AoI de posición", "Identity AoI": "AoI de identidad", "Class AoI": "AoI de clase",
    "Observation origin": "Origen de observación", "Prediction cycles": "Ciclos de predicción",
    "DROP visibility (s)": "Permanencia visual de DROP (s)",
    "Track display states…": "Estados visuales de seguimiento…",
    "Display policy only; filter expiry takes priority.": "Solo presentación: la caducidad del filtro tiene prioridad.",
    "Reception age (wall s)": "Tiempo desde recepción (s reales)",
    "Achieved speed": "Velocidad alcanzada",
    "Enable simulated reports": "Activar informes simulados",
    "Disable simulated reports": "Desactivar informes simulados",
    "Vessel creation is queued. Continue the simulator to apply its birth event.": "La creación está en cola. Continúa el simulador para aplicar el nacimiento de la embarcación.",
    "Click once to place the vessel, or press Escape to cancel.": "Haz un clic para colocar la embarcación o pulsa Escape para cancelar.",
    "Events": "Eventos", "Continuity": "Continuidad", "Recording page": "Página de grabación",
    "Complete recording; these tables are independent of the playback cursor.": "Grabación completa: estas tablas son independientes del cursor de reproducción.",
    "This report was not available at the selected instant.": "Este informe no estaba disponible en el instante seleccionado.",
    "Connected": "Conectada", "Disconnected": "Desconectada", "Registered": "Registrada",
    "Receiving": "Recibiendo", "Show recorded reference": "Mostrar referencia grabada",
    "Commanded speed": "Velocidad ordenada", "Commanded course": "Rumbo ordenado",
    "Recorded reference: {count} positions":"Referencia grabada: {count} posiciones",
    "No reference at this recorded instant":"Sin referencia en este instante grabado",
    "Connected without recent observations":"Conectada sin observaciones recientes",
    "Internal track ID":"ID interno de traza", "Historical contributors":"Fuentes que han contribuido (histórico)",
    "Recent contributors (≤ {seconds:g} s)":"Contribuciones recientes (≤ {seconds:g} s)",
    "Current observation":"Observación actual", "Cannot be inferred from discrete reports":"No puede asegurarse con informes discretos",
    "Latest received report":"Último informe recibido", "Latest observation origin":"Origen de observación más reciente",
    "Latest incorporation":"Última incorporación",
    "Time (s)":"Tiempo (s)",
    "Availability requires a source kind and a boolean.": "La disponibilidad requiere un tipo de fuente y un valor booleano.",
    "Vessel display name must be text.": "El nombre de la embarcación debe ser texto.",
    "Per-source vessel availability must be boolean.": "La disponibilidad por fuente debe ser un valor booleano.",
    "Unsupported simulated AIS class.": "Clase AIS simulada no admitida.",
    "Unsupported AIS navigation status.": "Estado de navegación AIS no admitido.",
    "Unsupported route end behaviour.": "Comportamiento de fin de ruta no admitido.",
    "World history limit must be at least two states.": "El historial de la realidad debe conservar al menos dos estados.",
    "The requested truth time is outside the retained history.": "El instante solicitado queda fuera del historial de referencia conservado.",
})


def _console_display_lifecycle(active, statistics, presentation, session_id):
    """Read lifecycle signals for visual budgets without altering receiver state."""
    execution = statistics.get('execution') or {}
    presentation = presentation or {}
    same_execution = bool(execution.get('id') and presentation.get('execution_id') == execution['id']
                          and presentation.get('session_id') == session_id)
    terminal = (not active or execution.get('state') == 'completed'
                or same_execution and presentation.get('state') in {'completed', 'stopped', 'failed'})
    paused = bool(active and (
        statistics.get('paused') and (not terminal or statistics.get('post_run_active'))
        or not terminal and same_execution and presentation.get('state') == 'paused'))
    post_run = statistics.get('post_run_active')
    realtime = statistics.get('effective_clock_mode') == 'realtime'
    return {'paused': paused, 'completed': bool(terminal),
            'clock_advancing': bool(active and (post_run or realtime)),
            'rate': statistics.get('coasting_rate') if post_run else 1.0 if realtime else None}


def _console_reference(presentation, map_origin, stamp, execution_id):
    """Express detached display points in the Console's public map frame."""
    config = presentation['configuration']
    origin = (config.origin_latitude, config.origin_longitude, config.origin_height)
    return reference_in_frame(presentation['truth'], origin, map_origin, stamp, execution_id)


class _WorkspaceTabs(QtWidgets.QTabWidget):
    """A hidden workspace must not impose its minimum height on Console docks."""

    def minimumSizeHint(self):
        page = self.currentWidget()
        if page is None:
            return QtCore.QSize(0, 0)
        hint = page.minimumSizeHint().expandedTo(page.minimumSize())
        border = 2*self.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_DefaultFrameWidth)
        return hint + QtCore.QSize(border, border)


class ProductWindow(QtWidgets.QMainWindow):
    """Owns services and their Qt adapters, not a second tracking engine."""

    PROCESSING_LABELS = {
        "available": "By available groups (available)",
        "reference": "By cycles (reference)",
        "immediate": "Immediate",
    }
    CAUSAL_RECEPTION_PORT = 50176
    DEFAULT_GROUP_WAIT = DEFAULT_DATA_GROUP_WAIT

    def __init__(self, *, recording_directory=None, reception_port=None, causal_input=False, parent=None):
        super().__init__(parent)
        from .reception import ReceptionService
        icon = QtGui.QIcon(str(data_root() / "assets" / "app.ico"))
        QtWidgets.QApplication.instance().setWindowIcon(icon)
        self.setWindowIcon(icon)
        self.catalog = ScenarioCatalog()
        self.preferences = load_presentation()
        self.preferences["evaluation_mode"] = False
        storage_settings = i18n.settings()
        self.recording_limit_mb = float(storage_settings.value("recordingLimitMiB", 512))
        self.recording_limit_minutes = int(storage_settings.value("recordingLimitMinutes", 0))
        saved_directory = storage_settings.value("recordingDirectory", "")
        if recording_directory is not None:
            self.recording_directory = Path(recording_directory).resolve()
        else:
            self.recording_directory = preferred_directory(
                saved_directory, individual_recordings_directory(), individual_recordings_directory()
            )
        self.recording_directory.mkdir(parents=True, exist_ok=True)
        selected_mode = storage_settings.value("console/processingPolicy", "available")
        if selected_mode not in self.PROCESSING_LABELS:
            selected_mode = "available"
        try:
            cycle_interval = float(storage_settings.value("console/cycleInterval", DEFAULT_REFERENCE_CYCLE_INTERVAL))
        except (TypeError, ValueError):
            cycle_interval = DEFAULT_REFERENCE_CYCLE_INTERVAL
        if not MIN_REFERENCE_CYCLE_INTERVAL <= cycle_interval <= MAX_REFERENCE_CYCLE_INTERVAL:
            cycle_interval = DEFAULT_REFERENCE_CYCLE_INTERVAL
        cycle_interval = round(cycle_interval, 3)
        self.causal_input = causal_input
        try:
            group_wait = float(storage_settings.value("console/groupWait", self.DEFAULT_GROUP_WAIT))
        except (TypeError, ValueError):
            group_wait = self.DEFAULT_GROUP_WAIT
        self._group_wait = group_wait if .001 <= group_wait <= 60. else self.DEFAULT_GROUP_WAIT
        self.receiver = ReceptionService(desktop_temporal_mode=selected_mode, desktop_cycle_interval=cycle_interval,
                                         **({"causal_input": True, "data_group_wait": self._group_wait} if causal_input else {}))
        default_port = self.CAUSAL_RECEPTION_PORT if causal_input else 50000
        self.reception_port = default_port if reception_port is None else int(reception_port)
        self.simulator = None
        self.aliases = PresentationAliases()
        self.selected_track = None
        self.selected_report_id = None
        self.selected_sensor_id = None
        self._last_console_key = None
        self._console_context_key = None
        self._last_sim_key = None
        self._show_simulation_result = False
        self._session_id = None
        self._vessel_dialog = None
        self._origin_dialog = None
        self._origin_pick_active = False
        self._placement_vessel = None
        self._placement_kind = None
        self._vector_edit_vessel = None
        self._console_draft = AnnotationDraft()
        self._console_annotations = []
        self._original_measurement_cache = OrderedDict()
        self._annotation_label = ''
        self._syncing = False
        self._last_error = ""
        self._track_number_notice = False
        self._rate_sample = None
        self._achieved_rate = None
        self._recording_reader = None
        self._recording_reader_path = None
        self._recording_evaluation_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="recording-gospa")
        self._recording_evaluation_lock = Lock()
        self._recording_evaluations = {}
        self._closing_after_evaluation = False
        self._closed = False
        self.resize(QtCore.QSize(1500, 950).boundedTo(self.screen().availableSize() * .94))
        self.setObjectName("coastalFusionProduct")
        self.setDockOptions(QtWidgets.QMainWindow.DockOption.AllowNestedDocks |
                            QtWidgets.QMainWindow.DockOption.AllowTabbedDocks)
        self.spaces = _WorkspaceTabs()
        self.spaces.setObjectName("productSpaces")
        self.setCentralWidget(self.spaces)
        self._build_console(reception_port)
        self._build_console_settings(selected_mode, cycle_interval)
        self._build_simulator()
        self.analysis = AnalysisPane(self.preferences)
        self.analysis.evaluation_pending = self._evaluation_pending
        self.analysis.map.set_display_aliases(True, aliases=self.aliases)
        self.analysis.map.set_track_status_policy()
        self.prediction_cycles = 3
        self.drop_seconds = 5.0
        self.lost_seconds = 5.0
        self._apply_track_display_policy()
        self.analysis.frame_changed.connect(lambda *_: self.refresh_properties())
        self.analysis.inspectionChanged.connect(self._inspect_analysis)
        self.analysis.status_message.connect(self.statusBar().showMessage)
        self.spaces.addTab(self.analysis, "Analysis")
        self._build_docks()
        self.analysis.recording_opened.connect(self._clear_selection)
        from .workspace_windows import WorkspaceWindows
        self.workspace_windows = WorkspaceWindows(self, (self.console, self.simulation_page, self.analysis))
        self._build_experiment_toolbar()
        self._build_menus()
        self.editor.history_navigation_requested.connect(self.cancel_tool)
        self.editor.history_changed.connect(self._refresh_history_actions)
        self.editor.clipboard_changed.connect(self._refresh_history_actions)
        QtWidgets.QApplication.instance().installEventFilter(self)
        self._build_workspace_navigation()
        self._restore_console_layout()
        self.spaces.currentChanged.connect(self._space_changed)
        self.console_map.track_reports_requested.connect(lambda value: self._open_track_reports(0, value))
        self.analysis.map.track_reports_requested.connect(lambda value: self._open_track_reports(2, value))
        self.console_map.track_selected.connect(lambda value, space=0: self._inspect_from_space(space, self._select_track, value))
        self.analysis.map.track_selected.connect(lambda value, space=2: self._inspect_from_space(space, self._select_track, value))
        self.console_map.report_selected.connect(lambda value, space=0: self._inspect_from_space(space, self._select_report, value))
        self.analysis.map.report_selected.connect(lambda value, space=2: self._inspect_from_space(space, self._select_report, value))
        self.console_map.sensor_selected.connect(lambda value, space=0: self._inspect_from_space(space, self._select_sensor, value))
        self.analysis.map.sensor_selected.connect(lambda value, space=2: self._inspect_from_space(space, self._select_sensor, value))
        self.sim_map.sensor_selected.connect(lambda value: self._inspect_from_space(1, self._select_sensor, value))
        self.editor.status_message.connect(self.statusBar().showMessage)
        self.console_map.map_clicked.connect(lambda east,north: self.guard(lambda: self._console_annotation_point(east,north)))
        self.console_map.annotation_cursor_moved.connect(self._console_annotation_cursor)
        self.console_map.annotation_finish_requested.connect(lambda: self.guard(self._finish_console_annotation))
        self.console_map.annotation_cancel_requested.connect(self._cancel_console_annotation)
        self.console_map.annotation_delete_requested.connect(self._delete_console_annotation)
        self.console_map.coordinate_changed.connect(self.statusBar().showMessage)
        self.sim_map.coordinate_changed.connect(self.statusBar().showMessage)
        self.tool_instruction = QtWidgets.QLabel()
        self.tool_instruction.setObjectName('activeToolInstruction')
        self.statusBar().addPermanentWidget(self.tool_instruction)
        for widget in (self.console_map, self.sim_map, self.analysis.map):
            widget.tool_instruction_changed.connect(self._tool_instruction_changed)
            widget.legend_visibility_changed.connect(
                lambda visible: self.apply_preferences({**self.preferences, 'show_legend': visible}))
        self.editor.set_origin_provider(self._visible_geographic_reference)
        self._apply_theme()
        signals.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        self._preview_scenario()
        self.sim_map.auto_fit()
        self.console_map.auto_fit()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self._space_changed(0)
        self.refresh()

    def _build_console(self, port):
        self.console = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.console)
        controls = QtWidgets.QHBoxLayout()
        self.receive_button = _button("Activate reception", lambda: self.guard(self.activate_reception))
        self.stop_receive_button = _button("Stop reception", lambda: self.guard(self.stop_reception))
        self.console_test_mode = self._test_mode_checkbox()
        self.session_name = QtWidgets.QLineEdit()
        self.session_name.setPlaceholderText('Recording name')
        self.session_name.setToolTip('Recording name (optional)')
        self.console_test_notice = QtWidgets.QLabel("Test mode active")
        self.console_test_notice.setObjectName("consoleTestNotice")
        self.console_test_notice.setVisible(False)
        self.truth_check = QtWidgets.QCheckBox("Show simulated reality")
        self.truth_check.toggled.connect(self._truth_changed)
        for widget in (self.receive_button, self.stop_receive_button, self.console_test_mode,
                       self.session_name, self.truth_check):
            controls.addWidget(widget)
        layout.addLayout(controls)
        self.console_status = QtWidgets.QLabel()
        self.console_status.setProperty("dynamic_text", True)
        self.console_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.console_status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                          QtWidgets.QSizePolicy.Policy.Fixed)
        status_row = QtWidgets.QHBoxLayout()
        status_row.addWidget(self.console_test_notice)
        status_row.addWidget(self.console_status, 1)
        self.console_publication = QtWidgets.QLabel()
        self.console_publication.setProperty("dynamic_text", True)
        self.console_publication.hide()
        status_row.addWidget(self.console_publication)
        layout.addLayout(status_row)
        self.console_map = MapWidget()
        self.console_map.set_preferences(self.preferences)
        self.console_map.set_editing_enabled(False)
        self.console_map.set_display_aliases(True, aliases=self.aliases)
        self.console_map.set_track_status_policy()
        layout.addWidget(self.console_map, 1)
        self.spaces.addTab(self.console, "Surveillance console")

    def _build_console_settings(self, selected_mode, cycle_interval):
        self.console_settings_dialog = QtWidgets.QDialog(self)
        self.console_settings_dialog.setWindowTitle("Advanced Console settings…")
        self.console_settings_dialog.setMinimumWidth(380)
        layout = self.console_settings_form = QtWidgets.QFormLayout(self.console_settings_dialog)
        self.console_processing = QtWidgets.QComboBox()
        self.console_processing.setObjectName("consoleProcessingPolicy")
        for mode, label in self.PROCESSING_LABELS.items():
            self.console_processing.addItem(label, mode)
        self.console_processing.setCurrentIndex(self.console_processing.findData(selected_mode))
        help_text = ("Immediate processes complete reports without a scheduled wait. "
                     "Available groups wait for the group window. Cycles wait for the next processing boundary.")
        self.console_processing.setToolTip(help_text)
        self.console_processing.currentIndexChanged.connect(self._console_processing_changed)
        layout.addRow(QtWidgets.QLabel("Processing policy"), self.console_processing)
        self.console_cycle = QtWidgets.QDoubleSpinBox()
        self.console_cycle.setObjectName("consoleCycleInterval")
        self.console_cycle.setDecimals(3)
        self.console_cycle.setRange(MIN_REFERENCE_CYCLE_INTERVAL, MAX_REFERENCE_CYCLE_INTERVAL)
        self.console_cycle.setSingleStep(.1)
        self.console_cycle.setKeyboardTracking(False)
        self.console_cycle.setValue(cycle_interval)
        self.console_cycle.setToolTip("Time between processing cycles, in seconds. Publications remain at 1 s.")
        self.console_cycle.valueChanged.connect(self._console_processing_changed)
        layout.addRow(QtWidgets.QLabel("Cycle interval (s)"), self.console_cycle)
        layout.setRowVisible(self.console_cycle, selected_mode == "reference")
        self.console_group_wait = None
        if self.causal_input:
            self.console_group_wait = QtWidgets.QDoubleSpinBox()
            self.console_group_wait.setObjectName("consoleGroupWait")
            self.console_group_wait.setDecimals(3)
            self.console_group_wait.setRange(.001, 60.)
            self.console_group_wait.setSingleStep(.05)
            self.console_group_wait.setKeyboardTracking(False)
            self.console_group_wait.setValue(self._group_wait)
            self.console_group_wait.setToolTip(
                "Time from the first complete valid reception of a source and origin to the group's admission deadline.")
            self.console_group_wait.valueChanged.connect(self._console_group_wait_changed)
            layout.addRow(QtWidgets.QLabel("Group wait (s)"), self.console_group_wait)
            layout.setRowVisible(self.console_group_wait, selected_mode == "available")
        note = QtWidgets.QLabel("Tracks are published every second with all policies." if self.causal_input
                                else "Positions and evaluations are published every second with all policies.")
        note.setWordWrap(True)
        layout.addRow(note)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.console_settings_dialog.accept)
        layout.addRow(close)

    def _console_processing_changed(self, _value):
        mode = self.console_processing.currentData()
        interval = self.console_cycle.value()
        try:
            if self.receiver.is_active:
                raise ValueError("Stop Console reception before changing the processing policy.")
            self.receiver.set_desktop_temporal_mode(mode, cycle_interval=interval)
        except ValueError as error:
            with QtCore.QSignalBlocker(self.console_processing), QtCore.QSignalBlocker(self.console_cycle):
                self.console_processing.setCurrentIndex(self.console_processing.findData(self.receiver.desktop_temporal_mode))
                self.console_cycle.setValue(self.receiver.desktop_cycle_interval)
            self.statusBar().showMessage(tr(str(error)), 8000)
            return
        i18n.settings().setValue("console/processingPolicy", mode)
        i18n.settings().setValue("console/cycleInterval", interval)
        self.refresh()

    def _console_group_wait_changed(self, value):
        if self.receiver.is_active:
            with QtCore.QSignalBlocker(self.console_group_wait):
                self.console_group_wait.setValue(self._group_wait)
            self.statusBar().showMessage(tr("Stop Console reception before changing the processing policy."), 8000)
            return
        self._group_wait = value
        i18n.settings().setValue("console/groupWait", value)

    def _build_simulator(self):
        self.simulation_page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.simulation_page)
        controls = QtWidgets.QHBoxLayout()
        self.start_sim_button = _button("Start", lambda: self.guard(self.toggle_simulator))
        self.pause_sim_button = self.start_sim_button  # One state-aware control, retained Python API.
        self.stop_sim_button = _button("Stop", lambda: self.guard(self.stop_simulator))
        self.reset_sim_button = _button("Restart", lambda: self.guard(self.reset_simulator))
        self.execution_mode = QtWidgets.QComboBox()
        for label, value in (("Defined duration", "duration"), ("Continuous", "continuous"), ("Repeat scenario", "repeat")):
            self.execution_mode.addItem(label, value)
        self.execution_mode.currentIndexChanged.connect(self._execution_mode_changed)
        self.sim_rate = QtWidgets.QComboBox()
        for value in (1, 2, 5, 10):
            self.sim_rate.addItem(f"{value:g}×", value)
        self.sim_rate.currentIndexChanged.connect(self._rate_changed)
        self.sim_rate.setEnabled(False)
        self.sim_rate.setToolTip("Test mode speed for the simulator and its tracking maintenance after emission.")
        self.test_mode = self._test_mode_checkbox()
        for widget in (self.start_sim_button, self.stop_sim_button, self.reset_sim_button, self.execution_mode, self.test_mode, self.sim_rate):
            controls.addWidget(widget)
        controls.addStretch()
        self.sim_status = QtWidgets.QLabel()
        self.sim_mode_indicator = QtWidgets.QLabel()
        self.sim_mode_indicator.setObjectName('simulatorModeIndicator')
        self.sim_mode_indicator.setProperty('dynamic_text', True)
        controls.addWidget(self.sim_mode_indicator)
        self.sim_status.setProperty("dynamic_text", True)
        controls.addWidget(self.sim_status)
        layout.addLayout(controls)
        scenario_row = QtWidgets.QHBoxLayout()
        scenario_row.addWidget(QtWidgets.QLabel("Scenario"))
        self.scenario_library = LibraryComboBox()
        self.scenario_library.setToolTip("Open a scenario from the configured folder.")
        self.scenario_library.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scenario_library.setMinimumContentsLength(20)
        self.scenario_library.opening.connect(self._reload_scenario_library)
        self.scenario_library.activated.connect(self._open_library_scenario)
        scenario_row.addWidget(self.scenario_library, 1)
        self.open_another_scenario = _button("Open another scenario…", lambda: self.guard(self.open_scenario))
        scenario_row.addWidget(self.open_another_scenario)
        layout.addLayout(scenario_row)
        splitter = QtWidgets.QSplitter()
        self.editor = ScenarioEditor(create_vessel=lambda: self.guard(self.create_vessel_form))
        self.editor.new_scenario()
        self._reload_scenario_library()
        self.editor.set_display_aliases(True, aliases=self.aliases)
        self.editor.set_presentation(self.preferences)
        self.editor.setMinimumWidth(330)
        self.sim_map = MapWidget()
        self.sim_map.set_preferences({**self.preferences, "evaluation_mode": True})
        self.sim_map.set_display_aliases(True, aliases=self.aliases)
        self.sim_map.set_editing_enabled(True)
        self.sim_map.set_simulator_context(True)
        splitter.addWidget(self.editor)
        splitter.addWidget(self.sim_map)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self.advanced = ConfigurationEditor(portable_scenarios=True)
        self.advanced.set_configuration(self.editor.configuration)
        self.advanced.set_presentation(self.preferences)
        self.advanced_dialog = QtWidgets.QDialog(self)
        self.advanced_dialog.setWindowTitle("Scenario parameters")
        self.advanced_dialog.resize(QtCore.QSize(850, 700).boundedTo(self.screen().availableSize() * .9))
        advanced_layout = QtWidgets.QVBoxLayout(self.advanced_dialog)
        advanced_layout.addWidget(self.advanced)
        self.editor.config_changed.connect(self._editor_changed)
        self.editor.tabs.currentChanged.connect(lambda _=0: self._begin_scene_edit())
        self.editor.sensor_list.itemClicked.connect(lambda _=None: self._begin_scene_edit())
        self.editor.vessel_list.itemClicked.connect(lambda _=None: self._begin_scene_edit())
        self.advanced.configuration_changed.connect(self._advanced_changed)
        self.advanced.json_editor.textChanged.connect(self._edit_lock)
        self.editor.map_mode_requested.connect(self._editor_map_mode)
        self.sim_map.object_dragged.connect(self.editor.handle_map_drag)
        self.sim_map.map_clicked.connect(lambda east,north: self.guard(lambda: self._map_clicked(east,north)))
        self.sim_map.origin_cancel_requested.connect(self.cancel_tool)
        self.sim_map.vessel_vector_confirmed.connect(lambda east,north,speed,course:
            self.guard(lambda: self._submit_vessel_vector(east,north,speed,course)))
        self.sim_map.vessel_creation_cancelled.connect(self._cancel_vessel_creation)
        self.sim_map.placement_cancel_requested.connect(self.editor.cancel_drawing)
        self.editor.annotation_preview_changed.connect(self.sim_map.set_annotation_preview)
        self.editor.annotation_preview_cleared.connect(self.sim_map.clear_annotation_preview)
        self.sim_map.annotation_cursor_moved.connect(self.editor.handle_annotation_cursor)
        self.sim_map.annotation_finish_requested.connect(self.editor.finish_annotation)
        self.sim_map.annotation_cancel_requested.connect(self.editor.cancel_drawing)
        self.sim_map.annotation_selected.connect(lambda identifier: self.editor.select_object("annotation", identifier))
        self.sim_map.annotation_delete_requested.connect(self.editor.delete_annotation)
        self.editor.route_visibility_changed.connect(self.sim_map.set_route_visibility)
        self.editor.route_preview_changed.connect(self.sim_map.set_route_preview)
        self.editor.route_preview_cleared.connect(self.sim_map.clear_route_preview)
        self.editor.route_drawing_preview_changed.connect(lambda points, cursor: self.sim_map.set_route_preview(points, cursor=cursor))
        self.sim_map.route_cursor_moved.connect(self.editor.handle_route_cursor)
        self.sim_map.route_finish_requested.connect(self.editor.finish_route_drawing)
        self.sim_map.route_drawn.connect(self.editor.handle_freehand_route)
        self.sim_map.route_cancel_requested.connect(self.editor.cancel_route_preview)
        self.editor.editable_selection_changed.connect(self.sim_map.set_editable_selection)
        self.sim_map.editable_selection_changed.connect(self._editable_selection)
        self.sim_map.editable_move_requested.connect(self.editor.apply_group_translation)
        self.sim_map.editable_delete_requested.connect(self.editor.delete_editable_selection)
        self.sim_map.sensor_orientation_requested.connect(lambda source,heading:self.guard(lambda:self.editor.set_sensor_orientation(source,heading)))
        self.sim_map.sensor_fov_requested.connect(lambda source,fov:self.guard(lambda:self.editor.set_sensor_fov(source,fov)))
        self.editor.vector_edit_requested.connect(lambda identifier: self.guard(lambda: self._edit_velocity_vector(identifier)))
        self.editor.selection_requested.connect(self._editor_map_selection)
        self.spaces.addTab(self.simulation_page, "Simulator")

    def _build_docks(self):
        self.sources_table = self._make_sources_table()
        self.sources_table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.sources_dock = self._dock("Source connections", self.sources_table, "sourceConnections", QtCore.Qt.DockWidgetArea.BottomDockWidgetArea)
        self.sources_table.setMinimumSize(140, 90)
        self.properties = InspectorPanel()
        self.properties.field_help_requested.connect(self._show_inspector_field_help)
        self.properties.reports_requested.connect(self.refresh_properties)
        self.properties.report_selected.connect(self._present_inspector_report)
        self.properties_dock = self._dock("Inspector", self.properties, "trackProperties", QtCore.Qt.DockWidgetArea.RightDockWidgetArea)
    def _dock(self, title, widget, name, area):
        dock = DockPanel(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _action(self, menu, text, callback, shortcut=None):
        action = menu.addAction(text)
        action.triggered.connect(lambda _=False: callback())
        if shortcut:
            action.setShortcut(shortcut)
        return action

    def _build_menus(self):
        self._context_actions = []
        def scoped(menu, title, callback, space, shortcut=None, editing=False):
            action = self._action(menu, title, callback, shortcut)
            self._context_actions.append((action, space, editing))
            return action
        file_menu = self.menuBar().addMenu("File")
        scoped(file_menu, "New scenario", self.new_scenario, 1, editing=True)
        scoped(file_menu, "Open scenario…", lambda: self.guard(self.open_scenario), 1, editing=True)
        scoped(file_menu, "Save scenario as…", lambda: self.guard(self.editor.save_scenario), 1, editing=True)
        scoped(file_menu, "Scenario parameters…", self.advanced_dialog.show, 1)
        scoped(file_menu, "Open recording…", self.analysis.open_dialog, 2)
        scoped(file_menu, "Open compact capture…", self.analysis.open_compact_dialog, 2)
        campaign = file_menu.addMenu("Open campaign…")
        scoped(campaign, "Aggregate results…", self.analysis.open_campaign_analysis, 2)
        scoped(campaign, "Retained states…", lambda:self.analysis.open_campaign_analysis(archive=True), 2)
        campaign.addSeparator()
        scoped(campaign, "Compare captures…", self.analysis._choose_files, 2)
        scoped(file_menu, "Open saved figure…", self.analysis.open_figure_recipe, 2)
        self.export_results_action = scoped(file_menu, "Export results…", self.analysis.export_dialog, 2)
        self._action(file_menu, "Exit", self.close)
        edit = self.menuBar().addMenu(tr('Edit'))
        edit.menuAction().setProperty('translation_text', 'Edit')
        self.undo_action = self._action(edit, 'Undo scenario', self.editor.undo)
        self.redo_action = self._action(edit, 'Redo scenario', self.editor.redo)
        self.copy_action = self._action(edit, 'Copy objects', self.editor.copy_editable_selection)
        self.paste_action = self._action(edit, 'Paste objects', self.editor.paste_editable_selection)
        self.undo_action.setShortcuts([QtGui.QKeySequence('Ctrl+Z')])
        self.redo_action.setShortcuts([QtGui.QKeySequence('Ctrl+Y'), QtGui.QKeySequence('Ctrl+Shift+Z')])
        self.copy_action.setShortcuts([QtGui.QKeySequence('Ctrl+C')])
        self.paste_action.setShortcuts([QtGui.QKeySequence('Ctrl+V')])
        for action in (self.undo_action, self.redo_action, self.copy_action, self.paste_action):
            action.setShortcutContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
            action.setEnabled(False)
        view = self.menuBar().addMenu("View")
        self._action(view, "Auto fit", lambda: self.analysis.adjust_view() if self._active_space()==2
                     else self.current_map().auto_fit(), "Home")
        self._action(view, "Go to port or area…", lambda: self.guard(self.navigate_coast))
        self._source_history_dialog = None
        self.source_history_action = scoped(view, 'Historical sources', self._open_source_history, 0)

        panels = view.addMenu("Panels")
        self.panels_menu = panels
        self._panel_docks = (self.sources_dock, self.properties_dock)
        for dock in self._panel_docks:
            panels.addAction(dock.toggleViewAction())
        self.coverage_action = scoped(view, 'Received sensor coverage', self._toggle_received_coverage, 0)
        self.coverage_action.setCheckable(True)
        self.coverage_action.setProperty('context_tooltip', 'Coverage comes from received SAPIENT StatusReports; it does not change tracking.')
        self.coverage_action.setToolTip(tr('Coverage comes from received SAPIENT StatusReports; it does not change tracking.'))
        windows = view.addMenu("Workspace windows")
        self.workspace_actions = {
            index: self._action(windows, name, lambda target=index: self.workspace_windows.toggle(target))
            for index, name in ((1, "Detach simulator"), (2, "Detach analysis"))
        }
        for action in self.workspace_actions.values():
            action.setProperty('dynamic_text', True)
        tools = self.menuBar().addMenu("Tools")
        self.campaign_dialog = None
        self._action(tools, "Experimental campaign…", self.open_campaign_dialog)
        tools.addAction(self.pause_experiment_action)
        scoped(tools, "Create vessel…", lambda: self.guard(self.create_vessel_form), 1, "F5", editing=True)
        annotations = tools.addMenu(tr('Annotations'))
        annotations.menuAction().setProperty('translation_text', 'Annotations')
        for title, kind in (("Point", "point"), ("Line", "line"), ("Polygon", "polygon"), ("Circle", "circle")):
            scoped(annotations, title, lambda value=kind: self.guard(lambda: self._start_console_annotation(value)), 0)
        self._action(tools, "Measure distance and bearing", lambda: self.current_map().set_interaction_mode("measure"), "M")
        self.cancel_tool_action = self._action(tools, "Cancel active tool", self.cancel_tool, "Escape")
        self.cancel_tool_action.setEnabled(False)
        settings = self.menuBar().addMenu("Settings")
        self._action(settings, "Presentation preferences…", self.presentation_dialog)
        scoped(settings, "Recordings and storage…", self.recording_manager, (0, 2))
        scoped(settings, "Profiles folder…", self.editor.choose_profile_directory, 1)
        scoped(settings, "Scenarios folder…", lambda: self.guard(self.choose_scenario_directory), 1)
        scoped(settings, "Advanced Console settings…", self.console_settings_dialog.show, 0)
        languages = settings.addMenu("Language")
        self.language_actions = {}
        for code, title in (("es_ES", "Español (España)"), ("en_GB", "English")):
            action = self._action(languages, title, lambda value=code: self._choose_language(value))
            action.setCheckable(True)
            self.language_actions[code] = action
        help_menu = self.menuBar().addMenu("Help")
        self._action(help_menu, "Help", lambda: HelpDialog(self).exec(), "F1")
        self._action(help_menu, "Map credits and licences…", lambda: show_map_credits(self))
        self._action(help_menu, "About Coastal Fusion", lambda: QtWidgets.QMessageBox.about(self, tr('About Coastal Fusion'), f'Coastal Fusion\n{__version__}'))
        self._connect_context_menus(self.menuBar())

    def open_campaign_dialog(self):
        if self.campaign_dialog is None:
            self.campaign_dialog = CampaignDialog(self)
        self.campaign_dialog.show()
        self.campaign_dialog.raise_()
        self.campaign_dialog.activateWindow()

    def _connect_context_menus(self, menu_bar):
        for action in menu_bar.actions():
            menu = action.menu()
            if menu is not None:
                menu.aboutToShow.connect(self._menu_context_changed)

    def _build_detached_menu_bar(self, host):
        def add_menu(parent, source):
            target = parent.addMenu(source.title())
            source_title = source.menuAction().property('translation_text') or source.title()
            target.menuAction().setProperty('translation_text', source_title)
            for action in source.actions():
                if action.menu() is None:
                    target.addAction(action)
                else:
                    add_menu(target, action.menu())

        for action in self.menuBar().actions():
            add_menu(host.menuBar(), action.menu())
        self._connect_context_menus(host.menuBar())

    def _choose_language(self, code):
        set_language(code)
        self._refresh_language_marks()

    def _refresh_language_marks(self):
        for code, action in self.language_actions.items():
            action.setChecked(code == i18n.language())

    def _build_experiment_toolbar(self):
        self.pause_experiment_action = QtGui.QAction(tr('Pause experiment'), self)
        self.pause_experiment_action.setObjectName('pauseExperiment')
        self.pause_experiment_action.setShortcut('F6')
        self.pause_experiment_action.setShortcutContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
        self.pause_experiment_action.setProperty('dynamic_text', True)
        self.pause_experiment_action.setEnabled(False)
        self.pause_experiment_action.triggered.connect(lambda: self.guard(self.pause_simulator))
        self.experiment_toolbar = self.addToolBar(tr('Experiment'))
        self.experiment_toolbar.setObjectName('experimentControls')
        self.experiment_toolbar.setMovable(False)
        self.experiment_toolbar.setFloatable(False)
        self.experiment_toolbar.setAllowedAreas(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self.experiment_toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.experiment_toolbar.addAction(self.pause_experiment_action)

    def _build_workspace_navigation(self):
        """Keep navigation above every dock without moving or copying a workspace."""
        self.navigation_toolbar = QtWidgets.QToolBar(tr('Workspaces'), self)
        self.navigation_toolbar.setObjectName('workspaceNavigation')
        self.navigation_toolbar.setAllowedAreas(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self.navigation_toolbar.setMovable(False)
        self.navigation_toolbar.setFloatable(False)
        self.navigation_toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.navigation_toolbar.toggleViewAction().setVisible(False)
        self.navigation_group = QtGui.QActionGroup(self)
        self.navigation_actions = []
        for index, title in enumerate(('Surveillance console', 'Simulator', 'Analysis')):
            action = QtGui.QAction(tr(title), self)
            action.setProperty('translation_text', title)
            action.setObjectName(f'workspaceNavigation{index}')
            action.setCheckable(True)
            action.triggered.connect(lambda _=False, target=index: self._show_workspace(target))
            self.navigation_group.addAction(action)
            self.navigation_toolbar.addAction(action)
            self.navigation_actions.append(action)
        self.insertToolBar(self.experiment_toolbar, self.navigation_toolbar)
        self._pin_workspace_navigation()

    def _pin_workspace_navigation(self):
        if hasattr(self, 'navigation_toolbar'):
            top = QtCore.Qt.ToolBarArea.TopToolBarArea
            if self.toolBarArea(self.experiment_toolbar) != top:
                self.addToolBar(top, self.experiment_toolbar)
            if self.toolBarArea(self.navigation_toolbar) != top:
                self.addToolBar(top, self.navigation_toolbar)
                self.insertToolBar(self.experiment_toolbar, self.navigation_toolbar)
            self.navigation_toolbar.show()
            self.spaces.tabBar().hide()

    def restoreState(self, state, version=0):
        restored = super().restoreState(state, version)
        self._pin_workspace_navigation()
        return restored

    def _restore_console_layout(self):
        settings = i18n.settings()
        state = settings.value('consoleWorkspaceState')
        if isinstance(state, QtCore.QByteArray):
            self.restoreState(state, 1)
        suspended = settings.value('consoleWorkspaceSuspended', []) or []
        names = {suspended} if isinstance(suspended, str) else set(suspended)
        self._suspended_console_panels = {panel for panel in (self.sources_dock, self.properties_dock)
                                          if panel.objectName() in names}

    def _show_workspace(self, index):
        if index in self.workspace_windows.windows:
            self.workspace_windows.detach(index)
        else:
            self.spaces.setCurrentIndex(index)

    def _toggle_received_coverage(self):
        self.console_map.set_received_coverage(self.coverage_action.isChecked())

    def _tool_instruction_changed(self, text):
        if not hasattr(self, 'tool_instruction'):
            return
        text = (tr('Select origin · Click the map · Esc: cancel') if self._origin_pick_active
                else self.current_map().tool_instruction)
        self.tool_instruction.setText(text)
        if not hasattr(self, 'cancel_tool_action'):
            return
        mode = self.current_map().interaction_mode
        route_pending = (self.current_map() is self.sim_map and
                         (self.editor._route_preview is not None or self.editor._route_draft is not None))
        active = (mode not in {'select', 'editor', 'edit'}
                  or route_pending or bool(getattr(self.current_map(), '_editor_gesture', None)))
        name = ('Cancel origin selection' if self._origin_pick_active else
                'Cancel measurement' if self.current_map().interaction_mode == 'measure' else
                'Cancel annotation' if self.current_map().interaction_mode.startswith('annotation_') else
                'Cancel velocity edit' if self._placement_kind == 'edit_vector' else
                'Cancel vessel creation' if self.current_map().interaction_mode in ('place_vessel_form', 'create_vessel_vector') else
                'Cancel placement' if mode in {'place_sensor', 'place_vessel'} else
                'Cancel route' if route_pending or mode in {'route_draw', 'route_freehand'} else
                'Cancel active tool')
        self.cancel_tool_action.setText(tr(name))
        self.cancel_tool_action.setEnabled(active)

    def _make_sources_table(self):
        table = SourceConnectionsTable(self)
        table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(lambda point, view=table: self._source_menu(point, view))
        table.cellDoubleClicked.connect(lambda row, _column, view=table:
            self._show_source_details_for_row(view, row))
        return table

    def _fill_sources_table(self, table, rows):
        table.set_sources(rows, session_id=self.receiver.session_id)

    def _show_source_details_for_row(self, table, index):
        row = table.source_at(index)
        if row is not None:
            self._inspect_from_space(0, self._select_sensor, row['source_id'])
            self.properties_dock.show()

    def _open_source_history(self):
        if self._source_history_dialog is None:
            dialog = QtWidgets.QDialog(self)
            dialog.setWindowTitle(tr('Historical sources'))
            dialog.setProperty('translation_title', 'Historical sources')
            dialog.resize(1050, 360)
            layout = QtWidgets.QVBoxLayout(dialog)
            dialog.empty_label = QtWidgets.QLabel(tr('No historical sources.'))
            dialog.empty_label.setProperty('translation_text', 'No historical sources.')
            dialog.sources_table = self._make_sources_table()
            layout.addWidget(dialog.empty_label)
            layout.addWidget(dialog.sources_table)
            self._source_history_dialog = dialog
        self._source_history_dialog.show()
        self._source_history_dialog.raise_()
        self.refresh()

    def navigate_coast(self):
        from .geographic_formats import geographic_to_enu
        from .offline_atlas import OfflineAtlas
        widget = self.current_map()
        with OfflineAtlas() as atlas:
            locations = atlas.metadata['places']
        name, accepted = QtWidgets.QInputDialog.getItem(self, tr("Go to port or area…"), tr("Port or area"), list(locations), 0, False)
        if accepted:
            place = locations[name]
            if 'bbox' in place:
                west, south, east, north = place['bbox']
                points = [geographic_to_enu(lat, lon, widget._origin()) for lat in (south, north) for lon in (west, east)]
                widget.setRange(xRange=(min(point[0] for point in points), max(point[0] for point in points)),
                    yRange=(min(point[1] for point in points), max(point[1] for point in points)), padding=.12)
            else:
                east, north = geographic_to_enu(place['latitude'], place['longitude'], widget._origin())
                widget.setRange(xRange=(east-7000,east+7000), yRange=(north-5000,north+5000), padding=0)

    def _active_space(self):
        return self.workspace_windows.active_space() if hasattr(self, 'workspace_windows') else self.spaces.currentIndex()

    def _space_visible(self, index):
        return self.workspace_windows.is_visible(index) if hasattr(self, 'workspace_windows') else self.spaces.currentIndex()==index

    def _apply_action_availability(self, state):
        editable = state in {'prepared','finished'} and not self.advanced.has_pending_json
        space = self._active_space()
        for action, spaces, needs_edit in self._context_actions:
            applies = space in spaces if isinstance(spaces, tuple) else space == spaces
            action.setVisible(applies)
            enabled = applies and (editable or not needs_edit)
            if action is self.export_results_action:
                enabled = enabled and self.analysis.frame_count > 0
            action.setEnabled(enabled)
            hint = ('Stop the simulator to edit its initial configuration.'
                    if needs_edit and not editable else action.property('context_tooltip') or '')
            action.setToolTip(tr(hint))
        self._refresh_history_actions()
        self._update_window_commands(space)

    def _menu_context_changed(self):
        if not self._closed:
            self._apply_action_availability("running" if self.simulator and self.simulator.running else "prepared")

    def _update_window_commands(self, space):
        detached = self.workspace_windows.windows
        for index, name in ((1, 'simulator'), (2, 'analysis')):
            self.workspace_actions[index].setText(tr(('Dock ' if index in detached else 'Detach ') + name))
        # Reparenting Analysis can invalidate Python handles to these actions.
        for dock in self._panel_docks:
            dock.toggleViewAction().setVisible(space == 0 or (space == 2 and dock is self.properties_dock
                                                              and bool(self._analysis_selection()[0])))
        for host in (self, *detached.values()):
            self._hide_empty_menus(host.menuBar())

    def _hide_empty_menus(self, container):
        visible = False
        for action in container.actions():
            menu = action.menu()
            if menu is not None:
                action.setVisible(self._hide_empty_menus(menu))
            visible |= action.isVisible() and not action.isSeparator()
        return visible

    def _refresh_history_actions(self):
        if not hasattr(self, 'undo_action'):
            return
        allowed = (self._active_space() == 1 and self.editor._editing_enabled
                   and not self.advanced.has_pending_json
                   and not (self.simulator and self.simulator.running))
        for action in (self.undo_action, self.redo_action, self.copy_action, self.paste_action):
            action.setVisible(self._active_space() == 1)
        self.undo_action.setEnabled(allowed and self.editor.undo_stack.canUndo())
        self.redo_action.setEnabled(allowed and self.editor.undo_stack.canRedo())
        self.copy_action.setEnabled(allowed and self.editor.can_copy_selection)
        self.paste_action.setEnabled(allowed and self.editor.can_paste_selection)
        self.setWindowModified(self.editor.is_modified)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.Wheel and self._scroll_value_control(watched, event):
            return True
        if not self._closed and event.type() == QtCore.QEvent.Type.WindowActivate:
            if watched is self or watched in self.workspace_windows.windows.values():
                self._menu_context_changed()
        if not self._closed and event.type() == QtCore.QEvent.Type.ShortcutOverride:
            modifiers = event.modifiers()
            if modifiers & QtCore.Qt.KeyboardModifier.ControlModifier and event.key() in (QtCore.Qt.Key.Key_Z, QtCore.Qt.Key.Key_Y, QtCore.Qt.Key.Key_C, QtCore.Qt.Key.Key_V):
                focus = QtWidgets.QApplication.focusWidget()
                text_input = isinstance(focus, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit,
                                                QtWidgets.QAbstractSpinBox)) or (
                    isinstance(focus, QtWidgets.QComboBox) and focus.isEditable())
                read_only = focus.isReadOnly() if hasattr(focus, 'isReadOnly') else False
                if text_input and (event.key() in (QtCore.Qt.Key.Key_C, QtCore.Qt.Key.Key_V) or not read_only):
                    # Native text editing takes precedence over scenario actions.
                    event.accept()
                    return False
        return super().eventFilter(watched, event)

    @staticmethod
    def _scroll_value_control(watched, event):
        control = watched.parentWidget() if isinstance(watched, QtWidgets.QLineEdit) else watched
        if not isinstance(control, (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox)):
            return False
        # An open combo list is a separate item view and handles its own wheel.
        parent = control.parentWidget()
        while parent is not None:
            if isinstance(parent, QtWidgets.QAbstractScrollArea):
                bar = parent.verticalScrollBar()
                if bar.maximum() > bar.minimum():
                    viewport = parent.viewport()
                    global_pos = event.globalPosition()
                    scroll = QtGui.QWheelEvent(
                        viewport.mapFromGlobal(global_pos), global_pos, event.pixelDelta(),
                        event.angleDelta(), event.buttons(), event.modifiers(), event.phase(),
                        event.inverted(), event.source(), event.pointingDevice(),
                    )
                    QtWidgets.QApplication.sendEvent(viewport, scroll)
                    break
            if parent.isWindow():
                break
            parent = parent.parentWidget()
        event.accept()
        return True

    def current_map(self):
        return (self.console_map, self.sim_map, self.analysis.map)[self._active_space()]

    def guard(self, operation):
        try:
            return operation()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, sqlite3.Error) as error:
            self.statusBar().showMessage(tr(str(error)), 12000)
            self._last_error = str(error)
            return None

    def activate_reception(self):
        if self.receiver.is_active:
            return
        test_mode = self.receiver.test_mode
        self._close_console_reader()
        self.receiver.close_session()
        from .reception import ReceptionService
        causal_options = {}
        if self.causal_input:
            # An empty editor draft has no scenario reference. The receiver
            # can still discover independent sources through SAPIENT.
            config = self.editor.get_configuration() if self.editor.origin_confirmed else None
            causal_options.update(config=config, causal_input=True, data_group_wait=self._group_wait,
                                  recording_closed=self._queue_recording_evaluation)
        self.receiver = ReceptionService(recording_path=self.recording_directory,
            test_mode=test_mode,
            pace_prediction_tail=True,
            desktop_temporal_mode=self.console_processing.currentData(),
            desktop_cycle_interval=self.console_cycle.value(),
            max_recording_bytes=int(self.recording_limit_mb*1048576) if self.recording_limit_mb else None,
            max_session_seconds=self.recording_limit_minutes*60 if self.recording_limit_minutes else None,
            **causal_options)
        self.receiver.activate(host="127.0.0.1", port=self.reception_port, control_port=0,
                               name=self.session_name.text().strip() or None)
        if self.simulator and self.simulator.running:
            if self.causal_input:
                self.simulator.set_destination(self.receiver.endpoint, self.receiver.control_endpoint if test_mode else None)
            else:
                self.simulator.set_destination(self.receiver.endpoint, self.receiver.control_endpoint,
                    console_processing=(self.receiver.desktop_temporal_mode, self.receiver.desktop_cycle_interval))
        self._last_console_key = None
        self.refresh()

    def stop_reception(self):
        if self.causal_input and self.simulator and self.simulator.running:
            self.simulator.set_destination(None, None)
        self.receiver.stop_reception()
        self._close_console_reader()
        self._last_console_key = None
        self.cancel_tool()
        self.refresh()

    def _queue_recording_evaluation(self, path):
        # Called by the receiver after it commits the last publication. Never
        # block on the simulation worker from this callback.
        with self._recording_evaluation_lock:
            if path not in self._recording_evaluations:
                self._recording_evaluations[path] = self._recording_evaluation_executor.submit(
                    self._evaluate_closed_recording, path, self.simulator)

    @staticmethod
    def _evaluate_closed_recording(path, simulator):
        from .recording_evaluation import evaluate_saved_reference

        if simulator is not None:
            simulator.finish_recorded_reference(path)
        return evaluate_saved_reference(path, allow_partial=True)

    @property
    def pending_recording_evaluations(self):
        with self._recording_evaluation_lock:
            return tuple(path for path, future in self._recording_evaluations.items() if not future.done())

    def _evaluation_pending(self, path):
        # Include completed writes whose notification the GUI has not consumed.
        with self._recording_evaluation_lock:
            return path in self._recording_evaluations

    def _show_recording_evaluation_results(self):
        with self._recording_evaluation_lock:
            finished = [(path, job) for path, job in self._recording_evaluations.items() if job.done()]
        for path, job in finished:
            with self._recording_evaluation_lock:
                # Another refresh may have run inside a file validation dialog.
                if self._recording_evaluations.get(path) is not job:
                    continue
                del self._recording_evaluations[path]
            try:
                count = job.result()
            except Exception as error:
                message = tr("Could not save GOSPA for {recording}.", recording=path.name)
                self.statusBar().showMessage(f"{message} {error}", 15000)
                count = 0
            if count:
                self.statusBar().showMessage(tr("GOSPA saved for {count} publications.", count=count), 8000)
            if not self._closed:
                self.guard(lambda: self.analysis.evaluation_finished(path, count))


    def start_simulator(self):
        if self.simulator and self.simulator.running:
            return
        if self.advanced.has_pending_json:
            raise ValueError("Apply or revert the advanced JSON draft first.")
        self.advanced.commit_pending_edits()
        self.editor.commit_pending_edits()
        config = self.editor.get_configuration()
        config.interactive = True
        config.fusion_period = CONSOLE_PUBLICATION_PERIOD
        if not self.causal_input:
            config.temporal_mode = self.console_processing.currentData()
            config.cycle_interval = self.console_cycle.value() if config.temporal_mode == "reference" else None
            config.data_group_wait = None
        config.validate(require_sources=True)
        if self.causal_input and self.receiver.is_active:
            # Reception can be armed before the operator loads the scenario.
            # The clock connection still supplies only epoch and run name.
            if self.receiver.test_mode:
                self.receiver.prepare_test_configuration(config)
            else:
                self.receiver.prepare_idle_normal_configuration(config)
        from .simulator import SimulatorService
        # An absent local receiver has no discovered control endpoint yet.
        # Do not attach implicitly to another instance listening on a usual port.
        data_endpoint = self.receiver.endpoint if self.receiver.is_active else None
        if data_endpoint is None and not self.causal_input:
            data_endpoint = ("127.0.0.1", self.reception_port or 50000)
        control_endpoint = (self.receiver.control_endpoint if self.receiver.is_active
                            and (not self.causal_input or self.receiver.test_mode) else None)
        live_reference_target = (lambda: self.receiver.live_reference_recording()) if self.causal_input else None
        self.simulator = SimulatorService(config, data_endpoint, control_endpoint,
                                          continuous=self.execution_mode.currentData() == "continuous", rate=float(self.sim_rate.currentData()),
                                          causal_input=self.causal_input, simulated_clock=self.receiver.test_mode,
                                          live_reference_target=live_reference_target)
        self.simulator.set_execution_mode(self.execution_mode.currentData())
        self.simulator.start()
        self._show_simulation_result = True
        self._rate_sample = None
        self._achieved_rate = None
        self._last_sim_key = None
        self.cancel_tool()
        self._edit_lock()
        self.refresh()

    def toggle_simulator(self):
        if self.simulator and self.simulator.running:
            self.pause_simulator()
        else:
            self.start_simulator()

    def pause_simulator(self):
        if self.simulator and self.simulator.running:
            self.simulator.resume() if self.simulator.paused else self.simulator.pause()
        else:
            stats = self.receiver.statistics()
            if stats.get('post_run_active'):
                self.receiver.set_post_run_paused(not stats.get('paused'))
        self.refresh()

    def stop_simulator(self):
        if self.simulator:
            self.simulator.stop(pace_tail=True)
        self.cancel_tool()
        self._last_sim_key = None
        self._preview_scenario()
        self._edit_lock()
        self.refresh()

    def reset_simulator(self):
        was_running = bool(self.simulator and self.simulator.running)
        cameras = [self.console_map.camera_state(), self.sim_map.camera_state()]
        if self.simulator:
            self.simulator.reset()
        self.cancel_tool()
        self._last_sim_key = None
        self._edit_lock()
        self._preview_scenario()
        for map_widget, camera in zip((self.console_map, self.sim_map), cameras):
            map_widget.restore_camera(camera)
        self.refresh()
        if was_running:
            self.start_simulator()

    def _test_mode_checkbox(self):
        checkbox = QtWidgets.QCheckBox("Test mode")
        checkbox.setToolTip("Test mode allows faster simulation and a separate recording per exercise. Change it with the Simulator and reception stopped.")
        checkbox.toggled.connect(self._test_mode_changed)
        return checkbox

    def _sync_test_mode_checks(self):
        for checkbox in (self.console_test_mode, self.test_mode):
            with QtCore.QSignalBlocker(checkbox):
                checkbox.setChecked(self.receiver.test_mode)

    def _test_mode_changed(self, enabled):
        if self.receiver.is_active or self.simulator and self.simulator.running:
            self._sync_test_mode_checks()
            self.statusBar().showMessage(tr("Stop reception and simulator before changing test mode."), 8000)
            return
        self.receiver.set_test_mode(enabled)
        if not enabled:
            self.sim_rate.setCurrentIndex(self.sim_rate.findData(1))
        self.refresh()

    def _execution_mode_changed(self, *_):
        if self.simulator and self.simulator.running:
            try:
                self.simulator.set_execution_mode(self.execution_mode.currentData())
            except ValueError as error:
                with QtCore.QSignalBlocker(self.execution_mode):
                    self.execution_mode.setCurrentIndex(self.execution_mode.findData(self.simulator.execution_mode))
                self._last_error = str(error)
                self.statusBar().showMessage(tr(str(error)), 12000)

    def _rate_changed(self, *_):
        self.guard(self._apply_experiment_rate)

    def _apply_experiment_rate(self):
        rate = float(self.sim_rate.currentData())
        if self.simulator:
            self.simulator.set_rate(rate)
        # The producer may have reached its end while set_rate waited for
        # its execution lock. Apply the selection to any active test tail.
        self.receiver.set_post_run_rate(rate)
        self._rate_sample = self._achieved_rate = None

    def _editor_changed(self, config):
        if self._syncing:
            return
        self._syncing = True
        try:
            old_origin = self.sim_map._origin()
            new_origin = (config.origin_latitude, config.origin_longitude, config.origin_height)
            camera = self.sim_map.camera_state() if old_origin != new_origin else None
            if camera is not None:
                lat, lon, _ = enu_to_wgs84(*camera['center'], *old_origin)
                camera['center'] = geographic_to_enu(lat, lon, new_origin)
            self.advanced.set_configuration(config)
            self._preview_scenario()
            if camera is not None:
                self.sim_map.restore_camera(camera)
        finally:
            self._syncing = False
        self.refresh()

    def _advanced_changed(self, config):
        if self._syncing:
            return
        self._syncing = True
        try:
            self.editor.edit_configuration(config)
            self._preview_scenario()
        finally:
            self._syncing = False

    def _edit_lock(self, *_, active=None):
        display = getattr(self, "_display_context", None)
        state = display["state"] if display is not None else self.simulator.state if self.simulator else "prepared"
        if active is None:
            active = state in {"running", "paused"}
        syncing = self._syncing
        self._syncing = True
        try:
            # Enabling the editor restores its widgets and emits selections;
            # that refresh is not an explicit request to leave a final result.
            self.editor.set_execution_state("paused" if active and state == "paused" else "running" if active else "finished" if self._show_simulation_result else "prepared")
            if self.advanced.has_pending_json:
                self.editor.set_editing_enabled(False)
        finally:
            self._syncing = syncing
        self.advanced.set_editing_enabled(not active)
        self.scenario_library.setEnabled(not active and not self.advanced.has_pending_json)
        self.open_another_scenario.setEnabled(self.scenario_library.isEnabled())
        self.sim_map.set_editing_enabled(not active and not self._show_simulation_result
                                        and not self.advanced.has_pending_json)
        self.execution_mode.setEnabled(True)

    def _begin_scene_edit(self):
        if self._show_simulation_result and not (self.simulator and self.simulator.running) and not self._syncing:
            self._preview_scenario()
            self._edit_lock()
            self.refresh()

    def _editor_map_mode(self, mode):
        if mode != "select":
            self._begin_scene_edit()
        self.sim_map.set_interaction_mode(mode)

    def _editor_map_selection(self, kind, identifier):
        if getattr(self,'_focusing_map_selection',False):return
        self._begin_scene_edit()
        self.sim_map.set_editable_selection([(kind, identifier)])

    def _preview_scenario(self):
        if self.simulator and self.simulator.running:
            return
        self._show_simulation_result = False
        # Prime from the new scenario before any old-map redraw can allocate IDs.
        identifiers = {v.truth_id for v in self.editor.configuration.vessels}
        if set(self.aliases.vessels) - identifiers:
            self.aliases.clear()
        for vessel in self.editor.configuration.vessels:
            self.aliases.vessel(vessel.truth_id, vessel.display_name)
        self.sim_map.update_scene(None, None, self.editor.configuration, 0)
        self.sim_map.set_live_truth(None)
        self.sim_map.set_clock_time(0)

    def _editable_selection(self, selected):
        self.editor.set_editable_selection(selected)
        if selected:
            previous=getattr(self,'_focusing_map_selection',False)
            self._focusing_map_selection=True
            try:self.editor.select_object(*selected[0])
            finally:self._focusing_map_selection=previous
        else:
            self.selected_sensor_id = None
            self.sim_map.selected_sensor = None
            self.refresh_properties()

    def _map_clicked(self, east, north):
        if self._origin_pick_active and self._origin_dialog is not None:
            latitude, longitude, _ = enu_to_wgs84(east, north, *self.sim_map._origin())
            self.sim_map.set_origin_marker((east, north))
            self._origin_pick_active = False
            self.sim_map.set_interaction_mode('select')
            self._origin_dialog.set_map_position(latitude, longitude)
            self._origin_dialog.show()
            self._origin_dialog.raise_()
            return
        if self._vessel_dialog is not None and self._vessel_dialog.awaiting_position:
            if self._placement_kind == 'point':
                vessel = deepcopy(self._placement_vessel)
                vessel.initial_state[0], vessel.initial_state[2] = east, north
                self._submit_vessel(vessel)
        elif not (self.simulator and self.simulator.running):
            self.editor.handle_map_click(east, north)

    def _validate_vessel(self, vessel):
        if self.simulator and self.simulator.running:
            raise ValueError("Stop the simulator before creating a vessel.")
        configuration = self.editor.configuration
        configuration = deepcopy(configuration)
        configuration.interactive = True
        configuration.control_events = []
        if vessel.identity in {existing.identity for existing in configuration.vessels}:
            raise ValueError("The simulated MMSI is already used by another vessel.")
        configuration.vessels.append(deepcopy(vessel))
        configuration.validate()

    def create_vessel_form(self):
        space = self._active_space()
        if space != 1 or self.simulator and self.simulator.running:
            self.statusBar().showMessage(tr("Create vessels in Simulator while it is stopped."), 8000)
            return
        self.editor.ensure_local_reference()
        self._begin_scene_edit()
        self.cancel_tool()
        self._creation_map = (self.console_map, self.sim_map)[space]
        config = self.editor.configuration
        self._vessel_dialog = VesselCreationDialog(self.preferences,
            origin=(config.origin_latitude, config.origin_longitude, config.origin_height), parent=self)
        self._vessel_dialog.identity.setText(next_test_mmsi(v.identity for v in config.vessels))
        self._vessel_dialog.vessel_submitted.connect(lambda vessel: self.guard(lambda: self._submit_vessel(vessel)))
        self._vessel_dialog.position_requested.connect(lambda vessel: self.guard(lambda: self._arm_form_placement(vessel)))
        self._vessel_dialog.vector_requested.connect(lambda vessel: self.guard(lambda: self._arm_form_vector(vessel)))
        self._vessel_dialog.finished.connect(self._form_finished)
        self._vessel_dialog.show()

    def _arm_form_placement(self, vessel):
        try:
            self._validate_vessel(vessel)
        except (ValueError, TypeError, KeyError) as error:
            self._vessel_dialog.show_error(error)
            return
        self._placement_vessel = deepcopy(vessel)
        self._placement_kind = 'point'
        self._vessel_dialog.begin_map_placement(vessel)
        self._creation_map.set_interaction_mode("place_vessel_form")
        self.statusBar().showMessage(tr("Click once to place the vessel, or press Escape to cancel."))

    def _arm_form_vector(self, vessel):
        if self.simulator and self.simulator.running or not self.editor.origin_confirmed:
            raise ValueError('Stop the simulator before creating a vessel.')
        # Validate the graphics mode/scale before hiding the only creation form.
        self._creation_map.set_interaction_mode('create_vessel_vector')
        self._placement_vessel = deepcopy(vessel)
        self._placement_kind = 'vector'
        self._vessel_dialog.begin_map_placement(vessel)

    def _submit_vessel_vector(self, east, north, speed, course):
        if self._placement_kind == 'edit_vector':
            identifier = self._vector_edit_vessel
            self._placement_kind = self._vector_edit_vessel = None
            self.editor.apply_vessel_velocity(identifier, speed, course)
            self.sim_map.set_interaction_mode('select')
            self._preview_scenario()
            self.editor.select_object('vessel', identifier)
            return
        if self._placement_kind != 'vector' or self._vessel_dialog is None:
            return
        self._placement_kind = None
        vessel = deepcopy(self._placement_vessel)
        if not all(math.isfinite(value) for value in (east, north, speed, course)) or speed < 0:
            error = ValueError('Invalid vessel position or velocity.')
            self._vessel_dialog.awaiting_position = False
            self._vessel_dialog.show_error(error)
            self._vessel_dialog.show()
            self._creation_map.set_interaction_mode('select')
            raise error
        heading = math.radians(course)
        vessel.initial_state = [east, speed*math.sin(heading), north, speed*math.cos(heading)]
        self._vessel_dialog.set_map_position(east, north, show_form=False)
        self._vessel_dialog.speed.setValue(speed_from_mps(speed, self.preferences.get('speed_unit', 'kt')))
        self._vessel_dialog.heading.setValue(course % 360)
        self._submit_vessel(vessel)

    def _cancel_vessel_creation(self):
        if self._placement_kind == 'edit_vector':
            self._placement_kind = self._vector_edit_vessel = None
        if self._placement_kind in {'point', 'vector'} and self._vessel_dialog is not None:
            self._vessel_dialog.reject()

    def _edit_velocity_vector(self, identifier):
        if self.simulator and self.simulator.running:
            raise ValueError('Stop the simulator before editing a vessel.')
        vessel = next((v for v in self.editor.configuration.vessels if v.truth_id == identifier), None)
        if vessel is None:
            return
        self.cancel_tool()
        self._begin_scene_edit()
        # Validate the vector horizon before recording an active edit.
        self.sim_map.set_interaction_mode('create_vessel_vector')
        self._placement_kind = 'edit_vector'
        self._vector_edit_vessel = identifier
        self.sim_map.set_vector_edit_anchor(vessel.initial_state[0], vessel.initial_state[2])
        self.statusBar().showMessage(tr('The initial vector is edited. An active route or a command at time zero can set the movement at execution start.'), 12000)

    def _submit_vessel(self, vessel):
        try:
            self._validate_vessel(vessel)
            config = self.editor.get_configuration()
            config.vessels.append(vessel)
            self.editor.edit_configuration(config, selection=('vessel', vessel.truth_id))
        except (ValueError, TypeError, RuntimeError) as error:
            if self._vessel_dialog is not None:
                self._vessel_dialog.awaiting_position = False
                self._vessel_dialog.show_error(error)
                self._vessel_dialog.show()
                self._vessel_dialog.raise_()
            self.sim_map.set_interaction_mode("select")
            raise
        if self._vessel_dialog:
            self._vessel_dialog.accept()
        if hasattr(self, "_creation_map"):
            self._creation_map.set_interaction_mode("select")
        self._last_sim_key = None
        self._preview_scenario()
        self.editor.select_object('vessel', vessel.truth_id)

    def _form_finished(self, *_):
        form, self._vessel_dialog = self._vessel_dialog, None
        self._placement_vessel = None
        self._placement_kind = None
        if hasattr(self, "_creation_map"):
            self._creation_map.cancel_active_tool()
        if form is not None:
            self.statusBar().clearMessage()
            form.deleteLater()


    def cancel_tool(self):
        if self._origin_pick_active:
            self._origin_pick_active = False
            self.sim_map.set_origin_marker(None)
            if self._origin_dialog is not None and not self._closed:
                self._origin_dialog.show()
        self._cancel_console_annotation()
        if self._vessel_dialog is not None:
            self._vessel_dialog.reject()
        for widget in (self.console_map, self.sim_map, getattr(self, "analysis", None) and self.analysis.map):
            if widget is not None:
                widget.cancel_active_tool()

    def _start_console_annotation(self, kind, label=None):
        self.cancel_tool()
        if label is None:
            label, accepted = QtWidgets.QInputDialog.getText(self, tr('Annotations'), tr('Annotation label (optional)'))
            if not accepted:
                return
        self._annotation_label = label
        self._console_draft.start(kind)
        self.console_map.set_interaction_mode('annotation_'+kind)
        self._refresh_console_annotation()
        self.statusBar().showMessage(tr('Left click adds points; right click or Enter confirms. Escape cancels.'))

    def _refresh_console_annotation(self):
        preview = self._console_draft.preview()
        if preview is None:
            self.console_map.clear_annotation_preview()
        else:
            self.console_map.set_annotation_preview(**preview)

    def _console_annotation_point(self, east, north):
        if not self._console_draft.active:
            return
        self._console_draft.add(east, north)
        self._refresh_console_annotation()
        if self._console_draft.kind == 'point':
            self._finish_console_annotation()

    def _console_annotation_cursor(self, east, north):
        if self._console_draft.active:
            self._console_draft.move(east, north)
            self._refresh_console_annotation()

    def _finish_console_annotation(self):
        if not self._console_draft.active:
            return
        self._console_annotations.append(self._console_draft.finish(label=self._annotation_label))
        self.console_map.set_visual_annotations(self._console_annotations)
        self._refresh_console_annotation()
        self.console_map.set_interaction_mode('select')

    def _cancel_console_annotation(self):
        self._console_draft.cancel()
        self.console_map.clear_annotation_preview()

    def _delete_console_annotation(self, identifier):
        self._console_annotations = [item for item in self._console_annotations if item['id'] != identifier]
        self.console_map.set_visual_annotations(self._console_annotations)


    def _source_menu(self, point, table=None):
        table = table if table is not None else self.sources_table
        index = table.rowAt(point.y())
        row = table.source_at(index)
        source_id = row['source_id'] if row is not None else None
        local = bool(self.simulator and self.simulator.running and
                     source_id in {source.source_id for source in self.simulator.configuration.sensors})
        menu = QtWidgets.QMenu(self)
        restore = menu.addAction(tr('Restore first-appearance order'))
        restore.triggered.connect(table.restore_appearance_order)
        detail = menu.addAction(tr('Source details…'))
        detail.setEnabled(row is not None)
        detail.triggered.connect(lambda: self._inspect_from_space(0, self._select_sensor, source_id))
        menu.addSeparator()
        for label, value in (("Enable simulated reports", True), ("Disable simulated reports", False)):
            action = menu.addAction(tr(label))
            action.setEnabled(local)
            action.triggered.connect(lambda _=False, enabled=value:
                self.guard(lambda: self._set_source_reports(source_id, enabled)))
        menu.exec(table.viewport().mapToGlobal(point))

    def _set_source_reports(self, source_id, enabled):
        self.simulator.set_source_availability(source_id, enabled)
        self.statusBar().showMessage(tr('Source report change queued for the next simulation step.'), 6000)


    def _show_inspector_field_help(self, message):
        status = self.statusBar()
        if status.currentMessage() != message:
            status.showMessage(message, 6000)

    def _open_track_reports(self, space, number):
        from .associated_reports import AssociatedReportsDialog
        widget = self.analysis.map if space == 2 else self.console_map
        frame = widget.snapshot
        if frame is None or not any(track.number == number for track in frame.tracks):
            return
        reader = self.analysis.reader if space == 2 else self._current_reader()
        if reader is None:
            return
        dialog = AssociatedReportsDialog(reader.path, number, frame.time, frame.execution_id, self,
                                         variant=reader.variant,
                                         immutable=space == 2 and self.analysis.recording_source.immutable)
        if space == 2:
            self.analysis.recording_closing.connect(dialog.close)
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        if not hasattr(self, '_track_report_dialogs'):
            self._track_report_dialogs = []
        self._track_report_dialogs.append(dialog)
        dialog.destroyed.connect(lambda _=None, value=dialog:
            self._track_report_dialogs.remove(value) if value in self._track_report_dialogs else None)
        dialog.show()

    def _truth_changed(self, checked):
        self.console_map.set_reference_visibility(checked)
        preferences = {**self.preferences, "evaluation_mode": bool(checked)}
        self.console_map.set_preferences(preferences)
        self._last_console_key = None
        self.refresh()

    def _analysis_selection(self):
        pane = self.analysis
        ctx = pane.recording
        if ctx and ctx.map_page and pane.stack.currentWidget() is ctx.map_page and not pane.adding:
            return ctx.map_page.selection
        return "", ""

    def _inspect_analysis(self, kind, identifier):
        if self._active_space() != 2:
            return
        self.properties_dock.toggleViewAction().setVisible(bool(kind))
        if not kind:
            self._clear_selection()
            self.properties_dock.hide()
            return
        self.properties_dock.show()
        if kind == "track":
            self._inspect_from_space(2, self._select_track, identifier)
        elif kind == "sensor":
            self._inspect_from_space(2, self._select_sensor, identifier)
        elif kind == "object":
            self._clear_selection()
            self._inspector_space = 2
            self.refresh_properties()

    def _inspect_from_space(self, space, callback, value):
        self._inspector_space = space
        callback(value)

    def _inspected_map(self):
        space = getattr(self, '_inspector_space', self._active_space())
        return (self.console_map, self.sim_map, self.analysis.map)[space]

    def _select_track(self, number):
        self.selected_track = number or None
        self.selected_report_id = None
        self.selected_sensor_id = None
        self.refresh_properties()

    def _select_sensor(self, source_id):
        self.selected_sensor_id = source_id or None
        self._inspected_map().selected_sensor = self.selected_sensor_id
        self._inspected_map().refresh()
        self.properties_dock.show()
        self.selected_track = self.selected_report_id = None
        self.refresh_properties()

    def _clear_selection(self):
        self.selected_track = self.selected_report_id = None
        self.selected_sensor_id = None
        self.properties.clear()
        for widget in (self.console_map, self.analysis.map):
            widget.set_selected_track(None)
            widget.selected_report = None
            widget.selected_sensor = None

    def _select_report(self, report_id):
        if not report_id:
            return
        self.selected_report_id = report_id
        self.selected_track = self.selected_sensor_id = None
        self._show_selected_report()

    def _inspector_reader(self):
        return self.analysis.reader if getattr(self, '_inspector_space', self._active_space()) == 2 else self._current_reader()

    def _show_selected_report(self):
        report_id = self.selected_report_id
        reader = self._inspector_reader()
        replay = getattr(self, '_inspector_space', self._active_space()) == 2
        frame = self.analysis.frame(self.analysis.index) if replay and self.analysis.frame_count else self.receiver.latest_snapshot
        now = frame.time if replay and frame else self.receiver.current_time
        if reader is not None:
            report = reader.report(report_id, execution_id=frame.execution_id if frame else None)
        elif not replay:
            reports = self.receiver.view_result(report_limit=500, snapshot_limit=240).reports
            report = next((item for item in reports if item.report_id == report_id), None)
        else:
            report = None
        self.properties_dock.setWindowTitle(tr('Inspector')+' · '+tr('Report'))
        token = ('report', report_id)
        if report is None or report.received_at is None or report.received_at > now+1e-8:
            self.properties.present_empty_report(token, tr('This report was not available at the selected instant.'))
            return
        names = {sensor.source_id: sensor.name for sensor in getattr(self._inspected_map().configuration, 'sensors', ())}
        self._present_inspector_report(self._report_entry(report, names, now), token)

    def _original_measurement(self, report):
        key = (report.report_id, report.message_text)
        if key not in self._original_measurement_cache:
            self._original_measurement_cache[key] = original_sapient_measurement(report)
            if len(self._original_measurement_cache) > 32:
                self._original_measurement_cache.popitem(last=False)
        return self._original_measurement_cache[key]

    @staticmethod
    def _report_entry(report, names, now, identifier=None, *, source_history=False):
        kind = {'radar': 'Radar report', 'ais': 'AIS report', 'eoir': 'EO/IR observation'}.get(report.kind, 'Report')
        visible = report_at_time(report, now)
        if source_history and visible['status'] == 'duplicate' and visible['decision_at'] is not None:
            visible['track_number'] = report.track_number
        source = names.get(report.source_id, report.source_id)
        return identifier, source, tr(kind), report, report_status_label(visible), visible

    def _present_inspector_report(self, entry, token=None):
        _, source, kind, report, _, visible = entry
        original = self._original_measurement(report)
        title = f'{source} · {kind}'
        if token is None:
            previous = getattr(self, '_individual_report_dialog', None)
            if previous is not None:
                previous.close()
            dialog = open_report_detail(self, title, visible, original, self._show_inspector_field_help)
            self._individual_report_dialog = dialog
            dialog.finished.connect(self._individual_report_closed)
            return
        tech = [inspector_row(key, key, str(value)) for key, value in visible.items() if key != 'message_text']
        for field in ('observed_utc', 'observed_local_at', 'received_wall_at', 'execution_id', 'ais_mode',
            'ais_class', 'navigation_status', 'velocity_enu', 'velocity_std_enu'):
            value = getattr(report, field)
            if value is not None:
                tech.append(inspector_row(field, field, str(value)))
        self.properties.present_report(token, title, visible, original, tech)

    def _individual_report_closed(self, *_):
        self._individual_report_dialog = None

    def _inspector_report_history(self, names, reader, now, execution_id, *, track=None,
                                 source_id=None, source_kind=None, recent=(), revision=None):
        source_history = source_id is not None
        key = (self.properties.revision, (reader.path, reader.variant) if reader else None,
               source_id if source_history else track.number, execution_id, i18n.language())
        reset = key != getattr(self, '_inspector_report_key', None)
        previous_time = None if reset else self._inspector_report_time
        if not reset and (previous_time, self._inspector_report_revision) == (now, revision):
            return
        from .associated_reports import inspector_report_updates
        try:
            reports = inspector_report_updates(reader, track, now, execution_id,
                since=previous_time, reports=recent, source_id=source_id, source_kind=source_kind)
        except (sqlite3.Error, ValueError) as error:
            self.properties.present_history((), until=now, reset=reset,
                message=tr('Report query failed: {error}', error=error))
            return
        entries = []
        for visible_at, row, report in reports:
            if reader is None:
                identity = (visible_at, report.source_id, report.report_id, report.received_at)
            elif source_history:
                identity = (visible_at, report.received_wall_at or 0., abs(row), row)
            else:
                identity = (visible_at, row)
            entries.append(self._report_entry(report, names, now, identity, source_history=source_history))
        self.properties.present_history(entries, until=now, reset=reset)
        self._inspector_report_key = key
        self._inspector_report_time = now
        self._inspector_report_revision = revision

    def _sensor_report_history(self, name, kind, replay):
        reader = self._inspector_reader()
        if replay:
            if not self.analysis.frame_count:
                self.properties.present_history((), until=0., reset=True)
                self._inspector_report_key = None
                return
            now = self.analysis.frame(self.analysis.index).time
            revision = None
        else:
            stats = self.receiver.statistics()
            now = stats['time']
            revision = (stats['frames_received'], stats['processing_revision'])
        recent = self.receiver.view_result(report_limit=500).reports if reader is None and not replay else ()
        self._inspector_report_history({self.selected_sensor_id: name}, reader, now, None, source_id=self.selected_sensor_id,
                                       source_kind=kind, recent=recent, revision=revision)

    def refresh_properties(self):
        if self.selected_report_id:
            self._show_selected_report()
            return
        inspected_map = self._inspected_map()
        config = inspected_map.configuration or ScenarioConfig(vessels=[], sensors=[])
        origin = (config.origin_latitude, config.origin_longitude, config.origin_height)
        coordinate_format = self.preferences.get('coordinate_format', 'WGS84')
        unit = self.preferences['distance_unit']
        if inspected_map is self.analysis.map and self._analysis_selection()[0] == "object":
            _, identifier = self._analysis_selection()
            frame = inspected_map.snapshot
            point = next((p for p in frame.truth if p.truth_id == identifier), None) if frame else None
            if not point:
                self.properties.clear()
                return
            scene = self.analysis.recording.map_page.canvas.scene
            name = dict(scene.objects).get(identifier, identifier)
            self.properties_dock.setWindowTitle(tr('Inspector')+' · '+tr('Simulated reference'))
            self.properties.present_summary(('reference', identifier), name, (tr('Simulated reference'), ''), [
                inspector_row('position', tr('Position'), format_position(
                    point.state[0], point.state[2], origin, coordinate_format, unit)),
                inspector_row('publication', tr('Publication'), format_time(frame.time)),
                inspector_row('classification', tr('Classification'), tr(point.classification) or '—')])
            return
        if self.selected_sensor_id:
            replay = getattr(self, '_inspector_space', self._active_space()) == 2
            sensor = next((s for s in config.sensors if s.source_id == self.selected_sensor_id), None)
            state = (next((row for row in self.receiver.sources() if row['source_id'] == self.selected_sensor_id), None)
                     if not replay else None)
            if sensor is None and state is None:
                self.properties.clear()
                return
            self.properties_dock.setWindowTitle(tr('Inspector')+' · '+tr('Sensor'))
            name = sensor.name if sensor else state.get('name', self.selected_sensor_id)
            kind = sensor.kind if sensor else state.get('kind', '')
            rows = []
            if sensor is not None:
                rows.append(inspector_row('position', tr('Position'),
                    format_position(sensor.east, sensor.north, origin, coordinate_format, unit)))
            if state is not None:
                registration = tr('Accepted' if state.get('registered') is True else 'Rejected' if state.get('last_error') else 'Pending')
                rows.extend([
                    inspector_row('connection', tr('Connection'), tr('Connected' if state.get('connected') else 'Disconnected'),
                        tooltip=tr(STATE_HELP)),
                    inspector_row('registration', tr('Registration'), registration),
                    inspector_row('last_message', tr('Last message'), source_time(state)[0]),
                    inspector_row('last_report', tr('Last report'), source_time(state, observation=True)[0]),
                    inspector_row('error', tr('Technical error'), tr(state.get('last_error', '')), tooltip=tr(TECHNICAL_ERROR_HELP))])
            details = {**(asdict(sensor) if sensor else {}), **(state or {})}
            if state is not None:
                details['last_message_clock_detail'] = source_time(state)[2]
                details['last_report_clock_detail'] = source_time(state, observation=True)[2]
            technical = [inspector_row(key, key, str(value)) for key, value in details.items()]
            self.properties.present_summary(('sensor', self.selected_sensor_id), name, (tr(kind.upper()), ''), rows,
                technical=technical)
            if self.properties.in_context_reports:
                self._sensor_report_history(name, kind, replay)
            return
        frame = inspected_map.snapshot
        if frame is None and getattr(self, '_inspector_space', self._active_space()) != 2:
            frame = self.receiver.latest_snapshot
        track = next((track for track in frame.tracks if track.number == self.selected_track), None) if frame else None
        if track is None:
            dropped = next(((track, at, until) for track, at, until in inspected_map.dropped_track_marks()
                            if track.number == self.selected_track), None) if self.selected_track else None
            if dropped:
                previous, dropped_at, visible_until = dropped
                self.properties_dock.setWindowTitle(tr('Inspector')+' · '+tr('Track'))
                self.properties.present_summary(('drop', previous.number), previous.number,
                    (tr('DROP'), tr('The track was deleted. A later report requires a new initiation.')),
                    [inspector_row('deletion', tr('Deletion'), format_time(dropped_at))],
                    technical=maintenance_summary(previous, dropped=(dropped_at, visible_until)))
                return
            self.properties.clear()
            self.properties_dock.setWindowTitle(tr('Inspector'))
            return
        self.properties_dock.setWindowTitle(tr('Inspector')+' · '+tr('Track'))
        from .presentation_units import format_distance
        names = {sensor.source_id: sensor.name for sensor in config.sensors}
        source_name = lambda identifier: names.get(identifier, identifier or "—")
        display_time = track.time
        information_age = lambda origin: None if origin is None else max(0.0, display_time-origin)
        status = inspected_map.display_track_status(track)
        status_help = {
            'Updated': 'Updated means an expected radar or AIS contribution is still within its window. The estimate can be projected and its age still increases.',
            'Prediction': 'No new position observation incorporated in time. The published position is projected.',
            'LOST': 'Recoverable phase. The projected position is still published. A compatible, admissible position report received in full by the deadline can recover the same track number.',
        }.get(status, '')
        uncertainty = horizontal_major_axis_std(track.covariance)
        observation = format_time(track.last_kinematic_at)
        age = information_age(track.last_kinematic_at)
        if age is not None:
            observation = TimeText(tr('{time} · {age} ago', time=observation, age=format_time(age)),
                                   observation.exact)
        rows = [inspector_row('position', tr('Position'), format_position(track.state[0],track.state[2],origin,coordinate_format,unit)),
            inspector_row('movement', tr('Movement'), ' · '.join((
                format_speed(math.hypot(track.state[1],track.state[3]), self.preferences['speed_unit']),
                format_course(course_degrees(track.state[1],track.state[3]))))),
            inspector_row('last_observation', tr('Last position update'), observation,
                tooltip=tr('Age since the last valid radar or AIS position observation, in seconds.')),
            inspector_row('position_uncertainty', tr('Uncertainty σ'),
                format_distance(uncertainty, 'm') if uncertainty is not None else '—',
                tooltip=tr('Horizontal position standard deviation, major axis.'))]

        def attribute_row(key, label, value, source, observed_at, help_text):
            context = f"{tr('Observation')} {format_time(observed_at)}" if observed_at is not None else ''
            return inspector_row(key, tr(label), value, source_name(source),
                format_age(information_age(observed_at)), tooltip='\n'.join(filter(None, (tr(help_text), context))))

        attributes = []
        if track.identity:
            attributes.append(attribute_row('identity', 'MMSI', track.identity, track.identity_source, track.identity_at,
                'Identity reported by AIS. Age starts at the observation that supplied this MMSI, which can remain visible after AIS position support has expired.'))
        reader = self._inspector_reader()
        key = ((reader.path, reader.variant) if reader else None, frame.execution_id, frame.time, track.number, track.identity)
        if key != getattr(self, '_provenance_key', None):
            reports = (reader.track_contributions_at(track.number, frame.time, identity=track.identity,
                        execution_id=frame.execution_id) if reader else self.receiver.view_result(report_limit=500).reports)
            reports = [report for report in reports if report.execution_id == frame.execution_id]
            self._provenance_key = key
            self._provenance_rows = source_provenance(track, reports, config.sensors, frame.time, 2*config.fusion_period)
            self._provenance_reports = reports
            self._reported_equipment = (reader.track_ais_class_at(track.number, track.time, track.identity, frame.execution_id)
                if reader else latest_reported_ais_class(track, reports, frame.execution_id))
        evidence = self._provenance_rows
        cadence = ais_cadence_row(track, evidence, self._provenance_reports)
        if cadence is not None:
            rows.append(cadence)
        if self._reported_equipment is not None:
            equipment = self._reported_equipment
            attributes.append(ais_class_row(equipment, display_time, source_name(equipment.source_id)))
        navigation_hint = "Navigation status reported by this source for the track's MMSI."
        last_navigation = max((row for row in evidence if row['navigation_status'] is not None),
                              key=lambda row: row['navigation_observed_at'], default=None)
        if last_navigation is not None:
            navigation = last_navigation['navigation_status']
            attributes.append(attribute_row('navigation_status', 'Navigation status',
                tr(navigation.replace('_', ' ').capitalize()), last_navigation['source_id'],
                last_navigation['navigation_observed_at'], navigation_hint))
        if track.classification:
            attributes.append(attribute_row('classification', 'EO/IR class', tr(track.classification),
                track.classification_source, track.classification_at,
                'Category reported by EO/IR. Age starts at the observation that supplied this class.'))
        order = {'radar': 0, 'ais': 1, 'eoir': 2}
        ordered = sorted(evidence, key=lambda row: (order.get(row['kind'], 3), row['name']))
        sources = ' · '.join(dict.fromkeys(row['name'] for row in ordered))

        advanced = [*maintenance_summary(track),
            inspector_row('publication', tr('Publication'), format_time(display_time),
                tooltip=tr('Time at which this estimate was published.')),
            inspector_row('predicted', tr('Projected position'), tr('Yes' if track.predicted else 'No'),
                tooltip=tr('State propagated to the publication time without adding a measurement.'))]
        if coordinate_format == 'ENU':
            advanced.append(inspector_row('enu_origin', tr('ENU origin'), str(origin)))
        if track.classification_confidence is not None:
            advanced.append(inspector_row('confidence', tr('Reported confidence (0–1)'), f'{track.classification_confidence:.3f}'))

        def source_row(row):
            identifier = row['source_id']
            support = track.kinematic_supports.get(identifier)
            children = [inspector_row(field, tr(label), format_time(row[field]), tooltip=tr(help_text))
                for label, field, help_text in (
                    ('Reception', 'latest_received_at', 'Latest recorded reception of a contribution from this source.'),
                    ('Incorporation', 'latest_incorporated_at', 'Latest incorporation of a contribution from this source.'))
                if row[field] is not None]
            if row['kind'] == 'ais' or (support and support['kind'] == 'ais'):
                navigation, navigation_at = row['navigation_status'], row['navigation_observed_at']
                navigation_text = tr(navigation.replace('_', ' ').capitalize() if navigation else 'No navigation status reported')
                navigation_help = tr(navigation_hint)
                if navigation_at is not None:
                    navigation_help += f"\n{tr('Observation')} {format_time(navigation_at)}"
                children.insert(0, inspector_row('navigation_status', tr('Navigation status'), navigation_text,
                    age=format_age(information_age(navigation_at)), tooltip=navigation_help))
            if support:
                return sensor_support_row(identifier, support, track, config.tracking, self._provenance_reports, children)
            kind = {'radar': 'Radar', 'ais': 'AIS', 'eoir': 'EO/IR'}.get(row['kind'], '')
            details = [inspector_row('type', tr('Type'), kind or '—')]
            observed_at = row['latest_observed_at']
            if kind == 'EO/IR':
                classification, classification_at = row['latest_classification'], row['classification_observed_at']
                if identifier == track.classification_source and track.classification:
                    classification, classification_at = track.classification, track.classification_at
                classification_help = tr('Category reported by EO/IR. Age starts at the observation that supplied this class.')
                if classification_at is not None:
                    classification_help += f"\n{tr('Observation')} {format_time(classification_at)}"
                details.append(inspector_row('classification', tr('Classification'),
                    tr(classification or 'No classification reported'), age=format_age(information_age(classification_at)),
                    tooltip=classification_help))
                if classification_at is not None and classification_at != observed_at:
                    details.append(inspector_row('classification_observation', tr('Classification observation'),
                                                 format_time(classification_at)))
            elif kind in ('Radar', 'AIS'):
                details.insert(0, inspector_row('support_state', tr('State'), tr('Historical contribution')))
            if observed_at is not None:
                details.append(source_observation_row(observed_at, display_time))
            return source_header(row['name'], identifier, (*details, *children))
        if ordered:
            advanced.append(inspector_section('sources', tr('Sensors and maintenance'),
                [source_row(row) for row in ordered]))
        advanced.append(internal_track_rows(track))
        self.properties.present_summary(('track', track.number), track.number, (tr(status), tr(status_help)),
            rows, attributes, sources, advanced)
        if self.properties.in_context_reports:
            self._inspector_report_history(names, reader, frame.time, frame.execution_id,
                                           track=track, recent=self._provenance_reports)

    def _current_reader(self):
        path = self.receiver.recording_path or getattr(self.receiver, "last_recording_path", None)
        if not path or not Path(path).exists():
            return None
        if str(path) != self._recording_reader_path:
            if self._recording_reader:
                self._recording_reader.close()
            from .recording import RecordingReader
            self._recording_reader = RecordingReader(path)
            self._recording_reader_path = str(path)
        return self._recording_reader

    def _close_console_reader(self):
        if self._recording_reader is not None:
            self._recording_reader.close()
            self._recording_reader = None
            self._recording_reader_path = None

    def refresh(self):
        if self._closed:
            if self._closing_after_evaluation and not self.pending_recording_evaluations:
                self._closing_after_evaluation = False
                self.close()
            return
        self._show_recording_evaluation_results()
        # Read one completed display sample. Periodic GUI refreshes must not
        # wait for the simulator's TCP/fusion critical section.
        presentation = self.simulator.display_snapshot() if self.simulator else None
        previous_context = getattr(self, "_display_context", None)
        self._display_context = presentation if presentation is not None else {"state": None}
        try:
            self._refresh_display(presentation)
        finally:
            self._display_context = previous_context

    def _refresh_display(self, presentation):
        simulator_state = presentation["state"] if presentation is not None else None
        local = simulator_state in {"running", "paused"}
        paused = simulator_state == "paused"
        active = self.receiver.is_active
        session_open = self.receiver.session_id is not None
        if not active:
            self._close_console_reader()
        self.receive_button.setEnabled(not active)
        self.stop_receive_button.setEnabled(active)
        self._sync_test_mode_checks()
        for checkbox in (self.console_test_mode, self.test_mode):
            checkbox.setEnabled(not active and not local)
        self.console_test_notice.setVisible(self.receiver.test_mode)
        self.console_processing.setEnabled(not active)
        self.console_cycle.setEnabled(self.console_processing.isEnabled())
        self.console_settings_form.setRowVisible(self.console_cycle, self.console_processing.currentData() == "reference")
        if self.console_group_wait is not None:
            self.console_group_wait.setEnabled(not active)
            self.console_settings_form.setRowVisible(self.console_group_wait, self.console_processing.currentData() == "available")
        self.sim_rate.setEnabled(self.receiver.test_mode)
        self.session_name.setReadOnly(active)
        stats = self.receiver.statistics()
        post_run = stats.get('post_run_active', False)
        endpoint = self.receiver.endpoint if active else None
        reception_status = "Receiving" if stats.get("connections", 0) else "Waiting for sources"
        session_label = stats.get('session_name','')
        if session_open and self.session_name.text()!=session_label:self.session_name.setText(session_label)
        self.console_status.setText((f"127.0.0.1:{endpoint[1]} · {tr(reception_status)} · {session_label} · t={format_time(self.receiver.current_time)} · {tr('Received')}: {stats.get('frames_received',0)} · {tr('Rejected')}: {stats.get('messages_rejected',0)}") if active else tr('Reception stopped')+(f' · {session_label} · t={format_time(self.receiver.current_time)}' if session_open else ''))
        status_help = f'{self.console_status.text()}\n{self.receiver.current_time!r} s'
        if stats.get('track_numbers_exhausted'):
            notice = tr('Track numbers exhausted. Existing tracks continue; create a new surveillance session to initiate new tracks.')
            status_help += '\n'+notice
            if not self._track_number_notice:
                self.statusBar().showMessage(notice, 15000)
        self._track_number_notice = bool(stats.get('track_numbers_exhausted'))
        self.console_status.setToolTip(status_help)
        all_rows = self.receiver.sources() if session_open else []
        wall_now = time.time()
        rows = [row for row in all_rows if row.get("connected") or row.get("disconnected_wall") is None or wall_now-row["disconnected_wall"] < 60.]
        self._source_rows = rows
        self._fill_sources_table(self.sources_table, rows)
        if self._source_history_dialog is not None and self._source_history_dialog.isVisible():
            historical = [row for row in all_rows if not row.get('connected')
                          and row.get('disconnected_wall') is not None
                          and wall_now-row['disconnected_wall'] >= 60.]
            self._fill_sources_table(self._source_history_dialog.sources_table, historical)
            self._source_history_dialog.empty_label.setVisible(not historical)
        if stats.get("error") and stats["error"] != self._last_error:
            self._last_error = stats["error"]
            self.statusBar().showMessage(tr(stats["error"]), 15000)
        reference_error = presentation.get("reference_error", "") if presentation is not None else ""
        if reference_error and reference_error != getattr(self, "_last_reference_error", ""):
            self.statusBar().showMessage(f"{tr('Could not save the simulated reference.')} {reference_error}", 15000)
        self._last_reference_error = reference_error
        session_id = self.receiver.session_id
        if session_id != self._session_id:
            self._session_id = session_id
            self.console_map.reset_session()
            self.selected_track = None
            self.selected_report_id = None
            self._last_console_key = None
        reference_enabled = self.truth_check.isChecked()
        execution_id = (stats.get('execution') or {}).get('id')
        uses_local_reference = False
        if active and reference_enabled and presentation is not None:
            uses_local_reference = (execution_id is not None
                                    and presentation.get('execution_id') == execution_id
                                    and presentation.get('session_id') == session_id)
            if self.causal_input and not self.receiver.test_mode:
                # Normal reception deliberately has no simulated-clock
                # session markers. Pair this owned Simulator through its
                # connected data destination for display alone.
                uses_local_reference = (presentation.get('destination') == endpoint
                                        and presentation.get('connection_state') == 'connected')
        key = (active, session_id, self.receiver.latest_snapshot.time if self.receiver.latest_snapshot else None,
               stats.get("frames_received"), stats.get("processing_revision"), reference_enabled,
               execution_id, uses_local_reference, i18n.language(),
               simulator_state,
               presentation["evaluation_count"] if presentation is not None else 0)
        if key != self._last_console_key and self._space_visible(0):
            self._last_console_key = key
            result = self.receiver.view_result(report_limit=500, snapshot_limit=240)
            config = _public_config(result.configuration)
            # Public StatusReports supply geometry, never simulator truth.
            geometry_fields = ("east", "north", "heading_deg", "bearing_std_deg", "range_std_m",
                               "position_std_m", "fov_deg", "max_range_m")
            sensors = {sensor.source_id: sensor for sensor in config.sensors}
            for row in rows:
                if row.get("geometry_origin") == "status_report":
                    sensor = sensors.get(row["source_id"]) or SensorConfig(node_id=row["source_id"],
                        kind=row["kind"], name=row.get("name") or row["source_id"])
                    for field in geometry_fields:
                        if row.get(field) is not None:
                            setattr(sensor, field, row[field])
                    sensors[sensor.source_id] = sensor
            config.sensors = list(sensors.values())
            if not session_open:config.sensors=[]
            frame = result.snapshots[-1] if result.snapshots else None
            reader = self._current_reader() if active else None
            displayed_frame = reader.snapshot(reader.snapshot_count-1, include_live_reference=False) if active and session_open and reader is not None and reader.snapshot_count else frame
            if displayed_frame is not None and execution_id and displayed_frame.execution_id!=execution_id:
                displayed_frame=None
            with self.console_map.batch_update():
                self.console_map.set_received_coverage(self.coverage_action.isChecked(),
                    [row['source_id'] for row in rows if row.get('geometry_origin') == 'status_report'])
                self.console_map.update_scene(frame, result, config, len(result.snapshots)-1)
                self.console_map.set_clock_time(self.receiver.current_time)
                if not uses_local_reference:
                    self.console_map.set_visual_reference(
                        displayed_frame.truth if displayed_frame and reference_enabled else None,
                        presented_at=displayed_frame.time if displayed_frame and reference_enabled else None)
                if active and config.sensors and frame is not None and frame.tracks:
                    # New public spatial context needs one initial framing.
                    # Session IDs, live reports and tracking outputs are not
                    # context changes and must not undo a user's pan/zoom.
                    context_key = (
                        (config.origin_latitude, config.origin_longitude, config.origin_height),
                        config.map_settings.get("kind", "technical"),
                        config.map_settings.get("geojson_path", ""),
                        # Ignore sub-centimetre geodetic round-trip noise.
                        tuple(sorted((source.kind, round(source.east, 2), round(source.north, 2))
                                     for source in config.sensors)),
                    )
                    if context_key != self._console_context_key:
                        self.console_map.auto_fit()
                        self._console_context_key = context_key
            if displayed_frame is not None:
                self.console_publication.setText(f"{tr('Last publication')}: {format_time(displayed_frame.time)}")
                self.console_publication.setToolTip(f'{displayed_frame.time!r} s')
                self.console_publication.show()
            else:
                self.console_publication.clear()
                self.console_publication.setToolTip("")
                self.console_publication.hide()
            self.refresh_properties()
        # Advancing the display clock is independent of new frames/publications.
        # A commit may also resolve reports after their receipt counter changed.
        if self._space_visible(0):
            display_clock = self.receiver.current_time
            self.console_map.set_clock_time(display_clock)
            sensor_reports = self.selected_sensor_id and self.properties.in_context_reports
            inspector_clock = (session_id, display_clock, self.selected_track, self.selected_report_id, sensor_reports)
            if inspector_clock != getattr(self, "_last_inspector_clock", None):
                self._last_inspector_clock = inspector_clock
                if self.selected_track or self.selected_report_id or sensor_reports:
                    self.refresh_properties()
        if uses_local_reference and self._space_visible(0):
            if local:
                stamp = round(presentation['time']+presentation['session_offset'], 6)
                if self.causal_input or stamp <= self.receiver.current_time+1e-6:
                    # The simulator publishes complete visual samples even
                    # between TCP clock commits. The reference keeps its own
                    # timestamp and leaves the receiver's clock untouched.
                    truth = _console_reference(presentation, self.console_map._origin(), stamp, execution_id)
                    self.console_map.set_visual_reference(truth, presented_at=stamp)
            else:
                # The ended simulator no longer supplies a live reference.
                self.console_map.set_visual_reference((), presented_at=None)
        self.console_map.set_console_reception_active(active, clock_time=stats.get('time'),
            **_console_display_lifecycle(active, stats, presentation, self.receiver.session_id))
        has_source = any(sensor.enabled for sensor in self.editor.configuration.sensors)
        self.start_sim_button.setEnabled(not local and has_source)
        self.start_sim_button.setToolTip('' if has_source else tr('Add an enabled sensor to run the scenario.'))
        self.stop_sim_button.setEnabled(local)
        self.start_sim_button.setText(tr('Start'))
        self.pause_experiment_action.setEnabled(local or post_run)
        experiment_paused = paused or post_run and stats.get('paused')
        self.pause_experiment_action.setText(tr('Continue experiment' if experiment_paused else 'Pause experiment'))
        self.pause_experiment_action.setToolTip(tr(
            'F6 · Continue the shared experiment clock.' if experiment_paused else
            'F6 · Pause the shared clock, including tracking maintenance after the simulator ends.'
            if local or post_run else 'F6 is available while the simulator runs or tracking maintenance continues.'))
        for index, action in enumerate(self.navigation_actions):
            action.setChecked(self._active_space() == index)
        self.experiment_toolbar.setVisible(self._active_space() in (0, 1))
        self.sim_mode_indicator.setText('  '+tr('Test mode · Acceleration available' if self.receiver.test_mode else 'Normal mode · 1×'))
        if presentation is not None:
            wall, logical = time.monotonic(), presentation["time"]
            if local and not paused:
                if self._rate_sample is not None and wall-self._rate_sample[0] >= 1:
                    self._achieved_rate = (logical-self._rate_sample[1])/(wall-self._rate_sample[0])
                    self._rate_sample = (wall, logical)
                elif self._rate_sample is None:
                    self._rate_sample = (wall, logical)
            else:
                self._rate_sample = None
            speed = (f" · {tr('Achieved speed')}: {self._achieved_rate:.1f}×"
                     if local and not paused and self._achieved_rate is not None else "")
            connection = presentation["connection_state"]
            connection_text = tr("Waiting for receiver") if connection in {"waiting", "disconnected"} else tr(connection)
            final_view = not local and self._show_simulation_result
            if not local and not final_view:
                self.sim_status.setText(f"{tr('prepared')} · {format_time(0.)}")
            else:
                self.sim_status.setText(f"{tr(simulator_state)} · {format_time(logical)} · {connection_text}"+speed)
            displayed_time = logical if local or final_view else 0.
            self.sim_status.setToolTip(f'{displayed_time!r} s'+ ('\n'+tr("Final simulation state. Select an editor object or tool to edit the initial scenario.") if final_view else ''))
            if presentation["error"] and presentation["error"] != self._last_error:
                self._last_error = presentation["error"]
                self.statusBar().showMessage(tr(presentation["error"]), 15000)
            sim_key = (simulator_state, logical, self._show_simulation_result)
            if sim_key != self._last_sim_key and self._space_visible(1):
                self._last_sim_key = sim_key
                if local or final_view:
                    with self.sim_map.batch_update():
                        self.sim_map.update_scene(None, None, presentation["configuration"], 0)
                        self.sim_map.set_live_truth(presentation["truth"])
                        self.sim_map.set_clock_time(logical)
                else:
                    # Explicit editing/reset leaves the retained final result.
                    # A former session must not overwrite a newly created boat.
                    with self.sim_map.batch_update():
                        self._preview_scenario()
                        self.sim_map.set_clock_time(0)
        else:
            self.sim_status.setText(tr("prepared"))
        self._edit_lock(active=local)
        self._apply_action_availability("paused" if paused else "running" if local else "finished" if self._show_simulation_result else "prepared")


    def _space_changed(self, index):
        self._pin_workspace_navigation()
        self._last_console_key = self._last_sim_key = None
        self._clear_selection()
        for panel, active in ((self.sources_dock, index == 0), (self.properties_dock, index == 0)):
            if active and panel in self._suspended_console_panels:
                self._suspended_console_panels.remove(panel)
                panel.show()
            elif not active and not panel.isHidden():
                self._suspended_console_panels.add(panel)
                panel.hide()
        self.cancel_tool()
        if index == 2:
            self._inspect_analysis(*self._analysis_selection())
        if not self._space_visible(2):
            self.analysis.stop_playback()
            self.analysis.close_variant_comparison()
        self._apply_action_availability("running" if self.simulator and self.simulator.running else "prepared")
        self.experiment_toolbar.setVisible(index in (0, 1))
        self._tool_instruction_changed('')
        self.spaces.updateGeometry()
        self.layout().invalidate()

    def new_scenario(self):
        if self._origin_dialog is not None:
            self._origin_dialog.close()
        self.editor.new_scenario()
        self._show_workspace(1)

    def _visible_geographic_reference(self):
        center = self.sim_map.camera_state()['center']
        latitude, longitude, _ = enu_to_wgs84(*center, *self.sim_map._origin())
        return latitude, longitude, 0.

    def choose_scenario_origin(self):
        if self.simulator and self.simulator.running or self.editor.origin_confirmed:
            return
        if self._origin_dialog is not None:
            self._origin_dialog.show()
            self._origin_dialog.raise_()
            return
        self.spaces.setCurrentIndex(1)
        dialog = ScenarioOriginDialog(self)
        self._origin_dialog = dialog
        dialog.pick_map_requested.connect(self._pick_origin_on_map)
        dialog.accepted.connect(self._confirm_scenario_origin)
        dialog.finished.connect(self._origin_dialog_finished)
        dialog.finished.connect(dialog.deleteLater)
        dialog.show()

    def _pick_origin_on_map(self):
        if self._origin_dialog is None:
            return
        self._origin_dialog.hide()
        self._origin_pick_active = True
        self.sim_map.set_interaction_mode('select_origin')

    def _confirm_scenario_origin(self):
        if self._origin_dialog is None:
            return
        self.editor.confirm_origin(*self._origin_dialog.origin())
        self.sim_map.set_origin_marker((0., 0.))
        # Initial preparation view uses the generic sensor range, not a
        # physical validity limit for the local tracking model.
        radius = SensorConfig().max_range_m
        self.sim_map.setRange(xRange=(-radius, radius), yRange=(-radius, radius), padding=0)

    def _origin_dialog_finished(self, *_):
        self._origin_pick_active = False
        self.sim_map.set_interaction_mode('select')
        if not self.editor.origin_confirmed:
            self.sim_map.set_origin_marker(None)
        self._origin_dialog = None
        self._tool_instruction_changed('')

    def open_scenario(self, path=None):
        if self.simulator and self.simulator.running:
            raise ValueError("Stop the simulator before changing the scenario.")
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Open another scenario…"),
                str(self.catalog.open_directory), tr("Scenario JSON (*.json)"))
        if path:
            if self._origin_dialog is not None:
                self._origin_dialog.reject()
            self._origin_pick_active = False
            self.editor.set_configuration(ScenarioConfig.load_scenario(path))
            self.editor.current_path = Path(path).resolve()
            self.catalog.add_recent(self.editor.current_path)
            self._reload_scenario_library()
            self.sim_map.set_origin_marker((0., 0.))
            self._editor_changed(self.editor.configuration)
            self._show_workspace(1)
            self.sim_map.auto_fit()

    def choose_scenario_directory(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Choose scenarios folder"),
            str(self.catalog.scenario_directory))
        if path:
            self.catalog.set_scenario_directory(path)
            self._reload_scenario_library()

    def _reload_scenario_library(self):
        path = self.editor.current_path
        with QtCore.QSignalBlocker(self.scenario_library):
            self.scenario_library.clear()
            self.scenario_library.addItem(tr("Choose a scenario"), None)
            for entry in self.catalog.list_library():
                self.scenario_library.addItem(entry.name, str(entry.path))
            if path is not None:
                self.scenario_library.setCurrentIndex(max(0, self.scenario_library.findData(str(path.resolve()))))

    def _open_library_scenario(self, index):
        path = self.scenario_library.itemData(index)
        if path:
            self.guard(lambda: self.open_scenario(path))
            if self.editor.current_path != Path(path):
                self._reload_scenario_library()

    def presentation_dialog(self):
        dialog = PresentationDialog(self.preferences, self)
        dialog.changed.connect(self.apply_preferences)
        dialog.exec()
        dialog.deleteLater()

    def recording_manager(self):
        dialog = RecordingManagerDialog(self)
        dialog.open_requested.connect(lambda path: self.guard(lambda: self._open_managed_recording(path)))
        dialog.exec()
        dialog.deleteLater()

    def _open_managed_recording(self, path):
        self.analysis.open_recording(path)
        self._show_workspace(2)

    def _apply_track_display_policy(self):
        for widget in (self.console_map, self.analysis.map):
            widget.set_track_status_policy(self.prediction_cycles, drop_seconds=self.drop_seconds, lost_seconds=self.lost_seconds)


    def apply_preferences(self, values):
        self.preferences = deepcopy(values)
        self.preferences["coordinate_format"] = display_coordinate_format(self.preferences.get("coordinate_format"))
        self.preferences["evaluation_mode"] = self.truth_check.isChecked()
        for widget, evaluation_mode in ((self.console_map, self.truth_check.isChecked()),
                                        (self.analysis.map, self.analysis.truth_check.isChecked()),
                                        (self.sim_map, True)):
            widget.set_preferences({**self.preferences, "evaluation_mode": evaluation_mode,
                                    "label_offsets": widget.preferences["label_offsets"]})
        self.editor.set_presentation(self.preferences)
        self.advanced.set_presentation(self.preferences)
        save_presentation(self.preferences)
        self._last_console_key = None
        self.refresh_properties()

    def retranslate_ui(self, *_):
        translate_widget_tree(self)
        self.scenario_library.setItemText(0, tr("Choose a scenario"))
        self._refresh_language_marks()
        for index, title in enumerate(("Surveillance console", "Simulator", "Analysis")):
            self.spaces.setTabText(index, tr(title))
        self.workspace_windows.retranslate()
        for table in self.findChildren(QtWidgets.QTableWidget):
            headers = table.property("header_keys")
            if headers:
                table.setHorizontalHeaderLabels([tr(key) for key in headers])
        self.properties.retranslate()
        self.analysis.retranslate_ui()
        self.setWindowTitle(f"Coastal Fusion · {__version__} [*]")
        self._refresh_history_actions()
        self.editor.retranslate_ui()
        for widget in (self.console_map, self.sim_map, self.analysis.map):
            widget.retranslate()
        self.refresh_properties()
        if hasattr(self, 'timer'):
            self.refresh()

    def _apply_theme(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #111e2b; color: #d7e8f4; }
            QToolBar, QStatusBar { background: #182b3c; padding: 5px; }
            QStatusBar QSizeGrip, QLabel#activeToolInstruction { background: transparent; }
            QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
                background: #0c1722; border: 1px solid #344e62; border-radius: 3px; padding: 4px; }
            QPushButton { background: #223e54; border: 1px solid #42667f; border-radius: 3px; padding: 6px 10px; }
            QPushButton:hover { background: #315772; }
            QPushButton:disabled { color: #8599a8; background: #182735; }
            QPushButton:focus, QComboBox:focus, QLineEdit:focus, QAbstractSpinBox:focus,
            QPlainTextEdit:focus { border-color: #69e2cd; }
            QTableView, QTableWidget, QTreeWidget { background: #0c1722; alternate-background-color: #142331; gridline-color: #263e50; }
            QTableView::item:selected, QTableWidget::item:selected, QTreeWidget::item:selected { background: #28536b; }
            QHeaderView::section { background: #20394c; color: #cce3f3; padding: 5px; border: 0; }
            QTabBar::tab { background: #182c3c; padding: 8px 14px; }
            QTabBar::tab:selected { background: #2b5068; }
            QSplitter::handle { background: #294455; }
        """)

    def closeEvent(self, event):
        if self.campaign_dialog is not None and not self.campaign_dialog.can_close():
            event.ignore()
            return
        if not self._closed:
            if not self.analysis.confirm_close_studies():
                event.ignore()
                return
            self._close_workspaces()
        if self.pending_recording_evaluations:
            self._closing_after_evaluation = True
            self.statusBar().showMessage(tr("Calculating GOSPA for the closed recording…"))
            self.setEnabled(False)
            self.timer.start()
            event.ignore()
            return
        self.timer.stop()
        self._show_recording_evaluation_results()
        self._recording_evaluation_executor.shutdown(wait=False)
        event.accept()

    def _close_workspaces(self):
        self._closed = True
        settings = i18n.settings()
        settings.setValue('consoleWorkspaceState', self.saveState(1))
        settings.setValue('consoleWorkspaceSuspended',
                          [panel.objectName() for panel in self._suspended_console_panels])
        QtWidgets.QApplication.instance().removeEventFilter(self)
        self.timer.stop()
        self._origin_pick_active = False
        if self._origin_dialog is not None:
            self._origin_dialog.reject()
        self.analysis.stop_playback()
        for dialog in tuple(getattr(self, '_track_report_dialogs', ())):
            dialog.close()
        self.workspace_windows.restore_all()
        self.cancel_tool()
        if self.simulator:
            self.simulator.stop()
        self.receiver.stop()
        self.analysis.shutdown_unified()
        self.analysis.close_batch_results()
        if self.analysis.recipe_study and not self.analysis.recipe_study.is_closed:
            self.analysis.recipe_study.close()
        self.analysis.close_variant_comparison()
        self.analysis.close_reader()
        if self._recording_reader:
            self._recording_reader.close()
            self._recording_reader = None
        for widget in (self.console_map, self.sim_map, self.analysis.map):
            widget.shutdown()
        self.advanced_dialog.close()
        self.console_settings_dialog.close()


_product_window = None


def launch_product_gui():
    global _product_window
    import sys
    if sys.platform == "win32":
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("CoastalFusion.Desktop")
    application = QtWidgets.QApplication.instance()
    owns_application = application is None
    application = application or QtWidgets.QApplication(sys.argv)
    application.setStyle("Fusion")
    application.setApplicationName("Coastal Fusion")
    restore_language()
    _product_window = ProductWindow(causal_input=True)
    _product_window.show()
    return application.exec() if owns_application else 0
