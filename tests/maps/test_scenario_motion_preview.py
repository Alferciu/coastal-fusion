"""Scheduled routes are a visual projection of the prepared Simulator world."""

from copy import deepcopy
from dataclasses import replace

from PySide6 import QtCore

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.i18n import set_language
from coastal_fusion.map_view import MapWidget
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.scenario_motion_preview import nominal_paths, nominal_preview_supported
from coastal_fusion.simulation import ControlledWorld


def programme():
    return ScenarioConfig(
        duration=9.0,
        vessels=[
            VesselConfig(truth_id="first", display_name="First", initial_state=[0.0, 3.0, 0.0, 0.0],
                         process_noise=0.5, manoeuvres=[dict(time=1.4, east_velocity=3.0, north_velocity=2.0)]),
            VesselConfig(truth_id="second", display_name="Second", birth_time=2.2, identity="224000002",
                         initial_state=[25.0, 1.0, 0.0, 0.0]),
            VesselConfig(truth_id="waypoint", identity="224000003",
                         waypoints=[dict(east=1100.0, north=500.0, speed=4.0)]),
            VesselConfig(truth_id="free", identity="224000004"),
        ],
        live_limits=dict(max_speed=8.0, max_acceleration=0.6, max_turn_rate_deg=9.0),
        control_events=[
            dict(action="course", vessel_id="first", time=2.8, heading_deg=70.0, speed=4.0),
            dict(action="stop", vessel_id="second", time=3.6),
            dict(action="target", vessel_id="second", time=5.1, east=30.0, north=20.0, speed=1.5),
            dict(action="visibility", vessel_id="free", time=6.9, visible=False),
        ],
    )


def test_nominal_path_preserves_the_world_step_limits_and_control_boundaries():
    config = programme()
    before = deepcopy(config)
    paths = nominal_paths(config)
    assert set(paths) == {"first", "second"}
    assert config == before
    assert paths["second"][0].time == 2.2
    assert paths["first"][-1].time == config.duration
    assert {1.4, 2.2, 2.8, 3.6, 5.1, 6.9} <= {point.time for point in paths["first"]}

    nominal = replace(config, vessels=[replace(vessel, process_noise=0.0) for vessel in config.vessels])
    world = ControlledWorld(nominal)
    for point in sorted([*paths["first"], *paths["second"]], key=lambda sample: sample.time):
        state = next(vessel.state for vessel in world.at(point.time) if vessel.truth_id == point.truth_id)
        assert point.state == state
    actual = ControlledWorld(config)
    assert next(vessel.state for vessel in actual.at(1.0) if vessel.truth_id == "first") != paths["first"][1].state


def test_preview_does_not_invent_routes_or_integrate_heavy_scenarios():
    config = programme()
    config.control_events = [dict(action="course", vessel_id="second", time=20.0, heading_deg=70.0, speed=4.0)]
    config.vessels[0].manoeuvres = []
    assert not nominal_paths(config)
    config.vessels[0].manoeuvres = [dict(time=1.0, east_velocity=2.0, north_velocity=1.0)]
    config.truth_step = 0.001
    assert not nominal_preview_supported(config)
    assert not nominal_paths(config)


def test_map_shows_only_visible_nominal_routes_during_preparation(qtbot):
    config = programme()
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.set_simulator_context()
    widget.set_editing_enabled(True)
    widget.set_route_visibility("selected", "first")
    widget.update_scene(None, None, config)
    curve, label = widget.items_by_layer["nominal_routes"]
    assert curve.opts["pen"].style() == QtCore.Qt.PenStyle.DashLine
    assert label._display_text == "Trayectoria nominal · First"
    assert "9 s" in label.toolTip()
    assert "routes" not in widget.items_by_layer

    widget.set_route_visibility("selected", "second")
    set_language("en_GB", persist=False)
    widget.retranslate()
    label = widget.items_by_layer["nominal_routes"][1]
    assert label._display_text == "Nominal trajectory · Second"
    assert "2.2 to 9 s" in label.toolTip()
    widget.set_route_visibility("selected", "free")
    assert "nominal_routes" not in widget.items_by_layer
    widget.set_route_visibility("all")
    assert len(widget.items_by_layer["nominal_routes"]) == 3
    assert "routes" in widget.items_by_layer
    widget.set_route_visibility("none")
    assert "routes" not in widget.items_by_layer
    assert "nominal_routes" not in widget.items_by_layer
    widget.set_route_visibility("all")
    widget.set_editing_enabled(False)
    widget.set_reference_visibility(True)
    widget.set_live_truth(ControlledWorld(config).at(8.0))
    assert "truth" in widget.items_by_layer
    assert "nominal_routes" not in widget.items_by_layer


def test_prepared_map_updates_a_mixed_route_after_same_size_edits_and_removal(qtbot):
    config = programme()
    guided = dict(action="course", vessel_id="waypoint", time=2.8, heading_deg=0.0, speed=4.0)
    config.control_events.append(guided)
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.set_simulator_context()
    widget.set_editing_enabled(True)
    widget.set_route_visibility("selected", "waypoint")
    widget.update_scene(None, None, config)
    authored = widget.items_by_layer["routes"][0]._line_signature
    before = widget.items_by_layer["nominal_routes"][0]._line_signature
    assert before[0][1] == (1004.0, 500.0)

    guided["heading_deg"] = 180.0
    widget.update_scene(None, None, config)
    after = widget.items_by_layer["nominal_routes"][0]._line_signature
    assert after != before and after[0][-1][1] < before[0][-1][1]
    assert widget.items_by_layer["routes"][0]._line_signature == authored

    config.control_events.remove(guided)
    widget.update_scene(None, None, config)
    assert "nominal_routes" not in widget.items_by_layer
    assert widget.items_by_layer["routes"][0]._line_signature == authored


def test_undo_restores_the_nominal_path_of_the_restored_editor_selection(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.show()
    editor = window.editor
    config = programme()
    editor.set_configuration(config)
    window._editor_changed(editor.configuration)
    window.spaces.setCurrentIndex(1)
    path, label = window.sim_map.items_by_layer["nominal_routes"]
    before = path._line_signature
    assert label._display_text == "Trayectoria nominal · First"

    updated = editor.configuration
    updated.control_events[0]["heading_deg"] = 180.0
    assert editor.edit_configuration(updated)
    after = window.sim_map.items_by_layer["nominal_routes"][0]._line_signature
    assert before != after

    editor.route_vessel.setCurrentIndex(1)
    assert window.sim_map.items_by_layer["nominal_routes"][1]._display_text == "Trayectoria nominal · Second"
    assert editor.undo()
    assert editor.route_vessel.currentData() == "first"
    path, label = window.sim_map.items_by_layer["nominal_routes"]
    assert label._display_text == "Trayectoria nominal · First"
    assert path._line_signature == before

    assert editor.redo()
    assert window.sim_map.items_by_layer["nominal_routes"][0]._line_signature == after
