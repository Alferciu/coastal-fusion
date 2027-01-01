"""Desktop behavior through real services and native Qt input/actions.
"""

from copy import deepcopy

import pytest
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import MetricPoint, Snapshot
from coastal_fusion.geographic_formats import geographic_to_enu
from coastal_fusion.i18n import tr
from coastal_fusion.recording import RecordingReader
from coastal_fusion.map_view import MapWidget
from tests.recording_factory import write_current_recording
from tests.reception.test_reception_service import Source
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


def _pixel(widget, east, north):
    return widget.mapFromScene(widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def _activate(window):
    window.raise_()
    window.activateWindow()
    QtWidgets.QApplication.setActiveWindow(window)


def _empty_playback(path):
    config = ScenarioConfig(vessels=[], sensors=[])
    frames = tuple(Snapshot(time=i/10, tracks=(), truth=(),
                   metrics=MetricPoint(i/10, None, None, None, None, None, 0, 0),
                   last_processed_at=None) for i in range(31))
    return write_current_recording(path, config, frames)


def test_auto_origin_is_frozen_on_first_creation_and_loaded_origin_is_preserved(window, qtbot, scenario_library):
    window.catalog = window.editor.catalog = scenario_library
    window.new_scenario()
    assert window._origin_dialog is None and not window.editor.origin_confirmed
    expected = window._visible_geographic_reference()
    window.editor.add_sensor("radar")
    assert window.editor.origin_confirmed
    assert window.editor._origin() == pytest.approx(expected)
    window.refresh()
    target = window.editor.save_scenario(scenario_library.own_dir / "automatic_origin.json")
    saved = window.editor.configuration.to_dict()
    window.new_scenario()
    window.open_scenario(target)
    assert window._origin_dialog is None and window.editor.origin_confirmed
    assert window.editor.configuration.to_dict() == saved


def test_auto_origin_preserves_visible_geographic_center_and_does_not_rebase(window, qtbot):
    window.new_scenario()
    old_origin = window.sim_map._origin()
    selected = (43.4781, -8.2519)
    east, north = geographic_to_enu(*selected, old_origin)
    window.sim_map.setRange(xRange=(east-5000,east+5000), yRange=(north-4000,north+4000), padding=0)
    expected = window._visible_geographic_reference()
    window.editor.add_sensor("radar")
    assert window.editor._origin() == pytest.approx(expected)
    qtbot.wait(50)
    assert window._visible_geographic_reference()[:2] == pytest.approx(expected[:2], abs=1e-5)
    before = window.editor._origin()
    window.editor.handle_map_drag("sensor", window.editor.configuration.sensors[0].source_id, 500., 100.)
    window.sim_map.setRange(xRange=(2000,6000), yRange=(3000,7000), padding=0)
    assert window.editor._origin() == before
    assert window.editor.configuration.sensors[0].east == 500.


def test_new_scenario_needs_no_origin_dialog_and_idle_escape_has_no_tool(window, qtbot):
    window.new_scenario()
    assert window._origin_dialog is None
    assert not window.editor.configuration.sensors and not window.editor.configuration.vessels
    assert not window.cancel_tool_action.isEnabled()
    window.cancel_tool()
    assert not window.editor.origin_confirmed


def test_explicit_advanced_configuration_is_not_blocked_by_an_origin_dialog(window, qtbot):
    window.new_scenario()
    candidate = window.editor.configuration
    candidate.seed += 1
    window._advanced_changed(candidate)
    assert window.editor.configuration.seed == candidate.seed
    assert window._origin_dialog is None


def test_detached_simulator_uses_the_same_automatic_reference(window, qtbot):
    window.workspace_windows.detach(1)
    window.new_scenario()
    assert window._origin_dialog is None
    window.editor.add_sensor("radar")
    assert window.editor.origin_confirmed
    assert window.sim_map.interaction_mode == "select"


def test_closing_empty_scenario_leaves_no_origin_dialog(window, qtbot):
    window.new_scenario()
    window.close()
    qtbot.wait(20)
    assert not window.isVisible() and window._origin_dialog is None


def test_contextual_panels_and_one_open_scenario_action(window):
    window.spaces.setCurrentIndex(0)
    assert window.sources_dock.toggleViewAction().isVisible()
    assert window.properties_dock.toggleViewAction().isVisible()
    window.spaces.setCurrentIndex(2)
    assert not window.properties_dock.toggleViewAction().isVisible()
    assert not window.sources_dock.toggleViewAction().isVisible()
    window.spaces.setCurrentIndex(1)
    assert not window.panels_menu.menuAction().isVisible()
    actions = [action for action, _, _ in window._context_actions]
    assert len([action for action in actions if action.text() == tr("Open scenario…")]) == 1
    assert not any(action.text() == tr("Open demonstration scenario") for action in actions)


def test_simulator_explains_normal_and_test_mode_without_a_second_clock(window):
    window.spaces.setCurrentIndex(1)
    window.refresh()
    assert tr("Normal mode · 1×") in window.sim_mode_indicator.text()
    assert not window.sim_rate.isEnabled() and window.sim_rate.toolTip()
    window.test_mode.setChecked(True)
    window.refresh()
    assert tr("Test mode · Acceleration available") in window.sim_mode_indicator.text()
    assert window.sim_rate.isEnabled() and window.receiver.test_mode
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    assert window.sim_rate.currentData() == 10
    window.test_mode.setChecked(False)
    assert window.sim_rate.currentData() == 1 and not window.receiver.test_mode


def test_pause_action_freezes_normal_tcp_clock_and_resumes_without_wall_gap(window, qtbot):
    config = small_configuration(6.)
    config.fusion_period = 1.
    config.truth_step = .05
    for sensor in config.sensors:
        sensor.period = .1
    set_scenario(window, config)
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda: window.receiver.statistics()["frames_received"] >= 12, timeout=10000)
    window.spaces.setCurrentIndex(0)
    window.refresh()
    assert window.pause_experiment_action.isEnabled() and window.experiment_toolbar.isVisible()
    _activate(window)
    qtbot.keyClick(window, QtCore.Qt.Key.Key_F6)
    qtbot.waitUntil(lambda: window.simulator.paused)
    qtbot.wait(180)  # Let already-sent bytes finish; the pause does not erase them.
    frozen = window.receiver.statistics()
    simulated = window.simulator.current_time
    qtbot.wait(250)
    after = window.receiver.statistics()
    assert window.simulator.current_time == simulated
    assert after["time"] == frozen["time"]
    assert after["frames_received"] == frozen["frames_received"]
    path = window.receiver.recording_path
    with RecordingReader(path) as reader:
        times = [reader.snapshot(index).time for index in range(reader.snapshot_count)]
    window.spaces.setCurrentIndex(1)
    window.refresh()
    assert window.pause_experiment_action.isEnabled() and window.experiment_toolbar.isVisible()
    qtbot.keyClick(window, QtCore.Qt.Key.Key_F6)
    qtbot.waitUntil(lambda: window.simulator.current_time >= simulated+.2, timeout=10000)
    assert window.receiver.current_time < frozen["time"]+1.
    qtbot.waitUntil(lambda: window.receiver.latest_snapshot.time > times[-1], timeout=10000)
    with RecordingReader(path) as reader:
        resumed = [reader.snapshot(index).time for index in range(reader.snapshot_count)]
    assert len(resumed) > len(times)
    assert max(b-a for a,b in zip(resumed,resumed[1:])) == pytest.approx(1., abs=1e-7)


def test_detached_simulator_uses_same_pause_action_and_analysis_playback_is_independent(window, qtbot, tmp_path):
    set_scenario(window, small_configuration(10.))
    window.test_mode.setChecked(True)
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda: window.simulator.current_time >= .25, timeout=10000)
    window.workspace_windows.detach(1)
    host = window.workspace_windows.windows[1]
    toolbars = host.findChildren(QtWidgets.QToolBar)
    assert any(window.pause_experiment_action in toolbar.actions() for toolbar in toolbars)
    _activate(host)
    qtbot.keyClick(host, QtCore.Qt.Key.Key_F6)
    assert window.simulator.paused
    recorded = _empty_playback(tmp_path/"independent.sqlite")
    window.analysis.open_recording(recorded)
    window.workspace_windows.detach(2)
    window.spaces.setCurrentIndex(0)
    _activate(window)
    window._space_changed(0)
    window.analysis.toggle_play()
    qtbot.waitUntil(lambda: window.analysis.index > 0, timeout=5000)
    assert window.analysis._playing and window.simulator.paused
    old_index = window.analysis.index
    window.pause_experiment_action.trigger()
    qtbot.wait(180)
    assert not window.simulator.paused and window.analysis.index >= old_index
    window.analysis.stop_playback()


def test_received_coverage_cannot_be_fabricated_from_private_simulator_settings(window, qtbot):
    sensor = SensorConfig(kind="radar", name="Communicated radar", east=20., north=30.,
                          heading_deg=225., fov_deg=270., max_range_m=1234.)
    config = ScenarioConfig(vessels=[], sensors=[sensor])
    set_scenario(window, config)
    window.activate_reception()
    window.coverage_action.setChecked(True)
    window._toggle_received_coverage()
    window.refresh()
    assert not window.console_map.items_by_layer.get("coverage")
    source = Source(window.receiver, config)
    try:
        qtbot.waitUntil(lambda: any(row.get("geometry_origin") == "status_report" for row in window.receiver.sources()), timeout=5000)
        private = window.editor.configuration
        private.sensors[0].max_range_m = 99999.
        set_scenario(window, private)
        window.refresh()
        public = next(item for item in window.console_map.configuration.sensors if item.source_id == sensor.source_id)
        assert public.max_range_m == pytest.approx(1234.)
        assert public.fov_deg == pytest.approx(270.) and public.heading_deg == pytest.approx(225.)
        assert window.console_map.items_by_layer.get("coverage")
        messages = window.receiver.statistics()["frames_received"]
        window.coverage_action.setChecked(False)
        window._toggle_received_coverage()
        assert not window.console_map.items_by_layer.get("coverage")
        assert window.receiver.statistics()["frames_received"] == messages
    finally:
        source.close()


@pytest.mark.parametrize("space,kind", [(0,"measure"),(1,"measure"),(0,"annotation_polygon")])
def test_tool_instruction_survives_cursor_position_updates_and_cancel_names_the_tool(window, qtbot, space, kind):
    window.spaces.setCurrentIndex(space)
    widget = window.current_map()
    if kind.startswith("annotation_"):
        window._start_console_annotation("polygon", label="Visual")
    else:
        widget.set_interaction_mode("measure")
    widget.setRange(xRange=(0,1000), yRange=(0,1000), padding=0)
    qtbot.wait(20)
    instruction = window.tool_instruction.text()
    assert instruction and window.cancel_tool_action.isEnabled()
    scene_position = widget.getViewBox().mapViewToScene(QtCore.QPointF(350.,400.))
    widget._mouse_moved(scene_position)
    assert window.tool_instruction.text() == instruction
    assert window.statusBar().currentMessage()
    assert window.cancel_tool_action.text() == tr("Cancel annotation" if kind.startswith("annotation_") else "Cancel measurement")
    window.cancel_tool_action.trigger()
    assert not window.tool_instruction.text() and not window.cancel_tool_action.isEnabled()


def test_wgs84_view_hides_local_grid_and_enu_view_identifies_its_actual_origin(qtbot):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.show()
    config = ScenarioConfig(origin_latitude=28.123456789, origin_longitude=-15.432198765,
                            vessels=[], sensors=[SensorConfig(kind="radar", east=1300., north=500.)])
    before = deepcopy(config.to_dict())
    widget.update_scene(None, None, config)
    widget.set_preferences({"coordinate_format":"WGS84"})
    assert not widget.getAxis("bottom").isVisible() and not widget.getAxis("left").isVisible()
    assert not widget.getAxis("bottom").grid and not widget.getAxis("left").grid
    assert "WGS84" in widget._background_title and "ENU" not in widget._background_title
    coordinates = []
    widget.coordinate_changed.connect(coordinates.append)
    widget.setRange(xRange=(0,2000),yRange=(0,1500),padding=0)
    qtbot.wait(20)
    widget._mouse_moved(widget.getViewBox().mapViewToScene(QtCore.QPointF(700.,400.)))
    assert coordinates and "°" in coordinates[-1]
    widget.set_preferences({"coordinate_format":"ENU"})
    assert widget.getAxis("bottom").isVisible() and widget.getAxis("left").isVisible()
    assert widget.getAxis("bottom").grid and widget.getAxis("left").grid
    assert widget._background_title == tr('Local map · WGS84')
    assert widget._origin() == (28.123456789, -15.432198765, 0.)
    widget._mouse_moved(widget.getViewBox().mapViewToScene(QtCore.QPointF(700.,400.)))
    assert tr("Scenario origin") in coordinates[-1]
    widget.setRange(xRange=(50000,100000),yRange=(-50000,0),padding=0)
    assert config.to_dict() == before
    changed = deepcopy(config)
    changed.origin_latitude, changed.origin_longitude = 43.4781, -8.2519
    widget.update_scene(None,None,changed)
    assert widget._background_title == tr('Local map · WGS84')
    assert widget._origin()[0] == 43.4781
    assert changed.sensors[0].east == 1300. and changed.sensors[0].north == 500.
