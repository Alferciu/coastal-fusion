"""A deferred first publication must not defer available input processing."""
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient
from tests.reception.test_reception_service import Source


def configuration():
    config = ScenarioConfig(duration=5, fusion_period=1, fusion_start=3,
                            temporal_mode="available", data_group_wait=.25)
    config.sensors = config.sensors[:1]
    config.sensors[0].offset = 0
    config.sensors[0].delay = .5
    config.tracking.confirmation_hits = 1
    return config


def test_available_receives_before_the_first_publication_over_tcp(tmp_path):
    config = configuration()
    receiver = ReceptionService(recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    source = None
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            source = Source(receiver, config, config.sensors[0])
            control.commit_step(0, {source.sensor.source_id: 2})
            observation = source.observation(0)
            control.begin_step(.5)
            source.send(source.codec.detection(observation))
            control.commit_step(.5, {source.sensor.source_id: 1})
            control.begin_step(.75)
            control.commit_step(.75)
            assert receiver.latest_snapshot is None
            with RecordingReader(receiver.recording_path) as reader:
                report = reader.report(observation.report_id)
                assert report.status == "incorporated" and report.incorporated_at == .75
                assert reader.snapshot_count == 0
            control.begin_step(3)
            control.commit_step(3)
            assert receiver.latest_snapshot.time == 3
            assert receiver.latest_snapshot.tracks[0].last_kinematic_at == 0
            assert receiver.latest_snapshot.tracks[0].position_aoi == 3
    finally:
        if source is not None:
            source.close()
        receiver.stop()


def test_available_batch_runner_keeps_deferred_publication_separate():
    result = run_experiment(configuration())
    assert [frame.time for frame in result.snapshots] == [3, 4, 5]
    first = next(report for report in result.reports if report.status == "incorporated")
    assert first.observed_at == 0 and first.incorporated_at == pytest.approx(.75)
    assert result.snapshots[0].tracks[0].position_aoi == 3
