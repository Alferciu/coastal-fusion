from copy import deepcopy
from dataclasses import fields, replace
import threading

import pytest

from coastal_fusion import engine
from coastal_fusion.config import ScenarioConfig, TrackingConfig
from coastal_fusion.domain import Observation
from coastal_fusion.protocol import SapientCodec, SourceRegistry
from coastal_fusion.simulation import SourceSimulator
from coastal_fusion.tracking import FusionTracker
from coastal_fusion.transport import LocalTcpNetwork


def config_for(duration=15, kinds=("radar", "ais", "eoir")):
    config = ScenarioConfig(duration=duration, fusion_period=5)
    config.sensors = [sensor for sensor in config.sensors if sensor.kind in kinds]
    config.tracking.confirmation_hits = 2
    for sensor in config.sensors:
        sensor.period, sensor.offset = 5, 0
        sensor.range_std_m, sensor.position_std_m = 0.1, 0.1
        sensor.bearing_std_deg = 0.01
    return config


def test_real_tcp_registry_decoding_and_all_three_source_contributions(monkeypatch):
    transfers = []
    trackers = []

    class ObservedTcp(LocalTcpNetwork):
        def transfer(self, source_id, payload):
            received = super().transfer(source_id, payload)
            transfers.append((source_id, payload, received))
            return received

    class ObservedTracker(FusionTracker):
        def __init__(self, settings, contexts, epoch):
            assert isinstance(settings, TrackingConfig)
            assert not isinstance(settings, ScenarioConfig)
            super().__init__(settings, contexts, epoch)
            trackers.append(self)

        def process_group(self, observations, cycle_time):
            assert all(isinstance(observation, Observation) for observation in observations)
            assert not {field.name for field in fields(Observation)} & {"truth_id", "groundtruth_path"}
            return super().process_group(observations, cycle_time)

    monkeypatch.setattr(engine, "LocalTcpNetwork", ObservedTcp)
    monkeypatch.setattr(engine, "FusionTracker", ObservedTracker)
    config = config_for()
    result = engine.run_experiment(config)
    assert result.state == "completed"
    assert transfers and all(sent == received and isinstance(sent, bytes) for _, sent, received in transfers)
    assert {item["kind"] for item in result.control_messages} >= {
        "registration", "registration_ack", "status_report"
    }
    assert len(result.control_messages) == 9
    assert len(transfers) == len(result.reports) + 6
    assert all(report.payload_bytes and report.message_text for report in result.reports)
    assert any(report.association == "attribute_update" for report in result.reports if report.kind == "eoir")
    final = result.snapshots[-1].tracks
    assert len(final) == 1
    assert set(final[0].source_ids) == {sensor.source_id for sensor in config.sensors}
    assert trackers[0].snapshot(15) == final


def test_simultaneous_sources_count_one_distinct_hit_per_origin():
    result = engine.run_experiment(config_for(duration=5, kinds=("radar", "ais")))
    first, second = result.snapshots
    assert len(first.tracks) == 1
    assert first.tracks[0].distinct_hits == 1
    assert not first.tracks[0].confirmed
    assert second.tracks[0].distinct_hits == 2
    assert second.tracks[0].confirmed


def test_empty_cycles_publish_frames_without_final_extra_flush():
    config = config_for(duration=12, kinds=("radar",))
    config.vessels = []
    result = engine.run_experiment(config)
    assert [snapshot.time for snapshot in result.snapshots] == [0, 5, 10]
    assert all(snapshot.tracks == snapshot.truth == () for snapshot in result.snapshots)
    assert all(snapshot.metrics.gospa == 0 for snapshot in result.snapshots)
    assert all(snapshot.last_processed_at is None for snapshot in result.snapshots)


def test_receive_at_cycle_is_eligible_and_times_remain_separate():
    config = config_for(duration=10, kinds=("ais",))
    sensor = config.sensors[0]
    sensor.period, sensor.offset, sensor.send_delay, sensor.delay = 100, 1, 2, 2
    result = engine.run_experiment(config)
    report = result.reports[0]
    assert (report.observed_at, report.sent_at, report.received_at, report.incorporated_at) == (1, 3, 5, 5)
    assert report.requested_delay == report.effective_delay == 2
    assert report.decision_at == report.incorporated_at
    assert report.report_id == SapientCodec(config).report_id(sensor.source_id, 1, 1)
    snapshot = result.snapshots[1]
    assert snapshot.last_processed_at == 1
    assert snapshot.tracks[0].internal_time == 1
    assert snapshot.tracks[0].time == 5
    assert snapshot.tracks[0].position_aoi == 4


@pytest.mark.parametrize(("wait", "effective_wait"), [(None, .52), (.25, .25)])
def test_available_engine_waits_from_complete_receipt(wait, effective_wait):
    config = config_for(duration=6, kinds=("radar",))
    config.temporal_mode = "available"
    config.data_group_wait = wait
    sensor = config.sensors[0]
    sensor.period, sensor.offset, sensor.send_delay, sensor.delay = 100, 1, 2, .5
    result = engine.run_experiment(config)
    report, = result.reports
    assert (report.observed_at, report.sent_at, report.received_at) == (1, 3, 3.5)
    assert report.incorporated_at == pytest.approx(3.5 + effective_wait)
    assert result.configuration["data_group_wait"] == effective_wait
    closed, = [event for event in result.control_messages if event["kind"] == "source_group_closed"]
    assert closed["closure"] == "bounded_wait" and closed["received_count"] == 1
    assert not result.snapshots[0].tracks and len(result.snapshots[1].tracks) == 1


def test_immediate_engine_incorporates_between_one_second_publications():
    config = config_for(duration=4, kinds=("radar",))
    config.temporal_mode = "immediate"
    sensor = config.sensors[0]
    sensor.period, sensor.offset, sensor.send_delay, sensor.delay = 100, .25, 0, .35
    result = engine.run_experiment(config)
    report, = result.reports
    assert report.observed_at == .25
    assert report.received_at == report.incorporated_at == report.decision_at == .6
    assert [frame.time for frame in result.snapshots] == [0, 1, 2, 3, 4]
    assert not result.snapshots[0].tracks
    track, = result.snapshots[1].tracks
    assert track.last_kinematic_at == .25 and track.position_aoi == .75
    assert not any(event["kind"] == "source_group_closed" for event in result.control_messages)


def test_origin_newer_than_boundary_can_precede_last_published_time():
    config = config_for(duration=10, kinds=("radar", "ais"))
    radar, ais = config.sensors
    radar.period, radar.offset = 100, 0
    ais.period, ais.offset, ais.delay = 100, 3, 4
    result = engine.run_experiment(config)
    report = next(report for report in result.reports if report.kind == "ais")
    assert result.snapshots[1].time == 5
    assert result.snapshots[1].last_processed_at == 0
    assert report.observed_at == 3 < result.snapshots[1].time
    assert report.received_at == 7
    assert report.incorporated_at == 10
    assert report.status == "incorporated"


def test_unassociated_eoir_advances_boundary_and_old_reports_cannot_initiate():
    config = config_for(duration=10, kinds=("radar", "eoir"))
    radar, eoir = config.sensors
    radar.period, radar.offset, radar.delay = 100, 0, 10
    eoir.period, eoir.offset = 100, 5
    result = engine.run_experiment(config)
    optical = next(report for report in result.reports if report.kind == "eoir")
    delayed = next(report for report in result.reports if report.kind == "radar")
    assert optical.association == "unassociated"
    assert result.snapshots[1].last_processed_at == 5
    assert delayed.status == "rejected_out_of_sequence"
    assert delayed.track_number is None
    assert result.snapshots[-1].tracks == ()


def test_unassociated_eoir_advances_existing_internal_prediction_without_a_hit():
    config = config_for(duration=5, kinds=("radar", "eoir"))
    config.tracking.confirmation_hits = 3
    radar, eoir = config.sensors
    radar.period, radar.offset = 100, 0
    eoir.period, eoir.offset = 100, 2
    result = engine.run_experiment(config)
    track = result.snapshots[-1].tracks[0]
    assert result.snapshots[-1].last_processed_at == 2
    assert track.internal_time == 2
    assert track.last_kinematic_at == 0
    assert track.distinct_hits == 1
    assert track.classification is None
    assert track.position_aoi == 5


def test_old_ais_and_eoir_are_rejected_before_attribute_updates():
    config = config_for(duration=15)
    config.tracking.confirmation_hits = 1
    for sensor in config.sensors:
        if sensor.kind == "radar":
            sensor.period, sensor.offset = 5, 0
        else:
            sensor.period, sensor.offset, sensor.delay = 100, 1, 10
    result = engine.run_experiment(config)
    for report in result.reports:
        if report.kind in {"ais", "eoir"}:
            assert report.status == "rejected_out_of_sequence"
            assert report.association == ""
            assert report.incorporated_at is None
            assert report.received_at == 11
            assert report.decision_at == 15
    track = result.snapshots[-1].tracks[0]
    assert track.identity is track.classification is None
    # A replay at the preceding frame must not expose the later rejection.
    assert result.snapshots[2].time == 10
    assert result.snapshots[2].metrics.rejected_count == 0
    assert result.snapshots[3].metrics.rejected_count == 2


def test_expiry_runs_after_batch_and_uses_observation_origin():
    config = config_for(duration=15, kinds=("radar",))
    sensor = config.sensors[0]
    sensor.period, sensor.offset, sensor.delay = .5, 1, 4
    result = engine.run_experiment(config)
    report = result.reports[0]
    assert report.status == "incorporated" and report.incorporated_at == 5
    assert report.track_number == "TR001"
    assert result.snapshots[1].tracks == ()
    assert any(item.get("kind") == "track_expired" and item["time"] == 5
               for item in result.control_messages)


def test_fifo_channel_increases_effective_delay_and_preserves_report_order():
    config = config_for(duration=20, kinds=("ais",))
    sensor = config.sensors[0]
    sensor.delay_windows = [{"start": 0, "end": 0, "delay": 10.1234567}]
    result = engine.run_experiment(config)
    reports = result.reports
    assert [report.observed_at for report in reports] == [0, 5, 10, 15, 20]
    receipts = [report.received_at for report in reports]
    assert receipts == sorted(receipts)
    assert all(report.effective_delay >= report.requested_delay for report in reports)
    assert reports[1].effective_delay > reports[1].requested_delay
    assert [report.status for report in reports[:3]] == ["incorporated"] * 3


def test_reports_after_last_cycle_remain_pending_and_are_not_lost():
    config = config_for(duration=12, kinds=("ais",))
    config.sensors[0].period = 4
    result = engine.run_experiment(config)
    assert [snapshot.time for snapshot in result.snapshots] == [0, 5, 10]
    last = result.reports[-1]
    assert last.observed_at == last.received_at == 12
    assert last.incorporated_at is None
    assert last.status == "pending_fusion"
    assert not last.status.startswith("dropped")


def test_future_send_and_receipt_are_pending_outside_interval_not_losses():
    for send_delay, delay in ((20, 0), (0, 20)):
        config = config_for(duration=10, kinds=("ais",))
        sensor = config.sensors[0]
        sensor.period, sensor.send_delay, sensor.delay = 100, send_delay, delay
        result = engine.run_experiment(config)
        report = result.reports[0]
        assert report.status == "pending_outside_interval"
        assert report.received_at is report.incorporated_at is None
        assert result.snapshots[-1].metrics.dropped_count == 0


@pytest.mark.parametrize("generation_loss,channel_loss,expected", [
    (1, 0, "dropped_generation"), (0, 1, "dropped_channel")
])
def test_generation_and_channel_loss_have_separate_outcomes(generation_loss, channel_loss, expected):
    config = config_for(duration=5, kinds=("radar",))
    config.sensors[0].loss_probability = generation_loss
    config.sensors[0].channel_loss_probability = channel_loss
    result = engine.run_experiment(config)
    assert all(report.status == expected for report in result.reports)
    assert all(report.received_at is None for report in result.reports)
    assert all((report.sent_at is None) == bool(generation_loss) for report in result.reports)
    assert result.snapshots[-1].metrics.dropped_count == len(result.reports)


def test_negative_noisy_range_is_recorded_and_valid_source_messages_continue():
    config = config_for(duration=10, kinds=("radar", "ais"))
    config.vessels[0].initial_state = [1, 0, 0, 0]
    radar, ais = config.sensors
    radar.period, radar.range_std_m = 1, 10
    ais.period = 2
    result = engine.run_experiment(config)
    invalid = [report for report in result.reports if report.status == "invalid_source"]
    assert result.state == "completed"
    assert invalid
    assert all(report.kind == "radar" and report.values[1] < 0 for report in invalid)
    assert all(report.decision_at == report.scheduled_send_at for report in invalid)
    assert all(report.sent_at is None for report in invalid)
    assert all(report.received_at is report.incorporated_at is None for report in invalid)
    assert all(report.payload_bytes == 0 and "Source message validation failed" in report.reason
               for report in invalid)
    assert all(report.status == "incorporated" for report in result.reports if report.kind == "ais")
    assert any(report.status == "incorporated" for report in result.reports if report.kind == "radar")
    assert result.snapshots[-1].metrics.rejected_count == len(invalid)


def test_receiver_invalid_decision_is_recorded_at_reception(monkeypatch):
    class RejectDetections(SourceRegistry):
        def handle(self, message, sent_at, received_at):
            observation = super().handle(message, sent_at, received_at)
            if observation is not None:
                raise ValueError("Injected receiver validation failure")
            return observation

    monkeypatch.setattr(engine, "SourceRegistry", RejectDetections)
    config = config_for(duration=5, kinds=("ais",))
    config.sensors[0].period, config.sensors[0].delay = 100, 2
    result = engine.run_experiment(config)
    report = result.reports[0]
    assert report.status == "invalid"
    assert report.received_at == report.decision_at == 2
    assert report.incorporated_at is None
    assert result.snapshots[-1].metrics.rejected_count == 1


def test_invalid_source_frame_does_not_reserve_a_future_fifo_receipt(monkeypatch):
    class InvalidFirstRange(SourceSimulator):
        def generate(self, sensor, origin):
            reports = super().generate(sensor, origin)
            if origin == 0:
                return [replace(report, observation=replace(
                    report.observation, values=(report.observation.values[0], -1.0)
                )) for report in reports]
            return reports

    monkeypatch.setattr(engine, "SourceSimulator", InvalidFirstRange)
    config = config_for(duration=5, kinds=("radar",))
    config.sensors[0].delay_windows = [{"start": 0, "end": 0, "delay": 20}]
    first, second = engine.run_experiment(config).reports
    assert first.status == "invalid_source"
    assert second.received_at == second.incorporated_at == 5
    assert second.effective_delay == 0


def test_seed_reproducibility_includes_semantic_fingerprint():
    first = engine.run_experiment(config_for(duration=10))
    second = engine.run_experiment(config_for(duration=10))
    assert first.run_id != second.run_id
    assert first.semantic_fingerprint() == second.semantic_fingerprint()


def test_loss_configuration_does_not_change_generated_measurement_noise():
    config = config_for(duration=10, kinds=("radar",))
    baseline = engine.run_experiment(config)
    config.sensors[0].loss_probability = 1
    dropped = engine.run_experiment(config)
    assert [(report.report_id, report.observed_at, report.values) for report in baseline.reports] == [
        (report.report_id, report.observed_at, report.values) for report in dropped.reports
    ]


def test_cancellation_and_failure_expose_explicit_run_states(monkeypatch):
    cancellation = threading.Event()
    cancellation.set()
    result = engine.run_experiment(config_for(), cancel_event=cancellation)
    assert result.state == "cancelled" and result.snapshots == []
    cancellation.clear()

    def progress(value):
        if value > 0:
            cancellation.set()

    result = engine.run_experiment(config_for(duration=20), progress, cancellation)
    assert result.state == "cancelled"
    assert [snapshot.time for snapshot in result.snapshots] == [0, 5]

    class BrokenTcp(LocalTcpNetwork):
        def transfer(self, source_id, payload):
            super().transfer(source_id, payload)
            raise RuntimeError("Injected transfer failure")

    monkeypatch.setattr(engine, "LocalTcpNetwork", BrokenTcp)
    with pytest.raises(engine.SimulationExecutionError) as caught:
        engine.run_experiment(config_for())
    assert caught.value.partial_result.state == "failed"
    assert caught.value.partial_result.control_messages[-1]["kind"] == "execution_error"


def test_preparation_and_progress_failures_preserve_failed_partial_results(monkeypatch):
    original_world = engine.ReferenceWorld

    def broken_world(*args, **kwargs):
        raise RuntimeError("Injected reference preparation failure")

    monkeypatch.setattr(engine, "ReferenceWorld", broken_world)
    with pytest.raises(engine.SimulationExecutionError) as caught:
        engine.run_experiment(config_for())
    assert caught.value.partial_result.state == "failed"
    assert caught.value.partial_result.snapshots == []
    monkeypatch.setattr(engine, "ReferenceWorld", original_world)

    def broken_progress(value):
        raise RuntimeError("Injected progress failure")

    with pytest.raises(engine.SimulationExecutionError) as caught:
        engine.run_experiment(config_for(), progress=broken_progress)
    assert caught.value.partial_result.state == "failed"
    assert "progress failure" in str(caught.value)


def test_final_progress_failure_preserves_all_completed_frames():
    def broken_final_progress(value):
        if value == 1:
            raise RuntimeError("Injected final progress failure")

    with pytest.raises(engine.SimulationExecutionError) as caught:
        engine.run_experiment(config_for(duration=12), progress=broken_final_progress)
    assert caught.value.partial_result.state == "failed"
    assert [snapshot.time for snapshot in caught.value.partial_result.snapshots] == [0, 5, 10]
