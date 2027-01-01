"""Traceable campaign queries. Preparation and statistics share no view settings."""
from array import array
from collections import defaultdict
from dataclasses import replace
from math import isfinite
import sys
import zlib

from .analysis_alignment import AlignedSource, _digest
from .batch_statistics import BatchSource
from .experiment_cache import Index, _block
from .experiment_data import ALGORITHM, AGE, FLAGS, GROUPS, ExperimentResult, has_overlap
from .experiment_projection import check, configure, project
from .experiment_statistics import Samples, statistics, summarise


def _unit(metric, order, relative):
    if relative or metric in FLAGS or metric.endswith("_share") or metric == "coverage":
        return "fraction"
    if metric in AGE:
        return "s"
    if metric == "gospa":
        return "m"
    if metric in ("localisation", "missed", "false", "cost"):
        return "m²" if order == 2 else ("m" if order == 1 else f"m^{order:g}")
    return "count"


def _identity(source, scope, *, use_states=False):
    """Acquisition is shared by variants, never by mere seed coincidence."""
    if isinstance(source, AlignedSource):
        if not use_states:
            return _identity(source._batch, source.batch_scope)
        # A mixed archive has one CSV parent but stores each seed in a
        # different file. Compare the recorded designs across both formats.
        source = source._recording
    if isinstance(source, BatchSource):
        # The validated batch owns a single registered run per triple.
        return (scope.source, scope.scenario, scope.condition, scope.seed), scope.source
    meta = source.metadata(scope) if hasattr(source, "metadata") else source.reader.metadata
    config = meta.get("campaign_configuration")
    capture = meta.get("campaign_capture") or {}
    if not config:
        return None, scope.source
    design = _digest({k: v for k,v in config.items() if k != "seed"})
    keys = [capture.get(k) for k in ("frame_digest", "clock_digest", "reference_digest")]
    if not all(isinstance(s, str) and len(s) == 64 and
               all(c in "0123456789abcdef" for c in s) for s in keys):
        return None, design
    if scope.seed != capture.get("seed"):
        raise ValueError("The acquisition seed differs from the selected execution.")
    return _digest((keys, config)), design


def _scope(scope):
    return {k: getattr(scope, k) for k in GROUPS if k != "object"}


def _plan(sources, spec):
    selected = None if spec.scopes is None else set(spec.scopes)
    active = {}
    for src in sources:
        src.check_revision()
        for scope in src.info.scopes:
            if selected is not None and scope not in selected:
                continue
            if scope in active:
                raise ValueError("The same execution was loaded twice.")
            active[scope] = src
    if not active or selected is not None and len(selected) != len(active):
        raise ValueError("Select existing runs from the open sources.")
    if spec.baseline and (not any(s.variant == spec.baseline for s in active)
                          or all(s.variant == spec.baseline for s in active)):
        raise ValueError("Select the reference and at least one evaluated variant.")
    if spec.weighting.startswith("seed") and any(s.seed is None for s in active):
        raise ValueError("An execution without a seed requires execution or publication weighting.")
    return {scope: active[scope] for scope in sorted(active, key=repr)}


def _compatible(active, spec):
    grouped = defaultdict(list)
    expected = defaultdict(set)
    design = {}
    seen = set()
    mixed = {(s.scenario, s.condition) for s, src in active.items() if src.info.kind == "compact-1"}
    for scope, source in active.items():
        acquisition, experiment = _identity(source, scope, use_states=(scope.scenario, scope.condition) in mixed)
        params, _ = configure(source, scope, spec)
        block = (scope.scenario, scope.condition, scope.seed)
        key = (*block[:2], scope.variant, scope.policy)
        if "source" in spec.group_by:
            key += (scope.source,)
        if spec.weighting.startswith("seed"):
            if design.setdefault(key, (experiment, params)) != (experiment, params):
                raise ValueError("Incompatible experimental designs. Separate sources or conditions.")
            identity = (key, scope.seed)
            if identity in seen:
                raise ValueError("Duplicate seed and variant. Split the sources or use execution weighting.")
            seen.add(identity)
        grouped[block].append((scope, acquisition))
        if spec.baseline and scope.variant != spec.baseline:
            expected[block[:2]].add(scope.variant)
    for block, participants in grouped.items():
        if not spec.baseline:
            yield None, [s for s, _ in participants], ()
            continue
        baselines = [(s, a) for s, a in participants if s.variant == spec.baseline]
        pairs = defaultdict(list)
        excluded = []
        for scope, acquisition in participants:
            if scope.variant == spec.baseline:
                continue
            choices = [s for s, a in baselines if a is not None and a == acquisition]
            if len(choices) != 1:
                reason = "missing_reference" if not baselines else "incompatible_or_ambiguous_acquisition"
                excluded.append(dict(_scope(scope), reason=reason))
                continue
            ref, = choices
            if active[scope].gospa_parameters(scope) != active[ref].gospa_parameters(ref):
                raise ValueError("The compared variants have different GOSPA parameters.")
            pairs[ref].append(scope)
        missing = expected[block[:2]].difference(s.variant for s, _ in participants)
        for ref, _ in baselines:
            for name in sorted(missing, key=str):
                # This cell is missing from the selection. Only its design and
                # variant are known. Do not invent a source or a run identifier.
                excluded.append(dict(_scope(ref), source=None, execution=None, policy=None, variant=name,
                                     reason="missing_evaluated_variant"))
            if not missing and ref not in pairs and not expected[block[:2]]:
                excluded.append(dict(_scope(ref), reason="missing_evaluated_variant"))
        if excluded:
            yield None, [], excluded
        for ref, runs in pairs.items():
            yield ref, runs, ()


def _cached(index, control):
    payload = index.read(control)
    if not payload:
        return None
    try:
        table = Samples(payload["runs"], publications="timestamps" in payload, pairs="left" in payload)
        table.rows = tuple(payload["rows"])
        for row in table.rows:
            row["percentiles"] = tuple(row["percentiles"])
            row["percentile_levels"] = tuple(row["percentile_levels"])
        with index.path.open("rb") as f:
            for name in ("groups","sources","values","timestamps","left","right"):
                column = getattr(table, name)
                if column is None:
                    continue
                column.frombytes(_block(f, *payload[name]))
                if len(column) != len(table.groups):
                    return None
        table.sides = dict(payload["sides"])
        table.supports = dict(payload["supports"])
        return ExperimentResult(table.rows, table, tuple(payload["warnings"]), tuple(payload["excluded"]))
    except (OSError, KeyError, ValueError, TypeError, zlib.error):
        return None


def _store(index, result, control):
    table = result.samples
    with index.writer() as writer:
        if writer:
            payload = dict(rows=result.rows, runs=table.runs, sides=list(table.sides.items()),
                           supports=list(table.supports.items()), warnings=result.warnings,
                           excluded=result.excluded)
            for name in ("groups","sources","values","timestamps","left","right"):
                control.checkpoint(stage="cache")
                column = getattr(table, name)
                if column is not None:
                    payload[name] = writer.append(memoryview(column))
            writer.finish(payload)
            control.checkpoint(stage="cache")


def _aggregate(active, spec, control):
    runs = []
    excluded = []
    columns = Samples(runs, publications=spec.weighting == "publication",
                      pairs=spec.baseline is not None and spec.weighting == "seed_series")
    labels = {}
    groups = []
    summary = []
    warnings = []
    n_selected = len(active)
    for reference, variants, failures in _compatible(active, spec):
        excluded.extend(failures)
        base = project(active[reference], reference, spec, control) if reference else None
        for scope in variants:
            control.checkpoint(len(runs), n_selected, "projection")
            observed = project(active[scope], scope, spec, control)
            side = len(runs)
            runs.append(dict(_scope(scope), assignment=observed.origin, baseline=spec.baseline,
                             baseline_source=reference.source if reference else None,
                             baseline_execution=reference.execution if reference else None))
            dimensions = {d: getattr(scope, d) if d in spec.group_by else None for d in GROUPS[:-1]}
            if base and any(base.references[t] != observed.references[t]
                            for t in base.references.keys() & observed.references.keys()):
                raise ValueError("The same-time reference IDs differ between the compared variants.")
            for field, signal in observed.fields.items():
                target = base.fields.get(field) if base else None
                if base and target is None:
                    excluded.append(dict(_scope(scope), metric=field.metric, object=field.object,
                                         reason="missing_reference_object"))
                    continue
                metadata = dict(dimensions, mode=spec.mode, weighting=spec.weighting, population=spec.population,
                                metric=field.metric, unit=_unit(field.metric, field.p, spec.relative),
                                object=field.object, c=field.c, p=field.p, alpha=field.alpha,
                                original_c=observed.original_c, baseline=spec.baseline,
                                direction="variant-reference" if reference else None, relative=spec.relative)
                context = tuple(metadata.values())
                for i, record in enumerate(summarise(signal, target, spec, field.metric)):
                    if i % 2048 == 0:
                        control.checkpoint(stage="statistics")
                    window, stamp, item, count, potential, left, right, start, end, digest, member = record
                    key = (context, window, stamp)
                    group = labels.get(key)
                    if group is None:
                        group = labels[key] = len(labels)
                        summary.append(dict(metadata, group=group, interval=window, time=stamp,
                                            samples=0, eligible=0, selected=0))
                        groups.append(array("Q"))
                    if item is not None and not isfinite(item):
                        raise ValueError("A derived observation is not representable.")
                    if potential:
                        entry = columns.add(group, side, item, count, potential, left, right, start, end,
                                            digest, member)
                        groups[group].append(entry)
                    row = summary[group]
                    row["samples"] += count
                    row["eligible"] += potential
                    row["selected"] += 1
    if spec.baseline and not runs:
        raise ValueError("No compatible pair. Check scenario, condition, capture, seed and variants.")
    if not summary:
        raise ValueError("No observations in the requested windows or population.")
    for i, (row, members) in enumerate(zip(summary, groups, strict=True)):
        if i % 64 == 0:
            control.checkpoint(i, len(summary), "statistics")
        values = [columns.values[j] for j in members if isfinite(columns.values[j])]
        seeds = {runs[columns.sources[j]]["seed"] for j in members if isfinite(columns.values[j])}
        seeds.discard(None)
        if spec.weighting.startswith("seed") and len(seeds) != len(values):
            raise ValueError("Each seed can contribute only once. Split conditions, variants or sources.")
        stats = statistics(values, spec, spec.weighting.startswith("seed"))
        row.update(stats, n_seeds=len(seeds), potential=len(members), missing=len(members)-len(values),
                   confidence=spec.confidence if spec.weighting.startswith("seed") else None,
                   percentile_levels=tuple(spec.percentiles))
    if excluded:
        excluded = [dict(row, baseline=spec.baseline, metric=row.get("metric"), object=row.get("object"))
                    for row in excluded]
        warnings.append("Excluded unmatched runs or objects. See the exclusions table.")
    if any(not row["n"] for row in summary):
        warnings.append("Some groups have no valid observations.")
    if spec.relative and ((columns.right and 0. in columns.right)
                          or any(x == 0 for _, x in columns.sides.values())):
        warnings.append("Relative change is undefined for a zero reference.")
    if spec.weighting.startswith("seed") and any(row["n"] == 1 for row in summary):
        warnings.append("One valid seed gives no confidence interval.")
    columns.rows = tuple(summary)
    return ExperimentResult(columns.rows, columns, tuple(warnings), tuple(excluded))


def evaluate(sources, spec, control):
    control.checkpoint(stage="metadata")
    check(spec)
    active = _plan(sources, spec)
    if "execution" in spec.group_by:
        # A run ID is local and can be absent in CSV. Keep its full identity
        # instead of pooling the null IDs or identical IDs from different files.
        spec = replace(spec, group_by=tuple(k for k in GROUPS if k!="object" or k in spec.group_by))
    if "source" not in spec.group_by and has_overlap(sources, active):
        raise ValueError("Repeated acquisition and variant. Select one representation or group by source.")
    spec = replace(spec, scopes=tuple(active))
    key = [ALGORITHM, "packed-3", sys.byteorder, spec.to_dict()]
    index = Index("derived", key)
    result = _cached(index, control)
    if result is None:
        result = _aggregate(active, spec, control)
        for source in sources:
            source.check_revision()
        _store(index, result, control)
    for source in sources:
        source.check_revision()
    control.checkpoint(len(result.rows), len(result.rows), "statistics")
    return result
