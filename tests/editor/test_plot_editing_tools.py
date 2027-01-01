"""Simulator editor transactions and real Qt map gestures leave estimators alone."""
from copy import deepcopy
import math

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.edit_helpers import PresentationAliases, simplify_route, translate_editable
from coastal_fusion.map_view import MapWidget
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    qtbot.addWidget(view)
    yield view
    view.close()


@pytest.fixture
def map_widget(qtbot):
    view = MapWidget()
    qtbot.addWidget(view)
    view.resize(1000, 700)
    view.show()
    view.update_scene(None, None, ScenarioConfig())
    view.set_editing_enabled(True)
    view.setRange(xRange=(-1500, 2500), yRange=(-1500, 2000), padding=0)
    qtbot.wait(30)
    yield view
    view.close()


def pixel(view, east, north):
    return view.mapFromScene(view.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def drag(view, qtbot, points):
    positions = [pixel(view, *point) for point in points]
    qtbot.mousePress(view.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=positions[0])
    for position in positions[1:]:
        local = QtCore.QPointF(position)
        event = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, local,
            QtCore.QPointF(view.viewport().mapToGlobal(position)), QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(view.viewport(), event)
        QtWidgets.QApplication.processEvents()
    qtbot.mouseRelease(view.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=positions[-1])


def test_rdp_preserves_bends_endpoints_and_rejects_invalid_values():
    route = [(0, 0), (1, .01), (2, 0), (2, 1), (2, 2)]
    assert simplify_route(route, .1) == [(0, 0), (2, 0), (2, 2)]
    assert simplify_route([(0, 0), (0, 0), (1, 1)], 0) == [(0, 0), (1, 1)]
    with pytest.raises(ValueError):
        simplify_route(route, -1)
    with pytest.raises(ValueError):
        simplify_route([(0, math.nan)], 1)


def test_group_translation_moves_whole_route_only_once_and_retains_circle_radius():
    config = ScenarioConfig()
    vessel = config.vessels[0]
    vessel.waypoints = [{"east": 100, "north": 200, "speed": 3}]
    config.annotations = [{"id": "circle", "kind": "circle", "points": [[1, 2]], "radius_m": 50}]
    sensor = config.sensors[0]
    before = deepcopy(config)
    translate_editable(config, [("vessel", vessel.truth_id), ("waypoint", vessel.truth_id+":0"),
        ("sensor", sensor.source_id), ("annotation", "circle"), ("track", "T001")], 30, -10)
    assert vessel.waypoints[0] == {"east": 130, "north": 190, "speed": 3}
    assert vessel.initial_state[0] == before.vessels[0].initial_state[0]+30
    assert sensor.east == before.sensors[0].east+30
    assert config.annotations[0]["points"] == [[31, -8]]
    assert config.annotations[0]["radius_m"] == 50


def test_ui_aliases_are_stable_and_do_not_replace_technical_ids(editor, map_widget):
    ids = [v.truth_id for v in editor.configuration.vessels]
    editor.set_display_aliases(True)
    assert editor.vessel_list.item(0).text().startswith("SV001")
    assert editor.vessel_list.item(0).data(QtCore.Qt.ItemDataRole.UserRole) == ids[0]
    editor.vessel_name.setText("Copy")
    editor._vessel_changed()
    assert "Copy" in editor.vessel_list.item(0).text()
    map_widget.set_display_aliases(True)
    assert map_widget.display_track_identifier("TR001") == "TR001"
    assert map_widget.display_vessel_identifier(map_widget.configuration.vessels[0].truth_id) == "SV001"
    assert [v.truth_id for v in editor.configuration.vessels] == ids
    aliases = PresentationAliases()
    assert aliases.vessel("a") == "SV001" and aliases.vessel("b") == "SV002" and aliases.vessel("a") == "SV001"


def test_shared_aliases_match_when_new_scenario_replaces_placeholder(editor, map_widget):
    aliases = PresentationAliases()
    editor.set_display_aliases(True, aliases=aliases)
    map_widget.set_display_aliases(True, aliases=aliases)
    config = ScenarioConfig()
    config.vessels[0].truth_id = "new-private-uuid"
    config.vessels[0].display_name = "SV001"
    editor.set_configuration(config)
    map_widget.update_scene(None, None, config)
    assert editor.vessel_list.item(0).text().startswith("SV001 · 224")
    assert map_widget.display_vessel_identifier("new-private-uuid") == "SV001"


def test_shared_alias_names_need_no_private_vessel_config_in_a_display(map_widget):
    aliases = PresentationAliases()
    aliases.vessel("simulated-id", "Copy")
    map_widget.set_display_aliases(True, aliases=aliases)
    map_widget.update_scene(None, None, ScenarioConfig(vessels=[], sensors=[]))
    assert map_widget.display_vessel_identifier("simulated-id") == "Copy"
    assert map_widget.configuration.vessels == []
    aliases.vessel("simulated-id", "New name")
    assert map_widget.display_vessel_identifier("simulated-id") == "New name"
    aliases.vessel("simulated-id", "")
    assert map_widget.display_vessel_identifier("simulated-id") == "SV001"
    aliases.clear()
    assert aliases.vessels == aliases.names == {}


def test_insert_waypoint_is_local_and_end_action_is_explicit(editor):
    vessel = editor._selected_vessel()
    vessel.waypoints = [{"east": 100, "north": 20, "speed": 3}, {"east": 300, "north": 40, "speed": 4}]
    editor._load_vessel(0)
    editor.route_table.setCurrentCell(0, 0)
    editor.route_add.click()
    assert vessel.waypoints[1] == {"east": 200, "north": 30, "speed": 3}
    editor.route_end.setCurrentIndex(editor.route_end.findData("repeat"))
    assert vessel.route_end == "repeat" and not hasattr(vessel, "loop_route")
    editor.route_end.setCurrentIndex(editor.route_end.findData("stop"))
    assert vessel.route_end == "stop"


def test_freehand_preview_is_reviewed_before_committing_and_is_cancelable(editor):
    before = editor.configuration.to_dict()
    editor.request_freehand_route()
    editor.handle_freehand_route([(0, 0), (20, 1), (50, 0), (100, 0), (100, 100)])
    assert editor.configuration.to_dict() == before
    assert len(editor._route_preview["points"]) == 3
    assert editor.apply_drawn_route()
    assert len(editor._selected_vessel().waypoints) == 3
    saved = editor.configuration.to_dict()
    editor.request_freehand_route()
    editor.handle_freehand_route([(0, 0), (1, 1)])
    editor.cancel_drawing()
    assert editor._route_preview is None and editor.configuration.to_dict() == saved


def test_group_delete_is_transactional_ignores_track_ids_and_obeys_lock(editor):
    identifier = editor._selected_vessel().truth_id
    sensor_id = editor._selected_sensor().source_id
    editor.set_editing_enabled(False)
    editor.delete_editable_selection([("vessel", identifier)], confirm=False)
    assert any(v.truth_id == identifier for v in editor.configuration.vessels)
    editor.set_editing_enabled(True)
    assert not editor.delete_editable_selection([("track", "T001")], confirm=False)
    assert editor.delete_editable_selection([("vessel", identifier), ("sensor", sensor_id)], confirm=False)
    assert all(v.truth_id != identifier for v in editor.configuration.vessels)
    assert all(s.source_id != sensor_id for s in editor.configuration.sensors)


def test_source_availability_and_ais_equipment_are_independent_of_classification(editor):
    editor.vessel_availability["eoir"].setChecked(False)
    editor.vessel_ais_class.setCurrentIndex(editor.vessel_ais_class.findData("B_CS"))
    editor.vessel_navigation.setCurrentIndex(editor.vessel_navigation.findData("moored"))
    vessel = editor.configuration.vessels[0]
    assert not vessel.eoir_enabled and vessel.radar_enabled and vessel.ais_enabled
    assert vessel.ais_class == "B_CS" and vessel.navigation_status == "moored"
    assert vessel.classification == "Small boat"


def test_route_visibility_only_changes_presentation_and_handles(map_widget):
    config = map_widget.configuration
    vessel = config.vessels[0]
    vessel.waypoints = [{"east": 1100, "north": 600, "speed": 2}]
    saved = config.to_dict()
    map_widget.refresh()
    assert map_widget.items_by_layer["routes"]
    map_widget.set_route_visibility("none")
    assert not map_widget.items_by_layer.get("routes")
    map_widget.set_route_visibility("selected", vessel.truth_id)
    assert map_widget.items_by_layer["routes"]
    assert config.to_dict() == saved


def test_ctrl_click_selects_editable_objects_and_delete_emits_only_their_ids(map_widget, qtbot):
    # The generic preset co-locates sources; separate them to test two distinct targets.
    for index, sensor in enumerate(map_widget.configuration.sensors):
        sensor.east, sensor.north = -1000 + index * 400, -500
    map_widget.refresh()
    first = map_widget.configuration.sensors[0]
    vessel = map_widget.configuration.vessels[0]
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(map_widget, first.east, first.north))
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.ControlModifier, pos=pixel(map_widget, vessel.initial_state[0], vessel.initial_state[2]))
    assert set(map_widget._editable_selection) == {("sensor", first.source_id), ("vessel", vessel.truth_id)}
    with qtbot.waitSignal(map_widget.editable_delete_requested) as request:
        qtbot.keyClick(map_widget, QtCore.Qt.Key.Key_Delete)
    assert set(map(tuple, request.args[0])) == set(map_widget._editable_selection)
    assert map_widget.configuration.sensors and map_widget.configuration.vessels


def test_rectangle_and_freehand_are_real_scene_gestures(map_widget, qtbot):
    # Empty area begins a rectangle; it selects only editable anchors.
    drag(map_widget, qtbot, [(-600, -600), (300, 100), (1500, 1000)])
    assert map_widget._editable_selection
    assert all(kind in {"vessel", "sensor", "waypoint", "annotation"} for kind, _ in map_widget._editable_selection)
    map_widget.set_interaction_mode("route_freehand")
    with qtbot.waitSignal(map_widget.route_drawn) as drawn:
        drag(map_widget, qtbot, [(-500, -500), (0, 0), (300, 0), (300, 500)])
    assert len(drawn.args[0]) >= 3 and map_widget.interaction_mode == "select"


def test_group_move_uses_one_delta_signal_and_never_single_object_callback(map_widget, qtbot):
    config = map_widget.configuration
    keys = [("vessel", config.vessels[0].truth_id), ("sensor", config.sensors[0].source_id)]
    map_widget.set_editable_selection(keys)
    moved, singles = [], []
    map_widget.editable_move_requested.connect(lambda *args: moved.append(args))
    map_widget.object_dragged.connect(lambda *args: singles.append(args))
    target = map_widget._item_pool[("edit_handles", "target", keys[0])]
    origin = config.vessels[0].initial_state
    target.setPos(origin[0]+40, origin[2]-15)
    map_widget._object_finished(*keys[0], target)
    assert len(moved) == 1 and moved[0][1:] == (40, -15) and singles == []


def test_route_tools_reset_without_removing_annotations_or_measurements(map_widget, qtbot):
    map_widget.configuration.annotations = [{"id": "saved", "kind": "circle", "points": [[0, 0]], "radius_m": 100}]
    map_widget.set_route_preview([(0, 0), (100, 100)])
    map_widget.set_interaction_mode("route_freehand")
    with qtbot.waitSignal(map_widget.route_cancel_requested):
        qtbot.keyClick(map_widget, QtCore.Qt.Key.Key_Escape)
    assert not map_widget._route_preview and not map_widget._freehand_points
    assert map_widget.configuration.annotations[0]["radius_m"] == 100
    map_widget.reset_session()
    assert not map_widget._editable_selection and map_widget.interaction_mode == "select"


def test_measurement_selection_and_delete_still_work_while_editing(map_widget, qtbot):
    measure = map_widget.add_measurement({"kind": "point", "point": [-800, -800]},
        {"kind": "point", "point": [800, -800]})
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(map_widget, -400, -800))
    assert map_widget.selected_measurement == measure and map_widget._editable_selection == []
    qtbot.keyClick(map_widget, QtCore.Qt.Key.Key_Delete)
    assert not map_widget.measurements and map_widget.configuration.vessels and map_widget.configuration.sensors


def test_freehand_and_group_selection_remain_usable_after_repeated_resets(map_widget, qtbot):
    config = deepcopy(map_widget.configuration)
    received = []
    map_widget.route_drawn.connect(received.append)
    for _ in range(5):
        map_widget.reset_session()
        map_widget.update_scene(None, None, config)
        map_widget.set_editing_enabled(True)
        map_widget.set_interaction_mode("route_freehand")
        drag(map_widget, qtbot, [(-700, -600), (-100, -100), (400, 200)])
        assert map_widget.interaction_mode == "select"
        map_widget.set_editable_selection([("vessel", config.vessels[0].truth_id)])
        assert len(map_widget._editable_selection) == 1
        qtbot.keyClick(map_widget, QtCore.Qt.Key.Key_Escape)
        assert map_widget.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    assert len(received) == 5
