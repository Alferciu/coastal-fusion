"""Technical settings and an explicit JSON draft over one applied scenario."""

from copy import deepcopy
import json

from PySide6 import QtCore, QtGui, QtWidgets

from .config import ScenarioConfig
from .i18n import register_translations, signals, tr
from .presentation_units import distance_from_meters, distance_to_meters, speed_from_mps, speed_to_mps
from .scenario_catalog import ScenarioCatalog
from .numeric_controls import PrecisionDoubleSpinBox
from .editor_controls import set_form_editable


INITIAL_VELOCITY_HELP = (
    "Standard deviation per velocity component at initiation. A larger value admits a wider range of speeds."
)
EOIR_GATE_HELP = (
    "Dimensionless threshold for matching an EO/IR bearing. It accounts for the uncertainty of the bearing and the track."
)
SWEEP_LIMIT_HELP = "Cumulative radar sweeps since the last incorporated position. Each radar uses its own observation period."
AIS_LOST_HELP = (
    "Maximum AIS grace period after three expected intervals, in seconds. LOST lasts at most one expected interval. "
    "A complete, admissible report received by the deadline can still recover the track."
)
DROP_DISPLAY_HELP = "How many seconds the DROP marker stays on the map after a track is deleted."

TECHNICAL_HELP = {
    "fusion_period": "Time between published positions and evaluations, in seconds.",
    "fusion_start": "Time of the first publication, in seconds from the start of the scenario.",
    "truth_step": "Time step of the simulated motion, in seconds.",
    "tracking.process_noise": "How much the filter allows the motion to depart from constant velocity. Higher values admit larger changes.",
    "tracking.gate": "Matches observations to compatible tracks using predicted position and the uncertainty of the track and measurement.",
    "tracking.confirmation_hits": "Number of valid kinematic updates from distinct observation instants required to confirm a track.",
    "tracking.timeout": "Lifetime in seconds for radar contributions whose observation period is unknown.",
    "tracking.radar_prediction_sweeps": SWEEP_LIMIT_HELP,
    "tracking.radar_lost_sweeps": SWEEP_LIMIT_HELP,
    "tracking.radar_drop_sweeps": SWEEP_LIMIT_HELP,
    "tracking.ais_lost_max_seconds": AIS_LOST_HELP,
    "tracking.drop_display_seconds": DROP_DISPLAY_HELP,
    "tracking.initial_velocity_std": INITIAL_VELOCITY_HELP,
    "tracking.eoir_gate": EOIR_GATE_HELP,
    "metrics.p": "Exponent used to combine distances and penalties in GOSPA.",
    "metrics.cutoff": "GOSPA distance limit. More distant positions are treated as unmatched.",
}


TRANSLATIONS = {
    "Scientific parameters for the next execution.": "Parámetros científicos para la siguiente ejecución.",
    "Technical settings": "Parámetros técnicos",
    "Advanced settings": "Configuración avanzada",
    "Configure sources, vessels, duration and geography in Scenario editor. These technical settings and JSON use the same applied scenario.": "Configura las fuentes, embarcaciones, duración y geografía en el Editor de escenarios. Estos parámetros técnicos y el JSON utilizan el mismo escenario aplicado.",
    "Fusion start (s)": "Primer ciclo de fusión (s)",
    "Truth integration step (s)": "Paso de integración de la realidad simulada (s)",
    "Tracking process noise (SI)": "Ruido del proceso de seguimiento (SI)",
    "Association gate": "Puerta de asociación",
    "EO/IR association gate": "Puerta de asociación EO/IR",
    "Initial velocity uncertainty": "Incertidumbre inicial de velocidad",
    INITIAL_VELOCITY_HELP: "Desviación típica por componente de velocidad al iniciar la traza. Un valor mayor admite un intervalo de velocidades más amplio.",
    "Time between published positions and evaluations, in seconds.": "Intervalo entre posiciones publicadas y evaluaciones, en segundos.",
    "Time of the first publication, in seconds from the start of the scenario.": "Instante de la primera publicación en segundos desde que empieza el escenario.",
    "Time step of the simulated motion, in seconds.": "Paso temporal del movimiento simulado, en segundos.",
    "How much the filter allows the motion to depart from constant velocity. Higher values admit larger changes.": "Cuánto permite el filtro que el movimiento se aleje de la velocidad constante. Los valores mayores admiten cambios más amplios.",
    "Matches observations to compatible tracks using predicted position and the uncertainty of the track and measurement.": "Asocia las observaciones con las trazas compatibles según la posición prevista y la incertidumbre del seguimiento y de la medida.",
    "Number of valid kinematic updates from distinct observation instants required to confirm a track.": "Número de actualizaciones cinemáticas válidas con instantes de observación distintos para confirmar una traza.",
    "Lifetime in seconds for radar contributions whose observation period is unknown.":
        "Plazo en segundos para aportaciones de un radar cuyo periodo de observación se desconoce.",
    "Radar fallback timeout (s)": "Vencimiento de respaldo radar (s)",
    "Radar sweeps until Prediction": "Barridos radar hasta Predicción",
    "Radar sweeps until LOST": "Barridos radar hasta LOST",
    "Radar sweeps until DROP": "Barridos radar hasta DROP",
    "Maximum AIS LOST window (s)": "Duración máxima de LOST en AIS (s)",
    "DROP marker duration (s)": "Duración de la marca DROP (s)",
    SWEEP_LIMIT_HELP: "Barridos acumulados desde la última posición incorporada. Cada radar usa su propio periodo de observación.",
    AIS_LOST_HELP: "Periodo máximo de gracia AIS tras tres intervalos esperados, en segundos. LOST dura como máximo un "
        "intervalo esperado. Un informe admisible recibido completo dentro del plazo todavía puede recuperar la traza.",
    DROP_DISPLAY_HELP: "Segundos que permanece la marca DROP en el mapa tras eliminar una traza.",
    EOIR_GATE_HELP: "Umbral sin unidades para asociar una demora EO/IR. Tiene en cuenta la incertidumbre de la demora y de la traza.",
    "Exponent used to combine distances and penalties in GOSPA.": "Exponente con el que GOSPA combina distancias y penalizaciones.",
    "GOSPA distance limit. More distant positions are treated as unmatched.": "Límite de distancia de GOSPA. Las posiciones más alejadas se consideran sin correspondencia.",
    "Seed for repeatable simulated observations.": "Semilla para repetir las observaciones simuladas.",
    "GOSPA order (p)": "Orden de GOSPA (p)",
    "GOSPA cutoff (c)": "Corte de GOSPA (c)",
    "Revert JSON draft": "Descartar cambios del JSON",
    "JSON draft modified · apply or revert it before editing the scenario or starting.": "Borrador JSON modificado: aplícalo o descártalo antes de editar el escenario o iniciar.",
    "Apply or revert the JSON draft before replacing the applied configuration.": "Aplica o descarta el borrador JSON antes de sustituir la configuración aplicada.",
    "Scenario editing is locked during execution.": "La edición del escenario está bloqueada durante la ejecución.",
    "Enter a valid value for {field}.": "Introduce un valor válido para {field}.",
    "Configuration JSON must be an object.": "El JSON de configuración debe ser un objeto.",
    "Configuration valid · changes affect the next calculation.": "Configuración válida: los cambios se aplican a la siguiente ejecución.",
}
register_translations(TRANSLATIONS)


class ConfigurationEditor(QtWidgets.QWidget):
    """Only technical form controls are duplicated in the complete JSON view.

    JSON text is a draft until Apply. ``configuration`` always reads the applied
    snapshot, so inspecting an unfinished draft cannot silently change a run.
    """

    configuration_changed = QtCore.Signal(object)
    def __init__(self, parent=None, *, portable_scenarios=False):
        super().__init__(parent)
        self._updating = False
        self._editing_enabled = True
        self._form_error = None
        self.has_pending_json = False
        self._applied_config = ScenarioConfig()
        self._portable_scenarios = portable_scenarios
        self._presentation = {"distance_unit": "NM", "speed_unit": "kt", "coordinate_format": "WGS84"}
        self.catalog = ScenarioCatalog()
        self._bindings = []
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel("Scientific parameters for the next execution.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self._bindings.append((note, note.text()))
        self.tabs = QtWidgets.QTabWidget()
        layout.addWidget(self.tabs, 1)
        technical = QtWidgets.QWidget()
        self.form = QtWidgets.QFormLayout(technical)
        self.fusion_spin = None if portable_scenarios else self._double(1e-9, 86400)
        self.fusion_start_spin = self._double(0, 86400)
        self.truth_step_spin = self._double(1e-9, 86400)
        self.seed_edit = QtWidgets.QLineEdit()
        self.seed_edit.setValidator(QtGui.QRegularExpressionValidator(QtCore.QRegularExpression("[0-9]{1,10}")))
        self.confirmation_spin = QtWidgets.QSpinBox()
        self.confirmation_spin.setRange(1, 100000)
        self.timeout_spin = self._double(1e-9, 86400)
        prediction_sweeps = self._integer(1, 999)
        lost_sweeps = self._integer(1, 999)
        drop_sweeps = self._integer(1, 999)
        ais_lost_window = self._double(0.1, 10)
        drop_display = self._double(1, 10)
        self.process_noise_spin = self._double(0, 1e9)
        self.gate_spin = self._double(1e-9, 1e9)
        self.velocity_std_spin = self._double(1e-9, 1e9)
        self.eoir_gate_spin = self._double(1e-9, 1e9)
        self.gospa_order_spin = self._double(1, 1e6)
        self.gospa_cutoff_spin = self._double(1e-9, 1e9)
        publication = () if portable_scenarios else ((self.fusion_spin, "fusion_period", "Publication period (s)", None),)
        self._technical_fields = (*publication,
            (self.fusion_start_spin, "fusion_start", "Fusion start (s)", None),
            (self.truth_step_spin, "truth_step", "Truth integration step (s)", None),
            (self.process_noise_spin, "tracking.process_noise", "Tracking process noise (SI)", None),
            (self.gate_spin, "tracking.gate", "Association gate", None),
            (self.confirmation_spin, "tracking.confirmation_hits", "Confirmation hits", None),
            (prediction_sweeps, "tracking.radar_prediction_sweeps", "Radar sweeps until Prediction", None),
            (lost_sweeps, "tracking.radar_lost_sweeps", "Radar sweeps until LOST", None),
            (drop_sweeps, "tracking.radar_drop_sweeps", "Radar sweeps until DROP", None),
            (ais_lost_window, "tracking.ais_lost_max_seconds", "Maximum AIS LOST window (s)", None),
            (drop_display, "tracking.drop_display_seconds", "DROP marker duration (s)", None),
            (self.timeout_spin, "tracking.timeout", "Radar fallback timeout (s)", None),
            (self.velocity_std_spin, "tracking.initial_velocity_std", "Initial velocity uncertainty", "speed"),
            (self.eoir_gate_spin, "tracking.eoir_gate", "EO/IR association gate", None),
            (self.gospa_order_spin, "metrics.p", "GOSPA order (p)", None),
            (self.gospa_cutoff_spin, "metrics.cutoff", "GOSPA cutoff (c)", "distance"),
        )
        for widget, _, label, _ in self._technical_fields:
            self.form.addRow(label, widget)
            widget.valueChanged.connect(self._form_changed)
        self.form.labelForField(ais_lost_window).setProperty("translation_text", "Maximum AIS LOST window (s)")
        self.form.insertRow(2 if portable_scenarios else 3, "Random seed", self.seed_edit)
        self.seed_edit.editingFinished.connect(self._form_changed)
        # A long form must not dictate the minimum size of the whole window.
        technical_scroll = QtWidgets.QScrollArea()
        technical_scroll.setWidgetResizable(True)
        technical_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        technical_scroll.setWidget(technical)
        self.tabs.addTab(technical_scroll, "Technical settings")
        json_page = QtWidgets.QWidget()
        json_layout = QtWidgets.QVBoxLayout(json_page)
        self.json_editor = QtWidgets.QPlainTextEdit()
        self.json_editor.setObjectName("configurationJson")
        self.json_editor.setFont(QtGui.QFont("Consolas", 9))
        json_layout.addWidget(self.json_editor, 1)
        buttons = QtWidgets.QGridLayout()
        for index, (title, callback) in enumerate((
            ("Validate / apply JSON", self._validate_json),
            ("Revert JSON draft", self.discard_pending_json),
            ("Load JSON…", self._load_json), ("Save JSON…", self._save_json),
        )):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(callback)
            self._bindings.append((button, title))
            buttons.addWidget(button, index // 2, index % 2)
        json_layout.addLayout(buttons)
        self.tabs.addTab(json_page, "JSON")
        self.validation_label = QtWidgets.QLabel()
        self.validation_label.setWordWrap(True)
        layout.addWidget(self.validation_label)
        self.json_editor.textChanged.connect(self._json_changed)
        signals.language_changed.connect(self.retranslate_ui)
        self.set_configuration(self._applied_config)
        self.retranslate_ui()

    @staticmethod
    def _integer(minimum, maximum):
        widget = QtWidgets.QSpinBox()
        widget.setRange(minimum, maximum)
        widget.setKeyboardTracking(False)
        return widget

    @staticmethod
    def _double(minimum, maximum, decimals=9):
        widget = PrecisionDoubleSpinBox(display_decimals=min(decimals, 3))
        widget.setRange(minimum, maximum)
        widget.setSingleStep(1)
        return widget

    def _display_value(self, value, unit):
        if unit == "distance":
            return distance_from_meters(value, self._presentation["distance_unit"])
        if unit == "speed":
            return speed_from_mps(value, self._presentation["speed_unit"])
        return value

    def _model_value(self, widget, unit):
        if widget.value() == widget.property("displayBaseline"):
            return widget.property("siBaseline")
        if unit == "distance":
            return distance_to_meters(widget.value(), self._presentation["distance_unit"])
        if unit == "speed":
            return speed_to_mps(widget.value(), self._presentation["speed_unit"])
        return widget.value()

    def _refresh_applied_view(self, *, restore_json=True):
        config = self._applied_config
        self._updating = True
        try:
            for widget, path, _, unit in self._technical_fields:
                parts = path.split(".")
                value = getattr(getattr(config, parts[0]), parts[1]) if len(parts) == 2 else getattr(config, path)
                widget.setValue(self._display_value(value, unit))
                widget.setProperty("siBaseline", value)
                widget.setProperty("displayBaseline", widget.value())
            self.seed_edit.setText(str(config.seed))
            if restore_json:
                self.json_editor.setPlainText(self._applied_json())
        finally:
            self._updating = False
        self.retranslate_units()

    def set_configuration(self, config: ScenarioConfig, *, discard_pending=False):
        if not self._editing_enabled or not self.isEnabled():
            return False
        if self.has_pending_json and not discard_pending:
            if config.to_dict() == self._applied_config.to_dict():
                return False
            raise ValueError(tr("Apply or revert the JSON draft before replacing the applied configuration."))
        config.validate()
        self._applied_config = deepcopy(config)
        self._form_error = None
        self.has_pending_json = False
        self._refresh_applied_view()
        self.tabs.widget(0).setEnabled(True)
        self.validation_label.setText(tr("Configuration valid · changes affect the next calculation."))
        self.configuration_changed.emit(deepcopy(self._applied_config))
        return True

    def configuration(self) -> ScenarioConfig:
        if self._form_error:
            raise ValueError(self._form_error)
        return deepcopy(self._applied_config)

    def _applied_json(self):
        config = self._applied_config
        return json.dumps(config.to_scenario_dict() if self._portable_scenarios else config.to_dict(), indent=2)

    def draft_configuration(self) -> ScenarioConfig:
        data = json.loads(self.json_editor.toPlainText())
        if not isinstance(data, dict):
            raise ValueError("Configuration JSON must be an object.")
        if self._portable_scenarios:
            data = ScenarioConfig.scenario_fields(data)
        return ScenarioConfig.from_dict(data)

    def commit_pending_edits(self):
        """Finish a Start/Save transaction without applying a JSON draft.

        Shortcut actions need not move keyboard focus. Interpret pending spin
        text and validate the technical form explicitly, while ordinary reads
        of ``configuration`` remain side-effect free.
        """
        if not self._editing_enabled or not self.isEnabled():
            return False
        if self.has_pending_json:
            raise ValueError(tr("Apply or revert the JSON draft before replacing the applied configuration."))
        try:
            self._updating = True
            try:
                for widget, _, _, _ in self._technical_fields:
                    if not widget.hasAcceptableInput():
                        raise ValueError(tr("Enter a valid value for {field}.", field=self.form.labelForField(widget).text()))
                    widget.interpretText()
            finally:
                self._updating = False
            self._form_changed()
            if self._form_error:
                raise ValueError(self._form_error)
        except ValueError as error:
            self._form_error = str(error)
            self.validation_label.setText(tr("Invalid configuration: {error}", error=tr(str(error))))
            raise
        return True

    def _json_changed(self):
        if self._updating:
            return
        if not self._editing_enabled or not self.isEnabled():
            self._refresh_applied_view()
            return
        self._form_error = None
        self.has_pending_json = self.json_editor.toPlainText() != self._applied_json()
        key = "JSON draft modified · apply or revert it before editing the scenario or starting." if self.has_pending_json else "Configuration valid · changes affect the next calculation."
        self.validation_label.setText(tr(key))
        # Technical form edits cannot overwrite an unfinished JSON draft.
        self.tabs.widget(0).setEnabled(not self.has_pending_json)

    def _form_changed(self, *_):
        if self._updating:
            return
        if not self._editing_enabled or not self.isEnabled() or self.has_pending_json:
            self._refresh_applied_view(restore_json=not self.has_pending_json)
            return
        try:
            config = deepcopy(self._applied_config)
            if not self.seed_edit.hasAcceptableInput():
                raise ValueError("Seed must be an integer in [0, 2**32).")
            config.seed = int(self.seed_edit.text())
            for widget, path, _, unit in self._technical_fields:
                parts = path.split(".")
                target = getattr(config, parts[0]) if len(parts) == 2 else config
                setattr(target, parts[-1], self._model_value(widget, unit))
            config.validate()
            if config.to_dict() == self._applied_config.to_dict():
                self._form_error = None
                self.validation_label.setText(tr("Configuration valid · changes affect the next calculation."))
                return
            self.set_configuration(config)
        except (ValueError, TypeError, KeyError) as error:
            self._form_error = str(error)
            self.validation_label.setText(tr("Invalid configuration: {error}", error=tr(str(error))))

    def _validate_json(self):
        if not self._editing_enabled or not self.isEnabled():
            self._refresh_applied_view()
            return False
        try:
            return self.set_configuration(self.draft_configuration(), discard_pending=True)
        except (ValueError, TypeError, KeyError) as error:
            self.validation_label.setText(tr("Invalid JSON: {error}", error=tr(str(error))))
            QtWidgets.QMessageBox.warning(self, tr("Invalid configuration"), tr(str(error)))
            return False

    def discard_pending_json(self):
        if not self._editing_enabled or not self.isEnabled():
            return False
        self._form_error = None
        self.has_pending_json = False
        self._refresh_applied_view()
        self.tabs.widget(0).setEnabled(True)
        self.validation_label.setText(tr("Configuration valid · changes affect the next calculation."))
        self.configuration_changed.emit(deepcopy(self._applied_config))
        return True

    def _load_json(self):
        if not self._editing_enabled or not self.isEnabled():
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr("Load scenario"), str(self.catalog.open_directory), tr("Scenario JSON (*.json)"))
        if path:
            try:
                load = ScenarioConfig.load_scenario if self._portable_scenarios else ScenarioConfig.load
                self.set_configuration(load(path), discard_pending=True)
                self.catalog.add_recent(path)
            except (OSError, ValueError, TypeError, KeyError) as error:
                QtWidgets.QMessageBox.warning(self, tr("Cannot load configuration"), tr(str(error)))

    def _save_json(self):
        try:
            if self.has_pending_json:
                raise ValueError(tr("Apply or revert the JSON draft before replacing the applied configuration."))
            config = self.configuration()
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, tr("Save scenario"), str(self.catalog.ensure_directory("own") / "scenario.json"), tr("Scenario JSON (*.json)"))
            if path:
                save = config.save_scenario if self._portable_scenarios else config.save
                destination = self.catalog.save_path(path)
                save(destination)
                self.catalog.add_recent(destination)
        except (OSError, ValueError, TypeError, KeyError) as error:
            QtWidgets.QMessageBox.warning(self, tr("Cannot save configuration"), tr(str(error)))

    def set_editing_enabled(self, enabled):
        previous = self._editing_enabled
        self._editing_enabled = bool(enabled)
        set_form_editable(self, bool(enabled))
        if previous != self._editing_enabled:
            self._refresh_applied_view(restore_json=not self.has_pending_json)
        self.tabs.widget(0).setEnabled(not self.has_pending_json)

    def set_presentation(self, preferences):
        self._presentation.update({key: preferences[key] for key in self._presentation if key in preferences})
        self._refresh_applied_view(restore_json=False)

    def retranslate_units(self):
        for widget, _, key, unit in self._technical_fields:
            suffix = f" ({self._presentation['distance_unit']})" if unit == "distance" else f" ({self._presentation['speed_unit']})" if unit == "speed" else ""
            self.form.labelForField(widget).setText(tr(key) + suffix)
        self.form.labelForField(self.seed_edit).setText(tr("Random seed"))

    def retranslate_ui(self, *_):
        for widget, key in self._bindings:
            widget.setText(tr(key))
        self.tabs.setTabText(0, tr("Technical settings"))
        self.tabs.setTabText(1, "JSON")
        self.retranslate_units()
        for widget, path, _, _unit in self._technical_fields:
            help_text = TECHNICAL_HELP[path]
            for item in (widget, self.form.labelForField(widget)):
                item.setProperty("translation_tooltip", help_text)
                item.setToolTip(tr(help_text))
        self.seed_edit.setProperty("translation_tooltip", "Seed for repeatable simulated observations.")
        self.seed_edit.setToolTip(tr("Seed for repeatable simulated observations."))
        if self.has_pending_json:
            self.validation_label.setText(tr("JSON draft modified · apply or revert it before editing the scenario or starting."))
        elif self._form_error:
            self.validation_label.setText(tr("Invalid configuration: {error}", error=tr(self._form_error)))
        else:
            self.validation_label.setText(tr("Configuration valid · changes affect the next calculation."))
