"""Lossless campaign publication evidence (.cfc). No simulator or playback dependencies.

A file is one acquisition, one shared reference grid, and the completed variants
explicitly selected by the exporter. Blocks are indexed by logical time, with a
versioned manifest and a trailer covering the entire payload. See COMPACT.md.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from itertools import batched
import json
import math
import os
from pathlib import Path
from struct import Struct
from tempfile import NamedTemporaryFile
import zlib

from .analysis_alignment import AlignedSource, capture_signature, _digest
from .analysis_contracts import Capability, Method, Publication, Query, Scope, SourceInfo, WorkControl
from .batch_export import AOI_COLUMNS, GOSPA_FIELDS
from .domain import MetricPoint, Snapshot, TrackSnapshot, TruthPoint
from .recording_source import RecordingSource


MAGIC = b"CF-COMPACT\x01"
SCHEMA = 1
_TRAILER = Struct("<Q32s")
_FIELDS = (*GOSPA_FIELDS, *(k for a in AOI_COLUMNS for k in (f"aoi_{a}_s", f"availability_{a}")))
_CAPABILITIES = frozenset((Capability.PUBLICATIONS, Capability.REFERENCE_IDS, Capability.REFERENCE_STATES,
                           Capability.TRACK_STATES, Capability.TRACK_AGES, Capability.GOSPA,
                           Capability.AOI_MEANS, Capability.ASSIGNMENTS))
_METHOD = Method("compact_publications", "1", "all recorded track states and references",
                 "one logical grid time per completed variant", "preserve absent samples and null ages",
                 "retain original assignment and stored metrics", "none")


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _reference(row):
    if row.reference is None:
        return None
    if any(p.time != row.time for p in row.reference):
        raise ValueError("Asynchronous reference sample.")
    return [(p.truth_id, p.state, p.classification, p.identity, p.execution_id) for p in row.reference]


def _track(t, stamp):
    if t.time != stamp:
        raise ValueError("Asynchronous track sample.")
    origins = tuple((sensor, origin, t.kinematic_supports.get(sensor, {}).get("kind"))
                    for sensor, origin in t.kinematic_source_origins)
    return (t.number, t.confirmed, t.status, t.state, t.internal_time, t.last_kinematic_at, t.distinct_hits,
            t.source_ids, t.position_aoi, t.identity, t.identity_source, t.identity_at, t.identity_aoi,
            t.classification, t.classification_source, t.classification_at, t.classification_aoi,
            t.classification_confidence, t.predicted, origins)


def _unpack_track(value, stamp):
    (number, confirmed, status, state, internal, last, hits, sources, age, identity, sender, originated,
     id_age, classification, observer, observed, class_age, confidence, predicted, origins) = value
    if len(state) != 4 or not all(map(math.isfinite, state)):
        raise ValueError("Invalid compact track state.")
    return TrackSnapshot(number, confirmed, status, stamp, tuple(state), (), internal, last, hits, tuple(sources),
                         age, identity, sender, originated, id_age, classification, observer, observed, class_age,
                         confidence, predicted, kinematic_source_origins=tuple((s, t) for s, t, _ in origins),
                         kinematic_supports={s: {"kind": k} for s, _, k in origins if k is not None})


def _validate_pairs(row):
    if not row.published or row.reference is None:
        if row.matches is not None:
            raise ValueError("Unexpected compact assignments.")
        return
    if row.matches is None:
        raise ValueError("Missing original campaign assignments.")
    confirmed = {t.number for t in row.snapshot.tracks if t.confirmed}
    pairs = dict(row.matches)
    if (len(pairs) != len(row.matches) or len(set(pairs.values())) != len(pairs)
            or not pairs.keys() <= set(row.truth_ids) or not confirmed.issuperset(pairs.values())
            or len(confirmed) != row.confirmed):
        raise ValueError("Invalid original compact assignment.")


def _frame(row):
    _validate_pairs(row)
    data = dict(row.values)
    payload = None
    if row.published:
        frame = row.snapshot
        counts = frame.metrics
        payload = ([_track(t, row.time) for t in frame.tracks], frame.last_processed_at, frame.local_time,
                   counts.candidate_count, counts.received_count, counts.admitted_count,
                   counts.rejected_count, counts.dropped_count)
    return row.confirmed, row.matches, tuple(data[key] for key in _FIELDS), payload


def _unpack(scope, reference, frame):
    stamp, points = reference
    confirmed, matches, values, payload = frame
    refs = ids = snapshot = None
    if points is not None:
        refs = tuple(TruthPoint(key, stamp, tuple(state), kind, identity, execution)
                     for key, state, kind, identity, execution in points)
        ids = tuple(sorted(p.truth_id for p in refs))
    if payload is not None:
        tracks, last, local, *counts = payload
        members = tuple(_unpack_track(track, stamp) for track in tracks)
        metrics = MetricPoint(stamp, *values[:4], len(refs) if refs is not None else None, confirmed, *counts)
        snapshot = Snapshot(stamp, members, refs or (), metrics, last, scope.execution, local)
    row = Publication(scope, stamp, snapshot is not None, confirmed, ids,
                      None if matches is None else tuple(tuple(p) for p in matches),
                      tuple(zip(_FIELDS, values, strict=True)), snapshot, refs)
    _validate_pairs(row)
    return row


def _revision(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _read_manifest(path, control):
    total = path.stat().st_size
    boundary = total - _TRAILER.size
    digest = sha256()
    with path.open("rb") as stream:
        if boundary <= len(MAGIC) or stream.read(len(MAGIC)) != MAGIC:
            raise ValueError("Unsupported or incomplete Coastal Fusion compact file.")
        stream.seek(boundary)
        raw = stream.read(_TRAILER.size)
        if len(raw) != _TRAILER.size:
            raise ValueError("Truncated compact file.")
        length, expected = _TRAILER.unpack(raw)
        if not 0 < length < boundary - len(MAGIC):
            raise ValueError("Invalid compact manifest size.")
        stream.seek(0)
        while stream.tell() < boundary:
            block = stream.read(min(1024 * 1024, boundary - stream.tell()))
            if not block:
                raise ValueError("Truncated compact payload.")
            digest.update(block)
            control.checkpoint(stream.tell(), total, "hash")
        digest.update(raw[:8])
        if digest.digest() != expected:
            raise ValueError("Compact evidence failed SHA-256 verification.")
        digest.update(expected)
        stream.seek(boundary - length)
        manifest = json.loads(stream.read(length))
    if manifest["schema"] != SCHEMA or manifest["fields"] != list(_FIELDS):
        raise ValueError("Unsupported compact evidence schema.")
    segments = []
    references = manifest["references"]
    variants = manifest["variants"]
    if not references or not variants:
        raise ValueError("Empty compact evidence.")
    for blocks in [references, *(variant["blocks"] for variant in variants)]:
        previous = -math.inf
        for ref, block in zip(references, blocks, strict=True):
            start, end, rows, position, size = block
            if not previous < start <= end or block[:3] != ref[:3] or rows < 1 or size < 1:
                raise ValueError("Inconsistent compact index.")
            previous = end
            segments.append((position, size))
    offset = len(MAGIC)
    for position, size in sorted(segments):
        if position != offset:
            raise ValueError("Inconsistent compact offsets.")
        offset += size
    if offset != boundary - length:
        raise ValueError("Incomplete compact index.")
    return manifest, digest.hexdigest()


class CompactSource:
    """A read-only Analysis source with no open descriptors between queries."""

    def __init__(self, path, *, control=None):
        self.path = Path(path).resolve()
        self._revision = _revision(self.path)
        control = control or WorkControl()
        control.checkpoint(stage="metadata")
        try:
            self._describe(*_read_manifest(self.path, control))
        except (IndexError, KeyError, TypeError, AttributeError, OverflowError) as error:
            raise ValueError("Invalid compact evidence manifest.") from error
        self.check_revision()

    def _describe(self, data, fingerprint):
        self._data = data
        cfg = data["campaign_configuration"]
        capture = data["campaign_capture"]
        self.sensor_kinds = {s.get("node_id") or s.get("source_id"): s["kind"] for s in cfg.get("sensors", ())
                             if s.get("node_id") or s.get("source_id")}
        self._variants = {}
        self._acquisition = _digest(([capture[k] for k in ("frame_digest", "clock_digest", "reference_digest")], cfg))
        for item in data["variants"]:
            v = item["campaign_variant"]
            scope = Scope(fingerprint, data["scenario"], data["condition"], data["seed"],
                          v["id"], v["policy"], item["execution"])
            if (not capture_signature(capture, cfg, v) or v["status"] != "completed"
                    or scope in self._variants or scope.seed != capture["seed"]):
                raise ValueError("Invalid compact execution provenance.")
            self._variants[scope] = item
        self.count = sum(block[2] for block in data["references"]) * len(self._variants)
        self.info = SourceInfo("compact-1", fingerprint, data["version"], tuple(self._variants),
                               _CAPABILITIES, tuple(map(tuple, data["units"])), tuple(data["parents"]), _METHOD)

    def acquisition(self, scope):
        if scope not in self._variants:
            raise ValueError("Unknown compact scope.")
        return self._acquisition

    def metadata(self, scope):
        v = self._variants[scope]["campaign_variant"]
        return deepcopy({"campaign_variant": v, "campaign_capture": self._data["campaign_capture"],
                         "configuration": v["configuration"],
                         "campaign_configuration": self._data["campaign_configuration"]})

    def capture_signature(self, scope):
        return capture_signature(self._data["campaign_capture"], self._data["campaign_configuration"],
                                 self._variants[scope]["campaign_variant"])

    def gospa_parameters(self, scope):
        return dict(self._variants[scope]["campaign_variant"]["gospa"])

    def check_revision(self):
        if _revision(self.path) != self._revision:
            raise ValueError("Compact evidence changed. Reload the files.")

    def member_ids(self,control):
        """Read identifiers once per block without reifying every track and reference."""
        self.check_revision()
        objects, tracks = set(), set()
        with self.path.open("rb") as stream:
            def rows(block):
                control.checkpoint(stage="metadata")
                stream.seek(block[3])
                values=json.loads(zlib.decompress(stream.read(block[4])))
                if len(values)!=block[2]:
                    raise ValueError("Incomplete compact data block.")
                return values
            for block in self._data["references"]:
                for _, points in rows(block):
                    objects.update(point[0] for point in points or ())
            for variant in self._variants.values():
                for block in variant["blocks"]:
                    for _, _, _, payload in rows(block):
                        if payload is not None:
                            tracks.update(track[0] for track in payload[0])
        self.check_revision()
        return objects, tracks

    def publications(self, query=Query(), *, control=None):
        control = control or WorkControl()
        if query.scopes is not None and query.scopes.difference(self.info.scopes):
            raise ValueError("Unknown compact analysis scope.")
        self.check_revision()
        seen = 0
        with self.path.open("rb") as stream:
            def read(block):
                stream.seek(block[3])
                try:
                    rows = json.loads(zlib.decompress(stream.read(block[4])))
                except zlib.error as error:
                    raise ValueError("Compact data decompression failed.") from error
                if len(rows) != block[2]:
                    raise ValueError("Incomplete compact data block.")
                return rows

            for scope, variant in self._variants.items():
                if query.scopes is not None and scope not in query.scopes:
                    continue
                for ref, block in zip(self._data["references"], variant["blocks"], strict=True):
                    control.checkpoint(seen, self.count, "compact")
                    if (query.start is not None and block[1] < query.start
                            or query.end is not None and block[0] > query.end):
                        continue
                    previous = -math.inf
                    for reference, frame in zip(read(ref), read(block), strict=True):
                        time = reference[0]
                        if not block[0] <= time <= block[1] or time <= previous:
                            raise ValueError("Invalid compact publication grid.")
                        previous = time
                        if query.accepts(scope, time):
                            yield _unpack(scope, reference, frame)
                            seen += 1
        self.check_revision()
        control.checkpoint(seen, seen, "compact")

    def __enter__(self):
        return self

    def close(self):
        pass

    def __exit__(self, *_):
        self.close()


def validate_retention(summary):
    """Check one disposition per task when the manifest declares a retention plan."""
    profile = summary.get("retention")
    if profile is None:
        return
    requested = {(c, s) for c in summary["requested_conditions"] for s in summary["requested_seeds"]}
    full = {(condition, seed) for seed, condition in summary.get("keep_sqlite", ())}
    if (profile not in ("full", "series", "compact") or not full.issubset(requested)
            or len(full) != len(summary.get("keep_sqlite", ())) or (profile == "full" and full)
            or len(requested) != len(summary["requested_conditions"]) * len(summary["requested_seeds"])):
        raise ValueError("Invalid retention plan in batch manifest.")
    for run in summary["runs"]:
        key = run["condition"], run["seed"]
        retain = profile == "full" or key in full
        if (key not in requested or bool(run["recording"]) != retain
                or ("compact" in run) != (profile == "compact" and not retain)):
            raise ValueError("Batch evidence differs from its retention plan.")
        requested.remove(key)
    if requested:
        raise ValueError("Incomplete retention plan in batch manifest.")


def verify_compact_run(path, run, *, control=None):
    """Check external receipt, provenance and common acquisition, even after relocation."""
    source = CompactSource(path, control=control)
    item = run["compact"]
    ids = {v["id"] for v in run["variants"]}
    if (item.get("verified") is not True or item["schema"] != SCHEMA
            or source.info.fingerprint != item["sha256"] or path.stat().st_size != item["bytes"]
            or source.count != item["rows"] or source.count != run["series"]["rows"]
            or set(item["variants"]) != ids or {s.variant for s in source.info.scopes} != ids):
        raise ValueError("Invalid compact evidence in batch checkpoint.")
    for scope in source.info.scopes:
        marker = source.metadata(scope)["campaign_capture"]
        if ((scope.seed, scope.condition, scope.scenario) != (run["seed"], run["condition"], run["scenario"])
                or any(marker[k] != run["capture"][k] for k in ("frame_digest", "reference_digest", "clock_digest"))):
            raise ValueError("Compact acquisition differs from batch.")


def compact_paths(directory, *, control=None, include_recordings=False) -> tuple[Path, ...]:
    """Include full exceptions only in an explicitly selected published archive."""
    root = Path(directory).resolve(strict=True)
    control = control or WorkControl()
    control.checkpoint(stage="metadata")
    if not root.is_dir() or any(name.casefold() == ".campaign-work" for name in root.parts):
        raise ValueError("Select a published batch or compact archive folder.")
    paths = []
    summary = root / "campaign-summary.json"
    if summary.exists() or summary.is_symlink():
        if summary.resolve() != summary:
            raise ValueError("Unexpected linked batch manifest.")
        try:
            data = json.loads(summary.read_text(encoding="utf-8-sig"))
            if data.get("passed") is not True or data["status"] != "completed":
                raise ValueError("Only completed batches can be opened as compact archives.")
            validate_retention(data)
            for run in data["runs"]:
                control.checkpoint(stage="metadata")
                if include_recordings and data.get("retention") == "compact" and run.get("recording"):
                    # A recorded absolute path can point outside the archive.
                    # Resolve only the filename under the selected folder.
                    name = Path(run["recording"]).name
                    folder = root
                    if len(data["requested_conditions"]) > 1:
                        condition = run["condition"]
                        if not condition or Path(condition).name != condition or condition == "..":
                            raise ValueError("Invalid recording path in batch manifest.")
                        folder = root / "recordings" / condition
                    path = folder / name
                    if (path.suffix.lower() != ".sqlite" or path.resolve() != path
                            or not path.is_relative_to(root) or not path.is_file()):
                        raise ValueError("Missing or linked recording in batch.")
                    paths.append(path)
                if "compact" not in run:
                    continue
                relative = Path(run["compact"]["path"])
                if (relative.anchor or any(name.casefold() in ("..", ".campaign-work") for name in relative.parts)
                        or relative.suffix.casefold() != ".cfc"):
                    raise ValueError("Invalid compact path in batch manifest.")
                path = root / relative
                if path.resolve() != path or not path.is_file():
                    raise ValueError("Missing or linked compact file in batch.")
                verify_compact_run(path, run, control=control)
                paths.append(path)
        except (KeyError, AttributeError, IndexError, TypeError) as error:
            raise ValueError("Invalid compact batch manifest.") from error
    else:
        for folder, children, names in root.walk():
            control.checkpoint(stage="metadata")
            children[:] = [d for d in children if d.casefold() != ".campaign-work" and (folder / d).resolve() == folder / d]
            for name in names:
                path = folder / name
                if path.suffix.casefold() == ".cfc" and path.resolve() == path and path.is_file():
                    CompactSource(path, control=control)
                    paths.append(path)
    if not paths or len(paths) != len(set(paths)):
        raise ValueError("No compact files found or duplicate package paths.")
    return tuple(sorted(paths))


@contextmanager
def _output(path):
    if path.exists():
        raise FileExistsError(path)
    with NamedTemporaryFile(dir=path.parent, prefix=".compact-", suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        yield temp
        # Same-directory no-clobber commit, including against a concurrent writer.
        if os.name == "nt":
            temp.rename(path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _pack(stream, path, condition, variants, batch, continuity, control):
    """Use exactly one assignment source. A batch join also verifies every archived column."""
    digest = sha256()
    references, variants_data, ref_hashes = [], [], []

    def write(block):
        stream.write(block)
        digest.update(block)

    def chunk(data, rows):
        offset = stream.tell()
        write(zlib.compress(data, level=5))
        return rows[0].time, rows[-1].time, len(rows), offset, stream.tell() - offset

    write(MAGIC)
    for position, identifier in enumerate(variants):
        with RecordingSource(path, variant=identifier, control=control) as recording:
            scope, = recording.info.scopes
            meta = recording.reader.metadata
            variant = meta["campaign_variant"]
            if scope.condition not in (condition, None):
                raise ValueError("Compact condition differs from the recording.")
            if not position:
                common = dict(schema=SCHEMA, fields=_FIELDS, units=recording.info.units, version=recording.info.version,
                              condition=condition, scenario=scope.scenario, seed=scope.seed,
                              campaign_capture=meta["campaign_capture"],
                              campaign_configuration=meta["campaign_configuration"],
                              parents=[recording.info.fingerprint] + ([batch.info.fingerprint] if batch else []))
            elif recording.info.fingerprint != common["parents"][0] or common["units"] != recording.info.units:
                raise ValueError("Incompatible acquisition or units across compact variants.")

            if batch is not None:
                saved, = [s for s in batch.info.scopes if (s.scenario, s.condition, s.seed, s.variant) ==
                          (scope.scenario, condition, scope.seed, identifier)]
                source = AlignedSource(recording, batch, saved)
            else:
                source = recording
            chunks = []
            for index, rows in enumerate(batched(source.publications(control=control), 128)):
                truth = _encode([(row.time, _reference(row)) for row in rows])
                if not position:
                    references.append(chunk(truth, rows))
                    ref_hashes.append(sha256(truth).digest())
                elif index >= len(references) or sha256(truth).digest() != ref_hashes[index]:
                    raise ValueError("Variants lack a common reference grid.")
                if continuity is not None:
                    try:
                        rows = tuple(replace(row, matches=tuple(sorted(continuity[identifier][row.time].items())))
                                     if row.published and row.reference is not None else row for row in rows)
                    except (KeyError, AttributeError) as error:
                        raise ValueError("Missing original campaign assignments.") from error
                chunks.append(chunk(_encode([_frame(row) for row in rows]), rows))
            if len(chunks) != len(references):
                raise ValueError("Incomplete compact reference grid.")
            variants_data.append(dict(execution=scope.execution, campaign_variant=variant, blocks=chunks))
    manifest = _encode(dict(common, references=references, variants=variants_data))
    write(manifest)
    write(len(manifest).to_bytes(8, "little"))
    stream.write(digest.digest())
    stream.flush()
    os.fsync(stream.fileno())


def write_compact(recording, destination, condition, *, variants=None, batch=None, continuity=None, control=None):
    """Publish a verified capture. Use batch for archives, continuity for a running batch."""
    if (batch is None) == (continuity is None):
        raise ValueError("Choose one verified source of the original assignments.")
    variants = tuple(variants if variants is not None else (continuity or {}))
    if not condition or not variants or len(set(variants)) != len(variants):
        raise ValueError("Provide the condition and distinct completed variants.")
    control = control or WorkControl()
    control.checkpoint(stage="compact")
    path = Path(destination).absolute()
    with _output(path) as temp:
        with temp.open("wb") as stream:
            _pack(stream, recording, condition, variants, batch, continuity, control)
        saved = CompactSource(temp, control=control)
        count = sum(1 for _ in saved.publications(control=control))
        if count != saved.count:
            raise ValueError("Compact retention did not verify.")
        control.checkpoint(count, count, "compact")
        result = dict(schema=SCHEMA, sha256=saved.info.fingerprint, bytes=temp.stat().st_size,
                      rows=count, variants=list(variants), verified=True)
    return result
