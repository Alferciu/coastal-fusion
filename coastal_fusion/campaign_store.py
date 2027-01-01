"""Replay a shared campaign capture into independent SQLite result sets."""

from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import json
import math
import sqlite3
from time import perf_counter
from uuid import uuid4

from .aoi_history import AOI_ORIGINS, SOURCE_AOI_ORIGINS, reconstruct_aoi
from .config import CONSOLE_PUBLICATION_PERIOD, MetricConfig, validate_cycle_interval
from .domain import TruthPoint
from .evaluation import GospaEvaluator
from .reception import ReceptionService
from .recording import (
    CAUSAL_TAPE_VERSION,
    RecordingReader,
    age_boundaries,
    position_incorporations,
    snapshot_from_dict,
)
from .temporal import DEFAULT_DATA_GROUP_WAIT


_AGE_FIELDS = tuple(AOI_ORIGINS) + tuple(SOURCE_AOI_ORIGINS)

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS campaign_variants(
        id TEXT PRIMARY KEY, data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS variant_reports(
        variant_id TEXT NOT NULL, id INTEGER NOT NULL, source_id TEXT, report_id TEXT,
        received_at REAL, track_number TEXT, status TEXT, data TEXT NOT NULL,
        execution_id TEXT, PRIMARY KEY(variant_id,id));
    CREATE INDEX IF NOT EXISTS variant_report_id ON variant_reports(variant_id,report_id);
    CREATE INDEX IF NOT EXISTS variant_report_track ON variant_reports(variant_id,track_number,id);
    CREATE INDEX IF NOT EXISTS variant_report_status ON variant_reports(variant_id,status,id);
    CREATE TABLE IF NOT EXISTS variant_snapshots(
        variant_id TEXT NOT NULL, id INTEGER NOT NULL, time REAL NOT NULL, data TEXT NOT NULL,
        PRIMARY KEY(variant_id,id), UNIQUE(variant_id,time));
    CREATE TABLE IF NOT EXISTS variant_events(
        variant_id TEXT NOT NULL, id INTEGER NOT NULL, time REAL, data TEXT NOT NULL,
        PRIMARY KEY(variant_id,id));
    CREATE INDEX IF NOT EXISTS variant_event_kind ON variant_events(
        variant_id,json_extract(data,'$.kind'),id);
    CREATE TABLE IF NOT EXISTS variant_evaluations(
        variant_id TEXT NOT NULL, time REAL NOT NULL, publication INTEGER NOT NULL,
        reference_present INTEGER NOT NULL, metrics TEXT, aoi TEXT NOT NULL,
        availability TEXT NOT NULL, PRIMARY KEY(variant_id,time));
"""


@dataclass(frozen=True)
class CampaignVariant:
    id: str
    label: str
    policy: str
    cycle_period: float | None = None
    group_wait: float | None = None

    def public_configuration(self, capture_configuration):
        parameters = deepcopy(capture_configuration)
        if self.policy == "available":
            if self.cycle_period is not None or not _valid_wait(self.group_wait):
                raise ValueError("An available-groups variant requires a receiver wait and no cycle period.")
        elif self.policy == "reference":
            if self.group_wait is not None:
                raise ValueError("A cycle variant does not use a group wait.")
            validate_cycle_interval(self.cycle_period)
        elif self.policy == "immediate":
            if self.group_wait is not None or self.cycle_period is not None:
                raise ValueError("An immediate variant does not use a group wait or a cycle period.")
        else:
            raise ValueError("A campaign variant must use immediate processing, available groups or cycles.")
        parameters.update(
            temporal_mode=self.policy,
            cycle_interval=self.cycle_period,
            data_group_wait=self.group_wait,
            fusion_period=CONSOLE_PUBLICATION_PERIOD,
            fusion_start=0.0,
        )
        return parameters


def _valid_wait(wait):
    return type(wait) in (float, int) and math.isfinite(wait) and .001 <= wait <= 60


def campaign_variants(group_wait=DEFAULT_DATA_GROUP_WAIT, cycles=(1, 2, 5, 10)):
    """Build the matrix for one condition of input; its variants share one tape."""
    if not _valid_wait(group_wait):
        raise ValueError("The group wait must be between 0.001 and 60 seconds.")
    group_wait = round(float(group_wait), 6)
    periods = tuple(dict.fromkeys(validate_cycle_interval(period) for period in cycles))
    if not periods:
        raise ValueError("Specify at least one cycle interval.")
    return (CampaignVariant(f"available-{group_wait:g}", f"Available groups · {group_wait:g} s",
                            "available", group_wait=group_wait),
            *(CampaignVariant(f"cycles-{period:g}", f"Cycles · {period:g} s", "reference",
                              cycle_period=period) for period in periods),
            CampaignVariant("immediate", "Immediate", "immediate"))


def variant_by_id(path, variant_id):
    with RecordingReader(path, variant=False) as reader:
        row = next((candidate for candidate in reader.variants() if candidate["id"] == variant_id), None)
    if row is None:
        raise ValueError(f"Unknown campaign variant: {variant_id}")
    return CampaignVariant(**{key: row[key] for key in CampaignVariant.__dataclass_fields__})


def _json(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _persist_status(database, row):
    database.execute("""INSERT INTO campaign_variants VALUES(?,?)
        ON CONFLICT(id) DO UPDATE SET data=excluded.data""", (row["id"], _json(row)))


def _read_status(database, variant_id):
    row = database.execute("SELECT data FROM campaign_variants WHERE id=?", (variant_id,)).fetchone()
    return None if row is None else json.loads(row[0])


def _receipt_frame_ids(capture, computed):
    recorded = capture.execute("""SELECT f.id FROM causal_tape AS t
        JOIN frames f ON t.frame_id=f.id WHERE t.kind='frame' ORDER BY t.id""")
    replayed = computed.execute("SELECT id FROM frames WHERE direction='source_to_receiver' ORDER BY id")
    return {replay_id: capture_id for (replay_id,), (capture_id,) in zip(replayed, recorded, strict=True)}


def _variant_events(computed, variant_id, frame_ids):
    for event_id, stamp, serialized in computed.execute("SELECT id,time,data FROM events ORDER BY id"):
        event = json.loads(serialized)
        if event.get("frame_id") is not None:
            event["frame_id"] = frame_ids[event["frame_id"]]
        yield variant_id, event_id, stamp, _json(event)


def _metrics(computed, reference_connection, evaluator, variant_id, expected_times):
    # Reuse the published AoI path and its incorporation ledger. Availability
    # is per published instant for the mean over confirmed tracks.
    frames = {row[0]: snapshot_from_dict(json.loads(row[1])) for row in
              computed.execute("SELECT time,data FROM snapshots ORDER BY id")}
    ages = reconstruct_aoi(frames.values(), position_updates=position_incorporations(computed),
                           boundaries=age_boundaries(computed)).publication
    ages_by_time = {
        field: {stamp: value if math.isfinite(value) else None for stamp, value in zip(*ages[field])}
        for field in _AGE_FIELDS
    }
    truth = dict(reference_connection.execute("SELECT time,truth FROM campaign_reference ORDER BY time"))
    for stamp in sorted(frames.keys() | truth.keys() | set(expected_times)):
        frame = frames.get(stamp)
        metrics = frame.metrics if frame is not None else None
        have_reference = stamp in truth
        if have_reference and frame is not None:
            points = tuple(TruthPoint(**{**point, "state": tuple(point["state"])})
                           for point in json.loads(truth[stamp]))
            gospa, localisation, missed, false = evaluator.compute(frame.tracks, points, stamp)
            metrics = replace(metrics, gospa=gospa, localisation=localisation, missed=missed,
                              false=false, truth_count=len(points))
        aoi = {field: ages_by_time[field].get(stamp) for field in _AGE_FIELDS}
        availability = {field: value is not None if frame is not None else None for field, value in aoi.items()}
        availability.update(publication=frame is not None, reference=have_reference,
                            confirmed_tracks=None if frame is None else frame.metrics.confirmed_count)
        yield (variant_id, stamp, frame is not None, have_reference, None if metrics is None else _json(asdict(metrics)),
               _json(aoi), _json(availability))


def process_variant(path, variant, *, force=False):
    """Rerun one variant from a completed recording, with a fresh in-memory engine."""
    with RecordingReader(path, variant=False) as original:
        metadata = original.metadata
        header = metadata.get("causal_replay", {})
        marker = header.get("marker")
        if (metadata.get("state") != "completed" or metadata.get("causal_incomplete_reason")
                or header.get("version") != CAUSAL_TAPE_VERSION or header.get("mode") != "test"
                or not marker or marker.get("session_offset") != 0 or marker.get("session_start") != 0
                or original.connection.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='campaign_reference'").fetchone() is None):
            raise ValueError("Variant processing requires a completed campaign capture starting at zero.")
        parameters = variant.public_configuration(header["public_config"])
        capture = metadata.get("campaign_capture", {})
        stop = capture.get("effective_stop", capture.get("duration"))
        expected_times = () if stop is None else range(math.floor(stop) + 1)
        # The marker follows the clock of the capture. Reset the numbering and
        # use only public settings for replay. Truth and diagnostics stay in SQL.
        marker = {**marker, "configuration": parameters, "seed": None, "causal_next_number": 1}
        epoch = datetime.fromisoformat(parameters["epoch"].replace("Z", "+00:00"))
        evaluator = GospaEvaluator(MetricConfig(**parameters["metrics"]), epoch)
        effective = {"p": evaluator.metric.p, "c": evaluator.metric.c, "alpha": evaluator.metric.alpha}
        attempt = uuid4().hex
        row = {**asdict(variant), "configuration": parameters, "gospa": effective,
               "status": "running", "attempt": attempt}

        with closing(sqlite3.connect(path, timeout=15)) as database:
            database.executescript(_SCHEMA)
            with database:
                database.execute("BEGIN IMMEDIATE")
                previous = _read_status(database, variant.id)
                if previous and not force and previous["status"] in ("running", "completed"):
                    return previous
                _persist_status(database, row)
            receiver = ReceptionService(parameters, test_mode=True, causal_input=True)
            try:
                started = perf_counter()
                storage = receiver.initialize_replay(parameters, marker=marker, in_memory=True)
                for event in original.causal_events(with_wall_time=True):
                    receiver.replay_event(*event)
                replay_elapsed = perf_counter() - started

                computed = storage.connection
                frame_ids = _receipt_frame_ids(original.connection, computed)
                started = perf_counter()
                rows = list(_metrics(computed, original.connection, evaluator, variant.id, expected_times))
                evaluation_elapsed = perf_counter() - started
                publications = sum(row[2] for row in rows)
                summary = {
                    **row, "status": "completed", "replay_seconds": replay_elapsed,
                    "evaluation_seconds": evaluation_elapsed,
                    "reports": computed.execute("SELECT COUNT(*) FROM reports").fetchone()[0],
                    "pending_reports": computed.execute(
                        "SELECT COUNT(*) FROM reports WHERE status='pending_fusion'").fetchone()[0],
                    "publications": publications,
                    "reference_samples": sum(item[3] for item in rows),
                    "metrics": sum(item[2] and item[3] for item in rows),
                    "absent_publications": len(rows) - publications,
                    "absent_reference": sum(not item[3] for item in rows),
                }
                with database:
                    database.execute("BEGIN IMMEDIATE")
                    current = _read_status(database, variant.id)
                    if current.get("attempt") != attempt:
                        return current
                    for table, columns in (
                        ("variant_reports", "id,source_id,report_id,received_at,track_number,status,data,execution_id"),
                        ("variant_snapshots", "id,time,data"),
                    ):
                        database.execute(f"DELETE FROM {table} WHERE variant_id=?", (variant.id,))
                        compute_table = table.removeprefix("variant_")
                        placeholders = ",".join("?" for _ in range(columns.count(",") + 2))
                        database.executemany(f"INSERT INTO {table}(variant_id,{columns}) VALUES({placeholders})",
                                             ((variant.id, *entry) for entry in
                                              computed.execute(f"SELECT {columns} FROM {compute_table} ORDER BY id")))
                    database.execute("DELETE FROM variant_events WHERE variant_id=?", (variant.id,))
                    database.executemany("INSERT INTO variant_events VALUES(?,?,?,?)",
                                         _variant_events(computed, variant.id, frame_ids))
                    database.execute("DELETE FROM variant_evaluations WHERE variant_id=?", (variant.id,))
                    database.executemany("INSERT INTO variant_evaluations VALUES(?,?,?,?,?,?,?)", rows)
                    _persist_status(database, summary)
                return summary
            except Exception as error:
                failed = {**row, "status": "failed", "error": str(error)}
                with database:
                    database.execute("BEGIN IMMEDIATE")
                    current = _read_status(database, variant.id)
                    if current.get("attempt") != attempt:
                        return current
                    _persist_status(database, failed)
                return failed
            finally:
                receiver.stop()
