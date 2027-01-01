"""Graphical, data-only scenario editing independent of tracker state."""

from __future__ import annotations

from copy import deepcopy
from functools import wraps
from html import escape
import math
import re
from pathlib import Path
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from .config import ScenarioConfig, SensorConfig, VesselConfig
from .geographic_formats import COORDINATE_FORMATS, display_coordinate_format, format_position, parse_position
from .i18n import register_translations, signals, tr
from .presentation_units import distance_from_meters, distance_to_meters, speed_from_mps, speed_to_mps
from .scenario_catalog import LibraryComboBox, ScenarioCatalog
from .numeric_controls import PrecisionDoubleSpinBox, StableScrollArea
from .edit_helpers import PresentationAliases, editable_positions, simplify_route, translate_editable
from .profiles import SensorProfile, discover_profiles, profile_directory
from .project_paths import preferred_directory, require_within
from .annotation_tools import AnnotationDraft
from .editor_controls import (FIXED_AIS_HELP, MMSI_HELP, populate_ais_equipment,
                              refresh_ais_equipment_tooltip, retranslate_ais_equipment, set_form_editable)
from .scenario_origin import scenario_geometry_diagnostic
from .scenario_history import ScenarioHistory
from .scenario_motion_preview import nominal_preview_supported, timed_movement_controls
from .timed_movement_dialog import TimedMovementDialog
from . import i18n


TRANSLATIONS = {
    "Scenario editor": "Editor de escenarios", "Scenario": "Escenario", "Sensors": "Sensores",
    "Vessels": "Embarcaciones", "Route": "Ruta", "Map and annotations": "Mapa y anotaciones",
    "Name": "Nombre", "Duration (s)": "Duración (s)", "Fusion period (s)": "Periodo de fusión (s)",
    "Random seed": "Semilla aleatoria", 
     
    "Radar": "Radar", "AIS receiver": "Receptor AIS", "EO/IR": "EO/IR",
    "Add radar": "Añadir radar", "Add AIS": "Añadir AIS", "Add EO/IR": "Añadir EO/IR",
    "Duplicate": "Duplicar", "Remove": "Eliminar", "Place on map": "Colocar en el mapa",
    "Available": "Disponible", "East (m)": "Este (m)", "North (m)": "Norte (m)",
    "Heading (° true)": "Rumbo (° norte verdadero)", "Range (m)": "Alcance (m)",
    "Field of view (°)": "Campo de visión (°)", "Period (s)": "Cadencia (s)",
    "First report (s)": "Primer informe (s)", "Bearing error σ (°)": "Error angular σ (°)",
    "Range error σ (m)": "Error de distancia σ (m)", "Position error σ (m)": "Error de posición σ (m)",
    "Source loss (0–1)": "Pérdida en fuente (0–1)", "Channel loss (0–1)": "Pérdida en canal (0–1)",
    "Send delay (s)": "Espera de envío (s)", "Delivery delay (s)": "Retardo de entrega (s)",
    "Delay jitter (s)": "Variación del retardo (s)", "Class accuracy (0–1)": "Acierto de clase (0–1)",
    "Reported confidence (0–1)": "Confianza comunicada (0–1)", "Node identifier": "Identificador del nodo",
    "Copy full identifier": "Copiar identificador completo", "Source blackout windows": "Periodos sin informes de la fuente",
    "Delay windows": "Periodos de retardo", "Start (s)": "Inicio (s)", "End (s)": "Fin (s)",
    "Delay (s)": "Retardo (s)", "Add window": "Añadir periodo", "Remove window": "Eliminar periodo",
    "Add vessel": "Añadir embarcación", "Simulated vessel": "Embarcación simulada",
    "Speed (m/s)": "Velocidad (m/s)", "Course (° true)": "Rumbo (° norte verdadero)",
    "Declared MMSI": "MMSI comunicado", "Classification": "Clasificación", "Small boat": "Embarcación pequeña",
    "Large ship": "Buque grande", "Vessel identifier": "Identificador de la embarcación",
    "Draw route on map": "Dibujar ruta en el mapa", "Add waypoint": "Añadir punto de paso",
    "Remove waypoint": "Eliminar punto de paso", "Move waypoint on map": "Mover punto en el mapa",
    "Loop route": "Repetir ruta", "Leg speed (m/s)": "Velocidad del tramo (m/s)",
    "Waypoints are simulated navigation commands, not filter observations.": "Los puntos de paso controlan la navegación simulada; no son observaciones del filtro.",
    "Map": "Mapa",
    "Annotation label": "Texto de anotación", "Point / label": "Punto / etiqueta", "Line": "Línea",
    "Polygon / zone": "Polígono / zona", "Finish shape": "Terminar figura", "Cancel drawing": "Cancelar dibujo",
    "Remove annotation": "Eliminar anotación", "New scenario": "Nuevo escenario", "Scenario copy": "Copia del escenario",
    "Open scenario": "Abrir escenario", "Save scenario as": "Guardar escenario como", "Scenario JSON (*.json)": "Escenario JSON (*.json)",
    "The destination already exists. Choose another path or explicitly allow replacement.": "El destino ya existe. Elige otra ruta o autoriza expresamente su sustitución.",
    "Scenario settings are valid.": "La configuración del escenario es válida.",
    "Review the scenario settings before running.": "Revisa la configuración del escenario antes de ejecutar.",
    "Select a sensor or vessel first.": "Selecciona primero un sensor o una embarcación.",
    "Click the map to place the selected object.": "Haz clic en el mapa para colocar el objeto seleccionado.",
    
    "Click the map to add points, then finish the shape.": "Haz clic en el mapa para añadir puntos y después termina la figura.",
    "A line needs at least two points; a polygon needs at least three.": "Una línea necesita al menos dos puntos; un polígono, al menos tres.",
    "No scenario has been saved yet.": "Todavía no se ha guardado ningún escenario.",
    "Copy": "Copiar", "copy": "copia", "Select": "Seleccionar", "Point": "Punto", "Polygon": "Polígono",
    "Selected sensor": "Sensor seleccionado", "Selected vessel": "Embarcación seleccionada",
    "Sensor errors describe simulated measurement uncertainty.": "Los errores describen la incertidumbre de las medidas simuladas.",
    "Heading is clockwise from true north; zero points north.": "El rumbo se mide en sentido horario desde el norte verdadero; cero apunta al norte.",
    "This controls simulated reality. It never edits a central track.": "Esto controla la realidad simulada. Nunca modifica una traza central.",
    "Unavailable sources do not generate reports.": "Las fuentes no disponibles no generan informes.",
    
    
    "Position": "Posición", "Apply position": "Aplicar posición", "Coordinate format": "Formato de coordenadas",
    "Invalid position": "Posición no válida", 
      
     
    
    
     
     
     "Cancel": "Cancelar",
    "East": "Este", "North": "Norte", "Range": "Alcance", "Range error σ": "Error de distancia σ",
    "Position error σ": "Error de posición σ", "Speed": "Velocidad", "Leg speed": "Velocidad del tramo",
    "{vessel}: {actual:.6g} {unit} exceeds the simulation limit of {limit:.6g} {unit}. Reduce its speed or review the scenario motion limits in advanced configuration.": "{vessel}: {actual:.6g} {unit} supera el límite de simulación de {limit:.6g} {unit}. Reduce su velocidad o revisa los límites de movimiento del escenario en la configuración avanzada.",
    "Maximum simulation speed: {limit:.6g} {unit}.": "Velocidad máxima de simulación: {limit:.6g} {unit}.",
    
    
    
    
}
TRANSLATIONS.update({
    "Circle": "Círculo", "Radius": "Radio",
    "Circle needs a centre and a positive radius.": "El círculo necesita un centro y un radio positivo.",
    "Fusion, tracking, evaluation and random seed are in Advanced settings.": "La fusión, el seguimiento, la evaluación y la semilla están en Configuración avanzada.",
    "Editing is locked while the simulation or calculation is active.": "La edición está bloqueada mientras la simulación o el cálculo están activos.",
    "Display name": "Nombre visible", "AIS equipment": "Equipo AIS", "Navigation status": "Estado de navegación",
    "Class": "Clase", "Class A": "Clase A", "Class B SO": "Clase B SO", "Class B CS": "Clase B CS",
    "Manufacturer": "Fabricante", "Model": "Modelo", "Type": "Tipo", "Parameter": "Parámetro",
    "Value": "Valor", "Meaning / source": "Significado / fuente", "Reason": "Motivo",
    "Profile location": "Ubicación del perfil", "Accessed": "Consultado", "Revision": "Revisión", "Source": "Fuente",
    "Documented specifications": "Especificaciones documentadas",
    "Documented parameters used by simulation": "Parámetros documentados utilizados por la simulación",
    "Declared status configures the simulation; it does not change physical motion. Class A messages 1/2/3 include it; Class B message 18 does not. This model sends SAPIENT position/MMSI products and does not transmit navigation status.": "El estado declarado configura la simulación; no cambia el movimiento físico. Los mensajes Clase A 1/2/3 lo incluyen; el mensaje Clase B 18 no. Este modelo envía productos SAPIENT de posición/MMSI y no transmite el estado de navegación.",
    "Alt+click away from symbols points the selected EO/IR sensor towards the clicked position. Orientation, field of view and range can also be edited here. Editing is locked while running or paused.": "Alt+clic fuera de los símbolos orienta el sensor EO/IR seleccionado hacia la posición pulsada. También puedes editar aquí la orientación, la apertura y el alcance. La edición queda bloqueada durante la ejecución y la pausa.",
    "Changes random measurement errors, losses and motion noise when configured. The same complete scenario, seed and controls repeat the realization. Fixed vessel/sensor positions do not move; a scenario without random components may look identical.": "Cambia los errores aleatorios de medida, las pérdidas y el ruido de movimiento cuando estén configurados. El mismo escenario completo, semilla y órdenes repiten la realización. Las posiciones fijas de embarcaciones y sensores no cambian; un escenario sin componentes aleatorios puede verse igual.",
    "Radar observations": "Observaciones radar", "AIS transmissions": "Transmisiones AIS", "EO/IR observations": "Observaciones EO/IR",
    "Fixed cadence": "Cadencia fija", "No AIS": "Sin AIS", "Under way": "En navegación", "At anchor": "Fondeado", "Moored": "Amarrado",
    "Route visibility": "Visibilidad de rutas", "All routes": "Todas las rutas", "Selected route": "Solo la ruta seleccionada", "Hide routes": "Ocultar rutas",
    "At the last waypoint": "Al llegar al último punto", "Stop": "Detenerse", "Continue straight": "Continuar recto", "Repeat route": "Repetir ruta",
    "Intermediate waypoints advance to the next point. The selected final action applies only after the last point.": "Los puntos intermedios avanzan al siguiente. La acción final seleccionada se aplica únicamente tras el último punto.",
    "Draw freehand route": "Dibujar ruta a mano alzada",
    "Simplification tolerance": "Tolerancia de simplificación", "Apply drawn route": "Aplicar ruta dibujada", "Cancel route preview": "Cancelar previsualización",
    "Drag with the left button to draw a route. Review the simplified preview before applying it.": "Arrastra con el botón izquierdo para dibujar una ruta. Revisa la previsualización simplificada antes de aplicarla.",
    "Route preview: {original} points simplified to {simplified}.": "Previsualización: {original} puntos simplificados a {simplified}.",
    "Remove selected objects": "Eliminar objetos seleccionados", "Remove {count} editable objects?": "¿Eliminar {count} objetos editables?",
    "Generate another seed": "Generar otra semilla",
    "Commercial sensor profile": "Perfil de sensor comercial", "Add from profile": "Añadir desde perfil",
    "Profiles folder…": "Carpeta de perfiles…", "Choose sensor profile folder": "Elegir carpeta de perfiles de sensores",
    "Open another profile…": "Abrir otro perfil…", "Profile JSON (*.json)": "Perfil JSON (*.json)",
    "Could not open profile {name}.": "No se pudo abrir el perfil {name}.",
    "Select a sensor profile. Open the list again to see changes in the folder.": "Selecciona un perfil de sensor. Vuelve a abrir la lista para ver los cambios de la carpeta.",
    "Verified equipment data": "Datos verificados del equipo", "Simulation assumptions": "Supuestos de simulación",
    "Model limitations": "Límites del modelo", "Technical sources": "Fuentes técnicas", "No profile selected": "Ningún perfil seleccionado",
    "A profile creates a new editable sensor. It never changes existing sensors.": "Un perfil crea un sensor nuevo editable. Nunca cambia los sensores existentes.",
    "This test MMSI is already used by another vessel. Choose a different value.": "Otra embarcación ya utiliza este MMSI de prueba. Elige otro valor.",
    "Not under command": "Sin gobierno", "Restricted manoeuvrability": "Maniobrabilidad restringida", "Constrained draught": "Restringido por calado", "Aground": "Varado", "Fishing": "Pescando", "Sailing": "A vela",
    "Maximum range (NM)": "Alcance máximo (NM)", "Minimum range (m)": "Alcance mínimo (m)", "Maximum rotation (rpm)": "Rotación máxima (rpm)",
    "Horizontal beam width (°)": "Ancho horizontal del haz (°)", "Vertical beam width (°)": "Ancho vertical del haz (°)",
    "Horizontal field of view (°)": "Campo de visión horizontal (°)", "Vertical field of view (°)": "Campo de visión vertical (°)", "Detector pixels": "Píxeles del detector", "Video refresh (Hz)": "Frecuencia de vídeo (Hz)", "Pan travel (°)": "Recorrido de giro (°)",
    "48 nautical miles converted to metres; maximum equipment range, not a detection guarantee.": "48 millas náuticas convertidas a metros; alcance máximo del equipo, sin garantía de detección.",
    "One processed report per revolution at the published maximum 60 rpm; the equipment does not specify this product cadence.": "Un informe procesado por vuelta a las 60 rpm máximas publicadas; el equipo no especifica esa cadencia de productos.",
    "Ideal full-azimuth rotating coverage; masks, clutter and physical propagation are not modelled.": "Cobertura giratoria ideal de todo el acimut; no se modelan máscaras, clutter ni propagación física.",
    "Configurable simulated angular uncertainty; beam width is not measurement standard deviation.": "Incertidumbre angular simulada configurable; el ancho de haz no es la desviación típica de la medida.",
    "Configurable simulated range uncertainty, not a manufacturer accuracy claim.": "Incertidumbre de distancia simulada configurable; no es una exactitud atribuida al fabricante.",
    "Minimum range and beam width are documented but not enforced by the current processed-observation model.": "Se documentan el alcance mínimo y el ancho de haz, pero el modelo actual de observaciones procesadas no los aplica.",
    "No echo, clutter, sea state, radar cross-section or equipment-native tracking model.": "No se modelan ecos, clutter, estado del mar, sección radar ni seguimiento propio del equipo.",
    "Unlisted channel, loss and delay fields retain editable generic simulator defaults.": "Los campos de canal, pérdidas y retardos no indicados conservan los valores genéricos editables del simulador.",
    "Horizontal optical field of view; pan travel is not simultaneous coverage.": "Campo de visión óptico horizontal; el recorrido de giro no equivale a cobertura simultánea.",
    "Configurable scenario limit, not a manufacturer range or detection guarantee.": "Límite configurable del escenario; no es un alcance del fabricante ni una garantía de detección.",
    "Synthetic direction/classification products every four seconds; 9 Hz video does not specify processed-product cadence.": "Productos sintéticos de dirección y clasificación cada cuatro segundos; el vídeo a 9 Hz no especifica su cadencia.",
    "Synthetic bearing uncertainty; neither pixel resolution nor field of view defines its standard deviation.": "Incertidumbre angular sintética; ni los píxeles ni el campo de visión definen su desviación típica.",
    "Synthetic classifier accuracy; no manufacturer classifier performance is claimed.": "Exactitud sintética del clasificador; no se atribuye este rendimiento al fabricante.",
    "Synthetic communicated classification confidence, not an equipment specification.": "Confianza comunicada sintética de clasificación; no es una especificación del equipo.",
    "No image generation, image detector or physical optical performance model.": "No se implementan generación de imágenes, detector de imagen ni rendimiento óptico físico.",
    "The simulated sensor is fixed at the chosen heading; automatic pan or tasking is not inferred.": "El sensor simulado mantiene el rumbo elegido; no se presupone giro automático ni asignación de tareas.",
    
    
    "Apply changes": "Aplicar cambios", "Discard changes": "Descartar cambios", 
    
    
    
    
    "Seed changed: {seed}. Object positions are unchanged.": "Semilla modificada: {seed}. No cambian las posiciones de los objetos.",
    
    "Waypoint route": "Ruta por puntos de paso", "Timed manoeuvres": "Maniobras temporizadas",
    "Waypoints and timed manoeuvres": "Ruta y maniobras temporizadas", "Free movement": "Movimiento libre",
    "Initial motion · {speed:.2f} {unit} · course {course}": "Movimiento inicial · {speed:.2f} {unit} · rumbo {course}",
    "Enters at {time:g} s": "Entra a los {time:g} s",
    "Change": "Cambio", "Course (°)": "Rumbo (°)",
    "Courses are measured clockwise from true north.": "Los rumbos se miden en sentido horario desde el norte verdadero.",
    "Set velocity": "Fijar velocidad y rumbo", "Set course": "Fijar rumbo", "Move to point": "Ir al punto",
    "Keep": "Mantener", "Auto": "Auto",
    "Keep the vessel speed at the instant of the manoeuvre.": "Mantiene la velocidad que tenga la embarcación al iniciarse la maniobra.",
    "Reduce speed to zero while keeping the course at that instant.":
        "Reduce la velocidad a cero y mantiene el rumbo que tenga en ese instante.",
    "Use the higher of the current speed and 5 m/s, subject to the speed limit.":
        "Usa la mayor entre la velocidad actual y 5 m/s, con el límite de velocidad del escenario.",
    "Target {position} · {arrival}": "Destino {position} · {arrival}",
    "Stop on arrival": "Detenerse al llegar", "Continue on arrival": "Continuar al llegar",
    "Scheduled after the end of the scenario.": "Programada después del final del escenario.",
    "Guided manoeuvres apply the scenario motion limits.": "Las maniobras guiadas aplican los límites de movimiento del escenario.",
    "Waypoints guide the vessel until a timed command takes control.":
        "Los puntos de paso guían la embarcación hasta que una orden temporizada toma el control.",
    "Nominal preview unavailable.": "Vista previa nominal no disponible.",
    "Use waypoints instead…": "Utilizar puntos de paso…",
    "This vessel uses timed manoeuvres. A waypoint route cannot preserve scheduled waits or exact times. Replace the timed programme with a new waypoint route? The programme is kept if you cancel.": "Esta embarcación utiliza maniobras temporizadas. Una ruta por puntos no conserva las esperas ni los tiempos programados. ¿Sustituir ese programa por una nueva ruta de puntos? Si cancelas, se conserva el programa.",
    "Replace the direct velocity changes with a waypoint route? The scenario’s guided commands will remain scheduled.":
        "¿Sustituir los cambios directos de velocidad y rumbo por una ruta de puntos? Las órdenes guiadas del escenario seguirán programadas.",
    "Replace timed programme": "Sustituir el programa temporizado",
    "Continue existing route": "Continuar la ruta existente", "Replace existing route": "Sustituir la ruta existente",
    "Confirm route": "Confirmar ruta", "Cancel route": "Cancelar ruta",
    "Click to add points; Enter or Confirm route applies them. Escape cancels the whole draft.": "Haz clic para añadir puntos; Enter o Confirmar ruta los aplica. Escape cancela todo el borrador.",
    "Confirm or cancel the route draft before running.": "Confirma o cancela el borrador de ruta antes de ejecutar.",
    "Route simplification": "Simplificación de ruta", "Advanced exact value": "Valor exacto avanzado",
    "{value:.3g} {unit} · {original} original points → {simplified} preview points": "{value:.3g} {unit} · {original} puntos originales → {simplified} puntos en la previsualización",
     
    
    "Refresh profiles": "Actualizar perfiles", "Bundled profile": "Perfil incluido", "Personal profile": "Perfil personal",
})
TRANSLATIONS.update({
    "Source loss (%)": "Pérdida en fuente (%)", "Channel loss (%)": "Pérdida en canal (%)",
    "Source loss prevents an observation from being generated. Channel loss removes a generated report before delivery. Each value is an independent probability per eligible product.": "La pérdida en fuente impide generar una observación. La pérdida en canal elimina un informe generado antes de entregarlo. Cada valor es una probabilidad independiente por producto elegible.",
    "The communicated class is the simulated classifier output. Class accuracy controls how often it is correct; reported confidence is a separate declared score, not a calibrated probability. The Console keeps the latest associated classification and its declared score; it does not turn that score into certainty.": "La clase comunicada es la salida del clasificador simulado. La precisión de clase controla con qué frecuencia acierta; la confianza comunicada es una puntuación declarada independiente, no una probabilidad calibrada. La Consola conserva la última clasificación asociada y su puntuación declarada; no la convierte en certeza.",
    "Draw route": "Dibujar ruta", "Successive points": "Puntos sucesivos", "Freehand stroke": "Trazo a mano alzada",
    "Waypoint route draft": "Borrador de ruta por puntos de paso",
    "The timed programme is retained until you confirm the route.": "El programa temporizado se conserva hasta que confirmes la ruta.",
    "Restore timed programme": "Volver al programa temporizado",
    "Replace the current waypoint route with the retained timed programme?": "¿Sustituir la ruta actual por el programa temporizado conservado?",
    
    
    
    "Preview could not be shown: {error}": "No se puede mostrar la previsualización: {error}",
    "Pending position in {format} ({unit}); correct it before transforming. Its text has been retained.": "Posición pendiente en {format} ({unit}); corrígela antes de transformarla. Se conserva el texto introducido.",
    "Left click adds points; move over the map to preview. Short right click or Enter finishes a line or polygon. Escape cancels; a circle uses centre and radius clicks.": "El clic izquierdo añade puntos y el movimiento sobre el mapa previsualiza. Un clic derecho breve o Enter termina una línea o un polígono. Escape cancela; el círculo utiliza un clic para el centro y otro para el radio.",
})
register_translations(TRANSLATIONS)
register_translations({
    "Initial speed. A route or manoeuvre at time zero takes precedence.": "Velocidad inicial. Una ruta o maniobra en el instante cero tiene prioridad.",
    "Set the initial speed and course without moving the vessel.": "Define la velocidad y el rumbo iniciales sin mover la embarcación.",
    "Sector centre, in degrees clockwise from true North 0°.": "Centro del sector, en grados desde el norte verdadero (0°), en sentido horario.",
    "Probability (%) that the source misses an eligible observation.": "Probabilidad (%) de que la fuente no genere una observación posible.",
    "Probability (%) that a generated report is lost before reception.": "Probabilidad (%) de que un informe generado se pierda antes de la recepción.",
    "Probability (0–1) that the simulated classifier reports the correct class.": "Probabilidad (0–1) de que el clasificador simulado comunique la clase correcta.",
    "Score (0–1) supplied with the EO/IR class. It is separate from class accuracy.": "Puntuación (0–1) que acompaña a la clase EO/IR. Es independiente del porcentaje de aciertos.",
    "Standard deviation of the simulated bearing error, in degrees.": "Desviación típica del error simulado de acimut, en grados.",
    "Standard deviation of the simulated range error in the displayed distance unit.": "Desviación típica del error simulado de distancia, en la unidad indicada.",
    "Standard deviation of the simulated position error in the displayed distance unit.": "Desviación típica del error simulado de posición, en la unidad indicada.",
    "Edit velocity vector": "Editar vector de velocidad",
    "Add a sensor or vessel to prepare the scenario.": "Añade un sensor o una embarcación para preparar el escenario.",
    "Local reference is set automatically when the first object is created.": "La referencia local se establece automáticamente al crear el primer objeto.",
    "Local reference · WGS84 {latitude:.7f}°, {longitude:.7f}°": "Referencia local · WGS84 {latitude:.7f}°, {longitude:.7f}°",
    "Initial simulated speed; no vessel-class limit is imposed. A programmed route or time-zero manoeuvre takes precedence.": "Velocidad inicial simulada; no se impone un límite por clase de embarcación. Una ruta programada o una maniobra en el instante cero tiene prioridad.",
    "Draw a replacement initial velocity. Position, identity and route are preserved; a programmed route takes precedence at simulation start.": "Dibuja una nueva velocidad inicial. Se conservan la posición, la identidad y la ruta; una ruta programada tiene prioridad al comenzar la simulación.",
    "Initial vector updated. The programmed route or time-zero manoeuvre takes precedence when the simulation starts.": "Vector inicial actualizado. La ruta programada o la maniobra en el instante cero tiene prioridad al comenzar la simulación.",
})
register_translations({
    "Experimental AIS timing": "Cadencia AIS experimental",
    "Use receiver timing": "Usar cadencia del receptor",
    "Advanced vessel settings": "Ajustes avanzados",
    "Free-motion noise (m²/s³)": "Ruido del movimiento libre (m²/s³)",
    "Experimental interval (s)": "Cadencia experimental (s)",
    "Only applies to vessels using receiver timing. Class A and B follow their own AIS schedules.":
        "Solo afecta a las embarcaciones que usan la cadencia del receptor. Las clases A y B siguen sus propias cadencias AIS.",
    "Insert after the selected point, or append if none is selected.":
        "Inserta después del punto seleccionado o al final si no hay selección.",
    "Route speed": "Velocidad de ruta", "Apply speed": "Aplicar velocidad",
    "Apply speed to entire route": "Aplicar velocidad a toda la ruta",
    "Apply speed to selected legs": "Aplicar velocidad a los tramos seleccionados",
    "Clear route": "Vaciar ruta",
    "Speed for new legs. If the vessel is stopped, choose a positive navigation speed before confirming the route.": "Velocidad de los tramos nuevos. Si la embarcación está parada, elige una velocidad de navegación positiva antes de confirmar la ruta.",
    "Choose a positive route speed before adding or confirming legs. The vessel's initial speed is unchanged.": "Elige una velocidad de ruta positiva antes de añadir o confirmar tramos. La velocidad inicial de la embarcación no cambia.",
    "The route speed exceeds the scenario maximum speed.": "La velocidad de ruta supera la velocidad máxima del escenario.",
    "Select at least one route leg.": "Selecciona al menos un tramo de la ruta.",
    "Remove all waypoints of the selected vessel? Its vessel settings and timed manoeuvres are kept.": "¿Vaciar todos los puntos de paso de la embarcación seleccionada? Se conservan los datos de la embarcación y sus maniobras temporizadas.",
    "Routes": "Rutas", "Annotations": "Anotaciones", "Profile details": "Ficha del perfil",
    "Measurement and communication conditions": "Condiciones de medida y comunicación",
    "Select a position": "Selecciona una posición", "Select its points": "Selecciona sus puntos",
    "Select the vertices": "Selecciona los vértices", "Select centre and radius": "Selecciona centro y radio",
    "Left click adds points; right click or Enter confirms. Escape cancels.": "Clic izquierdo para añadir; clic derecho o Enter para confirmar. Escape cancela.",
    "For a circle, click its centre, move to set the radius, then right click or press Enter.": "Para un círculo, selecciona el centro, mueve el ratón para fijar el radio y confirma con clic derecho o Enter.",
    "Stop the simulation to edit its initial configuration.": "Detén la simulación para editar su configuración inicial.",
    "Confirm or cancel the route first.": "Confirma o cancela primero la ruta.",
    "Add or enable a sensor to start.": "Añade o activa un sensor para iniciar.",
    "Read only · simulation active": "Solo lectura · simulación activa",
    "Angular coverage centred on the sensor heading. Geometry does not guarantee a detection.": "Cobertura angular centrada en la orientación del sensor. La geometría no garantiza una detección.",
    "Maximum geometric observation distance from the sensor.": "Distancia geométrica máxima de observación desde el sensor.",
    "Repeats the same random realization with the same complete scenario. It does not move configured objects.": "Repite la misma realización aleatoria con el mismo escenario completo. No mueve los objetos configurados.",
    "Display name of this simulated source.": "Nombre visible de esta fuente simulada.",
    "Nominal interval between observations, in simulated seconds.": "Intervalo nominal entre observaciones, en segundos simulados.",
    "Simulated time of the first scheduled observation.": "Instante simulado de la primera observación programada.",
    "Wait between observation and transmission, in simulated seconds.": "Espera entre la observación y el envío, en segundos simulados.",
    "Configured travel time from transmission to complete reception, in simulated seconds.": "Tiempo configurado desde el envío hasta la recepción completa, en segundos simulados.",
    "Uniform variation ± this value around delivery delay, clipped at zero seconds.": "Variación uniforme de ± este valor sobre el retardo de entrega, con un mínimo de cero segundos.",
    "Random acceleration in simulated free motion. Routes, guided motion and the tracking model use separate rules.":
        "Aceleración aleatoria del movimiento libre simulado. Las rutas, el movimiento guiado y el modelo de seguimiento tienen reglas propias.",
    "ENU origin: WGS84 {latitude:.7f}°, {longitude:.7f}°, height {height:g} m. Values in {unit}.": "Origen ENU: WGS84 {latitude:.7f}°, {longitude:.7f}°, altura {height:g} m. Valores en {unit}.",
})


register_translations({
    "Select origin…": "Seleccionar origen…",
    "Select a WGS84 origin before creating objects.": "Selecciona un origen WGS84 antes de crear objetos.",
    "Scenario origin · WGS84 {latitude:.7f}°, {longitude:.7f}° · ENU (0, 0)":
        "Origen del escenario · WGS84 {latitude:.7f}°, {longitude:.7f}° · ENU (0, 0)",
    "The origin can only be selected for an empty new scenario.":
        "El origen solo se puede seleccionar para un escenario nuevo vacío.",
    "Local geometry · plane {planar:.3f} m / WGS84 surface {surface:.3f} m · difference {difference}":
        "Geometría local · plano {planar:.3f} m / superficie WGS84 {surface:.3f} m · diferencia {difference}",
    "Smallest enabled kinematic sensor σ: {sigma:g} m.":
        "Menor σ de sensor cinemático habilitado: {sigma:g} m.",
    "No enabled kinematic sensor uncertainty is available for comparison.":
        "No hay incertidumbre de sensor cinemático habilitado para comparar.",
    "The distance discrepancy reaches the configured sensor uncertainty. Review the local origin or geographic extent.":
        "La discrepancia de distancia alcanza la incertidumbre del sensor configurado. Revisa el origen local o la extensión geográfica.",
    "Prepared positions and waypoints only; this advisory comparison does not correct observations or guarantee future routes.":
        "Solo posiciones y puntos de ruta preparados; esta comparación orientativa no corrige observaciones ni garantiza rutas futuras.",
    "Orientation (° true)": "Orientación (° norte verdadero)",
    "Aperture (°)": "Apertura (°)",
    "Omnidirectional coverage · 360°": "Cobertura omnidireccional · 360°",
    "Covered sector: {start:.1f}° → {end:.1f}° clockwise":
        "Sector cubierto: {start:.1f}° → {end:.1f}° en sentido horario",
    "Orientation is clockwise: North 0°, East 90°, South 180°, West 270°. The aperture is centred on this direction; 360° covers all directions.":
        "La orientación es horaria: norte 0°, este 90°, sur 180°, oeste 270°. La apertura se centra en esa dirección; 360° cubre todas las direcciones.",
    "Simulated geometric detection coverage, not remote control of radar transmission.":
        "Cobertura geométrica simulada de detección, no control remoto de transmisión radar.",
    "Copy objects": "Copiar objetos",
    "Paste objects": "Pegar objetos",
})


def _next_copy_name(name, existing):
    """Name only a new copy, without renaming existing or manually edited objects."""
    base = name.strip()
    while match := re.fullmatch(r"(.+?)\s+(?:copy|copia)(?:\s+[1-9]\d*)?", base, re.IGNORECASE):
        base = match[1].rstrip()
    occupied = {value.casefold() for value in existing}
    stem = f"{base} {tr('copy')}".strip()
    candidate, number = stem, 1
    while candidate.casefold() in occupied:
        number += 1
        candidate = f"{stem} {number}"
    return candidate


_ORIGIN_ACTIONS = frozenset({
    "add_sensor", "add_sensor_profile", "duplicate_sensor", "add_vessel", "duplicate_vessel",
    "duplicate_scenario", "request_placement", "handle_map_click", "handle_map_drag",
    "apply_group_translation", "add_waypoint", "begin_route_drawing",
    "request_route_drawing", "request_freehand_route", "request_annotation", "apply_position",
    "paste_editable_selection",
})


def _editing_only(method):
    """Keep direct slots and map callbacks subject to the same editing policy."""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        if not self._editing_enabled or not self.isEnabled():
            if not self._loading:
                self._restore_locked_view()
            return None
        if method.__name__ in _ORIGIN_ACTIONS and not self.ensure_local_reference():
            return None
        if method.__name__ in {"new_scenario", "open_scenario", "duplicate_scenario", "confirm_origin"}:
            return method(self, *args, **kwargs)
        with self._history.transaction(tr("Edit scenario")):
            return method(self, *args, **kwargs)
    return guarded


def _double(minimum=-1_000_000.0, maximum=1_000_000.0, decimals=3):
    box = PrecisionDoubleSpinBox(display_decimals=min(decimals, 3))
    box.setRange(minimum, maximum)
    box.setKeyboardTracking(False)
    return box


class ProbabilityControl(QtWidgets.QWidget):
    """A continuous probability API with a percentage spin box and coarse slider."""

    valueChanged = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._probability = 0.0
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.spin = PrecisionDoubleSpinBox(display_decimals=2)
        self.spin.setRange(0, 100)
        self.spin.setSuffix(" %")
        self.spin.setKeyboardTracking(False)
        row.addWidget(self.slider, 1)
        row.addWidget(self.spin)
        self.slider.valueChanged.connect(lambda value: self._changed(value / 1000))
        self.spin.valueChanged.connect(lambda value: self._changed(value / 100))

    def _changed(self, probability):
        self.setValue(probability)
        self.valueChanged.emit(self._probability)

    def value(self):
        return self._probability

    def setValue(self, probability):
        value = float(probability)
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("Probability must be between zero and one.")
        self._probability = value
        with QtCore.QSignalBlocker(self.slider), QtCore.QSignalBlocker(self.spin):
            self.slider.setValue(round(value * 1000))
            self.spin.setValue(value * 100)


class ScenarioEditor(QtWidgets.QWidget):
    """Edit source/vessel configuration, never the estimated tracking state."""

    config_changed = QtCore.Signal(object)
    origin_selection_requested = QtCore.Signal()
    map_mode_requested = QtCore.Signal(str)
    selection_requested = QtCore.Signal(str, str)
    status_message = QtCore.Signal(str)
    run_requested = QtCore.Signal(object)
    annotation_preview_changed = QtCore.Signal(str, object, object, object)
    annotation_preview_cleared = QtCore.Signal()
    route_visibility_changed = QtCore.Signal(str, str)
    route_preview_changed = QtCore.Signal(object)
    route_preview_cleared = QtCore.Signal()
    route_drawing_preview_changed = QtCore.Signal(object, object)
    editable_selection_changed = QtCore.Signal(list)
    vector_edit_requested = QtCore.Signal(str)
    history_changed = QtCore.Signal()
    history_navigation_requested = QtCore.Signal()
    clipboard_changed = QtCore.Signal()
    PAGE_KEYS = ("Scenario", "Vessels", "Sensors", "Routes", "Annotations")

    def __init__(self, parent=None, *, create_vessel=None):
        super().__init__(parent)
        self.setObjectName("scenarioEditor")
        self._create_vessel = create_vessel or self.add_vessel
        self._loading = False
        self._editing_enabled = True
        self._origin_confirmed = True
        self._origin_provider = None
        self._origin_controls = []
        self._text_bindings = []
        self._pages = {}
        self._position_groups = {}
        self._config = ScenarioConfig()
        self.catalog = ScenarioCatalog()
        self._presentation = {"distance_unit": "NM", "speed_unit": "kt", "coordinate_format": "WGS84"}
        self.current_path: Path | None = None
        self._pending_action = None
        self._annotation_draft = AnnotationDraft()
        self._input_errors = set()
        self.validation_error = ""
        self._display_aliases = False
        self._aliases = PresentationAliases()
        self._editable_selection = []
        self._object_clipboard = []
        self._route_preview = None
        self._route_draft = None
        self._saved_timed_programmes = {}
        self._history = ScenarioHistory(self)
        self.undo_stack = self._history.stack
        self.undo_stack.indexChanged.connect(self._history_stack_changed)
        self.undo_stack.cleanChanged.connect(self._history_stack_changed)
        self._route_slider_max_m = 100.0
        stored_directory = i18n.settings().value("sensorProfileDirectory", "")
        profiles = profile_directory()
        self._profile_directory = preferred_directory(stored_directory, profiles, profiles)
        self._profiles = {}
        self._external_profile = None
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName("scenarioEditorTabs")
        layout.addWidget(self.tabs)
        self._build_scenario_tab()
        self._build_vessel_tab()
        self._build_sensor_tab()
        self._build_route_tab()
        self._build_annotation_tab()
        self.tabs.currentChanged.connect(self._editor_page_changed)
        self.status_label = QtWidgets.QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.set_configuration(self._config)
        self.set_presentation(self._presentation)
        signals.language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()

    def _label(self, key):
        label = QtWidgets.QLabel(tr(key))
        label.setWordWrap(True)
        self._text_bindings.append((label, key))
        return label

    def _button(self, key, slot):
        button = QtWidgets.QPushButton(tr(key))
        button.clicked.connect(slot)
        self._text_bindings.append((button, key))
        if key in {"Add radar", "Add AIS", "Add EO/IR", "Add from profile", "Add vessel",
                   "Place on map", "Point / label", "Line", "Polygon / zone", "Circle"}:
            self._origin_controls.append(button)
        return button

    def _page(self, key):
        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        scroll = StableScrollArea()
        scroll.setWidget(content)
        self._pages[key] = scroll
        self.tabs.addTab(scroll, tr(key))
        return layout

    def page_index(self, key):
        return self.tabs.indexOf(self._pages[key])

    def show_page(self, key):
        """Change tools only through an explicit editor navigation action."""
        self.tabs.setCurrentWidget(self._pages[key])

    def _details(self, layout, key):
        """One reusable disclosure for optional data, without duplicated state."""
        button = QtWidgets.QToolButton()
        button.setText(tr(key))
        button.setCheckable(True)
        button.setProperty("navigation", True)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setArrowType(QtCore.Qt.ArrowType.RightArrow)
        body = QtWidgets.QWidget()
        body.hide()
        body_layout = QtWidgets.QVBoxLayout(body)
        body_layout.setContentsMargins(8, 0, 0, 0)
        button.toggled.connect(body.setVisible)
        button.toggled.connect(lambda expanded: button.setArrowType(
            QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow))
        layout.addWidget(button)
        layout.addWidget(body)
        self._text_bindings.append((button, key))
        return body_layout, body

    def _editor_page_changed(self, index):
        action = self._pending_action[0] if self._pending_action else None
        if index != self.page_index("Routes") and (action in {"route_draw", "freehand_route"} or self._route_preview is not None):
            self.cancel_drawing()
        elif index != self.page_index("Annotations") and self._annotation_draft.active:
            self.cancel_drawing()

    def _row(self, form, key, widget):
        label = self._label(key)
        form.addRow(label, widget)
        return widget

    def _build_scenario_tab(self):
        layout = self._page("Scenario")
        form = QtWidgets.QFormLayout()
        self.scenario_name = self._row(form, "Name", QtWidgets.QLineEdit())
        self.duration = self._row(form, "Duration (s)", _double(0.001, 86400))
        self.seed = self._row(form, "Random seed", _double(0, 2**32 - 1, 0))
        seed_locale = QtCore.QLocale(self.seed.locale())
        seed_locale.setNumberOptions(seed_locale.numberOptions() | QtCore.QLocale.NumberOption.OmitGroupSeparator)
        self.seed.setLocale(seed_locale)
        layout.addLayout(form)
        self.generate_seed_button = self._button("Generate another seed", self.generate_seed)
        layout.addWidget(self.generate_seed_button)
        self.seed_status = QtWidgets.QLabel()
        self.seed_status.setProperty("dynamic_text", True)
        self.seed_status.setWordWrap(True)
        layout.addWidget(self.seed_status)
        self.origin_status = QtWidgets.QLabel()
        self.origin_status.setObjectName("scenarioOriginStatus")
        self.origin_status.setWordWrap(True)
        layout.addWidget(self.origin_status)
        self.origin_button = self._button("Select origin…", lambda checked=False: self.origin_selection_requested.emit())
        layout.addWidget(self.origin_button)
        self.geometry_status = QtWidgets.QLabel()
        self.geometry_status.setObjectName("scenarioGeometryDiagnostic")
        self.geometry_status.setWordWrap(True)
        layout.addWidget(self.geometry_status)
        layout.addStretch()
        self.scenario_name.editingFinished.connect(self._scenario_changed)
        for widget in (self.duration, self.seed):
            widget.valueChanged.connect(self._scenario_changed)

    def _build_sensor_tab(self):
        layout = self._page("Sensors")
        additions = QtWidgets.QHBoxLayout()
        for kind, label in (("radar", "Add radar"), ("ais", "Add AIS"), ("eoir", "Add EO/IR")):
            additions.addWidget(self._button(label, lambda checked=False, value=kind: self.add_sensor(value)))
        layout.addLayout(additions)
        profile_tools = QtWidgets.QHBoxLayout()
        self.sensor_profile = LibraryComboBox()
        self.sensor_profile.opening.connect(self.reload_sensor_profiles)
        self.sensor_profile.setProperty("navigation", True)
        self.sensor_profile.currentIndexChanged.connect(self._profile_selected)
        profile_tools.addWidget(self.sensor_profile, 1)
        profile_tools.addWidget(self._button("Add from profile", self.add_sensor_profile))
        layout.addWidget(self._label("Commercial sensor profile"))
        layout.addLayout(profile_tools)
        profile_details, _ = self._details(layout, "Profile details")
        self.sensor_profile_info = QtWidgets.QTextBrowser()
        self.sensor_profile_info.setReadOnly(True)
        self.sensor_profile_info.setOpenExternalLinks(True)
        self.sensor_profile_info.setMinimumHeight(180)
        self.sensor_profile_info.setMaximumHeight(300)
        profile_details.addWidget(self.sensor_profile_info)
        profile_tools = QtWidgets.QHBoxLayout()
        profile_tools.addWidget(self._button("Open another profile…", self.open_external_profile))
        profile_details.addLayout(profile_tools)
        self.reload_sensor_profiles()
        self.sensor_list = QtWidgets.QListWidget()
        self.sensor_list.setMaximumHeight(125)
        self.sensor_list.setObjectName("editorSensorList")
        self.sensor_list.currentRowChanged.connect(self._load_sensor)
        self.sensor_list.itemClicked.connect(self._sensor_item_clicked)
        layout.addWidget(self.sensor_list)
        tools = QtWidgets.QHBoxLayout()
        tools.addWidget(self._button("Duplicate", self.duplicate_sensor))
        tools.addWidget(self._button("Remove", self.remove_sensor))
        tools.addWidget(self._button("Place on map", lambda: self.request_placement("sensor")))
        layout.addLayout(tools)
        self.sensor_form = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.sensor_form)
        layout.addWidget(self.sensor_form)
        self.sensor_position = self._position_entry(layout, "sensor")
        self.sensor_sector_info = QtWidgets.QLabel()
        self.sensor_sector_info.setWordWrap(True)
        layout.addWidget(self.sensor_sector_info)
        details, self.sensor_details = self._details(layout, "Measurement and communication conditions")
        detail_form = QtWidgets.QFormLayout()
        details.addLayout(detail_form)
        self.sensor_fields = {}
        self._sensor_labels = {}
        ordinary = {"name", "enabled", "heading_deg", "max_range_m", "fov_deg", "period"}
        field_specs = (
            ("name", "Name", "text", None), ("enabled", "Available", "bool", None),
            ("heading_deg", "Orientation (° true)", "number", (0, 359.999)),
            ("max_range_m", "Range (m)", "number", (0.001, 1e6)),
            ("fov_deg", "Aperture (°)", "number", (0.001, 360)),
            ("period", "Period (s)", "number", (0.001, 86400)),
            ("offset", "First report (s)", "number", (0, 86400)),
            ("bearing_std_deg", "Bearing error σ (°)", "number", (0.000001, 180)),
            ("range_std_m", "Range error σ (m)", "number", (0.000001, 100000)),
            ("position_std_m", "Position error σ (m)", "number", (0.000001, 100000)),
            ("loss_probability", "Source loss (%)", "probability", (0, 1)),
            ("channel_loss_probability", "Channel loss (%)", "probability", (0, 1)),
            ("send_delay", "Send delay (s)", "number", (0, 86400)),
            ("delay", "Delivery delay (s)", "number", (0, 86400)),
            ("delay_jitter", "Delay jitter (s)", "number", (0, 86400)),
            ("classification_accuracy", "Class accuracy (0–1)", "number", (0, 1)),
            ("classification_confidence", "Reported confidence (0–1)", "number", (0, 1)),
        )
        for key, label, kind, limits in field_specs:
            if kind == "text":
                widget = QtWidgets.QLineEdit()
                widget.editingFinished.connect(self._sensor_changed)
            elif kind == "bool":
                widget = QtWidgets.QCheckBox()
                widget.toggled.connect(self._sensor_changed)
            elif kind == "probability":
                widget = ProbabilityControl()
                widget.valueChanged.connect(self._sensor_changed)
            else:
                widget = _double(*limits, decimals=6 if "std" in key else 3)
                widget.valueChanged.connect(self._sensor_changed)
            widget.setObjectName(f"editorSensor_{key}")
            target_form = form if key in ordinary else detail_form
            self.sensor_fields[key] = self._row(target_form, label, widget)
            self._sensor_labels[key] = target_form.labelForField(widget)
        self.sensor_id = QtWidgets.QLineEdit()
        self.sensor_id.setReadOnly(True)
        self._row(detail_form, "Node identifier", self.sensor_id)
        detail_form.addRow(self._button("Copy full identifier", lambda: QtWidgets.QApplication.clipboard().setText(self.sensor_id.text())))
        self.blackout_table = self._window_table(details, "Source blackout windows", ["Start (s)", "End (s)"], "blackout")
        self.delay_table = self._window_table(details, "Delay windows", ["Start (s)", "End (s)", "Delay (s)"], "delay")
        layout.addStretch()

    def _window_table(self, layout, title, headers, kind):
        layout.addWidget(self._label(title))
        table = QtWidgets.QTableWidget(0, len(headers))
        table.setProperty("translationHeaders", headers)
        table.setHorizontalHeaderLabels([tr(item) for item in headers])
        table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        table.setMaximumHeight(130)
        table.itemChanged.connect(self._sensor_windows_changed)
        layout.addWidget(table)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(self._button("Add window", lambda: self.add_sensor_window(kind)))
        buttons.addWidget(self._button("Remove window", lambda: self.remove_sensor_window(kind)))
        layout.addLayout(buttons)
        return table

    def _build_vessel_tab(self):
        layout = self._page("Vessels")
        tools = QtWidgets.QHBoxLayout()
        self.add_vessel_button = self._button("Add vessel", self._create_vessel)
        tools.addWidget(self.add_vessel_button)
        tools.addWidget(self._button("Duplicate", self.duplicate_vessel))
        tools.addWidget(self._button("Remove", self.remove_vessel))
        layout.addLayout(tools)
        self.vessel_list = QtWidgets.QListWidget()
        self.vessel_list.setMaximumHeight(130)
        self.vessel_list.setObjectName("editorVesselList")
        self.vessel_list.currentRowChanged.connect(self._load_vessel)
        layout.addWidget(self.vessel_list)
        layout.addWidget(self._button("Place on map", lambda: self.request_placement("vessel")))
        self.vessel_form = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(self.vessel_form)
        detail_form = QtWidgets.QFormLayout()
        self.vessel_id = self._row(form, "Vessel identifier", QtWidgets.QLineEdit())
        self.vessel_id.setReadOnly(True)
        self.vessel_name = self._row(form, "Display name", QtWidgets.QLineEdit())
        self.vessel_speed = PrecisionDoubleSpinBox()
        self.vessel_speed.set_nonnegative_finite_range()
        self._row(form, "Speed (m/s)", self.vessel_speed)
        self.vector_edit_button = self._button("Edit velocity vector", self.request_vector_edit)
        form.addRow(self.vector_edit_button)
        self.vessel_course = self._row(form, "Course (° true)", _double(0, 359.999))
        self.vessel_mmsi = self._row(form, "Declared MMSI", QtWidgets.QLineEdit())
        self.vessel_mmsi.setMaxLength(9)
        self.vessel_class = self._row(form, "Class", QtWidgets.QComboBox())
        self.vessel_class.addItem(tr("Small boat"), "Small boat")
        self.vessel_class.addItem(tr("Large ship"), "Large ship")
        self.vessel_noise = self._row(detail_form, "Free-motion noise (m²/s³)", PrecisionDoubleSpinBox(display_decimals=6))
        self.vessel_noise.set_nonnegative_finite_range()
        self.vessel_availability = {}
        for kind, title in (("radar", "Radar observations"), ("ais", "AIS transmissions"), ("eoir", "EO/IR observations")):
            box = self._row(detail_form, title, QtWidgets.QCheckBox())
            box.toggled.connect(self._vessel_changed)
            self.vessel_availability[kind] = box
        self.vessel_ais_class = self._row(form, "AIS equipment", QtWidgets.QComboBox())
        populate_ais_equipment(self.vessel_ais_class)
        self.vessel_fixed_cadence = self._row(detail_form, "Use receiver timing", QtWidgets.QCheckBox())
        self.vessel_fixed_cadence.toggled.connect(self._fixed_cadence_changed)
        self.vessel_navigation = self._row(form, "Navigation status", QtWidgets.QComboBox())
        for value in ("under_way", "at_anchor", "moored", "not_under_command", "restricted_manoeuvrability", "constrained_draught", "aground", "fishing", "sailing"):
            self.vessel_navigation.addItem(tr(value.replace("_", " ").capitalize()), value)
        self.vessel_ais_class.currentIndexChanged.connect(self._vessel_changed)
        self.vessel_navigation.currentIndexChanged.connect(self._vessel_changed)
        for widget in (self.vessel_speed, self.vessel_course, self.vessel_noise):
            widget.valueChanged.connect(self._vessel_changed)
        self.vessel_mmsi.editingFinished.connect(self._vessel_changed)
        self.vessel_name.editingFinished.connect(self._vessel_changed)
        self.vessel_class.currentIndexChanged.connect(self._vessel_changed)
        layout.addWidget(self.vessel_form)
        self.vessel_position = self._position_entry(layout, "vessel")
        detail_layout, self.vessel_details = self._details(layout, "Advanced vessel settings")
        detail_layout.addLayout(detail_form)
        self._vessel_labels = {widget: source.labelForField(widget) for source in (form, detail_form)
                               for widget in (self.vessel_speed,)
                               if source.labelForField(widget) is not None}
        layout.addStretch()

    def _build_route_tab(self):
        layout = self._page("Routes")
        self.route_vessel = QtWidgets.QComboBox()
        self.route_vessel.setProperty("navigation", True)
        self.route_vessel.currentIndexChanged.connect(self._route_vessel_selected)
        layout.addWidget(self.route_vessel)
        self.route_visibility = QtWidgets.QComboBox()
        self.route_visibility.setProperty("navigation", True)
        for key, value in (("All routes", "all"), ("Selected route", "selected"), ("Hide routes", "none")):
            self.route_visibility.addItem(tr(key), value)
        self.route_visibility.setCurrentIndex(1)
        self.route_visibility.currentIndexChanged.connect(self._route_visibility_changed)
        layout.addWidget(self._label("Route visibility"))
        layout.addWidget(self.route_visibility)
        self.route_mode_info = QtWidgets.QLabel()
        self.route_mode_info.setProperty("dynamic_text", True)
        self.route_mode_info.setWordWrap(True)
        self.route_initial_info = QtWidgets.QLabel()
        self.route_initial_info.setProperty("dynamic_text", True)
        self.route_initial_info.setWordWrap(True)
        self.route_programme_info = QtWidgets.QLabel()
        self.route_programme_info.setProperty("dynamic_text", True)
        self.route_programme_info.setWordWrap(True)
        layout.addWidget(self.route_mode_info)
        layout.addWidget(self.route_initial_info)
        layout.addWidget(self.route_programme_info)
        self.manoeuvre_table = QtWidgets.QTableWidget(0, 4)
        self.manoeuvre_table.setObjectName("editorManoeuvreTable")
        self.manoeuvre_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.manoeuvre_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.manoeuvre_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.manoeuvre_table.setMaximumHeight(190)
        self.manoeuvre_table.verticalHeader().hide()
        self.manoeuvre_table.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.manoeuvre_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.manoeuvre_table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.manoeuvre_table)
        actions = QtWidgets.QGridLayout()
        self.manoeuvre_add = self._button("Add manoeuvre…", self.add_manoeuvre)
        self.manoeuvre_edit = self._button("Edit manoeuvre…", self.edit_manoeuvre)
        self.manoeuvre_remove = self._button("Remove manoeuvre", self.remove_manoeuvre)
        actions.addWidget(self.manoeuvre_add, 0, 0, 1, 2)
        actions.addWidget(self.manoeuvre_edit, 1, 0)
        actions.addWidget(self.manoeuvre_remove, 1, 1)
        layout.addLayout(actions)
        self._manoeuvre_table_vessel = None
        self.manoeuvre_table.currentCellChanged.connect(self._update_manoeuvre_actions)
        self.manoeuvre_table.cellDoubleClicked.connect(lambda *_: self.edit_manoeuvre())
        self.route_convert_button = self._button("Use waypoints instead…", lambda: self.begin_route_drawing(operation="replace"))
        layout.addWidget(self.route_convert_button)
        self.route_restore_programme = self._button("Restore timed programme", self.restore_timed_programme)
        layout.addWidget(self.route_restore_programme)
        self.route_restore_programme.hide()
        self.route_table = QtWidgets.QTableWidget(0, 4)
        self.route_table.setObjectName("editorRouteTable")
        self.route_table.setProperty("translationHeaders", ["Point", "East (m)", "North (m)", "Leg speed (m/s)"])
        self.route_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.route_table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.route_table.verticalHeader().hide()
        self.route_table.itemChanged.connect(self._route_changed)
        self.route_table.currentCellChanged.connect(self._route_selection_changed)
        layout.addWidget(self.route_table)
        speed_controls = QtWidgets.QHBoxLayout()
        speed_controls.addWidget(self._label("Route speed"))
        self.route_speed = PrecisionDoubleSpinBox()
        self.route_speed.set_nonnegative_finite_range()
        self.route_speed.setKeyboardTracking(False)
        self.route_speed.setSuffix(" "+self._presentation["speed_unit"])
        self.route_speed.setToolTip(tr("Speed for new legs. If the vessel is stopped, choose a positive navigation speed before confirming the route."))
        self._route_speed_vessel = None
        speed_controls.addWidget(self.route_speed, 1)
        self.route_apply_speed = QtWidgets.QToolButton()
        self.route_apply_speed.setText(tr("Apply speed"))
        self._text_bindings.append((self.route_apply_speed, "Apply speed"))
        self.route_apply_speed.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.route_apply_speed.clicked.connect(lambda: self.apply_route_speed())
        self.route_speed_menu = QtWidgets.QMenu(self.route_apply_speed)
        self.route_apply_all_action = QtGui.QAction(tr("Apply speed to entire route"), self)
        self.route_apply_all_action.triggered.connect(lambda: self.apply_route_speed())
        self.route_apply_selected_action = QtGui.QAction(tr("Apply speed to selected legs"), self)
        self.route_apply_selected_action.triggered.connect(lambda: self.apply_route_speed(selected=True))
        self.route_speed_menu.addAction(self.route_apply_all_action)
        self.route_speed_menu.addAction(self.route_apply_selected_action)
        self.route_apply_speed.setMenu(self.route_speed_menu)
        speed_controls.addWidget(self.route_apply_speed)
        layout.addLayout(speed_controls)
        self.route_end = QtWidgets.QComboBox()
        for key, value in (("Stop", "stop"), ("Continue straight", "continue"), ("Repeat route", "repeat")):
            self.route_end.addItem(tr(key), value)
        self.route_end.currentIndexChanged.connect(self._route_end_changed)
        self.route_end_label = self._label("At the last waypoint")
        layout.addWidget(self.route_end_label)
        layout.addWidget(self.route_end)
        self.route_end.setToolTip(tr("Intermediate waypoints advance to the next point. The selected final action applies only after the last point."))
        controls = QtWidgets.QGridLayout()
        self.route_add = self._button("Add waypoint", lambda: self.add_waypoint())
        self.route_remove = self._button("Remove waypoint", self.remove_waypoint)
        self.route_draw = self._button("Draw route", self.request_route_drawing)
        controls.addWidget(self.route_add, 0, 0)
        controls.addWidget(self.route_remove, 0, 1)
        controls.addWidget(self.route_draw, 1, 0, 1, 2)
        self.route_draw_mode = QtWidgets.QComboBox()
        for key, value in (("Successive points", "points"), ("Freehand stroke", "freehand")):
            self.route_draw_mode.addItem(tr(key), value)
        controls.addWidget(self.route_draw_mode, 2, 0)
        self.route_operation = QtWidgets.QComboBox()
        for key, value in (("Replace existing route", "replace"), ("Continue existing route", "continue")):
            self.route_operation.addItem(tr(key), value)
        controls.addWidget(self.route_operation, 2, 1)
        self.route_clear = self._button("Clear route", self.clear_route)
        controls.addWidget(self.route_clear, 3, 0, 1, 2)
        layout.addLayout(controls)
        self.route_confirmation = QtWidgets.QWidget()
        route_confirmation = QtWidgets.QHBoxLayout(self.route_confirmation)
        route_confirmation.setContentsMargins(0, 0, 0, 0)
        self.route_confirm = self._button("Confirm route", self.finish_route_drawing)
        route_confirmation.addWidget(self.route_confirm)
        route_confirmation.addWidget(self._button("Cancel route", self.cancel_route_preview))
        layout.addWidget(self.route_confirmation)
        self.route_simplification = QtWidgets.QWidget()
        simplification = QtWidgets.QVBoxLayout(self.route_simplification)
        simplification.setContentsMargins(0, 0, 0, 0)
        self.route_tolerance = _double(0, 100000, 6)
        self.route_tolerance.setValue(distance_from_meters(10, self._presentation["distance_unit"]))
        self.route_tolerance.valueChanged.connect(self._resimplify_route)
        simplification.addWidget(self._label("Route simplification"))
        self.route_tolerance_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.route_tolerance_slider.setRange(0, 1000)
        self.route_tolerance_slider.setValue(100)
        self.route_tolerance_slider.valueChanged.connect(self._route_slider_changed)
        simplification.addWidget(self.route_tolerance_slider)
        self.route_simplification_info = QtWidgets.QLabel()
        self.route_simplification_info.setProperty("dynamic_text", True)
        self.route_simplification_info.setWordWrap(True)
        simplification.addWidget(self.route_simplification_info)
        self.route_exact_toggle = QtWidgets.QCheckBox(tr("Advanced exact value"))
        self.route_exact_toggle.toggled.connect(self.route_tolerance.setVisible)
        simplification.addWidget(self.route_exact_toggle)
        simplification.addWidget(self.route_tolerance)
        self.route_tolerance.hide()
        layout.addWidget(self.route_simplification)
        self.route_draw_mode.currentIndexChanged.connect(self._update_route_controls)
        layout.addStretch()

    def _build_annotation_tab(self):
        layout = self._page("Annotations")
        self.annotation_list = QtWidgets.QListWidget()
        self.annotation_list.setMaximumHeight(140)
        self.annotation_list.currentRowChanged.connect(self._annotation_selected)
        layout.addWidget(self.annotation_list)
        self.annotation_label = QtWidgets.QLineEdit()
        self.annotation_form = QtWidgets.QFormLayout()
        self._row(self.annotation_form, "Annotation label", self.annotation_label)
        self.annotation_radius = self._row(self.annotation_form, "Radius", _double(0, 1e6))
        self.annotation_radius.valueChanged.connect(self._annotation_radius_changed)
        layout.addLayout(self.annotation_form)
        buttons = QtWidgets.QGridLayout()
        for index, (kind, title) in enumerate((("point", "Point / label"), ("line", "Line"), ("polygon", "Polygon / zone"), ("circle", "Circle"))):
            button = self._button(title, lambda checked=False, value=kind: self.request_annotation(value))
            button.setToolTip(tr("Select a position" if kind == "point" else "Select centre and radius" if kind == "circle" else "Select the vertices" if kind == "polygon" else "Select its points"))
            buttons.addWidget(button, index // 2, index % 2)
        layout.addLayout(buttons)
        self.annotation_hint = self._label("Left click adds points; right click or Enter confirms. Escape cancels.")
        self.annotation_hint.setToolTip(tr("For a circle, click its centre, move to set the radius, then right click or press Enter."))
        layout.addWidget(self.annotation_hint)
        layout.addWidget(self._button("Remove annotation", self.remove_annotation))
        layout.addStretch()

    @property
    def configuration(self):
        return deepcopy(self._config)

    @property
    def origin_confirmed(self):
        return self._origin_confirmed

    @property
    def is_modified(self):
        return not self.undo_stack.isClean()

    @QtCore.Slot()
    def _history_stack_changed(self):
        # A bound QObject slot is disconnected with the editor. A closure can
        # otherwise call its signal while the child stack is being destroyed.
        self.history_changed.emit()

    def undo(self):
        return self._history.navigate()

    def redo(self):
        return self._history.navigate(redo=True)

    def _history_state(self):
        return {
            "configuration": deepcopy(self._config),
            "origin_confirmed": self._origin_confirmed,
            "programmes": deepcopy(self._saved_timed_programmes),
            "selection": list(self._editable_selection),
            "sensor": self._selected_sensor().source_id if self._selected_sensor() else None,
            "vessel": self._selected_vessel().truth_id if self._selected_vessel() else None,
            "annotation": self.annotation_list.currentItem().data(QtCore.Qt.ItemDataRole.UserRole)
                          if self.annotation_list.currentItem() else None,
            "route_row": self.route_table.currentRow(),
            "manoeuvre_row": self.manoeuvre_table.currentRow(),
        }

    def _restore_history_state(self, state):
        """Restore one complete prepared state without touching a receiver."""
        with self._history.restoring_state(), QtCore.QSignalBlocker(self):
            self.set_configuration(state["configuration"], force=True, preserve_history=True)
            self._origin_confirmed = state["origin_confirmed"]
            self._saved_timed_programmes = deepcopy(state["programmes"])
            for widget, identifier in ((self.sensor_list, state["sensor"]),
                                       (self.vessel_list, state["vessel"]),
                                       (self.annotation_list, state["annotation"])):
                if identifier is not None:
                    index = next((index for index in range(widget.count())
                                  if widget.item(index).data(QtCore.Qt.ItemDataRole.UserRole) == identifier), -1)
                    if index >= 0:
                        widget.setCurrentRow(index)
            self.set_editable_selection(state["selection"])
            if 0 <= state["route_row"] < self.route_table.rowCount():
                self.route_table.setCurrentCell(state["route_row"], 0)
            self.manoeuvre_table.setCurrentCell(state["manoeuvre_row"], 0)
            self._update_status()
        self.config_changed.emit(deepcopy(self._config))
        self._route_visibility_changed()
        self.editable_selection_changed.emit(list(self._editable_selection))

    @_editing_only
    def edit_configuration(self, configuration, *, selection=None):
        """Apply a complete editor/form change as one reversible operation."""
        self.set_configuration(configuration, preserve_history=True)
        if selection is not None:
            self.select_object(*selection)
            self.set_editable_selection([selection])
        self._emit_change()
        if selection is not None:
            self.editable_selection_changed.emit(list(self._editable_selection))
        return True

    def set_origin_provider(self, provider):
        """Obtain a geographic anchor from the visible map only when required."""
        self._origin_provider = provider

    def ensure_local_reference(self):
        """Freeze the empty scenario reference before creating its first object."""
        if self._origin_confirmed:
            return True
        if not self._editing_enabled or not self.isEnabled():
            return False
        origin = (self._origin_provider() if self._origin_provider is not None else
                  (self._config.origin_latitude, self._config.origin_longitude, self._config.origin_height))
        return bool(self.confirm_origin(*origin))

    def get_configuration(self) -> ScenarioConfig:
        if not self._origin_confirmed:
            raise ValueError(tr("Add a sensor or vessel to prepare the scenario."))
        self.commit_pending_edits()
        if self._input_errors:
            raise ValueError(self.status_label.text() or tr("Review the scenario settings before running."))
        self._config.validate()
        self._validate_motion_limits()
        return deepcopy(self._config)

    @_editing_only
    def commit_pending_edits(self):
        """Finish only explicit Run/Save/structural-edit transactions, not previews."""
        if self._loading:
            return
        before = self._config.to_dict()
        with QtCore.QSignalBlocker(self):
            focused = QtWidgets.QApplication.focusWidget()
            for table in (self.route_table, self.blackout_table, self.delay_table):
                if focused is not None and table.isAncestorOf(focused) and isinstance(focused, QtWidgets.QLineEdit):
                    delegate = table.itemDelegate()
                    delegate.commitData.emit(focused)
                    delegate.closeEditor.emit(focused, QtWidgets.QAbstractItemDelegate.EndEditHint.NoHint)
                    break
            for widget in self.findChildren(QtWidgets.QAbstractSpinBox):
                widget.interpretText()
            if self.scenario_name.text() != self._config.name:
                self._scenario_changed()
            sensor = self._selected_sensor()
            if sensor is not None and self.sensor_fields["name"].text() != sensor.name:
                self._sensor_changed()
            vessel = self._selected_vessel()
            if vessel is not None and (self.vessel_mmsi.text() != vessel.identity
                                       or self.vessel_name.text().strip() != vessel.display_name):
                self._vessel_changed()
        if self._config.to_dict() != before:
            self._emit_change()

    def _validate_motion_limits(self):
        # Optional actuator limits apply to recorded controls, not initial or
        # waypoint motion. ScenarioConfig validates finite scientific inputs.
        return None

    def set_motion_limits(self, limits, *, force=False):
        if not force and (not self._editing_enabled or not self.isEnabled()):
            return False
        defaults = {"max_acceleration": 2.0, "max_turn_rate_deg": 15.0}
        current = {**defaults, **self._config.live_limits}
        requested = {**defaults, **limits}
        if current != requested:
            self._config.live_limits = dict(limits)
        self._update_status()
        self._refresh_unit_labels()
        return True

    def set_configuration(self, configuration: ScenarioConfig, *, force=False, preserve_history=False):
        if not self._editing_enabled and not force:
            return False
        path = self.current_path
        programmes = self._saved_timed_programmes
        self._route_speed_vessel = None
        old_ids = {v.truth_id for v in self._config.vessels}
        new_ids = {v.truth_id for v in configuration.vessels}
        if old_ids and not old_ids.intersection(new_ids):
            self._aliases.clear()
        self._config = deepcopy(configuration)
        self._origin_confirmed = True
        self._saved_timed_programmes = ({key: deepcopy(value) for key, value in programmes.items()
                                       if key in new_ids} if preserve_history else {})
        if self._display_aliases:
            for vessel in self._config.vessels:
                self._aliases.vessel(vessel.truth_id, getattr(vessel, "display_name", ""))
        self._editable_selection = []
        self.cancel_route_preview()
        self._input_errors.clear()
        for sensor in self._config.sensors:
            sensor.node_id = sensor.source_id
        self.current_path = path if preserve_history else None
        self._loading = True
        self.scenario_name.setText(self._config.name)
        self.scenario_name.setCursorPosition(0)
        self.duration.setValue(self._config.duration)
        self.seed.setValue(self._config.seed)
        self.seed_status.clear()
        self._seed_changed_value = None
        self._loading = False
        self._refresh_lists()
        self._update_status()
        if not preserve_history:
            self._object_clipboard = []
            self._history.reset()
        self.clipboard_changed.emit()
        return True

    def _refresh_lists(self, sensor_index=None, vessel_index=None):
        if sensor_index is None:
            sensor_index = self.sensor_list.currentRow()
        if vessel_index is None:
            vessel_index = self.vessel_list.currentRow()
        self._loading = True
        self.sensor_list.clear()
        for sensor in self._config.sensors:
            item = QtWidgets.QListWidgetItem(f"{sensor.name} · {tr(sensor.kind.upper() if sensor.kind != 'eoir' else 'EO/IR')}")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, sensor.source_id)
            self.sensor_list.addItem(item)
        self.vessel_list.clear()
        self.route_vessel.clear()
        for vessel in self._config.vessels:
            visible = self._vessel_label(vessel)
            item = QtWidgets.QListWidgetItem(f"{visible} · {vessel.identity}")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, vessel.truth_id)
            self.vessel_list.addItem(item)
            self.route_vessel.addItem(visible, vessel.truth_id)
        self.annotation_list.clear()
        for annotation in getattr(self._config, "annotations", []):
            item = QtWidgets.QListWidgetItem(annotation.get("label") or tr(annotation["kind"].capitalize()))
            item.setData(QtCore.Qt.ItemDataRole.UserRole, annotation["id"])
            self.annotation_list.addItem(item)
        self.sensor_list.setCurrentRow(min(max(0, sensor_index), len(self._config.sensors) - 1))
        self.vessel_list.setCurrentRow(min(max(0, vessel_index), len(self._config.vessels) - 1))
        self.route_vessel.setCurrentIndex(self.vessel_list.currentRow())
        self._loading = False
        self._load_sensor(self.sensor_list.currentRow())
        self._load_vessel(self.vessel_list.currentRow())

    def _update_status(self):
        if not self._origin_confirmed:
            self.validation_error = ""
            self.status_label.setText(tr("Add a sensor or vessel to prepare the scenario."))
            self.status_label.setToolTip("")
            self.status_label.setStyleSheet("color: #ffbd69")
            self._refresh_origin_status()
            return
        try:
            if self._input_errors:
                if "route_draft" in self._input_errors:
                    raise ValueError(tr("Confirm or cancel the route draft before running."))
                raise ValueError("An editor table contains an invalid number.")
            self._config.validate()
            self._validate_motion_limits()
            self.validation_error = ""
            self.status_label.setText(tr("Scenario settings are valid."))
            self.status_label.setToolTip("")
            self.status_label.setStyleSheet("color: #67e4b3")
        except (ValueError, TypeError, KeyError) as error:
            self.validation_error = str(error)
            self.status_label.setText(tr("Add or enable a sensor to start.") if str(error) == "At least one source must be enabled."
                                      else tr("Review the scenario settings before running."))
            self.status_label.setToolTip(tr(str(error)))
            self.status_label.setStyleSheet("color: #ffbd69")
        self._refresh_origin_status()

    def _refresh_origin_status(self):
        self.origin_button.hide()
        self.origin_button.setEnabled(self._editing_enabled)
        for control in self._origin_controls:
            control.setEnabled(self._editing_enabled)
        if not self._origin_confirmed:
            self.origin_status.setText(tr("Local reference is set automatically when the first object is created."))
            self.origin_status.setToolTip("")
            self.geometry_status.hide()
            return
        self.origin_status.setText(tr("Local reference · WGS84 {latitude:.7f}°, {longitude:.7f}°",
                                      latitude=self._config.origin_latitude, longitude=self._config.origin_longitude))
        self.origin_status.setToolTip(tr("ENU origin: WGS84 {latitude:.7f}°, {longitude:.7f}°, height {height:g} m. Values in {unit}.",
                                        latitude=self._config.origin_latitude, longitude=self._config.origin_longitude,
                                        height=self._config.origin_height, unit="m"))
        if self.validation_error:
            self.geometry_status.hide()
            return
        diagnostic = scenario_geometry_diagnostic(self._config)
        self.geometry_status.setVisible(diagnostic["points"] > 1)
        error = diagnostic["max_error_m"]
        difference = f"{error:.3f} m" if error >= 1 else f"{error*1000:.3f} mm" if error >= 1e-6 else "<0.001 mm"
        text = tr("Local geometry · plane {planar:.3f} m / WGS84 surface {surface:.3f} m · difference {difference}",
                  planar=diagnostic["planar_m"], surface=diagnostic["surface_m"], difference=difference)
        if diagnostic["warning"]:
            text += "\n"+tr("The distance discrepancy reaches the configured sensor uncertainty. Review the local origin or geographic extent.")
        self.geometry_status.setText(text)
        detail = (tr("Smallest enabled kinematic sensor σ: {sigma:g} m.", sigma=diagnostic["sigma_m"])
                  if diagnostic["sigma_m"] is not None else tr("No enabled kinematic sensor uncertainty is available for comparison."))
        self.geometry_status.setToolTip(detail+"\n"+tr("Prepared positions and waypoints only; this advisory comparison does not correct observations or guarantee future routes."))
        self.geometry_status.setStyleSheet("color: #ffbd69" if diagnostic["warning"] else "")

    def _emit_change(self):
        if self._loading:
            return
        self._update_status()
        self.config_changed.emit(deepcopy(self._config))

    @_editing_only
    def _scenario_changed(self, *_):
        if self._loading:
            return
        self._config.name = self.scenario_name.text()
        duration_changed = self.duration.value() != self._config.duration
        self._config.duration = self.duration.value()
        old_seed = self._config.seed
        self._config.seed = int(self.seed.value())
        if self._config.seed != old_seed:
            self._seed_changed_value = self._config.seed
            self.seed_status.setText(tr("Seed changed: {seed}. Object positions are unchanged.", seed=self._config.seed))
        if duration_changed:
            self._refresh_motion_mode()
        self._emit_change()

    def _selected_sensor(self):
        index = self.sensor_list.currentRow()
        return self._config.sensors[index] if 0 <= index < len(self._config.sensors) else None

    def _selected_vessel(self):
        index = self.vessel_list.currentRow()
        return self._config.vessels[index] if 0 <= index < len(self._config.vessels) else None

    def _sensor_item_clicked(self, item):
        """Reselect an unchanged list row without reloading its pending inputs."""
        if not self._loading and item is not None:
            identifier = item.data(QtCore.Qt.ItemDataRole.UserRole)
            if any(sensor.source_id == identifier for sensor in self._config.sensors):
                self.selection_requested.emit("sensor", identifier)

    def _load_sensor(self, index):
        if self._loading:
            return
        sensor = self._selected_sensor()
        self.sensor_form.setEnabled(sensor is not None)
        self.sensor_form.setVisible(sensor is not None)
        self._position_groups["sensor"].setVisible(sensor is not None)
        self._loading = True
        for key, widget in self.sensor_fields.items():
            value = getattr(sensor, key) if sensor is not None else (False if isinstance(widget, QtWidgets.QCheckBox) else "" if isinstance(widget, QtWidgets.QLineEdit) else 0)
            if isinstance(widget, QtWidgets.QLineEdit):
                widget.setText(value)
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(value)
            else:
                shown = distance_from_meters(value, self._presentation["distance_unit"]) if key in {"east", "north", "max_range_m", "range_std_m", "position_std_m"} else value
                widget.setValue(shown)
            widget.setProperty("displayBaseline", widget.text() if isinstance(widget, QtWidgets.QLineEdit) else widget.isChecked() if isinstance(widget, QtWidgets.QCheckBox) else widget.value())
            relevant = sensor is not None and not (
                key in {"classification_accuracy", "classification_confidence"} and sensor.kind != "eoir"
                or key == "range_std_m" and sensor.kind != "radar"
                or key == "position_std_m" and sensor.kind != "ais"
                or key == "bearing_std_deg" and sensor.kind == "ais")
            widget.setVisible(relevant)
            label = self._sensor_labels[key]
            if label:
                label.setVisible(relevant)
        self.sensor_id.setText(sensor.source_id if sensor else "")
        self._fill_window_table(self.blackout_table, sensor.blackout_windows if sensor else [])
        self._fill_window_table(self.delay_table, [[item["start"], item["end"], item["delay"]] for item in sensor.delay_windows] if sensor else [])
        self._loading = False
        self.sensor_details.setEnabled(sensor is not None)
        self._refresh_sensor_period_label()
        self._refresh_position_entry("sensor")
        self._refresh_sensor_sector()
        if sensor:
            self.selection_requested.emit("sensor", sensor.source_id)
        if not self._editing_enabled:
            set_form_editable(self, False)

    @staticmethod
    def _fill_window_table(table, rows):
        table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row, column, QtWidgets.QTableWidgetItem(f"{value:g}"))

    @_editing_only
    def _sensor_changed(self, *_):
        if self._loading:
            return
        sensor = self._selected_sensor()
        if sensor is None:
            return
        for key, widget in self.sensor_fields.items():
            value = widget.text() if isinstance(widget, QtWidgets.QLineEdit) else widget.isChecked() if isinstance(widget, QtWidgets.QCheckBox) else widget.value()
            if value != widget.property("displayBaseline"):
                converted = distance_to_meters(value, self._presentation["distance_unit"]) if key in {"east", "north", "max_range_m", "range_std_m", "position_std_m"} else value
                setattr(sensor, key, converted)
                widget.setProperty("displayBaseline", value)
        index = self.sensor_list.currentRow()
        self.sensor_list.item(index).setText(f"{sensor.name} · {sensor.kind.upper()}")
        self._refresh_position_entry("sensor")
        self._refresh_sensor_sector()
        self._emit_change()

    @_editing_only
    def set_sensor_orientation(self, source_id, heading_deg):
        """Apply an editor gesture, preserving all other sensor parameters."""
        sensor = next((item for item in self._config.sensors if item.source_id == source_id), None)
        if sensor is None or sensor.kind not in {"radar", "eoir"}:
            return False
        heading = float(heading_deg)
        if not math.isfinite(heading):
            return False
        self.commit_pending_edits()
        sensor.heading_deg = heading % 360
        index = self._config.sensors.index(sensor)
        self.sensor_list.setCurrentRow(index)
        self._load_sensor(index)
        self._emit_change()
        return True

    @_editing_only
    def set_sensor_fov(self, source_id, fov_deg):
        """Commit the selected sector boundary without moving its centre."""
        sensor = next((item for item in self._config.sensors if item.source_id == source_id), None)
        value = float(fov_deg)
        if sensor is None or sensor.kind not in {"radar", "eoir"} or not math.isfinite(value) or not 0 < value <= 360:
            return False
        self.commit_pending_edits()
        sensor.fov_deg = value
        self._load_sensor(self._config.sensors.index(sensor))
        self._emit_change()
        return True

    @_editing_only
    def request_vector_edit(self):
        vessel = self._selected_vessel()
        if vessel is not None:
            self.commit_pending_edits()
            self.vector_edit_requested.emit(vessel.truth_id)

    @_editing_only
    def apply_vessel_velocity(self, truth_id, speed_mps, heading_deg):
        """Change only the initial velocity; keep routes and other fields intact."""
        vessel = next((item for item in self._config.vessels if item.truth_id == truth_id), None)
        speed, heading = float(speed_mps), float(heading_deg)
        if vessel is None or not math.isfinite(speed) or speed < 0 or not math.isfinite(heading):
            return False
        self.commit_pending_edits()
        angle = math.radians(heading % 360)
        vessel.initial_state[1] = speed * math.sin(angle)
        vessel.initial_state[3] = speed * math.cos(angle)
        index = self._config.vessels.index(vessel)
        self.vessel_list.setCurrentRow(index)
        self._load_vessel(index)
        self._emit_change()
        if vessel.waypoints or any(item["time"] == 0 for item in vessel.manoeuvres):
            self.status_message.emit(tr("Initial vector updated. The programmed route or time-zero manoeuvre takes precedence when the simulation starts."))
        return True

    def _refresh_sensor_sector(self):
        sensor = self._selected_sensor()
        self.sensor_sector_info.setVisible(sensor is not None)
        if sensor is None:
            self.sensor_sector_info.clear()
            return
        if sensor.fov_deg >= 360:
            self.sensor_sector_info.setText(tr("Omnidirectional coverage · 360°"))
        else:
            self.sensor_sector_info.setText(tr("Covered sector: {start:.1f}° → {end:.1f}° clockwise",
                start=(sensor.heading_deg-sensor.fov_deg/2)%360, end=(sensor.heading_deg+sensor.fov_deg/2)%360))
        self.sensor_sector_info.setToolTip(tr("Simulated geometric detection coverage, not remote control of radar transmission."))

    @_editing_only
    def add_sensor(self, kind="radar"):
        self.commit_pending_edits()
        if kind not in {"radar", "ais", "eoir"}:
            raise ValueError("Unsupported sensor kind.")
        base = {"radar": "Radar", "ais": "AIS", "eoir": "EOIR"}[kind]
        existing = {sensor.name for sensor in self._config.sensors}
        number = 1
        while (base if number == 1 else f"{base} {number}") in existing:
            number += 1
        sensor = SensorConfig(kind=kind, name=base if number == 1 else f"{base} {number}", node_id=str(uuid4()),
                              period=8 if kind == "ais" else 4 if kind == "eoir" else 5)
        self._config.sensors.append(sensor)
        self._refresh_lists(sensor_index=len(self._config.sensors) - 1)
        self._emit_change()
        return sensor.source_id

    def reload_sensor_profiles(self, directory=None, *, select_external=False):
        if directory is not None:
            self._profile_directory = Path(directory).resolve()
            self._external_profile = None
        selected = self.sensor_profile.currentData()
        profiles, errors = discover_profiles(self._profile_directory)
        self._profiles = {profile.identifier: profile for profile in profiles}
        external_key = None
        if self._external_profile is not None:
            external_key = next((p.identifier for p in profiles if p.path == self._external_profile.path), None)
            if external_key is None:
                external_key = ":external:"
                self._profiles[external_key] = self._external_profile
        if select_external:
            selected = external_key
        with QtCore.QSignalBlocker(self.sensor_profile):
            self.sensor_profile.clear()
            self.sensor_profile.addItem(tr("No profile selected"), "")
            for profile in profiles:
                self.sensor_profile.addItem(profile.label, profile.identifier)
            if external_key == ":external:":
                self.sensor_profile.addItem(f"{self._external_profile.label} · {self._external_profile.path.name}", external_key)
            self.sensor_profile.setCurrentIndex(max(0, self.sensor_profile.findData(selected)))
        help_text = "Select a sensor profile. Open the list again to see changes in the folder."
        self.sensor_profile.setProperty("translation_tooltip", help_text)
        self.sensor_profile.setToolTip(tr(help_text))
        self._profile_selected()
        return errors

    def choose_profile_directory(self):
        directory = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Choose sensor profile folder"), str(self._profile_directory))
        if directory:
            try:
                directory = require_within(directory, profile_directory())
            except (OSError, ValueError) as error:
                self.status_message.emit(tr(str(error)))
                return
            self.reload_sensor_profiles(directory)
            i18n.settings().setValue("sensorProfileDirectory", str(directory))

    @_editing_only
    def open_external_profile(self, path=None):
        if not path:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Open another profile…"),
                str(self._profile_directory), tr("Profile JSON (*.json)"))
        if not path:
            return None
        try:
            self._external_profile = SensorProfile.load(path)
        except (OSError, ValueError, TypeError, KeyError):
            self.status_message.emit(tr("Could not open profile {name}.", name=Path(path).name))
            return None
        self.reload_sensor_profiles(select_external=True)
        return self._external_profile

    def _profile_selected(self, *_):
        profile = self._profiles.get(self.sensor_profile.currentData())
        if profile is None:
            self.sensor_profile_info.clear()
            return
        data = profile.data
        captions = {"maximum_range_nm": "Maximum range (NM)", "minimum_range_m": "Minimum range (m)",
            "maximum_rotation_rpm": "Maximum rotation (rpm)", "horizontal_beam_width_deg": "Horizontal beam width (°)",
            "vertical_beam_width_deg": "Vertical beam width (°)", "horizontal_field_of_view_deg": "Horizontal field of view (°)",
            "vertical_field_of_view_deg": "Vertical field of view (°)", "detector_pixels": "Detector pixels", "video_refresh_hz": "Video refresh (Hz)", "pan_deg": "Pan travel (°)",
            "max_range_m": "Range (m)", "fov_deg": "Field of view (°)", "period": "Period (s)", "bearing_std_deg": "Bearing error σ (°)",
            "range_std_m": "Range error σ (m)", "position_std_m": "Position error σ (m)", "classification_accuracy": "Class accuracy (0–1)", "classification_confidence": "Reported confidence (0–1)"}
        def table(headers, rows):
            head = "".join(f"<th align='left'>{escape(tr(title))}</th>" for title in headers)
            body = "".join("<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>" for row in rows)
            return f"<table width='100%' border='1' cellspacing='0' cellpadding='4'><tr>{head}</tr>{body}</table>"

        def section(title, headers, rows):
            return f"<h3>{escape(tr(title))}</h3>" + table(headers, rows)

        kind = {"radar": "Radar", "ais": "AIS receiver", "eoir": "EO/IR"}[data["kind"]]
        parts = [f"<h2>{escape(profile.label)}</h2>", table(("Parameter", "Value"), (
            (tr("Manufacturer"), data["manufacturer"]), (tr("Model"), data["model"]),
            (tr("Type"), tr(kind)), (tr("Profile location"), f"{tr(profile.origin)} — {profile.display_path(self._profile_directory)}")))]
        parts.append(section("Documented specifications", ("Parameter", "Value"), (
            (tr(captions.get(key, key)), value) for key, value in data.get("specifications", {}).items())))
        parts.append(section("Documented parameters used by simulation", ("Parameter", "Value", "Meaning / source"), (
            (tr(captions.get(key, key)), value["value"], f"{tr(value['meaning'])} [{value['source']+1}]")
            for key, value in data.get("verified_parameters", {}).items())))
        parts.append(section("Simulation assumptions", ("Parameter", "Value", "Reason"), (
            (tr(captions.get(key, key)), value["value"], tr(value["reason"]))
            for key, value in data.get("simulation_assumptions", {}).items())))
        parts.append(f"<h3>{escape(tr('Model limitations'))}</h3><ul>" + "".join(
            f"<li>{escape(tr(text))}</li>" for text in data.get("limitations", [])) + "</ul>")
        parts.append(section("Technical sources", ("Source", "Accessed", "Revision"), (
            (f"[{index+1}] {source['title']}\n{source['url']}", source["accessed"], source.get("revision", "—"))
            for index, source in enumerate(data["sources"]))))
        self.sensor_profile_info.setHtml("".join(parts))

    @_editing_only
    def add_sensor_profile(self, checked=False):
        profile = self._profiles.get(self.sensor_profile.currentData())
        if profile is None:
            return None
        self.commit_pending_edits()
        sensor = profile.new_sensor()
        existing = {item.name for item in self._config.sensors}
        index, name = 1, sensor.name
        while sensor.name in existing:
            index += 1
            sensor.name = f"{name} {index}"
        self._config.sensors.append(sensor)
        self._refresh_lists(sensor_index=len(self._config.sensors)-1)
        self._emit_change()
        return sensor.source_id

    @_editing_only
    def duplicate_sensor(self):
        source = self._selected_sensor()
        if source is None:
            return None
        identifier = self._append_sensor_copy(source)
        self._refresh_lists(sensor_index=len(self._config.sensors) - 1)
        self._emit_change()
        return identifier

    def _append_sensor_copy(self, source):
        duplicate = deepcopy(source)
        duplicate.node_id = str(uuid4())
        duplicate.name = _next_copy_name(source.name, (sensor.name for sensor in self._config.sensors))
        self._config.sensors.append(duplicate)
        return duplicate.source_id

    @_editing_only
    def remove_sensor(self):
        index = self.sensor_list.currentRow()
        if 0 <= index < len(self._config.sensors):
            self._config.sensors.pop(index)
            self._refresh_lists(sensor_index=max(0, index - 1))
            self._emit_change()

    @_editing_only
    def _sensor_windows_changed(self, *_):
        if self._loading:
            return
        sensor = self._selected_sensor()
        if sensor is None:
            return
        try:
            blackout = [[float(self.blackout_table.item(row, column).text()) for column in range(2)] for row in range(self.blackout_table.rowCount())]
            delays = [{key: float(self.delay_table.item(row, column).text()) for column, key in enumerate(("start", "end", "delay"))} for row in range(self.delay_table.rowCount())]
        except (ValueError, AttributeError):
            self._input_errors.add("sensor_windows")
            self.status_label.setText(tr("Review the scenario settings before running."))
            return
        self._input_errors.discard("sensor_windows")
        sensor.blackout_windows = blackout
        sensor.delay_windows = delays
        self._emit_change()

    @_editing_only
    def add_sensor_window(self, kind):
        table = self.blackout_table if kind == "blackout" else self.delay_table
        row = table.rowCount()
        self._loading = True
        table.insertRow(row)
        for column in range(table.columnCount()):
            table.setItem(row, column, QtWidgets.QTableWidgetItem("10" if column == 1 else "0"))
        self._loading = False
        self._sensor_windows_changed()

    @_editing_only
    def remove_sensor_window(self, kind):
        table = self.blackout_table if kind == "blackout" else self.delay_table
        if table.currentRow() >= 0:
            table.removeRow(table.currentRow())
            self._sensor_windows_changed()

    def _load_vessel(self, index):
        if self._loading:
            return
        vessel = self._selected_vessel()
        self.vessel_form.setEnabled(vessel is not None)
        self.vessel_form.setVisible(vessel is not None)
        self.vessel_details.setEnabled(vessel is not None)
        self._position_groups["vessel"].setVisible(vessel is not None)
        self._loading = True
        vector = vessel.initial_state if vessel else [0, 0, 0, 0]
        if vessel and self._display_aliases:
            self._aliases.vessel(vessel.truth_id, getattr(vessel, "display_name", ""))
        self.vessel_id.setText(self._aliases.vessels[vessel.truth_id] if vessel and self._display_aliases else vessel.truth_id if vessel else "")
        self.vessel_id.setToolTip(vessel.truth_id if vessel else "")
        self.vessel_name.setText(getattr(vessel, "display_name", "") if vessel else "")
        self.vessel_speed.setValue(speed_from_mps(math.hypot(vector[1], vector[3]), self._presentation["speed_unit"]))
        self.vessel_course.setValue(math.degrees(math.atan2(vector[1], vector[3])) % 360 if math.hypot(vector[1], vector[3]) else 0)
        self.vessel_mmsi.setText(vessel.identity if vessel else "")
        self.vessel_class.setCurrentIndex(max(0, self.vessel_class.findData(vessel.classification if vessel else "Small boat")))
        self.vessel_noise.setValue(vessel.process_noise if vessel else 0)
        for kind, box in self.vessel_availability.items():
            box.setChecked(getattr(vessel, f"{kind}_enabled", True) if vessel else True)
        fixed = bool(vessel and vessel.ais_class == "fixed")
        if self._route_speed_vessel != (vessel.truth_id if vessel else None):
            self.vessel_ais_class.setProperty("ordinaryEquipment", None)
        self.vessel_fixed_cadence.setChecked(fixed)
        self.vessel_ais_class.setCurrentIndex(-1 if fixed else max(0, self.vessel_ais_class.findData(vessel.ais_class if vessel else "B_CS")))
        self.vessel_ais_class.setEnabled(self._editing_enabled)
        self.vessel_navigation.setCurrentIndex(max(0, self.vessel_navigation.findData(getattr(vessel, "navigation_status", "under_way") if vessel else "under_way")))
        for widget in (self.vessel_speed, self.vessel_course, self.vessel_noise):
            widget.setProperty("displayBaseline", widget.value())
        self.route_vessel.setCurrentIndex(index)
        waypoints = getattr(vessel, "waypoints", []) if vessel else []
        identifier = vessel.truth_id if vessel else None
        if identifier != self._route_speed_vessel:
            speed = math.hypot(vector[1], vector[3])
            if speed <= 0 and waypoints:
                speed = waypoints[-1]["speed"]
            self._set_route_speed(speed)
            self._route_speed_vessel = identifier
        self.route_table.setRowCount(len(waypoints))
        for row, point in enumerate(waypoints):
            number = QtWidgets.QTableWidgetItem(str(row+1))
            number.setFlags(number.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
            number.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.route_table.setItem(row, 0, number)
            for column, key in enumerate(("east", "north", "speed"), 1):
                shown = speed_from_mps(point[key], self._presentation["speed_unit"]) if key == "speed" else distance_from_meters(point[key], self._presentation["distance_unit"])
                item = QtWidgets.QTableWidgetItem(f"{shown:.2f}" if key == "speed" else f"{shown:.3f}")
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, point[key])
                item.setData(int(QtCore.Qt.ItemDataRole.UserRole) + 1, item.text())
                self.route_table.setItem(row, column, item)
        self._refresh_motion_mode(vessel)
        ending = vessel.route_end if vessel else "stop"
        self.route_end.setCurrentIndex(max(0, self.route_end.findData(ending)))
        self._loading = False
        self._refresh_position_entry("vessel")
        if vessel:
            self.selection_requested.emit("vessel", vessel.truth_id)
        self._route_visibility_changed()
        if not self._editing_enabled:
            set_form_editable(self, False)

    @_editing_only
    def _vessel_changed(self, *_):
        if self._loading:
            return
        vessel = self._selected_vessel()
        if vessel is None:
            return
        speed = speed_to_mps(self.vessel_speed.value(), self._presentation["speed_unit"])
        speed_changed = self.vessel_speed.value() != self.vessel_speed.property("displayBaseline")
        course = math.radians(self.vessel_course.value())
        if any(widget.value() != widget.property("displayBaseline") for widget in (self.vessel_speed, self.vessel_course)):
            vessel.initial_state[1], vessel.initial_state[3] = speed * math.sin(course), speed * math.cos(course)
        requested_identity = self.vessel_mmsi.text()
        if requested_identity != vessel.identity and any(other.truth_id != vessel.truth_id and other.identity == requested_identity for other in self._config.vessels):
            self.vessel_mmsi.setText(vessel.identity)
            self.status_message.emit(tr("This test MMSI is already used by another vessel. Choose a different value."))
        else:
            vessel.identity = requested_identity
        vessel.display_name = self.vessel_name.text().strip()
        for kind, box in self.vessel_availability.items():
            setattr(vessel, f"{kind}_enabled", box.isChecked())
        # Choosing a real equipment item is an explicit alternative to the
        # advanced override. Loading a fixed object uses the empty placeholder.
        if self.vessel_ais_class.currentData() is not None and self.vessel_fixed_cadence.isChecked():
            with QtCore.QSignalBlocker(self.vessel_fixed_cadence):
                self.vessel_fixed_cadence.setChecked(False)
        vessel.ais_class = "fixed" if self.vessel_fixed_cadence.isChecked() else self.vessel_ais_class.currentData()
        vessel.navigation_status = self.vessel_navigation.currentData()
        vessel.classification = self.vessel_class.currentData()
        if self.vessel_noise.value() != self.vessel_noise.property("displayBaseline"):
            vessel.process_noise = self.vessel_noise.value()
        if speed_changed:
            self._set_route_speed(speed)
        for widget in (self.vessel_speed, self.vessel_course, self.vessel_noise):
            widget.setProperty("displayBaseline", widget.value())
        self._refresh_position_entry("vessel")
        self.vessel_list.item(self.vessel_list.currentRow()).setText(f"{self._vessel_label(vessel)} · {vessel.identity}")
        self.route_vessel.setItemText(self.vessel_list.currentRow(), self._vessel_label(vessel))
        self._refresh_motion_mode(vessel)
        self._emit_change()

    def _refresh_sensor_period_label(self):
        sensor = self._selected_sensor()
        is_ais = sensor is not None and sensor.kind == "ais"
        self._sensor_labels["period"].setText(tr("Experimental interval (s)" if is_ais else "Period (s)"))
        self.sensor_fields["period"].setToolTip(tr(
            "Only applies to vessels using receiver timing. Class A and B follow their own AIS schedules."
            if is_ais else "Nominal interval between observations, in simulated seconds."))

    def _fixed_cadence_changed(self, checked):
        if self._loading:
            return
        if checked:
            self.vessel_ais_class.setProperty("ordinaryEquipment", self.vessel_ais_class.currentData())
        equipment = self.vessel_ais_class.property("ordinaryEquipment") or "B_CS"
        with QtCore.QSignalBlocker(self.vessel_ais_class):
            self.vessel_ais_class.setCurrentIndex(-1 if checked else self.vessel_ais_class.findData(equipment))
        refresh_ais_equipment_tooltip(self.vessel_ais_class)
        self.vessel_ais_class.setEnabled(self._editing_enabled)
        self._vessel_changed()

    @_editing_only
    def add_vessel(self):
        self.commit_pending_edits()
        vessel = self._new_vessel()
        self._config.vessels.append(vessel)
        self._refresh_lists(vessel_index=len(self._config.vessels) - 1)
        self._emit_change()
        return vessel.truth_id

    def _new_vessel(self):
        index = 1
        existing = {vessel.truth_id for vessel in self._config.vessels}
        identities = {vessel.identity for vessel in self._config.vessels}
        while f"vessel-{index}" in existing or f"224{index:06d}" in identities:
            index += 1
        return VesselConfig(truth_id=f"vessel-{index}", identity=f"224{index:06d}", initial_state=[1000, 0, 500, 0], ais_class="B_CS")

    def _append_vessel_copy(self, source):
        target = self._new_vessel()
        duplicate = deepcopy(source)
        duplicate.truth_id, duplicate.identity = target.truth_id, target.identity
        duplicate.display_name = _next_copy_name(source.display_name or self._vessel_label(source),
            (vessel.display_name or self._vessel_label(vessel) for vessel in self._config.vessels))
        self._config.vessels.append(duplicate)
        return duplicate.truth_id

    @_editing_only
    def duplicate_vessel(self):
        self.commit_pending_edits()
        source = deepcopy(self._selected_vessel())
        if source is None:
            return None
        identifier = self._append_vessel_copy(source)
        self._route_speed_vessel = None
        self._refresh_lists(vessel_index=len(self._config.vessels) - 1)
        self._emit_change()
        return identifier

    @_editing_only
    def remove_vessel(self):
        index = self.vessel_list.currentRow()
        if 0 <= index < len(self._config.vessels):
            self._config.vessels.pop(index)
            self._refresh_lists(vessel_index=max(0, index - 1))
            self._emit_change()

    def _route_vessel_selected(self, index):
        if not self._loading:
            self.vessel_list.setCurrentRow(index)

    def _route_selection_changed(self, row, column, previous_row, previous_column):
        vessel = self._selected_vessel()
        if not self._loading and vessel is not None and row >= 0:
            self.selection_requested.emit("waypoint", f"{vessel.truth_id}:{row}")

    @_editing_only
    def _route_changed(self, *_):
        if self._loading:
            return
        vessel = self._selected_vessel()
        if vessel is None:
            return
        try:
            waypoints = []
            for row in range(self.route_table.rowCount()):
                point = {}
                for column, key in enumerate(("east", "north", "speed"), 1):
                    item = self.route_table.item(row, column)
                    value = float(item.text())
                    if not math.isfinite(value):
                        raise ValueError("Waypoint value must be finite.")
                    if item.text() == item.data(int(QtCore.Qt.ItemDataRole.UserRole) + 1):
                        point[key] = item.data(QtCore.Qt.ItemDataRole.UserRole)
                    else:
                        point[key] = speed_to_mps(value, self._presentation["speed_unit"]) if key == "speed" else distance_to_meters(value, self._presentation["distance_unit"])
                waypoints.append(point)
        except (ValueError, AttributeError):
            self._input_errors.add("route")
            self.status_label.setText(tr("Review the scenario settings before running."))
            return
        self._input_errors.discard("route")
        vessel.waypoints = waypoints
        with QtCore.QSignalBlocker(self.route_table):
            for row, point in enumerate(waypoints):
                for column, key in enumerate(("east", "north", "speed"), 1):
                    item = self.route_table.item(row, column)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, point[key])
                    item.setData(int(QtCore.Qt.ItemDataRole.UserRole) + 1, item.text())
        self._emit_change()

    def _set_route_speed(self, speed):
        with QtCore.QSignalBlocker(self.route_speed):
            self.route_speed.setValue(speed_from_mps(speed, self._presentation["speed_unit"]))
            self.route_speed.setSuffix(" "+self._presentation["speed_unit"])
        self.route_speed.setProperty("siBaseline", float(speed))
        self.route_speed.setProperty("displayBaseline", self.route_speed.value())

    def _route_speed_mps(self):
        self.route_speed.interpretText()
        if self.route_speed.value() == self.route_speed.property("displayBaseline") and self.route_speed.property("siBaseline") is not None:
            return float(self.route_speed.property("siBaseline"))
        return speed_to_mps(self.route_speed.value(), self._presentation["speed_unit"])

    def _route_speed_value(self):
        speed = self._route_speed_mps()
        if not math.isfinite(speed) or speed <= 0:
            self.status_message.emit(tr("Choose a positive route speed before adding or confirming legs. The vessel's initial speed is unchanged."))
            return None
        return speed

    @_editing_only
    def apply_route_speed(self, *, selected=False):
        vessel = self._selected_vessel()
        if (vessel is None or self._route_draft is not None or self._route_preview is not None
                or self._pending_action and self._pending_action[0] == "freehand_route"):
            return False
        speed = self._route_speed_value()
        if speed is None:
            return False
        rows = sorted({index.row() for index in self.route_table.selectedIndexes()}) if selected else range(len(vessel.waypoints))
        if not rows:
            self.status_message.emit(tr("Select at least one route leg."))
            return False
        for row in rows:
            vessel.waypoints[row]["speed"] = speed
        self._load_vessel(self.vessel_list.currentRow())
        self._emit_change()
        return True

    @_editing_only
    def clear_route(self, checked=False, *, confirm=True):
        vessel = self._selected_vessel()
        if vessel is None:
            return False
        if vessel.waypoints and confirm and QtWidgets.QMessageBox.question(self, tr("Clear route"),
                tr("Remove all waypoints of the selected vessel? Its vessel settings and timed manoeuvres are kept.")) != QtWidgets.QMessageBox.StandardButton.Yes:
            return False
        self.cancel_route_preview()
        vessel.waypoints = []
        self._load_vessel(self.vessel_list.currentRow())
        self._emit_change()
        return True

    @_editing_only
    def add_waypoint(self, east=None, north=None, *, manoeuvre_policy=None):
        """Insert after the selected leg, or append when there is no selection."""
        vessel = self._selected_vessel()
        if vessel is None:
            return
        points = vessel.waypoints
        current = self.route_table.currentIndex()
        selected = current.isValid() and self.route_table.selectionModel().isSelected(current)
        position = current.row() + 1 if selected else len(points)
        previous = points[position - 1] if position else {"east": vessel.initial_state[0], "north": vessel.initial_state[2]}
        following = points[position] if position < len(points) else None
        speed = previous["speed"] if selected else self._route_speed_value()
        if speed is None or not self._prepare_waypoint_edit(vessel, manoeuvre_policy):
            return False
        if east is None:
            east = (previous["east"] + following["east"]) / 2 if following else previous["east"] + 100
        if north is None:
            north = (previous["north"] + following["north"]) / 2 if following else previous["north"]
        points.insert(position, {"east": float(east), "north": float(north), "speed": speed})
        self._load_vessel(self.vessel_list.currentRow())
        self.route_table.setCurrentCell(position, 0, QtCore.QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._emit_change()

    def _route_visibility_changed(self, *_):
        vessel = self._selected_vessel()
        self.route_visibility_changed.emit(self.route_visibility.currentData() or "selected",
                                           vessel.truth_id if vessel else "")

    @_editing_only
    def _route_end_changed(self, *_):
        if self._loading:
            return
        vessel = self._selected_vessel()
        if vessel is not None:
            vessel.route_end = self.route_end.currentData()
            self._emit_change()

    def _approve_manoeuvre_replacement(self, vessel, policy=None):
        if not vessel.manoeuvres:
            return True
        if policy is not None:
            return policy == "replace"
        dialog = QtWidgets.QMessageBox(self)
        dialog.setWindowTitle(tr("Timed manoeuvres"))
        prompt = (
            "Replace the direct velocity changes with a waypoint route? The scenario’s guided commands will remain scheduled."
            if timed_movement_controls(self._config, vessel.truth_id) else
            "This vessel uses timed manoeuvres. A waypoint route cannot preserve scheduled waits or exact times. Replace the timed programme with a new waypoint route? The programme is kept if you cancel."
        )
        dialog.setText(tr(prompt))
        replace = dialog.addButton(tr("Replace timed programme"), QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton(tr("Cancel"), QtWidgets.QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        return dialog.clickedButton() is replace

    def _refresh_motion_mode(self, vessel=None):
        vessel = self._selected_vessel() if vessel is None else vessel
        manoeuvres = vessel.manoeuvres if vessel else []
        controls = timed_movement_controls(self._config, vessel.truth_id) if vessel else ()
        scheduled = bool(manoeuvres or controls)
        has_waypoints = bool(vessel and vessel.waypoints)
        draft = bool(vessel and ((self._route_draft and self._route_draft["vessel"] == vessel.truth_id)
                    or (self._route_preview and self._route_preview["vessel"] == vessel.truth_id)
                    or self._pending_action == ("freehand_route", vessel.truth_id)))
        if draft:
            mode = "Waypoint route draft"
        elif has_waypoints:
            mode = "Waypoints and timed manoeuvres" if scheduled else "Waypoint route"
        else:
            mode = "Timed manoeuvres" if scheduled else "Free movement"
        self.route_mode_info.setText(tr(mode) if vessel else "")
        self.route_mode_info.setVisible(vessel is not None)
        initial = ""
        if vessel:
            _, east_velocity, _, north_velocity = vessel.initial_state
            speed = speed_from_mps(math.hypot(east_velocity, north_velocity), self._presentation["speed_unit"])
            initial = tr("Initial motion · {speed:.2f} {unit} · course {course}", speed=speed,
                         unit=self._presentation["speed_unit"], course=self._velocity_course(east_velocity, north_velocity))
            if vessel.birth_time > 0:
                initial += " · " + tr("Enters at {time:g} s", time=vessel.birth_time)
        self.route_initial_info.setText(initial)
        self.route_initial_info.setVisible(vessel is not None)
        info = ""
        if draft and manoeuvres:
            info = tr("The timed programme is retained until you confirm the route.")
        elif scheduled and not draft and not nominal_preview_supported(self._config):
            info = tr("Nominal preview unavailable.")
        tooltip = tr("Guided manoeuvres apply the scenario motion limits.") if controls else ""
        if has_waypoints and controls:
            tooltip += " " + tr("Waypoints guide the vessel until a timed command takes control.")
        self.manoeuvre_table.setToolTip(tooltip)
        self.route_programme_info.setText(info)
        self.route_programme_info.setVisible(bool(info))
        self._fill_manoeuvre_table(vessel.truth_id if vessel else None, manoeuvres, controls)
        self.manoeuvre_table.setVisible(scheduled and not draft)
        self.manoeuvre_add.setVisible(vessel is not None and not draft)
        self.manoeuvre_edit.setVisible(scheduled and not draft)
        self.manoeuvre_remove.setVisible(scheduled and not draft)
        self.route_table.setVisible(has_waypoints or draft)
        self.route_end_label.setVisible(has_waypoints or draft)
        self.route_end.setVisible(has_waypoints or draft)
        self.route_convert_button.setVisible(bool(manoeuvres) and not draft)
        self.route_restore_programme.setVisible(bool(vessel and vessel.truth_id in self._saved_timed_programmes and (draft or not manoeuvres)))
        self._update_route_controls()

    @staticmethod
    def _velocity_course(east, north):
        return f"{math.degrees(math.atan2(east, north)) % 360:.1f}°" if east or north else "—"

    def _fill_manoeuvre_table(self, vessel_id, manoeuvres, controls):
        rows = []
        for index, item in enumerate(manoeuvres):
            east, north = item["east_velocity"], item["north_velocity"]
            rows.append((item["time"], "Set velocity", math.hypot(east, north),
                         self._velocity_course(east, north), "", ("velocity", index)))
        indices = {id(event): index for index, event in enumerate(self._config.control_events)} if controls else {}
        for event in controls:
            action, tip = event["action"], ""
            if action == "stop":
                label, speed, course = "Stop", 0, "—"
                tip = tr("Reduce speed to zero while keeping the course at that instant.")
            elif action == "course":
                label, speed, course = "Set course", event.get("speed"), f"{event['heading_deg'] % 360:.1f}°"
                if speed is None:
                    speed = tr("Keep")
                    tip = tr("Keep the vessel speed at the instant of the manoeuvre.")
            else:
                label, speed, course = "Move to point", event.get("speed"), "—"
                position = format_position(event["east"], event["north"], self._origin(), "ENU",
                                           self._presentation["distance_unit"])
                arrival = tr("Stop on arrival" if event.get("stop_on_arrival", True) else "Continue on arrival")
                tip = tr("Target {position} · {arrival}", position=position, arrival=arrival)
                if speed is None:
                    speed = tr("Auto")
                    tip += "\n" + tr("Use the higher of the current speed and 5 m/s, subject to the speed limit.")
            rows.append((event["time"], label, speed, course, tip, ("control", indices[id(event)])))
        # Stable ties preserve the configured event order. Velocity changes
        # are applied before same-time guided controls by the world.
        rows.sort(key=lambda entry: entry[0])
        selected = self._selected_manoeuvre() if self._manoeuvre_table_vessel == vessel_id else None
        self._manoeuvre_table_vessel = vessel_id
        with QtCore.QSignalBlocker(self.manoeuvre_table):
            self.manoeuvre_table.setRowCount(0)
            self.manoeuvre_table.setRowCount(len(rows))
            for row, (time, label, speed, course, tip, locator) in enumerate(rows):
                if isinstance(speed, (int, float)):
                    speed = f"{speed_from_mps(speed, self._presentation['speed_unit']):.2f}"
                if time > self._config.duration:
                    tip = "\n".join(filter(None, (tip, tr("Scheduled after the end of the scenario."))))
                for column, value in enumerate((f"{time:g}", tr(label), speed, course)):
                    item = QtWidgets.QTableWidgetItem(value)
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                    if tip:
                        item.setToolTip(tip)
                    if column != 1:
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                    if column == 0:
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, locator)
                    self.manoeuvre_table.setItem(row, column, item)
                if locator == selected:
                    self.manoeuvre_table.setCurrentCell(row, 0)

    def _selected_manoeuvre(self):
        item = self.manoeuvre_table.item(self.manoeuvre_table.currentRow(), 0)
        return tuple(item.data(QtCore.Qt.ItemDataRole.UserRole)) if item is not None else None

    def _waypoint_drawing_active(self):
        return (self._route_draft is not None or self._route_preview is not None
                or bool(self._pending_action and self._pending_action[0] == "freehand_route"))

    def _can_edit_manoeuvres(self):
        return self._editing_enabled and self._selected_vessel() is not None and not self._waypoint_drawing_active()

    def _update_manoeuvre_actions(self, *_):
        editable = self._can_edit_manoeuvres()
        self.manoeuvre_add.setEnabled(editable)
        selected = editable and self._selected_manoeuvre() is not None
        self.manoeuvre_edit.setEnabled(selected)
        self.manoeuvre_remove.setEnabled(selected)

    @_editing_only
    def add_manoeuvre(self, checked=False):
        return self._edit_manoeuvre(None)

    @_editing_only
    def edit_manoeuvre(self, checked=False):
        locator = self._selected_manoeuvre()
        return self._edit_manoeuvre(locator) if locator is not None else False

    def _edit_manoeuvre(self, locator):
        if not self._can_edit_manoeuvres():
            return False
        self.commit_pending_edits()
        vessel = self._selected_vessel()
        record = None
        if locator is not None:
            kind, index = locator
            records = vessel.manoeuvres if kind == "velocity" else self._config.control_events
            record = records[index]
        dialog = TimedMovementDialog(vessel, self._presentation, record, parent=self)
        accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        change = dialog.record() if accepted else None
        dialog.deleteLater()
        if not accepted or not self._can_edit_manoeuvres() or self._selected_vessel() is not vessel:
            return False
        candidate = deepcopy(self._config)
        if locator is None:
            kind = "control" if "action" in change else "velocity"
        edited = candidate.vessels[self.vessel_list.currentRow()]
        records = edited.manoeuvres if kind == "velocity" else candidate.control_events
        if locator is None:
            index = len(records)
            records.append(change)
        else:
            records[index] = change
        if not self._commit_manoeuvre_configuration(candidate):
            return False
        for row in range(self.manoeuvre_table.rowCount()):
            if tuple(self.manoeuvre_table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole)) == (kind, index):
                self.manoeuvre_table.setCurrentCell(row, 0)
                break
        return True

    @_editing_only
    def remove_manoeuvre(self, checked=False):
        locator = self._selected_manoeuvre()
        if not self._can_edit_manoeuvres() or locator is None:
            return False
        candidate = deepcopy(self._config)
        kind, index = locator
        records = candidate.vessels[self.vessel_list.currentRow()].manoeuvres if kind == "velocity" else candidate.control_events
        del records[index]
        row = self.manoeuvre_table.currentRow()
        if not self._commit_manoeuvre_configuration(candidate):
            return False
        self.manoeuvre_table.setCurrentCell(min(row, self.manoeuvre_table.rowCount() - 1), 0)
        return True

    def _commit_manoeuvre_configuration(self, candidate):
        try:
            candidate.validate()
        except (ValueError, KeyError, TypeError) as error:
            QtWidgets.QMessageBox.warning(self, tr("Invalid manoeuvre"), tr(str(error)))
            return False
        self._config = candidate
        self._refresh_motion_mode()
        self._emit_change()
        return True

    def _update_route_controls(self, *_):
        vessel = self._selected_vessel()
        drawing = self._waypoint_drawing_active()
        self.route_confirmation.setVisible(drawing)
        points = self._route_preview.get("points", []) if self._route_preview else self._route_draft.get("points", []) if self._route_draft else []
        self.route_confirm.setEnabled(bool(points) and (self._route_preview is None or len(points) >= 2))
        self.route_simplification.setVisible(self.route_draw_mode.currentData() == "freehand" or self._route_preview is not None)
        for button in (self.route_add, self.route_remove, self.route_draw):
            button.setEnabled(vessel is not None and not drawing)
            button.setToolTip(tr("Confirm or cancel the route first.") if drawing else "")
        if not drawing:
            self.route_add.setToolTip(tr("Insert after the selected point, or append if none is selected."))
        self.route_draw_mode.setEnabled(not drawing)
        self.route_operation.setEnabled(not drawing)
        self.route_speed.setEnabled(vessel is not None and self._editing_enabled)
        self.route_apply_speed.setEnabled(vessel is not None and bool(vessel.waypoints) and not drawing and self._editing_enabled)
        self.route_clear.setEnabled(vessel is not None and (bool(vessel.waypoints) or drawing) and self._editing_enabled)
        self.route_table.setEnabled(vessel is not None and not drawing)
        self.route_end.setEnabled(vessel is not None and not drawing)
        self.route_vessel.setEnabled(not drawing)
        self._update_manoeuvre_actions()

    @_editing_only
    def restore_timed_programme(self, checked=False):
        vessel = self._selected_vessel()
        if vessel is None or vessel.truth_id not in self._saved_timed_programmes:
            return False
        programme = deepcopy(self._saved_timed_programmes[vessel.truth_id])
        if vessel.waypoints and not vessel.manoeuvres:
            if QtWidgets.QMessageBox.question(self, tr("Restore timed programme"), tr("Replace the current waypoint route with the retained timed programme?")) != QtWidgets.QMessageBox.StandardButton.Yes:
                return False
        self.cancel_route_preview()
        if vessel.waypoints and not vessel.manoeuvres:
            vessel.waypoints = []
            vessel.manoeuvres = programme
            self._emit_change()
        self._load_vessel(self.vessel_list.currentRow())
        return True

    @_editing_only
    def request_route_drawing(self, checked=False):
        if self.route_draw_mode.currentData() == "freehand":
            return self.request_freehand_route()
        return self.begin_route_drawing()

    def _prepare_waypoint_edit(self, vessel, policy=None):
        if (self._route_draft is not None or self._route_preview is not None
                or bool(self._pending_action and self._pending_action[0] == "freehand_route")):
            self.status_message.emit(tr("Confirm or cancel the route first."))
            return False
        if not self._approve_manoeuvre_replacement(vessel, policy):
            return False
        if vessel.manoeuvres:
            self._saved_timed_programmes[vessel.truth_id] = deepcopy(vessel.manoeuvres)
            vessel.manoeuvres = []
        return True

    @_editing_only
    def begin_route_drawing(self, checked=False, *, operation=None, manoeuvre_policy=None):
        """Stage a visible route transaction; no model changes before confirmation."""
        vessel = self._selected_vessel()
        if vessel is None or not self._approve_manoeuvre_replacement(vessel, manoeuvre_policy):
            return False
        self.cancel_route_preview()
        operation = operation or self.route_operation.currentData()
        if operation not in {"continue", "replace"}:
            raise ValueError("Choose continue or replace for a route draft.")
        self._route_draft = {"vessel": vessel.truth_id, "operation": operation, "points": [], "cursor": None,
                             "existing": deepcopy(vessel.waypoints), "remove_manoeuvres": bool(vessel.manoeuvres)}
        if vessel.manoeuvres:
            self._saved_timed_programmes[vessel.truth_id] = deepcopy(vessel.manoeuvres)
        self._pending_action = ("route_draw", vessel.truth_id)
        self._input_errors.add("route_draft")
        self.map_mode_requested.emit("route_draw")
        self.status_message.emit(tr("Click to add points; Enter or Confirm route applies them. Escape cancels the whole draft."))
        self._emit_route_draft_preview()
        self._refresh_motion_mode(vessel)
        self._update_status()
        return True

    def _emit_route_draft_preview(self):
        if self._route_draft is None:
            return
        draft = self._route_draft
        prefix = [(point["east"], point["north"]) for point in draft["existing"]] if draft["operation"] == "continue" else []
        self.route_drawing_preview_changed.emit(prefix+draft["points"], draft["cursor"])
        self._update_route_controls()

    @_editing_only
    def handle_route_cursor(self, east, north):
        if self._route_draft is not None:
            self._route_draft["cursor"] = (float(east), float(north))
            self._emit_route_draft_preview()

    @_editing_only
    def finish_route_drawing(self, checked=False):
        if self._route_preview is not None:
            return self.apply_drawn_route()
        draft = self._route_draft
        if draft is None or not draft["points"]:
            return False
        vessel = next((v for v in self._config.vessels if v.truth_id == draft["vessel"]), None)
        if vessel is None:
            self.cancel_route_preview()
            return False
        speed = self._route_speed_value()
        if speed is None:
            return False
        prefix = draft["existing"] if draft["operation"] == "continue" else []
        vessel.waypoints = prefix+[{"east": east, "north": north, "speed": speed} for east, north in draft["points"]]
        if draft["remove_manoeuvres"]:
            vessel.manoeuvres = []
        self.cancel_route_preview()
        self._load_vessel(self.vessel_list.currentRow())
        self._emit_change()
        return True

    @_editing_only
    def request_freehand_route(self):
        vessel = self._selected_vessel()
        if vessel is not None and self._approve_manoeuvre_replacement(vessel):
            self.cancel_route_preview()
            self._route_replace_manoeuvres = bool(vessel.manoeuvres)
            if vessel.manoeuvres:
                self._saved_timed_programmes[vessel.truth_id] = deepcopy(vessel.manoeuvres)
            self._pending_action = ("freehand_route", vessel.truth_id)
            self._input_errors.add("route_draft")
            self.map_mode_requested.emit("route_freehand")
            self.status_message.emit(tr("Drag with the left button to draw a route. Review the simplified preview before applying it."))
            self._refresh_motion_mode(vessel)
            self._update_status()
            return True
        return False

    @_editing_only
    def handle_freehand_route(self, points):
        if not self._pending_action or self._pending_action[0] != "freehand_route":
            return
        self._route_preview = {"vessel": self._pending_action[1], "raw": list(points),
                               "operation": self.route_operation.currentData(),
                               "remove_manoeuvres": getattr(self, "_route_replace_manoeuvres", False)}
        self._pending_action = None
        self._input_errors.add("route_draft")
        raw = self._route_preview["raw"]
        if raw:
            self._route_slider_max_m = max(20.0, math.hypot(max(p[0] for p in raw)-min(p[0] for p in raw),
                                                         max(p[1] for p in raw)-min(p[1] for p in raw))*.1)
        self._resimplify_route()

    @_editing_only
    def _route_slider_changed(self, value):
        tolerance_m = value/1000*self._route_slider_max_m
        with QtCore.QSignalBlocker(self.route_tolerance):
            self.route_tolerance.setValue(distance_from_meters(tolerance_m, self._presentation["distance_unit"]))
        self._resimplify_route()

    def _resimplify_route(self, *_):
        if self._route_preview is not None:
            tolerance = distance_to_meters(self.route_tolerance.value(), self._presentation["distance_unit"])
            points = simplify_route(self._route_preview["raw"], tolerance)
            self._route_preview["points"] = points
            self.route_preview_changed.emit(points)
            with QtCore.QSignalBlocker(self.route_tolerance_slider):
                self.route_tolerance_slider.setValue(min(1000, round(tolerance/self._route_slider_max_m*1000)))
            self.route_simplification_info.setText(tr("{value:.3g} {unit} · {original} original points → {simplified} preview points",
                value=self.route_tolerance.value(), unit=self._presentation["distance_unit"], original=len(self._route_preview["raw"]), simplified=len(points)))
            self.status_message.emit(tr("Route preview: {original} points simplified to {simplified}.",
                                        original=len(self._route_preview["raw"]), simplified=len(points)))
            self._update_route_controls()

    @_editing_only
    def apply_drawn_route(self):
        if not self._route_preview or len(self._route_preview.get("points", [])) < 2:
            return False
        vessel = next((v for v in self._config.vessels if v.truth_id == self._route_preview["vessel"]), None)
        if vessel is None:
            self.cancel_route_preview()
            return False
        speed = self._route_speed_value()
        if speed is None:
            return False
        prefix = vessel.waypoints if self._route_preview.get("operation") == "continue" else []
        vessel.waypoints = prefix+[{"east": east, "north": north, "speed": speed} for east, north in self._route_preview["points"]]
        if self._route_preview.get("remove_manoeuvres"):
            vessel.manoeuvres = []
        self.cancel_route_preview()
        self._load_vessel(self.vessel_list.currentRow())
        self._emit_change()
        return True

    def cancel_route_preview(self):
        active = self._route_preview is not None or self._route_draft is not None
        self._route_preview = None
        self._route_draft = None
        self._input_errors.discard("route_draft")
        if self._pending_action and self._pending_action[0] in {"freehand_route", "route_draw"}:
            self._pending_action = None
            active = True
        if active:
            self.map_mode_requested.emit("select")
        self.route_preview_cleared.emit()
        if hasattr(self, "status_label"):
            self._update_status()
            self._refresh_motion_mode()

    def set_display_aliases(self, enabled=True, aliases=None):
        if aliases is not None:
            self._aliases = aliases
        self._display_aliases = bool(enabled)
        self._refresh_lists()

    def _vessel_label(self, vessel):
        return self._aliases.vessel(vessel.truth_id, getattr(vessel, "display_name", "")) if self._display_aliases else vessel.truth_id

    @_editing_only
    def generate_seed(self):
        import secrets
        value = secrets.randbits(32)
        if value == int(self.seed.value()):
            value = (value+1) % 2**32
        self.seed.setValue(value)

    def set_editable_selection(self, selection):
        available = editable_positions(self._config)
        self._editable_selection = sorted({tuple(value) for value in selection} & available.keys())
        self.clipboard_changed.emit()

    def _copyable_selection(self):
        selected = set(self._editable_selection) & editable_positions(self._config).keys()
        # A complete vessel already contains its waypoints.
        values = [(kind, identifier) for kind, identifier in selected
                  if kind != "waypoint" or ("vessel", identifier.rsplit(":", 1)[0]) not in selected]
        return sorted(values, key=lambda value: (value[0], value[1].rsplit(":", 1)[0],
                      int(value[1].rsplit(":", 1)[1])) if value[0] == "waypoint" else (value[0], value[1], -1))

    @property
    def can_copy_selection(self):
        return self._editing_enabled and self.isEnabled() and bool(self._copyable_selection())

    @property
    def can_paste_selection(self):
        if not self._editing_enabled or not self.isEnabled():
            return False
        vessels = {vessel.truth_id for vessel in self._config.vessels}
        return any(item["kind"] != "waypoint" or item["owner"] in vessels
                   for item in self._object_clipboard)

    def copy_editable_selection(self):
        """Copy prepared objects inside this scenario, independently of text copy."""
        if not self.can_copy_selection:
            return False
        self.commit_pending_edits()
        copied = []
        for kind, identifier in self._copyable_selection():
            if kind == "sensor":
                value = next(sensor for sensor in self._config.sensors if sensor.source_id == identifier)
            elif kind == "vessel":
                value = next(vessel for vessel in self._config.vessels if vessel.truth_id == identifier)
            elif kind == "annotation":
                value = next(item for item in self._config.annotations if item["id"] == identifier)
            else:
                owner, index = identifier.rsplit(":", 1)
                value = next(vessel for vessel in self._config.vessels if vessel.truth_id == owner).waypoints[int(index)]
            item = {"kind": kind, "value": deepcopy(value)}
            if kind == "waypoint":
                item["owner"] = owner
            if kind == "vessel" and identifier in self._saved_timed_programmes:
                item["programme"] = deepcopy(self._saved_timed_programmes[identifier])
            copied.append(item)
        self._object_clipboard = copied
        self.clipboard_changed.emit()
        return bool(copied)

    @_editing_only
    def paste_editable_selection(self):
        """Paste one independent selection with the existing scenario undo stack."""
        if not self.can_paste_selection:
            return []
        self.commit_pending_edits()
        self.cancel_drawing()
        selected = []
        waypoint_owners = {}
        for item in self._object_clipboard:
            kind, value = item["kind"], item["value"]
            if kind == "sensor":
                identifier = self._append_sensor_copy(value)
            elif kind == "vessel":
                identifier = self._append_vessel_copy(value)
                if "programme" in item:
                    self._saved_timed_programmes[identifier] = deepcopy(item["programme"])
            elif kind == "annotation":
                duplicate = deepcopy(value)
                duplicate["id"] = str(uuid4())
                duplicate["label"] = _next_copy_name(value.get("label") or tr(value["kind"].capitalize()),
                    (item.get("label") or tr(item["kind"].capitalize()) for item in self._config.annotations))
                self._config.annotations.append(duplicate)
                identifier = duplicate["id"]
            else:
                vessel = next((v for v in self._config.vessels if v.truth_id == item["owner"]), None)
                if vessel is None:
                    continue
                if vessel.truth_id not in waypoint_owners:
                    waypoint_owners[vessel.truth_id] = self._prepare_waypoint_edit(vessel)
                if not waypoint_owners[vessel.truth_id]:
                    continue
                vessel.waypoints.append(deepcopy(value))
                identifier = f"{vessel.truth_id}:{len(vessel.waypoints)-1}"
            selected.append((kind, identifier))
        if not selected:
            return []
        self._route_speed_vessel = None
        self._refresh_lists()
        self.select_object(*selected[0])
        self.set_editable_selection(selected)
        self._emit_change()
        self.editable_selection_changed.emit(list(self._editable_selection))
        return selected

    @_editing_only
    def apply_group_translation(self, selection, east_delta, north_delta):
        self.commit_pending_edits()
        candidate = deepcopy(self._config)
        translate_editable(candidate, selection, east_delta, north_delta)
        candidate.validate()
        self._config = candidate
        self._refresh_lists()
        self._emit_change()

    @_editing_only
    def delete_editable_selection(self, selection=None, *, confirm=True):
        values = {tuple(value) for value in (self._editable_selection if selection is None else selection)}
        values &= editable_positions(self._config).keys()
        if not values:
            return False
        if confirm and len(values) > 1 and QtWidgets.QMessageBox.question(self, tr("Remove selected objects"),
                tr("Remove {count} editable objects?", count=len(values))) != QtWidgets.QMessageBox.StandardButton.Yes:
            return False
        self._config.sensors = [sensor for sensor in self._config.sensors if ("sensor", sensor.source_id) not in values]
        self._config.vessels = [vessel for vessel in self._config.vessels if ("vessel", vessel.truth_id) not in values]
        for vessel in self._config.vessels:
            vessel.waypoints = [point for index, point in enumerate(vessel.waypoints)
                                if ("waypoint", f"{vessel.truth_id}:{index}") not in values]
        self._config.annotations = [item for item in self._config.annotations if ("annotation", item["id"]) not in values]
        self._editable_selection = []
        self.editable_selection_changed.emit([])
        self._refresh_lists()
        self._emit_change()
        return True

    @_editing_only
    def remove_waypoint(self):
        if self._route_draft is not None or self._route_preview is not None:
            self.status_message.emit(tr("Confirm or cancel the route first."))
            return
        vessel = self._selected_vessel()
        row = self.route_table.currentRow()
        if vessel is not None and 0 <= row < len(getattr(vessel, "waypoints", [])):
            vessel.waypoints.pop(row)
            self._load_vessel(self.vessel_list.currentRow())
            self._emit_change()

    @_editing_only
    def request_placement(self, kind):
        item = self._selected_sensor() if kind == "sensor" else self._selected_vessel()
        if item is None:
            self.status_message.emit(tr("Select a sensor or vessel first."))
            return
        identifier = item.source_id if kind == "sensor" else item.truth_id
        self._pending_action = (kind, identifier)
        self.map_mode_requested.emit(f"place_{kind}")
        self.status_message.emit(tr("Click the map to place the selected object."))

    @_editing_only
    def handle_map_click(self, east: float, north: float):
        if self._pending_action is None:
            return
        kind, identifier = self._pending_action
        if kind == "route_draw" and self._route_draft is not None:
            point = (float(east), float(north))
            if not self._route_draft["points"] or self._route_draft["points"][-1] != point:
                self._route_draft["points"].append(point)
            self._route_draft["cursor"] = None
            self._emit_route_draft_preview()
        elif kind == "annotation":
            self._annotation_draft.add(east, north)
            self._emit_annotation_preview()
            if self._annotation_draft.kind == "point":
                self.finish_annotation()
        else:
            self.handle_map_drag(kind, identifier, east, north)
            self._pending_action = None
            self.map_mode_requested.emit("select")

    @_editing_only
    def handle_map_drag(self, kind: str, identifier: str, east: float, north: float):
        if kind == "sensor":
            for sensor in self._config.sensors:
                if sensor.source_id == identifier:
                    sensor.east, sensor.north = float(east), float(north)
                    self.select_object(kind, identifier)
                    self._load_sensor(self.sensor_list.currentRow())
                    break
        elif kind == "vessel":
            for vessel in self._config.vessels:
                if vessel.truth_id == identifier:
                    vessel.initial_state[0], vessel.initial_state[2] = float(east), float(north)
                    self.select_object(kind, identifier)
                    self._load_vessel(self.vessel_list.currentRow())
                    break
        elif kind == "waypoint":
            vessel_id, index = identifier.rsplit(":", 1)
            for vessel in self._config.vessels:
                if vessel.truth_id == vessel_id and 0 <= int(index) < len(getattr(vessel, "waypoints", [])):
                    vessel.waypoints[int(index)].update(east=float(east), north=float(north))
                    self.select_object("vessel", vessel_id)
                    self._load_vessel(self.vessel_list.currentRow())
                    self.route_table.setCurrentCell(int(index), 0)
                    break
        elif kind == "annotation":
            for annotation in getattr(self._config, "annotations", []):
                if annotation["id"] == identifier and annotation["points"]:
                    delta_e, delta_n = east - annotation["points"][0][0], north - annotation["points"][0][1]
                    annotation["points"] = [[x + delta_e, y + delta_n] for x, y in annotation["points"]]
                    break
        self._emit_change()

    def select_object(self, kind, identifier):
        """Select data without changing the active editor page or tool."""
        if kind == "sensor":
            for index, sensor in enumerate(self._config.sensors):
                if sensor.source_id == identifier:
                    self.sensor_list.setCurrentRow(index)
                    break
        elif kind == "vessel":
            for index, vessel in enumerate(self._config.vessels):
                if vessel.truth_id == identifier:
                    self.vessel_list.setCurrentRow(index)
                    break
        elif kind == "waypoint":
            vessel_id, index = identifier.rsplit(":", 1)
            self.select_object("vessel", vessel_id)
            if 0 <= int(index) < self.route_table.rowCount():
                self.route_table.setCurrentCell(int(index), 0)
        elif kind == "annotation":
            for row in range(self.annotation_list.count()):
                if self.annotation_list.item(row).data(QtCore.Qt.ItemDataRole.UserRole) == identifier:
                    self.annotation_list.setCurrentRow(row)
                    break

    @_editing_only
    def request_annotation(self, kind):
        self._annotation_draft.start(kind)
        if kind == "circle":
            with QtCore.QSignalBlocker(self.annotation_radius):
                self.annotation_radius.setValue(0)
        self._pending_action = ("annotation", "")
        self.map_mode_requested.emit(f"annotation_{kind}")
        self._emit_annotation_preview()
        self.status_message.emit(tr("Left click adds points; right click or Enter confirms. Escape cancels."))

    def _emit_annotation_preview(self):
        preview = self._annotation_draft.preview()
        if preview:
            self.annotation_preview_changed.emit(preview["kind"], preview["points"], preview["cursor"], preview["radius_m"])

    @_editing_only
    def handle_annotation_cursor(self, east, north):
        if not self._annotation_draft.active:
            return
        self._annotation_draft.move(east, north)
        if self._annotation_draft.kind == "circle" and self._annotation_draft.radius_m is not None:
            with QtCore.QSignalBlocker(self.annotation_radius):
                self.annotation_radius.setValue(distance_from_meters(self._annotation_draft.radius_m, self._presentation["distance_unit"]))
        self._emit_annotation_preview()

    @_editing_only
    def _annotation_radius_changed(self, *_):
        if self._loading or self._annotation_draft.kind != "circle":
            return
        self._annotation_draft.set_radius(distance_to_meters(self.annotation_radius.value(), self._presentation["distance_unit"]))
        self._emit_annotation_preview()

    @_editing_only
    def finish_annotation(self):
        try:
            annotation = self._annotation_draft.finish(self.annotation_label.text())
        except ValueError as error:
            self.status_message.emit(tr(str(error)))
            return
        if annotation is None:
            return
        self._config.annotations = [*getattr(self._config, "annotations", []), annotation]
        self.cancel_drawing()
        self._refresh_lists()
        self._emit_change()

    def cancel_drawing(self):
        self.cancel_route_preview()
        self._annotation_draft.cancel()
        self._pending_action = None
        self.annotation_preview_cleared.emit()
        self.map_mode_requested.emit("select")

    @_editing_only
    def remove_annotation(self):
        row = self.annotation_list.currentRow()
        annotations = getattr(self._config, "annotations", [])
        if 0 <= row < len(annotations):
            annotations.pop(row)
            self._refresh_lists()
            self._emit_change()

    @_editing_only
    def delete_annotation(self, identifier):
        for index, annotation in enumerate(self._config.annotations):
            if annotation["id"] == identifier:
                self._config.annotations.pop(index)
                self._refresh_lists()
                self._emit_change()
                return True
        return False

    @_editing_only
    def delete_selected(self):
        if self._pending_action is not None:
            return
        actions = {"Sensors": self.remove_sensor, "Vessels": self.remove_vessel,
                   "Routes": self.remove_waypoint, "Annotations": self.remove_annotation}
        for key, action in actions.items():
            if self.tabs.currentIndex() == self.page_index(key):
                action()
                break

    @_editing_only
    def new_scenario(self):
        self.cancel_drawing()
        config = ScenarioConfig(name=tr("New scenario"), vessels=[], sensors=[], map_settings={"kind": "iberia"},
                                origin_latitude=self._config.origin_latitude, origin_longitude=self._config.origin_longitude,
                                origin_height=self._config.origin_height)
        self.set_configuration(config)
        # Preserve the empty map transform. The first creation or save freezes
        # its visible geographic centre; ordinary panning never changes it.
        self._origin_confirmed = False
        self._emit_change()
        return self.configuration

    @_editing_only
    def confirm_origin(self, latitude, longitude, height=0.0):
        if self._origin_confirmed or self._config.sensors or self._config.vessels or self._config.annotations:
            raise ValueError(tr("The origin can only be selected for an empty new scenario."))
        candidate = deepcopy(self._config)
        candidate.origin_latitude = float(latitude)
        candidate.origin_longitude = float(longitude)
        candidate.origin_height = float(height)
        candidate.validate()
        self._config = candidate
        self._origin_confirmed = True
        self._refresh_lists()
        self._emit_change()
        return True

    @_editing_only
    def duplicate_scenario(self):
        config = self.configuration
        config.name = f"{config.name} · {tr('copy')}"
        self.set_configuration(config)
        self._emit_change()
        return self.configuration

    @_editing_only
    def open_scenario(self, path=None):
        if path is None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, tr("Open scenario"), str(self.catalog.open_directory), tr("Scenario JSON (*.json)"))
        if not path:
            return None
        config = ScenarioConfig.load_scenario(path)
        self.set_configuration(config)
        self.current_path = Path(path).resolve()
        self.catalog.add_recent(self.current_path)
        self._emit_change()
        return config

    def save_scenario(self, path=None, *, overwrite=False):
        if not self.ensure_local_reference():
            return None
        if path is None:
            name = self.current_path.name if self.current_path else "scenario.json"
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, tr("Save scenario as"), str(self.catalog.ensure_directory("own") / name), tr("Scenario JSON (*.json)"))
            overwrite = True
        if not path:
            return None
        destination = self.catalog.save_path(path)
        if destination.exists() and not overwrite:
            raise FileExistsError(tr("The destination already exists. Choose another path or explicitly allow replacement."))
        self.get_configuration().save_scenario(destination)
        self.current_path = destination
        self.catalog.add_recent(destination)
        self.undo_stack.setClean()
        return destination

    def set_editing_enabled(self, enabled):
        previous = self._editing_enabled
        self._editing_enabled = bool(enabled)
        if previous == self._editing_enabled:
            return
        if not enabled:
            self.cancel_drawing()
        set_form_editable(self, bool(enabled))
        if enabled:
            self._restore_locked_view()
        else:
            self.status_label.setText(tr("Read only · simulation active"))
        self._refresh_origin_status()

    def set_execution_state(self, state):
        """Apply the product's state without creating a second state machine."""
        if state not in {"prepared", "running", "paused", "finished"}:
            raise ValueError("Unknown simulator editing state.")
        enabled = state in {"prepared", "finished"}
        self.set_editing_enabled(enabled)

    def _annotation_selected(self, row):
        if not self._loading and row >= 0:
            item = self.annotation_list.item(row)
            self.selection_requested.emit("annotation", item.data(QtCore.Qt.ItemDataRole.UserRole))

    def _restore_locked_view(self):
        path = self.current_path
        confirmed = self._origin_confirmed
        self.set_configuration(self._config, force=True, preserve_history=True)
        self._origin_confirmed = confirmed
        self.current_path = path
        self._refresh_origin_status()

    def _position_entry(self, layout, kind):
        container = QtWidgets.QWidget()
        entry_layout = QtWidgets.QVBoxLayout(container)
        entry_layout.setContentsMargins(0, 0, 0, 0)
        form = QtWidgets.QFormLayout()
        choice = QtWidgets.QComboBox()
        choice.addItems(COORDINATE_FORMATS)
        choice.setCurrentText(self._presentation["coordinate_format"])
        field = QtWidgets.QLineEdit()
        field.setObjectName(f"editor{kind.title()}Position")
        self._row(form, "Coordinate format", choice)
        self._row(form, "Position", field)
        entry_layout.addLayout(form)
        entry_layout.addWidget(self._button("Apply position", lambda: self.apply_position(kind)))
        layout.addWidget(container)
        self._position_groups[kind] = container
        choice.currentTextChanged.connect(lambda value: self._change_position_format(kind, value))
        return choice, field

    def _origin(self):
        return (self._config.origin_latitude, self._config.origin_longitude, self._config.origin_height)

    def _refresh_position_entry(self, kind):
        entry = getattr(self, f"{kind}_position", None)
        if entry is None:
            return
        choice, field = entry
        item = self._selected_sensor() if kind == "sensor" else self._selected_vessel()
        if item is None:
            field.clear()
            return
        east, north = (item.east, item.north) if kind == "sensor" else (item.initial_state[0], item.initial_state[2])
        self._set_position_text(kind, (east, north), choice.currentText(), self._presentation["distance_unit"], pending=False)

    def _set_position_text(self, kind, position, coordinate_format, unit, *, pending):
        choice, field = getattr(self, f"{kind}_position")
        text = format_position(*position, self._origin(), coordinate_format, unit)
        with QtCore.QSignalBlocker(choice):
            choice.setCurrentText(coordinate_format)
        field.setText(text)
        field.setProperty("positionTextBaseline", text)
        field.setProperty("positionSI", tuple(position))
        field.setProperty("positionFormat", coordinate_format)
        field.setProperty("positionUnit", unit)
        field.setProperty("pendingPosition", bool(pending))
        field.setToolTip(tr("ENU origin: WGS84 {latitude:.7f}°, {longitude:.7f}°, height {height:g} m. Values in {unit}.",
                            latitude=self._origin()[0], longitude=self._origin()[1], height=self._origin()[2], unit=unit)
                         if coordinate_format == "ENU" else coordinate_format)

    def _position_input(self, kind):
        choice, field = getattr(self, f"{kind}_position")
        if field.text() == field.property("positionTextBaseline") and field.property("positionSI") is not None:
            return tuple(field.property("positionSI"))
        return parse_position(field.text(), self._origin(), field.property("positionFormat") or choice.currentText(),
                              field.property("positionUnit") or self._presentation["distance_unit"])

    def _capture_position_entry(self, kind):
        choice, field = getattr(self, f"{kind}_position")
        state = {"text": field.text(), "format": field.property("positionFormat") or choice.currentText(),
                 "unit": field.property("positionUnit") or self._presentation["distance_unit"],
                 "pending": bool(field.property("pendingPosition")) or field.text() != field.property("positionTextBaseline")}
        try:
            state["position"] = self._position_input(kind)
        except (ValueError, TypeError):
            state["position"] = None
        return state

    def _restore_position_entry(self, kind, state, coordinate_format, unit):
        choice, field = getattr(self, f"{kind}_position")
        if state["position"] is not None:
            self._set_position_text(kind, state["position"], coordinate_format, unit, pending=state["pending"])
            return
        with QtCore.QSignalBlocker(choice):
            choice.setCurrentText(state["format"])
        field.setText(state["text"])
        field.setProperty("positionTextBaseline", None)
        field.setProperty("positionSI", None)
        field.setProperty("positionFormat", state["format"])
        field.setProperty("positionUnit", state["unit"])
        field.setProperty("pendingPosition", True)
        field.setToolTip(tr("Pending position in {format} ({unit}); correct it before transforming. Its text has been retained.", format=state["format"], unit=state["unit"]))

    def _change_position_format(self, kind, value):
        if self._loading:
            return
        state = self._capture_position_entry(kind)
        self._restore_position_entry(kind, state, value, self._presentation["distance_unit"])

    @_editing_only
    def apply_position(self, kind):
        choice, field = getattr(self, f"{kind}_position")
        try:
            east, north = self._position_input(kind)
            item = self._selected_sensor() if kind == "sensor" else self._selected_vessel()
            if item is None:
                return False
            self.handle_map_drag(kind, item.source_id if kind == "sensor" else item.truth_id, east, north)
            return True
        except (ValueError, TypeError) as error:
            self.status_message.emit(tr("Invalid position") + ": " + str(error))
            field.setToolTip(str(error))
            return False

    def set_presentation(self, preferences):
        """Change display/input units without mutating any scientific values."""
        position_states = {kind: self._capture_position_entry(kind) for kind in ("sensor", "vessel")}
        self.commit_pending_edits()
        values = {key: preferences.get(key, self._presentation[key]) for key in self._presentation}
        values["coordinate_format"] = display_coordinate_format(values["coordinate_format"])
        if values["distance_unit"] not in {"m", "km", "NM"} or values["speed_unit"] not in {"m/s", "kt"}:
            raise ValueError("Unsupported presentation units.")
        tolerance_m = distance_to_meters(self.route_tolerance.value(), self._presentation["distance_unit"])
        route_speed_mps = self._route_speed_mps()
        change_coordinate_format = values["coordinate_format"] != self._presentation["coordinate_format"]
        self._presentation = values
        self._set_route_speed(route_speed_mps)
        with QtCore.QSignalBlocker(self.route_tolerance):
            self.route_tolerance.setRange(0, distance_from_meters(100000, values["distance_unit"]))
            self.route_tolerance.setValue(distance_from_meters(tolerance_m, values["distance_unit"]))
            self.route_tolerance.setSuffix(" "+values["distance_unit"])
        if self._annotation_draft.kind == "circle" and self._annotation_draft.radius_m is not None:
            with QtCore.QSignalBlocker(self.annotation_radius):
                self.annotation_radius.setValue(distance_from_meters(self._annotation_draft.radius_m, values["distance_unit"]))
        for widget, limits in (
            (self.sensor_fields["max_range_m"], (0.001, 1e6)),
            (self.sensor_fields["range_std_m"], (0.000001, 100000)),
            (self.sensor_fields["position_std_m"], (0.000001, 100000))):
            with QtCore.QSignalBlocker(widget):
                widget.setDecimals(9)
                widget.setRange(*(distance_from_meters(item, values["distance_unit"]) for item in limits))
        with QtCore.QSignalBlocker(self.vessel_speed):
            self.vessel_speed.setDecimals(9)
            self.vessel_speed.set_nonnegative_finite_range()
        self._load_sensor(self.sensor_list.currentRow())
        self._load_vessel(self.vessel_list.currentRow())
        for kind, state in position_states.items():
            coordinate_format = values["coordinate_format"] if change_coordinate_format else state["format"]
            self._restore_position_entry(kind, state, coordinate_format, values["distance_unit"])
        self._refresh_unit_labels()

    def _refresh_unit_labels(self):
        distance, speed = self._presentation["distance_unit"], self._presentation["speed_unit"]
        for key, title in (("max_range_m", "Range"), ("range_std_m", "Range error σ"), ("position_std_m", "Position error σ")):
            self._sensor_labels[key].setText(f"{tr(title)} ({distance})")
        for widget, title, unit in ((self.vessel_speed, "Speed", speed),):
            self._vessel_labels[widget].setText(f"{tr(title)} ({unit})")
        self.vessel_speed.setToolTip(tr("Initial speed. A route or manoeuvre at time zero takes precedence."))
        self.vector_edit_button.setToolTip(tr("Set the initial speed and course without moving the vessel."))
        self.route_table.setHorizontalHeaderLabels([tr("Point"), f"{tr('East')} ({distance})", f"{tr('North')} ({distance})", f"{tr('Speed')} ({speed})"])
        self.route_table.horizontalHeaderItem(3).setToolTip(f"{tr('Leg speed')} ({speed})")
        self.manoeuvre_table.setHorizontalHeaderLabels(
            [f"{tr('Time')} (s)", tr("Change"), f"{tr('Speed')} ({speed})", tr("Course (°)")])
        self.manoeuvre_table.horizontalHeaderItem(3).setToolTip(tr("Courses are measured clockwise from true north."))
        self.annotation_form.labelForField(self.annotation_radius).setText(f"{tr('Radius')} ({distance})")

    def retranslate_ui(self, *_):
        for widget, key in self._text_bindings:
            widget.setText(tr(key))
        self.route_apply_all_action.setText(tr("Apply speed to entire route"))
        self.route_apply_selected_action.setText(tr("Apply speed to selected legs"))
        self.vessel_ais_class.setPlaceholderText(tr("Experimental AIS timing"))
        retranslate_ais_equipment(self.vessel_ais_class)
        for index, key in enumerate(self.PAGE_KEYS):
            self.tabs.setTabText(index, tr(key))
        for table in (self.blackout_table, self.delay_table, self.route_table):
            table.setHorizontalHeaderLabels([tr(key) for key in table.property("translationHeaders")])
        for index in range(self.vessel_class.count()):
            self.vessel_class.setItemText(index, tr(self.vessel_class.itemData(index)))
        for combo, keys in ((self.route_visibility, ("All routes", "Selected route", "Hide routes")),
                            (self.route_end, ("Stop", "Continue straight", "Repeat route"))):
            for index, key in enumerate(keys):
                combo.setItemText(index, tr(key))
        self.route_exact_toggle.setText(tr("Advanced exact value"))
        for index, key in enumerate(("Replace existing route", "Continue existing route")):
            self.route_operation.setItemText(index, tr(key))
        for index, key in enumerate(("Successive points", "Freehand stroke")):
            self.route_draw_mode.setItemText(index, tr(key))
        for index in range(self.vessel_navigation.count()):
            self.vessel_navigation.setItemText(index, tr(self.vessel_navigation.itemData(index).replace("_", " ").capitalize()))
        self.sensor_profile.setItemText(0, tr("No profile selected"))
        self._profile_selected()
        self.sensor_fields["heading_deg"].setToolTip(tr("Sector centre, in degrees clockwise from true North 0°."))
        self.sensor_fields["fov_deg"].setToolTip(tr("Angular coverage centred on the sensor heading. Geometry does not guarantee a detection."))
        self.sensor_fields["max_range_m"].setToolTip(tr("Maximum geometric observation distance from the sensor."))
        seed_help = tr("Repeats the same random realization with the same complete scenario. It does not move configured objects.")
        self.seed.setToolTip(seed_help)
        self.generate_seed_button.setToolTip(seed_help)
        self.sensor_fields["enabled"].setToolTip(tr("Unavailable sources do not generate reports."))
        self.vessel_navigation.setToolTip(tr("Declared status can change Class A reporting intervals. Vessel movement is configured separately."))
        self.vessel_mmsi.setToolTip(tr(MMSI_HELP))
        self.vessel_fixed_cadence.setToolTip(tr(FIXED_AIS_HELP))
        self.annotation_hint.setToolTip(tr("For a circle, click its centre, move to set the radius, then right click or press Enter."))
        for key, help_text in {
            "loss_probability": "Probability (%) that the source misses an eligible observation.",
            "channel_loss_probability": "Probability (%) that a generated report is lost before reception.",
            "classification_accuracy": "Probability (0–1) that the simulated classifier reports the correct class.",
            "classification_confidence": "Score (0–1) supplied with the EO/IR class. It is separate from class accuracy.",
            "bearing_std_deg": "Standard deviation of the simulated bearing error, in degrees.",
            "range_std_m": "Standard deviation of the simulated range error in the displayed distance unit.",
            "position_std_m": "Standard deviation of the simulated position error in the displayed distance unit.",
            "name": "Display name of this simulated source.",
            "offset": "Simulated time of the first scheduled observation.",
            "send_delay": "Wait between observation and transmission, in simulated seconds.",
            "delay": "Configured travel time from transmission to complete reception, in simulated seconds.",
            "delay_jitter": "Uniform variation ± this value around delivery delay, clipped at zero seconds.",
        }.items():
            self.sensor_fields[key].setToolTip(tr(help_text))
        self._refresh_sensor_period_label()
        self.vessel_noise.setToolTip(tr("Random acceleration in simulated free motion. Routes, guided motion and the tracking model use separate rules."))
        self._refresh_sensor_sector()
        self._refresh_unit_labels()
        self._refresh_motion_mode()
        if getattr(self, "_seed_changed_value", None) is not None:
            self.seed_status.setText(tr("Seed changed: {seed}. Object positions are unchanged.", seed=self._seed_changed_value))
        if self._route_preview is not None:
            self._resimplify_route()
        self._update_status()
        if not self._editing_enabled:
            set_form_editable(self, False)
