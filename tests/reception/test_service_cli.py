"""Real independent CLI processes, headless lifecycle and argument diagnostics."""
from tests.paths import PROJECT_ROOT
from argparse import Namespace
import json
import os
import socket
import subprocess
import sys
import time

import pytest
import numpy as np

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.recording import RecordingReader
from coastal_fusion.service_cli import receive_command, simulate_command


ROOT = PROJECT_ROOT
HEADLESS_MAIN = "import sys; from coastal_fusion.cli import main; result=main(sys.argv[1:]); assert not any(name=='PySide6' or name.startswith('PySide6.') for name in sys.modules), 'Headless CLI imported Qt'; raise SystemExit(result)"


def command(*arguments):
    return [sys.executable, "-c", HEADLESS_MAIN, *map(str, arguments)]


def wait_status(path, process, timeout=15):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["state"] == "listening":
                    return data
            except json.JSONDecodeError:
                pass  # The file may be in the middle of its initial write.
        if process.poll() is not None:
            output, error = process.communicate()
            pytest.fail(f"Receiver exited before listening: {output}\n{error}")
        time.sleep(0.01)
    pytest.fail("Receiver did not publish its listening endpoints.")


def test_separate_cli_sources_reuse_one_headless_receiver_then_listener_ports_are_released(tmp_path):
    config = ScenarioConfig(duration=1, fusion_period=1)
    for sensor in config.sensors:
        sensor.period, sensor.offset = 1, 0
    config_path = tmp_path/"scenario.json"
    config.save(config_path)
    receiver_folder = tmp_path/"receiver"
    receiver = subprocess.Popen(command("receive", "--port", 0, "--control-port", 0,
        "--test-mode", "--configuration", config_path, "--seconds", 8, "--output", receiver_folder),
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        listening = wait_status(receiver_folder/"receiver-status.json", receiver)
        assert listening["test_mode"] and listening["recording_path"] is None
        port, control_port = listening["data_endpoint"][1], listening["control_endpoint"][1]
        session_ids = []
        execution_ids = []
        frames = []
        for index in range(2):
            folder = tmp_path/f"simulator-{index}"
            sender = subprocess.Popen(command("simulate", config_path, "--port", port,
                "--control-port", control_port, "--rate", 0, "--output", folder),
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            output, error = sender.communicate(timeout=20)
            assert sender.pid != receiver.pid and sender.pid != os.getpid() and receiver.pid != os.getpid()
            assert sender.returncode == 0, output+error
            assert not error
            state = json.loads((folder/"simulator-status.json").read_text(encoding="utf-8"))
            assert state["state"] == "completed" and state["time"] == 1 and state["error"] == ""
            assert state["test_mode"] and state["evaluated_publications"] == 2
            session_ids.append(state["session_id"])
            execution_ids.append(state["execution_id"])
            assert receiver.poll() is None  # Source stop does not stop reception.
        assert session_ids[0] == session_ids[1] == listening["session_id"]
        assert execution_ids[0] != execution_ids[1]
        recordings = list(receiver_folder.glob("*.sqlite"))
        assert len(recordings) == 2
        observed_execution_ids = []
        for path in sorted(recordings):
            with RecordingReader(path) as reader:
                assert reader.metadata["session_id"] == session_ids[0]
                assert reader.metadata["causal_replay"]["mode"] == "test"
                executions = reader.executions()
                assert len(executions) == 1 and reader.report_count == 6
                execution = executions[0]
                observed_execution_ids.append(execution["id"])
                all_frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
                selected = [frame for frame in all_frames if frame.execution_id == execution["id"]
                            and frame.local_time is not None and frame.time <= execution["session_end"]]
                assert [frame.local_time for frame in selected] == [0, 1]
                assert all(frame.time == pytest.approx(frame.local_time+execution["session_offset"], abs=1e-6) for frame in selected)
                assert len(reader.reports(execution_id=execution["id"])) == 6
                frames.append(selected)
        assert observed_execution_ids == execution_ids
        assert {track.number for frame in frames[0] for track in frame.tracks}.isdisjoint(
            {track.number for frame in frames[1] for track in frame.tracks})
        for first, second in zip(*frames):
            assert [point.state for point in first.truth] == [point.state for point in second.truth]
            assert first.metrics.gospa == pytest.approx(second.metrics.gospa, abs=1e-8)
            assert len(first.tracks) == len(second.tracks)
            for a, b in zip(first.tracks, second.tracks):
                np.testing.assert_allclose(a.state, b.state, atol=1e-8, rtol=0)
                np.testing.assert_allclose(a.covariance, b.covariance, atol=1e-8, rtol=0)
                assert a.position_aoi == pytest.approx(b.position_aoi, abs=1e-8)
        output, error = receiver.communicate(timeout=15)
        assert receiver.returncode == 0, output+error
        assert not error
        final = json.loads((receiver_folder/"receiver-status.json").read_text(encoding="utf-8"))
        assert final["state"] == "stopped" and final["error"] == ""
        assert not final["statistics"]["active"] and final["statistics"]["connections"] == 0
        reused = subprocess.run(command("receive", "--port", port, "--control-port", control_port,
            "--test-mode", "--seconds", 0.1, "--output", tmp_path/"reused"),
            cwd=ROOT, capture_output=True, text=True, timeout=15)
        assert reused.returncode == 0, reused.stdout+reused.stderr
        assert not reused.stderr
    finally:
        if receiver.poll() is None:
            receiver.terminate()  # Only this test's own child if an assertion fails.
            receiver.communicate(timeout=10)


def test_cli_bind_failure_is_recorded_and_returns_failure_without_qt(tmp_path):
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        result = subprocess.run(command("receive", "--port", occupied.getsockname()[1],
            "--control-port", 0, "--seconds", 0.1, "--output", tmp_path/"bind-failure"),
            cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    status = json.loads((tmp_path/"bind-failure"/"receiver-status.json").read_text(encoding="utf-8"))
    assert status["state"] == "failed" and status["error"]
    assert not status["statistics"]["active"] and status["statistics"]["connections"] == 0
    assert "Headless CLI imported Qt" not in result.stderr


@pytest.mark.parametrize("policy", ["available", "immediate"])
def test_cli_run_records_the_effective_policy_and_evaluates_closed_recording(tmp_path, policy):
    config_path = tmp_path/"scenario.json"
    config = ScenarioConfig(duration=2)
    for source in config.sensors:
        source.period, source.offset = 3, 0
    config.save(config_path)
    result = subprocess.run(command("run", config_path, "--policy", policy,
        "--output", tmp_path/"experiment"), cwd=ROOT, capture_output=True,
        text=True, timeout=20)
    assert result.returncode == 0, result.stdout+result.stderr
    result_data = json.loads(result.stdout)
    assert result_data["state"] == "completed" and result_data["evaluated_publications"] == 3
    with RecordingReader(result_data["recording"]) as reader:
        assert reader.metadata["causal_replay"]["mode"] == "test"
        assert reader.configuration["temporal_mode"] == policy
        assert reader.configuration.get("data_group_wait") == (0.52 if policy == "available" else None)
        assert [reader.snapshot(i).metrics.gospa is not None for i in range(4)] == [True, True, True, False]
        closures = [event for event in reader.events() if event["kind"] == "source_group_closed"]
        if policy == "available":
            assert closures and all(event["closure"] == "bounded_wait" for event in closures)
        else:
            assert not closures and reader.configuration.get("cycle_interval") is None
            reports = [report for report in reader.reports() if report.incorporated_at is not None]
            assert reports and all(report.incorporated_at == report.received_at for report in reports)


def test_separate_cli_normal_receives_sapient_without_a_clock_owner(tmp_path):
    config_path = tmp_path/"scenario.json"
    config = ScenarioConfig(duration=1)
    for source in config.sensors:
        source.period, source.offset = 1, 0
    config.save(config_path)
    receiver_folder = tmp_path/"receiver"
    receiver = subprocess.Popen(command("receive", "--port", 0, "--seconds", 5,
        "--configuration", config_path, "--policy", "available", "--group-wait", 0.375,
        "--output", receiver_folder), cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        listening = wait_status(receiver_folder/"receiver-status.json", receiver)
        assert listening["control_endpoint"] is None
        sender = subprocess.run(command("simulate", config_path, "--port", listening["data_endpoint"][1],
            "--output", tmp_path/"simulator"), cwd=ROOT, capture_output=True, text=True, timeout=15)
        assert sender.returncode == 0, sender.stdout+sender.stderr
        status = json.loads(sender.stdout)
        assert not status["test_mode"] and status["state"] == "completed" and not status["connection_error"]
        response, errors = receiver.communicate(timeout=15)
        assert receiver.returncode == 0, response+errors
        with RecordingReader(listening["recording_path"]) as reader:
            assert reader.metadata["causal_replay"]["mode"] == "normal"
            assert reader.configuration["data_group_wait"] == 0.375
            assert reader.report_count >= 3 and not reader.executions()
    finally:
        if receiver.poll() is None:
            receiver.terminate()
            receiver.communicate(timeout=10)


def test_cli_unavailable_receiver_completes_offline_with_connection_status_without_qt(tmp_path):
    config_path = tmp_path/"scenario.json"
    ScenarioConfig(duration=1).save(config_path)
    with socket.socket() as data, socket.socket() as control:
        data.bind(("127.0.0.1", 0))
        control.bind(("127.0.0.1", 0))
        # Bound, non-listening sockets reserve ports without exposing a server.
        result = subprocess.run(command("simulate", config_path, "--port", data.getsockname()[1],
            "--control-port", control.getsockname()[1], "--rate", 0,
            "--output", tmp_path/"missing-receiver"), cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    status = json.loads((tmp_path/"missing-receiver"/"simulator-status.json").read_text(encoding="utf-8"))
    assert status["state"] == "completed" and status["error"] == ""
    assert status["connection_state"] == "disconnected" and status["connection_error"]
    assert "Headless CLI imported Qt" not in result.stderr


@pytest.mark.parametrize("simulator,changes,match", [
    (False, {"seconds": -1}, "Wall-time limit"),
    (False, {"seconds": float("nan")}, "Wall-time limit"),
    (True, {"seconds": float("inf")}, "Wall-time limit"),
    (True, {"rate": float("nan")}, "Simulation rate"),
    (True, {"rate": -1}, "Simulation rate"),
    (False, {"port": 65536}, "port"),
    (True, {"port": 0}, "port"),
    (False, {"control_port": 50000}, "different"),
    (False, {"host": "0.0.0.0"}, "loopback"),
])
def test_invalid_service_arguments_fail_before_creating_output_or_sockets(tmp_path, simulator, changes, match):
    arguments = Namespace(host="127.0.0.1", port=50000, control_port=50001, seconds=0,
        test_mode=True, rate=1, continuous=False, repeat=False, configuration=tmp_path/"unused.json",
        output=tmp_path/"not-created")
    for key, value in changes.items():
        setattr(arguments, key, value)
    with pytest.raises(ValueError, match=match):
        (simulate_command if simulator else receive_command)(arguments)
    assert not arguments.output.exists()
