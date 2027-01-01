"""Edit the existing direct and guided movement records from the Routes tab."""

import math
import sys

from PySide6 import QtWidgets

from .i18n import register_translations, tr
from .numeric_controls import PrecisionDoubleSpinBox
from .presentation_units import distance_from_meters, distance_to_meters, speed_from_mps, speed_to_mps


register_translations({
    "Add manoeuvre…": "Añadir maniobra…",
    "Edit manoeuvre…": "Editar maniobra…",
    "Remove manoeuvre": "Eliminar maniobra",
    "Apply": "Aplicar",
    "Manoeuvre type": "Tipo de maniobra",
    "Guided course": "Rumbo guiado",
    "Direct velocity": "Velocidad directa",
    "Simulated time (s)": "Tiempo simulado (s)",
    "Keep speed at the manoeuvre time": "Mantener la velocidad al iniciar la maniobra",
    "Use automatic approach speed": "Usar velocidad de aproximación automática",
    "Automatic approach uses the higher of the current speed and 5 m/s, subject to the scenario limit.":
        "La aproximación usa la mayor entre la velocidad actual y 5 m/s, con el límite del escenario.",
    "Direct velocity is available on vessels without waypoint routes.":
        "La velocidad directa está disponible en embarcaciones sin ruta por puntos de paso.",
    "Invalid manoeuvre": "Maniobra no válida",
})


class TimedMovementDialog(QtWidgets.QDialog):
    """Keep edits local until the caller validates and applies the record."""

    def __init__(self, vessel, presentation, record=None, *, parent=None):
        super().__init__(parent)
        self.setObjectName("timedMovementDialog")
        self.setWindowTitle(tr("Add manoeuvre…" if record is None else "Edit manoeuvre…"))
        self._original = {} if record is None else record.copy()
        self._vessel_id = vessel.truth_id
        self._speed_unit = presentation["speed_unit"]
        self._distance_unit = presentation["distance_unit"]
        east, east_velocity, north, north_velocity = vessel.initial_state
        east_velocity = self._original.get("east_velocity", east_velocity)
        north_velocity = self._original.get("north_velocity", north_velocity)
        self._original_speed = self._original.get("speed", math.hypot(east_velocity, north_velocity))
        heading = math.degrees(math.atan2(east_velocity, north_velocity))
        self._original_heading = self._original.get("heading_deg", heading)
        self._baseline = {}
        self._form = QtWidgets.QFormLayout(self)
        self._form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self.action = QtWidgets.QComboBox()
        for key, value in (("Guided course", "course"), ("Stop", "stop"),
                           ("Move to point", "target"), ("Direct velocity", "velocity")):
            self.action.addItem(tr(key), value)
        if vessel.waypoints:
            item = self.action.model().item(self.action.findData("velocity"))
            item.setEnabled(False)
            item.setToolTip(tr("Direct velocity is available on vessels without waypoint routes."))
        if record is not None:
            self.action.setCurrentIndex(self.action.findData(record.get("action", "velocity")))
            self.action.setEnabled(False)
        self._form.addRow(tr("Manoeuvre type"), self.action)
        self.time = self._number(self._original.get("time", vessel.birth_time), display_decimals=3)
        self._form.addRow(tr("Simulated time (s)"), self.time)
        self.heading = self._number(self._original_heading % 360, maximum=360, suffix="°")
        self._form.addRow(tr("Course (° true)"), self.heading)
        self.speed = self._number(speed_from_mps(self._original_speed, self._speed_unit), suffix=self._speed_unit)
        self._form.addRow(tr("Speed"), self.speed)
        self.keep_speed = QtWidgets.QCheckBox()
        self.keep_speed.setChecked("speed" not in self._original)
        self._form.addRow(self.keep_speed)
        self.east = self._number(distance_from_meters(self._original.get("east", east), self._distance_unit),
                                signed=True, suffix=self._distance_unit, display_decimals=6)
        self.north = self._number(distance_from_meters(self._original.get("north", north), self._distance_unit),
                                 signed=True, suffix=self._distance_unit, display_decimals=6)
        self._form.addRow(tr("East"), self.east)
        self._form.addRow(tr("North"), self.north)
        self.stop_on_arrival = QtWidgets.QCheckBox(tr("Stop on arrival"))
        self.stop_on_arrival.setChecked(self._original.get("stop_on_arrival", True))
        self._form.addRow(self.stop_on_arrival)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText(tr("Apply"))
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._form.addRow(buttons)
        self.action.currentIndexChanged.connect(self._fields_changed)
        self.keep_speed.toggled.connect(self._fields_changed)
        self._fields_changed()

    def _number(self, value, *, signed=False, maximum=None, suffix="", display_decimals=2):
        spin = PrecisionDoubleSpinBox(display_decimals=display_decimals)
        spin.set_nonnegative_finite_range()
        if signed:
            spin.setMinimum(-sys.float_info.max)
        if maximum is not None:
            spin.setMaximum(maximum)
        if suffix:
            spin.setSuffix(" " + suffix)
        spin.setKeyboardTracking(False)
        spin.setValue(value)
        self._baseline[spin] = spin.value()
        return spin

    def _fields_changed(self, *_):
        action = self.action.currentData()
        target, guided = action == "target", action in {"course", "target"}
        self.keep_speed.setText(tr("Use automatic approach speed" if target else "Keep speed at the manoeuvre time"))
        self.keep_speed.setToolTip(tr("Automatic approach uses the higher of the current speed and 5 m/s, subject to the scenario limit.") if target else "")
        self._form.setRowVisible(self.keep_speed, guided)
        self._form.setRowVisible(self.speed, action == "velocity" or (guided and not self.keep_speed.isChecked()))
        self._form.setRowVisible(self.heading, action in {"course", "velocity"})
        for field in (self.east, self.north, self.stop_on_arrival):
            self._form.setRowVisible(field, target)

    def _number_value(self, widget, original, convert=float):
        widget.interpretText()
        value = widget.value()
        return original if original is not None and value == self._baseline[widget] else convert(value)

    def record(self):
        """Return the record using the engine's original units and data type."""
        action = self.action.currentData()
        result = self._original.copy()
        result["time"] = self._number_value(self.time, result.get("time"))
        heading = self._number_value(self.heading, self._original_heading, lambda value: value % 360)
        speed = self._number_value(self.speed, self._original_speed,
                                   lambda value: speed_to_mps(value, self._speed_unit))
        if action == "velocity":
            if not self._original or (heading, speed) != (self._original_heading, self._original_speed):
                angle = math.radians(heading)
                result.update(east_velocity=speed * math.sin(angle), north_velocity=speed * math.cos(angle))
            return result
        result.update(action=action, vessel_id=self._vessel_id)
        if action == "course":
            result["heading_deg"] = heading
        elif action == "target":
            to_meters = lambda value: distance_to_meters(value, self._distance_unit)
            result["east"] = self._number_value(self.east, result.get("east"), to_meters)
            result["north"] = self._number_value(self.north, result.get("north"), to_meters)
            if not self._original or "stop_on_arrival" in result or not self.stop_on_arrival.isChecked():
                result["stop_on_arrival"] = self.stop_on_arrival.isChecked()
        if action in {"course", "target"}:
            if self.keep_speed.isChecked():
                result.pop("speed", None)
            else:
                result["speed"] = speed
        return result
