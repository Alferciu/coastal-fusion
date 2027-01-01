"""Explicit WGS84 scenario origin and an advisory local-plane diagnostic."""

from functools import lru_cache

import numpy as np
from PySide6 import QtCore, QtWidgets

from .geographic_formats import local_plane_distances, parse_wgs84
from .i18n import register_translations, signals, tr, translate_widget_tree


register_translations({
    "Scenario origin": "Origen del escenario",
    "Select the scenario origin": "Selecciona el origen del escenario",
    "Enter WGS84 latitude and longitude or select a point on the map, then confirm.":
        "Introduce latitud y longitud WGS84 o selecciona un punto en el mapa y confirma.",
    "WGS84 latitude; longitude": "WGS84 latitud; longitud",
    "Select on map": "Seleccionar en el mapa",
    "Confirm origin": "Confirmar origen",
    "The selected point becomes ENU (0, 0). Navigation never changes it.":
        "El punto seleccionado será ENU (0, 0). La navegación no lo modifica.",
    "Origin latitude must be between -89 and 89 degrees.":
        "La latitud del origen debe estar entre -89 y 89 grados.",
    "Selected origin: {latitude:.9f}°, {longitude:.9f}°":
        "Origen seleccionado: {latitude:.9f}°, {longitude:.9f}°",
    "Select a WGS84 origin before creating objects.":
        "Selecciona un origen WGS84 antes de crear objetos.",
})


class ScenarioOriginDialog(QtWidgets.QDialog):
    """The user must enter or pick a point; no default location is accepted."""

    pick_map_requested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("scenarioOriginDialog")
        self.setWindowTitle("Scenario origin")
        self.setModal(False)
        self.setMinimumWidth(430)
        layout = QtWidgets.QVBoxLayout(self)
        instruction = QtWidgets.QLabel("Enter WGS84 latitude and longitude or select a point on the map, then confirm.")
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        self.position_edit = QtWidgets.QLineEdit()
        self.position_edit.setObjectName("scenarioOriginWgs84")
        self.position_edit.setPlaceholderText("37.580000000; -0.983000000")
        self.position_edit.setToolTip("WGS84 latitude; longitude")
        layout.addWidget(self.position_edit)
        self.preview = QtWidgets.QLabel()
        self.preview.setProperty('dynamic_text', True)
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        note = QtWidgets.QLabel("The selected point becomes ENU (0, 0). Navigation never changes it.")
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QHBoxLayout()
        self.map_button = QtWidgets.QPushButton("Select on map")
        self.map_button.clicked.connect(lambda checked=False: self.pick_map_requested.emit())
        buttons.addWidget(self.map_button)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        self.confirm_button = QtWidgets.QPushButton("Confirm origin")
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self.confirm_button)
        layout.addLayout(buttons)
        self.position_edit.textChanged.connect(self._preview_origin)
        signals.language_changed.connect(self.retranslate)
        self.retranslate()

    def retranslate(self, *_):
        translate_widget_tree(self)
        self._preview_origin()

    def origin(self):
        latitude, longitude = parse_wgs84(self.position_edit.text())
        if not -89 <= latitude <= 89:
            raise ValueError("Origin latitude must be between -89 and 89 degrees.")
        return float(latitude), float(longitude), 0.0

    def _preview_origin(self, *_):
        try:
            latitude, longitude, _ = self.origin()
            self.preview.setText(tr("Selected origin: {latitude:.9f}°, {longitude:.9f}°", latitude=latitude, longitude=longitude))
            self.preview.setStyleSheet("")
            self.confirm_button.setEnabled(True)
        except ValueError as error:
            self.preview.setText(tr(str(error)) if self.position_edit.text().strip() else tr("Select the scenario origin"))
            self.preview.setStyleSheet("color: #ffbd69")
            self.confirm_button.setEnabled(False)

    def set_map_position(self, latitude, longitude):
        self.position_edit.setText(f"{float(latitude):.12f}; {float(longitude):.12f}")

    def accept(self):
        try:
            self.origin()
        except ValueError:
            self._preview_origin()
            return
        super().accept()


def scenario_geometry_diagnostic(configuration):
    """Initial positions and prepared waypoints, not a future-motion guarantee.

    The warning criterion is a declared project sensitivity check: the planar
    distance discrepancy reaches the smallest enabled kinematic sensor sigma.
    It is advisory, not a physical maximum radius, a statistical error bound,
    an algorithm change or a validation of terrain/propagation.
    """
    sensors = tuple((float(source.east), float(source.north)) for source in configuration.sensors)
    points = tuple(sorted({(0., 0.), *sensors,
        *((float(vessel.initial_state[0]), float(vessel.initial_state[2])) for vessel in configuration.vessels),
        *((float(point["east"]), float(point["north"])) for vessel in configuration.vessels for point in vessel.waypoints)}))
    sigmas = tuple(source.position_std_m if source.kind == "ais" else source.range_std_m
                   for source in configuration.sensors if source.enabled and source.kind in {"radar", "ais"})
    origin = (configuration.origin_latitude, configuration.origin_longitude, configuration.origin_height)
    return dict(_geometry_diagnostic(points, sensors, tuple(map(float, sigmas)), tuple(map(float, origin))))


@lru_cache(maxsize=16)
def _geometry_diagnostic(points, sensors, sigmas, origin):
    anchors = tuple(sorted({(0., 0.), *sensors}))
    pairs = [(start, end) for start in anchors for end in points if start != end]
    if not pairs:
        return {"max_error_m": 0., "planar_m": 0., "surface_m": 0.,
                "sigma_m": min(sigmas) if sigmas else None, "warning": False, "points": len(points)}
    starts, ends = zip(*pairs)
    planar, surface = local_plane_distances(starts, ends, origin)
    differences = np.abs(planar-surface)
    index = int(np.argmax(differences))
    discrepancy = float(differences[index])
    sigma = min(sigmas) if sigmas else None
    return {"max_error_m": discrepancy, "planar_m": float(planar[index]), "surface_m": float(surface[index]),
            "sigma_m": sigma, "warning": sigma is not None and discrepancy >= sigma,
            "points": len(points)}
