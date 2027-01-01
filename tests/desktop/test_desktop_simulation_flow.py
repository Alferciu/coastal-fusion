"""UI contracts use real independent services and preserve recorded science."""
import pytest
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader


@pytest.fixture
def window(qtbot,tmp_path):
    window=ProductWindow(recording_directory=tmp_path/'records',reception_port=0)
    qtbot.addWidget(window)
    window.show()
    config=ScenarioConfig(duration=60,fusion_period=1)
    for sensor in config.sensors: sensor.period,sensor.offset=1,0
    window.editor.set_configuration(config)
    window._editor_changed(config)
    assert not window.test_mode.isChecked()
    assert window.sim_rate.currentData() == 1
    yield window
    window.close()


def test_simulator_can_run_before_console_and_join_with_new_products(window,qtbot):
    window.test_mode.setChecked(True)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    window.start_simulator()
    qtbot.waitUntil(lambda:window.simulator.current_time>=1,timeout=10000)
    assert not window.receiver.is_active
    assert window.simulator.state=='running'
    assert window.simulator.connection_state=='waiting'
    window.activate_reception()
    qtbot.waitUntil(lambda:window.receiver.statistics()['frames_received']>=9,timeout=10000)
    assert len(window.receiver.sources())==3
    assert all(source['registered'] for source in window.receiver.sources())
    assert window.receiver.statistics()['effective_clock_mode']=='simulated'


def test_restart_running_continues_but_restart_stopped_remains_prepared(window,qtbot):
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda:window.receiver.latest_snapshot is not None and window.receiver.current_time>=2,timeout=10000)
    old=window.receiver.session_id
    execution = window.simulator.execution_id
    path = window.receiver.recording_path
    window.reset_simulator()
    qtbot.waitUntil(lambda:window.simulator.execution_id!=execution and window.simulator.running
                   and window.receiver.statistics()['execution_count'] == 2,timeout=10000)
    assert window.receiver.session_id == old and window.receiver.recording_path == path
    assert window.receiver.statistics()['execution']['local_start'] == 0
    window.stop_simulator()
    window.reset_simulator()
    assert not window.simulator.running and window.simulator.current_time==0


def test_paused_truth_overlay_has_the_same_origin_in_both_maps(window,qtbot):
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda:window.receiver.latest_snapshot is not None and window.receiver.current_time>=2,timeout=10000)
    window.pause_simulator()
    window.truth_check.setChecked(True)
    window.spaces.setCurrentIndex(0)
    window.refresh()
    reference=window.console_map.live_truth
    time=window.console_map.reference_presented_at
    window.spaces.setCurrentIndex(1)
    window.refresh()
    reader = window._current_reader()
    # Normal reception keeps advancing while the simulator is paused. Compare
    # the exact frame presented by the console, not a later moving DB tail.
    row = reader.connection.execute("SELECT id FROM snapshots WHERE time=?", (time,)).fetchone()
    assert row is not None
    frame = reader.snapshot(row[0]-1)
    assert reference == frame.truth
    assert time == frame.time
    assert frame.local_time <= window.sim_map.presentation_now
    assert window.receiver.latest_snapshot.truth==()
    assert window.receiver.latest_snapshot.metrics.gospa is None


def test_stop_reception_retains_session_tracks_and_marks_sources_disconnected(window,qtbot):
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda:window.receiver.latest_snapshot is not None
                   and bool(window.receiver.latest_snapshot.tracks),timeout=10000)
    session = window.receiver.session_id
    frame = window.receiver.latest_snapshot
    path = window.receiver.recording_path
    window.stop_reception()
    window.refresh()
    assert not window.receiver.is_active
    assert all(not source['connected'] for source in window.receiver.sources())
    assert window.receiver.session_id == session
    assert window.receiver.recording_path is None
    assert window.receiver.last_recording_path == path
    assert window.receiver.statistics()['recording_state'] == 'closed'
    assert window.console_map.snapshot is not None
    assert {track.number for track in window.console_map.snapshot.tracks} == {track.number for track in frame.tracks}
    assert window._recording_reader is None
    reader = RecordingReader(path)
    try:
        assert reader.metadata['state'] == 'completed'
        count = reader.snapshot_count
        qtbot.wait(150)
        assert reader.snapshot_count == count
    finally:
        reader.close()
