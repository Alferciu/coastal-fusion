"""Current normal/test capture policy, without changing scientific tracking."""
from dataclasses import replace
import multiprocessing
import os
import sqlite3
import time

import numpy as np
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService


def configuration(duration=2):
    config = ScenarioConfig(duration=duration, fusion_period=.5, truth_step=.25, interactive=True)
    config.tracking.timeout = 1
    config.tracking.confirmation_hits = 1
    for source in config.sensors:
        source.period, source.offset = .5, 0
    return config


def run(receiver, config, rate=1):
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=rate)
    simulator.start(background=False)
    simulator.step_to(config.duration)
    assert not simulator.error, simulator.error
    simulator.stop()
    return simulator


def _source_process(endpoint, config_data, source_index, connection):
    """An independent source owns its TCP socket, never a fusion clock."""
    from tests.reception.test_reception_service import Source
    config = ScenarioConfig.from_dict(config_data)
    from types import SimpleNamespace
    source = Source(SimpleNamespace(endpoint=endpoint), config, config.sensors[source_index])
    try:
        connection.send(("ready", os.getpid()))
        while True:
            command = connection.recv()
            if command == "close":
                break
            values = {"identity": "224000001"} if source.sensor.kind == "ais" else {"classification": "Small boat"} if source.sensor.kind == "eoir" else {}
            source.detection(command, **values)
            connection.send("sent")
    finally:
        source.close()
        connection.close()


def test_normal_activation_records_without_simulator_and_stop_freezes_capture(tmp_path):
    config = configuration()
    receiver = ReceptionService(config, recording_path=tmp_path)
    receiver.activate(port=0)
    try:
        path, session = receiver.recording_path, receiver.session_id
        assert path.exists() and receiver.statistics()["recording_state"] == "recording"
        assert not receiver.test_mode
        first = run(receiver, config)
        assert receiver.recording_path == path and receiver.is_active
        first_ids = {track.number for frame in first.evaluation_sink.recent for track in frame.tracks}
        second = run(receiver, config)
        second_ids = {track.number for frame in second.evaluation_sink.recent for track in frame.tracks}
        assert first_ids and second_ids and not first_ids.intersection(second_ids)
        assert receiver.session_id == session and receiver.recording_path == path
        receiver.stop_reception()
        assert receiver.recording_path is None and receiver.last_recording_path == path
        with RecordingReader(path) as reader:
            count = reader.snapshot_count
            assert reader.metadata["state"] == "completed"
            assert len(reader.executions()) == 2
            time.sleep(.12)
            assert reader.snapshot_count == count
        assert receiver.statistics()["effective_clock_mode"] == "stopped"
        receiver.activate(port=0)
        assert receiver.session_id != session and receiver.recording_path != path
        assert receiver.statistics()["next_track_number"] == 1
    finally:
        receiver.stop()


def test_test_mode_waits_without_file_and_records_one_file_per_execution(tmp_path):
    config = configuration()
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    paths, identifiers = [], []
    session = receiver.session_id
    try:
        assert receiver.recording_path is None and not list(tmp_path.glob("*.sqlite"))
        for rate in (1, 10, 5):
            run(receiver, config, rate)
            assert receiver.is_active and receiver.session_id == session
            assert receiver.recording_path is None and receiver.statistics()["recording_state"] == "waiting"
            path = receiver.last_recording_path
            paths.append(path)
            with RecordingReader(path) as reader:
                assert reader.metadata["recording_mode"] == "test"
                assert reader.metadata["state"] == "completed"
                assert reader.times()[0] == 0
                assert len(reader.executions()) == 1
                rows = [reader.snapshot(i) for i in range(reader.snapshot_count)]
                identifiers.append({track.number for frame in rows for track in frame.tracks})
                assert rows[-1].tracks == ()
                assert any(event.get("kind") == "track_expired" for event in reader.events())
                assert all(frame.metrics.gospa is None for frame in rows if frame.time > config.duration)
        assert len(set(paths)) == 3
        assert all(identifiers) and not identifiers[0].intersection(identifiers[1])
        assert not identifiers[1].intersection(identifiers[2])
        assert len(list(tmp_path.glob("*.sqlite"))) == 3
    finally:
        receiver.stop()


def test_current_recording_preserves_exact_in_interval_scientific_results(tmp_path):
    config = configuration(4)
    expected = run_experiment(config)
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    try:
        run(receiver, config, rate=0)
        with RecordingReader(receiver.last_recording_path) as reader:
            rows = [reader.snapshot(i) for i in range(reader.snapshot_count)]
            actual = [frame for frame in rows if frame.time <= config.duration]
            assert len(actual) == len(expected.snapshots)
            for a, b in zip(actual, expected.snapshots):
                assert a.time == b.time
                assert a.tracks == b.tracks
                assert a.metrics == b.metrics
                assert tuple(replace(point, execution_id=None) for point in a.truth) == b.truth
            assert reader.metadata["schema_version"] == 3
    finally:
        receiver.stop()


def test_mode_change_and_normal_acceleration_are_explicitly_rejected(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path)
    receiver.activate(port=0)
    try:
        with pytest.raises(RuntimeError, match="Stop reception"):
            receiver.set_test_mode(True)
        simulator = SimulatorService(configuration(), receiver.endpoint, receiver.control_endpoint, rate=10)
        simulator.start(background=False)
        assert "1x" in simulator.connection_error
        simulator.stop()
    finally:
        receiver.stop()
    receiver.set_test_mode(True)
    assert receiver.test_mode


def test_unsupported_recording_schema_is_rejected_without_modification(tmp_path):
    path = tmp_path/"unsupported.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,data TEXT)")
        connection.executemany("INSERT INTO metadata VALUES(?,?)", [("format", '"coastal-fusion-sqlite-v1"'), ("schema_version", "2")])
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Unsupported recording format"):
        RecordingReader(path)
    assert path.read_bytes() == original


def test_repeat_opens_individual_files_and_resets_private_world(tmp_path):
    config = configuration(1)
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0, repeat=True)
    try:
        simulator.start(background=False)
        first = simulator.execution_id
        simulator.step_to(config.duration)
        second = simulator.execution_id
        assert second != first and simulator.state == "running" and simulator.current_time == 0
        assert np.allclose(simulator.truth_snapshot[0].state, config.vessels[0].initial_state)
        simulator.set_repeat(False)
        simulator.step_to(config.duration)
        assert simulator.state == "completed"
        assert len(list(tmp_path.glob("*.sqlite"))) == 2
        assert receiver.statistics()["next_track_number"] >= 3
    finally:
        simulator.stop()
        receiver.stop()


def test_switch_to_continuous_keeps_future_sensor_events(tmp_path):
    config = configuration(1)
    for source in config.sensors:
        source.period = 3
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(.5)
        simulator.set_execution_mode("continuous")
        simulator.step_to(4)
        assert simulator.state == "running" and simulator.current_time == 4
        assert any(record["observed_at"] == 3 for record in simulator.recent_reports)
        assert not simulator.options.repeat
    finally:
        simulator.stop()
        receiver.stop()


def test_normal_administrative_pause_freezes_receiver_and_resumes_without_rebasing(tmp_path):
    config = configuration(3)
    receiver = ReceptionService(config, recording_path=tmp_path)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint)
    try:
        simulator.start(background=False)
        simulator.step_to(.5)
        simulator.pause()
        before = receiver.current_time
        time.sleep(.12)
        assert receiver.current_time == before
        simulator.resume()
        simulator.step_to(1)
        assert not simulator.connection_error
        assert receiver.current_time >= before
        with RecordingReader(receiver.recording_path) as reader:
            assert len(reader.executions()[0]["time_segments"]) == 1
            assert reader.times() == sorted(reader.times())
    finally:
        simulator.stop()
        receiver.stop()


def test_results_export_is_explicit_and_does_not_copy_the_recording(tmp_path):
    config = configuration()
    receiver = ReceptionService(config, recording_path=tmp_path/"records", test_mode=True)
    receiver.activate(port=0, name="Port test")
    try:
        run(receiver, config, rate=0)
        output = tmp_path/"results"
        assert not output.exists()
        with RecordingReader(receiver.last_recording_path) as reader:
            first = reader.export(output)
            second = reader.export(output)
        assert first != second
        assert {path.name for path in first.iterdir()} == {
            "metadata.json", "configuration.json", "simulation_configuration.json",
            "reports.csv", "metrics.csv", "tracks.csv", "reference.csv", "events.jsonl"}
        assert not list(output.rglob("*.sqlite")) and not list(output.rglob("run.json"))
    finally:
        receiver.stop()


def test_empty_draft_cannot_start_until_a_source_is_enabled(tmp_path):
    config = configuration()
    config.sensors = []
    simulator = SimulatorService(config, ("127.0.0.1", 50001), ("127.0.0.1", 50002))
    with pytest.raises(ValueError, match="sensor|source"):
        simulator.start(background=False)
    assert simulator.state == "prepared"


def test_three_independent_source_processes_share_only_one_causal_clock(tmp_path):
    from coastal_fusion.session_protocol import SessionClient
    config = configuration()
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    context = multiprocessing.get_context("spawn")
    children, pipes = [], []
    try:
        with SessionClient(receiver.control_endpoint) as clock:
            clock.begin(config)
            clock.begin_step(0)
            for index in range(3):
                parent, child = context.Pipe()
                process = context.Process(target=_source_process, args=(receiver.endpoint, config.to_dict(), index, child))
                process.start()
                child.close()
                children.append(process)
                pipes.append(parent)
            pids = []
            for pipe in pipes:
                assert pipe.poll(20)
                ready, pid = pipe.recv()
                assert ready == "ready"
                pids.append(pid)
            assert len(set(pids)) == 3 and os.getpid() not in pids
            for pipe in pipes:
                pipe.send(0)
            for pipe in pipes:
                assert pipe.poll(20) and pipe.recv() == "sent"
            reply = clock.commit_step(0, {sensor.source_id: 3 for sensor in config.sensors})
            assert len(receiver.sources()) == 3
            assert len(reply["snapshots"][0]["tracks"]) == 1
            assert reply["snapshots"][0]["tracks"][0]["number"] == "TR001"
            with RecordingReader(receiver.recording_path) as reader:
                assert reader.report_count == 3
                assert reader.connection.execute("SELECT COUNT(*) FROM frames WHERE direction='source_to_receiver'").fetchone()[0] == 9
    finally:
        for pipe in pipes:
            try:
                pipe.send("close")
            except (OSError, BrokenPipeError):
                pass
        for process in children:
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join(10)
            assert process.exitcode == 0
        for pipe in pipes:
            pipe.close()
        receiver.stop()
