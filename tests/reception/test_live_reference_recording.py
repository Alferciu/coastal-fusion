"""A live reference is sampled separately from the received SAPIENT input."""

import pytest

from coastal_fusion.causal_replay import compare_capture
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService


@pytest.mark.parametrize("policy", ["available", "reference"])
def test_record_reference_during_silence_without_changing_causal_replay(tmp_path, policy):
    scenario = ScenarioConfig(duration=3, fusion_period=1, sensors=[SensorConfig(period=10)])
    receiver = ReceptionService(scenario, recording_path=tmp_path, test_mode=True, causal_input=True,
                                desktop_temporal_mode=policy, data_group_wait=.25)
    receiver.activate(port=0)
    simulator = SimulatorService(scenario, receiver.endpoint, receiver.control_endpoint,
                                 causal_input=True, live_reference_target=receiver.live_reference_recording)
    try:
        simulator.start(background=False)
        simulator.step_to(3)
        capture = receiver.last_recording_path
        expected = [simulator.truth_at(stamp) for stamp in range(4)]
    finally:
        simulator.stop()
        receiver.stop()

    with RecordingReader(capture) as reader:
        assert reader.has_recorded_reference
        assert [row["time"] for row in reader.iter_publications()][:4] == [0, 1, 2, 3]
        assert all(not row["truth"] for row in reader.iter_publications())
        assert reader.connection.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0] == 0
        assert [row[0] for row in reader.connection.execute("SELECT time FROM live_reference ORDER BY time")] == [0, 1, 2, 3]
        for index, truth in enumerate(expected):
            frame = reader.snapshot(index)
            assert [(point.time, point.state) for point in frame.truth] == [(point.time, point.state) for point in truth]
        assert reader.snapshot(1, include_live_reference=False).truth == ()
    assert compare_capture(capture, scratch_directory=tmp_path)["identical"]
