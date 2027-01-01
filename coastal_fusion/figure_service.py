"""Composition work runs on the serial study queue that owns the input handles."""
from contextlib import ExitStack
from dataclasses import replace

from .figure_models import Figure, Prepared, Tile, validate
from .study_data import compute
from .study_events import timeline
from .study_models import PanelSpec, StudySpec


def chart_tile(panel, title):
    spec = panel.spec
    fmt = {"clock": "ms", "seconds": "s", "ms": "milliseconds"}
    clock = "simulation" if spec.query.evolution else "publication"
    if spec.query.metric == "events":
        kinds = spec.query.event_kinds
        clock = kinds[0] if len(kinds) == 1 and kinds[0] in (
            "observation", "reception", "incorporation", "publication") else "event"
    return Tile(spec, tuple(panel.chart.time_range), title=title,
                x_group="1" if spec.linked else "",
                legend="top" if spec.style.legend else "none",
                time_format=fmt.get(spec.style.time_format, spec.style.time_format),
                clock=clock)


def map_tile(spec, title="", group=""):
    panel = PanelSpec(StudySpec(scopes=frozenset((spec.scope,)), mode="individual"), linked=False)
    return Tile(panel, (spec.time, spec.time+1.), title=title, map=spec, map_group=group,
                clock="simulation", legend="none")


def _event_key(event):
    return (event.scope, event.time, event.kind, event.report_id, event.track, event.public_tracks,
            event.status, event.detail if event.status == "scheduled" else None)


def _sources(sources, scopes):
    if not scopes:
        raise ValueError("Selecciona la ejecución / Select the run")
    selected = tuple(s for s in sources if not scopes.isdisjoint(s.info.scopes))
    if not scopes.issubset({sc for src in selected for sc in src.info.scopes}):
        raise ValueError("Falta una ejecución / Missing run")
    return selected


def materialize(figure, sources, control, previous=None):
    """Reuse only unmodified scientific queries on checked sources. Freeze automatic ROIs."""
    from .figure_map import read_map, common_roi
    validate(figure)
    en = figure.language == "en"
    cache, maps, datasets = {}, {}, []
    reductions = {}
    if previous and previous.figure.language == figure.language:
        for t, d in zip(previous.figure.tiles, previous.data, strict=True):
            if t.experiment:
                from .campaign_view import question
                reductions[question(t)[0]] = d.result
            else:
                cache[t.map or t.panel.query] = d
    tiles, checked = list(figure.tiles), set()
    for i, t in enumerate(tiles):
        control.checkpoint(i, len(tiles), "prepare")
        query = t.panel.query
        targets = _sources(sources, frozenset((t.map.scope,)) if t.map else query.scopes)
        for src in targets:
            if src not in checked:
                src.check_revision()
                checked.add(src)
        if t.experiment:
            from .campaign_view import question, project
            from .experiment_data import compute as aggregate
            spec, view = question(t)
            if t.map or query.metric != "experiment":
                raise ValueError("Invalid experiment tile")
            if spec not in reductions:
                reductions[spec] = aggregate(targets, spec, control=control)
            datasets.append(project(spec, view, reductions[spec], figure.language, control))
            continue
        key = t.map or query
        if key not in cache:
            if t.map:
                cache[key] = read_map(targets, t.map, control)
            elif query.metric == "schedule":
                from .figure_plot_scenario import schedule
                cache[key] = schedule(targets, query, figure.language, control)
            else:
                op = timeline if query.metric == "events" else compute
                cache[key] = op(targets, query, figure.language, control)
        data = cache[key]
        if t.map:
            maps.setdefault(t.map_group or i, []).append(i)
        elif not (data.series or data.events):
            raise ValueError(data.note or ("No data for this panel." if en else "El panel carece de datos."))
        datasets.append(data)
    for indices in maps.values():
        common = common_roi([datasets[i] for i in indices])
        explicit = {tiles[i].map.roi for i in indices if tiles[i].map.roi}
        if len(explicit) > 1:
            raise ValueError("Different map frames in one group." if en else "Encuadres distintos en un grupo.")
        roi = next(iter(explicit), common)
        for i in indices:
            if tiles[i].map.roi != roi:
                updated = replace(tiles[i].map, roi=roi)
                tiles[i] = replace(tiles[i], map=updated)
                if "atlas" in updated.layers:
                    datasets[i] = read_map(_sources(sources, {updated.scope}), updated, control)
    if any(t.annotations for t in tiles):
        events = {_event_key(e) for t, d in zip(tiles, datasets) if not t.map for e in d.events}
        for t, d in zip(tiles, datasets):
            for a in t.annotations:
                if a.event is not None and _event_key(a.event) not in events:
                    raise ValueError("Keep the source timeline for this event." if en else
                                     "Conserva la cronología de origen de este evento.")
                if a.kind == "sample" and not any(
                        s.key == a.series and not s.interval and not t.panel.query.evolution
                        and any(x == a.x and y == a.y for x, y in zip(s.x, s.y)) for s in d.series):
                    raise ValueError("Choose an exact publication." if en else "Elige una publicación exacta.")
    for src in checked:
        src.check_revision()
    return Prepared(replace(figure, tiles=tuple(tiles)), tuple(datasets))


def _preferred(primary, fallback):
    """Keep the incoming recipe order as well as its verified source handles."""
    seen = {s.info.scopes for s in primary}
    return tuple(primary) + tuple(s for s in fallback if s.info.scopes not in seen)


class FigureService:
    def __init__(self, session):
        self.session = session
        self.external = ()
        self.handles = ExitStack()
        self.catalogues = {}

    def close(self):
        self.handles.close()
        self.external = ()
        self.catalogues.clear()

    @property
    def sources(self):
        # A relocated, verified handle takes priority over an old handle to the same scope.
        return _preferred(self.external, self.session.sources)

    def proof(self, control, figure, previous=None):
        from .figure_render import preview
        prepared = materialize(figure, self.sources, control, previous)
        return prepared, *preview(prepared, control)

    def restore(self, control, path, relocations=None, append=None):
        from .figure_io import open_recipe, validate_regeneration
        from .figure_render import preview
        with ExitStack() as stack:
            fig, sources = stack.enter_context(open_recipe(path, control, relocations, existing=self.sources))
            prepared = materialize(fig, sources, control)
            validate_regeneration(prepared, path, control)
            if append:
                if append.language != fig.language:
                    raise ValueError("Usa el mismo idioma de publicación / Use the same publication language")
                # Linked group identifiers are local to each composition.
                prefix = "·"
                keys = {k for t in append.tiles for k in (t.x_group, t.y_group, t.map_group)}
                while any(k.startswith(prefix) for k in keys):
                    prefix += "·"
                def local(key):
                    return prefix+key if key else ""
                added = tuple(replace(t, x_group=local(t.x_group), y_group=local(t.y_group),
                                      map_group=local(t.map_group)) for t in fig.tiles)
                fig = replace(append, tiles=append.tiles+added, rows=(), widths=())
                sources = _preferred(sources, self.sources)
                prepared = materialize(fig, sources, control)
            result = preview(prepared, control)
            control.checkpoint()
            # Keep handles until the composer closes, including during undo and redo.
            self.handles.enter_context(stack.pop_all())
            self.external = _preferred(sources, self.external)
            scopes = tuple(sc for s in self.sources if hasattr(s, "reader") for sc in s.info.scopes)
            return prepared, *result, scopes

    def export(self, control, prepared, directory, name, only_recipe=False, include_recipe=True):
        from .figure_io import export_figure
        return export_figure(prepared, self.sources, directory, name, control,
                             only_recipe=only_recipe, include_recipe=include_recipe)
