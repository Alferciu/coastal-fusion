"""Native, time-linked study canvas. Rendering never changes the study population."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import replace
from html import escape
from itertools import groupby
import math
import sys

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from shiboken6 import isValid

from .study_axes import SECONDS, extent, number, pixels, ticks
from .study_drawing import (BACKGROUND, EVENTS, Samples, band_brush, curve_pen, curve_style,
                            draw_context, draw_marker, draw_samples, event_style)
from .study_format import format_time, format_value
from .study_models import PanelData, PlotStyle
from .study_timeline import Timeline


_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_CENTER = Qt.AlignmentFlag.AlignCenter
_AXIS, _GRID, _TEXT = '#b4cddd', '#263c4d', '#e3f0f9'


class StudyChart(QtWidgets.QWidget):
    # Embedded views have a shared inspector and an external series key.
    embedded = False
    rangeChanged = QtCore.Signal(float, float)
    cursorMoved = QtCore.Signal(object)
    hovered = QtCore.Signal(str)
    toggleHighlight = QtCore.Signal(str)
    activated = QtCore.Signal()

    def __init__(self, language='es', parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(120, 86)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        self._scroll = QtWidgets.QScrollBar(Qt.Orientation.Vertical, self)
        self._scroll.hide()
        self._scroll.valueChanged.connect(self._invalidate)
        self._style = PlotStyle()
        self._overrides = {}
        self._group = None
        self._span = self._home = (0., 1.)
        self._hidden = self._highlights = frozenset()
        self._cursor = self._drag = self._hover_event = None
        self._hover = self._legend_hover = ''
        self._legend_regions = []
        self._layer = self._metrics = None
        self._es = language.startswith('es')
        self.set_data(PanelData())

    def _tr(self, es, en):
        return es if self._es else en

    def set_language(self, language):
        self._es = language.startswith('es')
        self._relayout()

    def set_data(self, data: PanelData):
        self.data = data
        self._samples = {}
        times = {}
        limits = []
        for i, series in enumerate(data.series):
            # Share the numerical axis iff the producer shared the publication grid.
            if id(series.x) not in times:
                times[id(series.x)] = np.asarray(series.x, dtype=float)
            self._samples[series.key] = Samples(series, times[id(series.x)], i)
            if series.x:
                limits.extend((series.x[0], series.x[-1]))
        self._timeline = Timeline(data.events, data.reports, data.life, data.lifetimes)
        for span in self._timeline.spans.values():
            limits.extend(span)
        for events in self._timeline.lanes.values():
            limits.extend((events[0].time, events[-1].time))
        self._scroll.setValue(0)
        self._scroll.hide()
        self._hover, self._hover_event, self._cursor = '', None, None
        self._home = self._span = self._interval(min(limits), max(limits)) if limits else (0., 1.)
        self._relayout()

    def set_style(self, style, overrides):
        self._style, self._overrides = style, dict(overrides)
        self._relayout()

    def set_visual(self, hidden, highlighted, hovered=''):
        hidden, highlighted = frozenset(hidden), frozenset(highlighted)
        self._legend_hover = hovered
        if (hidden, highlighted) == (self._hidden, self._highlights):
            self.update()
            return
        self._hidden, self._highlights = hidden, highlighted
        self._relayout()

    @property
    def time_range(self):
        return self._span

    @staticmethod
    def _interval(start, end):
        if start == end:
            margin = max(.5, 16*math.ulp(start))
            left = max(0. if start >= 0 else -sys.float_info.max, start-margin)
            return left, min(sys.float_info.max, end+margin)
        return start, end

    def set_range(self, start, end):
        if not (math.isfinite(start) and math.isfinite(end) and start <= end):
            return
        span = self._interval(start, end)
        if span != self._span:
            self._span = span
            self._relayout()

    def set_cursor(self, t):
        self._cursor = t
        self.update()

    def reset_view(self):
        self._navigate(*self._home)

    def set_link_group(self, workspace):
        """Join a layout group. The workspace synchronizes logical coordinate changes."""
        if self._group is workspace:
            return
        self._relayout()
        self._group = workspace
        self._relayout()

    def _peers(self):
        if self._group is not None and isValid(self._group):
            for other in self._group.findChildren(StudyChart):
                if other is not self and other._group is self._group and other.isVisible():
                    yield other

    def _invalidate(self):
        self._layer = None
        self.update()

    def _relayout(self):
        self._metrics = None
        self._invalidate()
        for chart in self._peers():
            chart._invalidate()

    def resizeEvent(self, event):
        self._relayout()
        super().resizeEvent(event)

    def showEvent(self, event):
        self._relayout()
        super().showEvent(event)

    def hideEvent(self, event):
        self._relayout()
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() in (QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.DevicePixelRatioChange):
            self._relayout()
        super().changeEvent(event)

    def _unit(self, unit):
        if unit == 's':
            return self._style.age_unit
        if unit == 'count':
            return self._tr('n.º', 'count')
        if unit == 'fraction':
            return '%'
        return unit

    def _visible(self, sample):
        return sample.source.key not in self._hidden and (not sample.band or self._style.bands)

    def _measure(self):
        if self._metrics is not None:
            return self._metrics
        font = self.fontMetrics()
        row = font.height() + 5
        tall = self.height() >= row*7
        self._visible_rows = [s for s in self._samples.values() if self._visible(s)]
        self._readout_rows = sorted(self._visible_rows,
                                    key=lambda s: (not s.source.reference, s.source.kind == 'individual'))
        self._active_highlights = self._highlights - self._hidden
        self._has_legend = not self.embedded and self._style.legend and self.height() >= row*6
        self._footer = not self.embedded and self.height() >= row*5
        self._shared_footer = bool(self._group is not None and not self._style.x_label)
        top = (row if self._has_legend else 0) + max(9, font.height()//2+2)
        self._x_title = self.embedded or tall or bool(self._style.x_label) or (self._shared_footer and self._footer)
        bottom = row * (1 + self._x_title + (self._footer and not self._shared_footer)) + 4
        if self._timeline.lanes:
            # Long policy names may wrap at the separator; shared margins
            # must leave linked plots room for the same logical interval.
            width = max(font.horizontalAdvance(part) for s in self._timeline.lanes
                        for part in (s.split(' · ', 1) if self._timeline.lifecycle else [s.partition(' · ')[0]]))
            left = min(self.width()*.32, width * 1.08 + 25)
            self._y_ticks = ()
        else:
            unit = self.data.unit or (self.data.series[0].unit if self.data.series else '')
            disp = self._unit(unit)
            label = self._style.y_label
            if disp and self._style.show_unit:
                label += f' ({disp})' if label else disp
            self._y_title = label
            count = unit == 'count'
            auto = extent(self._visible_rows, self._span, count)
            self._has_values = auto is not None
            self._y_range = self._style.y_range or auto or (0., 1.)
            if self.embedded:
                top += row
                if count and not self._style.y_range:
                    self._y_range = 0., max(1., self._y_range[1])
            height = self.height() - top - bottom
            self._y_ticks = tuple(ticks(*self._y_range, min(10, max(2, height // (row+8))),
                                        self._es, integer=count, unit=disp))
            left = max((font.horizontalAdvance(text) for _, text in self._y_ticks), default=0) + 15
            if self.embedded:
                left = max(left, font.horizontalAdvance(label)+16)
            elif label:
                left += row
        self._metrics = max(34, round(left)), top, max(22, self._scroll.sizeHint().width()+10), bottom
        return self._metrics

    def plot_rect(self):
        """Intersect the actual drawable widths, including all visible linked labels."""
        left, top, right, bottom = self._measure()
        origin = self.mapToGlobal(QtCore.QPoint()).x()
        edge = self.width() - right
        for peer in self._peers():
            margin, _, reserve, _ = peer._measure()
            offset = peer.mapToGlobal(QtCore.QPoint()).x() - origin
            if offset < self.width() and offset + peer.width() > 0:
                left = max(left, offset + margin)
                edge = min(edge, offset + peer.width() - reserve)
        return QRectF(left, top, max(1, edge-left), max(1, self.height()-top-bottom))

    def _x(self, t, rect):
        return rect.left() + pixels(t, self._span, rect.width())

    def _time(self, px, rect):
        fraction = (px-rect.left()) / rect.width()
        return self._span[0]*(1-fraction) + self._span[1]*fraction

    def _y(self, value, rect):
        return rect.bottom() - pixels(value, self._y_range, rect.height())

    def _curve(self, sample, hover=False):
        key = sample.source.key
        accent = key in self._highlights or hover
        style = curve_style(sample.source, sample.index, len(self._samples), self._overrides.get(key), accent)
        if not (accent or sample.source.reference) and self._active_highlights and sample.source.kind == 'individual':
            return replace(style, opacity=style.opacity*.55)
        return style

    def _events(self):
        return {key: event_style(key, self._overrides.get(key), key in self._highlights)
                for key in dict.fromkeys((*EVENTS, *self._timeline.labels))
                if key in self._timeline.labels and key not in self._hidden}

    def _legend(self, painter, rect):
        self._legend_regions.clear()
        if not self._has_legend:
            return
        painter.save()
        row = painter.fontMetrics().height() + 5
        base = painter.font()
        strong = QtGui.QFont(base)
        strong.setWeight(QtGui.QFont.Weight.DemiBold)
        font = QtGui.QFontMetrics(strong)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        items = [(key, ('★ ' if key in self._highlights else '') + self._timeline.labels[key], style, 'event')
                 for key, style in self._events().items()]
        total = len(self._visible_rows) + len(items)
        for sample in sorted(self._visible_rows,
                             key=lambda s: (s.source.key not in self._highlights, not s.source.reference,
                                            s.source.kind == 'individual')):
            key = sample.source.key
            if (len(self._samples) > 10 and key not in self._highlights and not sample.source.reference
                    and sample.source.kind == 'individual'):
                continue
            label = ('★ ' if key in self._highlights else '') + sample.source.label
            items.append((key, label, self._curve(sample), sample.source.kind))
        if not items and self._visible_rows:
            groups = {}
            for sample in self._visible_rows:
                groups.setdefault(sample.source.group, sample)
            for sample in groups.values():
                style = replace(self._curve(sample), opacity=1.)
                title = sample.source.caption or self._tr('Series individuales', 'Individual series')
                items.append(('', title, style, 'group'))
            total = len(items)
        if not items:
            painter.restore()
            return
        x = int(rect.left())
        natural = [font.horizontalAdvance(text)+46 for _, text, _, _ in items]
        more = font.horizontalAdvance(f'+{total}') + 10
        if sum(natural) > rect.width() and x > 12:
            x = 12
        available_width = max(1, int(rect.right()) - x)
        # Use the actual widths. A long first summary and several short track IDs
        # often fit without truncation even where equal-width slots would not.
        used = count = 0
        for width in natural:
            reserve = 0 if count+1 == total else more
            if count and used + width + reserve > available_width:
                break
            count += 1
            used += width
        space = available_width - (more if total > count else 0)
        gap = max(0, min(55, int((space - used)/count)))
        for (key, text, style, kind), width in zip(items[:count], natural):
            available = max(28, min(space, width))
            style = replace(style, opacity=max(.7, style.opacity))
            painter.setPen(curve_pen(style))
            if kind in ('band', 'ci'):
                painter.setBrush(band_brush(style, kind))
                painter.drawRect(QRectF(x, row/2-5, 23, 10))
            else:
                painter.drawLine(QPointF(x, row/2), QPointF(x+23, row/2))
                draw_marker(painter, QPointF(x+11.5, row/2), replace(style, size=min(10., style.size)))
            focused = key in self._highlights
            primary = focused or kind not in ('individual', 'group', 'event') or (
                key in self._samples and self._samples[key].source.reference)
            painter.setFont(strong if primary else base)
            painter.setPen(QColor(style.color if focused else (_TEXT if primary else _AXIS)))
            label = font.elidedText(text, Qt.TextElideMode.ElideMiddle, max(1, available-40))
            painter.drawText(QRectF(x+30, 0, max(1, available-30), row), _LEFT, label)
            self._legend_regions.append((QRectF(x, 0, available, row), key, text))
            x += available + gap
        if total > count:
            painter.setPen(QColor(_AXIS))
            painter.drawText(QRectF(x, 0, self.width()-x, row), _LEFT, f'+{total-count}')
        painter.restore()

    def _axes(self, painter, rect):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        font = painter.fontMetrics()
        row = font.height() + 5
        clock = self._style.time_format == 'clock'
        unit = 's' if self._style.time_format == 'seconds' else self._style.time_format
        target = min(12, max(1, round(rect.width() / (100 if clock else 78))))
        xticks = tuple(ticks(*self._span, target, self._es, clock=clock, unit=unit))
        last = -10
        for instant, text in xticks:
            x = self._x(instant, rect)
            if self._style.grid:
                painter.setPen(QColor(_GRID))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            painter.setPen(QColor(_AXIS))
            width = font.horizontalAdvance(text)+4
            left = min(self.width()-width-2, max(2, x-width/2))
            if left >= last + 6:
                painter.drawText(QRectF(left, rect.bottom()+2, width, row), _CENTER, text)
                last = left+width
        if self._x_title:
            label = self._style.x_label or (self._tr('Tiempo', 'Time') if self.embedded
                                            else self._tr('Tiempo lógico', 'Logical time'))
            if self._style.show_unit:
                suffix = ('hh:mm:ss' if self._span[1] >= 3600 else 'mm:ss') if clock else unit
                label += f' ({suffix})'
            painter.setPen(QColor(_AXIS))
            painter.drawText(QRectF(rect.left(), rect.bottom()+row, rect.width(), row), _CENTER,
                             font.elidedText(label, Qt.TextElideMode.ElideRight, int(rect.width())))
        for value, text in self._y_ticks:
            y = self._y(value, rect)
            if self._style.grid:
                painter.setPen(QColor(_GRID))
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor(_AXIS))
            painter.drawText(QRectF(0, y-row/2, rect.left()-10, row), _RIGHT, text)
        painter.setPen(QColor(_AXIS))
        painter.drawLine(rect.topLeft(), rect.bottomLeft())
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        if not self._timeline.lanes and self._y_title:
            if self.embedded:
                painter.drawText(QRectF(0, 0, rect.left()-10, row), _RIGHT, self._y_title)
                return
            painter.save()
            painter.translate(max(0, rect.left()-self._metrics[0]), rect.bottom())
            painter.rotate(-90)
            painter.drawText(QRectF(0, 0, rect.height(), row), _CENTER,
                             font.elidedText(self._y_title, Qt.TextElideMode.ElideRight, int(rect.height())))
            painter.restore()

    def _draw(self, painter, sample, rect, hover=False):
        painter.save()
        style = self._curve(sample, hover)
        if (len(self._samples) > 10 and not sample.source.connect and not hover
                and sample.source.key not in self._active_highlights and sample.source.kind == 'individual'
                and sample.source.key not in self._overrides and len(sample.x[sample.window(self._span)]) > rect.width()/4):
            # A dot per original sample, including the dense background population.
            style = replace(style, size=1.)
        pad = min(9., style.size*.6 + 1.)
        painter.setClipRect(rect.adjusted(-pad, -pad, pad, pad))
        draw_samples(painter, sample, style, rect, self._span, self._y_range,
                     steps=getattr(sample, 'step_period', None))
        painter.restore()

    def _render(self, painter, rect):
        painter.setFont(self.font())
        self._legend(painter, rect)
        self._axes(painter, rect)
        if self._timeline.lanes:
            width = self._scroll.sizeHint().width()
            self._scroll.setGeometry(self.width()-width, round(rect.top()), width, round(rect.height()))
            self._timeline.paint(painter, rect, self._span, self._events(), self._scroll, self._es)
            return
        if self._has_values:
            # Bands underneath, summaries and persistent selections remain legible on top.
            rows = sorted(self._visible_rows, key=lambda s: (
                not s.band, s.source.key in self._highlights, s.source.reference, s.source.kind != 'individual',
                s.source.kind == 'ci'))
            for group, items in groupby(rows, self._context_group):
                samples = list(items)
                if group and len(samples) >= 8 and len(samples[0].x) <= 8*rect.width():
                    draw_context(painter, samples, self._curve(samples[0]), rect, self._span, self._y_range)
                else:
                    for sample in samples:
                        self._draw(painter, sample, rect)
        else:
            painter.setPen(QColor(_AXIS))
            painter.drawText(rect, _CENTER, self._tr('Sin muestras visibles', 'No visible samples'))

    def _context_group(self, sample):
        source = sample.source
        if self.embedded and source.unit == 'count':
            return None
        if (len(self._samples) > 10 and source.kind == 'individual' and source.connect and not source.interval
                and not source.reference and source.key not in self._highlights and source.key not in self._overrides):
            return id(sample.x), source.group
        return None

    def paintEvent(self, event):
        rect = self.plot_rect()
        if self._layer is None:
            scale = self.devicePixelRatioF()
            layer = QtGui.QPixmap(self.size()*scale)
            layer.setDevicePixelRatio(scale)
            layer.fill(QColor(BACKGROUND))
            with QPainter(layer) as painter:
                self._render(painter, rect)
            self._layer = layer
        with QPainter(self) as painter:
            painter.drawPixmap(0, 0, self._layer)
            key = self._hover or self._legend_hover
            sample = self._samples.get(key)
            if sample and self._visible(sample) and self._has_values:
                self._draw(painter, sample, rect, True)
            if key and key in self._timeline.labels:
                style = event_style(key, self._overrides.get(key), True)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                for point, entry in self._timeline.hits:
                    if entry.kind == key and (not self._timeline.lifecycle
                                              or self._hover_event is None or self._hover_event is entry):
                        draw_marker(painter, point, style)
            if self._cursor is not None and self._span[0] <= self._cursor <= self._span[1]:
                x = self._x(self._cursor, rect)
                painter.save()
                if self.embedded and self._timeline.lanes:
                    # Preserve the cached labels and symbols even as the inspector moves.
                    region = QtGui.QRegion(rect.toAlignedRect())
                    for area in self._timeline.occupied:
                        if area.left() - 1 <= x <= area.right() + 1:
                            region -= QtGui.QRegion(area.toAlignedRect())
                    painter.setClipRegion(region)
                painter.setPen(QPen(QColor('#d2a3ff'), 1.4))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                painter.restore()
            if self._footer and (self._cursor is not None or not self._shared_footer):
                row = self.fontMetrics().height() + 5
                area = QRectF(0, self.height()-row, self.width(), row)
                painter.fillRect(area, QColor('#142737'))
                painter.setPen(QColor(_TEXT if self._cursor is not None else _AXIS))
                text = self.fontMetrics().elidedText(self.readout(exact=False),
                                                    Qt.TextElideMode.ElideRight, self.width()-16)
                painter.drawText(area.adjusted(8, 0, -8, 0), _LEFT, text)

    def _value(self, sample, t, exact):
        source = sample.source
        i = bisect_right(source.x, t)-1
        if i < 0 or (source.x[i] != t and not (source.interval and t <= source.x[-1])):
            return ''
        if not sample.valid[i]:
            value = '—'
        elif exact and source.unit != 'fraction':
            unit = self._unit(source.unit)
            factor = SECONDS.get(unit, 1.)
            value = ' – '.join(str(int(values[i])) if source.unit == 'count' and values[i].is_integer()
                               else number(values[i], self._es, factor) for values in sample.values)
            if unit and source.unit != 'count':
                value += ' ' + unit
        else:
            value = ' – '.join(format_value(values[i], source.unit, self._es, self._style.decimals,
                                             age_unit=self._style.age_unit, exact=exact,
                                             show_unit=k == len(sample.values)-1)
                               for k, values in enumerate(sample.values))
        extra = source.details[i] if exact and i < len(source.details) else ''
        return f'{source.label}  {value}' + ('  ' + extra if extra else '')

    def _event_readings(self, t, exact):
        if self._hover_event and self._hover_event.time == t and self._hover_event.kind not in self._hidden:
            events = (self._hover_event,)
        else:
            events = (e for e in self._timeline.at(t) if e.kind not in self._hidden)
        ticks = 0
        for event in events:
            if (self.data.report_id and not exact and not self._hover_event
                    and event.kind == 'publication' and not event.public_tracks):
                ticks += 1
                continue
            if self._timeline.lifecycle:
                yield self._timeline.reading(event, self._es)
                continue
            details = [event.lane, event.label]
            if event.public_tracks:
                details.append(self._tr('Incluye el informe', 'Includes report'))
                details.extend(event.public_tracks)
                if exact:
                    details.append(event.report_id)
            if exact:
                details.append(event.detail)
            yield ' · '.join(filter(None, details))
        if ticks:
            yield self._tr('Publicaciones sin vínculo acreditado', 'Unverified publications') + f'  {ticks}'

    def _series_readings(self, t, exact):
        chosen = self._hover or self._legend_hover
        keys = dict.fromkeys((chosen, *sorted(self._highlights)))
        for key in keys:
            sample = self._samples.get(key)
            if sample and self._visible(sample):
                yield self._value(sample, t, exact)
        for sample in self._readout_rows:
            if sample.source.key not in keys:
                yield self._value(sample, t, exact)

    def readout(self, exact=True):
        """Exact hits only, with the right-hand value at repeated timestamps."""
        self._measure()
        if self._cursor is None:
            if self._group is not None:
                return ''
            return self._tr('Rueda para acercar · Arrastra para desplazar · Doble clic para restaurar',
                            'Wheel to zoom · Drag to pan · Double-click to fit')
        t = self._cursor
        if self._timeline.lanes:
            parts = [format_time(round(t, 6 if exact else 3), self._es)]
        else:
            parts = [number(t, self._es) + ' s' if exact else format_time(t, self._es)]
        readings = self._event_readings if self._timeline.lanes else self._series_readings
        # Fit the footer to its actual width. Details retain every sample.
        font = self.fontMetrics()
        remaining = self.width() - 16 - font.horizontalAdvance(parts[0])
        spacing = font.horizontalAdvance('   ·   ')
        for value in readings(t, exact):
            if value:
                parts.append(value)
                remaining -= font.horizontalAdvance(value) + spacing
                if remaining < 0:
                    break
        if len(parts) == 1:
            parts.append(self._tr('Sin muestra en este instante', 'No sample at this time'))
        return '   ·   '.join(parts)

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.ToolTip:
            label = next((name for rect, name in self._timeline.regions if rect.contains(event.pos())), '')
            for rect, key, title in self._legend_regions:
                if rect.contains(event.pos()):
                    label = ' · '.join(filter(None, (title, key)))
                    break
            text = label or self.readout()
            if text:
                QtWidgets.QToolTip.showText(event.globalPos(), '<p>'+escape(text)+'</p>', self)
            return True
        return super().event(event)

    def _hit(self, pos, rect):
        """Select by distance in screen coordinates, snap only to a recorded time."""
        t = self._time(pos.x(), rect)
        self._hover_event = self._timeline.nearest(pos) if self._timeline.lanes else None
        if self._hover_event:
            return self._hover_event.time, self._hover_event.kind
        px = rect.width() / (self._span[1]-self._span[0])
        near, bounce, key = t, 10., ''
        distance = 10.
        for sample in self._visible_rows:
            source = sample.source
            i = bisect_left(source.x, t)
            neighbors = [i, i-1]
            if len(source.x) > rect.width()*4:
                # Several hundred original samples may share one screen column.
                # Pick the closest real ordinate, even if it wasn't a displayed extremum.
                a = bisect_left(source.x, t-10/px)
                b = bisect_right(source.x, t+10/px)
                if b-a > 2:
                    dx = (sample.x[a:b] - t) * px
                    for values in sample.values:
                        d = np.hypot(dx, pos.y()-self._y(values[a:b], rect))
                        d[~sample.valid[a:b]] = np.inf
                        neighbors.append(a + int(d.argmin()))
            for j in neighbors:
                if j < 0 or j >= len(source.x):
                    continue
                stamp = source.x[j]
                dx = abs(stamp - t)*px
                if dx > 10:
                    continue
                if dx < bounce and not key:
                    near, bounce = stamp, dx
                if not sample.valid[j]:
                    continue
                for values in sample.values:
                    d = math.hypot(dx, pos.y()-self._y(values[j], rect))
                    if d < distance:
                        distance, near, key = d, stamp, source.key
            # Hovering a connector may highlight the curve. It never produces
            # an interpolated readout in the gap between the two publications.
            if not key and i > 0 and i < len(source.x) and source.connect and not sample.band:
                if sample.valid[i] and sample.valid[i-1] and source.x[i] > source.x[i-1]:
                    ratio = (t-source.x[i-1]) / (source.x[i]-source.x[i-1])
                    a, b = source.y[i-1], source.y[i]
                    value = a if self.embedded and source.unit == 'count' else a + ratio*(b-a)
                    if abs(pos.y()-self._y(value, rect)) <= 5:
                        key = source.key
        return near, key

    def _inspect(self, pos):
        rect = self.plot_rect()
        if rect.contains(pos):
            cursor, key = self._hit(pos, rect)
        else:
            cursor, self._hover_event = None, None
            key = next((k for area, k, _ in self._legend_regions if area.contains(pos)), '')
        if self._hover != key:
            self._hover = key
            self.hovered.emit(key)
        if self._cursor != cursor:
            self.set_cursor(cursor)
            self.cursorMoved.emit(cursor)
        self.update()

    def leaveEvent(self, event):
        if self._drag is None:
            self._inspect(QPointF(-1, -1))
        super().leaveEvent(event)

    def _navigate(self, start, end):
        self.set_range(start, end)
        self.rangeChanged.emit(*self._span)

    def _zoom(self, anchor, factor):
        a, b = self._span
        # Bound only by the resolution of the original floating-point clock.
        width = max((b-a)*factor, math.ulp(b)*32)
        if not math.isfinite(width) or not a < b:
            return
        start = max(0., anchor - (anchor-a) / (b-a) * width)
        self._navigate(start, start+width)

    def _pan(self, amount, span):
        a, b = span
        start = max(0., a+amount*(b-a))
        self._navigate(start, start+(b-a))

    def wheelEvent(self, event):
        steps = min(8., max(-8., event.angleDelta().y()/120.))
        if not steps:
            event.ignore()
            return
        rect = self.plot_rect()
        x = event.position().x()
        if self._scroll.isVisible() and x < rect.left():
            self._scroll.setValue(self._scroll.value()-round(steps*self._scroll.singleStep()))
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._pan(-steps * .1, self._span)
        else:
            self._zoom(self._time(min(rect.right(), max(rect.left(), x)), rect), .8**steps)
        if not self._timeline.lanes:
            self._inspect(event.position())
        event.accept()

    def mousePressEvent(self, event):
        self.activated.emit()
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = (event.position(), self._span)
            event.accept()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag:
            start, span = self._drag
            if abs(pos.x()-start.x()) > 3:
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._pan((start.x()-pos.x()) / self.plot_rect().width(), span)
        else:
            self._inspect(pos)

    def mouseReleaseEvent(self, event):
        if self._drag:
            start, _ = self._drag
            self._drag = None
            self.unsetCursor()
            self._inspect(event.position())
            if self._hover and (event.position()-start).manhattanLength() <= 3:
                self.toggleHighlight.emit(self._hover)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.unsetCursor()
            self.reset_view()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Home, Qt.Key.Key_0):
            self.reset_view()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self._pan(.1 if key == Qt.Key.Key_Right else -.1, self._span)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self._zoom(sum(self._span)/2, 1.25 if key == Qt.Key.Key_Minus else .8)
        else:
            super().keyPressEvent(event)
