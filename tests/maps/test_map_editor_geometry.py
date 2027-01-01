"""Map geometry and editor gestures, separate from fusion/association logic."""

from copy import deepcopy
from dataclasses import asdict
import math

import pytest
from PySide6 import QtCore, QtGui

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.geometry import enu_to_wgs84
from coastal_fusion.map_view import MapWidget, _MapPointerEvent
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.simulation import ControlledWorld, ReferenceWorld
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


def test_pure_initial_and_route_speeds_have_no_class_or_actuator_cap():
    config = ScenarioConfig(interactive=True, live_limits={"max_speed": 12.})
    vessel = config.vessels[0]
    vessel.initial_state = [0., 300., 0., 400.]
    vessel.waypoints = [dict(east=10000., north=0., speed=700.)]
    config.validate()
    assert ControlledWorld(config).at(0)[0].state == (0., 700., 0., 0.)
    vessel.classification = "Large ship"
    config.validate()
    assert ControlledWorld(config).at(0)[0].state == (0., 700., 0., 0.)


def test_pure_default_control_speed_has_no_implicit_thirty_metres_cap():
    config = ScenarioConfig(interactive=True)
    config.vessels[0].initial_state = [0., 80., 0., 0.]
    config.control_events = [dict(time=0., vessel_id="vessel-1", action="course", heading_deg=90., speed=120.)]
    world = ControlledWorld(config)
    assert math.isinf(world.max_speed)
    assert world.at(1)[0].state[1] == pytest.approx(82.)
    explicit = deepcopy(config)
    explicit.live_limits = {"max_speed": 90.}
    assert ControlledWorld(explicit).at(10)[0].state[1] == pytest.approx(90.)


def test_pure_simulator_command_records_requested_speed_without_default_clamping(monkeypatch):
    config = ScenarioConfig(interactive=True)
    simulator = SimulatorService(config, ("127.0.0.1", 50000), None)
    simulator._world = ControlledWorld(config)
    simulator._state = "paused"
    monkeypatch.setattr(simulator, "_publish_display", lambda: None)
    event = simulator.command("vessel-1", "course", heading_deg=90., speed=1000.)
    assert event["speed"] == 1000. and "limited" not in event
    assert config.control_events == []


def test_pure_route_and_time_zero_manoeuvre_keep_their_documented_precedence():
    config = ScenarioConfig()
    config.vessels[0].initial_state = [50., 300., 70., 400.]
    config.vessels[0].waypoints = [dict(east=50., north=170., speed=4.)]
    before = config.to_dict()
    assert ControlledWorld(config).at(0)[0].state == (50., 0., 70., 4.)
    assert config.to_dict() == before
    config.vessels[0].waypoints = []
    config.vessels[0].manoeuvres = [dict(time=0., east_velocity=-2., north_velocity=3.)]
    assert ControlledWorld(config).at(0)[0].state == (50., -2., 70., 3.)


def test_pure_finite_components_cannot_hide_an_overflowing_speed():
    config = ScenarioConfig()
    config.vessels[0].initial_state = [0., 1.7e308, 0., 1.7e308]
    with pytest.raises(ValueError, match="finite"):
        config.validate()


@pytest.mark.parametrize("world_type", [ReferenceWorld, ControlledWorld])
def test_pure_derived_numeric_overflow_has_a_clear_error(world_type):
    config = ScenarioConfig(duration=4., truth_step=2.)
    config.vessels[0].initial_state = [0., 1e308, 0., 0.]
    config.validate()
    with pytest.warns(RuntimeWarning, match="overflow encountered in matmul"):
        with pytest.raises(ValueError, match="finite numeric representation"):
            world_type(config).at(2.)


@pytest.fixture
def editor(qtbot):
    widget = ScenarioEditor()
    qtbot.addWidget(widget)
    return widget


@pytest.fixture
def map_widget(qtbot):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.resize(950, 700)
    widget.show()
    qtbot.waitExposed(widget)
    widget.set_simulator_context(True)
    widget.set_editing_enabled(True)
    widget.update_scene(None, None, ScenarioConfig())
    widget.setRange(xRange=(-500, 500), yRange=(-500, 500), padding=0)
    return widget


def test_automatic_reference_is_requested_only_once_on_first_creation(editor):
    editor.new_scenario()
    calls = []
    def visible_centre():
        calls.append(True)
        return 43.362343213, -8.41156789, 0.
    editor.set_origin_provider(visible_centre)
    assert not editor.origin_confirmed and calls == []
    editor.add_sensor("radar")
    assert editor._origin() == (43.362343213, -8.41156789, 0.) and calls == [True]
    sensor = editor.configuration.sensors[0]
    assert (sensor.east, sensor.north) == (0., 0.)
    editor.add_vessel()
    assert calls == [True]


def test_empty_save_freezes_reference_and_loaded_objects_do_not_reanchor(editor, scenario_library):
    editor.catalog = scenario_library
    editor.new_scenario()
    editor.set_origin_provider(lambda: (28.123456789123, -15.4123456789123, 0.))
    empty = editor.save_scenario(scenario_library.own_dir / "empty.json")
    anchor = editor._origin()
    assert ScenarioConfig.load(empty).origin_latitude == anchor[0]
    config = ScenarioConfig()
    config.vessels[0].waypoints = [dict(east=1234.56789, north=8765.4321, speed=5.)]
    expected = deepcopy(config.to_dict())
    editor.set_configuration(config)
    old_sensor_wgs84 = enu_to_wgs84(config.sensors[0].east, config.sensors[0].north, *editor._origin())
    editor.ensure_local_reference()
    assert editor.configuration.to_dict() == expected
    assert enu_to_wgs84(config.sensors[0].east, config.sensors[0].north, *editor._origin()) == old_sensor_wgs84


def test_existing_velocity_edit_preserves_every_nonvelocity_field(editor):
    config = ScenarioConfig()
    vessel = config.vessels[0]
    vessel.waypoints = [dict(east=2000., north=1000., speed=4.)]
    vessel.display_name = "Keep me"
    vessel.ais_class = "B_SO"
    editor.set_configuration(config)
    expected = asdict(vessel)
    assert editor.apply_vessel_velocity(vessel.truth_id, 1000., 270.)
    actual = asdict(editor.configuration.vessels[0])
    assert actual["initial_state"][1] == pytest.approx(-1000.)
    assert actual["initial_state"][3] == pytest.approx(0., abs=1e-10)
    actual["initial_state"][1::2] = expected["initial_state"][1::2]
    assert actual == expected
    assert editor.apply_vessel_velocity(vessel.truth_id, 0., 0.)
    assert editor.configuration.vessels[0].initial_state[1::2] == [0., 0.]


def test_form_and_editor_accept_large_speed_without_widening_the_controls(editor, qtbot):
    form = VesselCreationDialog({"speed_unit": "m/s"})
    qtbot.addWidget(form)
    ordinary_width = form.speed.sizeHint().width()
    form.speed.setValue(1e12)
    assert form.vessel_configuration().initial_state[3] == pytest.approx(1e12)
    assert form.speed.sizeHint().width() == ordinary_width
    editor.set_presentation({"speed_unit": "m/s"})
    editor.vessel_speed.setValue(1e8)
    assert math.hypot(*editor.get_configuration().vessels[0].initial_state[1::2]) == pytest.approx(1e8)


def _scene(widget, point):
    return widget.getViewBox().mapViewToScene(QtCore.QPointF(*point))


def _drag(widget, start, end, *, alt=False, finish=False, first=False):
    widget._editor_drag(_MapPointerEvent(QtCore.Qt.MouseButton.LeftButton, _scene(widget, end),
        _scene(widget, start), QtCore.Qt.KeyboardModifier.AltModifier if alt else QtCore.Qt.KeyboardModifier.NoModifier,
        start=first, finish=finish))


def test_selected_sensor_alt_drag_is_preview_only_until_release_and_cancellable(map_widget):
    sensor = map_widget.configuration.sensors[0]
    map_widget._select_editable([("sensor", sensor.source_id)])
    expected = deepcopy(map_widget.configuration.to_dict())
    emitted = []
    map_widget.sensor_orientation_requested.connect(lambda *args: emitted.append(args))
    _drag(map_widget, (100., 100.), (200., 0.), alt=True, first=True)
    assert map_widget._editor_gesture["kind"] == "sensor_heading"
    assert map_widget._editor_gesture["heading"] == pytest.approx(90.)
    assert map_widget.configuration.to_dict() == expected and emitted == []
    map_widget.cancel_active_tool()
    assert map_widget.configuration.to_dict() == expected and emitted == []
    _drag(map_widget, (100., 100.), (-200., 0.), alt=True, first=True, finish=True)
    assert emitted == [(sensor.source_id, 270.)]
    assert map_widget.configuration.to_dict() == expected


def test_fov_handle_changes_only_aperture_with_fixed_central_heading(map_widget):
    sensor = map_widget.configuration.sensors[0]
    sensor.heading_deg, sensor.fov_deg = 0., 360.
    map_widget._select_editable([("sensor", sensor.source_id)])
    handle = map_widget._sector_handles(sensor)[0]
    emitted = []
    map_widget.sensor_fov_requested.connect(lambda *args: emitted.append(args))
    _drag(map_widget, handle, (100., 100.), first=True)
    assert map_widget._editor_gesture["kind"] == "sensor_fov"
    assert map_widget._editor_gesture["fov"] == pytest.approx(90.)
    assert sensor.heading_deg == 0. and sensor.fov_deg == 360.
    _drag(map_widget, handle, (100., 100.), finish=True)
    assert len(emitted) == 1 and emitted[0][0] == sensor.source_id
    assert emitted[0][1] == pytest.approx(90.)
    assert sensor.heading_deg == 0. and sensor.fov_deg == 360.


def test_coverage_stays_outlined_running_but_empty_selection_removes_fill(map_widget):
    sensor = map_widget.configuration.sensors[0]
    map_widget._select_editable([("sensor", sensor.source_id)])
    polygons = lambda: [item for item in map_widget.items_by_layer.get("coverage", []) if hasattr(item, "brush")]
    assert any(item.brush().color().alpha() > 0 for item in polygons())
    empty = _scene(map_widget, (350., 350.))
    map_widget._scene_clicked(_MapPointerEvent(QtCore.Qt.MouseButton.LeftButton, empty, empty,
                                              QtCore.Qt.KeyboardModifier.NoModifier))
    assert map_widget.selected_sensor is None
    assert all(item.brush().color().alpha() == 0 for item in polygons())
    map_widget.set_editing_enabled(False)
    assert map_widget.items_by_layer.get("coverage")
    assert all(item.brush().color().alpha() == 0 for item in polygons())
    assert not map_widget.items_by_layer.get("sector_handles")


def test_same_empty_selection_clears_a_stale_sensor_and_repaints_immediately(map_widget):
    sensor = map_widget.configuration.sensors[0]
    map_widget.selected_sensor = sensor.source_id
    map_widget.refresh()
    assert map_widget._editable_selection == []
    assert any(item.brush().color().alpha() > 0 for item in map_widget.items_by_layer["coverage"] if hasattr(item, "brush"))
    map_widget.set_editable_selection([])
    assert map_widget.selected_sensor is None
    assert all(item.brush().color().alpha() == 0 for item in map_widget.items_by_layer["coverage"] if hasattr(item, "brush"))


def test_clicking_the_current_sensor_row_reselects_without_reloading_pending_inputs(editor, map_widget, qtbot):
    editor.show_page("Sensors")
    editor.resize(550, 750)
    editor.show()
    qtbot.waitExposed(editor)
    sensor = editor.configuration.sensors[0]
    editor.sensor_list.setCurrentRow(0)
    editor.selection_requested.connect(lambda kind, identifier: map_widget.set_editable_selection([(kind, identifier)]))
    map_widget.set_editable_selection([])
    field = editor.sensor_position[1]
    field.setText("Unapplied coordinate text")
    before = editor.configuration.to_dict()
    item = editor.sensor_list.item(0)
    qtbot.mouseClick(editor.sensor_list.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     pos=editor.sensor_list.visualItemRect(item).center())
    assert map_widget._editable_selection == [("sensor", sensor.source_id)]
    assert map_widget.items_by_layer.get("sector_handles")
    assert any(item.brush().color().alpha() > 0 for item in map_widget.items_by_layer["coverage"] if hasattr(item, "brush"))
    assert field.text() == "Unapplied coordinate text"
    assert editor.configuration.to_dict() == before


def test_product_sensor_list_reselection_and_empty_click_repaint_coverage_atomically(window, qtbot):
    set_scenario(window, small_configuration())
    window.resize(1400, 950)
    window.spaces.setCurrentIndex(1)
    window.editor.show_page("Sensors")
    window.sim_map.setRange(xRange=(-500, 500), yRange=(-500, 500), padding=0)
    qtbot.wait(30)
    widget = window.sim_map
    item = window.editor.sensor_list.item(0)
    window.editor.sensor_list.setCurrentRow(0)
    qtbot.mouseClick(window.editor.sensor_list.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     pos=window.editor.sensor_list.visualItemRect(item).center())
    sensor = widget.configuration.sensors[0]
    assert widget._editable_selection == [("sensor", sensor.source_id)]
    handle = widget.mapFromScene(_scene(widget, widget._sector_handles(sensor)[0]))
    end = widget.mapFromScene(_scene(widget, (100., 100.)))
    qtbot.mousePress(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=handle)
    qtbot.mouseMove(widget.viewport(), end)
    qtbot.mouseRelease(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=end)
    assert window.editor.configuration.sensors[0].fov_deg == pytest.approx(90., abs=2.)
    polygons = lambda: [entry for entry in widget.items_by_layer.get("coverage", []) if hasattr(entry, "brush")]
    assert any(entry.brush().color().alpha() > 0 for entry in polygons())
    empty = widget.mapFromScene(_scene(widget, (350., -350.)))
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=empty)
    assert not widget._editable_selection and widget.selected_sensor is None
    assert not widget.items_by_layer.get("sector_handles")
    assert all(entry.brush().color().alpha() == 0 for entry in polygons())
    field = window.editor.sensor_position[1]
    field.setText("Keep this pending coordinate")
    before = window.editor.configuration.to_dict()
    qtbot.mouseClick(window.editor.sensor_list.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     pos=window.editor.sensor_list.visualItemRect(item).center())
    assert widget.items_by_layer.get("sector_handles")
    assert any(entry.brush().color().alpha() > 0 for entry in polygons())
    assert field.text() == "Keep this pending coordinate"
    assert window.editor.configuration.to_dict() == before


def test_existing_vector_keeps_anchor_and_uses_the_same_confirm_cancel_tool(map_widget, qtbot):
    map_widget.set_interaction_mode("create_vessel_vector")
    map_widget.set_vector_edit_anchor(50., 60.)
    point = map_widget.mapFromScene(_scene(map_widget, (200., 100.)))
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=point)
    assert map_widget._vessel_vector_start == (50., 60.)
    emitted = []
    map_widget.vessel_vector_confirmed.connect(lambda *args: emitted.append(args))
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=point)
    assert emitted and emitted[0][:2] == (50., 60.)
    assert map_widget._vector_edit_anchor is None


def test_legend_uses_map_paths_and_respects_layers_and_visibility(map_widget):
    map_widget.refresh()
    assert map_widget._legend._groups
    assert any(heading in {"Reports", "Informes"} for heading, _ in map_widget._legend._groups)
    assert "SIM" not in map_widget._legend.text()
    assert map_widget._legend.width() <= 430
    map_widget.set_preferences({"layers": {"sensors": False, "observations": False, "tracks": False}})
    assert all(heading not in {"Sensores", "Informes", "Trazas", "Sensors", "Reports", "Tracks"}
               for heading, _ in map_widget._legend._groups)
    map_widget.set_preferences({"show_legend": False})
    assert not map_widget._legend.isVisible()


def test_legend_reappears_when_detector_map_grows_if_preference_is_enabled(map_widget, qtbot, tmp_path):
    map_widget.set_simulator_context(False)
    map_widget.resize(700, 325)
    legend = map_widget._legend
    qtbot.waitUntil(legend.isVisible)
    assert legend.width() <= 430
    assert legend.geometry().bottom() < map_widget.viewport().height()
    assert legend.testAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert len(legend._groups) >= 4
    cells, content_height = legend._grid_cells()
    assert content_height == legend.height()
    heading = cells[0]["rect"]
    symbols = cells[1:1+len(legend._groups[0][1])]
    assert symbols and all(cell["style"] is not None for cell in symbols)
    first_symbol = symbols[0]["rect"]
    assert ((first_symbol.top() == heading.top() and first_symbol.left() >= heading.right())
            or first_symbol.top() >= heading.bottom())
    assert all(cell["rect"].width() == first_symbol.width() for cell in symbols)
    assert all(cell["rect"].left() == first_symbol.left() or cell["rect"].top() == first_symbol.top()
               for cell in symbols)
    assert all(not first["rect"].intersects(second["rect"])
               for index, first in enumerate(symbols) for second in symbols[index+1:])
    assert legend.grab().save(str(tmp_path / "legend-small-fitting.png"))
    map_widget.resize(700, 100)
    qtbot.waitUntil(legend.isHidden)
    button = map_widget._legend_button
    assert button.isVisible() and button.isChecked()
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    popup = map_widget._legend_popup
    qtbot.waitUntil(popup.isVisible)
    qtbot.mouseClick(map_widget._legend_popup_preference, QtCore.Qt.MouseButton.LeftButton,
                     pos=QtCore.QPoint(8, map_widget._legend_popup_preference.height()//2))
    assert not map_widget.preferences["show_legend"] and not button.isChecked()
    qtbot.keyClick(popup, QtCore.Qt.Key.Key_Escape)
    map_widget.resize(950, 700)
    assert legend.isHidden()
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.waitUntil(legend.isVisible)
    assert legend.height() == legend.sizeHint().height()
    assert legend.grab().save(str(tmp_path / "legend-large.png"))


def _connect_route_draft(editor, widget):
    editor.map_mode_requested.connect(widget.set_interaction_mode)
    editor.route_drawing_preview_changed.connect(lambda points, cursor: widget.set_route_preview(points, cursor))
    editor.route_preview_changed.connect(widget.set_route_preview)
    editor.route_preview_cleared.connect(widget.clear_route_preview)
    widget.route_cancel_requested.connect(editor.cancel_route_preview)


def test_cancel_route_before_first_point_clears_the_editor_transaction(editor, map_widget):
    _connect_route_draft(editor, map_widget)
    before = deepcopy(editor.configuration.to_dict())
    assert editor.begin_route_drawing()
    assert map_widget.interaction_mode == "route_draw" and not map_widget._route_preview
    assert editor._route_draft is not None and "route_draft" in editor._input_errors
    map_widget.cancel_active_tool()
    assert map_widget.interaction_mode == "select"
    assert editor._route_draft is None and "route_draft" not in editor._input_errors
    assert editor.configuration.to_dict() == before


def test_completed_freehand_preview_keeps_an_instruction_until_apply_or_cancel(editor, map_widget):
    _connect_route_draft(editor, map_widget)
    messages = []
    map_widget.tool_instruction_changed.connect(messages.append)
    assert editor.request_freehand_route()
    editor.handle_freehand_route([(0., 0.), (100., 0.), (100., 100.)])
    map_widget.set_interaction_mode("select")
    assert editor._route_preview is not None and map_widget._route_preview
    assert map_widget.tool_instruction and messages[-1] == map_widget.tool_instruction
    editor.cancel_route_preview()
    assert not map_widget._route_preview and map_widget.tool_instruction == ""
    assert messages[-1] == "" and "route_draft" not in editor._input_errors

