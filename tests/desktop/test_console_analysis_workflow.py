"""The new shell uses independent real services and recorded outputs."""

import pytest
from PySide6 import QtCore, QtGui

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_result


@pytest.fixture
def product(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path / "recordings", reception_port=0)
    qtbot.addWidget(window)
    window.resize(1400, 1000)
    window.show()
    yield window


def test_console_opens_without_a_scenario_simulator_or_play_button(product):
    product.refresh()
    assert product.spaces.count() == 3
    assert product.spaces.currentIndex() == 0
    assert product.simulator is None
    assert not product.receiver.is_active
    assert product.receiver.latest_snapshot is None
    assert not product.truth_check.isChecked()
    assert not product.console_map.preferences["evaluation_mode"]
    assert product.console_map.configuration.vessels == []
    assert product.console_map.configuration.sensors == []


def test_receiver_can_wait_without_starting_simulator(product, qtbot):
    product.activate_reception()
    qtbot.wait(100)
    product.refresh()
    assert product.receiver.is_active
    assert product.receiver.endpoint[0] == "127.0.0.1"
    assert product.simulator is None
    assert not hasattr(product, "clock_mode")
    assert not product.test_mode.isChecked()
    product.test_mode.setChecked(True)
    assert not product.test_mode.isChecked() and not product.receiver.test_mode
    assert product.sources_table.rowCount() == 0
    product.stop_reception()
    assert not product.receiver.is_active


def test_simulator_feeds_console_then_analysis_reads_recording(product, qtbot):
    config = ScenarioConfig(duration=3, fusion_period=1)
    for sensor in config.sensors:
        sensor.period, sensor.offset = 1, 0
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.state in {"completed", "failed"}, timeout=15000)
    assert not product.simulator.error
    assert product.simulator.state == "completed"
    product.refresh()
    assert product.receiver.is_active
    assert product.receiver.latest_snapshot is not None
    assert product.sources_table.rowCount() == 3
    assert product.receiver.latest_snapshot.truth == ()
    assert product.receiver.latest_snapshot.metrics.gospa is None
    paths = list(product.recording_directory.glob("*.sqlite"))
    assert len(paths) == 1
    path = paths[0]
    # Validate a stable revision, then let maintenance extend that same
    # recording. A write during the integrity scan is correctly rejected.
    paused = product.receiver.set_post_run_paused(True)
    product.selected_track, product.selected_report_id = "TR001", "a-report-from-another-recording"
    product.analysis.open_recording(path)
    assert product.selected_track is None and product.selected_report_id is None
    assert product.analysis.frame_count >= 4
    first_frame = product.analysis.frame(0)
    with RecordingReader(path) as reader:
        assert first_frame == reader.snapshot(0)
    product.analysis.set_frame(3)
    assert product.analysis.frame(3).metrics.gospa is not None
    assert product.analysis.frame(3).truth
    assert not product.analysis.map.preferences["evaluation_mode"]
    if paused:
        qtbot.waitUntil(lambda: product.analysis.loading is None and product.analysis.recording.ready,
                        timeout=10000)
        initial = product.receiver.latest_snapshot.time
        assert product.receiver.set_post_run_paused(False)
        qtbot.waitUntil(lambda: product.receiver.recording_path is None
                        or product.receiver.latest_snapshot.time > initial)
    # The active receiver can append maintenance frames after the simulator ends.
    # Reopen the closed capture so both readers count the same final publication set.
    product.stop_reception()
    assert not product.receiver.is_active
    product.analysis.open_recording(path)
    with RecordingReader(path) as reader:
        assert product.analysis.frame_count == reader.snapshot_count
        qtbot.waitUntil(lambda: product.analysis.loading is None and product.analysis.reader is not None
                        and product.analysis.recording.ready, timeout=10000)
        assert product.analysis.recording_source.path == path.resolve()
        assert product.analysis.frame_count == reader.snapshot_count
    product.analysis.set_frame(0)
    assert product.analysis.index == 0
    assert product.analysis.frame(0) == first_frame


def test_recorded_report_inspector_does_not_reveal_future_association(product, tmp_path):
    from PySide6 import QtCore, QtWidgets
    from coastal_fusion.domain import MetricPoint, ReportRecord, RunResult, Snapshot
    report = ReportRecord("report-one", "radar-one", "radar", 0, None, None,
        received_at=1, incorporated_at=5, decision_at=5, status="incorporated",
        association="update", track_number="TR001")
    metric = MetricPoint(2, None, None, None, None, None, 0, 0)
    result = RunResult("recording", ScenarioConfig().to_dict(),
        snapshots=[Snapshot(2, (), (), metric, None)], reports=[report])
    path = write_result(tmp_path / "pending-report.sqlite", result)
    product.analysis.open_recording(path)
    product.spaces.setCurrentIndex(2)
    product._select_report("report-one")
    inspector = product.properties
    inspector.open_technical_details()
    rows = {path[0]: item.text(1) for path, item in inspector.technical_fields._paths().items()}
    inspector.technical_dialog.close()
    assert rows["status"] == "pending_fusion"
    assert rows["track_number"] == "None"
    assert rows["association"] == ""
    assert rows["incorporated_at"] == "None"


def test_unknown_send_time_remains_unknown_before_reception():
    from coastal_fusion.domain import ReportRecord
    from coastal_fusion.presentation import report_at_time
    report = ReportRecord("report-one", "radar-one", "radar", 10, None, None, received_at=12)
    visible = report_at_time(report, 5)
    assert visible["received_at"] is None and visible["sent_at"] is None
    assert visible["message_text"] == "Message has not been received at this replay time."


def test_v4_help_explains_three_workspaces_in_both_languages(product, qtbot):
    from coastal_fusion.help_dialog import HelpDialog, _BATCH_TOOLS, _CAMPAIGN, _SECTIONS, _SETUP
    from coastal_fusion.i18n import set_language

    dialog = HelpDialog(product)
    dialog.resize(520, 510)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        for locale, title, contents, close in (("es_ES", "Ayuda", "Índice", "Cerrar"),
                                               ("en_GB", "Help", "Contents", "Close")):
            set_language(locale, persist=False)
            assert dialog.windowTitle() == title
            assert dialog.contents_button.text() == contents
            assert dialog.close_button.text() == close
            browser = dialog.browser
            html, plain = browser.toHtml(), browser.toPlainText()
            for anchor, es, en, _ in _SECTIONS:
                assert f'href="#{anchor}"' in html and f'name="{anchor}"' in html
                assert html.count(f'src="help-icon:{anchor}"') == 2
                assert (es if locale == "es_ES" else en) in plain
                resource = browser.document().resource(
                    QtGui.QTextDocument.ResourceType.ImageResource, QtCore.QUrl(f"help-icon:{anchor}"))
                assert not resource.isNull()
            assert all(command in plain for command in (_SETUP, _CAMPAIGN, _BATCH_TOOLS))
            edit_actions = (("Añadir maniobra…", "Editar maniobra…", "Eliminar maniobra") if locale == "es_ES"
                            else ("Add manoeuvre…", "Edit manoeuvre…", "Remove manoeuvre"))
            assert all(action in plain for action in edit_actions)
            assert browser.horizontalScrollBar().maximum() == 0
            browser.setSource(QtCore.QUrl("#batch-runs"))
            assert browser.verticalScrollBar().value() > 0
            dialog.contents_button.click()
            assert browser.verticalScrollBar().value() <= browser.document().documentMargin()
        assert product.analysis.table_button.text() == "Tables"
    finally:
        set_language("es_ES", persist=False)
    assert dialog.close_button.text() == 'Cerrar'
    assert "Consola" in dialog.browser.toPlainText()
    dialog.close()


def test_changing_distance_preferences_keeps_the_selected_console_track(product, qtbot):
    from copy import deepcopy
    config = ScenarioConfig(duration=30, fusion_period=1)
    for sensor in config.sensors:
        sensor.period, sensor.offset = 1, 0
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.receiver.latest_snapshot is not None
                   and any(track.confirmed for track in product.receiver.latest_snapshot.tracks), timeout=10000)
    product.pause_simulator()
    product.spaces.setCurrentIndex(0)
    number = next(track.number for track in product.receiver.latest_snapshot.tracks if track.confirmed)
    product._select_track(number)
    values = deepcopy(product.preferences)
    values["distance_unit"] = "m" if values["distance_unit"] != "m" else "NM"
    product.apply_preferences(values)
    assert product.spaces.currentIndex() == 0
    assert product.selected_track == number
    assert product.selected_sensor_id is None
    assert product.selected_report_id is None
