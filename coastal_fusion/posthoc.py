"""Streaming post hoc operations on registered data. No simulation or display state."""

from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import product
import json
import math

from .analysis_contracts import Capability, Entity, Method, Publication, Query, Scope, WorkControl
from .posthoc_gospa import GospaParameters, GospaResult, alpha_only, evaluate, evaluate_fixed


def recorded_parameters(settings):
    """Schema 3 ordinary recordings fix alpha=2 in the original evaluator."""
    if "cutoff" in settings:
        return GospaParameters(settings["cutoff"], settings["p"], settings.get("alpha", 2))
    return GospaParameters(settings.get("c_m", settings.get("c")), settings.get("p"), settings.get("alpha"))


def parameter_grid(*, cutoffs=(100.,), orders=(2.,), alphas=(2.,)):
    """Cartesian grid, in requested order, validated before the first result."""
    return _grid(GospaParameters(*point) for point in product(cutoffs, orders, alphas))


def _grid(values):
    grid = tuple(values)
    if not grid or not all(isinstance(item, GospaParameters) for item in grid) or len(set(grid)) != len(grid):
        raise ValueError("Supply distinct GOSPA parameter settings.")
    return grid


@dataclass(frozen=True, slots=True)
class ObjectSelection:
    """Select or exclude scoped reference objects. Excluding all is a deliberate empty population."""
    entities: frozenset[Entity]
    exclude: bool = False

    def __post_init__(self):
        object.__setattr__(self, "entities", frozenset(self.entities))
        if (not self.entities or any(e.kind != "object" for e in self.entities)
                or len({e.scope for e in self.entities}) != 1 or type(self.exclude) is not bool):
            raise ValueError("Select reference objects from one scope.")

    def ids(self, scope, present):
        if next(iter(self.entities)).scope != scope:
            raise ValueError("Selection belongs to another execution or variant.")
        return tuple(key for key in present if (Entity(scope, "object", key) in self.entities) != self.exclude)


def _cost_unit(p):
    return "m²" if p == 2 else ("m" if p == 1 else f"m^{p!r}")


@lru_cache
def _method(mode, origin, reference, parameters, selection):
    settings = [("assignment", origin), ("total_unit", "m"), ("cost_unit", _cost_unit(parameters.p))]
    for prefix, cfg in (("cohort_", reference), ("", parameters)):
        settings.extend((prefix + key, str(getattr(cfg, key))) for key in ("c", "p", "alpha"))
    if selection:
        settings.append(("exclude" if selection.exclude else "include",
                         json.dumps(sorted(e.identifier for e in selection.entities), ensure_ascii=False)))
    population = "present references and published confirmed estimates"
    rule = {
        "attribution": "preserve full assignment, one cost per present object and separate global false residual",
        "full": "minimum clipped injection and cardinality cost",
        "alpha_only": "adjust only the cardinality term of the stored power",
        "subset": "remove only tracks matched to excluded objects in the fixed full assignment, then solve again",
    }[mode]
    if mode == "subset":
        population = "selected present references, retained confirmed tracks including all unmatched residuals"
    return Method("gospa_" + mode, "1", population, "logical publication", "absent pairs of populations are gaps",
                  rule, "one cost per term before the p-th root", parameters=tuple(settings))


def _positions(row):
    references = {}
    estimates = {}
    for point in row.reference:
        if point.time != row.time or point.execution_id not in (None, row.scope.execution):
            raise ValueError("Reference time or execution differs from the publication.")
        references[point.truth_id] = (point.state[0], point.state[2])
    seen = set()
    for track in row.snapshot.tracks:
        if track.number in seen or track.time != row.time:
            raise ValueError("Duplicate or asynchronous track.")
        seen.add(track.number)
        if track.confirmed:
            estimates[track.number] = (track.state[0], track.state[2])
    if len(estimates) != row.confirmed:
        raise ValueError("Inconsistent confirmed population.")
    return references, estimates


@dataclass(frozen=True, slots=True)
class Cohort:
    """Frozen full-set correspondence. row.matches is the ONLY assignment used for object AoI."""
    row: Publication
    parameters: GospaParameters
    origin: str
    full: GospaResult | None
    reason: str | None
    state_source: bool


def _check_value(expected, actual, label):
    if not math.isfinite(actual) or (expected is not None and not math.isclose(expected, actual, rel_tol=1e-12)):
        raise ValueError(f"Inconsistent original {label}.")


def _validate_costs(row, params, count, values):
    """Bounds from saved pair counts, even when individual distances are unknown."""
    penalty = params.cutoff_cost / 2
    missed = (len(row.truth_ids) - count) * penalty
    _check_value(values.get("missed"), missed, "missed cost")
    local = values.get("localisation")
    limit = count * params.cutoff_cost
    if local is not None and not 0 <= local <= limit:
        raise ValueError("Inconsistent original localisation cost.")
    if row.confirmed is None:
        return
    false = (row.confirmed - count) * penalty
    _check_value(values.get("false"), false, "false cost")
    total = values.get("gospa")
    if total is not None:
        # Compare in power units. Never report the difference as an individual distance.
        try:
            power = total ** params.p if total >= 0 else -1.
        except OverflowError as error:
            raise ValueError("Unrepresentable stored GOSPA power.") from error
        lower = missed + false
        possible = min(limit, max(0., power - lower)) if local is None else local
        _check_value(power, lower + possible, "total and assignment")


def cohort_at(row, parameters=GospaParameters(), *, capabilities=None):
    """Preserve stored pairs including ties. Resolve once when only states exist."""
    if not isinstance(parameters, GospaParameters) or parameters.alpha != 2:
        raise ValueError("The fixed reference assignment requires alpha=2.")
    has_states = row.snapshot is not None and row.reference is not None
    recorded = row.matches is not None or (capabilities is not None and Capability.ASSIGNMENTS in capabilities)
    origin = "stored" if recorded else "reconstructed"
    if not row.published or row.truth_ids is None:
        if capabilities is not None:
            has_states = {Capability.TRACK_STATES, Capability.REFERENCE_STATES} <= capabilities
        return Cohort(row, parameters, origin, None,
                      "no_publication" if not row.published else "no_reference", has_states)
    if row.confirmed is None and has_states:
        return Cohort(row, parameters, origin, None, "no_cardinality", True)
    if row.confirmed is None and row.matches is None:
        return Cohort(row, parameters, origin, None, "no_cardinality", has_states)
    values = dict(row.values)
    full = None
    if has_states:
        refs, tracks = _positions(row)
        optimum = evaluate(refs, tracks, parameters)
        full = optimum
        if row.matches is None:
            origin = "reconstructed"
            row = replace(row, matches=optimum.matches)
        else:
            full = evaluate_fixed(refs, tracks, row.matches, parameters)
            _check_value(optimum.total, full.total, "assignment")
            _check_value(values.get("localisation"), full.localisation, "localisation")
        _check_value(values.get("gospa"), full.total, "total")
    elif row.matches is None:
        return Cohort(row, parameters, origin if recorded else "unavailable", None, "no_assignment", False)
    matches = dict(row.matches)
    if (len(matches) != len(row.matches) or len(set(matches.values())) != len(matches)
            or not matches.keys() <= set(row.truth_ids)
            or (row.confirmed is not None and len(matches) > row.confirmed)
            or any(not isinstance(v, str) or not v for v in matches.values())):
        raise ValueError("Invalid recorded assignment.")
    # In a tied optimum a reconstruction may have different component counts.
    if origin == "stored":
        _validate_costs(row, parameters, len(matches), values)
    return Cohort(row, parameters, origin, full, None, has_states)


def cohorts(source, query=Query(), *, control=None):
    """Scan all requested variants once, respecting each recorded configuration."""
    control = control or WorkControl()
    configs = {}
    for index, row in enumerate(source.publications(query, control=control)):
        if index % 256 == 0:
            control.checkpoint(index, None, "cohort")
        if row.scope not in configs:
            configs[row.scope] = recorded_parameters(source.gospa_parameters(row.scope))
        yield cohort_at(row, configs[row.scope], capabilities=source.info.capabilities)
    control.checkpoint(stage="cohort_complete")


@dataclass(frozen=True, slots=True)
class ObjectCost:
    truth_id: str
    track_id: str | None
    localisation: float | None
    missed: float

    @property
    def cost(self):
        return None if self.localisation is None else self.localisation + self.missed


@dataclass(frozen=True, slots=True)
class Attribution:
    scope: Scope
    time: float
    method: Method
    objects: tuple[ObjectCost, ...]
    false: float | None
    residual_ids: tuple[str, ...] | None
    residual_count: int | None
    reason: str | None


def _residual(row):
    if row.snapshot is None:
        return None
    assigned = {key for _, key in row.matches}
    return tuple(sorted(t.number for t in row.snapshot.tracks if t.confirmed and t.number not in assigned))


def attribute(cohort, selection=None):
    """Filter contributions only. Never divide the global residual over objects."""
    row, params = cohort.row, cohort.parameters
    ids = row.truth_ids or ()
    if selection is not None:
        ids = selection.ids(row.scope, ids)
    method = _method("attribution", cohort.origin, params, params, selection)
    if cohort.reason:
        return Attribution(row.scope, row.time, method, (), None, None, None, cohort.reason)
    matched = dict(row.matches)
    penalty = params.cutoff_cost / 2
    costs = {} if cohort.full is None else {p.truth_id: p.cost for p in cohort.full.injection if not p.saturated}
    objects = tuple(ObjectCost(key, matched[key], costs.get(key), 0.) if key in matched
                    else ObjectCost(key, None, 0., penalty) for key in ids)
    count = None if row.confirmed is None else row.confirmed - len(matched)
    return Attribution(row.scope, row.time, method, objects, None if count is None else count * penalty,
                       _residual(row), count, None)


@dataclass(frozen=True, slots=True)
class Evaluation:
    scope: Scope
    time: float
    method: Method
    parameters: GospaParameters
    original_total: float | None
    original_references: int | None
    original_estimates: int | None
    references: tuple[str, ...] | None
    estimates: tuple[str, ...] | None
    residual_ids: tuple[str, ...] | None
    result: GospaResult | None
    total: float | None
    cardinality: float | None
    changes: tuple[tuple[str, str | None, str | None], ...] | None
    reason: str | None

    @property
    def matched_fraction(self):
        if self.result is not None and self.parameters.alpha == 2 and self.references:
            return len(self.result.matches) / len(self.references)
        return None

    @property
    def omitted_ids(self):
        if self.result is not None and self.parameters.alpha == 2:
            return tuple(sorted(set(self.references) - dict(self.result.matches).keys()))
        return None

    @property
    def false_ids(self):
        if self.result is not None and self.parameters.alpha == 2:
            return tuple(sorted(set(self.estimates) - {track for _, track in self.result.matches}))
        return None


def sensitivity(cohort, grid, *, selection=None, control=None):
    """One full or fixed-subset evaluation per parameter tuple, retaining explicit gaps."""
    grid = _grid(grid)
    row, original = cohort.row, cohort.parameters
    selected = None if row.truth_ids is None else row.truth_ids
    if selection is not None:
        subset = selection.ids(row.scope, selected or ())
        if selected is not None:
            selected = subset
    stored = dict(row.values).get("gospa")
    size = None if row.truth_ids is None else len(row.truth_ids)
    has_states = cohort.full is not None
    if cohort.reason in (None, "no_assignment") and not has_states and (
            selection is not None or any((cfg.c, cfg.p) != (original.c, original.p) for cfg in grid)):
        raise ValueError("Changing populations, c or p requires both sets of positions.")
    refs = tracks = residual = None
    before = dict(row.matches or ())
    if has_states:
        refs, tracks = _positions(row)
        residual = _residual(row)
        if selection is not None:
            keep = set(selected)
            refs = {k: v for k, v in refs.items() if k in keep}
            for truth_id, number in before.items():
                if truth_id not in keep:
                    del tracks[number]
    for index, cfg in enumerate(grid):
        if control is not None:
            control.checkpoint(index, len(grid), "sensitivity")
        mode = "subset" if selection is not None else ("full" if cohort.state_source else "alpha_only")
        method = _method(mode, cohort.origin, original, cfg, selection)
        result = total = cardinality = changes = None
        reason = None if cohort.reason == "no_assignment" else cohort.reason
        if not reason and row.confirmed is None:
            reason = "no_cardinality"
        elif not reason and has_states:
            result = evaluate(refs, tracks, cfg)
            total, cardinality = result.total, result.cardinality
            if cfg.alpha == 2:
                after = dict(result.matches)
                changes = tuple((k, before.get(k), after.get(k)) for k in selected if before.get(k) != after.get(k))
        elif not reason and stored is not None:
            total = alpha_only(stored, size, row.confirmed, original, cfg.alpha)
            cardinality = cfg.cutoff_cost / cfg.alpha * abs(size - row.confirmed) if size != row.confirmed else 0.
        elif not reason:
            reason = "no_stored_total"
        yield Evaluation(row.scope, row.time, method, cfg, stored, size, row.confirmed, selected,
                         None if tracks is None else tuple(sorted(tracks)), residual, result, total,
                         cardinality, changes, reason)
    if control is not None:
        control.checkpoint(len(grid), len(grid), "sensitivity")
