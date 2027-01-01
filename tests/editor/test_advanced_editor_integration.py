"""Editor and vessel creation workflows in the simulator."""

from copy import deepcopy
import json
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.domain import MetricPoint, ReportRecord, Snapshot
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_current_recording


@pytest.fixture
def product(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path / "recordings", reception_port=0)
    qtbot.addWidget(window)
    window.resize(1400, 950)
    window.show()
    config = ScenarioConfig(duration=30, fusion_period=1, truth_step=.5)
    config.tracking.timeout = 3
    for sensor in config.sensors:
        sensor.period, sensor.offset = .5, 0
    window.editor.set_configuration(config)
    window._editor_changed(config)
    window.spaces.setCurrentIndex(1)
    qtbot.wait(20)
    yield window
    window.close()
    qtbot.wait(20)


def start_test_run(product, qtbot):
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.current_time >= .2, timeout=10000)


def test_start_commits_pending_advanced_seed_without_focus_loss(product, qtbot):
    previous = product.advanced.configuration().seed
    product.advanced.seed_edit.setText(str(previous + 100))
    assert product.advanced._applied_config.seed == previous
    start_test_run(product, qtbot)
    assert product.simulator.configuration.seed == previous + 100
    assert product.advanced.configuration().seed == previous + 100
    assert product.editor.configuration.seed == previous + 100


@pytest.mark.parametrize("text", ["", "4294967296"])
def test_invalid_pending_seed_stops_before_start_instead_of_using_old_seed(product, text):
    previous = product.editor.configuration.seed
    product.advanced.seed_edit.setText(text)
    with pytest.raises(ValueError, match=r"Seed must be an integer in \[0, 2\*\*32\)"):
        product.start_simulator()
    assert product.simulator is None
    assert product.editor.configuration.seed == previous
    assert product.advanced._applied_config.seed == previous


def test_unchanged_technical_commit_preserves_pending_scenario_name(product):
    changes = []
    product.advanced.configuration_changed.connect(changes.append)
    product.editor.scenario_name.setText("Pending scenario name")
    product.advanced.commit_pending_edits()
    assert not changes
    assert product.editor.scenario_name.text() == "Pending scenario name"
    effective = product.editor.get_configuration()
    assert effective.name == "Pending scenario name"
    assert product.advanced.configuration().name == effective.name


@pytest.mark.parametrize("apply", [False, True])
def test_json_draft_locks_structural_edits_then_reverts_or_applies_once(product, apply):
    original = product.editor.configuration.to_dict()
    draft = deepcopy(original)
    draft.update(name="Applied draft", truth_step=.2, fusion_period=2)
    product.advanced.json_editor.setPlainText(json.dumps(draft))
    assert product.advanced.has_pending_json
    assert not product.editor._editing_enabled and not product.sim_map._editing_enabled
    product.editor.add_vessel()
    product.editor.handle_map_drag("sensor", original["sensors"][0]["node_id"], 77, 88)
    assert product.editor.configuration.to_dict() == original
    with pytest.raises(ValueError, match="advanced JSON draft"):
        product.start_simulator()
    assert product.simulator is None
    if apply:
        assert product.advanced._validate_json()
    else:
        assert product.advanced.discard_pending_json()
    product.refresh()
    expected = ScenarioConfig.scenario_fields(draft if apply else original)
    assert "fusion_period" not in json.loads(product.advanced.json_editor.toPlainText())
    assert product.advanced.configuration().to_scenario_dict() == expected
    assert product.editor.configuration.to_scenario_dict() == expected
    assert product.editor._editing_enabled and product.sim_map._editing_enabled


@pytest.mark.parametrize("paused", [False, True])
def test_opening_advanced_dialog_cannot_unlock_running_or_paused_initial_data(product, qtbot, paused):
    start_test_run(product, qtbot)
    if paused:
        product.pause_simulator()
        qtbot.waitUntil(lambda: product.simulator.paused, timeout=5000)
    product.refresh()
    original = product.editor.configuration.to_dict()
    product.advanced_dialog.show()
    qtbot.wait(10)
    assert not product.editor._editing_enabled and not product.advanced._editing_enabled
    product.editor.add_vessel()
    product.editor.new_scenario()
    product.editor.handle_map_drag("sensor", original["sensors"][0]["node_id"], 77, 88)
    product.advanced.json_editor.setPlainText("{}")
    product.advanced._validate_json()
    assert product.editor.configuration.to_dict() == original
    assert product.advanced.configuration().to_dict() == original
    assert not product.advanced.has_pending_json


def test_form_values_create_exactly_one_vessel_without_gesture_or_filter_trace(product):
    before = len(product.editor.configuration.vessels)
    product.create_vessel_form()
    dialog = product._vessel_dialog
    dialog.set_map_position(1234.56789, -678.9)
    dialog.speed.setValue(8)
    dialog.heading.setValue(90)
    dialog.identity.setText("224123456")
    dialog.vessel_class.setCurrentIndex(dialog.vessel_class.findData("Large ship"))
    dialog._submit()
    assert product._vessel_dialog is None
    vessel = product.editor.configuration.vessels[-1]
    assert len(product.editor.configuration.vessels) == before + 1
    assert vessel.initial_state[0] == pytest.approx(1234.56789)
    assert vessel.initial_state[2] == pytest.approx(-678.9)
    assert vessel.initial_state[1] == pytest.approx(8 * 1852 / 3600)
    assert vessel.initial_state[3] == pytest.approx(0, abs=1e-10)
    assert vessel.identity == "224123456" and vessel.classification == "Large ship"
    assert product.receiver.latest_snapshot is None
    assert product.sim_map.interaction_mode == "select"
    assert product.spaces.currentIndex() == 1
    assert product.advanced.configuration().to_dict() == product.editor.configuration.to_dict()


def test_form_initial_speed_is_not_limited_by_explicit_control_actuator_limit(product):
    config = product.editor.configuration
    config.live_limits = {"max_speed": 12.5}
    product.editor.set_configuration(config)
    product._editor_changed(config)
    original = product.editor.configuration.to_dict()
    product.create_vessel_form()
    dialog = product._vessel_dialog
    dialog.identity.setText("224123456")
    dialog.speed.setValue(100)
    dialog._submit()
    assert product._vessel_dialog is None
    assert product.sim_map.interaction_mode == "select"
    actual = product.editor.configuration.to_dict()
    assert actual['live_limits'] == original['live_limits']
    assert actual['vessels'][:-1] == original['vessels']
    assert math.hypot(*product.editor.configuration.vessels[-1].initial_state[1::2]) == pytest.approx(100*1852/3600)


def test_form_revalidates_identity_when_map_click_arrives(product):
    product.create_vessel_form()
    dialog = product._vessel_dialog
    dialog.identity.setText("224123456")
    dialog.pick_button.click()
    assert dialog.awaiting_position
    # A second editor operation claims that MMSI before the pending map click.
    product.editor.add_vessel()
    product.editor.vessel_mmsi.setText("224123456")
    product.editor.vessel_mmsi.editingFinished.emit()
    original = product.editor.configuration.to_dict()
    product.sim_map.map_clicked.emit(2300, 1700)
    assert product._vessel_dialog is dialog and dialog.isVisible()
    assert not dialog.awaiting_position and dialog.error_label.text()
    assert product.editor.configuration.to_dict() == original


@pytest.mark.parametrize("finished", [False, True])
def test_map_form_placement_is_one_click_and_remains_visible_without_truth_overlay(product, qtbot, finished):
    previous_recording = None
    previous_counts = None
    if finished:
        config = product.editor.configuration
        config.duration = 1
        product.editor.set_configuration(config)
        product._editor_changed(config)
        product.test_mode.setChecked(True)
        product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
        product.activate_reception()
        product.start_simulator()
        qtbot.waitUntil(lambda: product.simulator.state == "completed", timeout=10000)
        # Automatic completion leaves the recorded maintenance tail running.
        qtbot.waitUntil(lambda: product.receiver.recording_path is None, timeout=10000)
        previous_recording = product.receiver.last_recording_path
        with RecordingReader(previous_recording) as reader:
            previous_counts = reader.snapshot_count, reader.report_count
    product.truth_check.setChecked(False)
    before = len(product.editor.configuration.vessels)
    product.create_vessel_form()
    dialog = product._vessel_dialog
    dialog.pick_button.click()
    assert dialog.awaiting_position and not dialog.isVisible()
    assert product.sim_map.interaction_mode == "place_vessel_form"
    product.sim_map.map_clicked.emit(1400, 900)
    assert product._vessel_dialog is None
    assert product.sim_map.interaction_mode == "select"
    vessel = product.editor.configuration.vessels[-1]
    assert len(product.editor.configuration.vessels) == before + 1
    assert vessel.initial_state[::2] == [1400, 900]
    assert product.spaces.currentIndex() == 1
    assert product.sim_map.configuration.vessels[-1].truth_id == vessel.truth_id
    assert product.sim_map.snapshot is None
    assert product.sim_map.items_by_layer["truth"]
    assert not product.truth_check.isChecked()
    assert product.advanced.configuration().to_dict() == product.editor.configuration.to_dict()
    if previous_recording:
        with RecordingReader(previous_recording) as reader:
            assert (reader.snapshot_count, reader.report_count) == previous_counts


def test_prepared_editor_speed_keeps_exact_si_when_display_units_change(product):
    original = product.editor.configuration.to_dict()
    product.apply_preferences({**product.preferences, "speed_unit": "m/s"})
    product.editor.vessel_speed.setValue(6.123456789)
    expected = product.editor.configuration.to_dict()
    for unit in ("kt", "m/s", "kt", "m/s"):
        product.apply_preferences({**product.preferences, "speed_unit": unit})
        assert product.editor.configuration.to_dict() == expected
        assert math.hypot(*product.editor.configuration.vessels[0].initial_state[1::2]) == pytest.approx(6.123456789, abs=1e-9)
    assert original["vessels"][0]["initial_state"][::2] == expected["vessels"][0]["initial_state"][::2]


def test_running_form_cannot_create_or_change_initial_scenario(product, qtbot, monkeypatch):
    start_test_run(product, qtbot)
    product.pause_simulator()
    qtbot.waitUntil(lambda: product.simulator.paused, timeout=5000)
    original = product.editor.configuration.to_dict()
    commands = []
    # This is a UI command-boundary assertion, not a simulated filter result.
    monkeypatch.setattr(product.simulator, "command", lambda *args, **kwargs: commands.append((args, kwargs)))
    product.create_vessel_form()
    assert product._vessel_dialog is None
    assert not commands
    assert product.editor.configuration.to_dict() == original
    assert product.advanced.configuration().to_dict() == original


def test_reset_before_start_preserves_camera_and_cannot_start_a_service(product, qtbot):
    product.sim_map.setRange(xRange=(7000, 9000), yRange=(-1000, 1000), padding=0)
    qtbot.wait(40)
    camera = product.sim_map.camera_state()
    original = product.editor.configuration.to_dict()
    product.reset_simulator()
    qtbot.waitUntil(lambda: product.sim_map._pending_camera is None, timeout=3000)
    actual = product.sim_map.camera_state()
    assert actual["center"] == pytest.approx(camera["center"])
    assert actual["meters_per_pixel"] == pytest.approx(camera["meters_per_pixel"])
    assert product.simulator is None
    assert product.editor.configuration.to_dict() == original
    assert not hasattr(product, "_guide_vessel")


def test_language_changes_keep_dock_actions_and_detached_workspace_titles_consistent(product):
    product.workspace_windows.detach(1)
    host = product.workspace_windows.windows[1]
    for code in ("en_GB", "es_ES", "en_GB"):
        set_language(code, persist=False)
        assert host.windowTitle() == "Coastal Fusion · " + tr("Simulator")
        for dock in product.findChildren(QtWidgets.QDockWidget):
            assert dock.windowTitle() == dock.toggleViewAction().text()
    product.workspace_windows.restore_all()


def test_natural_completion_retains_producer_end_when_last_cycle_precedes_it(product, qtbot):
    config = product.editor.configuration
    config.duration = 1.6
    config.fusion_period = 5
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.state in {"completed", "failed"}, timeout=10000)
    assert not product.simulator.error
    assert product.simulator.state == "completed"
    assert product.simulator.display_snapshot()["time"] == pytest.approx(1.6)
    product.refresh()
    assert "completed" in product.sim_status.text() or tr("completed") in product.sim_status.text()


def test_opening_a_recording_never_replaces_the_prepared_scenario(product, tmp_path):
    original = product.editor.configuration.to_dict()
    recorded = ScenarioConfig(name="Other recorded scenario", duration=2)
    metric = MetricPoint(0, None, None, None, None, None, 0, 0)
    path = write_current_recording(tmp_path / "other.sqlite", recorded,
                                   [Snapshot(0, (), (), metric, None)])
    product.analysis.open_recording(path)
    assert product.analysis.config.name == "Other recorded scenario"
    assert product.editor.configuration.to_dict() == original
    assert product.advanced.configuration().to_dict() == original


def test_filtered_reports_do_not_block_inspection_of_an_exact_rejected_report(product, tmp_path):
    config = product.editor.configuration
    source = config.sensors[0].source_id
    report = ReportRecord("rejected-report", source, "radar", 0, None, None,
        received_at=1, decision_at=5, status="rejected_out_of_sequence",
        reason="origin is older than the processing epoch", values=(0, 1000))
    metric = MetricPoint(5, None, None, None, None, None, 0, 0)
    path = write_current_recording(tmp_path / "rejection.sqlite", config,
                                   [Snapshot(5, (), (), metric, None)], [report])
    product.analysis.open_recording(path)
    product.spaces.setCurrentIndex(2)
    product.analysis.track_filter.setText("TR999")
    product.analysis.refresh_reports()
    assert product.analysis.reports.rowCount() == 0
    product._select_report(report.report_id)
    assert product.selected_report_id == report.report_id
    inspector = product.properties
    inspector.open_technical_details()
    values = {path[0]: item.text(1) for path, item in inspector.technical_fields._paths().items()}
    inspector.technical_dialog.close()
    assert values["report_id"] == report.report_id
    assert values["status"] == "rejected_out_of_sequence"
    assert product.analysis.reports.rowCount() == 0


def test_editor_route_and_second_radar_reach_the_real_source_service(product, qtbot):
    config = product.editor.configuration
    config.duration = 2
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.apply_preferences({**product.preferences, "speed_unit": "m/s"})
    source_id = product.editor.add_sensor("radar")
    product.editor.sensor_fields["period"].setValue(.5)
    product.editor.request_placement("sensor")
    product.editor.handle_map_click(-200, 300)
    product.editor.handle_map_drag("sensor", source_id, -250, 350)
    vessel_id = product.editor.configuration.vessels[0].truth_id
    product.editor.select_object("vessel", vessel_id)
    product.editor.show_page("Routes")
    product.editor.begin_route_drawing()
    product.editor.handle_map_click(1050, 520)
    product.editor.handle_map_click(1100, 550)
    assert product.editor.finish_route_drawing()
    product.editor.route_table.item(0, 3).setText("4")
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.state in {"completed", "failed"}, timeout=10000)
    assert not product.simulator.error
    effective = product.simulator.configuration
    assert len(effective.sensors) == 4
    added = next(sensor for sensor in effective.sensors if sensor.source_id == source_id)
    assert (added.east, added.north) == (-250, 350)
    assert effective.vessels[0].waypoints[0] == {"east": 1050, "north": 520, "speed": 4}
    paths = list(product.recording_directory.glob("*.sqlite"))
    assert len(paths) == 1
    with RecordingReader(paths[0]) as reader:
        reports = reader.reports(limit=10000)
        assert any(record.source_id == source_id and record.received_at is not None for record in reports)
        assert len({record.source_id for record in reports if record.kind == "radar"}) == 2
        evaluated = [reader.snapshot(i) for i in range(reader.snapshot_count) if reader.snapshot(i).truth]
        assert evaluated[-1].truth[0].state[0] != config.vessels[0].initial_state[0]
