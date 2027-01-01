"""Styles shared by the study legend and plots. All coordinates remain in SI."""
from __future__ import annotations

from dataclasses import replace
import re
from zlib import crc32

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from pyqtgraph.functions import arrayToQPath, arrayToQPolygonF

from .study_axes import grid_chunks, pixels
from .study_models import CurveStyle, Series


BACKGROUND = '#0c1722'
PALETTE = ('#49c9ff', '#ffd15c', '#ce9aff', '#55debc', '#ff96c6', '#ffad6d',
           '#9ddf78', '#94b0ff', '#ff8984', '#bdd2e2')
MARKERS = ('circle', 'square', 'diamond', 'triangle')
SEMANTIC = {'gospa': 1, 'missed': 5, 'false': 2, 'localisation': 0, 'position': 1,
            'radar_position': 0, 'ais_position': 2, 'ais_identity': 3, 'eoir_classification': 5}
EVENTS = {
    'observation': ('#b9ccdf', 'triangle'),
    'reception': ('#49c9ff', 'ring'),
    'incorporation': ('#ffd15c', 'diamond'),
    'rejection': ('#ff8984', 'cross'),
    'duplicate': ('#d4a674', 'open_diamond'),
    'publication': ('#55debc', 'square'),
    'confirmation': ('#ce9aff', 'open_diamond'),
    'first_confirmation': ('#9ddf78', 'open_square'),
    'transition': ('#ffad6d', 'ring'),
    'expiry': ('#c7d4df', 'cross'),
    'creation': ('#ff96c6', 'triangle'),
    'other': ('#94b0ff', 'circle'),
}
PENS = {'none': Qt.PenStyle.NoPen, 'solid': Qt.PenStyle.SolidLine,
        'dash': Qt.PenStyle.DashLine, 'dot': Qt.PenStyle.DotLine, 'dashdot': Qt.PenStyle.DashDotLine}


def _apply(style: CurveStyle, override: CurveStyle | None, highlighted: bool) -> CurveStyle:
    if override is not None:
        style = CurveStyle(
            color=override.color or style.color, width=override.width or style.width,
            line=style.line if override.line == 'auto' else override.line,
            marker=style.marker if override.marker == 'auto' else override.marker,
            size=override.size or style.size,
            opacity=style.opacity if override.opacity < 0 else override.opacity)
    if highlighted:
        return replace(style, width=max(2.6, style.width + 1), size=style.size + 2, opacity=1.)
    return style


def event_style(kind: str, override=None, highlighted=False) -> CurveStyle:
    color, marker = EVENTS.get(kind, EVENTS['other'])
    return _apply(CurveStyle(color, 2., 'none', marker, 12.), override, highlighted)


def _identity(key: str) -> int:
    if key in SEMANTIC:
        return SEMANTIC[key]
    match = re.fullmatch(r'TR(\d+)', key)
    if match:
        # Match the recording palette and cycle the marker independently.
        cycle, index = divmod(int(match[1])-1, len(PALETTE))
        return (2, 0, 5, 3, 1, 4, 6, 7, 8, 9)[index] + cycle*len(PALETTE)
    return crc32(key.encode('utf-8')) >> 16


def curve_style(series: Series, index: int, total: int, override: CurveStyle | None = None,
                highlighted: bool = False) -> CurveStyle:
    """Keep encodings stable across sorting and filtering, including legend rebuilds."""
    kind = series.kind
    if kind == 'event':
        return event_style(series.key, override, highlighted)
    semantic = series.style_key.removeprefix('group:') or series.key
    identity, separator, attribute = semantic.rpartition('|')
    split = separator and attribute in SEMANTIC and re.search(r'(?:^|\|)TR\d+$', identity)
    palette = _identity(attribute if split else semantic) if semantic else index
    color = PALETTE[palette % len(PALETTE)]
    shape_key = identity if split else semantic
    shape = _identity(shape_key)
    if shape >= len(PALETTE):
        # Use another byte for shape. Summing characters collapses e.g.
        # permutations of a run number or different parameter grids.
        shape = crc32(shape_key.encode('utf-8')) >> 8
    marker = MARKERS[shape % len(MARKERS)]
    line = 'solid' if series.connect else 'none'
    if kind == 'count':
        style = CurveStyle('#55debc', 1.6, line, 'square', 6.)
    elif kind == 'mean':
        style = CurveStyle('#f1f7fc', 2.4, 'dash' if series.connect else line, 'circle', 5.)
    elif kind == 'median':
        style = CurveStyle('#ffd15c', 2.2, 'dashdot' if series.connect else line, 'diamond', 6.)
    elif kind == 'percentile':
        style = CurveStyle(color, 1.8, 'dot' if series.connect else line, 'square', 5.)
    elif kind == 'band':
        style = CurveStyle('#88c5fa', 1.35, 'dash', 'none', 5.)
    elif kind == 'ci':
        style = CurveStyle('#e8acff', 1.8, 'solid', 'none', 5.)
    elif series.reference:
        # A recorded parameter set, not a particular numerical cutoff.
        style = CurveStyle(color if separator else '#ffd15c', 2.6, line, 'diamond', 7.)
    elif total > 10 and not highlighted:
        group = _identity(series.group) if series.group else 0
        marker = 'none' if series.connect else 'circle'
        style = CurveStyle(PALETTE[group % len(PALETTE)], 1., line, marker, 3.,
                           max(.035, min(.5, 2.6 / total ** .5)))
    else:
        if series.connect and (separator or series.parameters is not None):
            line = ('solid', 'dash', 'dashdot')[shape % 3]
        style = CurveStyle(color, 1.9, line, marker, 6.)
    if kind in ('mean', 'median', 'count', 'band', 'ci') and series.style_key.startswith('group:'):
        style = replace(style, color=color)
    if series.interval:
        # Guide endpoints delimit support, they are not publications.
        style = replace(style, marker='none')
    style = _apply(style, override, highlighted)
    # A point-only view must neither invent continuity nor disappear on a marker reset.
    if not series.connect and kind not in ('band', 'ci'):
        style = replace(style, line='none', marker=style.marker if style.marker != 'none' else 'circle')
    return style


def curve_pen(style: CurveStyle) -> QPen:
    color = QColor(style.color)
    color.setAlphaF(style.opacity)
    return QPen(color, style.width, PENS[style.line], Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def band_brush(style: CurveStyle, kind: str) -> QBrush:
    """Uncertainty is hatched, population spread is solid, even in one colour."""
    fill = QColor(style.color)
    fill.setAlphaF((.58 if kind == 'ci' else .22) * style.opacity)
    return QBrush(fill, Qt.BrushStyle.BDiagPattern if kind == 'ci' else Qt.BrushStyle.SolidPattern)


def draw_marker(painter: QPainter, pos: QPointF, style: CurveStyle):
    marker = style.marker
    if marker == 'none':
        return
    r = style.size / 2
    color = QColor(style.color)
    color.setAlphaF(style.opacity)
    outline = marker in ('ring', 'open_diamond', 'open_square', 'cross')
    painter.setPen(QPen(color, style.width) if outline else Qt.PenStyle.NoPen)
    painter.setBrush(QColor(BACKGROUND) if outline else color)
    if marker in ('circle', 'ring'):
        painter.drawEllipse(pos, r, r)
    elif marker in ('square', 'open_square'):
        painter.drawRect(QRectF(pos.x() - r, pos.y() - r, 2*r, 2*r))
    elif marker == 'cross':
        for offset in (QPointF(r, r), QPointF(r, -r)):
            painter.drawLine(pos - offset, pos + offset)
    else:
        vertices = ((0, -1), (-1, 1), (1, 1)) if marker == 'triangle' else (
            (0, -1.2), (-1.2, 0), (0, 1.2), (1.2, 0))
        painter.drawPolygon(QPolygonF([pos + QPointF(dx*r, dy*r) for dx, dy in vertices]))


class Samples:
    """One immutable plot input and a numerical view, reused through every gesture."""

    def __init__(self, source: Series, times: np.ndarray, index: int):
        self.source, self.x, self.index = source, times, index
        self.band = source.kind in ('ci', 'band')
        self.values = tuple(np.asarray(y, dtype=float) for y in (
            (source.low, source.high) if self.band else (source.y,)))
        self.valid = np.isfinite(self.values[0])
        if self.band:
            self.valid &= np.isfinite(self.values[1])

    def window(self, interval, neighbors=False):
        start, end = interval
        if self.source.interval and len(self.x):
            return slice(None) if self.x[0] <= end and self.x[-1] >= start else slice(0, 0)
        a = self.x.searchsorted(start)
        b = self.x.searchsorted(end, 'right')
        if neighbors and self.source.connect and b > 0 and a < len(self.x):
            return slice(max(0, a-1), b+1)
        return slice(a, b)


def _band(painter, x, low, high, valid, style, connected, kind):
    """A missing endpoint breaks *both* edges. Isolated intervals remain visible."""
    painter.setPen(curve_pen(style))
    painter.setBrush(band_brush(style, kind))
    if connected:
        boundaries = np.flatnonzero(np.diff(valid, prepend=False, append=False))
        ranges = zip(boundaries[::2], boundaries[1::2])
    else:
        ranges = ((i, i+1) for i in np.flatnonzero(valid))
    for a, b in ranges:
        if b == a+1:
            painter.drawLine(QPointF(x[a], low[a]), QPointF(x[a], high[a]))
            for value in (low[a], high[a]):
                painter.drawLine(QPointF(x[a]-3, value), QPointF(x[a]+3, value))
        else:
            xx = x[a:b]
            painter.drawPolygon(arrayToQPolygonF(np.r_[xx, xx[::-1]], np.r_[low[a:b], high[a:b][::-1]]))


def visible_indices(x, valid, arrays, width):
    """Keep actual samples at both ends and both extrema of each pixel column.

    Split at every validity transition and retain *every* vertex of repeated
    timestamps (vertical jumps). All input buffers remain intact. Sparse views
    and disconnected point series are drawn in full.
    """
    if len(x) <= width * 8:
        return slice(None)
    edges = np.flatnonzero((np.diff(np.floor(x)) != 0) | (valid[1:] != valid[:-1])) + 1
    start = np.r_[0, edges]
    sizes = np.diff(np.r_[start, len(x)])
    keep = np.zeros(len(x), bool)
    keep[start] = keep[start+sizes-1] = True
    repeated = np.flatnonzero(x[1:] == x[:-1])
    keep[repeated] = keep[repeated+1] = True
    all_indices = np.arange(len(x))
    for array in arrays:
        for operation in (np.minimum, np.maximum):
            target = np.repeat(operation.reduceat(array, start), sizes)
            matches = np.where(array == target, all_indices, len(x))
            first = np.minimum.reduceat(matches, start)
            keep[first[first < len(x)]] = True
    return keep


def draw_context(painter, rows, style, rect, interval, y_range):
    """Batch thin contextual curves sharing a publication grid and a pen.

    Explicit edges prevent every join across rows or missing values. Batching
    bounds the number of hand-offs to the scientific worker during Qt painting.
    """
    first = rows[0]
    window = first.window(interval, neighbors=True)
    if not len(first.x[window]):
        return
    x = rect.left() + pixels(first.x[window], interval, rect.width())
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setClipRect(rect.adjusted(-2, -2, 2, 2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for block in grid_chunks(rows, window):
        y = np.stack([r.values[0][window] for r in block])
        y = rect.bottom() - pixels(y, y_range, rect.height())
        xx = np.broadcast_to(x, y.shape)
        valid = np.isfinite(y)
        if not valid.any():
            continue
        edges = np.zeros_like(valid)
        edges[:, :-1] = valid[:, :-1] & valid[:, 1:]
        painter.setPen(curve_pen(style))
        painter.drawPath(arrayToQPath(xx[valid], y[valid], connect=edges[valid], finiteCheck=False))
        singles = valid & ~edges & ~np.roll(edges, 1, axis=1)
        if singles.any():
            pen = curve_pen(style)
            pen.setWidthF(style.size)
            painter.setPen(pen)
            painter.drawPoints(arrayToQPolygonF(xx[singles], y[singles]))
    painter.restore()


def draw_samples(painter: QPainter, samples: Samples, style: CurveStyle, axes: QRectF,
                 interval, y_range, *, steps=False):
    """Clip by time and use original coordinates throughout, including repeated times."""
    window = samples.window(interval, neighbors=True)
    valid = samples.valid[window]
    if not valid.any():
        return
    t = samples.x[window]
    if samples.source.interval:
        t = np.clip(t, *interval)
    x = axes.left() + pixels(t, interval, axes.width())
    arrays = [values[window] for values in samples.values]
    if samples.source.connect and style.line != 'none':
        indices = visible_indices(x, valid, arrays, axes.width())
        x, valid = x[indices], valid[indices]
        arrays = [values[indices] for values in arrays]
    y = axes.bottom() - pixels(arrays[0], y_range, axes.height())
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, style.width > 1)
    if samples.band:
        high = axes.bottom() - pixels(arrays[1], y_range, axes.height())
        _band(painter, x, y, high, valid, style, samples.source.connect, samples.source.kind)
        return
    if style.line != 'none':
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(curve_pen(style))
        if steps:
            # Only connect adjacent, valid observations. No support is added to
            # the query buffers or to hit testing between two publications.
            i = np.flatnonzero(valid[1:] & valid[:-1] & (np.diff(t) <= steps + 1e-8))
            if len(i):
                xx = np.column_stack((x[i], x[i+1], x[i+1], x[i+1]))
                yy = np.column_stack((y[i], y[i], y[i], y[i+1]))
                painter.drawLines(arrayToQPolygonF(xx.ravel(), yy.ravel()))
        elif style.width > 1 and len(x) > 400 and style.line == 'solid':
            # A single wide self-crossing stroked path can take seconds in the
            # Windows raster engine. Draw its actual disjoint segment pairs.
            pairs = np.flatnonzero(valid[1:] & valid[:-1])
            both = np.column_stack((pairs, pairs+1)).ravel()
            painter.drawLines(arrayToQPolygonF(x[both], y[both]))
        elif valid.all():
            painter.drawPolyline(arrayToQPolygonF(x, y))
            if style.marker == 'none' and len(x) > 1:
                return
        else:
            painter.drawPath(arrayToQPath(x, y, connect='finite'))
    # Keep one-point segments, also for markerless or extremely dense curves.
    if steps and style.line != 'none':
        singles = valid.copy()
        singles[i] = singles[i+1] = False
    else:
        singles = valid & ~np.r_[False, valid[:-1]] & ~np.r_[valid[1:], False]
    if style.line == 'none':
        indices = np.flatnonzero(valid)
    elif style.marker == 'none':
        if not singles.any():
            return
        indices = np.flatnonzero(singles)
    else:
        points = np.flatnonzero(valid)
        stride = max(1, int(np.ceil(len(points) * (style.size + 4) / axes.width())))
        indices = np.union1d(points[::stride], np.flatnonzero(singles))
    if style.marker == 'none':
        style = replace(style, marker='circle')
    if len(indices) > 160 and style.marker in ('circle', 'square'):
        color = QColor(style.color)
        color.setAlphaF(style.opacity)
        cap = Qt.PenCapStyle.RoundCap if style.marker == 'circle' else Qt.PenCapStyle.SquareCap
        painter.setPen(QPen(color, style.size, Qt.PenStyle.SolidLine, cap))
        painter.drawPoints(arrayToQPolygonF(x[indices], y[indices]))
    else:
        for i in indices:
            draw_marker(painter, QPointF(x[i], y[i]), style)
