"""Worker-side selection inventory, statistical reductions and immutable plot data.

There is no Qt or view state in a request. One pass over each publication source
feeds the original curves and the validated phase-2 statistical API. Rendering
separators are introduced only after scientific reduction.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from itertools import groupby

from .analysis_contracts import Capability, Entity, Query, Scope, WorkControl
from .posthoc_statistics import summarize
from .study_metrics import (AGE, ATTRIBUTION, METRIC_LABELS, SEEDS, STORED, Projection, Unavailable,
                            selected_scopes, settings, source_reader)
from .study_models import Choice, PanelData, Series, StudySpec
from .study_names import (batch_object_names, common_scope, distinguish, exact, object_names, parameter_label,
                          scope_labels, variant_labels, variant_metadata)


def _contexts(scopes):
    """Keep the original group/style keys stable across languages and saved views."""
    names = {s: " · ".join(filter(None, (str(s.seed) if s.seed is not None else "", s.condition,
                                        s.variant or s.policy, (s.execution or "")[:8])))
             or s.scenario or s.source[:12] for s in scopes}
    shared = Counter(names.values())
    for i, scope in enumerate(sorted(names, key=repr), 1):
        if shared[names[scope]] > 1:
            names[scope] = f"{i} · {names[scope]}"
    return names


def _captions(scopes, metadata, compact=True):
    scopes = tuple(dict.fromkeys(scopes))
    es, en = (scope_labels(scopes, lang, compact=compact, metadata=metadata) for lang in ("es", "en"))
    return {s: (es[s], en[s]) for s in scopes}


def _recorded_names(source, scopes, index, control, captions):
    reader = source_reader(source)
    if reader is None:
        return
    default, configurations = settings(reader)
    campaign = reader.metadata.get("campaign_configuration") or {}
    names = reader.source_names()
    by_id = {scope.execution: scope for scope in scopes}
    for scope in scopes:
        config = configurations.get(scope.execution, default)
        recorded = object_names(config, campaign, recorded_only=True)
        index[scope]["object"].update(recorded)
        if not recorded:
            captions[scope] = object_names(config, campaign)
        for sensor in config.get("sensors", ()):
            key = sensor.get("node_id") or sensor.get("source_id")
            if key:
                index[scope]["sensor"][key] = names.get(key) or sensor.get("name", "")
    if Capability.REPORTS not in source.info.capabilities:
        return
    # Reports may contain a sensor or short-lived track never seen at publication.
    # Read only distinct public identifiers in the current variant's reader view.
    sql = "SELECT DISTINCT execution_id,source_id,track_number FROM reports"
    single = len(source.info.scopes) == 1
    args = ()
    if len(scopes) < len(source.info.scopes):
        args = tuple(by_id)
        sql += " WHERE " + " OR ".join("execution_id IS ?" for _ in args)
    for execution, sensor, track in reader.connection.execute(sql, args):
        control.checkpoint(stage="inventory")
        scope = source.info.scopes[0] if execution is None and single else by_id.get(execution)
        if scope is None:
            continue
        if sensor:
            index[scope]["sensor"].setdefault(sensor, names.get(sensor, ""))
        if track:
            index[scope]["track"].setdefault(track, "")


def inventory(sources: tuple, scopes: frozenset[Scope] | None, control: WorkControl):
    """Build the entire all-times registry once per source and selected scope set."""
    control.checkpoint(stage="inventory")
    index = defaultdict(lambda: {"track": {}, "object": {}, "sensor": {}})
    for source, chosen in selected_scopes(sources, scopes):
        captions = {}
        _recorded_names(source, chosen, index, control, captions)
        batch = batch_object_names(source, control)
        for row in source.publications(Query(chosen), control=control):
            scoped = index[row.scope]
            names = batch.get((row.scope.scenario, row.scope.condition, row.scope.seed)) if batch else captions.get(row.scope)
            for key in row.truth_ids or ():
                scoped["object"].setdefault(key, names.get(key, "") if names else "")
            for _, track in row.matches or ():
                scoped["track"].setdefault(track, "")
            if row.snapshot is None:
                continue
            for track in row.snapshot.tracks:
                title = scoped["track"].setdefault(track.number, "")
                if not title and track.identity:
                    scoped["track"][track.number] = track.identity
                for sensor in track.source_ids:
                    name = track.kinematic_supports.get(sensor, {}).get("name")
                    scoped["sensor"].setdefault(sensor, name or "")
    labels = _captions(index, variant_metadata(sources), compact=False)
    result = {"tracks": [], "objects": [], "sensors": []}
    for scope in sorted(index, key=labels.get):
        groups = labels[scope]
        for kind, members in index[scope].items():
            titles = distinguish({key: value or key for key, value in members.items()}, str)
            for i, (identifier, name) in enumerate(sorted(members.items())):
                if i % 256 == 0:
                    control.checkpoint(i, len(members), "inventory")
                label = titles[identifier]
                if kind == "track":
                    label = f"{identifier} · {name}" if name and name != identifier else identifier
                texts = tuple((label, group, group) for group in groups)
                result[kind + "s"].append(Choice(Entity(scope, kind, identifier), *texts[0], identifier, texts))
    control.checkpoint(stage="inventory_complete")
    return {kind: tuple(items) for kind, items in result.items()}


_WEIGHT = {
    "instant": ("por publicación", "at each publication"),
    "observation": ("por par elemento-publicación", "per member-publication pair"),
    "life": ("por vida o por objeto", "per life or object"),
    "publication": ("por publicación válida", "per valid publication"),
    "seed": ("por semilla", "per seed"),
    "seed_series": ("por semilla e instante", "per seed at each time"),
    "paired": ("diferencia pareada por semilla", "paired difference per seed"),
}
_STATISTICS = {
    "mean": ("Media", "Mean"),
    "median": ("Mediana", "Median"),
    "count": ("Contribuyentes", "Contributors"),
    "ci": ("IC 95 % · Student", "95% CI · Student"),
}


def _description(ctx, index):
    def t(es, en):
        return (es, en)[index]

    spec = ctx.spec
    lang = ("es", "en")[index]
    metric = spec.metric
    if metric in STORED:
        name = t("Original · Conjunto completo", "Original · Full population")
    elif metric in AGE:
        if spec.population == "original":
            name = t("Media original", "Stored mean")
            if metric == "availability":
                name = t("Indicador original · Alguna edad disponible", "Stored flag · Any age available")
            elif metric == "contributors":
                name = t("Recuento inferido de las confirmadas", "Count inferred from confirmed tracks")
        elif spec.population == "object":
            name = t("Objetos de referencia", "Reference objects")
        else:
            name = t("Trazas confirmadas", "Confirmed tracks")
            if spec.states:
                name = t("Estados elegidos", "Selected states")
        if metric == "aoi" and len(spec.attributes) == 1:
            name += " · " + METRIC_LABELS[spec.attributes[0]][index]
        if spec.population != "original" and metric in ("availability", "coverage"):
            name += (t(" · Con edad / elegibles", " · With age / eligible") if metric == "availability"
                     else t(" · Con pareja / elegibles", " · Matched / eligible"))
    elif metric == "subset":
        name = t("Reevaluación sin la selección", "Re-evaluated without selection") if spec.exclude else t(
            "Reevaluación de la selección", "Re-evaluated selection")
        name += t(" · Conserva las falsas", " · Retains residuals")
    elif metric == "sensitivity":
        name = t("Recalculado · Conjunto completo", "Recalculated · Full population")
    elif metric in ATTRIBUTION:
        name = t("Coste por objeto · Sin repartir falsas", "Per-object cost · False costs kept separate")
    elif metric == "identity_changes":
        name = t("Cambios y retornos con otro ID", "Changes and returns with a different ID")
    elif metric == "omitted_count":
        name = t("Objetos sin pareja", "Unmatched objects")
    else:
        name = t("Residual global", "Global residual")
    parts = [name]
    shared = common_scope(ctx.scopes, lang, metadata=ctx.metadata)
    if shared:
        parts.append(shared)
    if ctx.origins:
        if "reconstructed" in ctx.origins:
            parts.append(t("Parejas reconstruidas", "Reconstructed assignments"))
        if "stored" in ctx.origins:
            parts.append(t("Parejas originales", "Stored assignments"))
    if metric in {"subset", "sensitivity"}:
        if ctx.common:
            parts.append(parameter_label(ctx.grid[0], lang, ctx.common))
        originals = set(ctx.parameters.values())
        if len(originals) > 1:
            parts.append(t("Corte original por ejecución", "Run-specific original cutoff"))
        elif originals and not originals.issubset(ctx.grid):
            reference = next(iter(originals))
            differing = tuple(k for k in ("c", "p", "alpha")
                              if k not in ctx.common or getattr(reference, k) != getattr(ctx.grid[0], k))
            parts.append(t("Corte original ", "Original cutoff ") + parameter_label(reference, lang, differing))
    elif ctx.parameters:
        parameters = set(ctx.parameters.values())
        if len(parameters) == 1:
            parts.append(parameter_label(next(iter(parameters)), lang))
        else:
            parts.append(t("Parámetros por ejecución", "Run-specific parameters"))
    if ctx.reducing:
        parts.append(t(*_WEIGHT[spec.weighting]))
        if spec.weighting == "paired":
            names = variant_labels(ctx.scopes, lang, metadata=ctx.metadata)
            parts.append("Δ = " + t("variante", "variant") + " − " + names[spec.baseline])
        elif spec.by_entity:
            parts.append(t("por entidad", "by entity"))
        if spec.weighting not in {"instant", "seed_series"}:
            parts.append(t("Resumen del intervalo", "Interval summary"))
    if ctx.evolution:
        parts.append(t("Publicaciones y evolución reconstruida", "Publications and reconstructed evolution"))
    return " · ".join(parts)


@dataclass(slots=True)
class _Curve:
    """Staging buffers only. No copy of the scientific states or series histories."""
    unit: str
    x: list = field(default_factory=list)
    y: list = field(default_factory=list)
    details: list = field(default_factory=list)

    def append(self, sample):
        obs = sample.observation
        self.x.append(obs.time)
        self.y.append(obs.value)
        self.details.append(sample.detail)

    def freeze(self, key, label, style, group, period, connect, axes, empty, breaks=()):
        if empty:
            missing = empty.keys() - set(self.x)
            self.x.extend(missing)
            self.y.extend([None] * len(missing))
            self.details.extend([""] * len(missing))
        order = sorted(range(len(self.x)), key=self.x.__getitem__)
        x, y, details = [], [], []
        for i in order:
            if (connect and period and x and y[-1] is not None and self.y[i] is not None
                    and (self.x[i] in breaks or self.x[i] - x[-1] > period + 1e-8)):
                x.append(self.x[i])
                y.append(None)
                details.append("")
            x.append(self.x[i])
            y.append(self.y[i])
            details.append(self.details[i])
        times = tuple(x)
        captions = ()
        if any(isinstance(item, tuple) for item in details):
            captions = tuple(tuple(item[i] if isinstance(item, tuple) else item for item in details)
                             for i in (0, 1))
            details = captions[0]
        return Series(key, label[0], self.unit, axes.setdefault(times, times), tuple(y), labels=label,
                      kind="count" if self.unit == "count" else "individual",
                      details=tuple(details) if any(details) else (), detail_labels=captions,
                      group=group, style_key=style, connect=connect)


def _levels(projection):
    spec = projection.spec
    levels = set()
    if "median" in spec.statistics:
        levels.add(50.)
    if set(spec.statistics).intersection({"band", "percentile"}):
        levels.update(spec.percentiles)
        if not spec.percentiles or "band" in spec.statistics and len(set(spec.percentiles)) < 2:
            raise Unavailable("Elige dos percentiles distintos para la banda.",
                              "Choose two distinct percentiles for the band.")
    return tuple(sorted(levels))


def _validate(ctx):
    spec = ctx.spec
    if not ctx.reducing:
        return
    if not spec.statistics:
        raise Unavailable("Selecciona una estadística.", "Select a statistic.")
    if spec.weighting in SEEDS:
        if spec.by_entity:
            raise Unavailable("Los identificadores individuales son locales. Agrupa las semillas sin entidad.",
                              "Individual IDs are local. Group seeds without entity grouping.")
        if any(s.condition is None or s.seed is None or not s.scenario or not s.variant for s in ctx.scopes):
            raise Unavailable("Se requieren escenario, condición, variante y semilla. Usa el lote validado.",
                              "Scenario, condition, variant and seed required. Use the validated batch.")
        if spec.weighting == "paired":
            variants = {scope.variant for scope in ctx.scopes}
            if spec.baseline not in variants or len(variants) < 2:
                raise Unavailable("Selecciona la variante de referencia y al menos otra variante.",
                                  "Select the baseline and at least one other variant.")
    elif "ci" in spec.statistics:
        ctx.warn("El IC de Student requiere dos o más semillas válidas.",
                 "Student’s CI requires two or more valid seeds.")
    if not ctx.is_member and (spec.by_entity or spec.weighting == "life"):
        raise Unavailable("Esta métrica ya es un valor por publicación. No tiene vidas individuales.",
                          "This metric is already one value per publication. It has no individual lives.")
    if "count" in spec.statistics and not ctx.only_count:
        ctx.warn("Consulta n en el cursor. Para su propia escala, elige solo el recuento.",
                 "Read n at the cursor. Select count alone for its own scale.")


def _stat_series(ctx, rows, bounds, period, key, title, group, style, breaks=()):
    """Display temporal reductions at t, interval reductions as labelled horizontal guides."""
    spec = ctx.spec
    first = rows[0]
    interval = first.time is None
    empty = ctx.empty.get(first.scope, {}) if spec.weighting == "instant" else {}
    if interval:
        start, end = bounds
        times = (start,) if start == end else (start, end)
        rows = [first] * len(times)
    elif empty:
        grid = {r.time: r for r in rows}
        times = tuple(sorted(grid.keys() | empty.keys()))
        rows = [grid.get(t) for t in times]
    else:
        times = tuple(r.time for r in rows)
    # A grid gap is a rendering boundary and must not enter summarize().
    if not interval and period:
        xs, separated = [], []
        for stamp, row in zip(times, rows, strict=True):
            if xs and (stamp in breaks or stamp - xs[-1] > period + 1e-8):
                xs.append(stamp)
                separated.append(None)
            xs.append(stamp)
            separated.append(row)
        times, rows = tuple(xs), separated
    def support(stamp, row):
        if stamp in empty:
            return "n=0/0" if empty[stamp] == 0 else "n=—"
        return "" if row is None else f"n={row.n}/{row.potential}"

    details = tuple(support(t, r) for t, r in zip(times, rows, strict=True))

    def caption(suffix):
        interval_label = ("Intervalo", "Interval")
        labels = tuple(" · ".join(filter(None, (title[i], interval_label[i] if interval else "", suffix[i])))
                       for i in (0, 1))
        return dict(label=labels[0], labels=labels)

    def percentile(value, language):
        return "P" + exact(value, language)

    connect = interval or bool(period) and not ctx.evolution
    common = dict(unit=first.unit, x=times, details=details, group=group, style_key=style,
                  connect=connect, interval=interval)

    def column(get_value):
        return tuple(get_value(row) if row is not None else None for row in rows)

    for stat in spec.statistics:
        if stat == "count":
            if ctx.only_count:
                counts = tuple(empty[t] if t in empty else (r.n if r is not None else None)
                               for t, r in zip(times, rows, strict=True))
                yield Series(f"{key}|count", unit="count", x=times, y=counts, kind="count",
                             details=details, group=group, style_key=style,
                             connect=interval, interval=interval, **caption(_STATISTICS[stat]))
        elif stat in {"mean", "median"}:
            values = column(lambda r: r.mean if stat == "mean" else dict(r.percentiles)[50.])
            yield Series(f"{key}|{stat}", y=values, kind=stat, **caption(_STATISTICS[stat]), **common)
        elif stat == "percentile":
            for level in spec.percentiles:
                values = column(lambda r: dict(r.percentiles)[level])
                labels = tuple(percentile(level, language) for language in ("es", "en"))
                yield Series(f"{key}|p{level}", y=values, kind=stat, **caption(labels), **common)
        elif stat in {"ci", "band"}:
            if stat == "ci":
                low = column(lambda r: r.ci95_low)
                high = column(lambda r: r.ci95_high)
                if not any(value is not None for value in low):
                    ctx.warn("El IC de Student requiere dos o más semillas válidas.",
                             "Student’s CI requires two or more valid seeds.")
                    continue
                labels = _STATISTICS[stat]
            else:
                lo, hi = min(spec.percentiles), max(spec.percentiles)
                low, high = (column(lambda r: dict(r.percentiles)[level]) for level in (lo, hi))
                labels = tuple(f"{percentile(lo, lang)}–{percentile(hi, lang)} · {kind}"
                               for lang, kind in (("es", "Dispersión"), ("en", "Spread")))
            yield Series(f"{key}|{stat}", y=column(lambda r: r.mean), kind=stat,
                         low=low, high=high, **caption(labels), **common)


class _Panel:
    """Build series from one streaming projection, without reducing on-screen curves."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.curves, self.titles, self.extents = {}, {}, {}
        self.last_partner = {}
        self.has_partner = set()
        self.breaks = defaultdict(set)
        self.groups = _contexts(ctx.scopes)
        self.captions = _captions(ctx.scopes, ctx.metadata)
        self.single_design = len({(s.source, s.scenario, s.condition, s.variant, s.policy)
                                  for s in ctx.scopes}) == 1
        self.attributes = {}
        self.unit = None

    def _rows(self):
        ctx = self.ctx
        for index, sample in enumerate(ctx):
            if index % 512 == 0:
                ctx.control.checkpoint(index, stage="samples")
            obs = sample.observation
            if self.unit is None:
                self.unit = obs.unit
            elif self.unit != obs.unit:
                raise Unavailable("Hay unidades incompatibles. Usa paneles separados para cada orden p.",
                                  "Incompatible units. Use separate panels for each order p.")
            key = obs.scope, obs.metric, obs.entity
            if sample.partner is not None:
                self.has_partner.add(key)
                previous = self.last_partner.get(key)
                if previous is not None and previous != sample.partner:
                    self.breaks[key].add(obs.time)
                self.last_partner[key] = sample.partner
            elif ctx.spec.metric == "aoi" and ctx.spec.population == "object":
                self.last_partner.pop(key, None)
            if obs.metric not in self.titles:
                self.titles[obs.metric] = sample.labels, sample.style
                self.attributes[obs.metric] = dict(obs.method.parameters).get("attribute", "")
            if ctx.raw and sample.target != "aggregate":
                if key not in self.curves:
                    self.curves[key] = _Curve(obs.unit)
                self.curves[key].append(sample)
            if ctx.reducing and sample.target != "individual":
                extent = self.extents.get(obs.scope)
                if extent is None:
                    self.extents[obs.scope] = [obs.time, obs.time]
                else:
                    if obs.time < extent[0]:
                        extent[0] = obs.time
                    if obs.time > extent[1]:
                        extent[1] = obs.time
                yield obs

    def _reductions(self):
        ctx = self.ctx
        spec = ctx.spec
        projected = self._rows()
        if not ctx.reducing:
            for _ in projected:
                pass
            return
        kwargs = dict(weighting=spec.weighting, by_entity=spec.by_entity, percentiles=_levels(ctx),
                      baseline=spec.baseline if spec.weighting == "paired" else None, control=ctx.control)
        if spec.weighting in SEEDS:
            try:
                yield from summarize(projected, **kwargs)
            except ValueError as error:
                messages = {
                    "Incompatible units, populations or methods for one metric.":
                        "Selecciona la misma población y método para todas las semillas y variantes.",
                    "Paired variants must share the same reference.":
                        "Las variantes pareadas deben tener las mismas referencias en cada instante.",
                    "No matching baseline for this source, scenario, condition and metric.":
                        "Falta la variante de referencia en un grupo seleccionado.",
                    "Multiple executions of a variant cannot count as independent seeds.":
                        "Varias ejecuciones de la misma variante y semilla no son semillas independientes.",
                }
                if str(error) not in messages:
                    raise
                raise Unavailable(messages[str(error)], str(error)) from error
            return
        # A validated CSV groups each seed, but its variants and times may
        # interleave. Keep at most that block when separating local selections.
        def block_id(obs):
            s = obs.scope
            return s.source, s.scenario, s.condition, s.seed

        if len(ctx.scopes) == 1:
            yield from summarize(self._local_rows(projected), **kwargs)
            return
        for _, block in groupby(projected, block_id):
            groups = defaultdict(list)
            for obs in block:
                groups[obs.scope].append(obs)
            for rows in groups.values():
                yield from summarize(self._local_rows(rows), **kwargs)

    def _local_rows(self, rows):
        """Explicit selections already retain every publication. For a dynamic
        population, complete the publication support only for real observed IDs."""
        ctx = self.ctx
        if ctx.selected or not ctx.spec.by_entity or ctx.spec.weighting != "publication":
            yield from rows
            return
        grid, seen = set(), {}
        for obs in rows:
            grid.add(obs.time)
            key = obs.entity, obs.metric
            if key not in seen:
                seen[key] = obs, set()
            seen[key][1].add(obs.time)
            yield obs
        for example, stamps in seen.values():
            empty = ctx.empty.get(example.scope, {})
            for t in (grid | empty.keys()) - stamps:
                yield replace(example, time=t, value=None, contributors=None, reference_ids=None,
                              eligible=None if t in empty and empty[t] is None else False, missing_reason="absent")

    def _title(self, key, group, captions, scopes, *, aggregate=False):
        scope, metric, entity = key
        spec = self.ctx.spec
        titles, style = self.titles[metric]
        parameters = self.ctx.grid_parameters.get(metric)
        reference = False
        if parameters is not None:
            reference = spec.metric == "sensitivity" and all(self.ctx.parameters[s] == parameters for s in scopes)
            if not any(titles):
                titles = ("GOSPA recalculado", "Recalculated GOSPA") if spec.metric == "sensitivity" else (
                    "GOSPA de subconjunto", "Subset GOSPA")
            if spec.metric == "sensitivity" and len(self.ctx.grid) == 1:
                titles = tuple(parameter_label(parameters, language, ("c",)) for language in ("es", "en"))
            if reference:
                titles = titles[0] + " · Corte original", titles[1] + " · Original cutoff"
        if entity is not None:
            style = entity.identifier
            name = entity.identifier
            if entity.kind == "object":
                name = self.ctx.names.get(scope, {}).get(entity.identifier, entity.identifier)
            if len(spec.attributes) > 1 and spec.metric == "aoi":
                titles = tuple(f"{name} · {title}" for title in titles)
                style += "|" + self.titles[metric][1]
            else:
                titles = (name,) * 2
        # If the header fully identifies the quantity, the statistic itself
        # is the only remaining label. A member or a grid cell is still named.
        scalar = spec.metric in {"gospa", "localisation", "missed", "false"}
        if aggregate and entity is None and (scalar or spec.metric == "aoi" and len(spec.attributes) == 1):
            titles = ("", "")
        if len(self.ctx.scopes) > 1:
            if not (aggregate and spec.weighting in SEEDS and self.single_design):
                if scalar:
                    titles = ("", "")
                titles = tuple(" · ".join(filter(None, (title, caption)))
                               for title, caption in zip(titles, captions, strict=True))
            style = f"{group}|{style}"
        metadata = dict(scope=scope, entity=entity, captions=captions, attribute=self.attributes[metric],
                        reference=reference, parameters=parameters)
        return titles, style, metadata

    def build(self):
        ctx = self.ctx
        grouped = defaultdict(list)
        for row in self._reductions():
            grouped[row.scope, row.metric, row.entity].append(row)
        for scope, missing in ctx.empty.items():
            if scope in self.extents:
                a, b = self.extents[scope]
                self.extents[scope] = [min(a, min(missing)), max(b, max(missing))]
        result, axes = [], {}
        for i, (key, curve) in enumerate(self.curves.items()):
            if i % 128 == 0:
                ctx.control.checkpoint(i, len(self.curves), "curves")
            scope, metric, entity = key
            period = ctx.periods[scope]
            group = self.groups[scope]
            title, style, metadata = self._title(key, group, self.captions[scope], (scope,))
            connect = bool(period) and not ctx.evolution and curve.unit != "count"
            if curve.unit == "count" and len(self.curves) > 1:
                style = "group:" + style
            if ctx.spec.metric == "aoi" and ctx.spec.population == "object":
                connect = connect and len(curve.x) > 1 and key in self.has_partner
            series = curve.freeze(repr(key), title, style, group, period, connect, axes,
                                  ctx.empty.get(scope), self.breaks.get(key, ()))
            result.append(replace(series, step_period=period if curve.unit == "count" else None, **metadata))
        for series in ctx.evolution:
            captions, labels = self.captions[series.scope], series.labels
            if len(ctx.scopes) > 1:
                labels = tuple(f"{title} · {caption}" for title, caption in zip(labels, captions, strict=True))
            result.append(replace(series, group=self.groups[series.scope], captions=captions, labels=labels))
        aggregate_groups = _contexts(key[0] for key in grouped)
        aggregate_meta = {k[0]: ctx.metadata.get(rows[0].scopes[0]) for k, rows in grouped.items()}
        aggregate_captions = _captions(aggregate_groups, aggregate_meta)
        for i, (key, rows) in enumerate(grouped.items()):
            if i % 64 == 0:
                ctx.control.checkpoint(i, len(grouped), "curves")
            scope, metric, entity = key
            group = self.groups.get(scope) or aggregate_groups[scope]
            scopes = rows[0].scopes
            title, style, metadata = self._title(key, group, aggregate_captions[scope], scopes, aggregate=True)
            if len(grouped) > 1:
                style = "group:" + style
            bounds = min(self.extents[s][0] for s in scopes), max(self.extents[s][1] for s in scopes)
            periods = {ctx.periods[s] for s in scopes}
            period = periods.pop() if len(periods) == 1 else None
            breaks = ()
            if ctx.spec.metric == "aoi" and ctx.spec.population == "object":
                # Only a single selected object has an unambiguous track between
                # successive publications. Insert display gaps AFTER reduction.
                selected = ctx.selected.get(scope, ())
                member = entity or (next(iter(selected)) if len(selected) == 1 else None)
                pair_key = scope, metric, member
                if len(rows) < 2 or pair_key not in self.has_partner:
                    period = None
                breaks = self.breaks.get(pair_key, ())
            result.extend(replace(s, **metadata) for s in
                          _stat_series(ctx, rows, bounds, period, repr(key), title, group, style, breaks))
        if not result:
            if not ctx.notes:
                ctx.warn("Sin publicaciones o miembros en el intervalo seleccionado.",
                         "No publications or members in the selected interval.")
        elif not any(any(value is not None for value in series.y) for series in result):
            ctx.warn("No hay valores válidos para esta selección e intervalo.",
                     "No valid values for this selection and interval.")
        unit = "count" if ctx.only_count else (self.unit or "")
        descriptions = tuple(_description(ctx, i) for i in (0, 1))
        notes = tuple(" ".join(pair[i] for pair in ctx.notes) for i in (0, 1))
        times = tuple(sorted(ctx.populations))
        names = tuple(sorted((repr(scope), "object", key, name)
                             for scope, members in ctx.names.items() for key, name in members.items()))
        return PanelData(tuple(result), descriptions=descriptions, notes=notes, unit=unit,
                         originals=ctx.originals,
                         population_times=times, populations=tuple(tuple(ctx.populations[t]) for t in times),
                         member_names=names)


def localize(data: PanelData, language: str) -> PanelData:
    """Switch generated captions without opening a source or traversing sample arrays."""
    i = int(language.startswith("en"))
    series = tuple(replace(s, label=s.labels[i] if s.labels else s.label,
                           caption=s.captions[i] if s.captions else s.caption,
                           details=s.detail_labels[i] if s.detail_labels else s.details)
                   if s.detail_labels or s.labels and s.label != s.labels[i]
                   or s.captions and s.caption != s.captions[i] else s for s in data.series)
    events = data.events
    if events:
        from .study_events import EVENTS
        events = tuple(replace(e, label=EVENTS[e.kind][i],
                               lane=e.lane_labels[i] if e.lane_labels else e.lane,
                               detail=e.detail_labels[i] if e.detail_labels else e.detail)
                       if e.kind in EVENTS else e for e in events)
    return replace(data, series=series, events=events,
                   description=data.descriptions[i] if data.descriptions else data.description,
                   note=data.notes[i] if data.notes else data.note)


def _selection_series(sources, spec, language, control, subset, choices):
    """Use the all-time selector catalogue, even for an interval with absent objects."""
    from .study_selection import selection_label

    if not subset.series:
        return subset
    scopes = frozenset(s.scope for s in subset.series)
    if choices is None:
        choices = inventory(sources, scopes, control)["objects"]
    names = defaultdict(dict)
    selected = defaultdict(set)
    for row in choices:
        names[row.key.scope][row.key.identifier] = row.label
        if (row.key in spec.objects) != spec.exclude:
            selected[row.key.scope].add(row.key.identifier)

    def labelled(item, captions):
        labels = tuple(" · ".join(filter(None, (caption, item.captions[i] if len(scopes) > 1 else "")))
                       for i, caption in enumerate(captions))
        return replace(item, labels=labels, label=labels[int(language.startswith("en"))])

    original = ()
    if spec.compare_full:
        archived = StudySpec("gospa", scopes, spec.start, spec.end, mode="individual")
        full = compute(sources, archived, language, control)
        if not full.series:
            return full
        original = tuple(labelled(s, ("GOSPA original", "Original GOSPA")) for s in full.series)
    parameters = dict(subset.originals)
    reduced = []
    for series in subset.series:
        scope = series.scope
        if not names[scope] or parameters.get(scope) != series.parameters:
            reduced.append(series)
            continue
        if original and not spec.exclude and selected[scope] == names[scope].keys():
            continue
        captions = tuple(selection_label(selected[scope], names[scope], lang) for lang in ("es", "en"))
        reduced.append(labelled(series, captions))
    return replace(subset, series=original + tuple(reduced))


def compute(sources: tuple, spec: StudySpec, language: str, control: WorkControl, *, objects=None) -> PanelData:
    """Consume all iterators before returning. Cancellation and late read errors propagate."""
    control.checkpoint(stage="projection")
    individual_subset = spec.metric == "subset" and spec.mode == "individual"
    if spec.compare_full and not individual_subset:
        raise ValueError("La comparación exige una selección de objetos." if language.startswith("es")
                         else "Comparison requires an object selection.")
    if (spec.metric == "aoi" and spec.population != "original" and not spec.by_entity
            and spec.mode != "individual" and spec.weighting == "instant" and spec.statistics == ("count",)):
        # A valid empty publication has zero contributors. A missing one
        # has an unknown count. The AoI API preserves this distinction.
        spec = replace(spec, metric="contributors", mode="individual", evolution=False)
    try:
        projection = Projection(sources, spec, language, control)
        _validate(projection)
        panel = _Panel(projection).build()
    except Unavailable as issue:
        panel = PanelData(notes=issue.messages, originals=issue.originals)
    if individual_subset:
        panel = _selection_series(sources, spec, language, control, panel, objects)
    control.checkpoint(stage="projection_complete")
    return localize(panel, language)
