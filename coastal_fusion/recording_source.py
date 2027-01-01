"""Analysis of a fixed schema-3 recording. Never invoke replay or the tracker."""

from contextlib import ExitStack
from hashlib import sha256
import json
import math
from pathlib import Path
import tempfile

from .analysis_contracts import Capability, Publication, Query, Scope, SourceInfo, WorkControl, file_sha256
from .batch_export import AOI_COLUMNS, GOSPA_FIELDS
from .recording import CAUSAL_TAPE_VERSION, RecordingReader, _truth_points


def _sidecar(path, suffix):
    return path.with_name(path.name + suffix)


def _revision(path):
    if _sidecar(path, "-journal").exists():
        raise ValueError("An outstanding rollback journal prevents archived analysis.")
    wal = _sidecar(path, "-wal")
    files = (path, wal) if wal.exists() else (path,)
    revision = []
    for file in files:
        info = file.stat()
        revision.append((file, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    return tuple(revision)


def _isolate(revision, stack, control):
    """SQLite may write SHM even in mode=ro. Copy both files of a WAL archive."""
    original = revision[0][0]
    if len(revision) == 1:
        return original, file_sha256(original, control)
    directory = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="coastal-analysis-")))
    digests = []
    for path, _, _, size, _ in revision:
        digest = sha256()
        with path.open("rb") as stream, (directory / path.name).open("xb") as target:
            while block := stream.read(1024 * 1024):
                target.write(block)
                digest.update(block)
                control.checkpoint(stream.tell(), size, "copy")
        digests.append(digest.digest())
    # A previous read-only connection can leave an empty WAL behind. Its
    # existence matters for isolation, but it contains no additional data.
    digest = digests[0].hex() if revision[1][3] == 0 else sha256(b"sqlite-wal-v1" + b"".join(digests)).hexdigest()
    return directory / original.name, digest


class RecordingSource:
    """One selected variant, all executions, one connection per concurrent scan."""

    def __init__(self, path, *, variant=None, control=None):
        self.path = Path(path).resolve()
        control = control or WorkControl()
        control.checkpoint(stage="metadata")
        self._revision = _revision(self.path)
        with ExitStack() as stack:
            self.read_path, digest = _isolate(self._revision, stack, control)
            self.immutable = self.read_path == self.path
            self.check_revision()
            self.reader = stack.enter_context(RecordingReader(self.read_path, variant=variant,
                                                              immutable=self.immutable))
            self.count = self.reader.validate_for_analysis(control=control)
            self._describe(digest)
            if self.reader.variant is not None or self._reference_only:
                # The grid carries information absent from playback snapshots,
                # in particular missing publications and availability flags.
                rows = (self._references(self.reader, Query(), control) if self._reference_only else
                        self._grid(self.reader, Query(), control, validate=True))
                for _ in rows:
                    pass
            self.check_revision()
            self._stack = stack.pop_all()

    def check_revision(self):
        if _revision(self.path) != self._revision:
            raise ValueError("The recording changed during analysis. Reload the files.")

    def _describe(self, digest):
        reader = self.reader
        meta = reader.metadata
        marker = meta.get("campaign_capture", {})
        self._stop = marker.get("effective_stop")
        variant = meta.get("campaign_variant", {})
        default = meta["configuration"]
        self.variant_statuses = tuple((v["id"], v["status"]) for v in reader.variants())
        executions = {row["id"]: row for row in reader.executions()}
        self._scopes = {}
        self._parameters = {}
        identifiers = reader.analysis_executions or tuple(executions) or (None,)
        for identifier in identifiers:
            execution = executions.get(identifier, {})
            cfg = execution.get("configuration", default)
            scope = Scope(digest, execution.get("scenario_name") or marker.get("scenario") or cfg.get("name"),
                          marker.get("condition"), marker.get("seed", execution.get("seed", cfg.get("seed"))),
                          reader.variant, variant.get("policy", cfg.get("temporal_mode")), identifier)
            self._scopes[identifier] = scope
            self._parameters[scope] = dict(variant.get("gospa", cfg.get("metrics", {})))
        capabilities = set()
        if self.count:
            capabilities.update((Capability.PUBLICATIONS, Capability.TRACK_STATES, Capability.TRACK_AGES))
        if reader.analysis_has_gospa:
            capabilities.add(Capability.GOSPA)
        tables = {row[0] for row in reader.connection.execute("SELECT name FROM main.sqlite_schema WHERE type='table'")}
        campaign_truth = "campaign_reference" in tables and reader.connection.execute(
            "SELECT 1 FROM campaign_reference LIMIT 1").fetchone() is not None
        self._reference_only = not self.count and reader.variant is None and campaign_truth
        if reader.analysis_has_reference or campaign_truth:
            capabilities.update((Capability.REFERENCE_IDS, Capability.REFERENCE_STATES))
        if reader.report_count:
            capabilities.add(Capability.REPORTS)
        if reader.event_total:
            capabilities.add(Capability.EVENTS)
        if ("causal_tape" in tables and meta.get("causal_replay", {}).get("version") == CAUSAL_TAPE_VERSION
                and not meta.get("causal_incomplete_reason") and reader.connection.execute(
                    "SELECT 1 FROM causal_tape LIMIT 1").fetchone()):
            capabilities.add(Capability.CAUSAL_TAPE)
        if reader.variant is not None and self.count:
            capabilities.add(Capability.AOI_MEANS)
        units = [("time", "s"), ("position", "m"), ("velocity", "m/s"), ("gospa", "m")]
        orders = {settings.get("p") for settings in self._parameters.values()}
        if len(orders) == 1 and None not in orders:
            order = orders.pop()
            units.extend((key, "m²" if order == 2 else f"m^{order:g}") for key in GOSPA_FIELDS[1:])
        if reader.variant is not None:
            for attribute in AOI_COLUMNS:
                units.extend(((f"aoi_{attribute}_s", "s"), (f"availability_{attribute}", "fraction")))
        self.info = SourceInfo("sqlite-3", digest, meta.get("versions", {}).get("application") or marker.get("version"),
                               tuple(self._scopes.values()), frozenset(capabilities), tuple(units))

    def gospa_parameters(self, scope):
        """Raw recorded configuration for this execution, without inserting new defaults."""
        return dict(self._parameters[scope])

    def _references(self, reader, query, control):
        sql = """SELECT time,truth FROM campaign_reference
                 WHERE time BETWEEN ? AND ? ORDER BY time"""
        bounds = (query.start if query.start is not None else -float("inf"),
                  query.end if query.end is not None else float("inf"))
        for index, (stamp, payload) in enumerate(reader.connection.execute(sql, bounds)):
            control.checkpoint(index, None, "grid")
            if len(self._scopes) == 1:
                scope = next(iter(self._scopes.values()))
            else:
                execution = reader.execution_at(stamp)
                if execution is None:
                    raise ValueError("Reference outside recorded execution intervals.")
                scope = self._scopes[execution["id"]]
            if query.accepts(scope, stamp):
                reference = _truth_points(json.loads(payload))
                identifiers = tuple(sorted(p.truth_id for p in reference))
                yield Publication(scope, stamp, False, None, identifiers, None, (), reference=reference)

    def _grid(self, reader, query, control, *, validate=False):
        if validate and reader.connection.execute("""
                SELECT 1 FROM campaign_reference r WHERE NOT EXISTS (
                    SELECT 1 FROM variant_evaluations e WHERE e.variant_id=? AND e.time=r.time
                ) LIMIT 1""", (reader.variant,)).fetchone():
            raise ValueError("The campaign grid omits a recorded reference.")
        sql = """SELECT e.time,e.publication,e.reference_present,e.aoi,e.availability,r.truth,
                        s.id,e.metrics
                 FROM variant_evaluations e
                 LEFT JOIN campaign_reference r ON r.time=e.time
                 LEFT JOIN variant_snapshots s ON s.time=e.time AND s.variant_id=e.variant_id
                 WHERE e.variant_id=?"""
        args = [reader.variant]
        if query.start is not None:
            sql += " AND e.time>=?"
            args.append(query.start)
        if query.end is not None:
            sql += " AND e.time<=?"
            args.append(query.end)
        frames = None if validate else reader.iter_analysis_snapshots(start=query.start, end=query.end)
        seen = 0
        next_second = 0
        for stamp, published, present, aoi, availability, truth, frame_id, metrics in reader.connection.execute(
                sql + " ORDER BY e.time", args):
            control.checkpoint(seen, self.count, "grid")
            if stamp == next_second:
                next_second += 1
            ages, flags = json.loads(aoi), json.loads(availability)
            if (published != (frame_id is not None) or present != (truth is not None)
                    or flags["publication"] != bool(published) or flags["reference"] != bool(present)
                    or published != (metrics is not None)):
                raise ValueError("Inconsistent campaign publication or reference.")
            seen += published
            frame = next(frames, None) if published and not validate else None
            if published and not validate and (frame is None or frame.time != stamp):
                raise ValueError("Snapshot and evaluation grids disagree.")
            if frame is not None:
                scope = self._scopes[frame.execution_id]
            elif len(self._scopes) == 1:
                scope = next(iter(self._scopes.values()))
            else:
                execution = reader.execution_at(stamp)
                scope = self._scopes[execution["id"] if execution else None]
            data = json.loads(metrics) if metrics is not None else {}
            if data.get("confirmed_count") != flags["confirmed_tracks"]:
                raise ValueError("Inconsistent number of confirmed tracks.")
            values = [(key, data.get(key)) for key in GOSPA_FIELDS]
            for attribute, field in AOI_COLUMNS.items():
                age, available = ages[field], flags[field]
                if available != ((age is not None) if published else None):
                    raise ValueError("Inconsistent recorded age and availability.")
                values.extend(((f"aoi_{attribute}_s", age), (f"availability_{attribute}", available)))
            reference = None
            if present:
                reference = frame.truth if frame is not None else _truth_points(json.loads(truth))
            identifiers = None if reference is None else tuple(sorted(p.truth_id for p in reference))
            # The original assignment exists in series.csv, not in this database.
            if query.accepts(scope, stamp):
                yield Publication(scope, stamp, bool(published), flags["confirmed_tracks"], identifiers,
                                  None, tuple(values), frame, reference)
        if validate and seen != self.count:
            raise ValueError("The campaign grid omits stored publications.")
        # Schema 3 stores the union of actual samples and the expected integer
        # grid from zero through effective_stop, including both-absent rows.
        if validate and self._stop is not None and next_second <= math.floor(self._stop):
            raise ValueError("Incomplete recorded campaign grid.")

    def publications(self, query=Query(), *, control=None):
        control = control or WorkControl()
        control.checkpoint(0, self.count)
        if self.reader.connection is None:
            raise ValueError("Closed recording.")
        if query.scopes is not None:
            if query.scopes.difference(self.info.scopes):
                raise ValueError("Unknown recording scope.")
            if not query.scopes:
                return
        self.check_revision()
        with RecordingReader(self.read_path, variant=self.reader.variant, immutable=self.immutable) as reader:
            if self._reference_only:
                yield from self._references(reader, query, control)
            elif reader.variant is not None:
                yield from self._grid(reader, query, control)
            else:
                for index, frame in enumerate(reader.iter_analysis_snapshots(start=query.start, end=query.end)):
                    control.checkpoint(index, self.count)
                    scope = self._scopes[frame.execution_id]
                    if not query.accepts(scope, frame.time):
                        continue
                    has_truth = frame.metrics.truth_count is not None or bool(frame.truth)
                    identifiers = tuple(sorted(p.truth_id for p in frame.truth)) if has_truth else None
                    values = tuple((key, getattr(frame.metrics, key)) for key in GOSPA_FIELDS)
                    yield Publication(scope, frame.time, True, frame.metrics.confirmed_count, identifiers,
                                      None, values, frame, frame.truth if has_truth else None)
        control.checkpoint(self.count, self.count)
        self.check_revision()

    def close(self):
        self._stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
