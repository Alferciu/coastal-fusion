"""Regressions for edits left active when the user starts or adds a vessel."""

import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.configuration_panel import ConfigurationEditor
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    qtbot.addWidget(view)
    view.resize(650, 900)
    view.show()
    return view


def pending_route_edit(editor, qtbot, value):
    editor.tabs.setCurrentIndex(3)
    editor.add_waypoint(1500, 500)
    item = editor.route_table.item(0, 1)
    editor.route_table.setCurrentItem(item)
    editor.route_table.editItem(item)
    qtbot.waitUntil(lambda: isinstance(QtWidgets.QApplication.focusWidget(), QtWidgets.QLineEdit))
    entry = QtWidgets.QApplication.focusWidget()
    qtbot.keyClick(entry, QtCore.Qt.Key.Key_A, QtCore.Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClicks(entry, value)
    assert float(item.text()) == 1500


def test_start_snapshot_commits_the_route_cell_still_being_edited(editor, qtbot):
    pending_route_edit(editor, qtbot, "1800")
    snapshot = editor.get_configuration()
    assert snapshot.vessels[0].waypoints[0]["east"] == 1800
    assert float(editor.route_table.item(0, 1).text()) == 1800


def test_adding_another_vessel_does_not_discard_the_active_route_edit(editor, qtbot):
    pending_route_edit(editor, qtbot, "1900")
    editor.add_vessel()
    editor.vessel_speed.setValue(3)
    editor.add_waypoint(1100, 900)
    snapshot = editor.get_configuration()
    assert len(snapshot.vessels) == 2
    assert snapshot.vessels[0].waypoints == [{"east": 1900, "north": 500, "speed": math.sqrt(5)}]
    assert snapshot.vessels[1].waypoints[0]["north"] == 900
    from coastal_fusion.simulation import ControlledWorld
    world = ControlledWorld(snapshot)
    start = {point.truth_id: point for point in world.at(0)}
    later = {point.truth_id: point for point in world.at(10)}
    assert all(later[key].state != start[key].state for key in start)


def test_invalid_active_cell_cannot_run_an_old_valid_route(editor, qtbot):
    pending_route_edit(editor, qtbot, "not-a-number")
    with pytest.raises(ValueError):
        editor.get_configuration()


def test_changing_units_preserves_a_route_edit_still_open_in_its_cell(editor, qtbot):
    pending_route_edit(editor, qtbot, "1852")
    editor.set_presentation({"distance_unit": "NM", "speed_unit": "kt"})
    assert editor.get_configuration().vessels[0].waypoints[0]["east"] == 1852
    assert float(editor.route_table.item(0, 1).text()) == 1


def test_pending_text_fields_are_committed_only_by_an_explicit_snapshot(editor):
    editor.scenario_name.setText("Edited scenario")
    editor.vessel_mmsi.setText("224999999")
    assert editor.configuration.name != "Edited scenario"
    snapshot = editor.get_configuration()
    assert snapshot.name == "Edited scenario"
    assert snapshot.vessels[0].identity == "224999999"


@pytest.mark.parametrize("angle", [13, 45, 74, 123])
def test_actuator_limit_does_not_restrict_initial_velocity_components(angle):
    config = ScenarioConfig(interactive=True, live_limits={"max_speed": 30.0})
    speed = math.nextafter(30.0, math.inf)
    config.vessels[0].initial_state[1] = speed * math.sin(math.radians(angle))
    config.vessels[0].initial_state[3] = speed * math.cos(math.radians(angle))
    config.validate()
    config.vessels[0].initial_state[1] *= 1.00001
    config.vessels[0].initial_state[3] *= 1.00001
    config.validate()


def test_actuator_limit_is_not_an_initial_speed_limit(editor):
    editor.set_motion_limits({"max_speed": 12.0})
    editor.vessel_speed.setValue(13)
    assert editor.get_configuration().live_limits["max_speed"] == 12
    assert not editor.validation_error
    editor.set_motion_limits({"max_speed": 13.0})
    assert editor.get_configuration().live_limits["max_speed"] == 13


def test_reading_effective_default_limits_does_not_rewrite_the_scenario(editor):
    original = editor.configuration.to_dict()
    editor.set_motion_limits({"max_acceleration": 2.0, "max_turn_rate_deg": 15.0})
    assert editor.get_configuration().to_dict() == original


def test_unapplied_advanced_json_is_explicitly_distinguishable(qtbot):
    editor = ConfigurationEditor()
    qtbot.addWidget(editor)
    assert not editor.has_pending_json
    editor.json_editor.setPlainText(editor.json_editor.toPlainText().replace('"duration": 120.0', '"duration": 60.0'))
    assert editor.has_pending_json
    editor._validate_json()
    assert not editor.has_pending_json
    assert editor.configuration().duration == 60


