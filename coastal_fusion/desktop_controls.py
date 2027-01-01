"""One current preference model; ordinary controls only affect presentation."""
from __future__ import annotations
import copy
import json
from PySide6 import QtCore, QtWidgets
from .geographic_formats import COORDINATE_FORMATS, display_coordinate_format
from .i18n import register_translations, settings, tr, translate_widget_tree

DEFAULT_PRESENTATION = {
    "layers": {name: True for name in ("coast", "grid", "geographic_labels", "sensors", "observations", "tracks",
        "radar", "ais", "eoir", "candidates", "confirmed", "predictions", "history", "velocity", "measurements", "annotations")},
    "label_fields": ["number", "speed", "course"], "vector_seconds": 60.,
    "observation_history_seconds": 30., "observation_history_count": 150,
    "track_history_seconds": 120., "track_history_count": 60, "track_history_interval": 1,
    "symbol_size": 11., "show_legend": True, "measurement_units": "NM",
    "distance_unit": "NM", "speed_unit": "kt", "coordinate_format": "WGS84",
    "map_style": "dark", "geographic_background": "iberia", "eoir_history_count": 5,
    "status_filters": [], "source_filters": [],
    "label_offsets": {}, "evaluation_mode": False,
}
DEFAULT_PRESENTATION["layers"].update(coverage=True, truth=False)
PREFERENCE_CHOICES = {"distance_unit": ("m", "km", "NM"), "speed_unit": ("m/s", "kt"),
    "coordinate_format": COORDINATE_FORMATS, "map_style": ("dark", "muted")}
LAYER_TITLES = {"grid": "Grid", "geographic_labels": "Geographic labels", "observations": "Observation history",
    "history": "Estimated track history", "velocity": "Velocity vectors", "annotations": "Annotations"}


def default_presentation():
    return copy.deepcopy(DEFAULT_PRESENTATION)


def _ordinary_values(values):
    result = {}
    for key, choices in PREFERENCE_CHOICES.items():
        if values.get(key) in choices:
            result[key] = values[key]
    if isinstance(values.get("show_legend"), bool):
        result["show_legend"] = values["show_legend"]
    interval = values.get("track_history_interval")
    if type(interval) is int and 1 <= interval <= 10:
        result["track_history_interval"] = interval
    result["layers"] = {key: value for key, value in values.get("layers", {}).items()
                        if key in LAYER_TITLES and isinstance(value, bool)}
    return result


def load_presentation():
    result = default_presentation()
    try:
        stored = json.loads(settings().value("presentationCurrent", "{}"))
        if stored.get("format") == 1:
            values = _ordinary_values(stored.get("values", {}))
            result["layers"].update(values.pop("layers", {}))
            result.update(values)
    except (ValueError, TypeError, AttributeError):
        pass
    result["measurement_units"] = result["distance_unit"]
    return result


def save_presentation(preferences):
    settings().setValue("presentationCurrent", json.dumps({"format": 1, "values": _ordinary_values(preferences)}, allow_nan=False))


class PresentationDialog(QtWidgets.QDialog):
    changed = QtCore.Signal(dict)

    def __init__(self, preferences, parent=None):
        super().__init__(parent)
        self.preferences = copy.deepcopy(preferences)
        self.preferences["coordinate_format"] = display_coordinate_format(self.preferences.get("coordinate_format"))
        self.setWindowTitle("Presentation preferences")
        self.resize(430, 400)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        for key, label, attribute in (("distance_unit", "Distance units", "units"), ("speed_unit", "Speed units", "speed_units"),
                                      ("coordinate_format", "Coordinate format", "coordinate_formats"), ("map_style", "Map style", "map_style")):
            control = QtWidgets.QComboBox()
            for value in PREFERENCE_CHOICES[key]:
                control.addItem(tr(value) if key == "map_style" else value, value)
            control.setCurrentIndex(max(0, control.findData(self.preferences[key])))
            control.currentIndexChanged.connect(lambda _, name=key, widget=control: self._set(name, widget.currentData()))
            setattr(self, attribute, control)
            form.addRow(label, control)
        self.track_history_interval = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.track_history_interval.setRange(1, 10)
        self.track_history_interval.setPageStep(1)
        self.track_history_interval.setTickInterval(1)
        self.track_history_interval.setTickPosition(QtWidgets.QSlider.TickPosition.TicksBelow)
        self.track_history_interval.setAccessibleName(tr("Trajectory detail"))
        self.track_history_interval.setToolTip(
            "At 1 s, show every published point in the visible history. Larger intervals draw fewer points.")
        self.track_history_interval.setValue(self.preferences.get("track_history_interval", 1))
        self.track_history_value = QtWidgets.QLabel(f"{self.track_history_interval.value()} s")
        self.track_history_value.setProperty("dynamic_text", True)
        self.track_history_value.setMinimumWidth(self.track_history_value.fontMetrics().horizontalAdvance("10 s"))
        self.track_history_interval.valueChanged.connect(self._set_track_history_interval)
        detail = QtWidgets.QHBoxLayout()
        detail.addWidget(self.track_history_interval, 1)
        detail.addWidget(self.track_history_value)
        form.addRow("Trajectory detail", detail)
        self.legend = QtWidgets.QCheckBox("Show legend")
        self.legend.setChecked(self.preferences["show_legend"])
        self.legend.toggled.connect(lambda checked: self._set("show_legend", checked))
        form.addRow(self.legend)
        layers = QtWidgets.QGroupBox("Layers")
        grid = QtWidgets.QGridLayout(layers)
        self.layer_checks = {}
        for index, (key, title) in enumerate(LAYER_TITLES.items()):
            check = QtWidgets.QCheckBox(title)
            check.setChecked(self.preferences["layers"].get(key, True))
            check.toggled.connect(lambda checked, name=key: self._layer(name, checked))
            grid.addWidget(check, index//2, index%2)
            self.layer_checks[key] = check
        layout.addWidget(layers)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.accept)
        layout.addWidget(buttons)
        translate_widget_tree(self)

    def _set_track_history_interval(self, value):
        self.track_history_value.setText(f"{value} s")
        self._set("track_history_interval", value)

    def _set(self, key, value):
        self.preferences[key] = value
        if key == "distance_unit":
            self.preferences["measurement_units"] = value
        self.changed.emit(copy.deepcopy(self.preferences))

    def _layer(self, key, value):
        self.preferences["layers"][key] = value
        self.changed.emit(copy.deepcopy(self.preferences))


register_translations({
    "Presentation preferences": "Preferencias de presentación", "Distance units": "Unidades de distancia",
    "Speed units": "Unidades de velocidad", "Coordinate format": "Formato de coordenadas", "Map style": "Estilo del mapa",
    "Show legend": "Mostrar leyenda", "Layers": "Capas", "Grid": "Cuadrícula", "Geographic labels": "Etiquetas geográficas",
    "Track history": "Historial de trazas", "Velocity vectors": "Vectores de velocidad", "Annotations": "Anotaciones",
    "Observations": "Observaciones", "dark": "Oscuro", "muted": "Atenuado", "Close": "Cerrar",
    "Observation history": "Historial de observaciones",
    "Estimated track history": "Historial de posiciones estimadas",
    "Trajectory detail": "Detalle de trayectoria",
    "At 1 s, show every published point in the visible history. Larger intervals draw fewer points.":
        "A 1 s se muestran todos los puntos publicados del historial visible. Los intervalos mayores dibujan menos puntos.",
})
