"""Versioned publication recipes. Only the application's fixed value types are decoded."""
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager
from dataclasses import fields, is_dataclass
from functools import lru_cache
from hashlib import sha256
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
from types import UnionType
from typing import get_args, get_origin, get_type_hints

from . import __version__
from .analysis_contracts import WorkControl, file_sha256
from .batch_statistics import BatchSource, open_batch_source
from .recording_source import RecordingSource

SCHEMA = "coastal-fusion/figure"
VERSION = 2
FORMATS = ("pdf", "svg", "png", "csv")
SUPPORT = re.compile(r"\bn=(\d+)(?:/(\d+))?")


class SourceUnavailable(ValueError):
    """The UI may request another location for this exact source."""

    def __init__(self, fingerprint, kind, en, reason):
        self.fingerprint = fingerprint
        self.kind = kind
        message = ("Locate the original source. Missing or changed" if en else
                   "Localiza la fuente original. Falta o ha cambiado")
        super().__init__(f"{message} ({fingerprint[:12]}…). {reason}")


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def plain(value):
    if is_dataclass(value):
        return {f.name: plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, tuple):
        return [plain(item) for item in value]
    if isinstance(value, frozenset):
        return sorted(map(plain, value), key=_json)
    return value


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON fields.")
    return result


@lru_cache(maxsize=None)
def _types(cls):
    # cls comes exclusively from Figure's declared Python annotations.
    from . import figure_models
    if cls is figure_models.Tile:
        from .figure_map import MapSpec
        return get_type_hints(cls, globalns={**vars(figure_models), "MapSpec": MapSpec})
    return get_type_hints(cls)


def _decode(value, cls):
    """No executable references, dynamic imports, widget state or file-supplied types."""
    origin, args = get_origin(cls), get_args(cls)
    if origin is UnionType and type(None) in args and len(args) == 2:
        return None if value is None else _decode(value, next(a for a in args if a is not type(None)))
    if is_dataclass(cls):
        hints = _types(cls)
        if isinstance(value, dict) and value.keys() == hints.keys():
            return cls(**{k: _decode(value[k], v) for k, v in hints.items()})
    elif isinstance(value, list) and origin in (tuple, frozenset):
        if origin is frozenset:
            result = frozenset(_decode(item, args[0]) for item in value)
            if len(result) == len(value):
                return result
        elif len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(item, args[0]) for item in value)
        elif len(value) == len(args):
            return tuple(_decode(item, typ) for item, typ in zip(value, args, strict=True))
    elif cls is float and type(value) in (float, int) and math.isfinite(value):
        return value
    elif cls in (str, int, bool) and type(value) is cls:
        return value
    raise ValueError(f"Invalid recipe field. Expected {cls}.")


def _validate(figure):
    from .figure_models import validate
    validate(figure)
    if not set(figure.formats) <= set(FORMATS) or len(set(figure.formats)) != len(figure.formats):
        raise ValueError("Invalid or duplicate output format.")


def _scopes(figure, available):
    selected = set()
    for tile in figure.tiles:
        if tile.map is not None:
            selected.add(tile.map.scope)
        else:
            scopes = tile.panel.query.scopes
            selected.update(available if scopes is None else scopes)
    if not selected or not selected <= available:
        raise ValueError("The selection includes an unavailable source, execution or variant.")
    return selected


def _relative(path, folder):
    try:
        return Path(os.path.relpath(path, folder)).as_posix()
    except ValueError:
        # A Windows drive boundary cannot be represented as a relative path.
        return path.name


def _batch_digest(paths, control):
    return sha256("".join(file_sha256(p, control) for p in paths).encode("ascii")).hexdigest()


def _sqlite_digest(path, control):
    digest = file_sha256(path, control)
    wal = path.with_name(path.name + "-wal")
    if wal.exists() and wal.stat().st_size:
        # Same non-empty WAL identity as RecordingSource, with no SQLite writes.
        digest = sha256(b"sqlite-wal-v1" + bytes.fromhex(digest) +
                        bytes.fromhex(file_sha256(wal, control))).hexdigest()
    return digest


def source_records(figure, sources, directory, control):
    """Check current bytes as well as file revisions. Exclude unrelated open sources."""
    scopes = _scopes(figure, {s for src in sources for s in src.info.scopes})
    from .analysis_alignment import AlignedSource
    aligned = [s for s in sources if isinstance(s, AlignedSource) and s.scope in scopes]
    for a in aligned:
        scopes.add(a.batch_scope)
        scopes.update(a._recording.info.scopes)
    sources = (*sources, *(a._batch for a in aligned), *(a._recording for a in aligned))
    records = {}
    for src in sources:
        available = [s for s in src.info.scopes if s in scopes]
        if not available:
            continue
        key = src.info.fingerprint
        if isinstance(src, AlignedSource):
            continue
        src.check_revision()
        if key not in records:
            if isinstance(src, BatchSource):
                kind, paths = "batch", src._paths
                digest = _batch_digest(paths, control)
            elif isinstance(src, RecordingSource):
                kind, paths = "recording", (src.path,)
                digest = _sqlite_digest(src.path, control)
            elif getattr(src, "path", None) and Path(src.path).suffix.lower() == ".cfc":
                kind, paths = "compact", (Path(src.path),)
                digest = file_sha256(paths[0], control)
            else:
                raise ValueError("A reproducible figure requires a recording, compact capture or validated batch.")
            if digest != key:
                raise SourceUnavailable(key, kind, figure.language.startswith("en"), "SHA-256")
            records[key] = dict(fingerprint=key, kind=kind, version=src.info.version,
                                paths=[_relative(p, directory) for p in paths], scopes=[])
        record = records[key]
        record["scopes"].extend(plain(scope) for scope in available)
        scopes.difference_update(available)
        src.check_revision()
    return list(records.values()) + [
        dict(fingerprint=a.info.fingerprint, kind="aligned", parents=a.info.parents,
             batch_scope=plain(a.batch_scope), scopes=[plain(a.scope)]) for a in aligned]


def _digest(obj):
    return sha256(_json(obj).encode()).hexdigest()


def _digest_rows(rows, control):
    h = sha256()
    for i, row in enumerate(rows):
        if i % 256 == 0:
            control.checkpoint(i, stage="verify")
        h.update(_json(row).encode())
        h.update(b"\n")
    return h.hexdigest()


def _series_record(series, supports):
    """Fingerprint all ordinates, including duplicates, gaps, boundaries and support."""
    record = dict(key=series.key, kind=series.kind, unit=series.unit, count=len(series.x),
                  scope=plain(series.scope), entity=plain(series.entity), attribute=series.attribute,
                  parameters=plain(series.parameters), reference=series.reference, interval=series.interval)
    for name in ("x", "y", "low", "high", "details"):
        values = getattr(series, name)
        if values:
            if len(values) != len(series.x):
                raise ValueError("Inconsistent lengths in the series.")
            record[name + "_sha256"] = _digest(values)
    if series.kind in ("mean", "median", "band", "ci", "count", "percentile") and series.details:
        # Intern shared support sequences across statistics, rather than flatten
        # denominators across groups or silently discarding absent positions.
        key = record["details_sha256"]
        supports.setdefault(key, series.details)
        record["support"] = key
    return record


def signatures(prepared, control):
    panels = []
    for tile, data in zip(prepared.figure.tiles, prepared.data, strict=True):
        control.checkpoint(stage="verify")
        if tile.experiment:
            panels.append(dict(method=data.method, groups=len(data.rows), observations=len(data.samples),
                               groups_sha256=_digest_rows(data.rows, control),
                               observations_sha256=_digest_rows(data.samples, control),
                               excluded_sha256=_digest_rows(data.result.excluded, control)))
            continue
        if tile.map is not None:
            panels.append(dict(atlas_sha256=data.atlas_sha256, credits=data.credits,
                               fit=data.fit, origin=data.origin, rows=len(data.rows),
                               pair_methods=sorted({r["method"] for r in data.rows
                                                    if r.get("kind") == "pair" and r.get("method")}),
                               rows_sha256=_digest_rows(data.rows, control)))
            continue
        supports, series = {}, []
        for i, item in enumerate(data.series):
            if i % 32 == 0:
                control.checkpoint(i, len(data.series), "verify")
            series.append(_series_record(item, supports))
        populations = ((t, [plain(p) for p in block]) for t, block in
                       zip(data.population_times, data.populations, strict=True))
        panels.append(dict(originals=plain(data.originals), series=series, supports=supports,
                           populations_sha256=_digest_rows(populations, control),
                           events_sha256=_digest_rows(map(plain, data.events), control),
                           report_id=data.report_id, reports=plain(data.reports)))
    return panels


def make_recipe(prepared, records, files, control):
    from .figure_models import Figure
    content = plain(prepared.figure)
    _validate(_decode(content, Figure))
    for tile in content["tiles"]:
        if tile["experiment"]:
            tile["experiment"] = json.loads(tile["experiment"])
    return dict(schema=SCHEMA, version=VERSION, software=__version__, figure=content,
                sources=records, panels=signatures(prepared, control), files=files)


def _read(path):
    from .figure_models import Figure
    with Path(path).open(encoding="utf-8-sig") as file:
        doc = json.load(file, object_pairs_hook=_unique)
    if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA or type(doc.get("version")) is not int
            or doc["version"] not in (1, VERSION)):
        raise ValueError("Versión de receta incompatible / Unsupported recipe version.")
    content = doc.get("figure")
    if not isinstance(content, dict) or not isinstance(content.get("tiles"), list):
        raise ValueError("Invalid figure")
    for tile in content["tiles"]:
        if not isinstance(tile, dict):
            raise ValueError("Invalid tile")
        # Without explicit legend edits, all generated labels are visible.
        tile.setdefault("legend_aliases", [])
        tile.setdefault("legend_hidden", [])
        # Only draw a full-evaluation overlay when the query requests it.
        if isinstance(tile.get("panel"), dict) and isinstance(tile["panel"].get("query"), dict):
            tile["panel"]["query"].setdefault("compare_full", False)
        if doc["version"] == 1:
            tile.update(experiment="", legend_mode="auto", legend_groups=[], event_times=None,
                        event_labels="time", separate_lanes=True)
            if isinstance(tile.get("map"), dict):
                tile["map"].update(fit_layers=None, padding=.15, symbol_scale=1., trail_width=1.)
        elif isinstance(tile.get("experiment"), dict):
            tile["experiment"] = _json(tile["experiment"])
    if isinstance(content.get("style"), dict):
        # Unspecified alignment means a common plotting area in each column.
        content["style"].setdefault("align_areas", True)
    figure = _decode(content, Figure)
    _validate(figure)
    if not isinstance(doc.get("panels"), list) or len(doc["panels"]) != len(figure.tiles):
        raise ValueError("Incomplete panel metadata.")
    if not isinstance(doc.get("sources"), list) or not doc["sources"]:
        raise ValueError("Recipe without data sources.")
    return doc, figure


def _paths(record, folder, relocations):
    hints = record.get("paths")
    count = 2 if record["kind"] == "batch" else 1
    if not isinstance(hints, list) or len(hints) != count or any(
            not isinstance(hint, str) or not hint or PureWindowsPath(hint).anchor or ":" in hint for hint in hints):
        raise ValueError("Recipe source hints must be relative paths.")
    if record["fingerprint"] not in relocations:
        return tuple((folder / hint).resolve() for hint in hints)
    target = relocations[record["fingerprint"]]
    if count == 1:
        return (Path(target).resolve(),)
    if not isinstance(target, (tuple, list)) or len(target) != 2:
        raise ValueError("Locate both the series CSV and the summary JSON.")
    return tuple(Path(p).resolve() for p in target)


def _reopen(record, paths, existing, stack, control):
    from .analysis_contracts import Scope
    key = record["fingerprint"]
    scopes = tuple(_decode(s, Scope) for s in record["scopes"])
    if not scopes or any(s.source != key for s in scopes):
        raise ValueError("Inconsistent scopes.")
    if record["kind"] == "batch":
        source = next((s for s in existing if isinstance(s, BatchSource) and s.info.fingerprint == key
                       and tuple(p.resolve() for p in s._paths) == paths), None)
        if source is not None:
            source.check_revision()
            if key != _batch_digest(paths, control):
                raise ValueError("SHA-256")
        else:
            source = open_batch_source(*paths, control=control)
        sources = [source]
    elif record["kind"] == "compact":
        from .compact_source import CompactSource
        sources = [stack.enter_context(CompactSource(paths[0], control=control))]
    else:
        sources = [stack.enter_context(RecordingSource(paths[0], variant=v, control=control))
                   for v in dict.fromkeys(s.variant for s in scopes)]
    for src in sources:
        src.check_revision()
        if src.info.fingerprint != key:
            raise ValueError("SHA-256")
    if not set(scopes) <= {s for src in sources for s in src.info.scopes}:
        raise ValueError("Unknown source scope.")
    return sources


@contextmanager
def open_recipe(path, control, relocations=None, *, existing=()):
    """Yield the figure and borrowed sources. Keep this context in the reading thread."""
    path = Path(path).resolve()
    doc, figure = _read(path)
    sources, seen = [], set()
    with ExitStack() as stack:
        for record in doc["sources"]:
            control.checkpoint(stage="metadata")
            if not isinstance(record, dict) or record.get("kind") not in ("batch", "recording", "compact", "aligned"):
                raise ValueError("Unknown source kind.")
            key = record.get("fingerprint")
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key) or key in seen:
                raise ValueError("Invalid source fingerprint.")
            seen.add(key)
            if record["kind"] == "aligned":
                from .analysis_alignment import AlignedSource
                from .analysis_contracts import Scope
                raw, batch = record["parents"]
                sc = _decode(record["batch_scope"], Scope)
                rec = next((s for s in sources if isinstance(s, RecordingSource) and s.info.fingerprint == raw
                            and s.info.scopes[0].variant == sc.variant), None)
                parent = next((s for s in sources if isinstance(s, BatchSource) and s.info.fingerprint == batch), None)
                if rec is None or parent is None:
                    raise ValueError("Missing parents for aligned capture")
                aligned = AlignedSource(rec, parent, sc)
                if aligned.info.fingerprint != key:
                    raise ValueError("Incompatible acquisition")
                sources.append(aligned)
                continue
            paths = _paths(record, path.parent, relocations or {})
            try:
                sources.extend(_reopen(record, paths, existing, stack, control))
            except CancelledError:
                raise
            except Exception as error:
                raise SourceUnavailable(key, record["kind"], figure.language.startswith("en"), error) from error
        _scopes(figure, {s for src in sources for s in src.info.scopes})
        control.checkpoint(stage="metadata")
        yield figure, tuple(sources)


def validate_regeneration(prepared, path, control=None):
    """Call after re-querying the verified sources, before accepting the new preview."""
    doc, figure = _read(path)
    regenerated = signatures(prepared, control or WorkControl())
    if doc["version"] == 1:
        for panel in regenerated:
            panel.pop("pair_methods", None)
    if figure != prepared.figure or _json(doc["panels"]) != _json(regenerated):
        raise ValueError("Se modificaron los paneles, los datos o la cartografía. "
                         "The panels, data or map have changed.")
