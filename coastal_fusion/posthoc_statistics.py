"""Statistical reductions of recorded or derived observations, independent of the UI."""

from array import array
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from itertools import groupby
import math

import numpy as np

from .analysis_contracts import Entity, Method, Scope, WorkControl
from .batch_statistics import _ci, _mean


@dataclass(frozen=True, slots=True)
class Observation:
    """One selected member at a recorded instant, or one scalar for that publication.

    An eligible member may lack a value. Ineligible or unknown members preserve
    the grid but do not enter the eligible count. The metric identifies the
    attribute, and the input method declares population, parameters and selection.
    """
    scope: Scope
    time: float
    value: float | None
    metric: str
    unit: str
    method: Method
    entity: Entity | None = None
    eligible: bool | None = True
    reference_ids: tuple[str, ...] | frozenset[str] | None = None
    missing_reason: str | None = None
    contributors: tuple[Entity, ...] | None = None

    def __post_init__(self):
        if (not all(isinstance(s, str) and s.strip() for s in (self.metric, self.unit))
                or not isinstance(self.method, Method)):
            raise ValueError("An observation needs a metric, unit and method.")
        if not math.isfinite(self.time) or (self.value is not None and not math.isfinite(self.value)):
            raise ValueError("Only finite observations or an explicit absence are supported.")
        if self.entity is not None and self.entity.scope != self.scope:
            raise ValueError("The member belongs to a different scope.")
        if self.eligible is not None and type(self.eligible) is not bool:
            raise ValueError("Invalid eligibility flag.")
        if not self.eligible and self.value is not None:
            raise ValueError("Only an eligible member can have a value.")
        if (self.reference_ids is not None and not isinstance(self.reference_ids, frozenset)
                and len(set(self.reference_ids)) != len(self.reference_ids)):
            raise ValueError("Duplicate reference identifier.")
        if self.missing_reason is not None and self.value is not None:
            raise ValueError("A valid value cannot have a missing reason.")
        if self.contributors is not None and any(e.scope != self.scope for e in self.contributors):
            raise ValueError("Contributors must belong to this execution.")

    def record(self):
        """One portable data row. Preserve recorded order or canonicalise unordered support."""
        result = asdict(self)
        if isinstance(self.reference_ids, frozenset):
            result["reference_ids"] = sorted(self.reference_ids)
        return result


@dataclass(frozen=True, slots=True)
class Summary:
    """n and potential refer to the final weighting unit. Only seeds support inference."""
    scope: Scope
    scopes: tuple[Scope, ...]
    time: float | None
    entity: Entity | None
    metric: str
    unit: str
    input_method: Method
    method: Method
    mean: float | None
    n: int
    potential: int
    sample_std: float | None
    ci95_low: float | None
    ci95_high: float | None
    percentiles: tuple[tuple[float, float | None], ...]
    seed_samples: tuple[tuple[int, int], ...] = ()


_SEED_MODES = {"seed", "seed_series", "paired"}
_MODES = {
    "instant": ("eligible member", "mean of available members at each time"),
    "observation": ("member-publication pair", "mean of all available member-publication values"),
    "life": ("member life", "mean within each life, then mean across lives"),
    "publication": ("publication", "mean within each instant, then mean across the recorded grid"),
    "seed": ("seed", "mean per publication, then per seed, then across seeds"),
    "seed_series": ("seed at time", "mean per publication, then across seeds at each time"),
    "paired": ("paired seed", "mean per publication, variant minus baseline at common valid times, "
                              "then mean per seed and across seeds"),
}
_INELIGIBLE = object()


@dataclass(frozen=True, slots=True)
class _Metric:
    key: str
    unit: str
    kind: str | None
    input_method: Method
    method: Method
    levels: tuple
    infer: bool

    def check(self, row):
        kind = row.entity.kind if row.entity else None
        if kind != self.kind or row.unit != self.unit or row.method != self.input_method:
            raise ValueError("Incompatible units, populations or methods for one metric.")

    def summary(self, scope, scopes, time, entity, values, potential, samples=()):
        if self.infer:
            mean, std, low, high, n = _ci(values)
        else:
            mean, n = _mean(values)
            std = low = high = None
        percentiles = ()
        if self.levels:
            distribution = np.fromiter((v for v in values if v is not None), dtype=float, count=n)
            quantiles = (np.percentile(distribution, self.levels, method="linear").tolist()
                         if n else [None] * len(self.levels))
            percentiles = tuple(zip(self.levels, quantiles, strict=True))
        return Summary(scope, scopes, time, entity, self.key, self.unit, self.input_method, self.method,
                       mean, n, potential, std, low, high, percentiles, samples)


def _metric(row, weighting, by_entity, levels, baseline):
    granularity, order = _MODES[weighting]
    grouping = ("source", "scenario", "condition", "variant", "policy", "metric")
    parameters = [("input_method", row.method.name), ("input_version", row.method.version)]
    parameters.extend((f"input.{k}", v) for k, v in row.method.parameters)
    if weighting in _SEED_MODES:
        interval = "pointwise" if weighting == "seed_series" else "individual"
        parameters.append(("inference", "sample SD (n-1), two-sided Student t 95% CI for the mean, "
                                         f"{interval}, no multiplicity adjustment, requires at least two seeds"))
    else:
        grouping += ("seed", "execution")
    if baseline:
        parameters.append(("baseline", baseline))
    if baseline or row.scope.baseline is not None:
        grouping += ("baseline", "direction")
    if weighting in {"instant", "seed_series"}:
        grouping += ("time",)
    if by_entity:
        grouping += (row.entity.kind,)
    if levels:
        parameters.append(("distribution_percentiles", f"linear, levels in percent: {levels}"))
    method = Method(f"mean.{weighting}", "1", row.method.population, granularity,
                    "exclude ineligible and unavailable values at each step, no imputation",
                    order, f"one per valid {granularity}", grouping, tuple(parameters))
    return _Metric(row.metric, row.unit, row.entity.kind if row.entity else None, row.method, method,
                   levels, weighting in _SEED_MODES)


@dataclass(slots=True)
class _Grid:
    # One seed block at a time. Store scalars and local keys, never all input rows.
    scalar: bool
    cells: dict = field(default_factory=dict)
    references: dict = field(default_factory=dict)

    def add(self, row, weighting):
        if self.scalar:
            values, inner = self.cells, row.time
        else:
            member = row.entity.identifier
            outer, inner = (member, row.time) if weighting == "life" else (row.time, member)
            values = self.cells.setdefault(outer, {})
        if inner in values:
            raise ValueError("Duplicate observation for the same member and time.")
        values[inner] = row.value if row.eligible else _INELIGIBLE
        if weighting == "paired":
            ids = None if row.reference_ids is None else frozenset(row.reference_ids)
            previous = self.references.setdefault(row.time, ids)
            if previous is not ids and previous != ids:
                raise ValueError("Conflicting reference at a single instant.")

    def members(self, cells):
        if self.scalar:
            return () if cells is _INELIGIBLE else (cells,)
        return (v for v in cells.values() if v is not _INELIGIBLE)

    def means(self):
        for key, cells in self.cells.items():
            if self.scalar:
                yield key, None if cells is _INELIGIBLE else cells
            else:
                yield key, _mean(self.members(cells))[0]

    def local(self, weighting):
        if weighting == "instant":
            for stamp in sorted(self.cells):
                yield stamp, list(self.members(self.cells[stamp]))
        elif weighting == "observation":
            yield None, [v for cells in self.cells.values() for v in self.members(cells)]
        else:
            yield None, [mean for key, mean in self.means()
                         if weighting != "life" or any(v is not _INELIGIBLE for v in self.cells[key].values())]


@dataclass(slots=True)
class _Seeds:
    """One metric and variant in a common design. Keep at most one value per seed per time."""
    scopes: list[Scope] = field(default_factory=list)
    samples: list[tuple[int, int]] = field(default_factory=list)
    values: dict = field(default_factory=lambda: defaultdict(lambda: array("d")))

    def add(self, scope, grid, weighting, reference):
        self.scopes.append(scope)
        if weighting == "seed_series":
            for stamp, value in grid.means():
                values = self.values[stamp]  # Preserve an instant even if all seeds are missing.
                if value is not None:
                    values.append(value)
            return
        if weighting == "paired":
            differences = []
            if reference is not None:
                base_scope, base_grid = reference
                self.scopes.append(base_scope)
                base = dict(base_grid.means())
                for stamp, value in sorted(grid.means()):
                    if value is not None and base.get(stamp) is not None:
                        if grid.references[stamp] != base_grid.references[stamp]:
                            raise ValueError("Paired variants must share the same reference.")
                        differences.append(value - base[stamp])
            mean, n = _mean(differences)
        else:
            mean, n = _mean(v for _, v in grid.means())
        self.samples.append((scope.seed, n))
        values = self.values[None]
        if mean is not None:
            values.append(mean)


def summarize(observations: Iterable[Observation], *, weighting="publication", by_entity=False,
              percentiles=(), baseline=None, cohort: Mapping[Scope, str] | None = None,
              control: WorkControl | None = None) -> tuple[Summary, ...]:
    """Reduce contiguous (source, scenario, condition, seed) blocks in one pass.

    Within a block any time and variant order is accepted. Scope dimensions
    and metrics stay separate. Use by_entity for local groups, never to join
    homonymous IDs across executions. The local modes are instant, observation,
    life and publication. Irregular grids carry no implicit duration weight.

    Seed, seed_series and paired first average members at each time. For paired
    specify the baseline variant. Each candidate seed is potential, even if its
    baseline is missing. seed_samples records the number of valid (common for
    paired) times per seed. The time series uses all selected seeds as potential.
    Percentiles (0..100) describe the final sample separately from its mean CI.

    For multiple files, only after verifying their common design and provenance,
    supply a complete map of selected scopes to cohort fingerprints. It replaces
    source in the block and result keys. Original scopes remain in each result.
    """
    if weighting not in _MODES:
        raise ValueError("Unknown weighting.")
    if (weighting == "paired") != (baseline is not None) or (baseline is not None and not baseline.strip()):
        raise ValueError("Only paired comparisons require a named baseline variant.")
    levels = tuple(percentiles)
    if len(set(levels)) != len(levels) or any(not 0 <= level <= 100 for level in levels):
        raise ValueError("Percentiles must be distinct levels between 0 and 100.")
    infer = weighting in _SEED_MODES
    if (infer and by_entity) or (not infer and cohort is not None):
        raise ValueError("Entity grouping is local and cohort grouping is only for seeds.")
    if cohort is not None:
        cohort = dict(cohort)

    def block_key(row):
        scope = row.scope
        source = scope.source if cohort is None else cohort.get(scope)
        if not source or not scope.source:
            raise ValueError("Missing source or undeclared cohort member.")
        if infer and (not scope.scenario or not scope.condition or not scope.variant
                      or type(scope.seed) is not int or scope.baseline is not None or scope.direction is not None):
            raise ValueError("Seed statistics require scenario, condition, variant and seed of an original run.")
        return source, scope.scenario, scope.condition, scope.seed

    control = control or WorkControl()
    control.checkpoint(stage="statistics")
    results, seeds, seen, policies, definitions = [], {}, set(), {}, {}
    count = 0
    for block, rows in groupby(observations, block_key):
        if block in seen:
            raise ValueError("Observations of each seed must form a contiguous block.")
        seen.add(block)
        grids = {}
        for row in rows:
            count += 1
            if count % 512 == 0:
                control.checkpoint(count, stage="statistics")
            if (weighting == "life" or by_entity) and row.entity is None:
                raise ValueError("Entity identifiers are required for this weighting or grouping.")
            if row.metric not in definitions:
                definitions[row.metric] = _metric(row, weighting, by_entity, levels, baseline)
            else:
                definitions[row.metric].check(row)
            key = row.scope, row.metric, row.entity if by_entity else None
            if key not in grids:
                grids[key] = _Grid(scalar=row.entity is None or (by_entity and weighting != "life"))
            grids[key].add(row, weighting)

        variants = {}
        for (scope, metric, entity), grid in grids.items():
            if not infer:
                for stamp, values in grid.local(weighting):
                    if len(results) % 512 == 0:
                        control.checkpoint(count, stage="statistics")
                    results.append(definitions[metric].summary(scope, (scope,), stamp, entity, values, len(values)))
                continue
            design = (*block[:3], scope.variant)
            if policies.setdefault(design, scope.policy) != scope.policy:
                raise ValueError("A variant cannot change policy within the same design.")
            key = metric, scope.variant
            if key in variants:
                raise ValueError("Multiple executions of a variant cannot count as independent seeds.")
            variants[key] = scope, grid
        for (metric, variant), (scope, grid) in variants.items():
            if variant == baseline:
                continue
            group = Scope(*block[:3], variant=variant, policy=scope.policy, baseline=baseline,
                          direction="variant - baseline" if baseline else None)
            key = group, metric
            if key not in seeds:
                seeds[key] = _Seeds()
            seeds[key].add(scope, grid, weighting, variants.get((metric, baseline)))
        control.checkpoint(count, stage="statistics")

    for (group, metric), collected in seeds.items():
        scopes = tuple(collected.scopes)
        if baseline and not any(scope.variant == baseline for scope in scopes):
            raise ValueError("No matching baseline for this source, scenario, condition and metric.")
        samples = tuple(collected.samples)
        potential = len(scopes) if weighting == "seed_series" else len(samples)
        for index, (stamp, values) in enumerate(sorted(collected.values.items())):
            if index % 128 == 0:
                control.checkpoint(count, stage="statistics")
            results.append(definitions[metric].summary(group, scopes, stamp, None, values, potential, samples))
    control.checkpoint(count, count, "statistics")
    return tuple(results)
