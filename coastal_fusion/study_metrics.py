"""One-pass projections from post hoc APIs for a scientific panel.

Keep support, assignments and measurements at their original precision. The
consumer can retain curves, reduce observations, or do both in the same scan.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
import math

from .analysis_contracts import Capability, Entity, Query
from .batch_export import AOI_COLUMNS
from .plot_readout import age_at as history_age
from .posthoc import ObjectSelection, attribute, cohorts, parameter_grid, recorded_parameters, sensitivity
from .posthoc_aoi import TRACK_STATES, aoi_at
from .posthoc_history import correspondence_events, track_evolution
from .posthoc_series import age_at, observations, original_observations
from .posthoc_statistics import Observation, summarize
from .study_models import Population, Series
from .study_names import batch_object_names, distinguish, object_names, parameter_label, variant_metadata


STORED = {"gospa", "components", "localisation", "missed", "false"}
ATTRIBUTION = {"attribution": "cost", "attribution_missed": "missed", "attribution_localisation": "localisation"}
AGE = {"aoi", "availability", "contributors", "coverage"}
OBJECTS = {*ATTRIBUTION, "identity_changes", "omitted_count", "subset"}
SEEDS = {"seed", "seed_series", "paired"}
METRIC_LABELS = {
    "gospa": ("GOSPA", "GOSPA"),
    "localisation": ("Localización", "Localisation"),
    "missed": ("Omisiones", "Omissions"),
    "false": ("Falsas trazas", "False tracks"),
    "position": ("Posición", "Position"),
    "coverage": ("Cobertura", "Coverage"),
    "radar_position": ("Posición radar", "Radar position"),
    "ais_position": ("Posición AIS", "AIS position"),
    "ais_identity": ("Identidad AIS", "AIS identity"),
    "eoir_classification": ("Clasificación EO/IR", "EO/IR classification"),
    "residual": ("Falsas residuales", "Residual false tracks"),
    "false_count": ("Falsas", "False tracks"),
    "omitted_count": ("Omitidas", "Omitted"),
    "identity_changes": ("Cambios de ID", "ID changes"),
}
_TRANSITION = {
    "start": ("inicio", "start"),
    "omitted": ("omisión", "omission"),
    "return": ("retorno", "return"),
    "return_changed": ("retorno con cambio", "return with change"),
    "change": ("cambio", "change"),
}
_AGE_ABSENCE = {
    "absent": ("Ausente", "Absent"),
    "excluded_state": ("Estado excluido", "Excluded state"),
    "missing_assignment": ("Sin asignación registrada", "No assignment available"),
    "unmatched": ("Sin pareja", "Unmatched"),
    "missing_attribute": ("Sin atributo", "Missing attribute"),
    "missing_origins": ("Sin orígenes registrados", "Missing recorded origins"),
    "missing_sensor_kind": ("Tipo de sensor desconocido", "Unknown sensor type"),
    "missing_snapshot": ("Sin estados publicados", "No published states"),
    "missing_publication": ("Sin publicación", "No publication"),
    "missing_reference": ("Sin referencia", "No reference"),
}


class Unavailable(ValueError):
    """Missing evidence or empty selection. A panel can explain this without a stack trace."""

    def __init__(self, es, en, *, originals=()):
        super().__init__(en)
        self.messages = es, en
        self.originals = originals


@dataclass(frozen=True, slots=True)
class Sample:
    observation: Observation
    labels: tuple[str, str]
    style: str
    detail: str | tuple[str, str] = ""
    target: str = "both"
    # Display boundary for a change of matched track. Not part of Observation.
    partner: str | None = None


def source_reader(source):
    # The aligned adapter borrows its already-open parent. Never reopen the
    # original path (it may be protected by a private, isolated WAL snapshot).
    return getattr(getattr(source, "_recording", source), "reader", None)


def settings(reader):
    if reader is None:
        return {}, {}
    return reader.configuration, {item["id"]: item.get("configuration", {}) for item in reader.executions()}


def _sensors(config):
    return {entry.get("node_id") or entry.get("source_id"): entry["kind"]
            for entry in config.get("sensors", ()) if entry.get("kind") in ("radar", "ais")
            and (entry.get("node_id") or entry.get("source_id"))}


def _age_population(point, explicit, metric):
    """Use exactly the members passed to observations, even for aggregate-only reads."""
    scope, kind = point.scope, point.kind
    attribute = "" if metric in {"coverage", "omitted_count"} else point.attribute
    if kind == "original":
        return Population(scope, kind, attribute, present=point.eligible, eligible=point.eligible,
                          contributors=point.available, reason=point.reason or "")
    selected = len(point.members)
    if point.eligible is None:
        return Population(scope, kind, attribute, explicit, selected if explicit else None,
                          reason=point.reason or "")
    coverage = metric == "coverage"
    omission = metric == "omitted_count"
    counts = point.available
    if coverage:
        counts = point.matched
    if omission:
        counts = point.eligible if point.matched is not None else None
    missing, absent, excluded, unmatched, contributors = [], [], [], [], []
    for member in point.members:
        key = member.entity.identifier
        if member.reason == "absent":
            absent.append(key)
        elif member.reason == "excluded_state":
            excluded.append(key)
        elif member.reason == "unmatched":
            unmatched.append(key)
        elif member.reason == "missing_attribute" and not (coverage or omission):
            missing.append(key)
        if counts is not None and member.eligible and (omission or
                (member.track is not None if coverage else member.age is not None)):
            contributors.append(key)
    # A matched object in a CSV may have no individual snapshot. The coverage
    # is still known. Missing ages or partial origin data are never imputed.
    return Population(scope, kind, attribute, explicit, selected, selected - len(absent), point.eligible,
                      contributors=counts, missing=None if coverage or omission else point.missing_attribute,
                      excluded=len(excluded), absent=len(absent), unmatched=point.unmatched,
                      absent_ids=tuple(absent), missing_ids=tuple(missing), excluded_ids=tuple(excluded),
                      unmatched_ids=tuple(unmatched), contributor_ids=tuple(contributors),
                      reason="" if (coverage or omission) and point.matched is not None else point.reason or "")


def _object_population(row, selection, reason, *, contributors=None, unmatched=None):
    """Selection support for a fixed subset or assignment.

    An exclusion describes the selected IDs, not the complement being
    reevaluated. Only an attribution has a per-object numerical contribution.
    """
    selected = len(selection.entities) if selection else None
    if reason or row.truth_ids is None:
        return Population(row.scope, "object", explicit=bool(selection), selected=selected, reason=reason or "")
    present, missing, excluded = len(row.truth_ids), (), ()
    if selection:
        ids = set(row.truth_ids)
        missing = tuple(sorted(e.identifier for e in selection.entities if e.identifier not in ids))
        present = selected - len(missing)
        if selection.exclude:
            excluded = tuple(sorted(e.identifier for e in selection.entities if e.identifier in ids))
    return Population(row.scope, "object", explicit=bool(selection), selected=selected if selection else present,
                      present=present, eligible=None if selection and selection.exclude else present,
                      contributors=len(contributors) if contributors is not None else None,
                      excluded=len(excluded), absent=len(missing), unmatched=len(unmatched) if unmatched is not None else None,
                      absent_ids=missing, excluded_ids=excluded, unmatched_ids=unmatched or (),
                      contributor_ids=contributors or ())


def _number(value):
    return "—" if value is None else str(value)


def _members(spec):
    """Only the relevant selector narrows a query, never stale selections in another view."""
    if spec.metric in OBJECTS or spec.metric in AGE and spec.population == "object":
        return "object", spec.objects
    if spec.metric in AGE and spec.population == "track":
        return "track", spec.tracks
    return None, None


def selected_scopes(sources, requested):
    seen = set()
    for source in sources:
        scopes = frozenset(source.info.scopes)
        if requested is not None:
            scopes = scopes.intersection(requested)
        if not scopes:
            continue
        if seen.intersection(scopes):
            raise ValueError("Duplicate analysis scope.")
        seen.update(scopes)
        yield source, scopes


class Projection:
    """One request only. Keys always retain source, variant and execution identity."""

    def __init__(self, sources, spec, language, control):
        self.spec, self.language, self.control = spec, language, control
        self.notes, self.origins, self.parameters = {}, set(), {}
        self.settings_labels, self.grid_parameters, self.names = {}, {}, {}
        self.populations, self.previous = defaultdict(list), {}
        self.restricted = set()
        self.periods, self.evolution = {}, []
        # A member projection has no row at an empty publication. Keep the
        # exact grid separately, including the distinction absent vs empty.
        self.empty = defaultdict(dict)
        self.sensors = {}
        self.query = Query(spec.scopes, spec.start, spec.end)
        metric = spec.metric
        self.is_member = metric in ATTRIBUTION or metric == "aoi" and spec.population != "original"
        self.only_count = spec.mode != "individual" and spec.statistics == ("count",)
        self.reducing = (spec.mode != "individual" and
                         (self.is_member or spec.weighting != "instant" or self.only_count))
        self.raw = not self.only_count and (not self.reducing or spec.mode != "aggregate")
        kind, selection = _members(spec)
        scopes = spec.scopes
        self.selected = {}
        if selection is not None:
            groups = defaultdict(set)
            for entity in selection:
                if entity.kind != kind:
                    raise ValueError(self.text("Tipo de selección incompatible.", "Incompatible selection type."))
                groups[entity.scope].add(entity)
            self.selected = {key: frozenset(group) for key, group in groups.items()}
            scopes = frozenset(groups) if scopes is None else scopes.intersection(groups)
        self.sources = tuple(selected_scopes(sources, scopes))
        self.scopes = frozenset(scope for _, group in self.sources for scope in group)
        self.metadata = variant_metadata(source for source, _ in self.sources)
        if not self.scopes:
            raise Unavailable("Selección vacía en los ámbitos activos.", "Empty selection in active scopes.")
        if metric == "subset" and not self.selected:
            raise Unavailable("Selecciona los objetos que deseas incluir o excluir.",
                              "Select the objects to include or exclude.")
        self.filters = {scope: ObjectSelection(entities, metric == "subset" and spec.exclude)
                        for scope, entities in self.selected.items() if scope in self.scopes and metric in OBJECTS}
        if metric in {"sensitivity", "subset"}:
            self.grid = parameter_grid(cutoffs=spec.cutoffs, orders=spec.orders, alphas=spec.alphas)
            self.common = tuple(k for k in ("c", "p", "alpha") if len({getattr(p, k) for p in self.grid}) == 1)
            varying = tuple(k for k in ("c", "p", "alpha") if k not in self.common)
            self.grid_labels = {p: tuple(parameter_label(p, lang, varying) for lang in ("es", "en"))
                                for p in self.grid}
            self.grid_styles = {p: parameter_label(p, "en") for p in self.grid}
        if metric in AGE and (not spec.attributes or not set(spec.attributes).issubset(AOI_COLUMNS)):
            raise Unavailable("Selecciona atributos de edad.", "Select age attributes.")
        if metric in AGE and spec.population not in {"object", "track", "original"}:
            raise ValueError(self.text("Población de edad desconocida.", "Unknown age population."))
        if metric == "coverage" and spec.population != "object":
            raise Unavailable("La cobertura requiere objetos de referencia.",
                              "Coverage requires reference objects.")
        for source, group in self.sources:
            self._prepare(source, group)
        if self.restricted:
            es, en = (", ".join(sorted({parameter_label(p, lang, ("c", "p")) for p in self.restricted}))
                      for lang in ("es", "en"))
            raise Unavailable(f"Sin posiciones solo puedes variar α conservando {es}.",
                              f"Without positions only α can vary. Keep {en}.", originals=self.originals)

    @property
    def originals(self):
        return tuple(sorted(self.parameters.items(), key=lambda item: repr(item[0])))

    def text(self, es, en):
        return es if self.language.startswith("es") else en

    def warn(self, es, en):
        self.notes[es, en] = None

    def _prepare(self, source, group):
        spec, metric = self.spec, self.spec.metric
        caps = source.info.capabilities
        states = {Capability.TRACK_STATES, Capability.REFERENCE_STATES} <= caps
        if Capability.PUBLICATIONS not in caps:
            raise Unavailable("Sin publicaciones. Solo hay referencias o metadatos.",
                              "No publications. Only reference data or metadata are available.")
        if metric in STORED:
            if Capability.GOSPA not in caps:
                raise Unavailable("GOSPA no se guardó. Con estados y referencia puedes usar Sensibilidad.",
                                  "No stored GOSPA. With states and reference, use Sensitivity.")
        elif metric in AGE and spec.population == "original":
            if Capability.AOI_MEANS not in caps:
                raise Unavailable("Sin medias archivadas. Consulta la AoI por traza.",
                                  "No archived means. Use track AoI.")
            if metric == "contributors" and set(spec.attributes) != {"position"}:
                raise Unavailable("Solo se puede deducir n para la posición conjunta. Usa edades individuales.",
                                  "Only combined position supports an inferred n. Use individual ages.")
        elif metric in AGE and metric != "coverage" and Capability.TRACK_AGES not in caps:
            raise Unavailable("Sin edades individuales. Usa las medias originales, sus indicadores o la cobertura.",
                              "No individual ages. Use stored means, their flags or coverage.")
        if metric not in STORED and (metric not in AGE or spec.population == "object"):
            if not states and Capability.ASSIGNMENTS not in caps:
                raise Unavailable("Se requieren parejas o ambos conjuntos de posiciones. Consulta la AoI por traza.",
                                  "Requires assignments or both sets of positions. Track AoI may be available.")
            self.origins.add("stored" if Capability.ASSIGNMENTS in caps else "reconstructed")
            if not states and metric in {"subset", "attribution", "attribution_localisation"}:
                raise Unavailable("Faltan posiciones individuales. El lote permite atribuir omisiones y ver falsas.",
                                  "Individual positions missing. The batch supports omission and false costs.")
        reader = source_reader(source)
        default, configs = settings(reader)
        campaign = getattr(reader, "metadata", {}).get("campaign_configuration") or {}
        batch = batch_object_names(source, self.control) if _members(spec)[0] == "object" else {}
        for scope in group:
            cfg = configs.get(scope.execution, default)
            objects = object_names(cfg, campaign) or batch.get((scope.scenario, scope.condition, scope.seed))
            if objects:
                self.names[scope] = distinguish(objects, str)
            self.periods[scope] = getattr(source, "period", None) or cfg.get("fusion_period")
            self.sensors[scope] = _sensors(cfg)
            if metric == "identity_changes" and not self.periods[scope]:
                raise Unavailable("Falta el periodo de publicación para detectar cambios de ID.",
                                  "The publication period is required to detect ID changes.")
            if metric not in AGE or spec.population == "object":
                original = recorded_parameters(source.gospa_parameters(scope))
                self.parameters[scope] = original
                self.settings_labels[scope] = tuple(parameter_label(original, lang) for lang in ("es", "en"))
                if metric == "sensitivity" and not states and any(
                        (p.c, p.p) != (original.c, original.p) for p in self.grid):
                    self.restricted.add(original)
        if metric == "sensitivity" and not states:
            self.warn("Cambio de α derivado del total archivado.", "α adjustment derived from the stored total.")

    def __iter__(self):
        spec = self.spec
        for source, group in self.sources:
            self.control.checkpoint(stage="projection")
            query = replace(self.query, scopes=group)
            if spec.metric in STORED:
                fields = ("localisation", "missed", "false") if spec.metric == "components" else (spec.metric,)
                for obs in original_observations(source, fields, query, control=self.control):
                    yield Sample(obs, METRIC_LABELS[obs.metric], obs.metric, self.settings_labels[obs.scope])
            elif spec.metric == "identity_changes":
                yield from self._changes(source, query)
            elif spec.metric in AGE and spec.population != "object":
                for row in source.publications(query, control=self.control):
                    yield from self._ages(row)
                if spec.metric == "aoi" and spec.evolution and spec.population == "track" and not self.only_count:
                    self._history(source, group)
            else:
                for fixed in cohorts(source, query, control=self.control):
                    if spec.metric in AGE:
                        yield from self._ages(fixed.row, fixed)
                    else:
                        yield from self._costs(fixed)
        self.control.checkpoint(stage="projection_complete")

    def _remember(self, time, population):
        # Usually only the ages change. Reuse an identical immutable support
        # across consecutive grid points without retaining a second sample grid.
        key = population.scope, population.attribute
        previous = self.previous.get(key)
        if previous == population:
            population = previous
        else:
            self.previous[key] = population
        self.populations[time].append(population)

    def _age_detail(self, point, index):
        def text(es, en):
            return (es, en)[index]

        if self.spec.metric == "coverage":
            return text("Parejas ", "Matched ") + f"{_number(point.matched)}/{_number(point.eligible)}"
        if point.kind == "original":
            detail = text("Confirmadas ", "Confirmed ") + _number(point.eligible)
            if point.available is not None:
                detail += f" · n={point.available}"
            return detail
        detail = f"n={_number(point.available)}/{_number(point.eligible)}"
        if point.kind == "object":
            detail += text(" · Parejas ", " · Matched ") + _number(point.matched)
            detail += text(" · Sin pareja ", " · Unmatched ") + _number(point.unmatched)
        if point.missing_attribute is not None:
            detail += text(" · Sin atributo ", " · No attribute ") + str(point.missing_attribute)
        return detail

    def _ages(self, row, fixed=None):
        spec = self.spec
        for name in spec.attributes:
            kwargs = dict(kind=spec.population, entities=self.selected.get(row.scope),
                          sensor_kinds=self.sensors[row.scope],
                          states=(spec.states or None) if spec.population == "track" else None)
            point = age_at(fixed, name, **kwargs) if fixed is not None else aoi_at(row, name, **kwargs)
            self._remember(row.time, _age_population(point, row.scope in self.selected, spec.metric))
            detail = (self._age_detail(point, 0), self._age_detail(point, 1)) if self.raw else ""
            label = METRIC_LABELS["coverage" if spec.metric == "coverage" else name]
            if not self.is_member:
                field = {"coverage": "coverage", "contributors": "available", "aoi": "mean",
                         "availability": "original_available" if spec.population == "original" else "availability"}
                obs, = observations((point,), field[spec.metric])
                if spec.population == "original" or spec.weighting == "paired":
                    obs = replace(obs, reference_ids=row.truth_ids)
                yield Sample(obs, label, name, detail)
                continue
            if point.reason in {"missing_origins", "missing_sensor_kind"}:
                self.warn("Faltan orígenes incorporados o el tipo de sensor. No se calcula una media parcial.",
                          "Missing incorporated origins or sensor type. A partial mean is unavailable.")
            if not point.members or point.eligible is None:
                self.empty[row.scope][row.time] = point.eligible
            # Preserve the publication support even when there are zero tracks.
            # Using the API's publication mean also preserves its check against
            # partial source histories. Never give an absent member a made-up ID.
            publication = (self.reducing and not spec.by_entity and spec.weighting in SEEDS | {"publication"})
            if publication:
                mean, = observations((point,), "mean")
                if spec.weighting == "paired":
                    mean = replace(mean, reference_ids=row.truth_ids)
                yield Sample(mean, label, name, target="aggregate")
                if not self.raw:
                    continue
            target = "individual" if publication else "both"
            for obs, member in zip(observations((point,), "age"), point.members, strict=True):
                partner = member.track.identifier if point.kind == "object" and member.track else None
                info = detail
                if self.raw and member.reason:
                    info = _AGE_ABSENCE[member.reason]
                    if member.reason == "excluded_state" and member.state == "candidate":
                        info = ("Candidata excluida", "Candidate excluded")
                if self.raw and partner:
                    info = tuple(f"{partner} · {caption}" for caption in info)
                if point.available is None and obs.value is not None and self.reducing and not publication:
                    if self.raw:
                        yield Sample(obs, label, name, info, "individual", partner)
                    gap = replace(obs, value=None, missing_reason=point.reason, contributors=None)
                    yield Sample(gap, label, name, target="aggregate")
                else:
                    yield Sample(obs, label, name, info, target, partner)

    def _costs(self, fixed):
        metric, scope = self.spec.metric, fixed.row.scope
        selection = self.filters.get(scope)
        if metric in {"sensitivity", "subset"}:
            if selection:
                self._remember(fixed.row.time, _object_population(fixed.row, selection, fixed.reason))
            for result in sensitivity(fixed, self.grid, selection=selection, control=self.control):
                obs, = observations((result,), "total")
                self.grid_parameters[obs.metric] = result.parameters
                label = self.grid_labels[result.parameters]
                detail = ""
                if self.raw and result.references is not None and result.estimates is not None:
                    objects = f"{result.original_references}→{len(result.references)}"
                    tracks = f"{result.original_estimates}→{len(result.estimates)}"
                    residuals = ", ".join(result.residual_ids) or "0"
                    if result.changes:
                        names = self.names.get(scope, {})
                        residuals += " · " + ", ".join(f"{names.get(key, key)} {_number(before)}→{_number(after)}"
                                                       for key, before, after in result.changes)
                    detail = (f"Objetos {objects} · Trazas {tracks} · Residuales {residuals}",
                              f"Objects {objects} · Tracks {tracks} · Residuals {residuals}")
                yield Sample(obs, label, self.grid_styles[result.parameters], detail)
            return
        if metric == "omitted_count":
            point = age_at(fixed, kind="object", entities=self.selected.get(scope))
            self._remember(point.time, _age_population(point, scope in self.selected, metric))
            obs, = observations((point,), "unmatched")
            detail = (f"Objetos elegibles {_number(point.eligible)}", f"Eligible objects {_number(point.eligible)}")
            yield Sample(obs, METRIC_LABELS[metric], metric, detail)
            return
        costs = attribute(fixed, selection)
        if metric in ATTRIBUTION:
            yield from self._attribution(fixed.row, costs, selection)
        elif metric in {"residual", "false_count"}:
            field = "false" if metric == "residual" else "residual_count"
            obs, = observations((costs,), field)
            if self.spec.weighting == "paired":
                obs = replace(obs, reference_ids=fixed.row.truth_ids)
            yield Sample(obs, METRIC_LABELS[metric], metric, ", ".join(costs.residual_ids or ()))
        else:
            raise ValueError(self.text("Métrica desconocida.", "Unknown metric."))

    def _attribution(self, row, costs, selection):
        """Retain missing publications without treating absence as an omission."""
        spec = self.spec
        field = ATTRIBUTION[spec.metric]
        unit = dict(costs.method.parameters)["cost_unit"]
        rows = tuple(observations((costs,), field))
        contributing = tuple(obs.entity.identifier for obs in rows if obs.value is not None)
        unmatched = tuple(obj.truth_id for obj in costs.objects if obj.track_id is None)
        self._remember(row.time, _object_population(row, selection, costs.reason,
                                                   contributors=contributing, unmatched=unmatched))
        if not rows:
            self.empty[row.scope][row.time] = None if costs.reason else 0
        # For an unspecified population there may not be a single object ID
        # in a seed. Use a scalar per publication, including these empty ones.
        # This is the same reduction order as the phase-2 seed estimators.
        scalar = (self.reducing and selection is None and not spec.by_entity
                  and spec.weighting in SEEDS | {"publication"})
        if scalar:
            value = None
            if rows:
                result, = summarize(rows, weighting="instant")
                value = result.mean
            mean = Observation(row.scope, row.time, value, f"attribution.{field}.mean", unit,
                               costs.method, reference_ids=row.truth_ids,
                               missing_reason=(costs.reason or "no_eligible") if value is None else None)
            yield Sample(mean, ("", ""), spec.metric, target="aggregate")
            if not self.raw:
                return
        for obs, obj in zip(rows, costs.objects, strict=True):
            if spec.weighting == "paired":
                obs = replace(obs, reference_ids=row.truth_ids)
            detail = obj.track_id or ("Omisión", "Omission")
            yield Sample(obs, ("", ""), spec.metric, detail, "individual" if scalar else "both")
        if selection and len(rows) < len(selection.entities):
            present = frozenset(obj.truth_id for obj in costs.objects)
            # Stable presentation of initially absent series across interpreter restarts.
            for entity in sorted(selection.entities, key=lambda e: e.identifier):
                if entity.identifier not in present:
                    gap = Observation(row.scope, row.time, None, f"attribution.{field}", unit, costs.method,
                                      entity, None if costs.reason else False,
                                      row.truth_ids if spec.weighting == "paired" else present,
                                      costs.reason or "absent")
                    yield Sample(gap, ("", ""), spec.metric)

    def _changes(self, source, query):
        # Start at the execution origin: a return just inside the window may
        # refer to a track last seen before it, even after several omissions.
        rows = cohorts(source, replace(query, start=None), control=self.control)
        key = lambda item: (item.row.scope.scenario, item.row.scope.condition, item.row.scope.seed)
        for _, block in groupby(rows, key):
            by_scope = defaultdict(list)
            for fixed in block:
                by_scope[fixed.row.scope].append(fixed)
            for scope, items in by_scope.items():
                items.sort(key=lambda item: item.row.time)
                selection = self.filters.get(scope)
                events = defaultdict(list)
                for change in correspondence_events(items, period=self.periods[scope],
                                                     selection=selection, control=self.control):
                    events[change.time].append(change)
                for fixed in items:
                    row = fixed.row
                    if not query.accepts(scope, row.time):
                        continue
                    costs = attribute(fixed, selection)
                    self._remember(row.time, _object_population(row, selection, costs.reason))
                    changes = events.get(row.time, ())
                    value = None if costs.reason else sum(c.event in {"change", "return_changed"} for c in changes)
                    method = replace(costs.method, name="identity_changes",
                                     aggregation="changes and returns with a different track per publication",
                                     weighting="one change per selected object",
                                     parameters=(*costs.method.parameters, ("period_s", str(self.periods[scope]))))
                    obs = Observation(scope, row.time, value, "identity_changes", "count", method,
                                      reference_ids=row.truth_ids, missing_reason=costs.reason)
                    names = self.names.get(scope, {})
                    detail = tuple(" · ".join(f"{names.get(c.entity.identifier, c.entity.identifier)} "
                                              f"{_TRANSITION[c.event][i]} {_number(c.previous_track)}→{_number(c.track)}"
                                              for c in changes)
                                   for i in (0, 1)) if changes else ""
                    yield Sample(obs, METRIC_LABELS["identity_changes"], "identity_changes", detail)

    def _history(self, source, group):
        """Overlay only a complete execution ledger. Never use knots for statistics."""
        spec = self.spec
        reader = source_reader(source)
        if (reader is None or len(source.info.scopes) != 1
                or Capability.REPORTS not in source.info.capabilities):
            self.warn("Sin historial inequívoco de una ejecución. Se muestran las publicaciones.",
                      "No unambiguous single-run ledger. Showing publications.")
            return
        scope, = group
        entities = self.selected.get(scope)
        candidate = bool(spec.states)
        if candidate and (frozenset(spec.states) != TRACK_STATES or not entities or len(entities) != 1):
            self.warn("Para incluir candidatas, selecciona una traza y todos sus estados.",
                      "For candidate history select one track and all its states.")
            return
        from .analysis_queries import recorded_incorporations
        ledger = recorded_incorporations(reader)
        self.control.checkpoint(stage="evolution")
        if not ledger:
            self.warn("Sin incorporaciones registradas. Solo se muestran publicaciones.",
                      "No recorded incorporations. Showing publications only.")
            return
        end = reader.last_time
        if end is None or spec.start is not None and end < spec.start:
            return
        if spec.end is not None:
            end = min(end, spec.end)
        period = self.periods[scope]
        if not period:
            self.warn("Sin periodo registrado. Se muestran las publicaciones.",
                      "No recorded period. Showing publications.")
            return
        discontinuous = False

        def frames():
            nonlocal discontinuous
            previous = None
            for row in source.publications(Query(group, end=end), control=self.control):
                if row.snapshot is None or (previous is not None and not math.isclose(
                        row.time - previous, period, abs_tol=1e-8, rel_tol=0)):
                    discontinuous = True
                previous = row.time
                # Exhaust the iterator even after a gap to retain late
                # revision and alignment checks before committing the panel.
                if not discontinuous:
                    yield row
            if previous is not None and end - previous >= period:
                # The requested end itself can be inside an unrecorded gap.
                discontinuous = True

        result = track_evolution(scope, frames(), entities=entities, include_candidate=candidate,
                                 incorporations=ledger, boundaries=reader.aoi_boundaries(),
                                 end_time=end, control=self.control)
        if discontinuous:
            self.warn("Hay publicaciones ausentes. Se conserva la rejilla discreta.",
                      "Missing publications. Showing the discrete grid.")
            return
        for curve in result.curves:
            if curve.attribute not in spec.attributes:
                continue
            points = [(stamp, value) for stamp, value in curve.knots if self.query.accepts(scope, stamp)]
            # At the left boundary a valid unit-slope segment may have begun
            # before the query. Clip only this explicitly reconstructed layer.
            if points and spec.start is not None and points[0][0] > spec.start:
                xs, ys = zip(*curve.knots)
                values = tuple(float("nan") if y is None else y for y in ys)
                age = history_age((xs, values), spec.start)
                if age is not None:
                    points.insert(0, (spec.start, age))
            if not points:
                continue
            times, ages = zip(*points)
            population = ("Media", "Mean")
            entity = None
            if entities and len(entities) == 1:
                entity = next(iter(entities))
                population = (entity.identifier,) * 2
            labels = tuple(" · ".join((population[i], METRIC_LABELS[curve.attribute][i], kind))
                           for i, kind in enumerate(("Reconstruida", "Reconstructed")))
            self.evolution.append(Series(f"history|{scope!r}|{curve.attribute}", labels[0], "s", times, ages,
                                         scope=scope, attribute=curve.attribute, entity=entity,
                                         style_key=curve.attribute, labels=labels))
