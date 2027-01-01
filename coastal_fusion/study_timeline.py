"""Chronological lanes. Pack collisions vertically without displacing a timestamp."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import replace
from heapq import heappop, heappush
from operator import attrgetter

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from .study_axes import pixels
from .study_controls import STATES
from .study_drawing import draw_marker
from .study_format import format_time
from .study_models import Event, ReportClock


_STATES = {**STATES, 'updated': STATES['confirmed'], 'prediction': STATES['coasting'],
           'expired': ('Caducada', 'Expired')}


_TIME = attrgetter('time')
_CENTER = Qt.AlignmentFlag.AlignCenter
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _centered(cluster, center, pitch):
    slots = {row: i for i, row in enumerate(sorted({r for _, _, r in cluster}))}
    for event, x, row in cluster:
        yield event, x, center + (slots[row] - (len(slots)-1)/2) * pitch


class Timeline:
    def __init__(self, events: tuple[Event, ...], reports: tuple[ReportClock, ...] = (),
                 life=(), lifetimes=(), hidden=()):
        self.lanes = defaultdict(list)
        self.labels = {}
        self.hits = []
        self.regions = []
        self.occupied = []
        self.clocks = {r.scope: r for r in reports}
        self.lifecycle = bool(life)
        self.members = {id(e): m for e, m in zip(events, life)} if life else {}
        self.spans = {}
        self.groups = set()
        self.multiple = len({e.scope for e in events}) > 1
        bounds = {(s, n): (a, b) for s, n, a, b in lifetimes}
        if life:
            # Compact scope labels are unique within the query. Sorting by
            # scope first keeps repeated track IDs in distinct policy groups.
            events = sorted(events, key=lambda e: (e.lane, self.members[id(e)][0]))
        previous = None
        for event in events:
            if event.kind in hidden:
                continue
            name = event.lane
            if life:
                number = self.members[id(event)][0]
                name = (number or '—') + (' · ' + name if self.multiple else '')
                if previous is not None and previous != event.scope:
                    self.groups.add(name)
                previous = event.scope
                if (event.scope, number) in bounds:
                    self.spans[name] = bounds[event.scope, number]
            self.lanes[name].append(event)
            self.labels.setdefault(event.kind, event.label)
        for lane in self.lanes.values():
            lane.sort(key=_TIME)

    def reading(self, event, spanish):
        number, before, after = self.members[id(event)]

        def state(token):
            if event.kind == 'confirmation' and token == 'confirmed':
                return 'Confirmada' if spanish else 'Confirmed'
            return _STATES[token][not spanish] if token in _STATES else token

        change = ' → '.join(state(s) for s in (before, after) if s)
        return ' · '.join(filter(None, (number, event.label, change, event.lane if self.multiple else '')))

    def line(self, name, interval, rect):
        if name in self.spans:
            a, b = self.spans[name]
            start, end = max(a, interval[0]), min(b, interval[1])
            if start < end:
                return tuple(rect.left() + pixels(t, interval, rect.width()) for t in (start, end))
        return None

    @staticmethod
    def positions(rows, center, pitch, styles):
        """Center each collision cluster on its own track, with no x jitter."""
        ordered = sorted(((x, i, e) for i, row in enumerate(rows) for e, x in row),
                         key=lambda item: item[0])
        cluster, right = [], float('-inf')
        for x, row, event in ordered:
            r = styles[event.kind].size * .72 + 2
            if cluster and x - r >= right:
                yield from _centered(cluster, center, pitch)
                cluster.clear()
            right = max(right, x + r)
            cluster.append((event, x, row))
        if cluster:
            yield from _centered(cluster, center, pitch)

    def at(self, instant: float):
        for lane in self.lanes.values():
            i = bisect_left(lane, instant, key=_TIME)
            while i < len(lane) and lane[i].time == instant:
                yield lane[i]
                i += 1

    def _pack(self, rect, interval, styles):
        """Allocate just enough tracks in each lane, including exact ties."""
        start, end = interval
        for name, lane in self.lanes.items():
            a = bisect_left(lane, start, key=_TIME)
            b = bisect_right(lane, end, key=_TIME)
            # Reserve a separate rail for the publication grid when displaying
            # a single report. A global tick is not a report decision.
            rows, ticks, occupied, tick_slots = [], [], [], []
            for i in range(a, b):
                event = lane[i]
                if event.kind not in styles:
                    continue
                x = rect.left() + pixels(event.time, interval, rect.width())
                size = styles[event.kind].size * .72 + 2
                if self.clocks and event.kind == 'publication':
                    target, heap = ticks, tick_slots
                else:
                    target, heap = rows, occupied
                if heap and heap[0][0] <= x - size:
                    row = heappop(heap)[1]
                else:
                    row = len(target)
                    target.append([])
                heappush(heap, (x + size, row))
                target[row].append((event, x))
            yield name, rows + ticks

    def _lane(self, painter, region, name):
        painter.save()
        font = painter.font()
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        painter.setPen(QColor('#e1eff8'))
        width = int(region.width())
        first, _, tail = name.partition(' · ')
        if tail and fm.horizontalAdvance(name) > width and region.height() >= 2*fm.height():
            lines = (first, tail)
        else:
            lines = (name,)
        top = region.center().y() - len(lines)*fm.height()/2
        for line in lines:
            text = fm.elidedText(line, Qt.TextElideMode.ElideMiddle, width)
            painter.drawText(QRectF(region.left(), top, width, fm.height()), _RIGHT, text)
            painter.setPen(QColor('#b2ccd9'))
            top += fm.height()
        painter.restore()

    def _labels(self, event, spanish):
        """Life rows use symbols only. Report labels use compact seconds."""
        if self.lifecycle:
            return ()
        stamp = format_time(round(event.time, 3), spanish)
        if not self.clocks:
            if event.kind == 'publication':
                return ()
            return (event.label + ' · ' + stamp, stamp)
        if event.kind == 'publication':
            clock = self.clocks.get(event.scope)
            if not (event.public_tracks and clock and event.time == clock.published):
                return ()
            name = 'Publicado' if spanish else 'Published'
        elif event.kind == 'rejection' and event.status == 'rejected_out_of_sequence':
            name = 'Fuera de secuencia' if spanish else 'Out of sequence'
        elif event.kind in ('observation', 'reception'):
            return (stamp,)
        else:
            name = event.label
        return (name + ' · ' + stamp, stamp)

    def _row(self, painter, rect, row, y, styles, spanish):
        fm = painter.fontMetrics()
        used = rect.left()
        for j, (event, x) in enumerate(row):
            point = QPointF(x, y)
            self.hits.append((point, event))
            style = styles[event.kind]
            if self.clocks and event.kind == 'publication' and not event.public_tracks:
                # Muted ticks still carry a full hit target, identifier and instant.
                style = replace(style, opacity=style.opacity*.42)
            draw_marker(painter, point, style)
            margin = style.size * .72 + 5
            self.occupied.append(QRectF(x-margin, y-margin, 2*margin, 2*margin))
            after = rect.right()
            if j+1 < len(row):
                neighbor, stop = row[j+1]
                after = stop - styles[neighbor.kind].size * .72 - 5
            if max(after-x, x-used) < margin + fm.horizontalAdvance('0 s'):
                used = x + margin
                continue
            for text in self._labels(event, spanish):
                width = fm.horizontalAdvance(text) + 4
                if after-x >= width + margin:
                    left = x + margin
                elif x-used >= width + margin:
                    left = x - margin - width
                else:
                    continue
                area = QRectF(left, y-fm.height()/2, width, fm.height())
                self.occupied.append(area)
                painter.fillRect(area, QColor('#0e1e2b'))
                painter.setPen(QColor(style.color))
                painter.drawText(area, _CENTER, text)
                used = left + width + 5
                break
            used = max(used, x + margin)

    def paint(self, painter, rect, interval, styles, scroll, spanish):
        self.hits.clear()
        self.occupied.clear()
        self.regions.clear()
        lanes = list(self._pack(rect, interval, styles))
        font_height = painter.fontMetrics().height()
        pitch = max(font_height + 4, max((s.size * 1.5 + 5 for s in styles.values()), default=20))
        if self.lifecycle:
            pitch = max((s.size * 1.5 + 4 for s in styles.values()), default=16)
        lines = 2 if self.lifecycle and self.multiple else 1
        heights = [max(pitch * len(rows) + 8, lines * font_height + 14) for _, rows in lanes]
        extra = max(0, rect.height() - sum(heights)) / len(lanes)
        scroll.setPageStep(int(rect.height()))
        scroll.setSingleStep(round(pitch))
        scroll.setRange(0, max(0, round(sum(heights)-rect.height())))
        scroll.setVisible(scroll.maximum() > 0)
        top = rect.top() - scroll.value()
        painter.save()
        painter.setClipRect(QRectF(0, rect.top(), rect.right() + 16, rect.height()))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for lane_index, ((name, rows), height) in enumerate(zip(lanes, heights)):
            bottom = top + height + extra
            if top > rect.bottom():
                break
            if bottom > rect.top():
                if lane_index % 2:
                    painter.fillRect(QRectF(0, top, rect.right(), bottom-top), QColor(75, 141, 174, 18))
                painter.setPen(QPen(QColor('#59829e'), 2) if name in self.groups else QColor('#294356'))
                painter.drawLine(QPointF(3, top), QPointF(rect.right(), top))
                visible = QRectF(4, max(rect.top(), top), rect.left()-15,
                                 min(rect.bottom(), bottom)-max(rect.top(), top))
                if visible.height() >= font_height:
                    scope = self.lanes[name][0].scope
                    self.regions.append((visible, name + (' · ' + repr(scope) if scope else '')))
                    self._lane(painter, visible, name)
                spacing = (bottom - top - 8)/max(1, len(rows))
                if self.lifecycle:
                    center = (top + bottom) / 2
                    segment = self.line(name, interval, rect)
                    if segment:
                        painter.setPen(QPen(QColor('#7196ad'), 1.4))
                        painter.drawLine(QPointF(segment[0], center), QPointF(segment[1], center))
                    for event, x, y in self.positions(rows, center, pitch, styles):
                        if not rect.top() <= y <= rect.bottom():
                            continue
                        if center != y:
                            painter.setPen(QColor('#507187'))
                            painter.drawLine(QPointF(x, center), QPointF(x, y))
                        self._row(painter, rect, [(event, x)], y, styles, spanish)
                    top = bottom
                    continue
                if self.clocks:
                    # Connect only records backed by the same report ID and
                    # track number. The end mark is its first evidenced publication.
                    clock = self.clocks.get(self.lanes[name][0].scope)
                    if clock and clock.published is not None:
                        link = {}
                        for i, row in enumerate(rows):
                            for event, x in row:
                                if (event.kind == 'incorporation' or
                                        (event.public_tracks and event.time == clock.published)):
                                    link[event.kind] = QPointF(x, top + 4 + spacing*(i+.5))
                        if 'incorporation' in link and 'publication' in link:
                            painter.setPen(QPen(QColor('#549e9a'), 1.8, Qt.PenStyle.DashLine))
                            painter.drawLine(link['incorporation'], link['publication'])
                for i, row in enumerate(rows):
                    y = top + 4 + spacing*(i+.5)
                    if not rect.top() <= y <= rect.bottom():
                        continue
                    painter.setPen(QColor('#294356'))
                    painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                    self._row(painter, rect, row, y, styles, spanish)
            top = bottom
        painter.restore()

    def nearest(self, position):
        nearby = ((point, event) for point, event in self.hits if abs(point.x()-position.x()) <= 10)
        hit = min(nearby, key=lambda pair: (pair[0]-position).manhattanLength(), default=None)
        return hit[1] if hit and abs(hit[0].y()-position.y()) <= 12 else None
