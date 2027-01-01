"""Interactive source controls use current TCP services and replay exactly."""

from copy import deepcopy
from dataclasses import asdict, replace
import math
from uuid import NAMESPACE_URL, uuid5

import pytest

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.engine import ExperimentSession, run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation import ControlledWorld
from coastal_fusion.simulator import SimulatorService


def live_config(duration=30):
    config = ScenarioConfig(duration=duration, truth_step=1, interactive=True)
    config.tracking.confirmation_hits = 2
    for sensor in config.sensors:
        sensor.period, sensor.offset = 2, 0
    return config


@pytest.fixture
def local_simulator(tmp_path):
    """Own real current services; expose their APIs directly, without an adapter."""
    resources = []

    def start(config, history_limit=2000):
        receiver = ReceptionService(config, recording_path=tmp_path/f"capture-{len(resources)}",
                                    history_limit=history_limit, test_mode=True)
        receiver.activate(port=0)
        simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                     rate=0, history_limit=history_limit)
        resources.append((simulator, receiver))
        simulator.start(background=False)
        assert simulator.error == ""
        return simulator, receiver

    yield start
    for simulator, receiver in reversed(resources):
        simulator.stop()
        receiver.stop()


def normalized_frames(frames, until):
    """Only execution metadata differs; all scientific values remain exact."""
    return [replace(frame, execution_id=None, local_time=None,
                    truth=tuple(replace(point, execution_id=None) for point in frame.truth))
            for frame in frames if frame.time <= until+1e-9]


def recording_matches_batch(receiver):
    """Compare current SQLite capture to a deterministic replay of its controls."""
    with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
        metadata = reader.metadata
        config = ScenarioConfig.from_dict(metadata["simulation_configuration"])
        until = metadata["simulation_stopped_at"]
        if until < config.duration:
            config.recorded_until = until
        frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
        reports = reader.reports(limit=100000)
    expected = run_experiment(config)
    assert normalized_frames(frames, until) == expected.snapshots
    fields = ("report_id", "source_id", "kind", "observed_at", "sent_at", "received_at",
              "values", "identity", "classification", "payload_bytes", "message_text")
    values = lambda rows: sorted(tuple(getattr(row, field) for field in fields) for row in rows)
    assert values(reports) == values([row for row in expected.reports if row.received_at is not None])
    # The current receiver keeps its coast after the producer ends. Compare
    # decisions at the replay horizon, rather than erasing that later history.
    fields += ("incorporated_at", "decision_at", "status", "association", "reason", "track_number")
    decided = lambda rows: [row for row in rows if row.decision_at is not None and row.decision_at <= until]
    assert values(decided(reports)) == values(decided(expected.reports))
    assert receiver.latest_snapshot.truth == ()
    assert receiver.latest_snapshot.metrics.gospa is None
    return config, frames, reports, expected


def test_incremental_session_has_no_future_inputs_and_matches_batch():
    config = live_config(20)
    session = ExperimentSession(config)
    try:
        assert session.result.snapshots == session.result.reports == []
        initial = session.advance_to(0)
        assert [frame.time for frame in initial.snapshots] == [0]
        assert all(report.observed_at == 0 for report in initial.reports)
        session.advance_to(7.5)
        assert [frame.time for frame in initial.snapshots] == [0, 5]
        session.advance_to(20)
        result = session.close()
    finally:
        session.close()
    assert result.semantic_fingerprint() == run_experiment(config).semantic_fingerprint()


def test_live_clock_continues_until_duration_even_without_more_scheduled_events(local_simulator):
    config = live_config(10)
    config.fusion_period = 100
    for sensor in config.sensors:
        sensor.period = 100
    simulator, _ = local_simulator(config)
    simulator.step_to(0)
    assert simulator.state == "running"
    simulator.step_to(7)
    assert simulator.state == "running"
    assert simulator.display_snapshot()["truth"][0].time == 7
    simulator.step_to(10)
    assert simulator.state == "completed"


def test_live_controls_replay_identical_tcp_observations_tracks_and_metrics(local_simulator):
    simulator, receiver = local_simulator(live_config(30))
    simulator.step_to(0)
    for moment in (.25, 1, 3, 5):
        simulator.step_to(moment)
        simulator.display_snapshot()
    target = simulator.command("vessel-1", "target", east=1200, north=1500, speed=8)
    assert target["issued_at"] == 5 and target["time"] == 5.000001
    simulator.step_to(13.25)
    simulator.command("vessel-1", "course", heading_deg=270, speed=3)
    simulator.step_to(20)
    simulator.command("vessel-1", "stop")
    simulator.step_to(30)
    config, _, reports, _ = recording_matches_batch(receiver)
    assert list(simulator.commands) == config.control_events
    assert {report.kind for report in reports} == {"radar", "ais", "eoir"}
    assert all(report.payload_bytes > 0 for report in reports)
    assert any(report.association == "attribute_update" for report in reports)


def test_chunk_size_and_cursor_queries_do_not_change_controlled_experiment(local_simulator):
    config = live_config(20)
    config.control_events = [{"time": 3.000001, "issued_at": 3, "vessel_id": "vessel-1",
                              "action": "target", "east": -1000, "north": 1000, "speed": 7}]
    simulator, receiver = local_simulator(config)
    for index in range(81):
        simulator.step_to(index/4)
        simulator.display_snapshot()
    recording_matches_batch(receiver)


def test_mouse_target_moves_bounded_reality_without_teleporting_tracker(local_simulator):
    config = live_config(10)
    config.vessels[0].initial_state = [1000, 0, 500, 0]
    config.live_limits = {"max_speed": 6, "max_acceleration": 1, "max_turn_rate_deg": 20}
    simulator, receiver = local_simulator(config)
    simulator.step_to(0)
    first = receiver.latest_snapshot
    event = simulator.command("vessel-1", "target", east=1e9, north=1e9, speed=10000)
    assert event["limited"] and event["speed"] == 6
    simulator.step_to(5)
    truth = simulator.display_snapshot()["truth"][0]
    assert math.hypot(truth.state[1], truth.state[3]) <= 6
    assert math.hypot(truth.state[0]-1000, truth.state[2]-500) < 30
    assert first.time == 0 and first.tracks[0].time == 0
    assert all(report.values[0] < 1e8 for report in receiver.view_result().reports)


def test_hidden_vessel_remains_reference_but_has_no_new_detections(local_simulator):
    config = live_config(20)
    config.tracking.timeout = 5
    simulator, receiver = local_simulator(config)
    simulator.step_to(5)
    simulator.command("vessel-1", "visibility", visible=False)
    simulator.step_to(20)
    _, frames, reports, _ = recording_matches_batch(receiver)
    final = next(frame for frame in frames if frame.time == 20)
    assert len(final.truth) == 1 and final.tracks == ()
    assert all(report.observed_at <= 5 for report in reports)


def test_create_simulated_vessel_during_live_and_replay_it(local_simulator):
    config = live_config(20)
    config.vessels = []
    simulator, receiver = local_simulator(config)
    simulator.step_to(0)
    assert simulator.display_snapshot()["truth"] == ()
    simulator.step_to(3)
    vessel = VesselConfig(truth_id="new-vessel", initial_state=[700, 1, 300, 0], identity="224000009")
    simulator.command("new-vessel", "create", vessel=asdict(vessel))
    simulator.step_to(20)
    _, frames, _, _ = recording_matches_batch(receiver)
    final = next(frame for frame in frames if frame.time == 20)
    assert len(final.truth) == len(final.tracks) == 1


def test_stopped_live_session_replays_without_flushing_delayed_receipts(local_simulator):
    config = live_config(30)
    config.sensors[0].delay = 10
    simulator, receiver = local_simulator(config)
    simulator.step_to(7.5)
    simulator.stop()
    replay, frames, reports, _ = recording_matches_batch(receiver)
    assert replay.duration == 30 and replay.recorded_until == 7.5
    assert [frame.time for frame in frames if frame.time <= 7.5] == [0, 5]
    assert all(report.received_at <= 7.5 for report in reports)
    assert not [report for report in reports if report.kind == "radar"]


def test_early_stop_before_first_fusion_cycle_still_replays(local_simulator):
    config = live_config(20)
    config.fusion_start = 5
    simulator, receiver = local_simulator(config)
    simulator.step_to(2.5)
    simulator.stop()
    replay, frames, reports, _ = recording_matches_batch(receiver)
    assert not [frame for frame in frames if frame.time <= 2.5]
    assert reports and replay.duration == 20 and replay.recorded_until == 2.5


def test_close_at_zero_has_a_reproducible_initial_event_boundary(local_simulator):
    simulator, receiver = local_simulator(live_config(20))
    simulator.stop()
    replay, frames, _, _ = recording_matches_batch(receiver)
    assert replay.recorded_until == 0
    assert [frame.time for frame in frames if frame.time == 0] == [0]


def test_snapshot_copy_is_independent_and_backwards_clock_is_rejected(local_simulator):
    simulator, receiver = local_simulator(live_config())
    simulator.step_to(2)
    detached = receiver.view_result()
    simulator.step_to(5)
    assert len(detached.snapshots) == 1
    assert detached.snapshots[0].time == 0
    with pytest.raises(ValueError, match="backwards"):
        simulator.step_to(1)


def test_multiple_ais_receivers_do_not_double_count_identical_broadcasts():
    config = live_config(10)
    ais = next(sensor for sensor in config.sensors if sensor.kind == "ais")
    other = deepcopy(ais)
    other.name = "Second AIS receiver"
    other.node_id = str(uuid5(NAMESPACE_URL, "coastal-fusion/test/second-ais"))
    other.east = 100
    config.sensors.append(other)
    result = run_experiment(config)
    ais_reports = [report for report in result.reports if report.kind == "ais"]
    assert len({report.source_id for report in ais_reports}) == 2
    duplicates = [report for report in ais_reports if report.status == "duplicate"]
    assert len(duplicates) == len(ais_reports)//2
    assert all(report.incorporated_at is None and report.decision_at is not None for report in duplicates)
    assert all(report.track_number and "Identical AIS broadcast" in report.reason for report in duplicates)
    assert len(result.snapshots[-1].tracks) == 1


def test_multiple_same_kind_radars_keep_independent_messages_and_associations():
    config = live_config(10)
    radar = deepcopy(config.sensors[0])
    radar.name, radar.east = "Second radar", 300
    radar.node_id = str(uuid5(NAMESPACE_URL, "coastal-fusion/test/second-radar"))
    config.sensors.append(radar)
    result = run_experiment(config)
    reports = [report for report in result.reports if report.kind == "radar"]
    assert len({report.source_id for report in reports}) == 2
    assert len({report.report_id for report in reports}) == len(reports)
    assert all(report.status == "incorporated" for report in reports)
    assert len(result.snapshots[-1].tracks) == 1
