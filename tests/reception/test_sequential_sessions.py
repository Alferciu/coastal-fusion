"""Regression of canonical identities and sequential surveillance executions."""
from dataclasses import replace
import hashlib
import json
import time
import numpy as np

from coastal_fusion.config import ScenarioConfig, TrackingConfig
from coastal_fusion.domain import Observation, SensorContext
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.reception import ReceptionService
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.track_identity import TrackNumberAllocator
from coastal_fusion.tracking import FusionTracker
from coastal_fusion.domain import ReportRecord
from coastal_fusion.engine import run_experiment
from coastal_fusion.session_protocol import SessionClient


def run_once(receiver, config, rate=10):
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=rate)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        assert not simulator.error, simulator.error
        assert simulator.evaluation_sink.recent, simulator.connection_error
        result = tuple(simulator.evaluation_sink.recent)
        simulator.stop()
        return result
    finally:
        simulator.stop()


def test_canonical_allocator_reserves_zero_and_never_reuses():
    allocator = TrackNumberAllocator()
    assert allocator.allocate() == "TR001"
    remaining = [allocator.allocate() for _ in range(998)]
    assert remaining[-1] == "TR999"
    assert allocator.exhausted and allocator.next_number == 1000
    assert allocator.allocate() is None and allocator.allocate() is None


def test_capacity_failure_preserves_existing_tracking():
    config = ScenarioConfig()
    context = SensorContext("ais", "ais", "AIS")
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), {"ais": context}, config.epoch_datetime,
                            number_allocator=TrackNumberAllocator(999))
    first = Observation("ais", "ais", "r1", "o1", 0, (1000., 500.))
    assert tracker.process_group([first], 0)["r1"][1] == "TR999"
    update = replace(first, report_id="r2", observed_at=1)
    distant = replace(first, report_id="r3", object_id="o3", observed_at=1, values=(100000., 50000.))
    decisions = tracker.process_group([update, distant], 1)
    assert decisions["r2"][1] == "TR999"
    assert decisions["r3"][0] == "initiation_exhausted"
    assert [track.number for track in tracker.snapshot(1)] == ["TR999"]


def test_three_runs_use_individual_recordings_and_preserve_science(tmp_path):
    config = ScenarioConfig(duration=10)
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0, name="Pruebas puerto Cartagena")
    session = receiver.session_id
    previous_numbers, previous_wire, paths = set(), set(), []
    expected = run_experiment(config)
    try:
        for index, rate in enumerate((1, 10, 5)):
            frames = run_once(receiver, config, rate)
            assert frames
            numbers = {track.number for frame in frames for track in frame.tracks}
            assert numbers and all(number.startswith("TR") for number in numbers)
            assert not (numbers & previous_numbers)
            previous_numbers |= numbers
            assert receiver.session_id == session and receiver.recording_path is None
            path = receiver.last_recording_path
            paths.append(path)
            with RecordingReader(path) as reader:
                executions = reader.executions()
                assert len(executions) == 1
                execution = executions[0]
                assert execution["number"] == index+1
                assert execution["speeds"][0]["rate"] == rate
                assert "vessels" in execution["configuration"] and execution["seed"] == config.seed
                assert execution["local_start"] == 0 and execution["local_end"] == 10
                wire = {record.report_id for record in reader.reports(limit=10000)}
                if previous_wire:
                    assert wire & previous_wire, "Official wire IDs stay unchanged across repeat captures."
                previous_wire = wire
                assert all(record.observed_utc and record.observed_local_at is not None and record.received_wall_at for record in reader.reports(limit=10000))
                rows = [reader.snapshot(i) for i in range(reader.snapshot_count) if reader.snapshot(i).time <= config.duration]
                assert len(rows) == len(expected.snapshots)
                for actual, reference in zip(rows, expected.snapshots):
                    assert actual.local_time == reference.time and actual.time == reference.time
                    assert np.isclose(actual.metrics.gospa, reference.metrics.gospa, atol=1e-9)
                    assert len(actual.tracks) == len(reference.tracks)
                    for a, b in zip(actual.tracks, reference.tracks):
                        assert np.allclose(a.state, b.state, atol=1e-9, rtol=0)
                        assert np.allclose(a.covariance, b.covariance, atol=1e-8, rtol=0)
                        assert np.isclose(a.position_aoi, b.position_aoi, atol=1e-9)
                        assert a.identity == b.identity and a.classification == b.classification
        assert len(set(paths)) == 3
    finally:
        receiver.stop()


def test_stop_reception_closes_capture_then_new_activation_resets_session(tmp_path):
    config = ScenarioConfig(duration=15)
    config.tracking.timeout, config.fusion_period = 1, .25
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=10)
    try:
        simulator.start(background=False)
        simulator.step_to(5)
        session, path = receiver.session_id, receiver.recording_path
        receiver.stop_reception()
        assert receiver.session_id == session and receiver.recording_path is None
        assert not receiver.is_active and receiver.latest_snapshot.tracks
        assert all(not source["connected"] for source in receiver.sources())
        with RecordingReader(path) as reader:
            count = reader.snapshot_count
            assert reader.metadata["state"] == "interrupted"
            frozen = receiver.latest_snapshot
            frozen_time = receiver.current_time
            time.sleep(.12)
            assert receiver.latest_snapshot == frozen
            assert receiver.current_time == frozen_time
            assert reader.snapshot_count == count
        receiver.activate(port=0)
        assert receiver.session_id != session
        assert receiver.statistics()["next_track_number"] == 1
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint)
        time.sleep(.6)
        simulator.step_to(10)
        assert simulator.connection_state == "connected", simulator.connection_error
        assert receiver.recording_path != path
        with RecordingReader(receiver.recording_path) as reader:
            assert len(reader.executions()) == 1
            assert reader.executions()[0]["local_start"] >= 5
    finally:
        simulator.stop()
        receiver.stop()


def test_new_session_resets_numbering_and_never_overwrites_name(tmp_path):
    config = ScenarioConfig(duration=5)
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    try:
        paths = []
        for _ in range(2):
            receiver.create_session("Port:/unsafe? name")
            receiver.activate(port=0)
            frames = run_once(receiver, config)
            paths.append(receiver.last_recording_path)
            assert "TR001" in {track.number for frame in frames for track in frame.tracks}
        assert paths[0] != paths[1] and all(path.is_file() for path in paths)
        assert all("?" not in path.name and ":" not in path.name for path in paths)
    finally:
        receiver.stop()


def test_discarded_recording_schema_is_rejected_without_rewriting(tmp_path):
    import pytest
    path = tmp_path/"old.sqlite"
    store = RecordingStore(path, ScenarioConfig().to_dict(), "old-session")
    store.set_metadata("schema_version", 1)
    store.close()
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="Unsupported recording format"):
        RecordingReader(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_geometry_during_coasting_uses_last_execution_without_extending_its_end(tmp_path):
    config = ScenarioConfig()
    config.origin_latitude = 37.0
    receiver = ReceptionService(recording_path=tmp_path)
    receiver.activate(port=0)
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            from tests.reception.test_reception_service import Source
            source = Source(receiver, config)
            control.commit_step(0, {source.sensor.source_id: 2})
            control.end(time=0)
            source.close()
        time.sleep(.15)
        stamp = receiver.current_time
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.execution_at(stamp) is None
            assert reader.configuration_at(stamp)["origin_latitude"] == 37.0
            marker = reader.executions()[0]
            assert marker["local_end"] == 0 and marker["session_end"] == marker["session_start"]
    finally:
        receiver.stop()


def test_successive_background_runs_at_1x_and_10x_keep_physical_motion(tmp_path):
    config = ScenarioConfig(duration=1, fusion_period=1)
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    wall, last_truth, paths = [], [], []
    try:
        for rate in (1, 10):
            simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=rate)
            started = time.monotonic()
            try:
                simulator.start()
                simulator.wait(timeout=8)
                assert simulator.state == "completed", simulator.error
                wall.append(time.monotonic()-started)
            finally:
                simulator.stop()
            paths.append(receiver.last_recording_path)
            with RecordingReader(paths[-1]) as reader:
                assert len(reader.executions()) == 1
                assert reader.executions()[0]["speeds"][0]["rate"] == rate
                frame = next(reader.snapshot(i) for i in range(reader.snapshot_count) if reader.snapshot(i).local_time == 1)
                last_truth.append(frame.truth[0].state)
        assert paths[0] != paths[1] and last_truth[0] == last_truth[1]
        assert wall[0] >= .9
    finally:
        receiver.stop()


def test_accelerated_run_continues_during_reception_gap_without_reconstructing_reports(tmp_path):
    config = ScenarioConfig(duration=30, fusion_period=1)
    config.tracking.timeout = 3
    for sensor in config.sensors:
        sensor.period = 1
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=10)
    try:
        simulator.start(background=False)
        simulator.step_to(5)
        session, first_path = receiver.session_id, receiver.recording_path
        receiver.stop_reception()
        simulator.step_to(20)
        receiver.activate(port=0)
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint)
        time.sleep(.6)
        simulator.step_to(25)
        assert simulator.connection_state == "connected", simulator.connection_error
        assert receiver.session_id != session
        with RecordingReader(first_path) as previous:
            assert all(record.observed_local_at <= 5 for record in previous.reports(limit=10000))
        with RecordingReader(receiver.recording_path) as reader:
            assert len(reader.executions()) == 1
            marker = reader.executions()[0]
            assert 20 <= marker["local_start"] <= 20.1
            assert receiver.current_time == round(25+marker["session_offset"], 6)
            assert all(record.observed_local_at >= 20 for record in reader.reports(limit=10000))
            assert reader.connection.execute("SELECT COUNT(*) FROM evaluations WHERE time>5").fetchone()[0] == 0
    finally:
        simulator.stop()
        receiver.stop()


def test_invalid_execution_configuration_cannot_destroy_current_context(tmp_path):
    import pytest
    config = ScenarioConfig()
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    try:
        with SessionClient(receiver.control_endpoint) as controller:
            controller.begin(config)
            controller.begin_step(0)
            controller.commit_step(0)
            current = receiver.latest_snapshot
            execution = controller.execution_id
            invalid = ScenarioConfig()
            invalid.tracking.gate = -1
            with pytest.raises(RuntimeError, match="gate"):
                controller.begin(invalid)
            assert receiver.latest_snapshot == current
            assert receiver.statistics()["execution"]["id"] == execution
            assert receiver._execution_count == 1
    finally:
        receiver.stop()


def test_fractional_coasting_boundary_keeps_first_frame_inside_execution(tmp_path):
    from uuid import uuid4
    config = ScenarioConfig()
    for index, coast_time in enumerate((12.615976099856198, 8.428711599903181, .123456789, 2.000001)):
        receiver = ReceptionService(config, recording_path=tmp_path / str(index))
        receiver.activate(port=0, name="Fractional boundary")
        try:
            with receiver.lock:
                receiver.current_time = coast_time
                response = receiver._begin_execution(config, str(uuid4()), 0)
                marker = receiver._execution
                assert coast_time <= marker["session_start"] < coast_time+.0000011
                receiver._coordinator.advance(response["time"])
                frame = receiver.latest_snapshot
                assert frame.local_time == 0 and frame.time == marker["session_start"]
                receiver._finish_execution("test", 0)
            with RecordingReader(receiver.recording_path) as reader:
                assert reader.execution_at(frame.time)["id"] == marker["id"]
                assert reader.connection.execute("SELECT COUNT(*) FROM snapshots WHERE time>=? AND time<=?", (marker["session_start"], marker["session_end"])).fetchone()[0] == 1
        finally:
            receiver.stop()
