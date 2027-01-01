"""A single applied scenario, effective read-only editing and graphic circles."""

from copy import deepcopy
import json
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.configuration_panel import ConfigurationEditor
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    widget = ScenarioEditor()
    widget.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    qtbot.addWidget(widget)
    return widget


@pytest.fixture
def advanced(qtbot):
    widget = ConfigurationEditor()
    qtbot.addWidget(widget)
    return widget


def test_circle_mouse_preview_and_persistence_do_not_change_physical_inputs(editor, tmp_path):
    original = editor.configuration
    previews, cleared = [], []
    editor.annotation_preview_changed.connect(lambda *values: previews.append(values))
    editor.annotation_preview_cleared.connect(lambda: cleared.append(True))
    editor.request_annotation("circle")
    editor.handle_map_click(10, 20)
    editor.handle_annotation_cursor(40, 60)
    assert previews[-1][0:3] == ("circle", [[10.0, 20.0]], [40.0, 60.0])
    assert previews[-1][3] == 50
    editor.finish_annotation()
    result = editor.get_configuration()
    assert result.annotations[-1]["radius_m"] == 50
    assert result.sensors == original.sensors and result.vessels == original.vessels
    assert cleared
    path = tmp_path / "circle.json"
    result.save(path)
    assert ScenarioConfig.load(path).to_dict() == result.to_dict()


def test_circle_numeric_radius_uses_display_units_and_enter_does_not_need_second_click(editor):
    editor.set_presentation({"distance_unit": "NM"})
    editor.request_annotation("circle")
    editor.handle_map_click(100, 200)
    editor.annotation_radius.setValue(0.5)
    editor.handle_annotation_cursor(110, 210)
    editor.set_presentation({"distance_unit": "m"})
    assert editor.annotation_radius.value() == 926
    editor.finish_annotation()
    assert editor.get_configuration().annotations[-1]["radius_m"] == 926


@pytest.mark.parametrize("kind,points", [("line", [(0, 0)]), ("polygon", [(0, 0), (10, 0)])])
def test_annotation_dynamic_preview_and_escape_are_not_committed(editor, kind, points):
    previews = []
    editor.annotation_preview_changed.connect(lambda *values: previews.append(values))
    editor.request_annotation(kind)
    for point in points:
        editor.handle_map_click(*point)
    editor.handle_annotation_cursor(20, 30)
    assert previews[-1][0] == kind
    assert previews[-1][1] == [list(point) for point in points]
    assert previews[-1][2] == [20.0, 30.0]
    editor.cancel_drawing()
    editor.finish_annotation()
    assert not editor.configuration.annotations


@pytest.mark.parametrize("radius", [0, -1, math.inf, math.nan, None])
def test_circle_validation_rejects_invalid_radius(radius):
    config = ScenarioConfig(annotations=[{"kind": "circle", "points": [[0, 0]], "radius_m": radius}])
    with pytest.raises(ValueError, match="Circle radius"):
        config.validate()


def test_circle_requires_exactly_one_centre():
    config = ScenarioConfig(annotations=[{"kind": "circle", "points": [[0, 0], [1, 1]], "radius_m": 10}])
    with pytest.raises(ValueError, match="centre"):
        config.validate()


def test_editor_lock_blocks_direct_mutations_and_does_not_leak_pending_fields(editor):
    before = editor.configuration.to_dict()
    source = editor.configuration.sensors[0].source_id
    editor.set_editing_enabled(False)
    editor.add_vessel()
    editor.add_sensor("radar")
    editor.new_scenario()
    editor.duplicate_scenario()
    editor.handle_map_drag("sensor", source, 1234, 5678)
    editor.request_annotation("circle")
    editor.handle_map_click(0, 0)
    editor.annotation_radius.setValue(100)
    editor.finish_annotation()
    editor.scenario_name.setText("not applied")
    editor.scenario_name.editingFinished.emit()
    editor.vessel_speed.setValue(29)
    editor.set_motion_limits({"max_speed": 999})
    editor.set_configuration(ScenarioConfig(name="wrong"))
    assert editor.configuration.to_dict() == before
    editor.set_editing_enabled(True)
    assert editor.get_configuration().to_dict() == before
    assert editor.scenario_name.text() == before["name"]
    editor.add_vessel()
    assert len(editor.configuration.vessels) == len(before["vessels"]) + 1


def test_repeated_enabled_refresh_does_not_destroy_uncommitted_input(editor):
    editor.scenario_name.setText("work in progress")
    for _ in range(10):
        editor.set_editing_enabled(True)
    assert editor.scenario_name.text() == "work in progress"


def test_selected_annotation_emits_selection_and_delete_is_specific(editor):
    for east in (0, 10):
        editor.request_annotation("point")
        editor.handle_map_click(east, 0)
    received = []
    editor.selection_requested.connect(lambda *values: received.append(values))
    editor.annotation_list.setCurrentRow(0)
    identifier = editor.configuration.annotations[0]["id"]
    assert received[-1] == ("annotation", identifier)
    editor.delete_annotation(identifier)
    assert len(editor.configuration.annotations) == 1
    assert editor.configuration.annotations[0]["points"] == [[10, 0]]




def test_advanced_json_draft_is_not_the_applied_configuration_and_can_be_reverted(advanced):
    original = advanced.configuration().to_dict()
    data = deepcopy(original)
    data["name"] = "JSON draft"
    advanced.json_editor.setPlainText(json.dumps(data))
    assert advanced.has_pending_json
    assert advanced.configuration().to_dict() == original
    assert advanced.draft_configuration().name == "JSON draft"
    with pytest.raises(ValueError, match="JSON"):
        advanced.set_configuration(ScenarioConfig(name="replacement"))
    advanced.discard_pending_json()
    assert not advanced.has_pending_json
    assert advanced.configuration().to_dict() == original
    assert json.loads(advanced.json_editor.toPlainText()) == original


def test_advanced_json_apply_updates_one_snapshot_and_all_technical_controls(advanced):
    data = advanced.configuration().to_dict()
    data["name"] = "applied"
    data["fusion_period"] = 1.25
    data["tracking"]["gate"] = 3.5
    data["metrics"]["cutoff"] = 250
    advanced.json_editor.setPlainText(json.dumps(data))
    advanced._validate_json()
    assert not advanced.has_pending_json
    assert advanced.configuration().to_dict() == data
    assert advanced.fusion_spin.value() == 1.25
    assert advanced.gate_spin.value() == 3.5
    assert advanced.tabs.widget(0).isEnabled()


def test_advanced_locked_slots_and_json_cannot_modify_applied_or_leak_a_draft(advanced):
    original = advanced.configuration().to_dict()
    advanced.set_editing_enabled(False)
    advanced.json_editor.setPlainText("{}")
    advanced._validate_json()
    advanced.fusion_spin.setValue(900)
    advanced.seed_edit.setText("123")
    advanced.seed_edit.editingFinished.emit()
    advanced.set_configuration(ScenarioConfig(name="should not apply"))
    assert advanced.configuration().to_dict() == original
    assert not advanced.has_pending_json
    advanced.set_editing_enabled(True)
    assert json.loads(advanced.json_editor.toPlainText()) == original
    assert advanced.fusion_spin.value() == original["fusion_period"]


def test_technical_edits_preserve_nontechnical_and_exact_unmodified_values(advanced):
    config = ScenarioConfig(name="precision", duration=82.12345678901, truth_step=0.123456789123)
    config.sensors[0].east = 123.456789012345
    config.vessels = [VesselConfig(waypoints=[{"east": 123, "north": 45, "speed": 6.1234567890123}])]
    config.live_limits = {"max_speed": 31.23456789123}
    before = config.to_dict()
    advanced.set_configuration(config)
    advanced.confirmation_spin.setValue(7)
    expected = deepcopy(before)
    expected["tracking"]["confirmation_hits"] = 7
    assert advanced.configuration().to_dict() == expected
    for _ in range(2):
        advanced.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
        advanced.set_presentation({"distance_unit": "NM", "speed_unit": "kt"})
    assert advanced.configuration().to_dict() == expected


def test_advanced_presentation_change_preserves_pending_json(advanced):
    advanced.json_editor.setPlainText('{"unfinished":')
    advanced.set_presentation({"distance_unit": "m"})
    assert advanced.has_pending_json
    assert advanced.json_editor.toPlainText() == '{"unfinished":'


def test_visible_forms_have_one_home_for_scenario_and_technical_fields(editor, advanced):
    assert not hasattr(editor, "fusion_period") and not editor.seed.isHidden()
    assert all(not hasattr(advanced, name) for name in ("name_edit", "duration_spin", "sensor_table"))
    assert advanced.tabs.count() == 2
    assert not advanced.fusion_spin.isHidden()
    assert advanced.json_editor.objectName() == "configurationJson"






def test_advanced_explicit_commit_interprets_pending_technical_spin_text(advanced):
    advanced.fusion_spin.setKeyboardTracking(False)
    advanced.fusion_spin.lineEdit().setText(advanced.fusion_spin.locale().toString(1.25, "f", 2))
    advanced.commit_pending_edits()
    assert advanced.configuration().fusion_period == 1.25


def test_advanced_explicit_commit_does_not_apply_pending_json(advanced):
    before = advanced.configuration().to_dict()
    advanced.json_editor.setPlainText(json.dumps(dict(before, seed=123)))
    with pytest.raises(ValueError, match="JSON"):
        advanced.commit_pending_edits()
    assert advanced.configuration().to_dict() == before
    assert advanced.has_pending_json


