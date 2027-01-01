"""UI localization preserves technical data, placeholders and diagnostic detail."""

from tests.paths import PROJECT_ROOT
import ast
from string import Formatter

import pytest
from PySide6 import QtWidgets

from coastal_fusion import i18n
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord


@pytest.fixture(autouse=True)
def restore_interface_language():
    previous = i18n.language()
    i18n.set_language("es_ES", persist=False)
    yield
    i18n.set_language(previous, persist=False)


def test_all_catalogue_format_fields_are_preserved():
    formatter = Formatter()
    for source, translated in i18n._catalogue.items():
        source_fields = {field for _, field, _, _ in formatter.parse(source) if field is not None}
        translated_fields = {field for _, field, _, _ in formatter.parse(translated) if field is not None}
        assert source_fields == translated_fields, source


def test_formatted_labels_keep_values_in_both_languages():
    template = "PLAYBACK · {state} · {run}"
    assert i18n.tr(template, state=i18n.tr("completed"), run="run-123") == "REPRODUCCIÓN · completado · run-123"
    i18n.set_language("en_GB", persist=False)
    assert i18n.tr(template, state=i18n.tr("completed"), run="run-123") == "PLAYBACK · completed · run-123"


def test_explicit_export_language_does_not_change_ui_state_or_emit_signals():
    observed = []
    i18n.signals.language_changed.connect(observed.append)
    try:
        i18n.set_language("en_GB", persist=False)
        observed.clear()
        assert i18n.translate_for("Age of information (s)", "es_ES") == "Antigüedad de la información (s)"
        assert i18n.translate_for("Invalid configuration: Duration must be greater than zero.", "es_ES") == "Configuración inválida: La duración debe ser mayor que cero."
        assert i18n.language() == "en_GB" and observed == []
        assert i18n.translate_for("Simulated time (s)", "en_GB") == "Simulated time (s)"
    finally:
        i18n.signals.language_changed.disconnect(observed.append)


@pytest.mark.parametrize("source,expected", [
    ("Duration must be a finite number.", "La duración debe ser un número finito."),
    ("Fusion period must be greater than zero.", "El periodo de fusión debe ser mayor que cero."),
    ("GOSPA order must be at least 1.", "El orden de GOSPA debe ser al menos 1."),
    ("Origin latitude must be at most 89.", "La latitud del origen debe ser como máximo 89."),
    ("My Radar: period must be greater than zero.", "My Radar: periodo debe ser mayor que cero."),
    ("Observation origin 11.25 precedes processed origin 13.", "El origen de observación 11.25 es anterior al origen procesado 13."),
    ("SapientMessage.node_id must be a UUID.", "SapientMessage.node_id debe ser un UUID."),
    ("TCP connection closed with 128 frame bytes missing.", "La conexión TCP se cerró cuando faltaban 128 bytes del mensaje."),
    ("Frame length must be between 1 and 4194304 bytes.", "La longitud del mensaje debe estar entre 1 y 4194304 bytes."),
])
def test_dynamic_diagnostics_translate_without_losing_parameters(source, expected):
    assert i18n.tr(source) == expected
    i18n.set_language("en_GB", persist=False)
    assert i18n.tr(source) == source


def test_nested_validation_and_json_errors_remain_explanatory():
    source = "Invalid configuration: Source message validation failed: Range must not be negative."
    assert i18n.tr(source) == "Configuración inválida: Validación del mensaje en origen fallida: La distancia no puede ser negativa."
    source = 'Invalid JSON: Expecting property name enclosed in double quotes: line 2 column 3 (char 8)'
    assert i18n.tr(source) == 'JSON inválido: Se esperaba un nombre de propiedad entre comillas dobles: línea 2, columna 3 (carácter 8)'


def test_duplicate_broadcast_diagnostic_preserves_the_full_identifier():
    identifier = "01KDVDNA000000000000000001"
    source = f"Identical AIS broadcast already incorporated as {identifier}."
    assert i18n.tr(source) == f"La misma transmisión AIS ya se incorporó mediante el informe {identifier}."


def test_technical_payloads_user_values_and_configuration_are_not_translated():
    payload = 'timestamp {\n  seconds: 1767225600\n}\nnode_id: "3d537c4b-59a1-4db9-9281-4ea44fc5a301"\ndetection_report {\n  id: "224000001"\n}\n'
    config = ScenarioConfig()
    original = config.to_dict()
    report = ReportRecord("report", "node", "radar", 0, 0, 0,
                          reason="Configured source loss or blackout.", message_text=payload)
    assert i18n.tr(payload) == payload
    assert i18n.tr(report.reason) != report.reason
    i18n.set_language("en_GB", persist=False)
    assert config.to_dict() == original
    assert report.reason == "Configured source loss or blackout."
    assert report.message_text == payload
    assert config.vessels[0].classification == "Small boat"


def test_widget_headers_menus_and_combo_labels_round_trip_without_changing_data(qtbot):
    root = QtWidgets.QWidget()
    qtbot.addWidget(root)
    layout = QtWidgets.QVBoxLayout(root)
    button = QtWidgets.QPushButton("Calculate")
    combo = QtWidgets.QComboBox()
    combo.addItem("Age of information (s)", "Age of information (s)")
    table = QtWidgets.QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["Track", "Source"])
    editable = QtWidgets.QLineEdit("Small boat")
    editable.setPlaceholderText("Scenario")
    for widget in (button, combo, table, editable):
        layout.addWidget(widget)
    i18n.translate_widget_tree(root)
    assert button.text() == "Calcular"
    assert combo.currentText() == "Antigüedad de la información (s)"
    assert combo.currentData() == "Age of information (s)"
    assert table.horizontalHeaderItem(0).text() == "Traza"
    assert editable.text() == "Small boat"
    assert editable.placeholderText() == "Escenario"
    i18n.set_language("en_GB", persist=False)
    i18n.translate_widget_tree(root)
    assert button.text() == "Calculate"
    assert combo.currentText() == combo.currentData() == "Age of information (s)"
    assert table.horizontalHeaderItem(0).text() == "Track"
    assert editable.text() == "Small boat"


def test_every_static_core_validation_error_has_a_spanish_translation():
    root = PROJECT_ROOT / "coastal_fusion"
    for filename in ("config.py", "engine.py", "simulation.py", "tracking.py", "protocol.py", "transport.py"):
        tree = ast.parse((root / filename).read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call) or not node.exc.args:
                continue
            message = node.exc.args[0]
            if isinstance(message, ast.Constant) and isinstance(message.value, str):
                assert i18n.tr(message.value) != message.value, (filename, message.value)


def test_generated_source_names_are_translated_without_modifying_their_keys():
    assert i18n.tr("Simulated RADAR 10") == "Radar simulado 10"
