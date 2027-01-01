"""Read-side identities and scientific contracts. No Qt or simulation dependencies."""

from concurrent.futures import CancelledError
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
import math
from pathlib import Path
from threading import Event

from .domain import Snapshot, TruthPoint


class WorkControl:
    """One operation, one cancellation flag. The callback runs on the worker."""

    def __init__(self, progress=None):
        self._stop = Event()
        self._progress = progress

    def cancel(self):
        self._stop.set()

    @property
    def cancelled(self):
        return self._stop.is_set()

    def checkpoint(self, completed=0, total=None, stage="read"):
        if self.cancelled:
            raise CancelledError()
        if self._progress:
            self._progress(completed, total, stage)
            if self.cancelled:
                raise CancelledError()


def file_sha256(path, control=None):
    """Fingerprint actual bytes while keeping long reads interruptible."""
    path = Path(path)
    total = path.stat().st_size
    digest = sha256()
    with path.open("rb") as stream:
        if control:
            control.checkpoint(0, total, "hash")
        while block := stream.read(1024 * 1024):
            digest.update(block)
            if control:
                control.checkpoint(stream.tell(), total, "hash")
    return digest.hexdigest()


class Capability(str, Enum):
    PUBLICATIONS = "publications"
    REFERENCE_IDS = "reference_ids"
    REFERENCE_STATES = "reference_states"
    TRACK_STATES = "track_states"
    ASSIGNMENTS = "original_assignments"
    GOSPA = "stored_gospa"
    AOI_MEANS = "stored_aoi_means"
    TRACK_AGES = "track_ages"
    REPORTS = "reports"
    EVENTS = "events"
    CAUSAL_TAPE = "causal_tape"
    STATISTICS = "statistics"
    NOMINAL = "nominal_scenario"


@dataclass(frozen=True, slots=True)
class Scope:
    """An ID is local to these dimensions. None means unrecorded, never wildcard."""
    source: str
    scenario: str | None = None
    condition: str | None = None
    seed: int | None = None
    variant: str | None = None
    policy: str | None = None
    execution: str | None = None
    baseline: str | None = None
    direction: str | None = None


@dataclass(frozen=True, slots=True)
class Entity:
    scope: Scope
    kind: str
    identifier: str

    def __post_init__(self):
        if self.kind not in {"track", "object", "sensor"} or not self.identifier:
            raise ValueError("An entity needs a kind and a local identifier.")


@dataclass(frozen=True, slots=True)
class Query:
    """Inclusive logical time in seconds. None selects all, an empty set selects none."""
    scopes: frozenset[Scope] | None = None
    start: float | None = None
    end: float | None = None

    def __post_init__(self):
        if any(value is not None and not math.isfinite(value) for value in (self.start, self.end)):
            raise ValueError("Query bounds must be finite.")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("Reversed query interval.")

    def accepts(self, scope, time):
        return ((self.scopes is None or scope in self.scopes)
                and (self.start is None or self.start <= time)
                and (self.end is None or time <= self.end))


@dataclass(frozen=True, slots=True)
class Method:
    """A derived statistic must identify exactly how its support was formed."""
    name: str
    version: str
    population: str
    granularity: str
    missing: str
    aggregation: str
    weighting: str
    group_by: tuple[str, ...] = ()
    parameters: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        for text in (self.name, self.version, self.population, self.granularity,
                     self.missing, self.aggregation, self.weighting):
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Incomplete statistical method.")
        if len(set(self.group_by)) != len(self.group_by) or len(dict(self.parameters)) != len(self.parameters):
            raise ValueError("Duplicate grouping dimension or method parameter.")


@dataclass(frozen=True, slots=True)
class SourceInfo:
    kind: str
    fingerprint: str
    version: str | None
    scopes: tuple[Scope, ...]
    capabilities: frozenset[Capability]
    units: tuple[tuple[str, str], ...]
    parents: tuple[str, ...] = ()
    method: Method | None = None

    def __post_init__(self):
        if any(scope.source != self.fingerprint for scope in self.scopes):
            raise ValueError("Scope belongs to another data source.")
        if len(set(self.scopes)) != len(self.scopes):
            raise ValueError("Duplicate analysis scope.")
        if bool(self.parents) != (self.method is not None):
            raise ValueError("Derived results require parents and a method together.")

    def require(self, *capabilities):
        missing = set(capabilities) - self.capabilities
        if missing:
            raise ValueError(f"{self.kind} lacks {', '.join(sorted(item.value for item in missing))}.")


@dataclass(frozen=True, slots=True)
class Publication:
    """A grid row may have no publication. Empty truth/assignment is a valid result."""
    scope: Scope
    time: float
    published: bool
    confirmed: int | None
    truth_ids: tuple[str, ...] | None
    matches: tuple[tuple[str, str], ...] | None
    values: tuple[tuple[str, float | None], ...]
    snapshot: Snapshot | None = None
    reference: tuple[TruthPoint, ...] | None = None

    def __post_init__(self):
        if not math.isfinite(self.time):
            raise ValueError("Invalid publication time.")
        if self.confirmed is not None and (type(self.confirmed) is not int or self.confirmed < 0):
            raise ValueError("Invalid confirmed track count.")
        if not self.published and (self.confirmed is not None or self.snapshot is not None
                                   or any(value is not None for _, value in self.values)):
            raise ValueError("Absent publication carries data.")
        if self.matches is not None and (not self.published or self.truth_ids is None):
            raise ValueError("Assignments require both populations.")
        if self.snapshot is not None and (self.snapshot.time != self.time
                                          or self.snapshot.execution_id != self.scope.execution):
            raise ValueError("Snapshot and publication disagree.")
        if self.truth_ids is not None and len(set(self.truth_ids)) != len(self.truth_ids):
            raise ValueError("Duplicate reference identifier.")
        if self.reference is not None and tuple(sorted(p.truth_id for p in self.reference)) != self.truth_ids:
            raise ValueError("Reference identifiers and states disagree.")
        if any(v is not None and not math.isfinite(v) for _, v in self.values):
            raise ValueError("Non-finite measurement.")
