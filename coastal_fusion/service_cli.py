"""Headless entry points for the same receiver and simulator used by Qt."""

from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
import time

from .config import CONSOLE_PUBLICATION_PERIOD, DEFAULT_REFERENCE_CYCLE_INTERVAL, ScenarioConfig
from .temporal import DEFAULT_DATA_GROUP_WAIT


def _validate_limits(arguments, *, simulator=False):
    seconds = arguments.seconds
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Wall-time limit must be finite and nonnegative; zero means no limit.")
    if arguments.host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Service commands are restricted to loopback (127.0.0.1 or localhost).")
    minimum = 1 if simulator else 0
    for field in ("port", "control_port"):
        value = getattr(arguments, field)
        if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= 65535:
            raise ValueError(f"{field} must be an integer from {minimum} to 65535.")
    if arguments.port and arguments.port == arguments.control_port:
        raise ValueError("Data and session-control ports must be different.")
    if simulator:
        rate = arguments.rate
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate < 0:
            raise ValueError("Simulation rate must be finite and nonnegative; zero means unpaced execution.")


def receive_command(arguments):
    _validate_limits(arguments)
    from .reception import ReceptionService
    configuration = ScenarioConfig.load(arguments.configuration) if arguments.configuration else None
    settings = _follower_settings(configuration, arguments)
    output = Path(arguments.output)
    output.mkdir(parents=True, exist_ok=True)
    service = ReceptionService(configuration, recording_path=output, test_mode=arguments.test_mode, **settings)
    status = {"state": "starting", "test_mode": arguments.test_mode, "error": ""}
    try:
        service.activate(host=arguments.host, port=arguments.port, control_port=arguments.control_port)
        status.update(state="listening", data_endpoint=service.endpoint, control_endpoint=service.control_endpoint,
                      session_id=service.session_id, session_name=service.session_name,
                      recording_path=str(service.recording_path) if service.recording_path else None)
        (output/"receiver-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        print(json.dumps(status), flush=True)
        started = time.monotonic()
        while service.is_active and (arguments.seconds <= 0 or time.monotonic()-started < arguments.seconds):
            if service.statistics()["error"]:
                raise RuntimeError(service.statistics()["error"])
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    except Exception as error:
        status.update(state="failed", error=f"{type(error).__name__}: {error}")
    finally:
        service.stop()
        status.update(state="failed" if status["error"] else "stopped", statistics=service.statistics())
        (output/"receiver-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        print(json.dumps(status), flush=True)
    return 1 if status["error"] else 0


def simulate_command(arguments):
    _validate_limits(arguments, simulator=True)
    from .project_paths import recordings_directory, require_within, workspace_root
    from .recording import RecordingReader
    from .recording_evaluation import evaluate_saved_reference
    from .live_reference import ReferenceRecording
    from .simulator import SimulatorService
    config = replace(ScenarioConfig.load(arguments.configuration), fusion_period=CONSOLE_PUBLICATION_PERIOD)
    output = Path(arguments.output)
    output.mkdir(parents=True, exist_ok=True)
    test_mode = arguments.test_mode or arguments.rate != 1
    recordings = {}

    def reference_target():
        path = service.recording_path
        if path is None:
            return None
        if path not in recordings:
            # The simulated-clock handshake identifies the recording. Only
            # read its persisted public frame and clock mapping here.
            resolved = Path(path).resolve()
            local_recordings = recordings_directory()
            root = local_recordings if resolved.is_relative_to(local_recordings) else workspace_root()
            with RecordingReader(require_within(resolved, root), variant=False) as reader:
                marker = reader.executions()[-1]
                context = marker["configuration"]
                recordings[path] = ReferenceRecording(
                    reader.path,
                    (context["origin_latitude"], context["origin_longitude"], context["origin_height"]),
                    round(context["fusion_start"] + marker["session_offset"], 6), context["fusion_period"],
                    marker["id"], None)
        return recordings[path]

    service = SimulatorService(config, (arguments.host, arguments.port),
                               (arguments.host, arguments.control_port) if test_mode else None,
                               continuous=arguments.continuous, rate=arguments.rate,
                               repeat=arguments.repeat, log_path=output/"simulator-events.jsonl",
                               causal_input=True, simulated_clock=test_mode,
                               live_reference_target=reference_target if test_mode else None)
    error_message = ""
    try:
        service.start()
        started = time.monotonic()
        while service.running and (arguments.seconds <= 0 or time.monotonic()-started < arguments.seconds):
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    except Exception as error:
        error_message = f"{type(error).__name__}: {error}"
    finally:
        service.stop()
        try:
            evaluated = sum(evaluate_saved_reference(target.path) for target in recordings.values())
        except Exception as error:
            evaluated = 0
            error_message = error_message or f"{type(error).__name__}: {error}"
        status = {"state": service.state, "time": service.current_time,
                  "session_id": service.surveillance_session_id, "execution_id": service.execution_id,
                  "session_offset": service.session_offset, "error": error_message or service.error,
                  "connection_state": service.connection_state, "connection_error": service.connection_error,
                  "test_mode": test_mode, "evaluated_publications": evaluated}
        if status["error"]:
            status["state"] = "failed"
        (output/"simulator-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
        print(json.dumps(status), flush=True)
    return 1 if status["error"] else 0


def run_command(arguments):
    """One reproducible local experiment using the real shared TCP services."""
    from .reception import ReceptionService
    from .recording import RecordingReader
    from .recording_evaluation import evaluate_saved_reference
    from .simulator import SimulatorService
    config = ScenarioConfig.load(arguments.configuration)
    config.validate(require_sources=True)
    receiver = ReceptionService(config, recording_path=arguments.output, test_mode=True,
                                **_follower_settings(config, arguments))
    simulator = None
    try:
        receiver.activate(port=0, name=config.name)
        simulator = SimulatorService(replace(config, fusion_period=CONSOLE_PUBLICATION_PERIOD),
                                     receiver.endpoint, receiver.control_endpoint, rate=0, causal_input=True,
                                     live_reference_target=receiver.live_reference_recording)
        simulator.start(background=False)
        simulator.step_to(config.duration if config.recorded_until is None else config.recorded_until)
        simulator.stop()
        error = simulator.error or simulator.connection_error or receiver.statistics()["error"]
        if error or receiver.last_recording_path is None:
            raise RuntimeError(error or "The receiver did not create an experiment recording.")
        evaluated = evaluate_saved_reference(receiver.last_recording_path)
        with RecordingReader(receiver.last_recording_path) as reader:
            summary = dict(recording=str(reader.path), sources=len(receiver.sources()),
                reports=reader.report_count, publications=reader.snapshot_count,
                recording_mode=reader.metadata["recording_mode"], state=reader.metadata["state"],
                evaluated_publications=evaluated)
        print(json.dumps(summary, indent=2))
        return 0
    finally:
        if simulator is not None:
            simulator.stop()
        receiver.stop()


def _follower_settings(config, arguments):
    policy = arguments.policy or (config.temporal_mode if config is not None else "reference")
    if policy == "immediate":
        if arguments.cycle is not None or arguments.group_wait is not None:
            raise ValueError("Immediate processing uses neither --cycle nor --group-wait.")
        return dict(causal_input=True, desktop_temporal_mode=policy)
    cycle = arguments.cycle if arguments.cycle is not None else (
        config.processing_cycle_interval if config is not None else None)
    if cycle is None:
        cycle = DEFAULT_REFERENCE_CYCLE_INTERVAL
    wait = arguments.group_wait if arguments.group_wait is not None else (
        config.data_group_wait if config is not None else None)
    if wait is None:
        wait = DEFAULT_DATA_GROUP_WAIT
    return dict(causal_input=True, desktop_temporal_mode=policy, desktop_cycle_interval=cycle,
                data_group_wait=wait)

