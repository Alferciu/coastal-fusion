"""Native integration of prepared editing and independent reference display."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.simulator import SimulatorService
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


def test_window_undo_and_redo_restore_scenario_and_dirty_state(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    original = deepcopy(window.editor.configuration)
    vessel = original.vessels[0]
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1234., 5678.)
    assert window.undo_action.isEnabled() and window.isWindowModified()
    window.undo_action.trigger()
    assert window.editor.configuration == original
    assert window.redo_action.isEnabled() and not window.isWindowModified()
    window.redo_action.trigger()
    assert window.editor.configuration.vessels[0].initial_state[0] == 1234.
    assert window.isWindowModified()


def test_window_icon_and_saved_indicator(window, scenario_library):
    from coastal_fusion import __version__

    window.catalog = window.editor.catalog = scenario_library
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    assert window.windowTitle() == f'Coastal Fusion · {__version__} [*]'
    assert not window.windowIcon().isNull() and not QtWidgets.QApplication.windowIcon().isNull()
    vessel = window.editor.configuration.vessels[0]
    window.editor.select_object('vessel', vessel.truth_id)
    assert not window.isWindowModified()
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1234., 5678.)
    assert window.isWindowModified()
    window.editor.save_scenario(scenario_library.own_dir / 'saved.json')
    assert not window.isWindowModified()
    window.editor.undo()
    assert window.isWindowModified()
    window.editor.redo()
    assert not window.isWindowModified()
    window.workspace_windows.detach(1)
    assert not window.workspace_windows.windows[1].windowIcon().isNull()


def test_wheel_scrolls_form_without_editing_values(window, qtbot):
    scroll = QtWidgets.QScrollArea(window)
    qtbot.addWidget(scroll)
    scroll.setWindowFlag(QtCore.Qt.WindowType.Window)
    content = QtWidgets.QWidget()
    form = QtWidgets.QVBoxLayout(content)
    combo = QtWidgets.QComboBox()
    combo.addItems(['0', '1', '2'])
    combo.setCurrentIndex(1)
    spin = QtWidgets.QDoubleSpinBox()
    spin.setValue(50.)
    form.addWidget(combo)
    form.addWidget(spin)
    form.addSpacing(400)
    scroll.setWidget(content)
    scroll.setWidgetResizable(True)
    scroll.resize(240, 140)
    scroll.show()
    QtWidgets.QApplication.processEvents()

    for control in (combo, spin, spin.lineEdit()):
        scroll.verticalScrollBar().setValue(0)
        control.setFocus()
        point = control.rect().center()
        event = QtGui.QWheelEvent(point, control.mapToGlobal(point), QtCore.QPoint(), QtCore.QPoint(0, -120),
                                  QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                  QtCore.Qt.ScrollPhase.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(control, event)
        assert combo.currentIndex() == 1 and spin.value() == 50.
        assert scroll.verticalScrollBar().value() > 0

    spin.stepUp()
    combo.setCurrentIndex(2)
    assert combo.currentIndex() == 2 and spin.value() == 51.


def test_native_text_undo_does_not_also_undo_scenario(window, qtbot):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    vessel = window.editor.configuration.vessels[0]
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1234., 5678.)
    before = deepcopy(window.editor.configuration)
    index = window.editor.undo_stack.index()
    edit = QtWidgets.QLineEdit(window)
    edit.setText('Keep')
    edit.show()
    edit.setFocus()
    edit.setCursorPosition(4)
    qtbot.keyClicks(edit, ' added')
    assert edit.text() == 'Keep added'
    qtbot.keyClick(edit, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert edit.text() == 'Keep'
    assert window.editor.undo_stack.index() == index
    assert window.editor.configuration == before


def test_form_creation_is_reversible_without_regenerating_identity(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    original = deepcopy(window.editor.configuration)
    vessel = VesselConfig(truth_id='prepared-new', identity='224123456', initial_state=[1300., 2., 750., 1.])
    window._submit_vessel(vessel)
    assert len(window.editor.configuration.vessels) == len(original.vessels)+1
    window.undo_action.trigger()
    assert window.editor.configuration == original
    window.redo_action.trigger()
    restored = window.editor.configuration.vessels[-1]
    assert restored == vessel


def test_history_actions_are_disabled_during_run_pause_and_json_draft(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    vessel = window.editor.configuration.vessels[0]
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1234., 5678.)
    for state in ('running', 'paused'):
        window.editor.set_execution_state(state)
        window._refresh_history_actions()
        assert not window.undo_action.isEnabled()
        assert not window.editor.undo()
    window.editor.set_execution_state('prepared')
    window.advanced.has_pending_json = True
    window._refresh_history_actions()
    assert not window.undo_action.isEnabled()
    window.advanced.has_pending_json = False


def test_console_reference_animates_between_publications_without_scientific_updates(window):
    config = ScenarioConfig(duration=20., fusion_period=5., interactive=True)
    config.sensors = [SensorConfig(kind='ais', period=5., max_range_m=10000.)]
    config.tracking.confirmation_hits = 1
    config.vessels[0].ais_class = 'fixed'
    config.vessels[0].initial_state = [1000., 10., 500., 0.]
    set_scenario(window, config)
    window.receiver = ReceptionService(config, recording_path=window.recording_directory)
    window.receiver.activate(port=0)
    window.simulator = SimulatorService(config, window.receiver.endpoint, window.receiver.control_endpoint)
    window.simulator.start(background=False)
    window.simulator.step_to(5.1)
    window.spaces.setCurrentIndex(0)
    window.truth_check.setChecked(True)
    window.refresh()
    before = window.console_map.snapshot
    first = window.console_map.live_truth
    stats = window.receiver.statistics()
    assert first and first[0].state[0] == pytest.approx(1051.)
    window.simulator.step_to(5.2)
    window.refresh()
    second = window.console_map.live_truth
    assert second[0].state[0] == pytest.approx(1052.)
    assert second[0].time > first[0].time
    assert window.console_map.snapshot == before
    assert window.receiver.statistics()['frames_received'] == stats['frames_received']
    assert window.receiver.statistics()['snapshot_cache'] == stats['snapshot_cache']
    window.simulator.pause()
    window.refresh()
    assert window.console_map.live_truth == second
    window.stop_simulator()
    assert window.receiver.is_active
    assert not window.console_map.live_truth
    assert window.console_map.snapshot.tracks
