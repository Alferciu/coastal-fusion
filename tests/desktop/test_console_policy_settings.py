"""Desktop policy belongs to the Console, not the scenario document."""

import json

import pytest
from PySide6 import QtWidgets

from coastal_fusion import i18n
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader
from coastal_fusion.scenario_catalog import ScenarioCatalog
from tests.desktop.test_product_workflow import wait_for_completion, window


@pytest.mark.parametrize(("stored", "effective"), [(None, .52), (.375, .375)])
def test_console_group_wait_defaults_without_replacing_saved_preference(qtbot, tmp_path, stored, effective):
    settings = i18n.settings()
    if stored is not None:
        settings.setValue("console/groupWait", stored)
        settings.sync()
    widget = ProductWindow(recording_directory=tmp_path / "recordings", causal_input=True, reception_port=0)
    qtbot.addWidget(widget)
    widget.timer.stop()
    assert widget.console_group_wait.value() == effective
    assert settings.contains("console/groupWait") is (stored is not None)
    if stored is not None:
        assert settings.value("console/groupWait", type=float) == stored


def test_immediate_policy_has_no_wait_controls_and_keeps_other_preferences(qtbot, tmp_path):
    settings = i18n.settings()
    settings.setValue("console/groupWait", .375)
    window = ProductWindow(recording_directory=tmp_path / "recordings", causal_input=True, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    selector = window.console_processing
    selector.setCurrentIndex(selector.findData("reference"))
    window.console_cycle.setValue(2.)
    selector.setCurrentIndex(selector.findData("immediate"))
    window.refresh()
    assert selector.currentText() == "Inmediato"
    assert not window.console_settings_form.isRowVisible(window.console_cycle)
    assert not window.console_settings_form.isRowVisible(window.console_group_wait)
    window.language_actions["en_GB"].trigger()
    assert selector.currentText() == "Immediate"
    assert i18n.settings().value("console/processingPolicy") == "immediate"

    reopened = ProductWindow(recording_directory=tmp_path / "recordings", causal_input=True, reception_port=0)
    qtbot.addWidget(reopened)
    reopened.timer.stop()
    assert reopened.console_processing.currentData() == "immediate"
    assert reopened.console_cycle.value() == 2.
    assert reopened.console_group_wait.value() == .375


@pytest.mark.parametrize(("mode", "interval", "first_incorporation"), [
    ("available", None, .77), ("reference", 5., 5.), ("reference", 2.5, 2.5), ("immediate", None, .25),
])
def test_console_policy_controls_the_same_scenario_and_is_recorded(
    window, qtbot, tmp_path, mode, interval, first_incorporation,
):
    window.editor.catalog = ScenarioCatalog(user_root=tmp_path)
    # The input fields deliberately request the other policy and output grid.
    path = tmp_path / "cartagena.json"
    scenario = ScenarioConfig(name="Cartagena", duration=2.0, fusion_period=.25, truth_step=.25,
                              temporal_mode="reference" if mode == "available" else "available",
                              sensors=[SensorConfig(period=1.0, delay=.25)])
    scenario.tracking.confirmation_hits = 1
    scenario.tracking.timeout = 1.0
    scenario.tracking.radar_drop_sweeps = 8
    scenario.save(path)
    window.console_processing.setCurrentIndex(window.console_processing.findData(mode))
    if mode == "reference":
        assert window.console_cycle.value() == 5.
        window.console_cycle.setValue(interval)
    window.open_scenario(path)
    assert window.console_processing.currentData() == mode
    assert window.receiver.desktop_cycle_interval == (interval or 5.)
    runtime_keys = {"temporal_mode", "fusion_period", "cycle_interval", "data_group_wait", "group_timeout"}
    assert not runtime_keys.intersection(json.loads(window.advanced.json_editor.toPlainText()))
    saved = window.editor.save_scenario(tmp_path / "saved.json")
    assert not runtime_keys.intersection(json.loads(saved.read_text(encoding="utf-8")))
    assert json.loads(saved.read_text(encoding="utf-8"))["tracking"]["radar_drop_sweeps"] == 8

    window.test_mode.setChecked(True)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    window.activate_reception()
    window.start_simulator()
    window.refresh()
    assert not window.console_processing.isEnabled()
    assert not window.console_cycle.isEnabled()
    assert window.console_settings_dialog.findChild(QtWidgets.QDoubleSpinBox, "consoleAisReceiveDelayBudget") is None
    wait_for_completion(qtbot, window)
    with RecordingReader(window.receiver.last_recording_path) as reader:
        execution = reader.executions()[0]
        assert execution["configuration"]["temporal_mode"] == mode
        assert execution["configuration"]["fusion_period"] == 1.
        assert execution["configuration"]["cycle_interval"] == interval
        assert execution["configuration"]["tracking"]["radar_drop_sweeps"] == 8
        assert reader.times(limit=3) == [0., 1., 2.]
        report = reader.reports(limit=1)[0]
        assert report.received_at == .25
        assert report.incorporated_at == first_incorporation
    assert window.receiver.statistics()["temporal_mode"] == mode


def test_test_mode_controls_and_language_marks_share_state_in_detached_windows(window):
    assert window.simulation_page.isAncestorOf(window.test_mode)
    assert window.console.isAncestorOf(window.console_test_mode)
    assert not window.test_mode.isChecked() and not window.console_test_mode.isChecked()
    assert window.console_test_notice.isHidden()
    window.workspace_windows.detach(1)
    assert window.spaces.currentIndex() == 0
    window.console_test_mode.click()
    assert window.spaces.currentIndex() == 0 and window.test_mode.isChecked()
    assert window.receiver.test_mode and not window.console_test_notice.isHidden()
    assert window.simulation_page.isAncestorOf(window.test_mode)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    window.test_mode.click()
    assert not window.console_test_mode.isChecked() and not window.receiver.test_mode
    assert window.console_test_notice.isHidden() and window.sim_rate.currentData() == 1
    window.test_mode.click()
    assert window.console_test_mode.isChecked() and window.receiver.test_mode
    assert window.language_actions["es_ES"].isChecked()
    window.language_actions["en_GB"].trigger()
    assert i18n.language() == "en_GB"
    assert window.language_actions["en_GB"].isChecked() and not window.language_actions["es_ES"].isChecked()
    window.language_actions["en_GB"].trigger()
    assert window.language_actions["en_GB"].isChecked()
    assert window.console_test_notice.text() == "Test mode active"
    assert window.console_test_mode.text() == window.test_mode.text() == "Test mode"
    window.language_actions["es_ES"].trigger()
    assert window.console_test_notice.text() == "Modo pruebas activo"
    assert window.console_test_mode.text() == window.test_mode.text() == "Modo pruebas"


def test_console_test_mode_cannot_change_active_reception_or_simulation(window):
    controls = (window.console_test_mode, window.test_mode)
    window.activate_reception()
    path = window.receiver.recording_path
    assert path is not None and all(not control.isEnabled() for control in controls)
    window.console_test_mode.setChecked(True)
    assert not any(control.isChecked() for control in controls)
    assert window.receiver.recording_path == path and not window.receiver.test_mode
    window.stop_reception()
    assert all(control.isEnabled() for control in controls)

    window.editor.set_configuration(ScenarioConfig(duration=60., sensors=[SensorConfig()]))
    window.start_simulator()
    assert window.simulator.running and not window.receiver.is_active
    assert all(not control.isEnabled() for control in controls)
    window.pause_simulator()
    assert window.simulator.paused and all(not control.isEnabled() for control in controls)
    window.console_test_mode.setChecked(True)
    assert not any(control.isChecked() for control in controls) and not window.receiver.test_mode
    window.stop_simulator()
    assert all(control.isEnabled() for control in controls)
    window.console_test_mode.click()
    assert all(control.isChecked() for control in controls) and window.receiver.test_mode
    window.activate_reception()
    assert window.receiver.is_active and window.receiver.test_mode
    assert window.receiver.recording_path is None and all(not control.isEnabled() for control in controls)


@pytest.mark.parametrize(("first", "next_mode"), [("available", "reference"), ("reference", "available")])
def test_processing_policy_applies_to_next_reception_without_restarting_simulator(window, qtbot, first, next_mode):
    scenario = ScenarioConfig(name="Live reception change", duration=60., truth_step=.25,
                              sensors=[SensorConfig(period=.25, delay=.1)])
    window.editor.set_configuration(scenario)
    window.test_mode.setChecked(True)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    selector = window.console_processing
    selector.setCurrentIndex(selector.findData(first))
    window.activate_reception()
    first_session = window.receiver.session_id
    assert not selector.isEnabled() and not window.console_cycle.isEnabled()
    selector.setCurrentIndex(selector.findData(next_mode))
    assert selector.currentData() == first and window.receiver.desktop_temporal_mode == first
    window.start_simulator()
    simulator = window.simulator
    qtbot.waitUntil(lambda: bool(window.receiver.view_result(report_limit=1).reports), timeout=5000)
    window.pause_simulator()
    assert simulator.paused and window.receiver.statistics()["paused"]
    selector.setCurrentIndex(selector.findData(next_mode))
    assert not selector.isEnabled() and selector.currentData() == first
    window.pause_simulator()
    window.stop_reception()
    former_path = window.receiver.last_recording_path
    with RecordingReader(former_path) as reader:
        former_counts = reader.snapshot_count, reader.report_count
        assert reader.executions()[0]["configuration"]["temporal_mode"] == first

    assert simulator.running and selector.isEnabled()
    stopped_at = simulator.current_time
    selector.setCurrentIndex(selector.findData(next_mode))
    if next_mode == "reference":
        window.console_cycle.setValue(2.5)
    assert simulator.configuration.temporal_mode == first
    assert simulator.current_time >= stopped_at and selector.currentData() == next_mode
    window.activate_reception()
    assert simulator is window.simulator and simulator.running
    assert window.receiver.session_id != first_session and not selector.isEnabled()
    qtbot.waitUntil(lambda: bool(window.receiver.view_result(report_limit=1).reports), timeout=5000)
    path = window.receiver.recording_path
    with RecordingReader(path) as reader:
        execution = reader.executions()[0]
        assert execution["configuration"]["temporal_mode"] == next_mode
        assert execution["configuration"]["cycle_interval"] == (2.5 if next_mode == "reference" else None)
        assert execution["configuration"]["fusion_period"] == 1.
        assert execution["local_start"] >= stopped_at
        assert all(row.observed_local_at >= execution["local_start"] for row in reader.reports(limit=1000))
    with RecordingReader(former_path) as reader:
        assert (reader.snapshot_count, reader.report_count) == former_counts
