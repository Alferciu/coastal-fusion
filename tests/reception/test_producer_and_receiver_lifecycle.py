"""Stopping a producer is distinct from stopping independent TCP reception."""
from tests.paths import PROJECT_ROOT
import time

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService


@pytest.mark.parametrize('test_mode, rate', [(False, 1), (True, 10)])
def test_stop_only_simulator_preserves_scientific_lifecycle_and_recording(tmp_path, test_mode, rate):
    config = ScenarioConfig(duration=3., fusion_period=.1)
    config.tracking.confirmation_hits = 2
    config.tracking.timeout = .6
    config.sensors = [SensorConfig(kind='ais', period=.1, max_range_m=10000.)]
    config.vessels[0].ais_class = 'fixed'
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=test_mode)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=rate)
    try:
        simulator.start(background=False)
        simulator.step_to(.3)
        before = receiver.latest_snapshot
        assert len(before.tracks) == 1 and before.tracks[0].confirmed
        number = before.tracks[0].number
        last_origin = before.tracks[0].last_kinematic_at
        simulator.stop()
        assert receiver.is_active
        if not test_mode:
            assert receiver.statistics()['effective_clock_mode'] == 'coasting'
            assert any(track.number == number for track in receiver.latest_snapshot.tracks)
            deadline = time.monotonic()+3.
            while receiver.latest_snapshot.tracks and time.monotonic() < deadline:
                time.sleep(.02)
            assert not receiver.latest_snapshot.tracks
        else:
            assert receiver.statistics()['effective_clock_mode'] == 'waiting'
            assert not receiver.latest_snapshot.tracks
            assert receiver.current_time >= last_origin+config.tracking.timeout
        path = receiver.recording_path or receiver.last_recording_path
        with RecordingReader(path) as reader:
            frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
            historical = [track for frame in frames for track in frame.tracks if track.number == number]
            assert any(track.confirmed and track.predicted for track in historical)
            confirmed_at = min(track.time for track in historical if track.confirmed)
            assert all(track.confirmed for track in historical if track.time >= confirmed_at)
            events = reader.events(10000)
            expired = [event for event in events if event.get('kind') == 'track_expired'
                       and event.get('track_number') == number]
            assert expired and expired[0]['time'] > last_origin
            assert any(frame.time >= expired[0]['time'] and not frame.tracks for frame in frames)
            assert reader.report_total() > 0
            if test_mode:
                assert any(event.get('kind') == 'prediction_tail' for event in events)
    finally:
        simulator.stop()
        receiver.stop()


def test_fast_example_uses_actual_simulator_service_and_one_continuous_track(tmp_path):
    root = PROJECT_ROOT
    config = ScenarioConfig.load(root/'scenarios/Examples/fast_target_demonstration.json')
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=10)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
            tracks = [track for frame in frames for track in frame.tracks]
            assert {track.number for track in tracks} == {'TR001'}
            confirmed = [track for track in tracks if track.confirmed]
            assert confirmed and min(track.time for track in confirmed) <= 10.+1e-6
            last = confirmed[-1]
            assert set(last.source_ids) == {sensor.source_id for sensor in config.sensors}
            assert last.classification is not None
            assert any(frame.metrics.gospa is not None for frame in frames)
    finally:
        simulator.stop()
        receiver.stop()
