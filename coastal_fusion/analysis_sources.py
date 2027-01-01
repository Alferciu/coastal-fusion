"""Additional read-side projections. No calculation, interpolation or GUI state."""

import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from .analysis_contracts import Capability, Entity, Method, Query, Scope, SourceInfo, WorkControl
from .batch_statistics import _METHOD, _TABLES
from .config import ScenarioConfig


# A method has its own identity, independent of the software that produced the input.
_TABLE_METHOD_VERSION = "1"


class ScenarioSource:
    """Static configuration and declared objects, never a simulated trajectory."""

    def __init__(self, path, *, control=None):
        control = control or WorkControl()
        control.checkpoint(stage="metadata")
        payload = Path(path).read_bytes()
        data = json.loads(payload.decode("utf-8-sig"))
        if not isinstance(data, dict) or not {"name", "sensors", "vessels"} <= data.keys():
            raise ValueError("A nominal scenario needs a name, sensors and vessels.")
        config = ScenarioConfig.from_dict(ScenarioConfig.scenario_fields(data))
        digest = sha256(payload).hexdigest()
        scope = Scope(digest, config.name, seed=data.get("seed"))
        self.info = SourceInfo("scenario", digest, None, (scope,), frozenset({Capability.NOMINAL}),
                               (("time", "s"), ("position", "m"), ("velocity", "m/s")))
        self.entities = tuple(Entity(scope, "object", item.truth_id) for item in config.vessels) + tuple(
            Entity(scope, "sensor", item.source_id) for item in config.sensors)
        self._data = payload
        control.checkpoint(1, 1, "metadata")

    def configuration(self):
        return json.loads(self._data.decode("utf-8-sig"))


def _fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return sha256(encoded).hexdigest()


class StatisticsSource:
    """Derived table retaining the reader's exact values and denominators.

    Use a single validated BatchAnalysis. A stored table may be checked against
    it, never trusted on the basis of its filename or a nearby method.json.
    """

    def __init__(self, analysis, filename):
        if analysis.source is None:
            raise ValueError("Missing input provenance for derived results.")
        tables = {name: (attribute, fields) for name, attribute, fields in _TABLES}
        if filename not in tables:
            raise ValueError("Unknown statistics table.")
        attribute, self.fields = tables[filename]
        self._rows = getattr(analysis, attribute)
        paired = "baseline" in self.fields
        by_seed = "seed" in self.fields
        grouping = ("scenario", "condition", "variant", "metric")
        if paired:
            grouping += ("baseline", "direction")
        if by_seed:
            grouping += ("seed",)
        method = Method(
            filename, _TABLE_METHOD_VERSION, _METHOD["unit_of_analysis"],
            "common valid instants" if paired else "valid recorded instants",
            "metric-specific valid support, no imputation, gaps break continuity",
            _METHOD["paired_descriptives" if paired else "seed_descriptives"]
            + " Continuity uses counts on evaluable instants and matched samples divided by truth samples."
            + (" Each continuity counter is computed on common support before differencing." if paired else "")
            + ("" if by_seed else " " + _METHOD["confidence_interval"]),
            "one per valid publication or recorded continuity statistic" if by_seed else
            "one per paired seed" if paired else "one per valid seed",
            grouping, tuple(sorted((key, str(value)) for key, value in analysis.gospa.items())),
        )
        parent = analysis.source.info.fingerprint
        digest = _fingerprint((parent, asdict(method)))
        scopes = {}
        units = {}
        for row in self._rows:
            key = self._key(row)
            if key not in scopes:
                scopes[key] = Scope(digest, *key[:5], baseline=key[5], direction=key[6])
            if units.setdefault(row["metric"], row["unit"]) != row["unit"]:
                raise ValueError("Inconsistent metric units.")
        self.info = SourceInfo("derived-table", digest, analysis.version, tuple(scopes.values()),
                               frozenset({Capability.STATISTICS}), tuple(units.items()), (parent,), method)
        self._scopes = scopes

    @staticmethod
    def _key(row):
        return (row["scenario"], row["condition"], row.get("seed"), row["variant"], row["policy"],
                row.get("baseline"), row.get("direction"))

    def rows(self, *, scopes=None, metrics=None, control=None):
        """Filter computed rows without reweighting the underlying population."""
        scopes = None if scopes is None else frozenset(scopes)
        metrics = None if metrics is None else frozenset(metrics)
        if scopes is not None and scopes.difference(self.info.scopes):
            raise ValueError("Unknown statistics scope.")
        control = control or WorkControl()
        for index, row in enumerate(self._rows):
            if index % 512 == 0:
                control.checkpoint(index, len(self._rows), "table")
            scope = self._scopes[self._key(row)]
            if (scopes is None or scope in scopes) and (metrics is None or row["metric"] in metrics):
                yield scope, dict(row)
        control.checkpoint(len(self._rows), len(self._rows), "table")

    def verify_table(self, path, *, control=None):
        """Check field order, empty cells, support, values and full row count."""
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream)
            if tuple(next(rows, ())) != self.fields:
                raise ValueError("Unexpected statistics columns.")
            for index, (saved, (_, current)) in enumerate(zip(rows, self.rows(control=control), strict=True), 1):
                expected = ["" if current[name] is None else str(current[name]) for name in self.fields]
                if saved != expected:
                    raise ValueError(f"Different statistics at data row {index}.")
        return len(self._rows)


@dataclass(frozen=True, slots=True)
class StateSample:
    entity: Entity
    time: float
    state: tuple[float, ...]


def states(source, query=Query(), *, kind="track", entities=None, control=None):
    """Project a whole selection in a single pass, without joining across gaps.

    One record per observed state only. Use publications() for the complete
    support including empty instants, missing assignments and per-track ages.
    """
    if kind not in {"track", "object"}:
        raise ValueError("Only tracks and reference objects have stored states.")
    source.info.require(Capability.TRACK_STATES if kind == "track" else Capability.REFERENCE_STATES)
    if entities is not None:
        scopes = set(source.info.scopes)
        entities = frozenset(entities)
        if any(entity.kind != kind or entity.scope not in scopes for entity in entities):
            raise ValueError("Entity belongs to a different source or population.")
        if not entities:
            return
    for row in source.publications(query, control=control):
        if kind == "track":
            records = row.snapshot.tracks if row.snapshot else ()
        else:
            records = row.reference or ()
        for item in records:
            identifier = item.number if kind == "track" else item.truth_id
            key = Entity(row.scope, kind, identifier)
            if entities is None or key in entities:
                yield StateSample(key, row.time, item.state)
