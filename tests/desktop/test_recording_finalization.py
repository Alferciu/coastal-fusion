"""Verify when the desktop may evaluate a closed capture and reload its results."""

from threading import Event

import pytest

from coastal_fusion import recording_evaluation
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader


@pytest.mark.parametrize("test_mode", [False, True])
def test_closed_desktop_capture_evaluates_in_background(qtbot, tmp_path, monkeypatch, test_mode):
    started, release = Event(), Event()
    evaluate = recording_evaluation.evaluate_saved_reference

    def blocked_evaluation(path, *, allow_partial=False):
        started.set()
        assert release.wait(12), "The foreground did not progress while evaluation was pending."
        return evaluate(path, allow_partial=allow_partial)

    monkeypatch.setattr(recording_evaluation, "evaluate_saved_reference", blocked_evaluation)
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    window.show()
    scenario = ScenarioConfig(duration=2.0, sensors=[SensorConfig(period=.5)])
    window.editor.set_configuration(scenario)
    window.console_test_mode.setChecked(test_mode)
    window.activate_reception()
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10 if test_mode else 1))
    window.start_simulator()
    try:
        qtbot.waitUntil(lambda: window.receiver.last_recording_path is not None, timeout=6000)
        path = window.receiver.last_recording_path
        if not test_mode:
            qtbot.waitUntil(lambda: window.simulator.display_snapshot()["state"] == "completed", timeout=6000)
            assert window.receiver.recording_path == path and not started.is_set()
            window.stop_reception()
        qtbot.waitUntil(started.is_set, timeout=9000)
        assert window.receiver.recording_path is None
        assert window.pending_recording_evaluations == (path,)

        with RecordingReader(path) as reader:
            assert reader.metadata["state"] == "completed"
            matched = reader.connection.execute(
                "SELECT time FROM snapshots JOIN live_reference USING(time) ORDER BY time").fetchall()
            assert matched
            assert not reader.connection.execute("SELECT 1 FROM evaluations").fetchall()
            if test_mode:
                assert reader.last_time > matched[-1][0], "The prediction tail should have no reference."

        if test_mode:
            assert not window.close() and window.isVisible()
            release.set()
            qtbot.waitUntil(lambda: not window.isVisible(), timeout=8000)
        else:
            cursor_time = matched[-1][0]
            window.analysis.open_recording(path, cursor_time=cursor_time, show_reference=True)
            previous_reader = window.analysis.reader
            assert previous_reader is not None
            release.set()
            qtbot.waitUntil(lambda: window.analysis.reader is not None
                            and window.analysis.reader is not previous_reader
                            and window.analysis.loading is None and window.analysis.recording.ready, timeout=8000)
            assert window.analysis.recording_source.path == path.resolve()
            assert window.analysis.frame(window.analysis.index).time == cursor_time
            assert window.analysis.frame(window.analysis.index).metrics.gospa is not None
            assert window.analysis.truth_check.isChecked()

        with RecordingReader(path) as reader:
            stored = reader.connection.execute("SELECT time FROM evaluations ORDER BY time").fetchall()
            assert stored == matched
    finally:
        release.set()
        window.close()
        qtbot.waitUntil(lambda: not window.isVisible(), timeout=8000)
