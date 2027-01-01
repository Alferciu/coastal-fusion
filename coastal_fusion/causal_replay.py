"""Rebuild a closed capture with the same causal receiver used by the Console."""

from __future__ import annotations

from contextlib import nullcontext
import json
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from .reception import ReceptionService
from .recording import CAUSAL_TAPE_VERSION, RecordingReader


DECISION_EVENTS = (
    "track_expired", "track_number_exhausted", "source_group_closed",
    "rejected_message", "duplicate_report_received",
)


def _scientific_rows(reader, query, omit=(), parameters=()):
    for (serialized,) in reader.connection.execute(query, parameters):
        value = json.loads(serialized)
        for field in omit:
            value.pop(field, None)
        yield value


def _comparison(original, reproduced):
    count = mismatch_count = 0
    first = None
    for count, (expected, actual) in enumerate(zip_longest(original, reproduced), 1):
        if expected != actual:
            mismatch_count += 1
            if first is None:
                fields = []
                if expected is not None and actual is not None:
                    differing = expected.keys() ^ actual.keys()
                    differing.update(key for key in expected.keys() & actual.keys() if expected[key] != actual[key])
                    fields = sorted(differing)
                first = {"row": count, "fields": fields, "original_present": expected is not None,
                         "reproduced_present": actual is not None}
    return {"compared": count, "mismatches": mismatch_count, "first_difference": first}


def _compare_recordings(original, replayed):
    # Read the original publications, not RecordingReader.snapshot(), which
    # can join optional results from the independent experiment evaluator.
    events = ("SELECT data FROM events WHERE json_extract(data,'$.kind') IN ("
              + ",".join("?" for _ in DECISION_EVENTS) + ") ORDER BY id")
    checks = {}
    for name, query, omissions, parameters in (
        ("decisions", "SELECT data FROM reports ORDER BY id", ("received_wall_at", "execution_id"), ()),
        ("publications", "SELECT data FROM snapshots ORDER BY id", ("execution_id",), ()),
        ("events", events, ("execution_id", "frame_id"), DECISION_EVENTS),
    ):
        checks[name] = _comparison(_scientific_rows(original, query, omissions, parameters),
                                   _scientific_rows(replayed, query, omissions, parameters))
    return checks


def compare_capture(source, destination=None, *, scratch_directory=None):
    """Replay a finalized input tape and compare decisions and publications."""
    source = Path(source).resolve()
    destination = None if destination is None else Path(destination).resolve()
    if destination is not None and (destination.suffix.lower() not in {".sqlite", ".db"} or destination.exists()):
        raise ValueError("Replay output must be a new SQLite file.")
    with RecordingReader(source) as original:
        metadata = original.metadata
        if "campaign_capture" in metadata:
            raise ValueError("This capture has separate campaign variants. Use the campaign tool to replay one.")
        capture = metadata.get("causal_replay")
        if not isinstance(capture, dict) or capture.get("version") != CAUSAL_TAPE_VERSION:
            raise ValueError("This recording has no supported causal input tape.")
        if metadata.get("state") != "completed" or metadata.get("causal_incomplete_reason"):
            raise ValueError("Only a closed, completed causal capture can be compared.")
        workspace = TemporaryDirectory(prefix="coastal-replay-", dir=scratch_directory) if destination is None else nullcontext()
        with workspace as scratch:
            path = Path(scratch) / "replay.sqlite" if destination is None else destination
            configuration = capture["public_config"]
            receiver = ReceptionService(configuration, recording_path=path,
                                        test_mode=capture["mode"] == "test", causal_input=True)
            input_events = 0
            try:
                receiver.initialize_replay(configuration, marker=capture.get("marker"))
                for event in original.causal_events():
                    receiver.replay_event(*event)
                    input_events += 1
                replay_path = receiver.last_recording_path
            finally:
                receiver.stop()
            with RecordingReader(replay_path) as replayed:
                checks = _compare_recordings(original, replayed)
            return {"identical": all(not item["mismatches"] for item in checks.values()),
                    "input_events": input_events, "mode": capture["mode"],
                    "policy": configuration.get("temporal_mode", "reference"),
                    "original": str(source), "replayed": str(destination) if destination else None, **checks}
