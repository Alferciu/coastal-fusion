"""Capture SAPIENT input over the simulated clock without running a follower."""

from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import struct
from time import perf_counter

from . import __version__
from .reception import ReceptionService
from .recording import RecordingStore
from .session_protocol import public_configuration
from .simulator import SimulatorService


def _include(digest, field):
    digest.update(struct.pack("!Q", len(field)))
    digest.update(field)


def _digests(db, expected_times):
    frame_digest = sha256()
    frames = 0
    for when, source, kind, payload in db.execute("""
        SELECT tape.time, frame.source_id, frame.content, frame.payload
          FROM causal_tape AS tape JOIN frames AS frame ON frame.id=tape.frame_id
         WHERE tape.kind='frame' AND frame.direction='source_to_receiver' ORDER BY tape.id
    """):
        _include(frame_digest, struct.pack("!d", when))
        _include(frame_digest, source.encode("utf-8"))
        _include(frame_digest, kind.encode("utf-8"))
        _include(frame_digest, payload)
        frames += 1

    clock_digest = sha256()
    for when, in db.execute("SELECT time FROM causal_tape WHERE kind='boundary' ORDER BY id"):
        _include(clock_digest, struct.pack("!d", when))

    reference_digest = sha256()
    reference_times = []
    for when, truth in db.execute("SELECT time, truth FROM campaign_reference ORDER BY time"):
        reference_times.append(when)
        _include(reference_digest, struct.pack("!d", when))
        canonical = json.dumps(json.loads(truth), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        _include(reference_digest, canonical.encode("utf-8"))
    if reference_times != list(expected_times):
        raise RuntimeError(f"Reference grid is incomplete ({len(reference_times)} samples present).")
    return {"frames": frames, "frame_digest": frame_digest.hexdigest(), "clock_digest": clock_digest.hexdigest(),
            "reference_samples": len(reference_times), "reference_digest": reference_digest.hexdigest()}


def capture_summary(path):
    """Read the recorded capture outcome without running the scenario again."""
    path = Path(path).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = dict(db.execute("SELECT key, data FROM metadata WHERE key IN ('state', 'campaign_capture')"))
    if "campaign_capture" not in rows:
        raise ValueError("The recording has no campaign capture summary.")
    result = json.loads(rows["campaign_capture"])
    return {**result, "path": str(path), "state": json.loads(rows["state"])}


def capture_campaign(configuration, path, *, rate=10.0):
    """Record one complete campaign input, with private reference on its own one-second grid."""
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate < 0:
        raise ValueError("The requested rate must be a finite nonnegative number.")
    path = Path(path).resolve()
    if path.suffix.lower() not in {".sqlite", ".db"} or path.exists():
        raise ValueError("The capture destination must be a new SQLite file.")
    config = deepcopy(configuration)
    config.fusion_start = 0.0
    config.fusion_period = 1.0
    # This capture has no policy. The receiver uses its cycle settings only
    # when replay constructs a scientific follower from the recorded context.
    config.temporal_mode = "reference"
    config.cycle_interval = 1.0
    config.data_group_wait = None
    config.validate(require_sources=True)
    requested_stop = config.duration if config.recorded_until is None else config.recorded_until
    stop_at = round(requested_stop, 6)
    receiver_public = public_configuration(config)
    receiver = ReceptionService(receiver_public, recording_path=path, test_mode=True,
                                 causal_input=True, capture_only=True)
    reference = None
    first_reference_wall = last_reference_wall = None
    last_reference_time = None

    def save_reference(when, truth):
        nonlocal reference, first_reference_wall, last_reference_wall, last_reference_time
        last_reference_wall = perf_counter()
        if reference is None:
            if receiver.last_recording_path != path:
                raise RuntimeError("The simulator clock did not open the requested capture.")
            first_reference_wall = last_reference_wall
            reference = sqlite3.connect(path, timeout=15, check_same_thread=False)
            with reference:
                reference.execute("CREATE TABLE campaign_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        with reference:
            reference.execute("INSERT INTO campaign_reference VALUES(?, ?)",
                              (when, json.dumps([asdict(point) for point in truth], ensure_ascii=False)))
        last_reference_time = when

    started = perf_counter()
    simulator = None
    error = None
    try:
        receiver.activate(port=0, control_port=0, name=config.name)
        simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, causal_input=True,
                                     reference_sink=save_reference, rate=rate, stop_at=requested_stop)
        simulator.start()
        simulator.wait()
        error = simulator.error or simulator.connection_error or receiver.statistics()["error"] or None
        if simulator.state != "completed" or simulator.current_time != stop_at:
            error = error or "The simulator did not reach its declared end."
    except BaseException as failure:
        error = failure
    finally:
        if simulator is not None and simulator.running:
            simulator.stop()
        if reference is not None:
            reference.close()
        receiver.stop()

    finished = perf_counter()
    recording_path = receiver.last_recording_path
    if recording_path is None:
        if path.exists():
            raise RuntimeError(f"The capture failed without owning its destination: {error}")
        RecordingStore(path, receiver_public, None).close("interrupted")
        recording_path = path

    active_seconds = None if first_reference_wall is None else last_reference_wall - first_reference_wall
    measured_seconds = last_reference_time
    summary = {"version": __version__, "scenario": config.name, "seed": config.seed,
               "duration": config.duration, "effective_stop": stop_at,
               "requested_rate": float(rate), "active_seconds": active_seconds,
               "measured_simulated_seconds": measured_seconds,
               "effective_rate": measured_seconds / active_seconds if active_seconds and measured_seconds is not None else None,
               "capture_seconds": finished - started}
    with closing(sqlite3.connect(recording_path)) as db, db:
        metadata = {key: json.loads(data) for key, data in db.execute("SELECT key, data FROM metadata")}
        if metadata.get("state") != "completed" or metadata.get("causal_incomplete_reason"):
            error = error or metadata.get("causal_incomplete_reason") or "The transport capture was interrupted."
        if error is None:
            try:
                summary.update(_digests(db, range(math.floor(stop_at) + 1)))
            except (RuntimeError, sqlite3.Error) as failure:
                error = failure
        if error is not None:
            summary["error"] = str(error)
            db.execute("INSERT OR REPLACE INTO metadata VALUES('state', ?)", (json.dumps("interrupted"),))
            db.execute("INSERT OR REPLACE INTO metadata VALUES('causal_incomplete_reason', ?)", (json.dumps(str(error)),))
        db.executemany("INSERT OR REPLACE INTO metadata VALUES(?, ?)",
                       (("campaign_configuration", json.dumps(config.to_dict(), ensure_ascii=False)),
                        ("campaign_capture", json.dumps(summary, ensure_ascii=False))))
    if error is not None:
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise error
        raise RuntimeError(f"Incomplete campaign capture at {recording_path}: {error}")
    return capture_summary(recording_path)
