"""Natural GUI completion retains individual expiries and the original logical tail."""
from dataclasses import replace

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService
from tests.desktop.test_product_workflow import set_scenario, window


def _scene():
    configuration = ScenarioConfig(
        name="Staggered post-run maintenance", duration=1.5, fusion_period=1., truth_step=.25,
        temporal_mode="available", interactive=True,
        sensors=[SensorConfig(period=.5, bearing_std_deg=.01, range_std_m=.1)],
        vessels=[VesselConfig(), VesselConfig(truth_id="vessel-2", identity="224000002",
                                             initial_state=[3000., 2., 1500., 1.])],
        control_events=[dict(time=1., vessel_id="vessel-2", action="visibility", visible=False)],
    )
    configuration.tracking.confirmation_hits = 1
    configuration.tracking.timeout = 3.
    return configuration


def _tail(path):
    with RecordingReader(path) as reader:
        assert reader.metadata["state"] == "completed"
        snapshots = [reader.snapshot(i) for i in range(reader.snapshot_count)]
        post_run = [replace(frame, execution_id=None) for frame in snapshots if frame.time > 1.5]
        expired = [(event["track_number"], event["time"]) for event in reader.events()
                   if event.get("kind") == "track_expired"]
        return post_run, expired


def test_automatic_end_leaves_two_live_tracks_then_drops_them_separately(window, qtbot, tmp_path):
    set_scenario(window, _scene())
    window.console_processing.setCurrentIndex(window.console_processing.findData('available'))
    window.test_mode.setChecked(True)
    window.sim_rate.setCurrentIndex(window.sim_rate.findData(1))
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda: window.receiver.statistics()["effective_clock_mode"] == "coasting", timeout=6000)
    window.refresh()
    recording = window.receiver.recording_path
    assert recording is not None and window.receiver.is_active
    assert window.simulator.current_time == 1.5
    assert {track.number for track in window.console_map.snapshot.tracks} == {"TR001", "TR002"}
    qtbot.waitUntil(lambda: len(window.receiver.latest_snapshot.tracks) == 1, timeout=4000)
    window.refresh()
    assert {track.number for track in window.console_map.snapshot.tracks} == {"TR001"}
    assert "TR002" in window.console_map._visual_drops
    qtbot.waitUntil(lambda: window.receiver.recording_path is None, timeout=4000)
    window.refresh()
    assert window.receiver.is_active and not window.console_map.snapshot.tracks
    paced, expirations = _tail(recording)
    assert expirations == [("TR002", 4.), ("TR001", 5.)]
    assert all(not frame.truth and frame.metrics.gospa is None for frame in paced)

    receiver = ReceptionService(recording_path=tmp_path/"batch", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(_scene(), receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(1.5)
        assert receiver.recording_path is None
        assert _tail(receiver.last_recording_path) == (paced, expirations)
    finally:
        simulator.stop()
        receiver.stop()
