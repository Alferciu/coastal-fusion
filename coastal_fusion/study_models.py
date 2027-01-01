"""Immutable input and rendering records shared by native analysis views.

The reading layer owns the samples. Visibility, accent and axis settings are
deliberately absent from StudySpec, the key for a scientific query.
"""
from bisect import bisect_left
from collections.abc import Hashable
from dataclasses import dataclass, field, replace

from .analysis_contracts import Entity, Scope
from .posthoc_gospa import GospaParameters
from .study_names import scope_label, scope_labels, variant_label


@dataclass(frozen=True, slots=True)
class Choice:
    key: Hashable
    label: str
    detail: str = ""
    group: str = ""
    identifier: str = ""
    translations: tuple[tuple[str, str, str], ...] = field(default=(), repr=False)

    def localized(self, language):
        if not self.translations:
            return self
        label, detail, group = self.translations[language.startswith("en")]
        if (label, detail, group) == (self.label, self.detail, self.group):
            return self
        return replace(self, label=label, detail=detail, group=group)


def scope_choices(scopes, language="es", *, metadata=None):
    scopes = tuple(scopes)
    metadata = metadata or {}
    labels = [scope_labels(scopes, lang, metadata=metadata) for lang in ("es", "en")]
    result = []
    for scope in scopes:
        key = scope.variant or scope.policy
        texts = tuple((labels[i][scope], scope.scenario or "",
                       variant_label(key, lang, metadata=metadata.get(scope)) if key else "")
                      for i, lang in enumerate(("es", "en")))
        result.append(Choice(scope, *texts[language.startswith("en")], scope.execution or key or "", texts))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class StudySpec:
    metric: str = "gospa"
    scopes: frozenset[Scope] | None = None
    start: float | None = None
    end: float | None = None
    tracks: frozenset[Entity] | None = None
    objects: frozenset[Entity] | None = None
    sensors: frozenset[Entity] | None = None
    population: str = "track"
    attributes: tuple[str, ...] = ("position",)
    states: tuple[str, ...] = ()
    exclude: bool = False
    cutoffs: tuple[float, ...] = (100.,)
    orders: tuple[float, ...] = (2.,)
    alphas: tuple[float, ...] = (2.,)
    mode: str = "both"
    statistics: tuple[str, ...] = ("mean", "band")
    percentiles: tuple[float, ...] = (10., 90.)
    weighting: str = "instant"
    by_entity: bool = False
    baseline: str = ""
    evolution: bool = False
    event_kinds: tuple[str, ...] = ()
    report: str = ""
    compare_full: bool = False


@dataclass(frozen=True, slots=True)
class Series:
    key: str
    label: str
    unit: str
    x: tuple[float, ...]
    y: tuple[float | None, ...]
    kind: str = "individual"
    low: tuple[float | None, ...] = ()
    high: tuple[float | None, ...] = ()
    details: tuple[str, ...] = ()
    group: str = ""
    style_key: str = ""
    connect: bool = True
    interval: bool = False
    # Generated captions only, in ES/EN order. Sample arrays and identifiers
    # remain shared when the reader's language changes.
    labels: tuple[str, ...] = field(default=(), repr=False)
    detail_labels: tuple[tuple[str, ...], ...] = field(default=(), repr=False)
    reference: bool = False
    scope: Scope | None = None
    attribute: str = ""
    entity: Entity | None = None
    caption: str = ""
    captions: tuple[str, ...] = field(default=(), repr=False)
    parameters: GospaParameters | None = None
    step_period: float | None = None


@dataclass(frozen=True, slots=True)
class Event:
    time: float
    lane: str
    label: str
    kind: str
    detail: str = ""
    detail_labels: tuple[str, ...] = field(default=(), repr=False)
    lane_labels: tuple[str, ...] = field(default=(), repr=False)
    report_id: str = ""
    track: str = ""
    public_tracks: tuple[str, ...] = ()
    scope: Scope | None = None
    status: str = ""


@dataclass(frozen=True, slots=True)
class ReportClock:
    """Evidence for one identified report in one execution, in logical seconds."""
    scope: Scope
    lane_labels: tuple[str, str]
    observed: float | None
    received: float | None
    decision: str
    decided: float | None
    track: str
    published: float | None = None
    start: float | None = None
    end: float | None = None


@dataclass(frozen=True, slots=True)
class Population:
    """Publication support before display filtering. Unknown counts are never zero."""
    scope: Scope
    kind: str
    attribute: str = ""
    explicit: bool = False
    selected: int | None = None
    present: int | None = None
    eligible: int | None = None
    contributors: int | None = None
    missing: int | None = None
    excluded: int | None = None
    absent: int | None = None
    unmatched: int | None = None
    absent_ids: tuple[str, ...] = ()
    missing_ids: tuple[str, ...] = ()
    excluded_ids: tuple[str, ...] = ()
    unmatched_ids: tuple[str, ...] = ()
    contributor_ids: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True, slots=True)
class PanelData:
    series: tuple[Series, ...] = ()
    events: tuple[Event, ...] = ()
    description: str = ""
    note: str = ""
    unit: str = ""
    descriptions: tuple[str, ...] = field(default=(), repr=False)
    notes: tuple[str, ...] = field(default=(), repr=False)
    originals: tuple[tuple[Scope, GospaParameters], ...] = ()
    population_times: tuple[float, ...] = field(default=(), repr=False)
    populations: tuple[tuple[Population, ...], ...] = field(default=(), repr=False)
    member_names: tuple[tuple[str, str, str, str], ...] = field(default=(), repr=False)
    report_id: str = ""
    reports: tuple[ReportClock, ...] = ()
    # Presentation only. Keep the underlying Event records (including the
    # recipe signatures) intact. One (track, before, after) per life event.
    life: tuple[tuple[str, str, str], ...] = field(default=(), repr=False)
    lifetimes: tuple[tuple[Scope, str, float, float], ...] = field(default=(), repr=False)

    def populations_at(self, time: float | None) -> tuple[Population, ...]:
        if time is not None:
            i = bisect_left(self.population_times, time)
            if i < len(self.population_times) and self.population_times[i] == time:
                return self.populations[i]
        return ()

    def member_label(self, scope: Scope, kind: str, identifier: str) -> str:
        if not self.member_names:
            return identifier
        key = repr(scope), kind, identifier
        i = bisect_left(self.member_names, key)
        if i < len(self.member_names) and self.member_names[i][:3] == key:
            return self.member_names[i][3]
        return identifier


@dataclass(frozen=True, slots=True)
class CurveStyle:
    color: str = ""
    width: float = 0.
    line: str = "auto"
    marker: str = "auto"
    size: float = 0.
    opacity: float = 1.


@dataclass(frozen=True, slots=True)
class PlotStyle:
    grid: bool = True
    time_format: str = "clock"
    y_label: str = ""
    y_range: tuple[float, float] | None = None
    show_unit: bool = True
    bands: bool = True
    x_label: str = ""
    age_unit: str = "s"
    legend: bool = True
    decimals: int = 2


@dataclass(frozen=True, slots=True)
class PanelSpec:
    query: StudySpec
    style: PlotStyle = PlotStyle()
    overrides: tuple[tuple[str, CurveStyle], ...] = ()
    hidden: frozenset[str] = frozenset()
    highlighted: frozenset[str] = frozenset()
    title: str = ""
    linked: bool = True
    version: int = 1
    context_only: bool = False
