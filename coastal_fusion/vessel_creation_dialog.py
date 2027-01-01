"""One vessel form shared by exact placement and optional vector drawing."""

from __future__ import annotations

import math
from copy import deepcopy
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from .config import VesselConfig
from .editor_controls import MMSI_HELP, populate_ais_equipment, retranslate_ais_equipment
from .i18n import register_translations, signals, tr, translate_widget_tree
from .geographic_formats import COORDINATE_FORMATS, display_coordinate_format, format_position, parse_position
from .numeric_controls import PrecisionDoubleSpinBox
from .presentation_units import distance_to_meters, distance_from_meters, speed_from_mps, speed_to_mps

register_translations({
    "Initial simulated speed; no vessel-class limit is imposed.": "Velocidad inicial simulada; no se impone un límite por clase de embarcación.",
})


class VesselCreationDialog(QtWidgets.QDialog):
    position_requested = QtCore.Signal(object)
    vector_requested = QtCore.Signal(object)
    vessel_submitted = QtCore.Signal(object)

    def __init__(self, preferences, *, speed=0.0, heading=0.0, classification="Small boat", origin=(0.0, 0.0, 0.0), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create simulated vessel")
        self._error = ""
        self.setModal(False)
        self.preferences = dict(preferences)
        self.origin = tuple(origin)
        self._position_format = "ENU"
        self._position_baseline = None
        self.awaiting_position = False
        self.placement_vessel = None
        outer = QtWidgets.QVBoxLayout(self)
        self.form_scroll = QtWidgets.QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_content = QtWidgets.QWidget()
        layout = self._form_layout = QtWidgets.QFormLayout(self.form_content)
        layout.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form_scroll.setWidget(self.form_content)
        outer.addWidget(self.form_scroll)
        self.display_name = QtWidgets.QLineEdit()
        layout.addRow("Vessel name", self.display_name)
        unit = self.preferences.get("distance_unit", "NM")
        self.east = PrecisionDoubleSpinBox()
        self.north = PrecisionDoubleSpinBox()
        for widget in (self.east, self.north):
            widget.setRange(-1e8, 1e8)
            widget.setSuffix(" " + unit)
            widget.setProperty('dynamic_tooltip', True)
        layout.addRow("East position ({unit})", self.east)
        layout.addRow("North position ({unit})", self.north)
        for widget in (self.east, self.north):
            layout.labelForField(widget).setProperty('dynamic_text', True)
        self.coordinate_format = QtWidgets.QComboBox()
        self.coordinate_format.addItems(COORDINATE_FORMATS)
        self.coordinate_format.setCurrentText("ENU")
        layout.addRow("Coordinate format", self.coordinate_format)
        self.geographic_position = QtWidgets.QLineEdit()
        layout.addRow("Position", self.geographic_position)
        layout.setRowVisible(self.geographic_position, False)
        self.coordinate_format.currentTextChanged.connect(self._change_position_format)
        self.pick_button = QtWidgets.QPushButton("Place vessel on map")
        self.pick_button.clicked.connect(self._pick_position)
        layout.addRow(self.pick_button)
        self.vector_button = QtWidgets.QPushButton("Draw initial velocity")
        self.vector_button.clicked.connect(self._pick_vector)
        layout.addRow(self.vector_button)
        self.speed = PrecisionDoubleSpinBox()
        self.speed.set_nonnegative_finite_range()
        self.speed.setValue(speed_from_mps(speed, self.preferences.get("speed_unit", "kt")))
        self.speed.setProperty("siBaseline", float(speed))
        self.speed.setProperty("displayBaseline", self.speed.value())
        self.speed.setSuffix(" " + self.preferences.get("speed_unit", "kt"))
        layout.addRow("Initial speed", self.speed)
        self.heading = PrecisionDoubleSpinBox(display_decimals=0)
        self.heading.setRange(0, 359.999999999)
        self.heading.setValue(heading)
        self.heading.setSuffix(" °")
        layout.addRow("Initial course", self.heading)
        self.vessel_class = QtWidgets.QComboBox()
        for value in ("Small boat", "Large ship"):
            self.vessel_class.addItem(value, value)
        self.vessel_class.setCurrentIndex(max(0, self.vessel_class.findData(classification)))
        layout.addRow("Vessel class", self.vessel_class)
        self.ais_equipment = QtWidgets.QComboBox()
        populate_ais_equipment(self.ais_equipment)
        self.ais_equipment.setCurrentIndex(self.ais_equipment.findData("B_CS"))
        layout.addRow("AIS equipment", self.ais_equipment)
        self.navigation_status = QtWidgets.QComboBox()
        for value in ("under_way", "at_anchor", "moored", "not_under_command", "restricted_manoeuvrability", "constrained_draught", "aground", "fishing", "sailing"):
            self.navigation_status.addItem(value.replace("_", " ").capitalize(), value)
        self.navigation_status.setToolTip("Declared status can change Class A reporting intervals. Vessel movement is configured separately.")
        layout.addRow("Navigation status", self.navigation_status)
        self.identity = QtWidgets.QLineEdit(str(224000000 + int(uuid4().hex[:6], 16) % 999999))
        self.identity.setMaxLength(9)
        self.identity.setToolTip(MMSI_HELP)
        layout.addRow("MMSI", self.identity)
        self.error_label = QtWidgets.QLabel()
        self.error_label.setProperty('dynamic_text', True)
        self.error_label.setWordWrap(True)
        layout.addRow(self.error_label)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Create vessel")
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("Cancel")
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.set_map_position(0, 0, show_form=False)
        self.coordinate_format.setCurrentText(display_coordinate_format(self.preferences.get("coordinate_format")))
        self.pick_button.setToolTip("Uses the entered speed and course. Click once to place the vessel; Escape cancels.")
        self.speed.setToolTip("Initial simulated speed; no vessel-class limit is imposed.")
        signals.language_changed.connect(self.retranslate)
        self.retranslate()
        available = self.screen().availableGeometry()
        self.resize(min(available.width(), self.fontMetrics().horizontalAdvance("M" * 55)),
                    min(round(available.height() * .85), self.form_content.sizeHint().height() + self.buttons.sizeHint().height() + 40))

    def retranslate(self, *_):
        translate_widget_tree(self)
        unit = self.preferences.get("distance_unit", "NM")
        for key, widget in (("East position ({unit})", self.east), ("North position ({unit})", self.north)):
            self._form_layout.labelForField(widget).setText(tr(key, unit=unit))
            widget.setToolTip(tr("ENU origin: WGS84 {latitude:.7f}°, {longitude:.7f}°, height {height:g} m. Values in {unit}.",
                                 latitude=self.origin[0], longitude=self.origin[1], height=self.origin[2], unit=unit))
        retranslate_ais_equipment(self.ais_equipment)
        self.show_error(self._error)

    def _pick_position(self):
        self.show_error("")
        try:
            self.position_requested.emit(self.vessel_configuration())
        except ValueError as error:
            self.show_error(error)

    def _pick_vector(self):
        """Emit the same form draft; the map tool changes only its initial vector."""
        self.show_error("")
        try:
            self.vector_requested.emit(self.vessel_configuration())
        except ValueError as error:
            self.show_error(error)

    def _position_values(self):
        if self._position_format != "ENU":
            text = self.geographic_position.text()
            if self._position_baseline is not None and text == self._position_baseline[0]:
                return self._position_baseline[1:]
            return parse_position(text, self.origin, self._position_format)
        unit = self.preferences.get("distance_unit", "NM")
        values = []
        for widget in (self.east, self.north):
            widget.interpretText()
            baseline = widget.property("siBaseline")
            values.append(float(baseline) if baseline is not None and widget.value() == widget.property("displayBaseline")
                          else distance_to_meters(widget.value(), unit))
        return tuple(values)

    def _change_position_format(self, value):
        try:
            east, north = self._position_values()
        except ValueError as error:
            with QtCore.QSignalBlocker(self.coordinate_format):
                self.coordinate_format.setCurrentText(self._position_format)
            self.show_error(error)
            return
        self._position_format = value
        self.set_map_position(east, north, show_form=False)
        form = self._form_layout
        form.setRowVisible(self.east, value == "ENU")
        form.setRowVisible(self.north, value == "ENU")
        form.setRowVisible(self.geographic_position, value != "ENU")
        self.error_label.clear()

    def begin_map_placement(self, vessel):
        self.placement_vessel = deepcopy(vessel)
        self.awaiting_position = True
        self.hide()

    def set_map_position(self, east, north, *, show_form=True):
        unit = self.preferences.get("distance_unit", "NM")
        self.east.setValue(distance_from_meters(float(east), unit))
        self.north.setValue(distance_from_meters(float(north), unit))
        for widget, value in ((self.east, east), (self.north, north)):
            widget.setProperty("siBaseline", float(value))
            widget.setProperty("displayBaseline", widget.value())
        if self._position_format != "ENU":
            text = format_position(float(east), float(north), self.origin, self._position_format)
            self.geographic_position.setText(text)
            self._position_baseline = (text, float(east), float(north))
        self.awaiting_position = False
        if show_form:
            self.show()
            self.raise_()
            self.activateWindow()

    def vessel_configuration(self):
        for widget in (self.east, self.north, self.speed, self.heading):
            widget.interpretText()
        east, north = self._position_values()
        def si_value(widget, conversion):
            if widget.value() == widget.property("displayBaseline") and widget.property("siBaseline") is not None:
                return float(widget.property("siBaseline"))
            return conversion(widget.value())
        speed = si_value(self.speed, lambda value: speed_to_mps(value, self.preferences.get("speed_unit", "kt")))
        course = math.radians(self.heading.value())
        return VesselConfig(
            truth_id="vessel-" + uuid4().hex[:8],
            initial_state=[east, speed * math.sin(course), north, speed * math.cos(course)],
            identity=self.identity.text().strip(), classification=self.vessel_class.currentData(),
            display_name=self.display_name.text().strip(),
            ais_class=self.ais_equipment.currentData(), navigation_status=self.navigation_status.currentData(),
        )

    def _submit(self):
        self.show_error("")
        try:
            self.vessel_submitted.emit(self.vessel_configuration())
        except ValueError as error:
            self.show_error(error)

    def show_error(self, message):
        self._error = str(message)
        self.error_label.setText(tr(self._error))


register_translations({
    "Draw initial velocity": "Dibujar velocidad inicial",
    "ENU origin: WGS84 {latitude:.7f}°, {longitude:.7f}°, height {height:g} m. Values in {unit}.": "Origen ENU: WGS84 {latitude:.7f}°, {longitude:.7f}°, altura {height:g} m. Valores en {unit}.",
    "Uses the entered speed and course. Click once to place the vessel; Escape cancels.": "Utiliza la velocidad y el rumbo introducidos. Un clic coloca la embarcación; Escape cancela.",
    "Vessel name": "Nombre de la embarcación",
    "Place vessel on map": "Colocar embarcación en el mapa",
    "Initial speed": "Velocidad sobre el fondo (SOG)", "Initial course": "Rumbo sobre el fondo (COG)", "Vessel class": "Clase",
    "AIS equipment": "Equipo AIS", "Navigation status": "Estado de navegación",
    "Class A": "Clase A", "Class B SO": "Clase B SO", "Class B CS": "Clase B CS", "No AIS": "Sin AIS",
    "Under way": "En navegación", "At anchor": "Fondeado", "Moored": "Amarrado", "Not under command": "Sin gobierno",
    "Restricted manoeuvrability": "Maniobrabilidad restringida", "Constrained draught": "Restringido por calado", "Aground": "Varado", "Fishing": "Pescando", "Sailing": "A vela",
    "East position ({unit})": "Posición Este ({unit})", "North position ({unit})": "Posición Norte ({unit})",
    "Create vessel": "Crear embarcación",
    "Creates simulated reality, not an estimated filter track. Enter coordinates and press Create vessel, or choose Place vessel on map and click once.":
        "Crea una embarcación simulada, no una traza estimada del filtro. Introduce las coordenadas y pulsa Crear embarcación, o elige Colocar embarcación en el mapa y haz un clic.",
})
