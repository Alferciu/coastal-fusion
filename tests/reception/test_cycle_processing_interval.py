"""The publication grid never decides when a configured batch is incorporated."""
from dataclasses import replace
from uuid import uuid4

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig, validate_cycle_interval
from coastal_fusion.engine import run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient, public_configuration
from coastal_fusion.simulator import SimulatorService


def scenario(**settings):
    config = ScenarioConfig(duration=7., fusion_period=1., truth_step=.25,
                            sensors=[SensorConfig(period=2., delay=.25)], **settings)
    config.tracking.confirmation_hits = 1
    return config


@pytest.mark.parametrize("value", [True, "5", float("nan"), float("inf"), 0., .09, 60.1, 1.2345678])
def test_invalid_cycle_settings_are_rejected(value):
    with pytest.raises(ValueError, match="Cycle interval"):
        validate_cycle_interval(value)
    with pytest.raises(ValueError, match="Cycle interval"):
        scenario(cycle_interval=value).validate()


def test_interval_is_runtime_metadata_and_absent_from_scenario_json(tmp_path):
    config = scenario(cycle_interval=2.5)
    assert config.processing_cycle_interval == 2.5
    assert public_configuration(config)["cycle_interval"] == 2.5
    assert ScenarioConfig.from_dict(config.to_dict()).processing_cycle_interval == 2.5
    config.save_scenario(tmp_path/"portable.json")
    assert ScenarioConfig.load_scenario(tmp_path/"portable.json").cycle_interval is None
    assert "cycle_interval" not in config.to_scenario_dict()
    assert scenario().processing_cycle_interval == 1.
    assert replace(config, temporal_mode="available").processing_cycle_interval is None


@pytest.mark.parametrize(("mode", "interval", "decisions"), [
    ("available", None, [.77, 2.77, 4.77, 6.77]),
    ("reference", 5., [5., 5., 5., 10.]),
    ("reference", 2.5, [2.5, 2.5, 5., 7.5]),
])
def test_real_receiver_separates_processing_and_output_even_after_end(tmp_path, mode, interval, decisions):
    config = scenario(temporal_mode=mode, cycle_interval=interval)
    receiver = ReceptionService(test_mode=True, recording_path=tmp_path, desktop_temporal_mode=mode,
                                **({"desktop_cycle_interval": interval} if interval is not None else {}))
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        assert receiver.statistics()["cycle_interval"] == interval
        simulator.step_to(1.)
        first = receiver.latest_snapshot
        assert first.time == 1.
        assert bool(first.tracks) == (mode == "available")
        if mode == "reference":
            assert receiver.statistics()["pending_observations"] == 1
        simulator.step_to(config.duration)
        assert not simulator.error and not simulator.connection_error and not receiver.statistics()["error"]
        assert receiver.recording_path is None and receiver.statistics()["pending_observations"] == 0
        with RecordingReader(receiver.last_recording_path) as reader:
            assert reader.configuration["cycle_interval"] == interval
            assert reader.executions()[0]["configuration"]["cycle_interval"] == interval
            assert reader.times(limit=8) == list(range(8))
            assert all(reader.snapshot(i).metrics.gospa is not None for i in range(8))
            reports = reader.reports(limit=8)
            assert [row.received_at for row in reports] == [.25, 2.25, 4.25, 6.25]
            assert [row.incorporated_at for row in reports] == decisions
            assert all(row.status == "incorporated" for row in reports)
            assert not reader.snapshot(reader.snapshot_count-1).tracks
    finally:
        simulator.stop()
        receiver.stop()


def test_cycle_budget_and_maintenance_include_pending_batch_beyond_normal_tail(tmp_path):
    config = scenario(cycle_interval=60.)
    config.tracking.timeout = 3.
    receiver = ReceptionService(test_mode=True, recording_path=tmp_path, desktop_temporal_mode="reference",
                                desktop_cycle_interval=60.)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        assert not simulator.error and not receiver.statistics()["error"]
        assert receiver.recording_path is None
        with RecordingReader(receiver.last_recording_path) as reader:
            assert reader.times()[-1] == 60.
            assert [row.incorporated_at for row in reader.reports(limit=8)] == [60.]*4
            assert not reader.snapshot(reader.snapshot_count-1).tracks
            assert reader.snapshot(reader.snapshot_count-1).metrics.gospa is None
    finally:
        simulator.stop()
        receiver.stop()


def test_engine_keeps_corrections_and_expiries_when_only_publication_changes():
    config = scenario(cycle_interval=2.5)
    config.sensors[0].period = .6
    config.sensors[0].blackout_windows = [[.6, config.duration]]
    one_second = run_experiment(config)
    half_second = run_experiment(replace(config, fusion_period=.5))
    assert one_second.reports[0].incorporated_at == half_second.reports[0].incorporated_at == 2.5
    assert not one_second.snapshots[2].tracks
    assert one_second.snapshots[3].tracks[0].position_aoi == 3.
    assert not one_second.snapshots[4].tracks
    for result in (one_second, half_second):
        assert [item["time"] for item in result.control_messages if item.get("kind") == "track_expired"] == [3.1]
    assert one_second.snapshots == half_second.snapshots[::2]


def test_console_settings_cannot_be_changed_after_execution_starts(tmp_path):
    receiver = ReceptionService(test_mode=True, recording_path=tmp_path, desktop_temporal_mode="reference")
    receiver.activate(port=0)
    try:
        assert receiver.desktop_cycle_interval == 5.
        receiver.set_desktop_temporal_mode("reference", cycle_interval=2.5)
        with SessionClient(receiver.control_endpoint) as client:
            execution = client.begin(scenario(), session_id=str(uuid4()))
            assert execution["cycle_interval"] == 2.5 and execution["publication_period"] == 1.
            with pytest.raises(ValueError, match="Finish the active experiment"):
                receiver.set_desktop_temporal_mode("reference", cycle_interval=3.)
            client.end(0.)
    finally:
        receiver.stop()
