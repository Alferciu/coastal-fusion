"""The desktop experiment clock remains shared until maintenance completes."""
import math
import time
from types import SimpleNamespace

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig, SensorConfig, TrackingConfig
from coastal_fusion.i18n import tr
from coastal_fusion.presentation_units import format_eta
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService
from tests.desktop.test_product_workflow import set_scenario, window


@pytest.mark.parametrize("policy", ["available", "reference"])
@pytest.mark.parametrize("ending", ["automatic", "manual"])
def test_shared_pause_in_simulation_and_post_run(window, qtbot, policy, ending):
    configuration = ScenarioConfig(
        name="Shared experiment clock", duration=8. if ending == "automatic" else 30.,
        truth_step=.1, sensors=[SensorConfig(period=1., delay=.1, bearing_std_deg=.01, range_std_m=.1)],
        # Retain the original 6/11/25 s phase windows so both states are
        # observable after shutdown even with a five-second batch at 10×.
        tracking=TrackingConfig(confirmation_hits=1, radar_prediction_sweeps=6,
                                radar_lost_sweeps=11, radar_drop_sweeps=25),
    )
    window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
    window.test_mode.setChecked(True)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    set_scenario(window, configuration)
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda: window.receiver.latest_snapshot is not None
                   and bool(window.receiver.latest_snapshot.tracks), timeout=5000)
    window.pause_simulator()
    assert window.simulator.paused and window.receiver.statistics()["paused"]
    producer_at, receiver_at = window.simulator.current_time, window.receiver.current_time
    frame = window.receiver.latest_snapshot
    with RecordingReader(window.receiver.recording_path) as reader:
        evaluation_count = reader.connection.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0]
        qtbot.wait(200)
        assert reader.connection.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0] == evaluation_count
    assert (window.simulator.current_time, window.receiver.current_time) == (producer_at, receiver_at)
    assert window.receiver.latest_snapshot == frame
    window.refresh()
    qtbot.wait(30)
    map_size = window.console_map.size()
    if ending == "manual":
        window.stop_simulator()
        assert window.simulator.state == "stopped"
    else:
        window.pause_simulator()
    qtbot.waitUntil(lambda: window.receiver.statistics()["post_run_active"], timeout=5000)
    window.refresh()
    qtbot.wait(30)
    assert window.console_map.size() == map_size
    assert "\n" not in window.console_status.text()
    assert window.receiver.latest_snapshot.tracks and window.pause_experiment_action.isEnabled()
    assert not window.console_processing.isEnabled()

    QtWidgets.QApplication.setActiveWindow(window)
    qtbot.keyClick(window, QtCore.Qt.Key.Key_F6)
    post_run_at = window.receiver.current_time
    frame = window.receiver.latest_snapshot
    qtbot.wait(400)
    assert window.receiver.statistics()["paused"] and window.console_map._console_pause_started is not None
    assert window.receiver.current_time == post_run_at and window.receiver.latest_snapshot == frame
    window.refresh()
    assert window.console_map.size() == map_size
    assert "\n" not in window.console_status.text()
    qtbot.keyClick(window, QtCore.Qt.Key.Key_F6)
    qtbot.waitUntil(lambda: window.receiver.current_time > post_run_at, timeout=3000)
    assert window.receiver.current_time < post_run_at + 3.0
    assert window.simulator.current_time == (producer_at if ending == "manual" else configuration.duration)

    track = frame.tracks[0]
    for state in ("Prediction", "LOST"):
        def phase_visible():
            window.refresh()
            current = window.console_map.snapshot.tracks
            return bool(current) and current[0].number == track.number and window.console_map.display_track_status(current[0]) == state
        qtbot.waitUntil(phase_visible, timeout=5000)
        published = window.console_map.snapshot.tracks[0]
        age = math.floor(published.time - published.last_kinematic_at)
        assert tr("Last measurement: {age}", age=format_eta(age)) in window.console_map._track_label(published)
    qtbot.waitUntil(lambda: window.receiver.recording_path is None, timeout=5500)
    window.refresh()
    assert window.receiver.is_active and not window.receiver.latest_snapshot.tracks
    assert not window.pause_experiment_action.isEnabled() and not window.console_processing.isEnabled()
    with RecordingReader(window.receiver.last_recording_path) as reader:
        marker = reader.executions()[0]
        assert marker["configuration"]["temporal_mode"] == policy
        assert marker["configuration"]["fusion_period"] == 1.
        tail = [item for item in (reader.snapshot(index) for index in range(reader.snapshot_count))
                if item.time > marker["session_end"]]
        assert tail and all(not item.truth and item.metrics.gospa is None for item in tail)
        events = reader.events()
        pause = [event for event in events if event.get("phase") == "post_run"]
        assert [(event["kind"], event["time"]) for event in pause] == [
            ("simulation_paused", post_run_at), ("simulation_resumed", post_run_at),
        ]
        assert [event["track_number"] for event in events if event.get("kind") == "track_expired"] == [track.number]
    window.stop_reception()
    assert window.console_processing.isEnabled()


def test_normal_console_keeps_capture_open_when_manual_tail_resumes(window, qtbot):
    configuration = ScenarioConfig(duration=20., truth_step=.25, sensors=[SensorConfig(period=.5)])
    configuration.tracking.confirmation_hits = 1
    configuration.tracking.timeout = 2.
    set_scenario(window, configuration)
    window.test_mode.setChecked(False)
    window.activate_reception()
    path = window.receiver.recording_path
    window.start_simulator()
    qtbot.waitUntil(lambda: window.receiver.latest_snapshot is not None
                   and bool(window.receiver.latest_snapshot.tracks), timeout=6000)
    window.stop_simulator()
    assert window.receiver.statistics()["post_run_active"] and window.receiver.recording_path == path
    window.pause_experiment_action.trigger()
    frozen = window.receiver.current_time, window.receiver.latest_snapshot
    qtbot.wait(350)
    assert window.receiver.statistics()["paused"]
    assert (window.receiver.current_time, window.receiver.latest_snapshot) == frozen
    window.pause_experiment_action.trigger()
    qtbot.waitUntil(lambda: not window.receiver.statistics()["post_run_active"], timeout=7000)
    assert window.receiver.is_active and window.receiver.recording_path == path
    assert window.receiver.statistics()["effective_clock_mode"] == "realtime"
    assert not window.receiver.latest_snapshot.tracks


@pytest.mark.parametrize("policy", ["available", "reference"])
def test_experiment_rate_follows_test_clock_into_maintenance(window, qtbot, monkeypatch, policy):
    import coastal_fusion.reception as reception

    # Step the producer to either side of the final event without wall-clock races.
    start = SimulatorService.start
    monkeypatch.setattr(SimulatorService, "start", lambda producer: start(producer, background=False))
    configuration = ScenarioConfig(name="Rate at handover", duration=8., sensors=[SensorConfig(period=2.)])
    configuration.tracking.confirmation_hits = 1
    window.test_mode.setChecked(True)
    window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    set_scenario(window, configuration)
    window.activate_reception()
    window.start_simulator()
    window.simulator.step_to(7.9)
    for rate in (2, 5, 10, 1):
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(rate))
        assert window.simulator.display_snapshot()["rate"] == rate
    window.simulator.step_to(8.)
    receiver = window.receiver
    assert receiver.statistics()["post_run_active"]
    assert window.sim_rate.currentData() == receiver.statistics()["coasting_rate"] == 1
    assert window.simulator.current_time == 8.

    with receiver.lock:
        # Replace only the receiver's wall time source after the TCP handover.
        wall = [time.monotonic()]
        monkeypatch.setattr(reception, "time", SimpleNamespace(time=time.time, monotonic=lambda: wall[0]))
        logical_time = receiver._wall_clock_time()
        for rate in (2, 5, 10, 1):
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(rate))
            assert window.sim_rate.currentData() == receiver.statistics()["coasting_rate"] == rate
            assert receiver._wall_clock_time() == pytest.approx(logical_time, abs=1e-8)
            wall[0] += .2
            logical_time += .2 * rate
            assert receiver._wall_clock_time() == pytest.approx(logical_time, abs=1e-8)
    qtbot.waitUntil(lambda: receiver.current_time >= logical_time-1e-8, timeout=3000)
    window.pause_simulator()
    paused_time = receiver.current_time
    paused_frame = receiver.latest_snapshot
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
    wall[0] += 20.
    assert receiver.statistics()["paused"]
    assert receiver._wall_clock_time() == paused_time and receiver.latest_snapshot == paused_frame
    window.pause_simulator()
    assert receiver._wall_clock_time() == pytest.approx(paused_time, abs=1e-8)
    wall[0] += 3.
    qtbot.waitUntil(lambda: receiver.recording_path is None, timeout=3000)
    assert window.sim_rate.currentData() == 10 and receiver.is_active
    assert window.simulator.current_time == 8. and not receiver.latest_snapshot.tracks
    with RecordingReader(receiver.last_recording_path) as reader:
        marker, = reader.executions()
        assert [step["rate"] for step in marker["speeds"]] == [10, 2, 5, 10, 1]
        events = reader.events(limit=2000)
        assert [event["rate"] for event in events if event.get("kind") == "maintenance_rate"] == [2, 5, 10, 1, 10]
        assert sum(event.get("kind") == "track_expired" for event in events) == 1


def test_external_reception_clock_cannot_be_accelerated(window):
    window.activate_reception()
    receiver = window.receiver
    assert receiver.statistics()["effective_clock_mode"] == "realtime"
    assert not receiver.set_post_run_rate(10)
    assert receiver.statistics()["coasting_rate"] is None
    assert not window.sim_rate.isEnabled()
