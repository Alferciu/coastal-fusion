"""Evaluate saved publications against the independent, same-time reference."""

from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime
from itertools import chain
import json
from pathlib import Path
import sqlite3

from .config import MetricConfig
from .evaluation import GospaEvaluator
from .recording import RecordingReader, snapshot_from_dict


_CLOSED_STATES = {"completed", "interrupted", "quota_reached", "closed"}


def evaluator_for(configuration):
    """Use the parameters and epoch recorded with this surveillance context."""
    epoch = datetime.fromisoformat(configuration["epoch"].replace("Z", "+00:00"))
    return GospaEvaluator(MetricConfig(**configuration["metrics"]), epoch)


def evaluate_metrics(frame, evaluator):
    """Replace only the GOSPA fields of this publication."""
    total, localisation, missed, false = evaluator.compute(frame.tracks, frame.truth, frame.time)
    return replace(frame.metrics, gospa=total, localisation=localisation, missed=missed,
                   false=false, truth_count=len(frame.truth))


def evaluate_saved_reference(path, *, allow_partial=False):
    """Atomically save missing evaluations after both capture writers close."""
    path = Path(path).resolve()
    with RecordingReader(path, variant=False) as reader:
        state = reader.metadata["state"]
        if state != "completed" and not (allow_partial and state in _CLOSED_STATES):
            return 0
        if reader.connection.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='live_reference'").fetchone() is None:
            return 0
        rows = reader.connection.execute("""
            SELECT s.time,s.data,r.truth FROM snapshots s
            JOIN live_reference r ON r.time=s.time
            LEFT JOIN evaluations e ON e.time=s.time
            WHERE json_extract(e.metrics,'$.gospa') IS NULL AND json_extract(s.data,'$.metrics.gospa') IS NULL
            ORDER BY s.id
        """)
        first = rows.fetchone()
        if first is None:
            return 0
        configurations = {item["id"]: item["configuration"] for item in reader.executions()}
        default = reader.configuration
        evaluators = {}

        def evaluations():
            for stamp, frame_json, truth_json in chain((first,), rows):
                frame = snapshot_from_dict({**json.loads(frame_json), "truth": json.loads(truth_json)})
                key = frame.execution_id
                if key not in evaluators:
                    evaluators[key] = evaluator_for(configurations.get(key, default))
                metrics = evaluate_metrics(frame, evaluators[key])
                yield stamp, truth_json, json.dumps(asdict(metrics), allow_nan=False, separators=(",", ":"))

        # A delayed job must never recreate a recording removed in the meantime.
        with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=15)) as db, db:
            written = db.executemany("""
                INSERT INTO evaluations(time,truth,metrics) VALUES(?,?,?)
                ON CONFLICT(time) DO UPDATE SET truth=excluded.truth, metrics=excluded.metrics
                WHERE json_extract(evaluations.metrics,'$.gospa') IS NULL
            """, evaluations()).rowcount
            if written:
                db.execute("INSERT OR REPLACE INTO metadata VALUES('evaluation_origin',?)",
                           (json.dumps("independent_simulator_reference"),))
        return written
