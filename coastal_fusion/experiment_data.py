"""Public, UI-independent API for archived experiments. No playback or simulation."""
from dataclasses import asdict, dataclass
from collections.abc import Sequence
from math import isfinite

from .analysis_alignment import AlignedSource, capture_signature
from .analysis_contracts import Capability, Scope, WorkControl
from .batch_export import AOI_COLUMNS
from .batch_statistics import BatchSource
from .posthoc import parameter_grid

ALGORITHM = "experiment-1"
ATTRIBUTES = tuple(AOI_COLUMNS)
AGE = tuple("aoi_" + attr + "_s" for attr in ATTRIBUTES)
FLAGS = tuple("availability_" + attr for attr in ATTRIBUTES)
COUNTS = tuple("contributors_" + attr for attr in ATTRIBUTES)
SPATIAL = ("gospa", "localisation", "missed", "false", "matches", "omissions", "false_tracks", "coverage")
ATTRIBUTED = ("eligible", "matched", "unmatched", "localisation_share", "missed_share", "cost_share", "cost")
METRICS = (*SPATIAL, "confirmed", *AGE, *FLAGS, *COUNTS, *ATTRIBUTED)
GROUPS = ("source", "scenario", "condition", "variant", "policy", "execution", "seed", "object")
WEIGHTINGS = ("seed", "seed_series", "execution", "publication", "observation", "life")
MODES = ("original", "sensitivity", "attribution", "subset")
POPULATIONS = ("original", "track", "object")


@dataclass(frozen=True, slots=True)
class Interval:
    name: str
    start: float
    end: float

    def __post_init__(self):
        if not self.name.strip() or not all(isfinite(x) for x in (self.start, self.end)) or self.start > self.end:
            raise ValueError("A named interval requires finite, ordered endpoints.")


@dataclass(frozen=True, slots=True)
class ExperimentSpec:
    scopes: tuple[Scope, ...] | None = None
    metrics: tuple[str, ...] = ("gospa",)
    intervals: tuple[Interval, ...] = ()
    union: bool = False
    weighting: str = "seed"
    group_by: tuple[str, ...] = ("scenario", "condition", "variant")
    baseline: str | None = None
    relative: bool = False
    confidence: float = .95
    percentiles: tuple[float, ...] = (10., 90.)
    population: str = "original"
    entities: tuple[str, ...] = ()
    mode: str = "original"
    cutoffs: tuple[float, ...] = ()
    orders: tuple[float, ...] = ()
    alphas: tuple[float, ...] = ()
    exclude: bool = True

    def __post_init__(self):
        for name in ("scopes", "metrics", "group_by", "intervals", "entities", "percentiles", "cutoffs",
                     "orders", "alphas"):
            raw = getattr(self, name)
            if raw is None and name == "scopes":
                continue
            values = tuple(raw)
            if len(set(values)) != len(values):
                raise ValueError(f"Duplicate selection in {name}.")
            object.__setattr__(self, name, values)
        if not self.metrics or set(self.metrics).difference(METRICS):
            raise ValueError("Select one or more valid metrics.")
        if set(self.group_by).difference(GROUPS) or self.weighting not in WEIGHTINGS:
            raise ValueError("Unknown group or weighting unit.")
        if self.mode not in MODES or self.population not in POPULATIONS:
            raise ValueError("Unknown analysis or population.")
        if any(not isinstance(s, Scope) for s in self.scopes or ()):
            raise ValueError("Invalid execution scope.")
        if any(not isinstance(i, Interval) for i in self.intervals) or (
                len(set(i.name for i in self.intervals)) != len(self.intervals)):
            raise ValueError("Interval names must be distinct.")
        if not 0 < self.confidence < 1 or (1 + self.confidence) / 2 == 1:
            raise ValueError("Confidence level must be strictly between 0 and 1.")
        if any(not 0 <= x <= 100 for x in self.percentiles):
            raise ValueError("Percentiles must be in [0, 100].")
        if any(not isinstance(e, str) or not e for e in self.entities):
            raise ValueError("Invalid entity identifier.")
        if any(type(x) is not bool for x in (self.relative, self.union, self.exclude)):
            raise ValueError("Invalid Boolean setting.")
        if self.cutoffs or self.orders or self.alphas:
            # Validate individual dimensions without materialising a potentially large product.
            for field in ("cutoffs", "orders", "alphas"):
                if getattr(self, field):
                    parameter_grid(**{field: getattr(self, field)})

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        values = dict(data)
        if values.get("scopes") is not None:
            values["scopes"] = tuple(Scope(**s) for s in values["scopes"])
        values["intervals"] = tuple(Interval(**i) for i in values.get("intervals", ()))
        return cls(**values)


@dataclass(frozen=True, slots=True)
class Inventory:
    scopes: tuple[Scope, ...]
    objects: tuple[str, ...]
    tracks: tuple[str, ...]
    incomplete: int


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    rows: tuple[dict, ...]
    samples: Sequence[dict]
    warnings: tuple[str, ...]
    excluded: tuple[dict, ...] = ()


def bind_condition(recording, batch):
    """Match one completed recording variant to one explicit, provenance-checked batch scope."""
    scope, = recording.info.scopes
    meta = recording.reader.metadata
    signature = capture_signature(meta.get("campaign_capture"), meta.get("campaign_configuration"),
                                  meta.get("campaign_variant"))
    candidates = [s for s in batch.info.scopes if signature and s.variant == scope.variant
                  and s.scenario == scope.scenario and s.seed == scope.seed and s.policy == scope.policy
                  and scope.condition in (None, s.condition) and batch.capture_signature(s) == signature]
    if len(candidates) != 1:
        raise ValueError("No unique matching capture, clock, references and variant in the batch.")
    return AlignedSource(recording, batch, candidates[0])


def has_overlap(sources, scopes):
    """Detect two representations of a signed acquisition and variant, including unknown SQLite conditions."""
    selected = set(scopes)
    if len({s.source for s in selected}) < 2:
        return False
    seen = {}
    for source in sources:
        for scope in source.info.scopes:
            if scope not in selected:
                continue
            if isinstance(source, AlignedSource):
                signature = source._batch.capture_signature(source.batch_scope)
            elif hasattr(source, "capture_signature"):
                signature = source.capture_signature(scope)
            else:
                meta = getattr(getattr(source, "reader", None), "metadata", {})
                signature = capture_signature(meta.get("campaign_capture"), meta.get("campaign_configuration"),
                                              meta.get("campaign_variant"))
            if not signature:
                continue
            labels = seen.setdefault((scope.seed, signature), set())
            if labels and (scope.condition is None or None in labels or scope.condition in labels):
                return True
            labels.add(scope.condition)
    return False


def describe(message, language="es"):
    from .experiment_messages import TEXT
    text = str(message)
    if language != "es":
        return text
    for key, translated in TEXT.items():
        if text.startswith(key):
            return translated + text[len(key):]
    return text


def inventory(sources, control=None):
    """Identifiers are local to the selected scopes, never pointers into a different run."""
    control = control or WorkControl()
    scopes, objects, tracks, incomplete = [], set(), set(), set()
    for i, source in enumerate(sources):
        control.checkpoint(i, len(sources), "metadata")
        source.check_revision()
        scopes.extend(source.info.scopes)
        if isinstance(source, BatchSource):
            incomplete.update((source.info.fingerprint, key) for key in getattr(source, "incomplete", ()))
            if getattr(source, "object_ids", None) is not None:
                objects.update(source.object_ids)
                continue
        else:
            rec = source._recording if isinstance(source, AlignedSource) else source
            incomplete.update((rec.info.fingerprint, code) for code, status in getattr(rec, "variant_statuses", ())
                              if status != "completed")
        if hasattr(source,"member_ids"):
            object_ids, track_ids = source.member_ids(control)
            objects.update(object_ids)
            tracks.update(track_ids)
        elif Capability.REFERENCE_IDS in source.info.capabilities or Capability.TRACK_STATES in source.info.capabilities:
            for row in source.publications(control=control):
                objects.update(row.truth_ids or ())
                if row.snapshot is not None:
                    tracks.update(t.number for t in row.snapshot.tracks)
    if len(set(scopes)) != len(scopes):
        raise ValueError("The same execution was loaded twice.")
    control.checkpoint(len(sources), len(sources), "metadata")
    return Inventory(tuple(scopes), tuple(sorted(objects)), tuple(sorted(tracks)), len(incomplete))


def compute(sources, spec, control=None):
    from .experiment_reduce import evaluate
    return evaluate(tuple(sources), spec, control or WorkControl())
