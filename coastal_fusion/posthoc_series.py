"""Typed projections for consumers of post hoc results, independent of plotting or file formats."""

from dataclasses import replace

from .analysis_contracts import Entity, Method, Query
from .posthoc import Attribution, Cohort, Evaluation, recorded_parameters, _cost_unit
from .posthoc_aoi import AoIPoint, aoi_at
from .posthoc_statistics import Observation


def original_observations(source, fields, query=Query(), *, control=None):
    """Project saved scalar columns directly. No new assignment, no rounding."""
    fields = tuple(fields)
    if not fields or len(set(fields)) != len(fields):
        raise ValueError("Select distinct recorded columns.")
    units = dict(source.info.units)
    costs = {"localisation", "missed", "false"}
    methods = {}
    for row in source.publications(query, control=control):
        values = dict(row.values)
        for field in fields:
            if field not in values:
                raise ValueError(f"Unknown recorded field {field}.")
            key = row.scope, field
            if key not in methods:
                if field in costs or field == "gospa":
                    cfg = recorded_parameters(source.gospa_parameters(row.scope))
                    settings = (("c", str(cfg.c)), ("p", str(cfg.p)), ("alpha", str(cfg.alpha)))
                    unit = _cost_unit(cfg.p) if field in costs else "m"
                    population = "original full reference and confirmed populations"
                else:
                    settings, unit = (), units[field]
                    population = ("published instants, indicator that at least one confirmed age exists"
                                  if field.startswith("availability_") else
                                  "original confirmed population with available age")
                method = Method("stored_" + field, "1", population, "recorded publication",
                                "retain missing values", "use original scalar", "one value per instant",
                                parameters=settings)
                methods[key] = unit, method
            unit, method = methods[key]
            reason = None
            if values[field] is None:
                reason = "no_publication" if not row.published else "no_recorded_value"
                if row.published and row.truth_ids is None and (field in costs or field == "gospa"):
                    reason = "no_reference"
            yield Observation(row.scope, row.time, values[field], field, unit, method,
                              reference_ids=row.truth_ids, missing_reason=reason)


def age_at(cohort: Cohort, attribute="position", **selection) -> AoIPoint:
    """Bind the object metric to the full reference method, never to a sensitivity result."""
    point = aoi_at(cohort.row, attribute, **selection)
    if point.kind == "object":
        config = cohort.parameters
        parameters = (*point.method.parameters, ("origin", cohort.origin), ("cohort_c", str(config.c)),
                      ("cohort_p", str(config.p)), ("cohort_alpha", str(config.alpha)))
        point = replace(point, method=replace(point.method, parameters=parameters))
    return point


def _age_rows(point, field):
    name = f"aoi.{point.kind}.{point.attribute}.{field}"
    ids = None
    if point.kind == "object" and point.reference_present and point.published:
        ids = frozenset(m.entity.identifier for m in point.members if m.eligible)
    if field == "age":
        if point.kind == "original":
            raise ValueError("An ensemble mean cannot supply individual ages.")
        # Share one immutable support set across the whole publication.
        for member in point.members:
            yield Observation(point.scope, point.time, member.age, name, "s", point.method,
                              member.entity, member.eligible, ids, member.reason,
                              (member.track,) if member.age is not None else None)
        return
    if field == "mean":
        unit = "s"
    elif field in ("coverage", "availability", "original_available"):
        unit = "fraction"
    elif field in ("eligible", "available", "matched", "unmatched", "missing_attribute"):
        unit = "count"
    else:
        raise ValueError("Unknown AoI series.")
    if ((field in ("matched", "unmatched", "coverage") and point.kind != "object")
            or (field == "original_available" and point.kind != "original")):
        raise ValueError("Not defined for this population.")
    value = getattr(point, field)
    method = replace(point.method, parameters=tuple((key, unit if key == "unit" else v)
                                                    for key, v in point.method.parameters))
    yield Observation(point.scope, point.time, float(value) if value is not None else None, name, unit, method,
                      reference_ids=ids, missing_reason=point.reason if value is None else None,
                      contributors=point.contributors if field == "mean" else None)


def _cost_rows(point, field):
    name = f"attribution.{field}"
    unit = dict(point.method.parameters)["cost_unit"]
    if field in ("false", "residual_count"):
        value = getattr(point, field)
        yield Observation(point.scope, point.time, value, name,
                          "count" if field == "residual_count" else unit, point.method,
                          missing_reason=(point.reason or "no_cardinality") if value is None else None)
    elif field in ("localisation", "missed", "cost"):
        ids = frozenset(member.truth_id for member in point.objects)
        for member in point.objects:
            value = getattr(member, field)
            yield Observation(point.scope, point.time, value, name, unit, point.method,
                              Entity(point.scope, "object", member.truth_id),
                              reference_ids=ids,
                              missing_reason="no_individual_positions" if value is None else None)
    else:
        raise ValueError("Unknown attribution series.")


def _evaluation_row(point, field):
    config = point.parameters
    if config.alpha != 2 and field in ("localisation", "missed", "false", "matched_fraction"):
        raise ValueError("Decomposition and matching rates require alpha=2.")
    unit = dict(point.method.parameters)["cost_unit"]
    if field in ("total", "cardinality", "matched_fraction"):
        value = getattr(point, field)
        if field == "total":
            unit = "m"
        elif field == "matched_fraction":
            unit = "fraction"
    elif field in ("localisation", "missed", "false"):
        value = None if point.result is None else getattr(point.result, field)
    else:
        raise ValueError("Unknown GOSPA series.")
    name = f"{point.method.name}.{field}[c={config.c},p={config.p},alpha={config.alpha}]"
    reason = point.reason
    if value is None and not reason:
        reason = "no_references" if field == "matched_fraction" and not point.references else "no_individual_positions"
    return Observation(point.scope, point.time, value, name, unit, point.method, reference_ids=point.references,
                       missing_reason=reason)


def observations(points, field, *, control=None):
    """Project one field in one pass. Distinct grid settings get distinct series IDs.

    Member-level observations represent members only. For empty instants or
    missing populations use the scalar mean/count series and the source grid.
    """
    for index, point in enumerate(points):
        if control is not None and index % 256 == 0:
            control.checkpoint(index, None, "projection")
        if isinstance(point, AoIPoint):
            yield from _age_rows(point, field)
        elif isinstance(point, Attribution):
            yield from _cost_rows(point, field)
        elif isinstance(point, Evaluation):
            yield _evaluation_row(point, field)
        else:
            raise TypeError("Use post hoc AoI, attribution or GOSPA points.")
    if control is not None:
        control.checkpoint(stage="projection_complete")
