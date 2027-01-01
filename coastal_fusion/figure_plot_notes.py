"""Evidence-backed chronology and physical callouts for the publication painter."""
from bisect import bisect_right
from dataclasses import replace
from math import ceil, hypot, isfinite

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen, QPolygonF

from .study_axes import pixels
from .study_format import format_time
from .study_timeline import Timeline
from .figure_labels import event_key
from .figure_preflight import conflict, warn


def wrap(text, font, max_width):
    """Wrap natural-language labels, preserving every word and explicit break."""
    lines = []
    for line in text.splitlines():
        current = ""
        for word in line.split():
            candidate = (current+" "+word).strip()
            if current and font.horizontalAdvance(candidate) > max_width:
                lines.append(current)
                current = word
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines


class Obstacles:
    """Track rectangles exactly and estimate the ink under candidate callouts.

    This small occupancy map affects text placement only. Its resolution depends
    on the actual text height, independently of monitor and export pixel density.
    """
    def __init__(self, rect, line):
        self.items = []
        self.left = rect.left()
        self.top = rect.top()
        self.step = line/5
        self.grid = np.zeros((ceil(rect.height()/self.step)+1, ceil(rect.width()/self.step)+1), bool)

    def record(self, x, y, mask, connected):
        xx = (x - self.left) / self.step
        yy = (y - self.top) / self.step
        rows, cols = self.grid.shape
        valid = mask & (xx >= 0) & (yy >= 0) & (xx < cols) & (yy < rows)
        self.grid[yy[valid].astype(int), xx[valid].astype(int)] = True
        if connected:
            # Add the cells between sparse samples without joining missing data.
            for i in np.flatnonzero(valid[1:] & valid[:-1] &
                                    (np.maximum(abs(np.diff(xx)), abs(np.diff(yy))) > 1)):
                n = ceil(max(abs(xx[i]-xx[i+1]), abs(yy[i]-yy[i+1]))) + 1
                self.grid[np.linspace(yy[i], yy[i+1], n).astype(int),
                          np.linspace(xx[i], xx[i+1], n).astype(int)] = True

    def cost(self, rect):
        x = int((rect.left()-self.left)/self.step)
        y = int((rect.top()-self.top)/self.step)
        return self.grid[y:y+ceil(rect.height()/self.step), x:x+ceil(rect.width()/self.step)].sum()


def _event_name(event):
    """Include the track number when a lifecycle event records it in the detail."""
    parts = event.detail.split(" · ")
    if len(parts) > 1 and parts[1] in ("track_expired", "track_lost", "track_confirmed"):
        return " · ".join((event.label, parts[0]))
    return event.label


def _labels(plot, event):
    tile = plot.tile
    if tile.event_labels == "none" or (plot.event_keys is not None
            and event_key(event) not in plot.event_keys):
        return ()
    labels = plot.timeline._labels(event, plot.ink.es)
    if not labels and plot.event_keys is None:
        return ()
    stamp = format_time(round(event.time, 3), plot.ink.es)
    name = _event_name(event)
    if tile.event_labels == "detail":
        return (name,)
    if tile.event_labels == "both" or name != event.label:
        return (name+" · "+stamp,)
    return labels or (stamp,)


def _label_rails(plot, packed):
    """Keep x fixed. Split a row before a following mark can occlude its label."""
    box, fm = plot.inner, plot.ink.metrics
    for row in packed:
        current = []
        right = box.left()
        for event, x in row:
            size = plot.events[event.kind].size*.7+18
            labels = _labels(plot, event)
            width = (fm.horizontalAdvance(labels[0])+24) if labels else 0
            if x-size < right or (width and x+size+width > box.right() and x-size-width < right):
                if current:
                    yield current
                    current = []
            current.append((event, x))
            right = x+size+(width if x+size+width <= box.right() else 0)
        if current:
            yield current


def _timeline_text(p, box, rows, ink, styles, plot, occupied):
    fm = ink.metrics
    for row, y, pitch in rows:
        stop = box.left()
        for i, (event, x) in enumerate(row):
            style = styles[event.kind]
            labels, placed = _labels(plot, event), False
            if pitch >= fm.height()*.93:
                size = style.size*.7 + 18
                right = box.right()
                if i+1 < len(row):
                    neighbor, nxt = row[i+1]
                    right = nxt - styles[neighbor.kind].size*.7 - 18
                for text in labels:
                    width = fm.horizontalAdvance(text)+12
                    if right >= x+size+width:
                        left = x+size
                    elif x-size-width >= stop:
                        left = x-size-width
                    else:
                        continue
                    rect = QRectF(left, y-fm.height()/2, width, fm.height())
                    p.fillRect(rect, ink.paper)
                    ink.label(p, rect.center().x(), y, text, QColor(style.color))
                    if occupied is not None:
                        occupied.items.append(rect)
                    stop = rect.right()+12
                    placed = True
                    break
            if labels and not placed:
                conflict(ink.tr("Falta espacio para el rótulo", "No room for label")+" · "+
                     event.lane+" · "+event.label+" · "+format_time(round(event.time, 6), ink.es))
            stop = max(stop, x + style.size*.7 + 18)


def paint_timeline(p, plot, occupied):
    """Keep simultaneous events on distinct rails with unshifted time coordinates."""
    box, ink, styles = plot.inner, plot.ink, plot.events
    fm = ink.metrics
    timeline = plot.timeline
    # Keep publications on their own rail, including when there is no
    # single-report clock and an expiry occurs at a publication instant.
    lanes = list(timeline._pack(box, plot.tile.window, styles))
    if not timeline.clocks and "publication" in styles and len(styles) > 1:
        pubs = {"publication": styles["publication"]}
        others = {k: v for k, v in styles.items() if k != "publication"}
        bottom = dict(timeline._pack(box, plot.tile.window, pubs))
        lanes = [(name, rows+bottom[name]) for name, rows in timeline._pack(box, plot.tile.window, others)]
    if not lanes:
        return
    gap = fm.height()*.22
    marker = max((s.size*1.35+s.width for s in styles.values()), default=0.)
    pitch = max(marker, fm.height()*.76)
    auto_life = timeline.lifecycle and plot.event_keys is None
    expanded = lanes if auto_life else [(name, list(_label_rails(plot, rows))) for name, rows in lanes]
    required = max(pitch, fm.height())
    if sum(max(required*len(rows), len(plot.lane_names[name])*fm.height())+gap
           for name, rows in expanded) <= box.height():
        pitch, lanes = required, expanded
    heights = [max(pitch*len(rows), len(plot.lane_names[name])*fm.height())+gap for name, rows in lanes]
    total = sum(heights)
    if total > box.height():
        raise ValueError(ink.tr("Aumenta la altura de la cronología o acorta la ventana temporal.",
                                "Increase the timeline height or narrow the time window."))
    top = box.top()
    for (name, rows), h in zip(lanes, heights, strict=True):
        height = h+(box.height()-total)/len(lanes)
        lines = plot.lane_names[name]
        for j, text in enumerate(lines):
            y = top + height/2 + fm.height()*(j-(len(lines)-1)/2)
            ink.label(p, box.left()-fm.height()*.64, y, text, anchor=1.)
        step = (height-gap)/max(1, len(rows))
        mapped = [(row, top+gap/2+(i+.5)*step, step) for i, row in enumerate(rows)]
        if timeline.lifecycle:
            center = top + height/2
            segment = timeline.line(name, plot.tile.window, box)
            if segment:
                p.setPen(QPen(ink.rule, 7))
                p.drawLine(QPointF(segment[0], center), QPointF(segment[1], center))
            if name in timeline.groups:
                p.setPen(QPen(ink.rule, 8))
                p.drawLine(QPointF(plot.outer.left(), top), QPointF(box.right(), top))
            if auto_life:
                mapped = [([(e, x)], y, pitch) for e, x, y in timeline.positions(rows, center, pitch, styles)]
            p.setPen(QPen(ink.rule, 4))
            for row, y, _ in mapped:
                if y != center:
                    for _, x in row:
                        p.drawLine(QPointF(x, center), QPointF(x, y))
        else:
            p.setPen(QPen(ink.grid, 4))
            for _, y, _ in mapped:
                p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        # Join the acceptance only to its first proven publication on this track.
        clock = timeline.clocks.get(timeline.lanes[name][0].scope)
        if clock and clock.published is not None:
            link = {e.kind: QPointF(x, y) for row, y, _ in mapped for e, x in row
                    if e.kind == "incorporation" or
                    (e.kind == "publication" and e.public_tracks and e.time == clock.published)}
            if "incorporation" in link and "publication" in link:
                p.setPen(QPen(ink.rule, 7, Qt.PenStyle.DashLine))
                p.drawLine(link["incorporation"], link["publication"])
        for row, y, _ in mapped:
            for e, x in row:
                style = styles[e.kind]
                if timeline.clocks and e.kind == "publication" and not e.public_tracks:
                    style = replace(style, opacity=style.opacity*.34)
                ink.marker(p, x, y, style)
                if occupied is not None:
                    r = style.size*.8
                    occupied.items.append(QRectF(x-r, y-r, 2*r, 2*r))
        _timeline_text(p, box, mapped, ink, styles, plot, occupied)
        top += height
        p.setPen(QPen(ink.grid, 4))
        p.drawLine(QPointF(plot.outer.left(), top), QPointF(box.right(), top))


def _sample(plot, note):
    ink = plot.ink
    for sample, _ in plot.traces:
        s = sample.source
        if s.key != note.series or sample.band or s.interval:
            continue
        i = bisect_right(s.x, note.x)-1
        if i >= 0 and s.x[i] == note.x and s.y[i] is not None and isfinite(s.y[i]):
            return s.y[i]
    raise ValueError(ink.tr("El marcador requiere una muestra exacta y visible de la serie.",
                            "A marker requires an exact, visible sample of the series."))


def guides(p, plot):
    """Draw the physical references behind the curves. Return anchors for foreground notes."""
    ink, box, window = plot.ink, plot.inner, plot.tile.window
    notes = []
    for note in plot.tile.annotations:
        x = note.event.time if note.event else note.x
        if note.kind == "span":
            if note.end < window[0] or x > window[1]:
                warn(ink.tr("Intervalo fuera de la vista", "Interval outside view")+" · "+note.text)
                continue
        elif note.kind != "horizontal" and not window[0] <= x <= window[1]:
            warn(ink.tr("Anotación fuera de la vista", "Annotation outside view")+" · "+format_time(x, ink.es))
            continue
        value = _sample(plot, note) if note.kind == "sample" else note.y
        xx = box.left()+pixels(max(x, window[0]), window, box.width())
        yy = box.bottom()-pixels(value, plot.limits, box.height())
        color = QColor(note.color or ("#9fcee1" if ink.style.dark else "#425d78"))
        text = note.text
        if note.kind == "span":
            end = box.left()+pixels(min(note.end, window[1]), window, box.width())
            fill = QColor(color)
            fill.setAlphaF(ink.style.alpha)
            p.fillRect(QRectF(xx, box.top(), end-xx, box.height()), fill)
            xx, yy = (xx+end)*.5, box.top()
        elif note.kind in ("vertical", "event"):
            yy = box.top()
            p.setPen(QPen(color, 7, Qt.PenStyle.DashLine if note.event else Qt.PenStyle.DotLine))
            p.drawLine(QPointF(xx, box.top()), QPointF(xx, box.bottom()))
            if note.event and not text:
                text = _event_name(note.event) + " · " + format_time(round(note.event.time, 3), ink.es)
        elif not plot.limits[0] <= value <= plot.limits[1]:
            warn(ink.tr("Anotación fuera de la escala Y", "Annotation outside Y range")+" · "+note.text)
            continue
        elif note.kind == "horizontal":
            xx = box.right()
            p.setPen(QPen(color, 7, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(box.left(), yy), QPointF(xx, yy))
        notes.append((note, QPointF(xx, yy), text, color))
    return notes


def _place(plot, note, at, lines, occupied):
    box, ink = plot.inner, plot.ink
    fm = ink.metrics
    w = max(map(fm.horizontalAdvance, lines))+fm.height()*.36
    h = len(lines)*fm.height()
    anchor = at + QPointF(10*note.dx, 10*note.dy)
    rect = QRectF(0, 0, w, h)
    rect.moveCenter(anchor)
    if note.locked:
        if not box.contains(rect):
            raise ValueError(ink.tr("Desbloquea o mueve la etiqueta que sale de los ejes.",
                                    "Unlock or move the label that lies outside the axes."))
        if any(rect.intersects(r) for r in occupied.items) or occupied.cost(rect):
            conflict(ink.tr("Revisa el solapamiento de la anotación fijada",
                        "Check locked annotation overlap")+" · "+lines[0])
        return rect
    dx, dy = w*.5+fm.height()*.32, h*.5+fm.height()*.25
    targets = [QPointF()] if note.dx or note.dy or note.kind == "text" else []
    for i in range(ceil(box.height()/h)+1):
        for x, y in ((dx, -dy), (-dx, -dy), (dx, dy), (-dx, dy), (0., -dy), (0., dy)):
            targets.append(QPointF(x, y + (-1 if y < 0 else 1)*i*h))
    best, cost = None, float("inf")
    for pos in targets:
        rect.moveCenter(anchor+pos)
        rect.moveLeft(max(box.left(), min(rect.left(), box.right()-w)))
        rect.moveTop(max(box.top(), min(rect.top(), box.bottom()-h)))
        if not box.contains(rect) or any(rect.intersects(other) for other in occupied.items):
            continue
        penalty = occupied.cost(rect)
        if penalty < cost:
            best, cost = QRectF(rect), penalty
        if not penalty:
            break
    if best is None:
        raise ValueError(ink.tr("Falta espacio para una anotación. Amplía el panel o acorta el texto.",
                                "An annotation does not fit. Enlarge the panel or shorten the text."))
    if cost:
        conflict(ink.tr("Una anotación puede cubrir una curva", "An annotation may cover a curve")+" · "+lines[0])
    return best


def callouts(p, plot, notes, occupied):
    ink, box = plot.ink, plot.inner
    fm = ink.metrics
    for note, at, text, color in sorted(notes, key=lambda a: not a[0].locked):
        if note.kind == "sample":
            r = ink.style.marker_size*8
            p.setPen(QPen(color, 9))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(at, r, r)
            occupied.items.append(QRectF(at.x()-r, at.y()-r, 2*r, 2*r))
        lines = wrap(text, fm, box.width()*.88)
        if not lines and note.kind != "arrow":
            continue
        if lines:
            rect = _place(plot, note, at, lines, occupied)
        else:
            tail = at + QPointF(10*note.dx, 10*note.dy)
            if tail == at:
                dx = fm.height() if at.x() < box.center().x() else -fm.height()
                dy = fm.height() if at.y() < box.center().y() else -fm.height()
                tail = at + QPointF(dx, dy)
            if not box.contains(tail):
                raise ValueError(ink.tr("Ajusta el origen de la flecha dentro del panel.",
                                        "Place the arrow tail inside the panel."))
            rect = QRectF(tail, tail)
        occupied.items.append(rect)
        delta = rect.center()-at
        length = hypot(delta.x(), delta.y())
        if note.kind in ("sample", "arrow") and length > 0:
            p.setPen(QPen(color, 6))
            p.drawLine(at, rect.center())
            if note.kind == "arrow":
                d = delta*min(.85, fm.height()*.52/length)
                v = QPointF(-d.y()*.4, d.x()*.4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                p.drawPolygon(QPolygonF([at, at+d+v, at+d-v]))
        if not lines:
            continue
        p.fillRect(rect, ink.paper)
        for i, line in enumerate(lines):
            ink.label(p, rect.center().x(), rect.top()+(i+.5)*fm.height(), line, color)
