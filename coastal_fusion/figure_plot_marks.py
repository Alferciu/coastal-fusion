"""Publication marks in tenths of a point. Every backend receives the same geometry."""
from dataclasses import replace
from math import ceil, floor

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QPolygonF
from pyqtgraph.functions import arrayToQPolygonF

from .study_axes import pixels
from .study_drawing import PALETTE, curve_pen, curve_style, event_style


# Match the identities used in the workspace but use darker inks for white paper.
_PRINT = ("#0067a1", "#945b00", "#80439e", "#007662", "#bb3060", "#b74716",
          "#4c721a", "#4453a6", "#a52b23", "#435465")
_STATS = {"mean": "#20344b", "median": "#805000", "band": "#3274a6", "ci": "#703b83"}
_EVENT = {"observation": "#455567", "reception": "#0067a1", "incorporation": "#945b00",
          "rejection": "#ab2533", "publication": "#007662", "expiry": "#904681"}
_ATTRIBUTE = {"position": ("solid", 0), "eoir_classification": ("dash", 5),
              "radar_position": ("dashdot", 3), "ais_position": ("dot", 2),
              "ais_identity": ("solid", 4)}


class Ink:
    def __init__(self, style, language):
        self.style = style
        self.es = language.startswith("es")
        self.font = QFont(style.font)
        self.font.setPixelSize(round(style.font_size * 10))
        self.font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        self.metrics = QFontMetricsF(self.font)
        self.paper = QColor("#0c1722" if style.dark else "#ffffff")
        self.text = QColor("#e6f1fc" if style.dark else "#1c2b3c")
        self.rule = QColor("#9db2c5" if style.dark else "#445466")
        self.grid = QColor("#31465a" if style.dark else "#d7dfe7")
        self.palette = style.palette or (PALETTE if style.dark else _PRINT)

    def tr(self, es, en):
        return es if self.es else en

    def trace(self, panel, series, index, total, override, by_run=False):
        accent = series.key in panel.highlighted
        key = replace(series, style_key=series.group+"|gospa", kind="individual") if by_run else series
        base = curve_style(key, index, total, override, accent)
        if base.color in PALETTE:
            color = self.palette[PALETTE.index(base.color) % len(self.palette)]
        else:
            color = base.color if self.style.dark else _STATS.get(series.kind, _PRINT[-1])
        opacity = base.opacity
        if not accent and not series.reference and series.kind == "individual" and panel.highlighted - panel.hidden:
            opacity *= .56
        if series.key.startswith("history|"):
            # Reconstructed knots delimit a trajectory. They are not publications.
            base = replace(base, marker="none")
        if series.kind == "count" and series.step_period:
            base = replace(base, line="solid", marker="none")
        if not self.style.dark and override and override.color == "#47dfc7":
            # Adapt the workspace's single-series accent for white paper.
            slot = {"aoi": 1, "contributors": 2}.get(panel.query.metric, 0)
            override = replace(override, color=self.palette[slot % len(self.palette)])
        # Attributes use different line patterns, while marker identities
        # remain tied to the same track across the related panels.
        if (len(panel.query.attributes) > 1 and series.attribute in _ATTRIBUTE
                and series.kind == "individual" and (total <= 10 or accent)):
            line, slot = _ATTRIBUTE[series.attribute]
            color = self.palette[slot % len(self.palette)]
            if series.connect and (override is None or override.line == "auto"):
                base = replace(base, line=line)
        return self._physical(base, color, override, opacity)

    def event(self, panel, kind):
        override = dict(panel.overrides).get(kind)
        base = event_style(kind, override, kind in panel.highlighted)
        color = base.color if self.style.dark else _EVENT.get(kind, _PRINT[-1])
        if self.style.palette:
            color = self.palette[list(_EVENT).index(kind) % len(self.palette)] if kind in _EVENT else self.palette[0]
        return self._physical(base, color, override, base.opacity)

    def _physical(self, base, color, override, opacity):
        # The study editor's explicit dimensions are 96 dpi logical pixels.
        width = base.width * self.style.line_width * 10 / 1.9
        size = base.size * self.style.marker_size * 10 / 6
        if override is not None:
            color = override.color or color
            if override.width:
                width = base.width * 7.5
            if override.size:
                size = base.size * 7.5
        return replace(base, color=color, size=size, width=width, opacity=opacity)

    def label(self, p, x, y, text, color=None, anchor=.5):
        """Draw a baseline-aligned native text element at vertical centre y."""
        p.setPen(color or self.text)
        p.setFont(self.font)
        p.drawText(QPointF(x - self.metrics.horizontalAdvance(text)*anchor,
                            y + (self.metrics.ascent()-self.metrics.descent())*.5), text)

    def marker(self, p, x, y, style):
        shape = style.marker
        if shape == "none":
            return
        color = QColor(style.color)
        color.setAlphaF(style.opacity)
        r = style.size / 2
        if shape in ("ring", "open_diamond", "open_square", "cross"):
            p.setPen(QPen(color, style.width))
            p.setBrush(self.paper)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
        if shape in ("circle", "ring"):
            p.drawEllipse(QPointF(x, y), r, r)
        elif shape in ("square", "open_square"):
            p.drawRect(QRectF(x-r, y-r, 2*r, 2*r))
        elif shape == "arrow":
            p.drawPolygon(QPolygonF([QPointF(x-r, y-r), QPointF(x+r*1.12, y), QPointF(x-r, y+r)]))
        elif shape == "cross":
            p.drawLine(QPointF(x-r, y-r), QPointF(x+r, y+r))
            p.drawLine(QPointF(x-r, y+r), QPointF(x+r, y-r))
        else:
            points = ((0, -1.12), (-1, .9), (1, .9)) if shape == "triangle" else (
                (0, -1.15), (-1.15, 0), (0, 1.15), (1.15, 0))
            p.drawPolygon(QPolygonF([QPointF(x + dx*r, y + dy*r) for dx, dy in points]))

    def fill(self, p, polygon, style, kind):
        """A true vector hatch, including on SVG engines that ignore brush patterns."""
        area = QPainterPath()
        area.addPolygon(polygon)
        area.closeSubpath()
        color = QColor(style.color)
        alpha = min(1., self.style.alpha * style.opacity)
        color.setAlphaF(alpha if kind == "band" else alpha*.35)
        p.fillPath(area, color)
        if kind != "ci" or not alpha:
            return
        rect = area.boundingRect()
        hatch = QPainterPath()
        # Diagonals of constant x+y. Intersect the actual path, not a painter clip.
        step = self.style.font_size * 6
        stripe = step*.14
        a, b = rect.top(), rect.bottom()
        for i in range(floor((rect.left()+a)/step), ceil((rect.right()+b)/step)+1):
            c = i*step
            hatch.moveTo(c-a, a)
            hatch.lineTo(c-b, b)
            hatch.lineTo(c+stripe-b, b)
            hatch.lineTo(c+stripe-a, a)
            hatch.closeSubpath()
        color.setAlphaF(min(alpha * 3, 1.))
        p.fillPath(hatch.intersected(area), color)


def valid_runs(mask):
    edges = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    return zip(edges[::2], edges[1::2])


def segments(x, y, box):
    """Clip each source edge independently; preserve gaps and vertical jumps.

    The SVG paint engine need not implement setClipRect. Projecting each sample
    onto the bounds instead would invent flat zero or out-of-view segments.
    """
    inside = (x >= box.left()) & (x <= box.right()) & (y >= box.top()) & (y <= box.bottom())
    if inside.all():
        yield x, y
        return
    lo = np.zeros(len(x)-1)
    hi = np.ones(len(x)-1)
    for coords, start, end in ((x, box.left(), box.right()), (y, box.top(), box.bottom())):
        origin, delta = coords[:-1], np.diff(coords)
        nz = delta != 0
        lo[~nz & ((origin < start) | (origin > end))] = 2.
        a = (start-origin[nz])/delta[nz]
        b = (end-origin[nz])/delta[nz]
        lo[nz] = np.maximum(lo[nz], np.minimum(a, b))
        hi[nz] = np.minimum(hi[nz], np.maximum(a, b))
    edges = hi >= lo
    starts = np.flatnonzero(edges & ~np.r_[False, edges[:-1] & inside[1:-1]])
    ends = np.flatnonzero(edges & ~np.r_[edges[1:] & inside[1:-1], False])
    for a, b in zip(starts, ends, strict=True):
        line = []
        for coords in (x, y):
            run = coords[a:b+2].copy()
            run[0] = coords[a] + (coords[a+1]-coords[a])*lo[a]
            run[-1] = coords[b] + (coords[b+1]-coords[b])*hi[b]
            line.append(run)
        yield tuple(line)


def _line(p, x, y, box, style):
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(curve_pen(style))
    for xx, yy in segments(x, y, box):
        p.drawPolyline(arrayToQPolygonF(xx, yy))


def _steps(seconds, valid, period):
    """Runs of consecutive publications, including isolated observations."""
    for a, b in valid_runs(valid):
        i = a
        for j in np.flatnonzero(np.diff(seconds[a:b]) > period+1e-8) + a+1:
            yield i, j
            i = j
        yield i, b


def _band(p, x, low, high, box, style, kind, ink):
    if len(x) == 1:
        if not box.left() <= x[0] <= box.right() or low[0] < box.top() or high[0] > box.bottom():
            return
        p.setPen(curve_pen(style))
        p.drawLine(QPointF(x[0], min(box.bottom(), low[0])), QPointF(x[0], max(box.top(), high[0])))
        for v in low[0], high[0]:
            if box.top() <= v <= box.bottom():
                p.drawLine(QPointF(x[0]-style.size*.5, v), QPointF(x[0]+style.size*.5, v))
    else:
        area = arrayToQPolygonF(np.r_[x, x[::-1]], np.r_[low, high[::-1]])
        if not box.contains(area.boundingRect()):
            area = area.intersected(QPolygonF(box))
        ink.fill(p, area, style, kind)
        # Separate paths avoid spurious vertical borders at clipped endpoints.
        for arr in low, high:
            _line(p, x, arr, box, style)


def draw_curve(p, sample, style, box, window, limits, ink, control, occupied):
    source = sample.source
    sub = sample.window(window, neighbors=True)
    mask = sample.valid[sub]
    if not mask.any():
        return
    x = box.left()+pixels(sample.x[sub], window, box.width())
    lines = [box.bottom()-pixels(a[sub], limits, box.height()) for a in sample.values]
    if occupied is not None:
        for y in lines:
            occupied.record(x, y, mask, source.connect and style.line != "none")
    every = ink.style.marker_every
    if not every:
        every = max(1, ceil(len(x) * style.size * 2.4 / box.width()))
    stepped = source.kind == "count" and source.step_period
    if stepped:
        runs = _steps(sample.x[sub], mask, stepped)
    else:
        runs = valid_runs(mask) if source.connect else ((i, i+1) for i in np.flatnonzero(mask))
    for n, (a, b) in enumerate(runs):
        if n and n % 1024 == 0:
            control.checkpoint(stage="plot")
        xx, yy = x[a:b], lines[0][a:b]
        if sample.band:
            _band(p, xx, yy, lines[1][a:b], box, style, source.kind, ink)
            continue
        if b-a > 1 and style.line != "none":
            if stepped:
                # Only the drawing path changes. Original samples feed CSV and statistics.
                xx, yy = np.repeat(xx, 2)[1:], np.repeat(yy, 2)[:-1]
                if occupied is not None:
                    occupied.record(xx, yy, np.ones(len(xx), dtype=bool), True)
            _line(p, xx, yy, box, style)
        marker = style
        if b-a == 1 and style.marker == "none":
            marker = replace(style, marker="circle")
        if marker.marker == "none":
            continue
        visible = np.flatnonzero((xx >= box.left()) & (xx <= box.right()) &
                                 (yy >= box.top()) & (yy <= box.bottom()))
        if source.connect and style.line != "none" and len(visible):
            for i in np.unique(np.r_[visible[::every], visible[-1]]):
                ink.marker(p, xx[i], yy[i], marker)
        else:
            for i in visible:
                ink.marker(p, xx[i], yy[i], marker)
