"""Progressive SQLite recording and paged, data-only offline playback."""
from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime
import csv
import json
import math
from pathlib import Path
import re
import sqlite3
import threading

from .domain import MetricPoint, ReportRecord, Snapshot, TrackSnapshot, TruthPoint, snapshot_to_dict
from .ais_cadence import AIS_NAVIGATION_STATUSES
from .presentation import EPSILON
from .track_identity import canonical_track_number


RECORDING_FORMAT = "coastal-fusion-recording"
SCHEMA_VERSION = 3
CAUSAL_TAPE_VERSION = 1


def _json(value):
    content = (snapshot_to_dict(value) if isinstance(value, Snapshot) else
               asdict(value) if hasattr(value, "__dataclass_fields__") else value)
    return json.dumps(content,
                      ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _truth_points(points):
    return tuple(TruthPoint(**{**point, "state": tuple(point["state"])}) for point in points)


def snapshot_from_dict(frame):
    tracks = []
    for original in frame["tracks"]:
        value = dict(original)
        value["number"] = canonical_track_number(value["number"])
        for key in ("state", "source_ids", "report_ids"):
            value[key] = tuple(value[key])
        value["covariance"] = tuple(tuple(row) for row in value["covariance"])
        if "kinematic_source_origins" in value:
            value["kinematic_source_origins"] = tuple(tuple(row) for row in value["kinematic_source_origins"])
        tracks.append(TrackSnapshot(**value))
    truth = _truth_points(frame.get("truth", []))
    return Snapshot(frame["time"], tuple(tracks), truth, MetricPoint(**frame["metrics"]), frame.get("last_processed_at"), frame.get("execution_id"), frame.get("local_time"))


def report_from_dict(value):
    value = dict(value)
    value["track_number"] = canonical_track_number(value.get("track_number"))
    value["values"] = tuple(value.get("values", ()))
    for field in ("velocity_enu", "velocity_std_enu"):
        if value.get(field) is not None:
            value[field] = tuple(value[field])
    return ReportRecord(**value)


def position_incorporations(connection, track_number=None):
    """Read compact source origins from actual filter incorporations."""
    where = " AND track_number=?" if track_number is not None else ""
    query = """SELECT json_extract(data,'$.incorporated_at'),track_number,
               json_extract(data,'$.kind'),MAX(json_extract(data,'$.observed_at'))
               FROM reports WHERE status='incorporated' AND track_number IS NOT NULL
               AND json_extract(data,'$.kind') IN ('radar','ais')
               AND json_extract(data,'$.association') IN
                   ('new_candidate','candidate_update','confirmed_update')
               AND json_extract(data,'$.incorporated_at') IS NOT NULL
               AND json_extract(data,'$.observed_at') IS NOT NULL"""+where+"""
               GROUP BY json_extract(data,'$.incorporated_at'),track_number,
                        json_extract(data,'$.kind')
               ORDER BY json_extract(data,'$.incorporated_at'),track_number,
                        json_extract(data,'$.kind')"""
    values = () if track_number is None else (track_number,)
    return list(connection.execute(query, values))


def age_boundaries(connection):
    query = """SELECT time,json_extract(data,'$.kind'),json_extract(data,'$.track_number'),
               json_extract(data,'$.previous_context_closed') FROM events
               WHERE json_extract(data,'$.kind') IN ('track_expired','execution_started') ORDER BY time,id"""
    return [(time, canonical_track_number(number) if kind == "track_expired" else None)
            for time, kind, number, reset in connection.execute(query)
            if time is not None and (kind == "track_expired" or reset)]


class RecordingStore:
    """All incoming bytes and decisions go to disk; no result history is cached."""
    def __init__(self, path, configuration, session_id):
        self.path = None if path is None else Path(path).resolve()
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.execution_id = None
        self.connection = sqlite3.connect(self.path or ":memory:", timeout=15, check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS frames(id INTEGER PRIMARY KEY, source_id TEXT, content TEXT,
                received_at REAL, wall_received REAL, direction TEXT, payload BLOB NOT NULL, execution_id TEXT);
            CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, source_id TEXT, report_id TEXT,
                received_at REAL, track_number TEXT, status TEXT, data TEXT NOT NULL, execution_id TEXT);
            CREATE INDEX IF NOT EXISTS reports_id ON reports(report_id);
            CREATE INDEX IF NOT EXISTS reports_track ON reports(track_number,id);
            CREATE INDEX IF NOT EXISTS reports_status ON reports(status,id);
            CREATE TABLE IF NOT EXISTS seen_reports(execution_id TEXT,source_id TEXT,report_id TEXT,PRIMARY KEY(execution_id,source_id,report_id));
            CREATE TABLE IF NOT EXISTS snapshots(id INTEGER PRIMARY KEY,time REAL UNIQUE NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,time REAL,data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_kind ON events(json_extract(data,'$.kind'),id);
            CREATE TABLE IF NOT EXISTS evaluations(time REAL PRIMARY KEY,truth TEXT NOT NULL,metrics TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS executions(id TEXT PRIMARY KEY,number INTEGER UNIQUE NOT NULL,data TEXT NOT NULL);
        """)
        self.set_metadata("format", RECORDING_FORMAT)
        self.set_metadata("schema_version", SCHEMA_VERSION)
        self.set_metadata("session_id", session_id)
        self.set_metadata("configuration", configuration)
        self.set_metadata("state", "running")

    def set_metadata(self, key, value):
        if self.connection is None:
            return
        with self.lock, self.connection:
            self.connection.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, _json(value)))

    def write_frame(self, source_id, content, received_at, wall_received, payload, direction="source_to_receiver"):
        if self.connection is None:
            return
        with self.lock, self.connection:
            cursor = self.connection.execute("INSERT INTO frames(source_id,content,received_at,wall_received,direction,payload,execution_id) VALUES(?,?,?,?,?,?,?)",
                (source_id, content, received_at, wall_received, direction, payload, self.execution_id))
            return cursor.lastrowid

    def start_causal_capture(self, mode, configuration, *, marker=None):
        """Store the effective start context before recording any input events."""
        with self.lock, self.connection:
            self.connection.execute("""CREATE TABLE IF NOT EXISTS causal_tape(
                id INTEGER PRIMARY KEY, time REAL NOT NULL, kind TEXT NOT NULL,
                connection_id TEXT, frame_id INTEGER REFERENCES frames(id), payload BLOB)""")
            self.connection.execute("INSERT INTO metadata VALUES(?,?)", ("causal_replay", _json({
                "version": CAUSAL_TAPE_VERSION, "mode": mode, "public_config": configuration, "marker": marker,
            })))

    def configure_idle_causal_capture(self, configuration):
        """Set the public frame before any complete wire input is recorded."""
        encoded = _json(configuration)
        with self.lock, self.connection:
            if self.connection.execute("SELECT EXISTS(SELECT 1 FROM frames)").fetchone()[0]:
                raise ValueError("A capture with recorded inputs cannot change its coordinate frame.")
            if self.connection.execute("""UPDATE metadata
                SET data=json_set(data,'$.public_config',json(?)) WHERE key='causal_replay'""",
                                       (encoded,)).rowcount != 1:
                raise ValueError("The capture has no causal input context.")
            self.connection.execute("UPDATE metadata SET data=? WHERE key='configuration'", (encoded,))

    def write_causal_event(self, time, kind, connection_id=None, payload=None, *, frame_id=None):
        """Persist the applied order; reuse the wire BLOB when already recorded."""
        with self.lock, self.connection:
            self.connection.execute(
                "INSERT INTO causal_tape(time,kind,connection_id,frame_id,payload) VALUES(?,?,?,?,?)",
                (float(time), kind, connection_id, frame_id, payload if frame_id is None else None))

    def claim_report(self, source_id, report_id):
        if self.connection is None:
            return False
        with self.lock, self.connection:
            cursor = self.connection.execute("INSERT OR IGNORE INTO seen_reports VALUES(?,?,?)", (self.execution_id or "", source_id, report_id))
            return cursor.rowcount == 1

    def add_report(self, record):
        if self.connection is None:
            return record
        with self.lock, self.connection:
            cursor = self.connection.execute("INSERT INTO reports(source_id,report_id,received_at,track_number,status,data,execution_id) VALUES(?,?,?,?,?,?,?)",
                (record.source_id, record.report_id, record.received_at, record.track_number, record.status, _json(record), record.execution_id))
            record._recording_id = cursor.lastrowid
        return record

    def update_report(self, record):
        if self.connection is None:
            return
        with self.lock, self.connection:
            self.connection.execute("UPDATE reports SET track_number=?,status=?,data=? WHERE id=?",
                (record.track_number, record.status, _json(record), record._recording_id))

    def write_snapshot(self, snapshot):
        if self.connection is None:
            return
        with self.lock, self.connection:
            self.connection.execute("INSERT INTO snapshots(time,data) VALUES(?,?)", (snapshot.time, _json(snapshot)))

    def write_event(self, event):
        if self.connection is None:
            return
        with self.lock, self.connection:
            self.connection.execute("INSERT INTO events(time,data) VALUES(?,?)", (event.get("time"), _json(event)))

    def write_execution(self, marker):
        if self.connection is None:
            return
        with self.lock, self.connection:
            row = self.connection.execute("SELECT data FROM executions WHERE id=?", (marker["id"],)).fetchone()
            if row is not None:
                previous = json.loads(row[0])
                if "vessels" in previous.get("configuration", {}) and "vessels" not in marker.get("configuration", {}):
                    marker = {**marker, "configuration": previous["configuration"], "options": previous.get("options", {})}
                if marker.get("seed") is None and previous.get("seed") is not None:
                    marker = {**marker, "seed": previous["seed"]}
            self.connection.execute("INSERT OR REPLACE INTO executions VALUES(?,?,?)", (marker["id"], marker["number"], _json(marker)))

    def flush(self):
        with self.lock:
            if self.connection is not None:
                self.connection.commit()

    def close(self, state="completed"):
        with self.lock:
            if self.connection is not None:
                self.set_metadata("state", state)
                self.connection.execute("PRAGMA wal_checkpoint(PASSIVE)")
                self.connection.close()
                self.connection = None


class EvaluationWriter:
    """Optional truth/metric sink. It has no access to the receiver or tracker."""
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.connection = sqlite3.connect(self.path, timeout=15, check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.lock = threading.RLock()

    def update_evaluation(self, time, truth, metrics):
        points = [asdict(point) if hasattr(point, "__dataclass_fields__") else point for point in truth]
        with self.lock, self.connection:
            self.connection.execute("INSERT OR REPLACE INTO evaluations VALUES(?,?,?)", (float(time), _json(points), _json(metrics)))

    def set_metadata(self, key, value):
        with self.lock, self.connection:
            self.connection.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, _json(value)))

    def write_event(self, event):
        with self.lock, self.connection:
            self.connection.execute("INSERT INTO events(time,data) VALUES(?,?)", (event.get("time"), _json(event)))

    def update_execution(self, execution_id, **fields):
        with self.lock, self.connection:
            row = self.connection.execute("SELECT data FROM executions WHERE id=?", (execution_id,)).fetchone()
            if row is not None:
                marker = {**json.loads(row[0]), **fields}
                self.connection.execute("UPDATE executions SET data=? WHERE id=?", (_json(marker), execution_id))

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None


class RecordingReader:
    def __init__(self, path, *, variant=None, immutable=False):
        """Only opt into immutable mode for a known closed, checkpointed archive."""
        self.path = Path(path).resolve()
        uri = self.path.as_uri()+"?mode=ro"
        if immutable:
            if any(self.path.with_name(self.path.name + suffix).exists() for suffix in ("-wal", "-journal")):
                raise ValueError("An archived recording must have no outstanding SQLite journal.")
            # Reading an archived WAL-mode file must not create -shm or -wal.
            uri += "&immutable=1"
        self.connection = sqlite3.connect(uri, uri=True, timeout=15, check_same_thread=False)
        self.variant = None
        self._selected_variant = None
        try:
            metadata = self.metadata
            if metadata.get("format") != RECORDING_FORMAT or metadata.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("Unsupported recording format.")
            if variant is not False:
                self._select_variant(variant)
            self._live_reference = self.connection.execute(
                "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='live_reference'").fetchone() is not None
        except (KeyError, TypeError, AttributeError) as error:
            self.connection.close()
            raise ValueError("Invalid recording metadata.") from error
        except Exception:
            self.connection.close()
            raise

    def variants(self):
        """List campaign variants, including incomplete and failed attempts."""
        if self.connection.execute("SELECT 1 FROM sqlite_schema WHERE name='campaign_variants'").fetchone() is None:
            return []
        variants = []
        for identifier, data in self.connection.execute("SELECT id,data FROM campaign_variants ORDER BY rowid"):
            record = json.loads(data)
            if not isinstance(record, dict) or not identifier or record.get("id") != identifier:
                raise ValueError("Invalid campaign variant identifier.")
            variants.append(record)
        return variants

    def _select_variant(self, variant):
        candidates = [row for row in self.variants() if row['status'] == 'completed']
        if variant is None and not candidates:
            return
        selected = next((row for row in candidates if variant is None or row['id'] == variant), None)
        if selected is None:
            raise ValueError("The requested campaign variant is not complete.")
        self.variant, self._selected_variant = selected['id'], selected
        # Connection-local views let the existing Analysis queries keep their
        # schema while selecting a variant in a read-only recording. Shared
        # frames, executions and reference rows remain in the main database.
        self.connection.execute("CREATE TEMP TABLE campaign_selection(id TEXT NOT NULL)")
        self.connection.execute("INSERT INTO campaign_selection VALUES (?)", (self.variant,))
        self.connection.executescript("""
            CREATE TEMP VIEW reports AS
                SELECT id,source_id,report_id,received_at,track_number,status,data,execution_id
                FROM main.variant_reports WHERE variant_id=(SELECT id FROM campaign_selection);
            CREATE TEMP VIEW snapshots AS
                SELECT id,time,data FROM main.variant_snapshots WHERE variant_id=(SELECT id FROM campaign_selection);
            CREATE TEMP VIEW events AS
                SELECT id,time,data FROM main.variant_events WHERE variant_id=(SELECT id FROM campaign_selection);
            CREATE TEMP VIEW evaluations AS
                SELECT e.time,r.truth,e.metrics FROM main.variant_evaluations e
                JOIN main.campaign_reference r ON r.time=e.time
                WHERE e.variant_id=(SELECT id FROM campaign_selection) AND e.publication=1;
        """)

    def iter_variant_metrics(self):
        """Stream comparison rows, preserving missing publications and reference."""
        if not self.variants():
            return
        query = """SELECT variant_id,time,metrics,aoi,availability FROM variant_evaluations
                   JOIN campaign_variants ON campaign_variants.id=variant_id
                   WHERE json_extract(campaign_variants.data,'$.status')='completed'
                   ORDER BY campaign_variants.rowid,time"""
        for variant, stamp, data, aoi, availability in self.connection.execute(query):
            metrics = json.loads(data) if data is not None else {}
            yield (variant, stamp, metrics.get('gospa'), metrics.get('localisation'), metrics.get('missed'),
                   metrics.get('false'), json.loads(aoi), json.loads(availability))

    @property
    def metadata(self):
        values = {key: json.loads(data) for key, data in self.connection.execute("SELECT key,data FROM metadata")}
        if self._selected_variant is not None:
            values.update(configuration=self._selected_variant['configuration'], campaign_variant=self._selected_variant)
        return values

    @property
    def configuration(self):
        return self.metadata["configuration"]

    def causal_events(self, *, with_wall_time=False):
        """Yield the input transcript without reading stored tracking outcomes."""
        capture = self.metadata.get("causal_replay")
        if not isinstance(capture, dict) or capture.get("version") != CAUSAL_TAPE_VERSION:
            raise ValueError("This recording has no supported causal input tape.")
        query = """SELECT tape.time,tape.kind,tape.connection_id,COALESCE(tape.payload,frames.payload),frames.wall_received
                   FROM causal_tape tape LEFT JOIN frames ON frames.id=tape.frame_id ORDER BY tape.id"""
        for time, kind, connection_id, payload, wall_time in self.connection.execute(query):
            if kind == "frame" and payload is None:
                raise ValueError("The causal input tape references a missing SAPIENT frame.")
            event = (time, kind, connection_id, payload)
            yield (*event, wall_time) if with_wall_time else event

    def executions(self):
        """Internal world boundaries; normal reception can contain source restarts."""
        rows = [json.loads(row[0]) for row in self.connection.execute("SELECT data FROM executions ORDER BY number")]
        if self._selected_variant is not None:
            configuration = self._selected_variant['configuration']
            for row in rows:
                for key in ('temporal_mode', 'cycle_interval', 'data_group_wait', 'fusion_start', 'fusion_period', 'metrics'):
                    row['configuration'][key] = configuration[key]
        return rows

    def execution_at(self, timestamp):
        eligible = [item for item in self.executions() if item["session_start"] <= timestamp + 1e-9
                    and (item["session_end"] is None or timestamp <= item["session_end"] + 1e-9)]
        return eligible[-1] if eligible else None

    def configuration_at(self, timestamp):
        execution = self.execution_at(timestamp)
        if execution is None:
            # Coasting belongs to the last world's geometry, while remaining
            # visibly outside the completed execution's own metric interval.
            previous = [item for item in self.executions() if item["session_start"] <= timestamp+1e-9]
            execution = previous[-1] if previous else None
        return execution["configuration"] if execution else self.configuration

    @property
    def snapshot_count(self):
        return self.connection.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]

    @property
    def has_recorded_reference(self):
        """Whether at least one selectable publication has a reference sample."""
        if self.connection.execute(
                "SELECT 1 FROM evaluations JOIN snapshots USING(time) LIMIT 1").fetchone() is not None:
            return True
        if self._live_reference and self.connection.execute(
                "SELECT 1 FROM live_reference JOIN snapshots USING(time) LIMIT 1").fetchone() is not None:
            return True
        return self.connection.execute("""SELECT 1 FROM snapshots
            WHERE json_extract(data,'$.metrics.truth_count') IS NOT NULL
            OR json_array_length(data,'$.truth')>0 LIMIT 1""").fetchone() is not None

    @property
    def report_count(self):
        return self.connection.execute("SELECT COUNT(*) FROM reports").fetchone()[0]

    @property
    def last_time(self):
        return self.connection.execute("SELECT MAX(time) FROM snapshots").fetchone()[0]

    def times(self, offset=0, limit=2000):
        return [row[0] for row in self.connection.execute("SELECT time FROM snapshots ORDER BY id LIMIT ? OFFSET ?", (int(limit), int(offset)))]

    def snapshot(self, index, *, include_live_reference=True):
        if not 0 <= index < self.snapshot_count:
            raise IndexError("Snapshot index is outside the recording.")
        row = self.connection.execute("SELECT time,data FROM snapshots WHERE id=?", (int(index)+1,)).fetchone()
        frame = snapshot_from_dict(json.loads(row[1]))
        evaluation = self.connection.execute("SELECT truth,metrics FROM evaluations WHERE time=?", (row[0],)).fetchone()
        if evaluation is not None:
            truth = _truth_points(json.loads(evaluation[0]))
            frame = replace(frame, truth=truth, metrics=MetricPoint(**json.loads(evaluation[1])))
        elif include_live_reference and self._live_reference:
            reference = self.connection.execute("SELECT truth FROM live_reference WHERE time=?", (row[0],)).fetchone()
            if reference is not None:
                truth = _truth_points(json.loads(reference[0]))
                frame = replace(frame, truth=truth, metrics=replace(frame.metrics, truth_count=len(truth)))
        return frame

    def iter_analysis_snapshots(self, *, start=None, end=None):
        """One ordered scan of the selected variant, with the same overlay as snapshot().

        Time bounds are inclusive. In particular, empty reference arrays are
        different from absent rows. Missing publications are not synthesised.
        """
        clauses, values = [], []
        for condition, bound in (("s.time>=?", start), ("s.time<=?", end)):
            if bound is not None:
                if not math.isfinite(bound):
                    raise ValueError("Invalid publication time.")
                clauses.append(condition)
                values.append(bound)
        if start is not None and end is not None and start > end:
            raise ValueError("Reversed query interval.")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        live_join = "LEFT JOIN live_reference r ON r.time=s.time" if self._live_reference else ""
        live_column = "r.truth" if self._live_reference else "NULL"
        order = "s.time" if clauses else "s.id"
        query = f"""SELECT s.id,s.time,s.data,e.truth,e.metrics,{live_column}
                    FROM snapshots s LEFT JOIN evaluations e ON e.time=s.time
                    {live_join}{where} ORDER BY {order}"""
        previous = -math.inf
        for index, row in enumerate(self.connection.execute(query, values), start=1):
            identifier, stamp, data, truth, metrics, live = row
            if not clauses and identifier != index:
                raise ValueError("Invalid publication index.")
            if not isinstance(stamp, (int, float)) or not math.isfinite(stamp) or stamp <= previous:
                raise ValueError("Invalid publication time.")
            previous = stamp
            try:
                frame = snapshot_from_dict(json.loads(data))
                if frame.time != stamp:
                    raise ValueError("Invalid publication time.")
                if truth is not None:
                    frame = replace(frame, truth=_truth_points(json.loads(truth)),
                                    metrics=MetricPoint(**json.loads(metrics)))
                elif live is not None:
                    points = _truth_points(json.loads(live))
                    frame = replace(frame, truth=points, metrics=replace(frame.metrics, truth_count=len(points)))
            except (TypeError, KeyError, IndexError, AttributeError, ValueError) as error:
                raise ValueError(f"Invalid publication {identifier}: {error}") from error
            yield frame

    def validate_for_analysis(self, *, control=None):
        """Check the selected playback source in one read transaction before switching.

        This intentionally does not run when opening a tape for reception/replay.
        It validates the saved display inputs, never recomputes their metrics.
        """
        from .analysis_contracts import WorkControl
        from .config import ScenarioConfig

        def check_config(data):
            if not isinstance(data, dict):
                raise ValueError("Invalid recording configuration.")
            ScenarioConfig.from_dict({"sensors": [], "vessels": [], **data})

        control = control or WorkControl()
        control.checkpoint(stage="validate")
        db = self.connection
        db.execute("SAVEPOINT analysis_validation")
        db.set_progress_handler(lambda: int(control.cancelled), 2000)
        try:
            metadata = self.metadata
            empty_interruption = (metadata.get("state") == "interrupted" and metadata["session_id"] is None
                                  and not self.snapshot_count)
            if not metadata.get("state") or (not metadata.get("session_id") and not empty_interruption):
                raise ValueError("Invalid recording metadata.")
            check_config(metadata.get("configuration"))
            for item in self.executions():
                start, end = item["session_start"], item["session_end"]
                if (not item["id"] or not math.isfinite(start)
                        or end is not None and (not math.isfinite(end) or end < start)):
                    raise ValueError("Invalid recording execution.")
                check_config(item["configuration"])
            # Validate the columns used by paged/metadata queries even when empty.
            db.execute("SELECT id,source_id,content,direction,payload FROM frames LIMIT 0")
            db.execute("SELECT id,source_id,report_id,received_at,track_number,status,data,execution_id FROM reports LIMIT 0")
            db.execute("SELECT id,time,data FROM events LIMIT 0")
            count = self.snapshot_count
            total = count + self.report_count + self.event_total
            executions = {}
            has_gospa = has_reference = False
            done = 0
            control.checkpoint(done, total, "validate")
            for frame in self.iter_analysis_snapshots():
                executions[frame.execution_id] = None
                has_gospa |= frame.metrics.gospa is not None
                has_reference |= frame.metrics.truth_count is not None or bool(frame.truth)
                for item in (*frame.tracks, *frame.truth):
                    if len(item.state) != 4 or not all(map(math.isfinite, item.state)):
                        raise ValueError("Invalid recorded state vector.")
                if (len(set(t.number for t in frame.tracks)) != len(frame.tracks)
                        or any(not t.number for t in frame.tracks)
                        or len(set(t.truth_id for t in frame.truth)) != len(frame.truth)):
                    raise ValueError("Invalid or duplicate recorded identifier.")
                metrics = frame.metrics
                values = (metrics.gospa, metrics.localisation, metrics.missed, metrics.false)
                if any(v is not None and not math.isfinite(v) for v in values):
                    raise ValueError("Invalid recorded metric.")
                for track in frame.tracks:
                    ages = (track.position_aoi, track.identity_aoi, track.classification_aoi)
                    if any(age is not None and not math.isfinite(age) for age in ages):
                        raise ValueError("Invalid recorded age.")
                done += 1
                control.checkpoint(done, total, "validate")
            for data, in db.execute("SELECT data FROM reports"):
                record = report_from_dict(json.loads(data))
                times = (record.observed_at, record.received_at, record.incorporated_at, record.decision_at)
                if any(v is not None and not math.isfinite(v) for v in times):
                    raise ValueError("Invalid recorded report time.")
                done += 1
                control.checkpoint(done, total, "validate")
            for data, in db.execute("SELECT data FROM events"):
                event = json.loads(data)
                if not isinstance(event, dict) or event.get("time") is not None and not math.isfinite(event["time"]):
                    raise ValueError("Invalid recorded event.")
                canonical_track_number(event.get("track_number"))
                done += 1
                control.checkpoint(done, total, "validate")
            self.analysis_executions = tuple(executions)
            self.analysis_has_gospa = has_gospa
            self.analysis_has_reference = has_reference
            return count
        except sqlite3.Error:
            if control.cancelled:
                control.checkpoint()
            raise
        except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError) as error:
            raise ValueError(f"Invalid recording data: {error}") from error
        finally:
            db.set_progress_handler(None, 0)
            db.execute("RELEASE analysis_validation")

    @staticmethod
    def _report_selection(track_number=None, source_id=None, status=None, execution_id=None, category=None):
        """A received/processed report is not necessarily associated with a track."""
        clauses, values = [], []
        for column, value in (("track_number", track_number), ("source_id", source_id), ("status", status)):
            if value is not None:
                clauses.append(column+"=?")
                values.append(value)
        if execution_id is not None:
            clauses.append("execution_id=?")
            values.append(execution_id)
        categories = {
            "associated": "status='incorporated' AND track_number IS NOT NULL",
            "unassociated": "status='incorporated' AND track_number IS NULL",
            "rejected": "(status LIKE 'rejected%' OR status IN ('execution_ended_unprocessed','interrupted_unprocessed'))",
            "pending": "status='pending_fusion'",
            "duplicate": "status='duplicate'",
            "incorporated": "status='incorporated'",
        }
        if category not in (None, "all"):
            if category not in categories:
                raise ValueError("Unknown report category.")
            clauses.append("("+categories[category]+")")
        where = " WHERE "+" AND ".join(clauses) if clauses else ""
        return where, values

    def reports(self, limit=200, track_number=None, offset=0, source_id=None, status=None, execution_id=None, category=None):
        where, values = self._report_selection(track_number, source_id, status, execution_id, category)
        query = "SELECT data FROM reports"+where+" ORDER BY id LIMIT ? OFFSET ?"
        return [report_from_dict(json.loads(row[0])) for row in self.connection.execute(query, (*values, int(limit), int(offset)))]

    def report_total(self, track_number=None, source_id=None, status=None, execution_id=None, category=None):
        where, values = self._report_selection(track_number, source_id, status, execution_id, category)
        return self.connection.execute("SELECT COUNT(*) FROM reports"+where, values).fetchone()[0]

    def source_report_updates(self, source_id, cutoff, execution_id=None, *, since=None):
        """Return received rows whose visibility or processing changed at the cursor."""
        where, values = self._report_selection(source_id=source_id, execution_id=execution_id)
        query = "SELECT id,data FROM reports" + where + " AND received_at<=?"
        values.append(cutoff + EPSILON)
        if since is not None:
            low, high = min(cutoff, since) - EPSILON, max(cutoff, since) + EPSILON
            clocks = ("sent_at", "incorporated_at", "decision_at")
            changes = [f"json_extract(data,'$.{clock}') BETWEEN ? AND ?" for clock in clocks]
            query += " AND (received_at>=? OR " + " OR ".join(changes) + ")"
            values.extend((low, *((low, high) * len(clocks))))
        return [(identifier, report_from_dict(json.loads(data)))
                for identifier, data in self.connection.execute(query, values)]

    def source_receipt_rejections(self, source_id, cutoff, execution_id=None, *, since=None):
        """Read wire evidence for technical rejections outside the reports table."""
        if since is not None and since > cutoff + EPSILON:
            return (), ()
        lower = float("-inf") if since is None else since - EPSILON
        upper = cutoff + EPSILON
        events = []
        query = """
            SELECT event.data,
                CASE WHEN json_extract(event.data,'$.frame_id') IS NULL THEN
                    (SELECT json_extract(start.data,'$.execution_id')
                     FROM events start
                     WHERE json_extract(start.data,'$.kind')='execution_started' AND start.id<event.id
                     ORDER BY start.id DESC LIMIT 1)
                END
            FROM events event WHERE event.time BETWEEN ? AND ?
                AND json_extract(event.data,'$.kind') IN ('duplicate_report_received','rejected_message')
                AND json_extract(event.data,'$.source_id')=?
            ORDER BY event.id"""
        for data, execution in self.connection.execute(query, (lower, upper, source_id)):
            event = json.loads(data)
            event.setdefault("execution_id", execution)
            events.append(event)
        if not events:
            return (), ()
        times = json.dumps(sorted({event["time"] for event in events}))
        query = """SELECT id,received_at,wall_received,payload,execution_id FROM frames
                   WHERE source_id=? AND received_at IN (SELECT value FROM json_each(?))
                     AND direction='source_to_receiver' AND content='detection_report'"""
        values = [source_id, times]
        if execution_id is not None:
            query += " AND execution_id=?"
            values.append(execution_id)
        return events, list(self.connection.execute(query + " ORDER BY id", values))

    @property
    def event_total(self):
        return self.event_count()

    @staticmethod
    def _event_selection(event_type):
        if event_type is None:
            return "", ()
        if event_type == "reference":
            return " WHERE COALESCE(json_extract(data,'$.event'),json_extract(data,'$.kind'),'')=?", ("reference",)
        if event_type == "other":
            return " WHERE COALESCE(json_extract(data,'$.event'),json_extract(data,'$.kind'),'')<>?", ("reference",)
        raise ValueError("Unknown event category.")

    def event_count(self, event_type=None):
        where, values = self._event_selection(event_type)
        return self.connection.execute("SELECT COUNT(*) FROM events"+where, values).fetchone()[0]

    def historical_track_numbers(self):
        """Discover the whole recorded history without hydrating every snapshot."""
        query = """SELECT track_number AS number FROM reports WHERE track_number IS NOT NULL
                   UNION SELECT json_extract(t.value,'$.number') AS number
                   FROM snapshots s,json_each(s.data,'$.tracks') t ORDER BY number"""
        return [canonical_track_number(row[0]) for row in self.connection.execute(query) if row[0] is not None]

    def source_names(self):
        """Names from recorded public context; never fabricate a sensor for system events."""
        names = {}
        for config in [self.configuration, *(item.get("configuration", {}) for item in self.executions())]:
            for source in config.get("sensors", []):
                identifier = source.get("node_id") or source.get("source_id")
                if identifier and source.get("name"):
                    names[identifier] = source["name"]
        # A source can register a name that differs from the prepared inventory.
        # Prefer received names only when the corresponding recorded ACK accepted
        # that registration; merely finding text in an invalid frame is not enough.
        from google.protobuf.message import DecodeError
        from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage
        query = """SELECT r.source_id,r.payload,
                   (SELECT a.payload FROM frames a WHERE a.id>r.id AND a.source_id=r.source_id
                    AND a.content='registration_ack' AND a.direction='receiver_to_source' ORDER BY a.id LIMIT 1)
                   FROM frames r WHERE r.content='registration' AND r.direction='source_to_receiver' ORDER BY r.id"""
        for source, payload, acknowledgement in self.connection.execute(query):
            if acknowledgement is None:
                continue
            try:
                message = SapientMessage.FromString(payload)
                ack = SapientMessage.FromString(acknowledgement)
            except DecodeError:
                continue
            if (ack.WhichOneof("content") == "registration_ack" and ack.registration_ack.acceptance
                    and ack.destination_id == source and message.node_id == source
                    and message.WhichOneof("content") == "registration" and message.registration.name):
                names[source] = message.registration.name
        return names

    def iter_publications(self):
        """Stream stored public data for display reconstruction; no tracking is rerun."""
        for (data,) in self.connection.execute("SELECT data FROM snapshots ORDER BY id"):
            yield json.loads(data)

    def kinematic_updates(self, track_number=None):
        """Compact per-cycle source origins from actual filter incorporations.

        Status plus the recorded association action are both required: an AIS
        duplicate can retain a track number without updating its position.
        Ambiguous/unassociated EO/IR reports are not position evidence either.
        SQLite groups the stored updates without loading the complete report
        history into Analysis or rerunning the tracker.
        """
        return position_incorporations(self.connection, track_number)

    def aoi_boundaries(self):
        return age_boundaries(self.connection)

    def publication_metric_details(self):
        """Cache exact recorded components for cursor reads without UI SQL."""
        live_join = "LEFT JOIN live_reference r ON r.time=s.time" if self._live_reference else ""
        live_match = "r.time IS NOT NULL OR" if self._live_reference else ""
        query = f"""SELECT s.time,
                   json_extract(COALESCE(e.metrics,json_extract(s.data,'$.metrics')),'$.gospa'),
                   json_extract(COALESCE(e.metrics,json_extract(s.data,'$.metrics')),'$.localisation'),
                   json_extract(COALESCE(e.metrics,json_extract(s.data,'$.metrics')),'$.missed'),
                   json_extract(COALESCE(e.metrics,json_extract(s.data,'$.metrics')),'$.false'),
                   json_extract(s.data,'$.execution_id'),
                   ({live_match} e.time IS NOT NULL
                    OR json_extract(s.data,'$.metrics.truth_count') IS NOT NULL
                    OR COALESCE(json_array_length(s.data,'$.truth'),0)>0) FROM snapshots s
                   LEFT JOIN evaluations e ON e.time=s.time {live_join} ORDER BY s.id"""
        orders, rows = {}, []
        for stamp, total, localisation, missed, false, execution, has_reference in self.connection.execute(query):
            if execution not in orders:
                orders[execution] = self.configuration_at(stamp).get('metrics', {}).get('p', 2)
            rows.append(dict(time=stamp, gospa=total, localisation=localisation,
                             missed=missed, false=false, execution_id=execution, p=orders[execution],
                             reference_available=bool(has_reference)))
        return rows

    def report(self, report_id, execution_id=None):
        if execution_id is not None:
            row = self.connection.execute("SELECT data FROM reports WHERE report_id=? AND execution_id=? ORDER BY id DESC LIMIT 1", (report_id, execution_id)).fetchone()
        else:
            row = self.connection.execute("SELECT data FROM reports WHERE report_id=? ORDER BY id DESC LIMIT 1", (report_id,)).fetchone()
        return None if row is None else report_from_dict(json.loads(row[0]))

    def unevaluated_snapshots(self, execution_id, since=0.0, limit=2000):
        """Private evaluator helper: public estimates with no reference attached."""
        query = """SELECT s.data FROM snapshots s LEFT JOIN evaluations e ON s.time=e.time
                   WHERE e.time IS NULL AND s.time>=? AND json_extract(s.data,'$.execution_id')=?
                   ORDER BY s.time LIMIT ?"""
        return [snapshot_from_dict(json.loads(row[0])) for row in self.connection.execute(query, (float(since), execution_id, int(limit)))]

    def track_contributions_at(self, number, timestamp, *, identity=None, execution_id=None):
        """Read causal evidence for each source, including its reported attributes."""
        query='''WITH eligible AS (
            SELECT id,source_id,report_id,received_at,data,
              json_extract(data,'$.observed_at') AS observed,
              json_extract(data,'$.incorporated_at') AS incorporated,
              (json_extract(data,'$.kind')='eoir' AND COALESCE(json_extract(data,'$.classification'),'')<>'') AS has_class,
              (json_extract(data,'$.kind')='ais' AND json_extract(data,'$.ais_class')='A'
                AND json_extract(data,'$.identity')=:identity
                AND json_extract(data,'$.navigation_status') IN (SELECT value FROM json_each(:navigation))) AS has_navigation
            FROM reports WHERE track_number=:number AND status='incorporated' AND execution_id IS :execution
              AND received_at<=:time AND json_extract(data,'$.observed_at')<=:time
              AND json_extract(data,'$.incorporated_at')<=:time
              AND COALESCE(json_extract(data,'$.sent_at'),received_at)<=:time
              AND COALESCE(json_extract(data,'$.decision_at'),received_at)<=:time
        ), ranked AS (
            SELECT data,has_class,has_navigation,
              ROW_NUMBER() OVER(PARTITION BY source_id ORDER BY observed DESC,id DESC) AS o,
              ROW_NUMBER() OVER(PARTITION BY source_id ORDER BY received_at DESC,id DESC) AS r,
              ROW_NUMBER() OVER(PARTITION BY source_id ORDER BY incorporated DESC,id DESC) AS i,
              ROW_NUMBER() OVER(PARTITION BY source_id ORDER BY has_class DESC,
                                incorporated DESC,received_at DESC,observed DESC,report_id DESC) AS c,
              ROW_NUMBER() OVER(PARTITION BY source_id ORDER BY has_navigation DESC,
                                observed DESC,incorporated DESC,received_at DESC,report_id DESC) AS n
            FROM eligible
        ) SELECT data FROM ranked WHERE o=1 OR r=1 OR i=1 OR (has_class AND c=1) OR (has_navigation AND n=1)'''
        params = dict(number=number, time=float(timestamp), identity=identity, execution=execution_id,
                      navigation=json.dumps(sorted(AIS_NAVIGATION_STATUSES)))
        return [report_from_dict(json.loads(row[0])) for row in self.connection.execute(query, params)]

    def track_ais_class_at(self, number, timestamp, identity, execution_id):
        """Find explicit AIS class evidence for the track's identity at publication."""
        query = """SELECT data FROM reports
                   WHERE track_number=? AND execution_id IS ? AND status='incorporated'
                     AND json_extract(data,'$.kind')='ais' AND json_extract(data,'$.identity') IS ?
                     AND json_extract(data,'$.ais_class') IN ('A','B_SO','B_CS')
                     AND received_at<=? AND json_extract(data,'$.observed_at')<=?
                     AND json_extract(data,'$.incorporated_at')<=?
                     AND COALESCE(json_extract(data,'$.sent_at'),received_at)<=?
                     AND COALESCE(json_extract(data,'$.decision_at'),received_at)<=?
                   ORDER BY json_extract(data,'$.observed_at') DESC,
                            json_extract(data,'$.incorporated_at') DESC, report_id DESC
                   LIMIT 1"""
        row = self.connection.execute(query, (number, execution_id, identity, *([float(timestamp)] * 5))).fetchone()
        return report_from_dict(json.loads(row[0])) if row is not None else None

    def events(self, limit=200, offset=0, event_type=None):
        """Page recorded technical, fusion and optional simulator events."""
        where, values = self._event_selection(event_type)
        rows = [json.loads(row[0]) for row in self.connection.execute(
            "SELECT data FROM events"+where+" ORDER BY id LIMIT ? OFFSET ?", (*values, int(limit), int(offset)))]
        return [{**row, **({"track_number": canonical_track_number(row["track_number"])} if "track_number" in row else {})} for row in rows]

    def map_track_expiries(self, start, end, execution_id):
        """Read expiry events around the replay cursor, plus any older marker still visible."""
        query = """SELECT data FROM events WHERE json_extract(data,'$.kind')='track_expired'
                   AND time<=? AND json_extract(data,'$.execution_id') IS ?
                   AND (time>=? OR time+COALESCE(json_extract(data,'$.visual_lifetime_s'),5)>?)
                   ORDER BY time DESC,id DESC LIMIT 200"""
        events = [json.loads(data) for (data,) in self.connection.execute(query, (end, execution_id, start, end))]
        earlier_positions = []
        published_by_expiry = {}
        for event in events:
            time = event["time"]
            if time > start or end >= time+event.get("visual_lifetime_s", 5):
                continue
            # The previous publication holds the last drawn position. Reading two
            # covers an expiry exactly coinciding with the following publication.
            if time not in published_by_expiry:
                previous = {}
                nearby = self.connection.execute(
                    "SELECT data FROM snapshots WHERE time<=? ORDER BY time DESC LIMIT 2", (time,))
                for (data,) in nearby:
                    frame = snapshot_from_dict(json.loads(data))
                    if frame.execution_id == execution_id:
                        for item in frame.tracks:
                            if item.confirmed:
                                previous.setdefault(item.number, item)
                published_by_expiry[time] = previous
            track = published_by_expiry[time].get(event["track_number"])
            if track is not None:
                earlier_positions.append(track)
        return events, earlier_positions

    def reports_at(self, time, limit=1000):
        """Newest available arrivals, with no decision disclosed before its time."""
        records = []
        execution = self.execution_at(time)
        if execution is None:
            previous = [item for item in self.executions() if item["session_start"] <= time+1e-9]
            execution = previous[-1] if previous else None
        if execution is not None:
            query = "SELECT data FROM reports WHERE received_at<=? AND execution_id=? ORDER BY received_at DESC,id DESC LIMIT ?"
            values = (float(time), execution["id"], int(limit))
        else:
            query = "SELECT data FROM reports WHERE received_at<=? ORDER BY received_at DESC,id DESC LIMIT ?"
            values = (float(time), int(limit))
        for (data,) in self.connection.execute(query, values):
            record = report_from_dict(json.loads(data))
            if record.decision_at is not None and record.decision_at > time+1e-9:
                record = replace(record, status="pending_fusion", decision_at=None, incorporated_at=None,
                                 association="", track_number=None, reason="")
            records.append(record)
        return records

    @property
    def continuity_total(self):
        query = "SELECT COUNT(DISTINCT track_number) FROM reports WHERE track_number IS NOT NULL AND status='incorporated'"
        return self.connection.execute(query).fetchone()[0]

    def continuity_summary(self, limit=None, offset=0):
        """Observed track lifetimes/expiry, not an identity-truth tracking metric."""
        query = """SELECT track_number,COUNT(*),MIN(observed_at),MAX(observed_at),
                   MIN(incorporated_at),MAX(incorporated_at),
                   MIN(CASE WHEN kind IN ('radar','ais') THEN observed_at END),
                   MAX(CASE WHEN kind IN ('radar','ais') THEN observed_at END)
                   FROM (SELECT track_number,json_extract(data,'$.observed_at') AS observed_at,
                         json_extract(data,'$.incorporated_at') AS incorporated_at,
                         json_extract(data,'$.kind') AS kind
                         FROM reports WHERE track_number IS NOT NULL AND status='incorporated')
                   GROUP BY track_number ORDER BY track_number"""
        arguments = ()
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            arguments = (int(limit), int(offset))
        fields = ("track_number", "report_count", "first_observed_at", "last_observed_at",
                  "first_incorporated_at", "last_incorporated_at", "first_kinematic_at", "last_kinematic_at")
        summaries = {row[0]: dict(zip(fields, row)) for row in self.connection.execute(query, arguments)}
        if summaries:
            placeholders = ",".join("?" for _ in summaries)
            expiry = """SELECT json_extract(data,'$.track_number'),MAX(time) FROM events
                        WHERE json_extract(data,'$.kind')='track_expired'
                        AND json_extract(data,'$.track_number') IN ("""+placeholders+") GROUP BY json_extract(data,'$.track_number')"
            for number, timestamp in self.connection.execute(expiry, tuple(summaries)):
                summaries[number]["expired_at"] = timestamp
        return [{**row, "track_number": canonical_track_number(row["track_number"]), "expired_at": row.get("expired_at")} for row in summaries.values()]

    def export(self, directory):
        """Export requested results from one read transaction, without copying SQLite."""
        metadata = self.metadata
        name = metadata.get("recording_name") or metadata.get("session_name") or self.path.stem
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name))
        name = re.sub(r"\s+", "_", name).strip(" ._")[:90] or "Results"
        stem = datetime.now().astimezone().strftime("%Y-%m-%d_%H%M")+"_"+name
        folder, index = Path(directory)/stem, 2
        while folder.exists():
            folder = Path(directory)/(stem+f"_{index}")
            index += 1
        folder.mkdir(parents=True, exist_ok=False)
        self.connection.execute("BEGIN")
        try:
            # The first read fixes the same WAL snapshot for every result file.
            self.metadata
            self._export_data(folder)
        finally:
            self.connection.rollback()
        return folder

    def _export_data(self, folder):
        """Read the established transaction; a live writer cannot split time cuts."""
        metadata = self.metadata
        (folder/"metadata.json").write_text(_json(metadata), encoding="utf-8")
        if isinstance(metadata.get("simulation_configuration"), dict):
            (folder/"simulation_configuration.json").write_text(_json(metadata["simulation_configuration"]), encoding="utf-8")
        (folder/"configuration.json").write_text(_json(self.configuration), encoding="utf-8")
        def write_rows(path, fields, rows):
            with path.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow({key: _json(value) if isinstance(value, (tuple, list, dict)) else value for key, value in row.items()})
        write_rows(folder/"reports.csv", list(ReportRecord.__dataclass_fields__),
                   (json.loads(row[0]) for row in self.connection.execute("SELECT data FROM reports ORDER BY id")))
        write_rows(folder/"metrics.csv", list(MetricPoint.__dataclass_fields__),
                   (asdict(self.snapshot(index).metrics) for index in range(self.snapshot_count)))
        write_rows(folder/"tracks.csv", list(TrackSnapshot.__dataclass_fields__),
                   (asdict(track) for index in range(self.snapshot_count) for track in self.snapshot(index).tracks))
        write_rows(folder/"reference.csv", list(TruthPoint.__dataclass_fields__),
                   (asdict(point) for index in range(self.snapshot_count) for point in self.snapshot(index).truth))
        with (folder/"events.jsonl").open("w", encoding="utf-8") as stream:
            for (data,) in self.connection.execute("SELECT data FROM events ORDER BY id"):
                stream.write(data+"\n")
        return folder

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
