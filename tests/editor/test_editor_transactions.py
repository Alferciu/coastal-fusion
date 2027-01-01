"""Third review: independent units, explicit editor transactions and precision."""
from copy import deepcopy

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.geographic_formats import format_position, parse_position
from coastal_fusion.i18n import tr
from coastal_fusion.scenario_editor import ScenarioEditor


def timed_configuration():
    config = ScenarioConfig()
    config.vessels[0].manoeuvres = [{"time": 3, "east_velocity": 1, "north_velocity": 2}]
    return config


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s", "coordinate_format": "UTM"})
    qtbot.addWidget(view)
    return view


def test_distance_change_does_not_override_local_coordinate_choice_or_pending_text(editor):
    choice, field = editor.vessel_position
    choice.setCurrentText("WGS84")
    pending = format_position(1823.4567, 987.6543, editor._origin(), "WGS84", "m")
    field.setText(pending)
    original = editor.configuration.to_dict()
    editor.set_presentation({"distance_unit": "NM", "coordinate_format": "UTM"})
    assert choice.currentText() == "WGS84"
    assert field.text() == pending
    assert editor.configuration.to_dict() == original
    assert editor.apply_position("vessel")
    expected = parse_position(pending, editor._origin(), "WGS84", "m")
    assert editor.configuration.vessels[0].initial_state[::2] == pytest.approx(expected)


@pytest.mark.parametrize("kind", ["sensor", "vessel"])
def test_invalid_display_setting_does_not_convert_pending_grid_text(editor, kind):
    editor.set_presentation({"coordinate_format": "UNKNOWN_GRID"})
    choice, field = getattr(editor, f"{kind}_position")
    assert choice.currentText() == "WGS84"
    original = editor.configuration.to_dict()
    field.setText("15T WG 00000 49776")
    choice.setCurrentText("ENU")
    assert choice.currentText() == "WGS84"
    assert field.text() == "15T WG 00000 49776"
    assert not editor.apply_position(kind)
    assert editor.configuration.to_dict() == original


def test_pending_enu_converts_units_and_format_without_moving_until_apply(editor):
    choice, field = editor.vessel_position
    choice.setCurrentText("ENU")
    field.setText("1823.456789 987.654321")
    original = editor.configuration.to_dict()
    for unit in ("NM", "km", "m"):
        editor.set_presentation({"distance_unit": unit})
        assert choice.currentText() == "ENU"
        assert field.text() == format_position(1823.456789, 987.654321, editor._origin(), "ENU", unit)
        assert editor._position_input("vessel") == pytest.approx((1823.456789, 987.654321), abs=1e-10)
        assert editor.configuration.to_dict() == original
    choice.setCurrentText("WGS84")
    assert editor.configuration.to_dict() == original
    assert editor.apply_position("vessel")
    assert editor.configuration.vessels[0].initial_state[::2] == pytest.approx((1823.456789, 987.654321), abs=1e-8)


def test_loss_editor_is_percentage_with_continuous_precision_preserved(editor):
    config = editor.configuration
    config.sensors[0].loss_probability = .123456789123
    config.sensors[0].channel_loss_probability = .987654321987
    editor.set_configuration(config)
    for key in ("loss_probability", "channel_loss_probability"):
        control = editor.sensor_fields[key]
        assert isinstance(control.slider, QtWidgets.QSlider)
        assert "%" in control.spin.suffix()
        assert control.value() == getattr(config.sensors[0], key)
    before = editor.configuration.to_dict()
    editor.sensor_fields["period"].setValue(7)
    assert editor.configuration.sensors[0].loss_probability == before["sensors"][0]["loss_probability"]
    editor.sensor_fields["loss_probability"].spin.setValue(12.3456789)
    assert editor.configuration.sensors[0].loss_probability == pytest.approx(.123456789)
    editor.sensor_fields["channel_loss_probability"].slider.setValue(250)
    assert editor.configuration.sensors[0].channel_loss_probability == .25


def test_accepting_waypoints_exposes_draft_immediately_and_can_restore_programme(editor):
    config = timed_configuration()
    editor.set_configuration(config)
    original = deepcopy(editor.configuration.to_dict())
    assert editor.begin_route_drawing(manoeuvre_policy="replace")
    assert editor.route_mode_info.text() == tr("Waypoint route draft")
    assert not editor.manoeuvre_table.isVisible()
    assert editor.configuration.to_dict() == original
    editor.restore_timed_programme()
    assert editor.route_mode_info.text() == tr("Timed manoeuvres")
    assert editor.configuration.to_dict() == original
    assert editor._route_draft is None


def test_route_ui_has_one_drawing_action_and_one_confirmation_pair(editor):
    labels = [button.text() for button in editor.findChildren(QtWidgets.QPushButton)]
    assert labels.count(tr("Draw route")) == 1
    assert tr("Draw freehand route") not in labels
    assert tr("Apply drawn route") not in labels
    assert labels.count(tr("Confirm route")) == 1
    assert labels.count(tr("Cancel route")) == 1
    assert {editor.route_draw_mode.itemData(i) for i in range(editor.route_draw_mode.count())} == {"points", "freehand"}




def test_invalid_pending_position_is_preserved_and_its_input_units_are_explicit(editor):
    choice, field = editor.vessel_position
    choice.setCurrentText("ENU")
    field.setText("not a position yet")
    editor.set_presentation({"distance_unit": "NM"})
    assert choice.currentText() == "ENU"
    assert field.text() == "not a position yet"
    assert field.property("positionUnit") == "m"
    assert "m" in field.toolTip()


def test_custom_name_is_primary_but_simulator_identifier_remains_in_properties(editor):
    editor.set_display_aliases(True)
    identifier = editor._selected_vessel().truth_id
    editor.vessel_name.setText("Test launch")
    editor._vessel_changed()
    editor._load_vessel(editor.vessel_list.currentRow())
    assert editor._vessel_label(editor._selected_vessel()) == "Test launch"
    assert editor.vessel_id.text() == "SV001"
    assert editor.vessel_id.toolTip() == identifier


def test_retained_timed_programme_can_be_explicitly_restored_after_confirmation(editor, monkeypatch):
    editor.set_configuration(timed_configuration())
    original = deepcopy(editor._selected_vessel().manoeuvres)
    assert editor.begin_route_drawing(manoeuvre_policy="replace")
    editor.handle_map_click(500, 200)
    editor.handle_map_click(900, 300)
    assert editor.finish_route_drawing()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
    assert editor.restore_timed_programme()
    assert editor._selected_vessel().manoeuvres == original
    assert not editor._selected_vessel().waypoints


def test_direct_waypoint_entry_retains_the_timed_programme_for_explicit_restore(editor, monkeypatch):
    editor.set_configuration(timed_configuration())
    original = deepcopy(editor._selected_vessel().manoeuvres)
    monkeypatch.setattr(editor, "_approve_manoeuvre_replacement", lambda *a, **k: True)
    editor.add_waypoint(500, 200)
    assert not editor._selected_vessel().manoeuvres
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
    assert editor.restore_timed_programme()
    assert editor._selected_vessel().manoeuvres == original
    assert not editor._selected_vessel().waypoints


def test_units_commit_pending_custom_name_instead_of_discarding_it(editor):
    editor.vessel_name.setText("Pending launch name")
    editor.set_presentation({"distance_unit": "NM"})
    assert editor.configuration.vessels[0].display_name == "Pending launch name"
    assert editor.vessel_name.text() == "Pending launch name"
