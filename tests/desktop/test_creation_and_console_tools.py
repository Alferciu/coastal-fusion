"""The reduced shell: prepared F5 values and visual-only Console drawings."""
from copy import deepcopy
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.i18n import tr
from tests.desktop.test_product_workflow import window, set_scenario


def test_single_open_scenario_action_loads_example_and_frames_its_objects(window, qtbot, monkeypatch):
    window.spaces.setCurrentIndex(1)
    assert not any(action.text() == tr('Open demonstration scenario') for action, _, _ in window._context_actions)
    monkeypatch.setattr(QtWidgets.QFileDialog, 'getOpenFileName',
        lambda *args, **kwargs: (str(window.catalog.demonstration_path), ''))
    action = next(action for action, _, _ in window._context_actions if action.text() == tr('Open scenario…'))
    action.trigger()
    qtbot.wait(40)
    assert len(window.editor.configuration.vessels) == 6
    assert window.editor.configuration.to_dict() == ScenarioConfig.load(window.catalog.demonstration_path).to_dict()
    ranges = window.sim_map.getViewBox().viewRange()
    assert max(ranges[0])-min(ranges[0]) < 30000
    assert max(ranges[1])-min(ranges[1]) < 30000


def pixel(widget, east, north):
    return widget.mapFromScene(widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


@pytest.mark.parametrize('speed_knots,heading', [(0, 90), (7.5, 270)])
def test_prepared_f5_motion_uses_only_the_form_values_over_real_tcp(window, qtbot, tmp_path, speed_knots, heading):
    config = ScenarioConfig(duration=10, fusion_period=1, truth_step=1, interactive=True)
    config.vessels = []
    config.tracking.confirmation_hits = 1
    for sensor in config.sensors:
        sensor.period, sensor.offset = 1, 0
    set_scenario(window, config)
    window.spaces.setCurrentIndex(1)
    window.create_vessel_form()
    form = window._vessel_dialog
    assert form.coordinate_format.currentText() == 'WGS84'
    form.speed.setValue(speed_knots)
    form.heading.setValue(heading)
    form.pick_button.click()
    window._map_clicked(1000, 500)
    assert window._vessel_dialog is None
    applied = window.editor.configuration
    assert len(applied.vessels) == 1
    vessel = applied.vessels[0]
    speed = speed_knots*1852/3600
    assert vessel.initial_state == pytest.approx([1000, speed*math.sin(math.radians(heading)), 500, speed*math.cos(math.radians(heading))])
    receiver = ReceptionService(recording_path=tmp_path/'motion', test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(applied, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(10)
        actual = simulator.truth_snapshot[0].state
        assert actual[0] == pytest.approx(1000+10*vessel.initial_state[1], abs=1e-8)
        assert actual[2] == pytest.approx(500+10*vessel.initial_state[3], abs=1e-8)
        assert receiver.statistics()['frames_received'] > 0
        assert any(frame.tracks for frame in receiver.view_result().snapshots if frame.time <= 10)
        assert window.editor.configuration.to_dict() == applied.to_dict()
    finally:
        simulator.stop()
        receiver.stop()


@pytest.mark.parametrize('kind,points', [('point', [(100,100)]), ('line', [(100,100),(200,150)]),
    ('polygon', [(100,100),(200,100),(150,200)]), ('circle', [(100,100)])])
def test_console_annotations_use_map_events_and_never_change_sensor_data(window, qtbot, kind, points):
    widget = window.console_map
    window.spaces.setCurrentIndex(0)
    widget.setRange(xRange=(0,300), yRange=(0,300), padding=0)
    qtbot.wait(20)
    before = deepcopy(window.editor.configuration.to_dict())
    received = window.receiver.statistics()['frames_received']
    window._start_console_annotation(kind, label='Visual only')
    for east,north in points:
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget,east,north))
    if kind == 'circle':
        # Exercise the scene-to-controller cursor binding explicitly. Real
        # pointer movement is checked separately in the packaged GUI/CUA run.
        widget.scene().sigMouseMoved.emit(widget.getViewBox().mapViewToScene(QtCore.QPointF(150,100)))
    if kind != 'point':
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Return)
    assert len(window._console_annotations) == 1
    result = window._console_annotations[0]
    assert result['kind'] == kind and result['label'] == 'Visual only'
    if kind == 'circle':
        assert result['radius_m'] == pytest.approx(50, abs=2)
    assert window.editor.configuration.to_dict() == before
    assert window.receiver.statistics()['frames_received'] == received
    assert window.receiver.latest_snapshot is None
    assert widget.items_by_layer.get('annotations')
    window._start_console_annotation('line', label='Cancelled')
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget,100,100))
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
    assert len(window._console_annotations) == 1 and not window._console_draft.active
    window._delete_console_annotation(result['id'])
    assert window._console_annotations == []
