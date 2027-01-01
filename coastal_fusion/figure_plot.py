"""Publication plots. Layout and painting use tenths of a typographic point."""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from math import ceil, floor

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF

from .figure_plot_marks import Ink, draw_curve
from .figure_labels import event_key
from .figure_preflight import conflict, warn
from .figure_scales import match_lengths, visible_samples
from .figure_plot_notes import Obstacles, callouts, guides, paint_timeline, wrap
from . import figure_plot_scenario
from .study_axes import extent, pixels, ticks
from .study_drawing import EVENTS, curve_pen
from .study_format import format_value
from .study_models import CurveStyle
from .study_timeline import Timeline

_CLOCK = {
    "simulation": ("Tiempo de simulación", "Simulation time"),
    "publication": ("Tiempo de publicación", "Publication time"),
    "observation": ("Tiempo de observación", "Observation time"),
    "reception": ("Tiempo de recepción", "Reception time"),
    "incorporation": ("Tiempo de incorporación", "Incorporation time"),
    "event": ("Tiempo del evento", "Event time"),
}
_UNITS = {"s": "s", "ms": "mm:ss", "hms": "hh:mm:ss", "milliseconds": "ms", "min": "min", "h": "h"}


def _clock_label(seconds, mode, digits, spanish):
    number = Decimal(str(abs(seconds)))
    scale = 10 ** digits
    total, fraction = divmod(round(number * scale), scale)
    minutes, s = divmod(total, 60)
    if mode == "hms":
        hours, minutes = divmod(minutes, 60)
        prefix = f"{hours:02}:"
    else:
        prefix = ""
    if seconds < 0:
        prefix = "−" + prefix
    label = prefix + f"{minutes:02}:{s:02}"
    if digits:
        label += ("," if spanish else ".") + f"{fraction:0{digits}d}"
    return label


def time_ticks(tile, count, spanish):
    """Choose precision from the division, independently of AoI or its unit."""
    low, high = tile.window
    base = low if tile.relative else 0.
    positions = list(ticks(low-base, high-base, count, spanish,
                           unit=_UNITS[tile.time_format]))
    if tile.time_format not in ("ms", "hms"):
        return [(base+t, label) for t, label in positions]
    span = high-low
    # Favour whole seconds, then round minute/hour divisions for clock axes.
    # Subsecond windows keep the actual precision of their subdivisions.
    if 1 <= span/count <= 86400:
        step = next(s for s in (1, 2, 3, 5, 10, 15, 20, 30, 60, 120, 180, 300, 600, 900,
                                1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
                    if s >= span/count)
        i, j = ceil((low-base)/step), floor((high-base)/step)
        if j > i:
            positions = [(k*step, "") for k in range(i, j+1)]
    digits = max((max(0, -Decimal(str(t)).normalize().as_tuple().exponent) for t, _ in positions),
                 default=0)
    # Discard arithmetic noise from multiplication of a nice step by its index.
    if len(positions) > 1:
        step = positions[1][0]-positions[0][0]
        if step > 0:
            needed = max(0, -Decimal(f"{step:.4g}").normalize().as_tuple().exponent)
            if len({round(t, needed) for t, _ in positions}) == len(positions):
                digits = min(digits, needed)
    return [(base+t, _clock_label(t, tile.time_format, digits, spanish)) for t, _ in positions]


def _ordinate(limits, target, unit, panel, display, es):
    original = list(ticks(*limits, target, es, integer=unit == "count", unit=display))
    if unit == "count":
        low, high = map(int, (ceil(limits[0]), floor(limits[1])))
        if len(original) < 2 and high > low:
            return [(v, str(v)) for v in (low, high)]
        return original
    labels = []
    for value, label in original:
        u = "" if unit == "fraction" and display != "%" else unit
        text = format_value(value, u, es, panel.style.decimals,
                            age_unit=panel.style.age_unit, show_unit=False)
        if text.startswith(("<", ">")) or "E" in text:
            return original
        if panel.style.decimals:
            text = text.rstrip("0").rstrip("," if es else ".")
        labels.append((value, text))
    # A user preference must not give a different numeric meaning to a tick.
    def parse(s):
        return Decimal(s.replace(".", "").replace(",", ".") if es else s.replace(",", ""))
    if any(parse(s) != parse(t) for (_, s), (_, t) in zip(labels, original)):
        return original
    return labels


def _axis_title(tile, ink):
    label = tile.panel.style.x_label or ink.tr("Tiempo", "Time")
    if tile.relative:
        label += ink.tr(" desde el inicio", " from start")
    return f"{label} ({_UNITS[tile.time_format]})" if tile.panel.style.show_unit else label


def _display_unit(unit, tile, ink):
    if unit == "s":
        return tile.panel.style.age_unit
    if unit == "count":
        return ink.tr("n.º", "count")
    if unit == "fraction":
        return "%" if tile.percentage else ink.tr("proporción", "proportion")
    return unit


def _rows(items, fm: QFontMetricsF, width, nrows, swatch, vertical):
    """A legend either fits completely or needs a different layout."""
    def measure(entry):
        return swatch + fm.horizontalAdvance(entry[0]) + pad

    pad = fm.height()*.8
    rows, balances = [], []
    for entry in items:
        size = measure(entry)
        if size > width:
            return []
        if not rows or vertical or balances[-1] < size:
            if len(rows) == nrows:
                return []
            rows.append([])
            balances.append(width)
        rows[-1].append(entry)
        balances[-1] -= size
    return rows


@dataclass(frozen=True)
class _PairedStyle:
    """Keep both actual pens, including independent user overrides."""
    point: CurveStyle
    curve: CurveStyle

    @property
    def size(self):
        return self.point.size


def aoi_pairs(tile, series, language):
    """Publication key -> (history key, label), only for unique like-for-like curves."""
    from .study_metrics import METRIC_LABELS
    from .study_names import scope_labels

    query = tile.panel.query
    if query.metric != "aoi" or not query.evolution:
        return {}
    candidates = defaultdict(list)
    for s in series:
        # A reconstructed mean has no track entity. It cannot be paired with
        # an individual, even when only one of several tracks is visible.
        if (s.kind == "individual" and s.entity and s.entity.kind == "track"
                and s.attribute and s.scope == s.entity.scope and not s.reference):
            candidates[s.entity, s.attribute, s.unit].append(s)
    entities = {e for e, _, _ in candidates}
    scopes = {e.scope for e in entities}
    multiple = len(entities) > 1 or len(query.tracks or ()) > 1
    captions = scope_labels(scopes, language, compact=True) if len(scopes) > 1 else {}
    result = {}
    for (entity, attribute, _), members in candidates.items():
        if len(members) != 2:
            continue
        first, second = sorted(members, key=lambda s: s.key.startswith("history|"))
        if first.key.startswith("history|") or not second.key.startswith("history|"):
            continue
        name = METRIC_LABELS.get(attribute, (attribute, attribute))[language == "en"]
        parts = (entity.identifier if multiple else "", name, captions.get(entity.scope))
        result[first.key] = second.key, " · ".join(filter(None, parts))
    return result


def _groups(plot, contextual=False):
    """Only secondary individual traces may share a publication swatch."""
    tile, ink, panel = plot.tile, plot.ink, plot.tile.panel
    available = [s.source for s, _ in plot.traces if s.source.kind == "individual"
                 and not s.source.reference and s.source.key not in panel.highlighted]
    if tile.legend_mode == "custom":
        custom = dict(tile.legend_groups)
        return {s.key: custom[s.key] for s in available if s.key in custom}
    if tile.legend_mode == "paired":
        return {}
    if contextual and tile.legend_aliases:
        aliases = dict(tile.legend_aliases)
        available = [s for s in available if s.key not in aliases]
    if not contextual and tile.legend_mode != "grouped" or len(available) < 2:
        return {}
    if all(s.entity and s.entity.kind == "track" for s in available):
        label = ink.tr("Resto de trazas", "Other tracks") if panel.highlighted else ink.tr("Trazas", "Tracks")
    else:
        label = ink.tr("Resto de series", "Other series") if panel.highlighted else ink.tr("Series", "Series")
    return {s.key: label for s in available}


class Legend:
    def __init__(self, plot, contextual=False):
        self.plot = plot
        self.entries = []
        self.rows = []
        self.side = plot.tile.legend
        self.width = self.height = 0.
        if self.side == "none" or not plot.tile.panel.style.legend:
            return
        if plot.timeline:
            self.entries = [(plot.timeline.labels[k], s, "event") for k, s in plot.events.items()]
        else:
            panel = plot.tile.panel
            aliases = dict(plot.tile.legend_aliases)
            hidden = set(plot.tile.legend_hidden)
            pairs = {}
            if plot.tile.legend_mode == "paired":
                pairs = aoi_pairs(plot.tile, (s.source for s, _ in plot.traces), "es" if plot.ink.es else "en")
                hidden.update(key for key, _ in pairs.values())
                pens = {sample.source.key: pen for sample, pen in plot.traces}
            grouped = _groups(plot, contextual)
            shared = {}
            for i, (sample, pen) in enumerate(plot.traces):
                source = sample.source
                if source.key in grouped:
                    name = grouped[source.key]
                    connected = source.connect and pen.line != "none"
                    swatch = shared.setdefault(name, replace(pen,
                        color=plot.ink.rule.name() if not shared else
                        plot.ink.palette[(len(shared)-1) % len(plot.ink.palette)],
                        opacity=.56, marker="none" if connected else "circle",
                        line="solid" if connected else "none"))
                    # Preserve point-only series and gaps when normalising contextual curves.
                    plot.traces[i] = sample, replace(swatch, line="solid" if connected else "none",
                                                     marker="none" if connected else "circle")
            def priority(s):
                return (s.key not in panel.highlighted, not s.reference,
                        s.key not in grouped, s.kind == "individual")
            for sample, pen in sorted(plot.traces, key=lambda pair: priority(pair[0].source)):
                source = sample.source
                if source.key in hidden:
                    continue
                if source.key in pairs:
                    history, name = pairs[source.key]
                    self.entries.append((aliases.get(source.key, name), _PairedStyle(pen, pens[history]), "paired"))
                elif source.key in grouped:
                    name = grouped[source.key]
                    first = shared.pop(name, None)
                    if first:
                        self.entries.append((name, first, "individual"))
                else:
                    self.entries.append((aliases.get(source.key, source.label), pen, source.kind))
        # A single scalar GOSPA series is already identified by its panel title.
        if (len(self.entries) == 1 and plot.tile.panel.query.metric == "gospa"
                and self.entries[0][2] == "individual" and self.entries[0][0] == "GOSPA"
                and plot.tile.title and "GOSPA" in plot.tile.title):
            self.entries = []

    def reserve(self):
        if not self.entries:
            return
        ink, rect = self.plot.ink, self.plot.outer
        fm = ink.metrics
        self.swatch = fm.height()*(1.55 if self.plot.tile.panel.query.metric == "schedule" else 2.2)
        self.pitch = max(fm.height()*1.14, max(s.size for _, s, _ in self.entries)*1.5)
        vertical = self.side == "right"
        maximum = max(fm.horizontalAdvance(t) for t, _, _ in self.entries)
        if vertical:
            self.width = min(rect.width()*.4, maximum+self.swatch+fm.height())
        else:
            self.width = rect.width()
        available = rect.height() if vertical else rect.height()-self.plot.footer-fm.height()*3.4
        rows = max(1, floor((available-fm.height()*.2)/self.pitch))
        self.rows = _rows(self.entries, fm, self.width, rows, self.swatch, vertical)
        if (not self.rows and self.plot.tile.legend_mode == "auto" and self.plot.traces
                and not self.plot.tile.experiment and not self.plot.timeline):
            self.entries = Legend(self.plot, contextual=True).entries
            self.rows = _rows(self.entries, fm, self.width, rows, self.swatch, vertical)
        if not self.rows:
            conflict(ink.tr("La leyenda no cabe completa. Agrupa las series o amplía la figura.",
                            "Legend entries do not all fit. Group the series or enlarge the figure."))
            self.width = self.height = 0.
            return
        self.height = self.pitch * len(self.rows) + fm.height()*.2

    def draw(self, p):
        if not self.rows:
            return
        rect = self.plot.outer
        ink, fm = self.plot.ink, self.plot.ink.metrics
        top = {"top": rect.top(), "bottom": rect.bottom()-self.height,
               "right": rect.center().y()-self.height/2}[self.side]
        for j, entries in enumerate(self.rows):
            left = rect.right()-self.width
            y = top + self.pitch*(j+.5)
            for text, style, kind in entries:
                if style is not None:
                    start, end = left + fm.height()*.2, left+self.swatch-fm.height()*.4
                    if kind == "bar":
                        height = fm.height()*.48
                        p.fillRect(QRectF(start, y-height/2, end-start, height), QColor(style.color))
                    elif kind in ("ci", "band"):
                        shape = QPolygonF(QRectF(start, y-fm.height()*.24, end-start, fm.height()*.48))
                        ink.fill(p, shape, style, kind)
                        p.setPen(curve_pen(style))
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.drawPolygon(shape)
                    else:
                        curve = style.curve if kind == "paired" else style
                        if curve.line != "none":
                            p.setPen(curve_pen(curve))
                            p.drawLine(QPointF(start, y), QPointF(end, y))
                        ink.marker(p, (start+end)/2, y, style.point if kind == "paired" else style)
                    left += self.swatch
                ink.label(p, left, y, text, anchor=0.)
                left += fm.horizontalAdvance(text)+fm.height()*.8


class Plot:
    def __init__(self, tile, data, rect, ink, control):
        self.tile, self.outer, self.ink = tile, rect, ink
        self.inner = QRectF(rect)
        panel = tile.panel
        self.traces = []
        self.timeline = None
        self.events = {}
        self.unit = data.unit or (data.series[0].unit if data.series else "")
        self.limits = (0., 1.)
        self.x_title = _axis_title(tile, ink)
        self.y_title = ""
        self.show_x = True
        self.y_ticks = []
        self.lane_names = {}
        self.event_keys = None if tile.event_times is None else frozenset(tile.event_times)
        self.x_ticks = []
        if panel.query.metric == "schedule":
            grouped = figure_plot_scenario.projected(data, tile, ink)
            self.lane_groups = {e.lane: group for group, e in grouped}
            events = tuple(e for _, e in grouped if e.kind not in panel.hidden)
            self.timeline = Timeline(events)
            self.events = figure_plot_scenario.styles(ink, self.timeline.labels)
            self.has_data = bool(events)
        elif data.events or panel.query.metric == "events":
            events = tuple(e for e in data.events if e.kind not in panel.hidden)
            self.timeline = Timeline(data.events, data.reports, data.life, data.lifetimes, panel.hidden)
            self.events = {k: ink.event(panel, k) for k in dict.fromkeys((*EVENTS, *self.timeline.labels))
                           if k in self.timeline.labels}
            self.has_data = (any(tile.window[0] <= e.time <= tile.window[1] for e in events)
                             or any(a < tile.window[1] and b > tile.window[0]
                                    for a, b in self.timeline.spans.values()))
        else:
            overrides = dict(panel.overrides)
            # A single scalar per run can be compared on several aligned axes.
            # Use the same execution key across quantities, including mean age.
            groups = {s.group for s in data.series}
            by_run = (len(groups) == len(data.series) > 1 and "" not in groups
                      and len({s.kind for s in data.series}) == 1
                      and data.series[0].kind in ("individual", "mean")
                      and panel.query.metric in ("aoi", "localisation", "missed", "false"))
            for sample in visible_samples(tile, data, control, "plot"):
                series, i = sample.source, sample.index
                style = ink.trace(panel, series, i, len(data.series), overrides.get(series.key), by_run)
                if tile.experiment and series.key not in overrides:
                    from .campaign_plot import series_style
                    style = series_style(ink, tile, series, style)
                self.traces.append((sample, style))
            auto = extent([s for s, _ in self.traces], tile.window, self.unit == "count")
            self.has_data = auto is not None
            if auto and panel.style.y_range:
                low, high = panel.style.y_range
                if low > auto[0] or high < auto[1]:
                    for sample, _ in self.traces:
                        section = sample.window(tile.window)
                        if any(np.any((column[section] < low) | (column[section] > high)) for column in sample.values):
                            warn(ink.tr("Hay valores o intervalos fuera de los límites Y.",
                                        "Some values or intervals are outside the Y range."))
                            break
            self.limits = panel.style.y_range or auto or (0., 1.)
            self.display = _display_unit(self.unit, tile, ink)
            self.y_title = panel.style.y_label
            if self.display and panel.style.show_unit:
                self.y_title += f" ({self.display})" if self.y_title else self.display
        if self.timeline and self.event_keys and tile.event_labels != "none":
            shown = {event_key(e) for e in events if panel.query.metric == "schedule" or
                     tile.window[0] <= e.time <= tile.window[1]}
            omitted = len(self.event_keys - shown)
            if omitted:
                warn(ink.tr("Rótulos seleccionados fuera de la vista o sin evento visible",
                            "Selected labels outside view or without a visible event")+f" · {omitted}")
        self.top_axis = bool(self.y_title and self.y_title == self.display)
        self.legend = Legend(self)

    def geometry(self, shared):
        box, f = self.inner, self.ink.metrics
        line = f.height()
        self.footer = line*2.35 if self.show_x else line*.5
        legend = self.legend
        key = self.tile.panel.query.metric, self.unit, tuple(legend.entries)
        if not self.ink.style.shared_legend or key not in shared:
            legend.reserve()
            shared.add(key)
            if tuple(legend.entries) != key[-1]:
                shared.add(("context", key))
            if legend.side == "top":
                box.setTop(box.top()+legend.height)
            elif legend.side == "bottom":
                box.setBottom(box.bottom()-legend.height)
            elif legend.side == "right":
                box.setRight(box.right()-legend.width)
        elif ("context", key) in shared:
            # Match the swatches and context inks chosen by the first legend.
            legend.entries = Legend(self, contextual=True).entries
        box.adjust(0, line*(1.55 if self.top_axis else .55), 0, -self.footer)
        if self.timeline:
            self.lane_names = {lane: wrap(lane.replace(" · ", "\n"), f, box.width()*.28)
                               for lane in self.timeline.lanes}
            label_width = max((f.horizontalAdvance(t) for lines in self.lane_names.values() for t in lines),
                              default=0.)
            left = label_width + line*.75
        else:
            target = max(2, min(self.ink.style.ticks, floor(box.height()/(line*1.17))))
            self.y_ticks = _ordinate(self.limits, target, self.unit, self.tile.panel, self.display, self.ink.es)
            left = max((f.horizontalAdvance(t) for _, t in self.y_ticks), default=0.) + line*.48
            if self.y_title and not self.top_axis:
                left += line*1.08
        # First pass reserves enough room for both extreme time labels. The
        # second pass chooses tick density on the final, common interior.
        initial = time_ticks(self.tile, min(self.ink.style.ticks, max(2, floor(box.width()/line))), self.ink.es)
        self.end_pad = max((f.horizontalAdvance(t)*.5 for _, t in initial), default=0.)+line*.15
        box.adjust(max(left, self.end_pad), 0, -self.end_pad, 0)

    def check(self):
        box, f = self.inner, self.ink.metrics
        if box.width() < 3*f.height():
            raise ValueError(self.ink.tr("Aumenta la anchura del panel.", "Increase panel width."))
        if box.height() < f.height()*1.35 or f.horizontalAdvance(self.y_title) > (
                box.width() if self.top_axis else box.height()):
            raise ValueError(self.ink.tr("Aumenta la altura del panel o acorta la etiqueta vertical.",
                                         "Increase panel height or shorten the vertical label."))
        if self.show_x and f.horizontalAdvance(self.x_title) > box.width()+self.end_pad*2:
            raise ValueError(self.ink.tr("Amplía el panel o acorta la etiqueta temporal.",
                                         "Widen the panel or shorten the time label."))
        self.tick_target = min(self.ink.style.ticks, max(2, floor(box.width()/(self.end_pad*2 + .4*f.height()))))

    def place_ticks(self, pairs):
        box, f = self.inner, self.ink.metrics
        right = self.outer.left()
        xticks = []
        for t, label in pairs:
            x = box.left()+pixels(t, self.tile.window, box.width())
            r = f.horizontalAdvance(label)*.5
            if x-r < right or x+r > box.right()+self.end_pad:
                return False
            xticks.append((x, label))
            right = x+r+f.height()*.26
        self.x_ticks = xticks
        return True

    def axes(self, p):
        ink, box, fm = self.ink, self.inner, self.ink.metrics
        grid = self.tile.panel.style.grid
        for x, label in self.x_ticks:
            if grid:
                p.setPen(QPen(ink.grid, 4))
                p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.setPen(QPen(ink.rule, 5))
            p.drawLine(QPointF(x, box.bottom()), QPointF(x, box.bottom()+15))
            if self.show_x:
                ink.label(p, x, box.bottom()+fm.height()*.82, label, ink.rule)
        if self.show_x:
            ink.label(p, box.center().x(), box.bottom()+fm.height()*1.86, self.x_title)
        for value, label in self.y_ticks:
            y = box.bottom()-pixels(value, self.limits, box.height())
            if grid:
                p.setPen(QPen(ink.grid, 4))
                p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            p.setPen(QPen(ink.rule, 5))
            p.drawLine(QPointF(box.left()-15, y), QPointF(box.left(), y))
            ink.label(p, box.left()-fm.height()*.28, y, label, ink.rule, anchor=1.)
        if self.top_axis:
            ink.label(p, box.left(), box.top()-fm.height()*.85, self.y_title, anchor=0.)
        elif self.y_title:
            p.save()
            p.translate(self.outer.left()+fm.height()*.5, box.center().y())
            p.rotate(-90.)
            ink.label(p, 0, 0, self.y_title)
            p.restore()
        p.setPen(QPen(ink.rule, 6))
        p.drawLine(box.topLeft(), box.bottomLeft())
        p.drawLine(box.bottomLeft(), box.bottomRight())

    def draw(self, p, control):
        self.legend.draw(p)
        self.axes(p)
        ink, box = self.ink, self.inner
        notes = guides(p, self)
        occupied = Obstacles(box, ink.metrics.height()) if notes else None
        if not self.has_data:
            ink.label(p, box.center().x(), box.center().y(),
                      ink.tr("Sin datos", "No data"), ink.rule)
        elif self.tile.panel.query.metric == "schedule":
            figure_plot_scenario.paint_schedule(p, self, occupied)
        elif self.timeline:
            paint_timeline(p, self, occupied)
        else:
            def priority(pair):
                sample, _ = pair
                s = sample.source
                if sample.band:
                    return 0 if s.kind == "band" else 1
                if s.key in self.tile.panel.highlighted or s.reference:
                    return 4
                return 2 if s.kind == "individual" else 3

            for i, (sample, style) in enumerate(sorted(self.traces, key=priority)):
                if i % 64 == 0:
                    control.checkpoint(stage="plot")
                draw_curve(p, sample, style, box, self.tile.window, self.limits, ink, control, occupied)
        callouts(p, self, notes, occupied)


def _abscissas(group):
    """Make one tick grid even across columns or different time notations."""
    first = group[0]
    for count in range(min(p.tick_target for p in group), 0, -1):
        pairs = time_ticks(first.tile, count, first.ink.es)
        for p in group:
            tile, es = p.tile, p.ink.es
            labels = pairs
            if (tile.time_format, tile.relative) != (first.tile.time_format, first.tile.relative):
                def label(t):
                    x = t-tile.window[0] if tile.relative else t
                    if tile.time_format in ("ms", "hms"):
                        places = max(0, -Decimal(f"{x:.12g}").normalize().as_tuple().exponent)
                        return _clock_label(x, tile.time_format, places, es)
                    shown = x/{"s": 1., "milliseconds": .001, "min": 60., "h": 3600.}[tile.time_format]
                    text = f"{shown:.12g}"
                    return text.replace(".", ",") if es else text
                labels = [(t, label(t)) for t, _ in pairs]
                if len({s for _,s in labels}) != len(labels):
                    break
            if not p.place_ticks(labels):
                break
        else:
            return
    raise ValueError(first.ink.tr("Falta anchura para las marcas temporales.",
                                 "Increase width for the time ticks."))


def _ordinates(group):
    """Choose one grid from the actual common plot length, leaving room for every label."""
    first = group[0]
    ink, f = first.ink, first.ink.metrics
    horizontal = getattr(first, "h", False)
    span = first.inner.width() if horizontal else first.inner.height()
    line = f.height()
    count = min(ink.style.ticks, max(2, floor(span/(line*1.22))))
    for target in range(count, 0, -1):
        ticks = _ordinate(first.limits, target, first.unit, first.tile.panel, first.display, ink.es)
        width = max((f.horizontalAdvance(t) for _, t in ticks), default=0.)
        if horizontal:
            margin = min(min(p.inner.left()-p.outer.left(),p.outer.right()-p.inner.right()) for p in group)
            if width*.5 > margin:
                continue
        else:
            margin = min(p.inner.left()-p.outer.left() - line*(1.35 if (getattr(p, "y_title", "") and not p.top_axis)
                         or (getattr(p,"axis","") and not p.top_axis) else .28) for p in group)
            if width > margin:
                continue
        minimum = width+line*.35 if horizontal else line*1.06
        positions = [pixels(v, first.limits, span) for v,_ in ticks]
        if all(b-a >= minimum for a,b in zip(positions,positions[1:])):
            for panel in group:
                if isinstance(panel, Plot):
                    panel.y_ticks = ticks
                else:
                    panel.ticks = ticks
            return
    raise ValueError(ink.tr("Amplía el panel para separar las divisiones del eje.",
                            "Enlarge the panel to separate axis ticks."))


def paint_plots(painter, plots, style, language, control, *, flow=False):
    """Align the interior of each column and each row before painting any data.

    The caller has already placed the panel titles and resolved linked ranges.
    All arrays, selection and units stay in the original scientific domain.
    """
    ink = Ink(style, language)
    panels, cols, rows, links = [], defaultdict(list), defaultdict(list), defaultdict(list)
    for tile, data, rect in plots:
        if tile.experiment:
            from .campaign_plot import create
            panel = create(tile, data, rect, ink, control)
        else:
            panel = Plot(tile, data, rect, ink, control)
        panels.append(panel)
        col = round(rect.left(), 6), round(rect.right(), 6)
        row = round(rect.top(), 6), round(rect.bottom(), 6)
        cols[col if style.align_areas else (col, tile.x_group or panel)].append(panel)
        rows[row if style.align_areas else (*row, len(panels))].append(panel)
        if tile.x_group:
            links[col, tile.x_group, tile.window, tile.time_format, tile.relative, tile.clock, panel.x_title].append(panel)
    for group in links.values():
        for panel in sorted(group, key=lambda a: a.outer.top())[:-1]:
            panel.show_x = False

    shared = set()
    for panel in panels:
        panel.geometry(shared)
    for column in cols.values():
        left = max(a.inner.left() for a in column)
        right = min(a.inner.right() for a in column)
        for a in column:
            a.inner.setLeft(left)
            a.inner.setRight(right)
    for row in rows.values():
        top = max(a.inner.top() for a in row)
        bottom = min(a.inner.bottom() for a in row)
        for a in row:
            a.inner.setTop(top)
            a.inner.setBottom(bottom)
    match_lengths([rows[key] for key in sorted(rows)], list(cols.values()), flow and style.align_areas)
    clocks = defaultdict(list)
    values = defaultdict(list)
    for panel in panels:
        panel.check()
        if isinstance(panel, Plot):
            clocks[panel.tile.x_group or panel].append(panel)
        if panel.tile.y_group and not panel.timeline and not getattr(panel, "table", False):
            values[panel.tile.y_group].append(panel)
    for group in clocks.values():
        _abscissas(group)
    for group in values.values():
        _ordinates(group)
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        for panel in panels:
            control.checkpoint(stage="plot")
            panel.draw(painter, control)
    finally:
        painter.restore()
    return [panel.inner for panel in panels]
