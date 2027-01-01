"""Editable orientation, structured profiles and direct AIS equipment selection."""
import math
from dataclasses import replace

import pytest
from PySide6 import QtWidgets

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.i18n import language, set_language
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.simulation import ReferenceWorld, SourceSimulator


def test_profile_card_has_tables_and_separates_specs_from_assumptions(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    editor.sensor_profile.setCurrentIndex(editor.sensor_profile.findData("flir-m232"))
    assert isinstance(editor.sensor_profile_info, QtWidgets.QTextBrowser)
    html = editor.sensor_profile_info.toHtml()
    assert html.count("<table") >= 4
    plain = editor.sensor_profile_info.toPlainText()
    for value in ("FLIR", "M232", "24", "1500", "9", "4", "https://marine.flir.com"):
        assert value in plain


def test_sensor_orientation_map_api_persists_exact_fov_range_and_locks(qtbot, tmp_path):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    identifier = editor.add_sensor("eoir")
    sensor = editor._selected_sensor()
    sensor.fov_deg, sensor.max_range_m = 23.123456789, 1234.56789123
    editor.set_configuration(editor.configuration)
    before = editor.configuration.to_dict()
    assert editor.set_sensor_orientation(identifier, 274.123456789) is True
    sensor = next(item for item in editor.configuration.sensors if item.source_id == identifier)
    assert sensor.heading_deg == pytest.approx(274.123456789, abs=1e-10)
    assert (sensor.fov_deg, sensor.max_range_m) == (23.123456789, 1234.56789123)
    target = tmp_path / "oriented.json"
    editor.configuration.save(target)
    loaded = ScenarioConfig.load(target)
    restored = next(item for item in loaded.sensors if item.source_id == identifier)
    assert restored.heading_deg == sensor.heading_deg
    assert restored.fov_deg == sensor.fov_deg and restored.max_range_m == sensor.max_range_m
    editor.set_editing_enabled(False)
    saved = editor.configuration.to_dict()
    editor.set_sensor_orientation(identifier, 90)
    editor.sensor_fields["heading_deg"].setValue(12)
    editor.sensor_fields["fov_deg"].setValue(99)
    editor.sensor_fields["max_range_m"].setValue(999)
    assert editor.configuration.to_dict() == saved
    assert before["vessels"] == saved["vessels"]


def test_creation_ais_selection_is_independent_of_vessel_category(qtbot):
    form = VesselCreationDialog({"speed_unit": "kt"})
    qtbot.addWidget(form)
    form.speed.setValue(4)
    assert {form.ais_equipment.itemData(i) for i in range(form.ais_equipment.count())} == {"A", "B_SO", "B_CS", "none"}
    initial = form.ais_equipment.currentData()
    form.vessel_class.setCurrentIndex(form.vessel_class.findData("Large ship"))
    assert form.ais_equipment.currentData() == initial
    form.ais_equipment.setCurrentIndex(form.ais_equipment.findData("B_SO"))
    assert form.ais_equipment.currentData() == "B_SO"
    form.ais_equipment.setCurrentIndex(form.ais_equipment.findData("B_CS"))
    form.navigation_status.setCurrentIndex(form.navigation_status.findData("moored"))
    vessel = form.vessel_configuration()
    assert vessel.ais_class == "B_CS" and vessel.navigation_status == "moored"
    # The declared status is independent of physical movement.
    assert math.hypot(vessel.initial_state[1], vessel.initial_state[3]) > 0


def test_spanish_ais_and_navigation_labels_have_no_english_class(qtbot):
    original = language()
    try:
        set_language("es_ES")
        editor = ScenarioEditor()
        form = VesselCreationDialog({"speed_unit": "kt"})
        qtbot.addWidget(editor)
        qtbot.addWidget(form)
        assert editor.vessel_ais_class.itemText(editor.vessel_ais_class.findData("A")) == "Clase A"
        assert form.ais_equipment.itemText(form.ais_equipment.findData("B_CS")) == "Clase B CS"
        texts = " ".join(label.text() for label in form.findChildren(QtWidgets.QLabel))
        for value in ("Clase", "Estado de navegación", "Equipo AIS", "Velocidad sobre el fondo", "Rumbo sobre el fondo"):
            assert value in texts
        assert "Class" not in texts
    finally:
        set_language(original)


def test_seed_control_explains_realization_and_fixed_positions(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    assert editor.seed.toolTip()
    assert editor.generate_seed_button.toolTip() == editor.seed.toolTip()


def test_orientation_rejects_wrong_source_kind_and_nonfinite_values(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    camera = editor.add_sensor("eoir")
    ais = editor.add_sensor('ais')
    before = editor.configuration.to_dict()
    assert editor.set_sensor_orientation(ais, 45) is False
    assert editor.set_sensor_orientation("missing", 45) is False
    assert editor.set_sensor_orientation(camera, float("nan")) is False
    assert editor.configuration.to_dict() == before


def test_creation_rounds_visible_course_without_losing_precision_or_speed(qtbot):
    heading = 274.123456789
    speed = 4.123456789
    form = VesselCreationDialog({"speed_unit": "kt"}, speed=speed, heading=heading)
    qtbot.addWidget(form)
    assert form.heading.cleanText() == "274"
    vessel = form.vessel_configuration()
    assert math.hypot(vessel.initial_state[1], vessel.initial_state[3]) == pytest.approx(speed, abs=1e-12)
    assert math.degrees(math.atan2(vessel.initial_state[1], vessel.initial_state[3])) % 360 == pytest.approx(heading, abs=1e-9)


@pytest.mark.parametrize("equipment", ["fixed", "A", "B_SO", "B_CS"])
def test_processed_ais_wire_never_invents_received_declared_navigation_status(equipment):
    config = ScenarioConfig(sensors=[SensorConfig(kind="ais")], vessels=[VesselConfig(ais_class=equipment)])
    codec = SapientCodec(config)
    payloads = []
    for status in ("under_way", "moored"):
        config.vessels[0].navigation_status = status
        generated = SourceSimulator(config, ReferenceWorld(config)).generate(config.sensors[0], 0)[0].observation
        observation = replace(generated, report_id=codec.report_id(generated.source_id, 0, 1),
                              object_id=codec.report_id(generated.source_id, 0, 1, "object"))
        message = codec.detection(observation)
        payloads.append(message.SerializeToString())
        fields = {field.name for field, value in message.detection_report.ListFields()}
        assert fields == {"report_id", "object_id", "location", "id"}
        decoded = codec.decode_observation(message, config.sensors[0].context(), sent_at=0, received_at=0)
        assert decoded.identity == config.vessels[0].identity
    # Changing a private declaration never changes a position product at a fixed instant.
    assert payloads[0] == payloads[1]
