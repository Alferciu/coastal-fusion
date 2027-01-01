"""Vessel editing transactions, explicit route speed and ordinary AIS choices."""
from copy import deepcopy
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.presentation_units import speed_from_mps, speed_to_mps
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog
from coastal_fusion.i18n import set_language


@pytest.fixture
def editor(qtbot):
    widget = ScenarioEditor()
    widget.set_presentation({"distance_unit": "m", "speed_unit": "m/s", "coordinate_format": "WGS84"})
    qtbot.addWidget(widget)
    return widget


def configure(editor, *, speed=0., waypoints=(), manoeuvres=(), ais_class="fixed"):
    config = ScenarioConfig(interactive=True, vessels=[VesselConfig(initial_state=[1000., speed, 500., 0.],
        waypoints=deepcopy(list(waypoints)), manoeuvres=deepcopy(list(manoeuvres)), ais_class=ais_class)])
    editor.set_configuration(config)
    return editor._selected_vessel()


@pytest.mark.parametrize("speed", [1., 5., 25.])
def test_new_route_legs_inherit_configured_initial_speed(editor, speed):
    vessel = configure(editor, speed=speed)
    editor.add_waypoint(1200, 600)
    editor.route_add.click()
    assert [point["speed"] for point in vessel.waypoints] == pytest.approx([speed, speed])
    assert vessel.initial_state == [1000., speed, 500., 0.]


def test_stopped_vessel_needs_explicit_route_speed_without_starting_motion(editor):
    vessel = configure(editor)
    assert editor.route_speed.value() == 0
    assert editor.add_waypoint(1200, 600) is False
    assert vessel.waypoints == []
    editor.route_speed.setValue(6.)
    editor.add_waypoint(1200, 600)
    assert vessel.waypoints == [{"east": 1200., "north": 600., "speed": 6.}]
    assert vessel.initial_state[1::2] == [0., 0.]


@pytest.mark.parametrize("freehand", [False, True])
def test_zero_speed_draft_survives_until_explicit_navigation_speed(editor, freehand):
    vessel = configure(editor)
    if freehand:
        editor.request_freehand_route()
        editor.handle_freehand_route([(1100., 500.), (1200., 600.), (1400., 700.)])
    else:
        assert editor.begin_route_drawing()
        editor.handle_map_click(1100., 500.)
        editor.handle_map_click(1200., 600.)
    assert editor.finish_route_drawing() is False
    assert vessel.waypoints == []
    assert editor._route_draft is not None or editor._route_preview is not None
    editor.route_speed.setValue(4.)
    assert editor.finish_route_drawing() is True
    assert vessel.waypoints and all(point["speed"] == 4. for point in vessel.waypoints)
    assert vessel.initial_state[1::2] == [0., 0.]


def test_rejected_zero_speed_does_not_remove_timed_programme(editor, monkeypatch):
    programme = [{"time": 1., "east_velocity": 2., "north_velocity": 0.}]
    vessel = configure(editor, manoeuvres=programme)
    monkeypatch.setattr(editor, "_approve_manoeuvre_replacement", lambda *_: True)
    assert editor.add_waypoint(1100., 500.) is False
    assert vessel.manoeuvres == programme and vessel.waypoints == []
    editor.begin_route_drawing(manoeuvre_policy="replace")
    editor.handle_map_click(1100., 500.)
    assert editor.finish_route_drawing() is False
    assert vessel.manoeuvres == programme
    editor.route_speed.setValue(2.)
    assert editor.finish_route_drawing()
    assert vessel.manoeuvres == []
    assert editor._saved_timed_programmes[vessel.truth_id] == programme


def test_apply_route_speed_entire_then_selected_keeps_individual_leg_edits(editor):
    points = [{"east": 1100.+100*i, "north": 500., "speed": 2.+i} for i in range(3)]
    vessel = configure(editor, speed=2., waypoints=points)
    editor.route_speed.setValue(5.)
    assert editor.apply_route_speed()
    assert [point["speed"] for point in vessel.waypoints] == [5., 5., 5.]
    editor.route_table.clearSelection()
    editor.route_table.setRangeSelected(QtWidgets.QTableWidgetSelectionRange(1, 0, 1, 3), True)
    editor.route_speed.setValue(7.)
    assert editor.apply_route_speed(selected=True)
    assert [point["speed"] for point in vessel.waypoints] == [5., 7., 5.]
    editor.route_table.item(2, 3).setText("8")
    assert [point["speed"] for point in vessel.waypoints] == [5., 7., 8.]
    assert vessel.initial_state[1] == 2.


def test_empty_selection_and_zero_speed_do_not_modify_route(editor):
    vessel = configure(editor, speed=2., waypoints=[{"east": 1200., "north": 600., "speed": 3.}])
    editor.route_table.clearSelection()
    editor.route_speed.setValue(4.)
    assert editor.apply_route_speed(selected=True) is False
    editor.route_speed.setValue(0.)
    assert editor.apply_route_speed() is False
    assert vessel.waypoints[0]["speed"] == 3.


@pytest.mark.parametrize("speed", [31., 1000.])
def test_explicit_high_route_speed_is_accepted_without_changing_initial_motion(editor, speed):
    vessel = configure(editor, speed=2., waypoints=[{"east": 1200., "north": 600., "speed": 3.}])
    editor.route_speed.setValue(speed)
    assert editor.apply_route_speed()
    assert vessel.waypoints == [{"east": 1200., "north": 600., "speed": speed}]
    assert vessel.initial_state == [1000., 2., 500., 0.]


def test_clear_route_requires_confirmation_and_preserves_other_vessels(editor, monkeypatch):
    first = configure(editor, waypoints=[{"east": 1200., "north": 600., "speed": 3.}])
    second = VesselConfig(truth_id="other", initial_state=[10., 1., 20., 0.], identity="224000002",
        waypoints=[{"east": 50., "north": 20., "speed": 1.}])
    config = editor.configuration
    config.vessels.append(second)
    editor.set_configuration(config)
    first = editor._selected_vessel()
    before = deepcopy(second)
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *_: QtWidgets.QMessageBox.StandardButton.No)
    assert editor.clear_route() is False
    assert first.waypoints
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *_: QtWidgets.QMessageBox.StandardButton.Yes)
    assert editor.clear_route()
    assert first.waypoints == [] and editor.configuration.vessels[1] == before
    assert editor._selected_vessel() is first
    assert editor.route_table.rowCount() == 0


def test_clear_route_cancels_preview_without_erasing_timed_programme(editor):
    programme = [{"time": 1., "east_velocity": 2., "north_velocity": 0.}]
    vessel = configure(editor, manoeuvres=programme)
    editor.begin_route_drawing(manoeuvre_policy="replace")
    editor.handle_map_click(1100., 500.)
    assert editor.clear_route(confirm=False)
    assert vessel.manoeuvres == programme and vessel.waypoints == []
    assert editor._route_draft is None and editor._route_preview is None


@pytest.mark.parametrize("state", ["running", "paused"])
def test_route_mutations_are_blocked_during_execution(editor, state):
    configure(editor, speed=2., waypoints=[{"east": 1200., "north": 600., "speed": 3.}])
    before = editor.configuration.to_dict()
    editor.set_execution_state(state)
    editor.apply_route_speed()
    editor.clear_route(confirm=False)
    editor.add_waypoint()
    assert editor.configuration.to_dict() == before


def test_route_speed_unit_changes_do_not_mutate_scientific_configuration(editor):
    configure(editor, speed=3.)
    editor.route_speed.setValue(7.1234567)
    before = editor.configuration.to_dict()
    for unit in ("kt", "m/s", "kt"):
        editor.set_presentation({"speed_unit": unit})
        assert speed_to_mps(editor.route_speed.value(), unit) == pytest.approx(7.1234567, abs=1e-8)
        assert editor.configuration.to_dict() == before


def test_new_configuration_replaces_stale_route_speed(editor):
    configure(editor, speed=2.)
    editor.route_speed.setValue(9.)
    configure(editor, speed=5.)
    assert editor.route_speed.value() == 5.


def test_duplicate_vessel_initializes_route_speed_from_the_copy(editor):
    configure(editor, speed=5.)
    editor.duplicate_vessel()
    assert editor.route_speed.value() == 5.
    editor.add_waypoint(1200., 600.)
    assert editor._selected_vessel().waypoints[0]["speed"] == 5.


def test_fixed_existing_vessel_roundtrips_and_new_vessel_is_explicit_class_b(editor):
    configure(editor, ais_class="fixed")
    original = editor.configuration.to_dict()
    assert editor.vessel_fixed_cadence.isChecked()
    assert editor.vessel_ais_class.findData("fixed") == -1
    assert editor.vessel_ais_class.currentIndex() == -1
    assert editor.get_configuration().to_dict() == original
    editor.vessel_name.setText("Explicit name")
    editor._vessel_changed()
    assert editor.configuration.vessels[0].ais_class == "fixed"
    editor.add_vessel()
    assert editor._selected_vessel().ais_class == "B_CS"
    assert VesselConfig().ais_class == "fixed"


def test_receiver_interval_is_defined_in_sensor_form_only(editor):
    config = ScenarioConfig(sensors=[SensorConfig(kind="ais", name="First AIS", period=7.25),
        SensorConfig(kind="ais", name="Second AIS", period=12.5)])
    editor.set_configuration(config)
    for index, period in enumerate((7.25, 12.5)):
        editor.sensor_list.setCurrentRow(index)
        assert editor.sensor_fields["period"].value() == period
        assert "experimental" in editor._sensor_labels["period"].text().lower()
    assert not hasattr(editor, "vessel_fixed_periods")
    before = editor.configuration.to_dict()
    editor.set_presentation({"speed_unit": "kt"})
    assert editor.configuration.to_dict() == before


@pytest.mark.parametrize("language, speed_word, turn_word, status_word",
                         [("en_GB", "speed", "turns", "status"), ("es_ES", "velocidad", "giros", "estado")])
def test_ordinary_ais_tooltips_explain_each_option(editor, qtbot, language, speed_word, turn_word, status_word):
    set_language(language, persist=False)
    configure(editor, ais_class="B_CS")
    form = VesselCreationDialog({"speed_unit": "kt"})
    qtbot.addWidget(form)
    for combo in (editor.vessel_ais_class, form.ais_equipment):
        tooltips = {}
        for key in ("A", "B_SO", "B_CS", "none"):
            index = combo.findData(key)
            combo.setCurrentIndex(index)
            tooltip = combo.itemData(index, QtCore.Qt.ItemDataRole.ToolTipRole)
            assert tooltip == combo.toolTip()
            tooltips[key] = tooltip
        for key in ("A", "B_SO", "B_CS"):
            assert speed_word in tooltips[key]
            assert (turn_word in tooltips[key]) == (key != "B_CS")
            assert (status_word in tooltips[key]) == (key == "A")
        assert "AIS" in tooltips["none"]
        assert len(set(tooltips.values())) == 4
    assert "AIS" in editor.vessel_fixed_cadence.toolTip()


def test_experimental_override_does_not_lose_explicit_ordinary_selection(editor):
    vessel = configure(editor, ais_class="A")
    editor.vessel_fixed_cadence.setChecked(True)
    assert vessel.ais_class == "fixed" and editor.vessel_ais_class.currentIndex() == -1
    editor.vessel_fixed_cadence.setChecked(False)
    assert vessel.ais_class == "A" and editor.vessel_ais_class.currentData() == "A"


@pytest.mark.parametrize("width,height", [(640, 640), (420, 430)])
def test_vessel_form_keeps_one_scroll_area_at_supported_sizes(qtbot, width, height):
    form = VesselCreationDialog({"speed_unit": "kt"})
    qtbot.addWidget(form)
    with qtbot.waitExposed(form):
        form.show()
        form.resize(width, height)
    original_size = form.size()
    scroll = form.form_scroll
    assert form.findChildren(QtWidgets.QScrollArea) == [scroll]
    for key in ("A", "B_SO", "B_CS", "none"):
        form.ais_equipment.setCurrentIndex(form.ais_equipment.findData(key))
        assert form.vessel_configuration().ais_class == key
        assert form.size() == original_size
        if scroll.viewport().width() >= form.form_content.minimumSizeHint().width():
            assert scroll.horizontalScrollBar().maximum() == 0
        assert form.buttons.isVisible()
    assert not form.findChildren(QtWidgets.QToolButton)


def test_explicit_real_equipment_replaces_fixed_without_unrelated_changes(editor):
    vessel = configure(editor, ais_class="fixed")
    assert editor.vessel_ais_class.isEnabled()
    editor.vessel_name.setText("Kept fixed")
    editor._vessel_changed()
    assert vessel.ais_class == "fixed" and editor.vessel_fixed_cadence.isChecked()
    editor.vessel_ais_class.setCurrentIndex(editor.vessel_ais_class.findData("B_CS"))
    assert vessel.ais_class == "B_CS" and not editor.vessel_fixed_cadence.isChecked()
    assert vessel.display_name == "Kept fixed"


def test_insertion_keeps_selected_leg_speed_instead_of_overriding_a_route(editor):
    vessel = configure(editor, speed=5., waypoints=[{"east": 100., "north": 20., "speed": 3.},
        {"east": 300., "north": 40., "speed": 4.}])
    editor.route_table.setCurrentCell(0, 0)
    editor.route_speed.setValue(7.)
    editor.route_add.click()
    assert vessel.waypoints == [{"east": 100., "north": 20., "speed": 3.},
        {"east": 200., "north": 30., "speed": 3.}, {"east": 300., "north": 40., "speed": 4.}]
    assert editor.route_table.currentRow() == 1
    editor.route_add.click()
    assert vessel.waypoints[2] == {"east": 250., "north": 35., "speed": 3.}
    assert editor.route_table.currentRow() == 2
    editor.route_table.clearSelection()
    editor.route_add.click()
    assert vessel.waypoints[-1] == {"east": 400., "north": 40., "speed": 7.}
    assert editor.route_table.currentRow() == 4
    editor.undo()
    assert len(editor.configuration.vessels[0].waypoints) == 4
    editor.redo()
    assert editor.configuration.vessels[0].waypoints[-1] == {"east": 400., "north": 40., "speed": 7.}


def test_f5_vector_request_keeps_one_form_draft_and_no_creation_side_effect(qtbot):
    form = VesselCreationDialog({"speed_unit": "kt"}, speed=0., heading=180.)
    qtbot.addWidget(form)
    form.display_name.setText("Graphical draft")
    form.identity.setText("224123456")
    requested, submitted = [], []
    form.vector_requested.connect(requested.append)
    form.vessel_submitted.connect(submitted.append)
    form.vector_button.click()
    assert len(requested) == 1 and submitted == []
    vessel = requested[0]
    assert vessel.display_name == "Graphical draft" and vessel.identity == "224123456"
    assert vessel.initial_state[1::2] == [0., 0.]
    assert vessel.ais_class == "B_CS"
    assert form.ais_equipment.findData("fixed") == -1
    assert vessel.process_noise == 0


def test_normal_form_map_placement_still_uses_exact_entered_motion(qtbot):
    form = VesselCreationDialog({"speed_unit": "m/s"}, speed=12.5, heading=90.)
    qtbot.addWidget(form)
    requested = []
    form.position_requested.connect(requested.append)
    form.pick_button.click()
    assert len(requested) == 1
    assert requested[0].initial_state[1] == pytest.approx(12.5)
    assert requested[0].initial_state[3] == pytest.approx(0., abs=1e-12)


def test_advanced_free_motion_noise_preserves_existing_configuration(editor):
    config = ScenarioConfig(vessels=[VesselConfig(process_noise=125.0, ais_class="B_CS")])
    editor.set_configuration(config)
    assert editor.vessel_details.isHidden()
    assert editor.vessel_noise.value() == 125.0
    editor.vessel_name.setText("Renamed vessel")
    editor._vessel_changed()
    edited = editor.configuration.vessels[0]
    assert (edited.process_noise, edited.ais_class) == (125.0, "B_CS")
    editor.vessel_noise.setValue(.35)
    assert editor.configuration.vessels[0].process_noise == pytest.approx(.35)
