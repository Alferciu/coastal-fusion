"""One pass per selected run. Keep eligibility, values and full-set residuals separate."""
from collections import defaultdict
from dataclasses import dataclass
from math import fsum

import numpy as np

from .analysis_contracts import Capability, Entity, Publication, Query
from .batch_statistics import BatchSource, _NUMERIC
from .experiment_data import AGE, ATTRIBUTED, ATTRIBUTES, COUNTS, FLAGS, SPATIAL
from .posthoc import ObjectSelection, attribute, cohort_at, parameter_grid, recorded_parameters, sensitivity
from .posthoc_aoi import aoi_at


@dataclass(frozen=True, slots=True)
class Field:
    metric: str
    object: str | None
    c: float
    p: float
    alpha: float


@dataclass(slots=True)
class Signal:
    time: np.ndarray
    values: np.ndarray
    numerator: np.ndarray | None = None
    denominator: np.ndarray | None = None
    members: tuple | None = None


@dataclass(slots=True)
class Projection:
    fields: dict[Field, Signal]
    references: dict | None
    origin: str
    original_c: float


def _ratio(time, numerator, denominator):
    num = np.asarray(numerator, dtype=float)
    den = np.asarray(denominator, dtype=float)
    values = np.divide(num, den, out=np.full_like(num, np.nan), where=den > 0)
    return Signal(time, values, num, den)


def check(spec):
    metrics = set(spec.metrics)
    ages = set((*AGE, *FLAGS, *COUNTS))
    if spec.baseline and spec.weighting not in ("seed", "seed_series"):
        raise ValueError("A comparison requires one result per seed or per seed at each publication.")
    if spec.relative and not spec.baseline:
        raise ValueError("Relative change requires a reference variant.")
    if spec.mode == "subset" and not spec.entities:
        raise ValueError("Select objects for the fixed cohort.")
    if spec.mode == "sensitivity" and spec.entities:
        raise ValueError("Use subset mode to vary parameters on selected objects.")
    if spec.mode == "original" and metrics.intersection(ATTRIBUTED):
        raise ValueError("Choose attribution for contributions by reference object.")
    if spec.mode == "attribution" and metrics.difference((*ATTRIBUTED, "missed", "false", "localisation", "coverage")):
        raise ValueError("Attribution preserves the original assignment. Select attributed costs or counts.")
    if spec.mode in ("sensitivity", "subset") and metrics.difference(SPATIAL):
        raise ValueError("A new assignment only recalculates GOSPA, components and correspondence counts.")
    if spec.mode not in ("sensitivity", "subset") and (spec.cutoffs or spec.orders or spec.alphas):
        raise ValueError("The parameter grid requires sensitivity or subset mode.")
    if any(a != 2 for a in spec.alphas) and metrics.difference(("gospa",)):
        raise ValueError("Select only GOSPA when alpha differs from 2.")
    if spec.weighting in ("life", "observation") and (spec.population == "original" or metrics.difference(AGE)):
        raise ValueError("Select individual track or object ages for this weighting.")
    if spec.mode == "original" and spec.population != "original" and metrics.difference(ages | {"coverage"}):
        raise ValueError("Choose original population for set costs and cardinalities.")
    if spec.mode == "original" and spec.population == "original" and spec.entities:
        raise ValueError("Select a track or reference population before filtering members.")
    if "object" in spec.group_by:
        if spec.mode != "attribution" and (spec.population != "object" or spec.mode != "original"):
            raise ValueError("Group by object only for reference ages, coverage or attribution.")
        if "false" in metrics:
            raise ValueError("False tracks form one set residual. Use a separate panel without object grouping.")
    if spec.population == "track" and "coverage" in metrics:
        raise ValueError("Coverage uses reference objects.")
    if spec.population == "track" and spec.entities and spec.baseline:
        raise ValueError("Local track IDs cannot identify the same object across variants.")


def configure(source, scope, spec):
    caps = source.info.capabilities
    states = {Capability.TRACK_STATES, Capability.REFERENCE_STATES} <= caps
    params = recorded_parameters(source.gospa_parameters(scope))
    grid = (params,)
    if spec.mode in ("sensitivity", "subset"):
        grid = parameter_grid(cutoffs=spec.cutoffs or (params.c,), orders=spec.orders or (params.p,),
                              alphas=spec.alphas or (params.alpha,))
        if not states and (spec.mode == "subset" or any((x.c,x.p) != (params.c,params.p) for x in grid)):
            raise ValueError("Changing populations, c or p requires both sets of positions.")
        if not states and set(spec.metrics) != {"gospa"}:
            raise ValueError("Without positions only the total for a change of alpha is available.")
    if not states and spec.mode == "attribution" and (set(spec.metrics) &
            {"localisation", "cost", "cost_share", "localisation_share"}):
        raise ValueError("Per-object localisation requires individual positions.")
    if spec.mode == "original":
        required = set(spec.metrics)
        missing = required.intersection((*AGE,*FLAGS,*COUNTS))
        if spec.population == "original":
            if missing and Capability.AOI_MEANS not in caps:
                raise ValueError("Recorded means unavailable. Select individual ages.")
            if missing.intersection(COUNTS[1:]):
                raise ValueError("Contributor counts require individual track or object data.")
        elif missing and Capability.TRACK_AGES not in caps:
            raise ValueError("Individual ages require a recording or compact evidence with states.")
    return params, grid


def _base(scope, source, spec, params):
    """Fast path over already validated binary64 columns. A cache miss falls back to CSV."""
    if not (isinstance(source, BatchSource) and source.index and spec.mode == "original"
            and spec.population == "original"):
        return None
    record = source.index.matrix((scope.scenario, scope.condition, scope.seed, scope.variant))
    if record is None:
        return None
    ids, values = record
    time, _, confirmed, codes, *numeric = values
    codes = codes.astype(int)
    cols = dict(zip(_NUMERIC, numeric, strict=True))
    cols["confirmed"] = confirmed
    cols["contributors_position"] = np.where(cols["availability_position"] == (confirmed > 0), confirmed, np.nan)
    fields = {}
    if set(spec.metrics).intersection(("matches", "coverage", "omissions", "false_tracks")):
        matched = np.array([None if pairs is None else len(pairs) for _, pairs in ids], dtype=float)[codes]
        eligible = np.array([None if pairs is None else len(truth) for truth, pairs in ids], dtype=float)[codes]
        cols.update(matches=matched, omissions=eligible-matched, false_tracks=confirmed-matched)
    for name in spec.metrics:
        field = Field(name, None, params.c, params.p, params.alpha)
        fields[field] = (_ratio(time, matched, eligible) if name == "coverage" else Signal(time, cols[name]))
    refs = dict(zip(time, (ids[k][0] for k in codes))) if spec.baseline else None
    return Projection(fields, refs, "stored", params.c)


def _costs(fixed, selection, grouped):
    item = attribute(fixed, selection)
    values = dict(fixed.row.values)
    if fixed.full:
        full = fixed.full
        for component in ("localisation", "missed", "false"):
            if fixed.origin == "reconstructed" or values.get(component) is None:
                values[component] = getattr(full, component)
    groups = ((o.truth_id, (o,)) for o in item.objects) if grouped else ((None, item.objects),)
    for key, objects in groups:
        if item.reason:
            continue
        eligible = len(objects)
        matched = sum(o.track_id is not None for o in objects)
        local = None if any(o.localisation is None for o in objects) else fsum(o.localisation for o in objects)
        missed = fsum(o.missed for o in objects)
        cost = None if local is None else local + missed
        total = [values.get(name) for name in ("localisation", "missed", "false")]
        yield key, dict(eligible=eligible, matched=matched, unmatched=eligible-matched,
                        localisation=local if eligible else None, missed=missed if eligible else None,
                        cost=cost if eligible else None, false=item.false,
                        coverage=(matched, eligible),
                        localisation_share=(local, values.get("localisation")) if eligible else None,
                        missed_share=(missed, values.get("missed")) if eligible else None,
                        cost_share=(cost, None if None in total else fsum(total)) if eligible else None)


def _age_values(row, spec, sensors, entities, grouped):
    for attr, age, available, count in zip(ATTRIBUTES, AGE, FLAGS, COUNTS, strict=True):
        if not set(spec.metrics).intersection((age, available, count)):
            continue
        point = aoi_at(row, attr, kind=spec.population, sensor_kinds=sensors, entities=entities)
        if point.reason in ("missing_origins", "missing_sensor_kind"):
            raise ValueError("The selected source does not identify sensor origins.")
        if grouped or spec.weighting in ("observation", "life"):
            for member in point.members:
                if member.eligible:
                    yield member.entity.identifier, {age: member.age, available: float(member.age is not None),
                                                     count: int(member.age is not None)}
        else:
            yield None, {age: point.mean, available: point.availability, count: point.available}


def _sensors(source):
    if hasattr(source, "sensor_kinds"):
        return source.sensor_kinds
    reader = getattr(getattr(source, "_recording", source), "reader", None)
    if reader is not None:
        return {s.get("node_id") or s.get("source_id"): s["kind"] for s in reader.configuration.get("sensors", ())
                if s.get("kind") in ("radar", "ais") and (s.get("node_id") or s.get("source_id"))}
    return None


def _measure(row, spec, params, grid, caps, selection, entities, sensors, control):
    grouped = "object" in spec.group_by
    if spec.mode != "original" or (row.matches is None and (spec.population == "object" or
            set(spec.metrics).intersection(("matches", "omissions", "false_tracks", "coverage")))):
        fixed = cohort_at(row, params, capabilities=caps)
        row = fixed.row
    if spec.mode == "attribution":
        for key, fields in _costs(fixed, selection, grouped):
            yield params, key, fields
    elif spec.mode in ("sensitivity", "subset"):
        for i, evaluation in enumerate(sensitivity(fixed, grid, selection=selection)):
            if i % 64 == 0 and control.cancelled:
                control.checkpoint()
            result = evaluation.result
            values = {"gospa": evaluation.total}
            if result and evaluation.parameters.alpha == 2:
                n = len(result.matches)
                values.update(localisation=result.localisation, missed=result.missed, false=result.false,
                              matches=n, omissions=result.reference_count-n,
                              false_tracks=result.estimate_count-n, coverage=(n, result.reference_count))
            yield evaluation.parameters, None, values
    else:
        if spec.population == "original":
            values = dict(row.values)
            values["confirmed"] = row.confirmed
            if row.confirmed is not None and values.get("availability_position") == (row.confirmed > 0):
                values["contributors_position"] = row.confirmed
            if row.matches is not None:
                n = len(row.matches)
                values.update(matches=n, omissions=len(row.truth_ids)-n,
                              false_tracks=row.confirmed-n if row.confirmed is not None else None,
                              coverage=(n, len(row.truth_ids)))
            yield params, None, values
        else:
            if "coverage" in spec.metrics and row.matches is not None:
                present = [v for v in row.truth_ids if not spec.entities or v in spec.entities]
                paired = dict(row.matches)
                if grouped:
                    for key in present:
                        yield params, key, {"coverage": (int(key in paired), 1)}
                else:
                    yield params, None, {"coverage": (sum(k in paired for k in present), len(present))}
            for key, values in _age_values(row, spec, sensors, entities, grouped):
                yield params, key, values


def _read(source, scope, start, end, control):
    query = Query(frozenset((scope,)), start, end)
    if isinstance(source, BatchSource) and source.index:
        cache = source.index.samples((scope.scenario,scope.condition,scope.seed,scope.variant))
        if cache is not None:
            for time, sample in cache.items():
                if query.accepts(scope, time):
                    pairs = tuple(sorted(sample.matches.items())) if sample.matches is not None else None
                    yield Publication(scope, time, sample.publication, sample.confirmed, sample.truth, pairs,
                                      tuple(zip(_NUMERIC,sample.values,strict=True)))
            return
    yield from source.publications(query, control=control)


def project(source, scope, spec, control):
    """Project a whole variant once, then use array selections for all possibly overlapping intervals."""
    params, grid = configure(source, scope, spec)
    result = _base(scope, source, spec, params)
    if result:
        return result
    members = spec.weighting in ("observation", "life")
    grouped = "object" in spec.group_by
    entities = selection = None
    sensors = _sensors(source)
    if spec.entities:
        kind = "object" if spec.mode != "original" else spec.population
        entities = frozenset(Entity(scope, kind, v) for v in spec.entities)
        if spec.mode in ("subset", "attribution"):
            selection = ObjectSelection(entities, spec.mode == "subset" and spec.exclude)
    first = min((i.start for i in spec.intervals), default=None)
    last = max((i.end for i in spec.intervals), default=None)
    refs, cells, times = {}, defaultdict(dict), []
    caps = source.info.capabilities
    origin = "stored" if Capability.ASSIGNMENTS in caps else "reconstructed"
    for j, row in enumerate(_read(source, scope, first, last, control)):
        if j % 128 == 0:
            control.checkpoint(j, None, "projection")
        if row.time in refs:
            raise ValueError("Duplicate publication in an execution.")
        refs[row.time] = row.truth_ids
        times.append(row.time)
        for cfg, key, values in _measure(row, spec, params, grid, caps, selection, entities, sensors, control):
            for m in spec.metrics:
                if m in values:
                    field = Field(m, key if grouped else None, cfg.c, cfg.p, cfg.alpha)
                    cells[field][row.time, key if members else None] = values[m]
    keys = spec.entities if grouped else (None,)
    for cfg in grid:
        for key in keys:
            for m in spec.metrics:
                cells[Field(m, key, cfg.c, cfg.p, cfg.alpha)]
    fields = {}
    for field, column in cells.items():
        labels = None
        if members:
            stamps = [stamp for stamp, _ in column]
            labels = tuple(key for _, key in column)
            values = list(column.values())
        else:
            stamps = times
            values = [column.get((stamp, None)) for stamp in stamps]
        time = np.asarray(stamps, dtype=float)
        if field.metric in ("coverage", "localisation_share", "missed_share", "cost_share"):
            pairs = [value if value is not None else (None, None) for value in values]
            fields[field] = _ratio(time, [a for a, _ in pairs], [b for _, b in pairs])
        else:
            fields[field] = Signal(time, np.asarray(values, dtype=float), members=labels)
    return Projection(fields, refs if spec.baseline else None, origin, params.c)
