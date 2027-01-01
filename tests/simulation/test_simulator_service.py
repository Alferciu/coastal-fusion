"""Independent TCP sources preserve reference inputs and recorded evaluations."""

from copy import deepcopy
from dataclasses import asdict, replace
import json
import math
import multiprocessing
import os
import time

import pytest

from coastal_fusion.ais_schedule import KNOT_MPS, nominal_interval
from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation import ControlledWorld
from coastal_fusion.simulator import SimulatorService


def configuration(duration=8):
    result = ScenarioConfig(duration=duration, fusion_period=1, truth_step=0.25, interactive=True)
    result.tracking.confirmation_hits = 2
    for source in result.sensors:
        source.period, source.offset = 1, 0
    return result


@pytest.fixture
def receiver(tmp_path):
    service = ReceptionService(recording_path=tmp_path / "recordings", history_limit=100, test_mode=True)
    service.activate(port=0)
    yield service
    service.stop()


def test_finite_simulator_uses_independent_tcp_and_exact_v3_tracks_and_metrics(receiver, tmp_path):
    config = configuration()
    expected = run_experiment(config)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                 rate=0, log_path=tmp_path / "simulator.jsonl")
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        assert simulator.state == "completed" and simulator.error == ""
        assert receiver.is_active
        assert receiver.latest_snapshot.truth == ()
        assert receiver.latest_snapshot.metrics.gospa is None
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            actual = [reader.snapshot(index) for index in range(reader.snapshot_count) if reader.snapshot(index).time <= config.duration]
            assert [frame.tracks for frame in actual] == [frame.tracks for frame in expected.snapshots]
            assert [tuple(replace(point, execution_id=None) for point in frame.truth) for frame in actual] == [frame.truth for frame in expected.snapshots]
            assert [frame.metrics.gospa for frame in actual] == [frame.metrics.gospa for frame in expected.snapshots]
            assert reader.metadata["simulation_configuration"] == config.to_dict()
            reports = reader.reports(limit=10000)
            assert sorted((row.report_id, row.source_id, row.observed_at, row.values, row.identity, row.classification) for row in reports) == sorted(
                (row.report_id, row.source_id, row.observed_at, row.values, row.identity, row.classification) for row in expected.reports)
        assert all(row["status"] == "delivered" for row in simulator.recent_reports)
        assert json.loads((tmp_path / "simulator.jsonl").read_text(encoding="utf-8").splitlines()[0])["event"] == "session"
    finally:
        simulator.stop()


def test_controlled_losses_and_delays_keep_observation_inputs_and_evaluation(receiver):
    config = configuration(12)
    config.seed = 71
    config.sensors[0].send_delay, config.sensors[0].delay = 0.1, 0.3
    config.sensors[0].channel_loss_probability = 0.2
    config.sensors[1].delay_jitter = 0.5
    config.sensors[2].loss_probability = 0.25
    expected = run_experiment(config)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            actual = [reader.snapshot(index) for index in range(reader.snapshot_count) if reader.snapshot(index).time <= config.duration]
            assert [frame.tracks for frame in actual] == [frame.tracks for frame in expected.snapshots]
            assert [frame.metrics.gospa for frame in actual] == [frame.metrics.gospa for frame in expected.snapshots]
            received = reader.reports(limit=10000)
            old_received = [row for row in expected.reports if row.received_at is not None]
            assert sorted((row.report_id, row.observed_at, row.sent_at, row.received_at, row.values) for row in received) == sorted(
                (row.report_id, row.observed_at, row.sent_at, row.received_at, row.values) for row in old_received)
    finally:
        simulator.stop()


def test_continuous_execution_exceeds_duration_with_bounded_caches_and_recording(receiver):
    config = configuration(2)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                 continuous=True, rate=0, history_limit=5)
    try:
        simulator.start(background=False)
        simulator.step_to(12)
        assert simulator.running and simulator.current_time == 12
        assert len(simulator.recent_reports) <= 5
        assert len(simulator._world._history) <= 5
        assert simulator.pending_event_count < 20
        assert len(simulator.evaluation_sink.recent) <= 5
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            assert reader.snapshot_count == 13
            assert reader.report_count > 5
            assert reader.snapshot(0).time == 0
            assert reader.snapshot(12).time == 12
        simulator.pause()
        assert simulator.paused
        simulator.resume()
        assert simulator.state == "running"
    finally:
        simulator.stop()


def test_reset_starts_new_t0_session_without_closing_receiver(receiver):
    config = configuration(3)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    simulator.start(background=False)
    simulator.step_to(3)
    first_id, first_path = simulator.session_id, receiver.last_recording_path
    simulator.reset()
    assert simulator.state == "prepared" and simulator.current_time == 0
    simulator.start(background=False)
    assert simulator.current_time == 0 and simulator.session_id != first_id
    assert receiver.recording_path != first_path and receiver.latest_snapshot.time == 0
    assert receiver.latest_snapshot.local_time == 0
    simulator.step_to(3)
    simulator.stop()
    assert receiver.is_active


@pytest.mark.parametrize("ais_class,knots,status,turning,expected", [
    ("A", 0, "at_anchor", False, 180), ("A", 4, "at_anchor", False, 10),
    ("A", 10, "under_way", False, 10), ("A", 10, "under_way", True, 10/3),
    ("A", 20, "under_way", False, 6), ("A", 20, "under_way", True, 2),
    ("A", 25, "under_way", False, 2),
    ("B_SO", 1, "under_way", False, 180), ("B_SO", 10, "under_way", False, 30),
    ("B_SO", 20, "under_way", False, 15), ("B_SO", 20, "under_way", True, 5),
    ("B_SO", 25, "under_way", False, 5),
    ("B_CS", 1, "under_way", False, 180), ("B_CS", 10, "under_way", False, 30),
    ("B_CS", 20, "under_way", False, 15),
])
def test_nominal_ais_timing_documented_cases(ais_class, knots, status, turning, expected):
    assert nominal_interval(ais_class, knots*KNOT_MPS, status, turning) == pytest.approx(expected)


def test_route_end_modes_are_opt_in_and_default_roundtrip_stays_identical():
    config = configuration(5)
    config.vessels = [VesselConfig(initial_state=[0, 1, 0, 0], waypoints=[{"east": 2, "north": 0, "speed": 1}])]
    original = config.to_dict()
    assert "route_end" not in original["vessels"][0]
    assert "profile_id" not in original["sensors"][0]
    assert ControlledWorld(config).at(5)[0].state == (2, 0, 0, 0)
    config.vessels[0].route_end = "continue"
    assert ControlledWorld(config).at(5)[0].state == (5, 1, 0, 0)
    config.vessels[0].route_end = "stop"
    assert config.to_dict() == original


def _independent_receiver(communication, recording_folder):
    service = ReceptionService(recording_path=recording_folder, test_mode=True)
    service.activate(port=0)
    communication.send((service.endpoint, service.control_endpoint, os.getpid()))
    try:
        communication.recv()
    finally:
        service.stop()
        communication.close()


def test_sender_and_receiver_run_in_separate_processes(tmp_path):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_independent_receiver, args=(child, str(tmp_path / "separate")))
    process.start()
    simulator = None
    try:
        assert parent.poll(20)
        endpoint, control, child_pid = parent.recv()
        assert child_pid != os.getpid()
        simulator = SimulatorService(configuration(2), endpoint, control, rate=0)
        simulator.start(background=False)
        simulator.step_to(2)
        assert simulator.state == "completed" and len(simulator.recent_reports) == 9
    finally:
        if simulator:
            simulator.stop()
        if process.is_alive():
            parent.send("stop")
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
        parent.close()
        child.close()
    assert process.exitcode == 0


def _until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("Timed out waiting for the independent simulator state.")
        time.sleep(0.01)


def test_background_pause_resume_stop_and_reset_keep_receiver_alive(receiver):
    simulator = SimulatorService(configuration(10), receiver.endpoint, receiver.control_endpoint, rate=10)
    try:
        simulator.start()
        _until(lambda: simulator.current_time >= 0.3)
        simulator.pause()
        paused_at = simulator.current_time
        time.sleep(0.1)
        assert simulator.paused and simulator.current_time == paused_at
        simulator.set_rate(20)
        simulator.resume()
        _until(lambda: simulator.current_time > paused_at)
        simulator.stop()
        assert simulator.state == "stopped" and receiver.is_active
        simulator.reset()
        assert simulator.state == "prepared" and simulator.current_time == 0
    finally:
        simulator.stop()


def test_availability_controls_leave_noisy_motion_unchanged():
    config = configuration(6)
    config.vessels[0].process_noise = 0.2
    reference = ControlledWorld(deepcopy(config))
    config.control_events = [{"time": 0.4, "vessel_id": "vessel-1", "action": "availability", "kind": "ais", "available": False}]
    controlled = ControlledWorld(config)
    assert controlled.at(0.5) == reference.at(0.5)
    assert not controlled.is_source_observable("vessel-1", "ais", config.sensors[1].source_id, 0.5)
    assert controlled.is_source_observable("vessel-1", "radar", config.sensors[0].source_id, 0.5)
    assert controlled.at(6) == reference.at(6)


def test_recorded_motion_and_per_vessel_availability_reproduce_v3(receiver):
    config = configuration(8)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        simulator.command("vessel-1", "course", heading_deg=220, speed=3)
        simulator.availability("vessel-1", "eoir", False)
        simulator.step_to(4)
        simulator.availability("vessel-1", "eoir", True)
        simulator.step_to(8)
        expected = run_experiment(simulator.configuration)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            actual = [reader.snapshot(index) for index in range(reader.snapshot_count) if reader.snapshot(index).time <= config.duration]
            assert [frame.tracks for frame in actual] == [frame.tracks for frame in expected.snapshots]
            assert [tuple(replace(point, execution_id=None) for point in frame.truth) for frame in actual] == [frame.truth for frame in expected.snapshots]
            assert reader.metadata["simulation_configuration"] == simulator.configuration.to_dict()
    finally:
        simulator.stop()


def test_source_can_silence_and_resume_without_changing_reality(receiver):
    config = configuration(5)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(1)
        simulator.set_source_availability("ais", False)
        simulator.step_to(3)
        assert simulator.truth_snapshot == ControlledWorld(config).at(3)
        sources = receiver.sources()
        assert all(source["connected"] for source in sources)
        simulator.set_source_availability("ais", True)
        simulator.step_to(5)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            times = [row.observed_at for row in reader.reports(limit=1000) if row.kind == "ais"]
            assert times == [0, 1, 4, 5]
            expected = run_experiment(simulator.configuration)
            assert [reader.snapshot(index).tracks for index in range(reader.snapshot_count) if reader.snapshot(index).time <= config.duration] == [frame.tracks for frame in expected.snapshots]
    finally:
        simulator.stop()


def test_nominal_ais_class_uses_vessel_schedule_instead_of_fixed_receiver_period(receiver):
    config = configuration(21)
    config.vessels[0].ais_class = "A"
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(21)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            assert [row.observed_at for row in reader.reports(limit=1000) if row.kind == "ais"] == [0, 10, 20]
    finally:
        simulator.stop()


def test_multiple_ais_receivers_share_transmitter_cadence_and_product(receiver):
    config = configuration(31)
    config.vessels[0].ais_class = "B_SO"
    config.vessels[0].initial_state[1], config.vessels[0].initial_state[3] = 20*KNOT_MPS, 0
    another = deepcopy(config.sensors[1])
    from uuid import uuid4
    another.node_id, another.name = str(uuid4()), "AIS second"
    another.period, another.offset, another.position_std_m = 7, 5, 20
    config.sensors.append(another)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(31)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            rows = [row for row in reader.reports(limit=1000) if row.kind == "ais"]
            for observed_at in (0, 15, 30):
                received = [row for row in rows if row.observed_at == observed_at]
                assert len(received) == 2
                assert received[0].values == received[1].values
                assert received[0].source_id != received[1].source_id
                assert sum(row.status == "duplicate" for row in received) == 1
    finally:
        simulator.stop()


def test_continuous_creation_capacity_is_explicit_and_bounded(receiver):
    config = configuration(2)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, continuous=True, rate=0, max_vessels=2)
    try:
        simulator.start(background=False)
        simulator.command("new-1", "create", vessel=asdict(VesselConfig(truth_id="new-1", identity="224000002")))
        with pytest.raises(ValueError, match="capacity"):
            simulator.command("new-2", "create", vessel=asdict(VesselConfig(truth_id="new-2", identity="224000003")))
        simulator.step_to(3)
        assert len(simulator.truth_snapshot) == 2
    finally:
        simulator.stop()
