"""Administrative pause is not a simulated source outage, in either mode."""

import time

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService


@pytest.mark.parametrize("test_mode", [False, True])
def test_administrative_pause_preserves_clock_origins_and_publications(tmp_path, test_mode):
    config = ScenarioConfig(duration=2, fusion_period=.1)
    config.sensors = [SensorConfig(kind="ais", name="AIS", period=.1)]
    config.tracking.confirmation_hits = 1
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=test_mode)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=1)
    try:
        simulator.start(background=False)
        simulator.step_to(.35)
        assert receiver.latest_snapshot is not None, simulator.connection_error or simulator.error
        simulator.pause()
        frozen = receiver.current_time
        offset = simulator.session_offset
        with RecordingReader(receiver.recording_path) as reader:
            count = reader.snapshot_count
            frame = reader.snapshot(count-1)
            time.sleep(.22)
            assert simulator.current_time == .35
            assert receiver.current_time == frozen
            assert reader.snapshot_count == count
            assert reader.snapshot(count-1) == frame
            assert receiver.statistics()["paused"]
            simulator.resume()
            simulator.step_to(.6)
            assert simulator.session_offset == offset
            assert receiver.current_time == pytest.approx(.6+offset, abs=1e-6)
            assert all(reader.snapshot(index).time <= .6+offset+1e-6
                       for index in range(reader.snapshot_count))
    finally:
        simulator.stop()
        receiver.stop()
