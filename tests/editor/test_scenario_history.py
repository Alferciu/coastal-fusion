"""Prepared scenario undo/redo is independent of runtime tracking and captures."""
from copy import deepcopy

import pytest
from PySide6 import QtCore, QtTest
from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    widget = ScenarioEditor()
    qtbot.addWidget(widget)
    widget.set_presentation({"distance_unit": "m", "speed_unit": "m/s", "coordinate_format": "WGS84"})
    configuration = ScenarioConfig(vessels=[VesselConfig(truth_id="kept-vessel", identity="224123456",
        initial_state=[1000., 4., 500., 1.], ais_class="A",
        waypoints=[{"east": 1500., "north": 600., "speed": 5.},
                   {"east": 2000., "north": 700., "speed": 6.}])],
        sensors=[SensorConfig(name="Radar", kind="radar", node_id="3d537c4b-59a1-4db9-9281-4ea44fc5a301")],
        annotations=[{"id": "kept-annotation", "kind": "line", "points": [[10., 20.], [30., 40.]], "label": "Kept"}])
    widget.set_configuration(configuration)
    return widget


def change_sensor_range(editor):
    editor.sensor_fields["max_range_m"].setValue(4321.)


def change_route(editor):
    editor.route_table.item(0, 3).setText("12")


def add_annotation(editor):
    editor.request_annotation("point")
    editor.handle_map_click(99., 88.)


@pytest.mark.parametrize("operation", [
    lambda e: e.handle_map_drag("sensor", e.configuration.sensors[0].source_id, 80., 90.),
    lambda e: e.handle_map_drag("vessel", "kept-vessel", 3000., 4000.),
    lambda e: e.set_sensor_orientation(e.configuration.sensors[0].source_id, 87.),
    lambda e: e.set_sensor_fov(e.configuration.sensors[0].source_id, 135.),
    change_sensor_range,
    lambda e: e.apply_vessel_velocity("kept-vessel", 19., 47.),
    lambda e: e.add_sensor("eoir"),
    lambda e: e.add_vessel(),
    lambda e: e.duplicate_sensor(),
    lambda e: e.duplicate_vessel(),
    lambda e: e.remove_sensor(),
    lambda e: e.remove_vessel(),
    lambda e: e.add_waypoint(3000., 800.),
    lambda e: e.clear_route(confirm=False),
    change_route,
    add_annotation,
    lambda e: e.delete_annotation("kept-annotation"),
    lambda e: e.handle_map_drag("annotation", "kept-annotation", 100., 150.),
], ids=["move-sensor", "move-vessel", "heading", "aperture", "range", "vector", "add-sensor",
         "add-vessel", "duplicate-sensor", "duplicate-vessel", "remove-sensor", "remove-vessel",
         "add-waypoint", "clear-route", "route-speed", "add-annotation",
         "delete-annotation", "move-annotation"])
def test_one_complete_edit_is_one_reversible_command(editor, operation):
    before = editor.configuration
    operation(editor)
    after = editor.configuration
    assert after != before
    assert editor.undo_stack.count() == 1 and editor.is_modified
    assert editor.undo()
    assert editor.configuration == before
    assert editor.redo()
    assert editor.configuration == after


def test_multiple_edits_keep_identity_and_invalidate_redo_branch(editor):
    original = editor.configuration
    sensor_id = original.sensors[0].source_id
    editor.handle_map_drag("vessel", "kept-vessel", 50., 60.)
    moved = editor.configuration
    editor.set_sensor_fov(sensor_id, 90.)
    aperture = editor.configuration
    duplicated_id = editor.duplicate_vessel()
    duplicated = editor.configuration
    assert editor.undo_stack.count() == 3
    assert editor.undo() and editor.configuration == aperture
    assert editor.undo() and editor.configuration == moved
    assert editor.undo() and editor.configuration == original
    assert editor.redo() and editor.configuration == moved
    assert editor.redo() and editor.configuration == aperture
    assert editor.redo() and editor.configuration == duplicated
    assert duplicated_id == editor.configuration.vessels[-1].truth_id
    assert editor.undo()
    editor.set_sensor_orientation(sensor_id, 42.)
    assert not editor.undo_stack.canRedo()
    assert len(editor.configuration.vessels) == 1


def test_multi_object_translation_is_one_command(editor):
    initial = editor.configuration
    selected = [("vessel", "kept-vessel"), ("sensor", initial.sensors[0].source_id)]
    editor.set_editable_selection(selected)
    editor.apply_group_translation(selected, 10., 20.)
    after = editor.configuration
    assert editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == initial
    assert editor.redo() and editor.configuration == after
    assert set(editor._editable_selection) == set(selected)


def test_drafts_and_cancellation_do_not_create_commands(editor):
    initial = editor.configuration
    editor.begin_route_drawing()
    editor.handle_map_click(2800., 700.)
    editor.handle_route_cursor(2900., 800.)
    editor.cancel_drawing()
    editor.request_annotation("line")
    editor.handle_map_click(10., 10.)
    editor.handle_annotation_cursor(20., 20.)
    editor.cancel_drawing()
    editor.request_placement("sensor")
    editor.cancel_drawing()
    assert editor.configuration == initial
    assert editor.undo_stack.count() == 0


def test_undo_cancels_staged_tools_then_restores_complete_state(editor):
    initial = editor.configuration
    editor.apply_vessel_velocity("kept-vessel", 12., 17.)
    requested = []
    editor.history_navigation_requested.connect(lambda: requested.append(True))
    editor.begin_route_drawing()
    editor.handle_map_click(2800., 700.)
    assert editor.undo()
    assert requested == [True]
    assert editor._pending_action is None and editor._route_draft is None
    assert "route_draft" not in editor._input_errors
    assert editor.configuration == initial


@pytest.mark.parametrize("state", ["running", "paused"])
def test_execution_blocks_undo_and_stop_preserves_history(editor, state):
    initial = editor.configuration
    editor.set_sensor_orientation(initial.sensors[0].source_id, 95.)
    modified = editor.configuration
    editor.set_execution_state(state)
    assert editor.undo() is False and editor.redo() is False
    assert editor.configuration == modified
    editor.set_execution_state("prepared")
    assert editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == initial


def test_save_clean_state_and_current_path_survive_navigation(editor, scenario_library):
    editor.catalog = scenario_library
    destination = scenario_library.own_dir / "saved.json"
    editor.apply_vessel_velocity("kept-vessel", 9., 73.)
    editor.save_scenario(destination)
    assert not editor.is_modified and editor.current_path == destination
    assert editor.undo() and editor.is_modified
    assert editor.current_path == destination
    assert editor.redo() and not editor.is_modified
    assert editor.current_path == destination


def test_new_and_loaded_scenario_clear_history(editor, tmp_path):
    path = tmp_path / "other.json"
    other = ScenarioConfig(vessels=[VesselConfig(truth_id="other-vessel")])
    other.save(path)
    editor.add_vessel()
    assert editor.undo_stack.canUndo()
    editor.open_scenario(path)
    assert editor.undo_stack.count() == 0 and not editor.undo()
    assert editor.current_path == path
    editor.add_vessel()
    editor.new_scenario()
    assert not editor.undo() and not editor.configuration.vessels


def test_whole_form_configuration_edit_is_reversible_and_keeps_save_path(editor, tmp_path):
    editor.current_path = tmp_path / "keep.json"
    before = editor.configuration
    replacement = deepcopy(before)
    replacement.name = "Applied technical edit"
    replacement.vessels.append(VesselConfig(truth_id="from-form", identity="224987654"))
    editor.edit_configuration(replacement)
    assert editor.undo_stack.count() == 1
    assert editor.current_path == tmp_path / "keep.json"
    assert editor.undo() and editor.configuration == before
    assert editor.redo() and editor.configuration == replacement


def test_first_automatic_origin_and_cancelled_placement_have_no_undo_step(editor):
    editor.new_scenario()
    editor.set_origin_provider(lambda: (37.1, -1.2, 0.))
    assert editor.ensure_local_reference()
    editor.cancel_drawing()
    assert editor.undo_stack.count() == 0
    identifier = editor.add_vessel()
    anchored = editor.configuration
    assert editor.undo_stack.count() == 1
    assert editor.undo() and not editor.configuration.vessels
    assert editor.origin_confirmed
    assert editor.configuration.origin_latitude == 37.1
    assert editor.redo()
    assert editor.configuration == anchored and editor.configuration.vessels[0].truth_id == identifier


def test_undo_limit_is_bounded(editor):
    sensor = editor.configuration.sensors[0]
    for index in range(110):
        editor.set_sensor_orientation(sensor.source_id, index + 1.)
    assert editor.undo_stack.undoLimit() == 100
    assert editor.undo_stack.count() == 100


def test_route_replacement_restores_timed_programme_and_its_edit_context(editor):
    config = editor.configuration
    config.vessels[0].waypoints = []
    config.vessels[0].manoeuvres = [{"time": 10., "east_velocity": 2., "north_velocity": 3.}]
    editor.set_configuration(config)
    before = editor.configuration
    assert editor.add_waypoint(1600., 800., manoeuvre_policy="replace") is not False
    after = editor.configuration
    retained = deepcopy(editor._saved_timed_programmes)
    assert not after.vessels[0].manoeuvres and retained["kept-vessel"]
    assert editor.undo() and editor.configuration == before
    assert editor._saved_timed_programmes == {}
    assert editor.redo() and editor.configuration == after
    assert editor._saved_timed_programmes == retained


def test_complete_route_draft_commits_once_and_undo_restores_the_original_route(editor):
    before = editor.configuration
    assert editor.begin_route_drawing(operation="replace")
    for point in ((2500., 800.), (3000., 900.), (3500., 1000.)):
        editor.handle_map_click(*point)
    assert editor.undo_stack.count() == 0
    assert editor.finish_route_drawing()
    assert editor.undo_stack.count() == 1
    after = editor.configuration
    assert editor.undo() and editor.configuration == before
    assert editor.redo() and editor.configuration == after


def test_edited_stack_destruction_disconnects_editor_notifications(qtbot):
    for _ in range(3):
        widget = ScenarioEditor()
        notifications = QtTest.QSignalSpy(widget.history_changed)
        widget.add_vessel()
        assert notifications.count() > 0 and widget.undo_stack.canUndo()
        assert widget.undo() and widget.redo()
        destroyed = QtTest.QSignalSpy(widget.destroyed)
        widget.close()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        qtbot.wait(1)
        assert destroyed.count() == 1
