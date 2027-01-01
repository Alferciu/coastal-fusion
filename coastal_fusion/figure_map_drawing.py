"""Vector ENU drawing shared by the composer proof, PDF, SVG and PNG backends."""
from collections import defaultdict
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QPolygonF

from .figure_map import map_geometry
from .figure_preflight import conflict, warn
from .offline_atlas import clip_polyline


_STATES = {
    "candidate": ("Candidata", "Candidate"),
    "confirmed": ("Confirmada", "Confirmed"),
    "coasting": ("Predicción", "Coasting"),
    "lost": ("Perdida", "Lost"),
}
_LABELS = {
    "expired": ("Caducidad", "Expiry"),
    "track": ("Estimación", "Estimate"),
    "object": ("Referencia", "Reference"),
    "track_history": ("Rastro estimado", "Estimated trail"),
    "reference_history": ("Rastro de referencia", "Reference trail"),
    "nominal": ("Nominal", "Nominal"),
    "sensor": ("Sensor", "Sensor"),
    "coverage": ("Cobertura", "Coverage"),
    "radar": ("Radar", "Radar"),
    "ais": ("AIS", "AIS"),
    "eoir": ("EO/IR", "EO/IR"),
    "vectors": ("Velocidad", "Velocity"),
}
_COLORS = {
    "expired": ("#952c25", "#ff947d"),
    "track": ("#005985", "#65daca"), "object": ("#ab3159", "#ff9bbf"),
    "nominal": ("#705195", "#c5a6ff"), "sensor": ("#28595e", "#c2efee"),
    "coverage": ("#426b74", "#adcadb"), "radar": ("#9f5900", "#ffc457"),
    "ais": ("#1e7750", "#a9eb96"), "eoir": ("#7040b0", "#d4a9ff"),
}
_DASH = {"nominal": Qt.DashDotLine, "reference_history": Qt.DashLine,
         "coverage": Qt.DashLine, "eoir": Qt.DotLine, "port": Qt.DashLine}


def _font(style, factor=1., bold=False):
    f = QFont(style.font)
    f.setPixelSize(max(1, round(10*style.font_size*factor)))
    f.setHintingPreference(QFont.PreferNoHinting)
    f.setBold(bold)
    return f


class _Map:
    def __init__(self, painter, rect, spec, scene, style, language, targets=None):
        self.p = painter
        self.targets = targets
        self.style = style
        self.spec = spec
        self.scene = scene
        self.en = language.startswith("en")
        self.base = 10*style.font_size
        self.weight = 10*style.line_width
        self.r = 6.5*style.marker_size*spec.symbol_scale
        self.bg = QColor("#102333" if style.dark else "#f5f9fb")
        self.ink = QColor("#ebf5fa" if style.dark else "#203341")
        self.colors = {k: QColor(v[style.dark]) for k, v in _COLORS.items()}
        for key, color in zip(_COLORS, style.palette):
            if QColor(color).isValid():
                self.colors[key] = QColor(color)
        self.colors["track_history"] = QColor(self.colors["track"])
        self.colors["reference_history"] = QColor(self.colors["object"])
        self.colors["vectors"] = self.ink
        self.colors["pair"] = self.ink
        self.cx, self.cy = (spec.roi or scene.fit)[:2]
        self.rect, self.scale = map_geometry(spec.roi or scene.fit, rect, style)
        self.bounds = (self.rect.left(), self.rect.top(), self.rect.right(), self.rect.bottom())
        self.occupied = defaultdict(list)
        self.edges = defaultdict(set)
        self.footer = None
        self.rows = [row for row in scene.rows if row["drawn"] and "x" in row]
        self.aliases = dict(spec.aliases)
        self.pins = {key: (x, y) for key, x, y in spec.pins}

    def pos(self, x, y):
        return QPointF(self.rect.center().x() + (x-self.cx)*self.scale,
                       self.rect.center().y() - (y-self.cy)*self.scale)

    def at(self, row):
        return self.pos(row["x"], row["y"])

    def _cells(self, rect):
        size = self.base*2
        for i in range(math.floor(rect.left()/size), math.floor(rect.right()/size)+1):
            for j in range(math.floor(rect.top()/size), math.floor(rect.bottom()/size)+1):
                yield i, j

    def _reserve(self, rect):
        for cell in self._cells(rect):
            self.occupied[cell].append(rect)

    def pen(self, color, width, dash=Qt.SolidLine):
        return QPen(color, width, dash, Qt.RoundCap, Qt.RoundJoin)

    def line(self, points, color, width, dash=Qt.SolidLine):
        """SVG does not honour the painter clip. Clip segments before painting."""
        self.p.setPen(self.pen(color, width, dash))
        self.p.setBrush(Qt.NoBrush)
        for part in clip_polyline(points, self.bounds):
            self.p.drawPolyline(QPolygonF([QPointF(*p) for p in part]))

    def atlas(self):
        for kind, geometry in self.scene.atlas:
            if kind == "land":
                poly = QPainterPath()
                for ring in geometry:
                    poly.addPolygon(QPolygonF([self.pos(x, y) for x, y in ring]))
                    poly.closeSubpath()
                mask = QPainterPath()
                mask.addRect(self.rect)
                self.p.fillPath(mask.intersected(poly), QColor("#223d48" if self.style.dark else "#e1e6e2"))
            else:
                edge = QColor("#95b7b2" if self.style.dark else "#81948f")
                if kind == "structure":
                    edge = QColor("#aec0cb" if self.style.dark else "#526770")
                self.line([self.pos(x, y).toTuple() for x, y in geometry],
                          edge, self.weight*.5, _DASH.get(kind, Qt.SolidLine))

    def marker(self, point, kind, status=""):
        r = self.r
        p = self.p
        c = self.colors[kind]
        p.setPen(self.pen(c, self.weight*.97))
        p.setBrush(Qt.NoBrush)
        x, y = point.toTuple()
        if kind == "expired":
            p.setPen(self.pen(c, self.weight*1.6))
            p.drawLine(QPointF(x-r, y-r), QPointF(x+r, y+r))
            p.drawLine(QPointF(x-r, y+r), QPointF(x+r, y-r))
        elif kind == "object":
            r *= 1.36
            p.drawPolygon(QPolygonF([QPointF(x-r, y-r*.7), QPointF(x+r, y-r*.7), QPointF(x, y+r)]))
        elif kind == "track":
            if status not in ("candidate", "coasting"):
                p.setBrush(c)
            if status == "lost":
                p.drawLine(QPointF(x-r, y-r), QPointF(x+r, y+r))
                p.drawLine(QPointF(x-r, y+r), QPointF(x+r, y-r))
            else:
                p.drawEllipse(point, r*.92, r*.92)
                if status == "coasting":
                    p.setPen(Qt.NoPen)
                    p.setBrush(c)
                    p.drawEllipse(point, r*.34, r*.34)
        elif kind == "sensor":
            p.setBrush(c)
            p.drawPolygon(QPolygonF([QPointF(x-r, y+r), QPointF(x+r, y+r), QPointF(x, y-r)]))
        elif kind == "radar":
            p.drawLine(QPointF(x-r, y), QPointF(x+r, y))
            p.drawLine(QPointF(x, y-r), QPointF(x, y+r))
        elif kind == "ais":
            p.drawRect(QRectF(x-r*.85, y-r*.85, 1.7*r, 1.7*r))

    def _segments(self):
        grouped = defaultdict(list)
        for row in self.rows:
            if "segment" in row:
                grouped[row["kind"], row["entity"], row["segment"]].append(self.at(row).toTuple())
        for (kind, _, _), points in sorted(grouped.items()):
            color = QColor(self.colors[kind])
            color.setAlphaF(.91 if kind != "nominal" else .75)
            self.line(points, color, self.weight*.88*self.spec.trail_width, _DASH.get(kind, Qt.SolidLine))
            self._trace(points)
            if len(points) == 1:
                point = QPointF(*points[0])
                radius = self.r*.46
                if self.rect.adjusted(radius, radius, -radius, -radius).contains(point):
                    self.p.setPen(Qt.NoPen)
                    self.p.setBrush(color)
                    self.p.drawEllipse(point, radius, radius)

    def _trace(self, points):
        """Track occupied ink at a physical spacing independent of output DPI."""
        for part in clip_polyline(points, self.bounds):
            for a, b in zip(part, part[1:]):
                count = max(1, math.ceil(math.dist(a, b)/self.base*2))
                for j in range(count+1):
                    x, y = (u+(v-u)*j/count for u, v in zip(a, b))
                    self.edges[math.floor(x/(2*self.base)), math.floor(y/(2*self.base))].add((x, y))

    def _vector(self, row):
        start = self.at(row)
        end = self.pos(row["target_x"], row["target_y"])
        vector = end-start
        length = math.hypot(*vector.toTuple())
        if not length:
            return
        tip = vector * min(.4, self.r*1.6/length)
        side = QPointF(tip.y(), -tip.x())*.45
        self._trace((start.toTuple(), end.toTuple()))
        self.line([start.toTuple(), end.toTuple(), (end-tip+side).toTuple(), end.toTuple(),
                   (end-tip-side).toTuple()], self.colors[row["source_kind"]], self.weight*.78)

    def _coverage(self, row):
        center = self.at(row)
        length = row["range_m"]*self.scale
        angle, fov = row["heading_deg"], row["fov_deg"]
        ring = [(center.x()+math.sin(a)*length, center.y()-math.cos(a)*length)
                for a in (math.radians(angle-fov/2+fov*i/180) for i in range(181))]
        if fov < 360:
            ring = [center.toTuple(), *ring, center.toTuple()]
        self.line(ring, self.colors.get(row["sensor"], self.colors["coverage"]),
                  self.weight*.59, Qt.DashLine)

    def _observations(self):
        for row in self.rows:
            kind = row["kind"]
            if kind == "pair":
                a, b = self.at(row), self.pos(row["target_x"], row["target_y"])
                self.line([a.toTuple(), b.toTuple()], self.ink, self.weight*.85, Qt.DotLine)
                self._trace((a.toTuple(), b.toTuple()))
            elif kind == "coverage":
                self._coverage(row)
            elif kind == "eoir":
                angle = row["azimuth_rad"]
                source = self.at(row)
                length = (math.hypot(*(self.rect.center()-source).toTuple()) +
                          math.hypot(self.rect.width(), self.rect.height()))
                tip = source+QPointF(math.cos(angle), -math.sin(angle))*length
                self.line([source.toTuple(), tip.toTuple()], self.colors[kind], self.weight*.73, Qt.DotLine)
            elif kind == "vectors":
                self._vector(row)

    def _box(self, rect):
        self.p.fillRect(rect, self.bg)
        self._reserve(rect)

    def legend(self, lower):
        kinds = {row["kind"] for row in self.rows}
        font = _font(self.style, .86)
        self.p.setFont(font)
        fm = QFontMetricsF(font)
        symbol = self.r*2.72+self.weight
        height = max(fm.height(), symbol)
        pad, slot = self.base*.25, max(self.base*1.52, symbol*1.25)
        x, y = self.rect.left()+pad, self.rect.top()
        entries = []
        for kind, labels in _LABELS.items():
            if kind not in kinds:
                continue
            label = labels[self.en]
            text_w = fm.horizontalAdvance(label)+pad
            total = text_w + slot + pad
            if x+total > self.rect.right():
                y += height
                x = self.rect.left()+pad
            area = QRectF(x, y, total, height)
            if not self.rect.contains(area):
                raise ValueError("Amplía el mapa para la leyenda / Enlarge map to fit legend")
            entries.append((area, label, kind))
            x += total
        if not entries:
            return
        # If a vessel is close to the top, move the entire key below the scene
        # without rescaling or shifting the common ENU coordinate frame.
        def hits(dy):
            return sum(box.intersects(r) for area, _, _ in entries for box in (area.translated(0, dy),)
                       for cell in self._cells(box) for r in self.occupied.get(cell, ()))

        free = lower - entries[-1][0].bottom()
        if free < 0:
            raise ValueError("Amplía el mapa para la leyenda / Enlarge map to fit legend")
        dy = min((0., free), key=hits)
        if hits(dy):
            conflict("Map legend overlaps markers." if self.en else "La leyenda del mapa se superpone a símbolos.")
        for area, label, kind in entries:
            area.translate(0, dy)
            x = area.left()
            self._box(area)
            point = QPointF(x+slot*.46, area.center().y())
            if kind in ("track", "object", "radar", "ais", "sensor", "expired"):
                self.marker(point, kind)
            else:
                self.line([(x, point.y()), (x+slot*.91, point.y())], self.colors[kind],
                          self.weight, _DASH.get(kind, Qt.SolidLine))
            self.p.setPen(self.ink)
            self.p.drawText(area.adjusted(slot, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, label)

    def credits(self):
        self.p.setFont(_font(self.style, .71))
        self.p.setPen(self.ink)
        label = ("Derived from " if self.en else "Obra derivada de ") + self.scene.credits
        fm = QFontMetricsF(self.p.font())
        flags = Qt.AlignHCenter | Qt.AlignBottom | Qt.TextWordWrap
        box = fm.boundingRect(self.rect, flags, label)
        if box.width() > self.rect.width()+1 or box.height() > self.rect.height()/2:
            raise ValueError("Amplía el mapa para los créditos / Enlarge map to fit attribution")
        area = QRectF(self.rect.left(), self.rect.bottom()-box.height(), self.rect.width(), box.height())
        # Keep the attribution above edge markers, user pins and leader lines.
        self._reserve(area)
        self.footer = area, flags, label
        return area.top()

    def framing(self):
        lower = self.rect.bottom()
        if self.scene.credits:
            lower = self.credits()
        legend_bottom = lower
        self.p.setFont(_font(self.style, .83, True))
        fm = QFontMetricsF(self.p.font())
        if "north" in self.spec.layers:
            u = self.base
            box = QRectF(self.rect.right()-1.36*u, lower-2.85*u, 1.36*u, 2.85*u)
            legend_bottom = min(legend_bottom, box.top())
            self._box(box)
            start, end = box.center().x(), box.top()+u*.17
            self.p.setBrush(self.ink)
            self.p.setPen(Qt.NoPen)
            self.p.drawPolygon(QPolygonF([QPointF(start, end), QPointF(start-.41*u, end+1.35*u),
                                          QPointF(start, end+1.05*u), QPointF(start+.41*u, end+1.35*u)]))
            self.p.setPen(self.ink)
            self.p.drawText(box, Qt.AlignBottom | Qt.AlignHCenter, "N")
        if "scale" in self.spec.layers:
            target = self.rect.width()*.26/self.scale
            magnitude = 10**math.floor(math.log10(target))
            metres = max(d*magnitude for d in (1, 2, 5) if d*magnitude <= target)
            width = metres*self.scale
            text = f"{metres/1000:g} km" if metres >= 1000 else f"{metres:g} m"
            if not self.en:
                text = text.replace(".", ",")
            box = QRectF(self.rect.left(), lower-fm.height()*1.55,
                         max(fm.horizontalAdvance(text), width)+self.base*.48, fm.height()*1.55)
            legend_bottom = min(legend_bottom, box.top())
            self._box(box)
            x, y = box.center().x()-width/2, box.top()+.31*fm.height()
            self.p.setPen(self.pen(self.ink, self.weight))
            self.p.drawLine(QPointF(x, y), QPointF(x+width, y))
            for pos in (x, x+width):
                self.p.drawLine(QPointF(pos, y-fm.height()*.14), QPointF(pos, y+fm.height()*.14))
            self.p.drawText(box, Qt.AlignHCenter | Qt.AlignBottom, text)
        if "legend" in self.spec.layers:
            self.legend(legend_bottom)

    def _distance(self, row):
        middle = (self.at(row)+self.pos(row["target_x"], row["target_y"]))*.5
        if not self.rect.contains(middle):
            warn(("Distance outside map · " if self.en else "Distancia fuera del mapa · ")+row["entity"])
            return
        match = ("Con correspondencia", "Matched") if row["state"] == "matched" else (
            "Sin correspondencia", "Unmatched")
        amount = f'{row["distance_m"]:.2f}'
        if not self.en:
            amount = amount.replace(".", ",")
        return dict(row, name=f"{amount} m · {match[self.en]}"), middle

    def _label(self, row, point):
        kind = row["kind"]
        key = kind + "/" + row["entity"]
        label = row["name"] if kind == "pair" else self.aliases.get(key, row["name"])
        if kind == "track" and "states" in self.spec.layers:
            status = row["state"]
            state = _STATES[status][self.en] if status in _STATES else status
            label = label + " · " + state if "labels" in self.spec.layers else state
        font = _font(self.style, .92, kind == "track")
        fm = QFontMetricsF(font)
        pad = self.base*.15
        flags = Qt.AlignCenter | Qt.TextWordWrap
        measure = fm.boundingRect(QRectF(0, 0, self.rect.width()*(.91 if kind == "pair" else .55),
                                         self.rect.height()), flags, label)
        w, h = measure.width()+pad*2, measure.height()+pad
        if w > self.rect.width() or h > self.rect.height():
            if key in self.pins:
                raise ValueError("Acorta la etiqueta o amplía la celda / Shorten the label or enlarge the map")
            conflict(("Map label too long · " if self.en else "Etiqueta demasiado larga · ")+label)
            return
        if key in self.pins:
            x, y = self.pins[key]
            centre = self.rect.topLeft() + QPointF(x*self.rect.width(), y*self.rect.height())
            box = QRectF(centre.x()-w/2, centre.y()-h/2, w, h)
            if not self.rect.contains(box):
                raise ValueError("Etiqueta fijada fuera del mapa / Pinned label outside the frame")
            if self.footer and box.intersects(self.footer[0]):
                raise ValueError("Etiqueta sobre los créditos / Label overlaps attribution")
            if (self._crosses_label(box, point) or
                any(box.intersects(r) for cell in self._cells(box) for r in self.occupied.get(cell, ())) or
                any(box.contains(*v) for cell in self._cells(box) for v in self.edges.get(cell, ()))):
                conflict(("Pinned label overlaps another element · " if self.en else "Etiqueta fijada superpuesta · ")+label)
        else:
            box = self._placement(point, w, h, kind)
            if box is None:
                conflict(("Label omitted, enlarge the map · " if self.en else "Etiqueta omitida, amplía el mapa · ")+label)
                return
        target = self._nearest(box, point)
        color = self.colors[kind]
        if math.hypot(*(point-target).toTuple()) > self.r*(.1 if kind == "pair" else 2.4):
            segment = point-target
            end = point if kind == "pair" else point-segment*(self.r*1.5/math.hypot(*segment.toTuple()))
            leader = [target.toTuple(), end.toTuple()]
            self.line(leader, color, self.weight*.65)
            self._trace(leader)
        self._box(box)
        self.p.setFont(font)
        self.p.setPen(color)
        self.p.drawText(box, flags, label)
        if self.targets is not None and kind in ("track", "object", "sensor"):
            self.targets.append(((kind, row["entity"]), point, box))

    @staticmethod
    def _nearest(box, point):
        return QPointF(min(box.right(), max(point.x(), box.left())),
                       min(box.bottom(), max(point.y(), box.top())))

    def _crosses_label(self, box, point):
        target = self._nearest(box, point)
        region = QRectF(point, target).normalized()
        segment = (point.toTuple(), target.toTuple())
        return any(not r.contains(point) and clip_polyline(segment, r.getCoords())
                   for cell in self._cells(region) for r in self.occupied.get(cell, ()))

    def _placement(self, point, w, h, kind):
        gap = self.r*2.3
        xs = (1, -1) if point.x() < self.rect.center().x() else (-1, 1)
        ys = (-1, 1) if kind == "object" else (1, -1)
        best = None
        for i in range(math.ceil(max(self.rect.width(), self.rect.height())/h)+1):
            distance = i*h
            for dx, dy in ([(x, y) for y in ys for x in xs] + [(0, y) for y in ys] + [(x, 0) for x in xs]):
                x = point.x()+dx*(w*.5+gap+distance)-w*.5
                y = point.y()+dy*(h*.5+gap+distance)-h*.5
                box = QRectF(min(max(x, self.rect.left()), self.rect.right()-w),
                             min(max(y, self.rect.top()), self.rect.bottom()-h), w, h)
                cells = tuple(self._cells(box))
                if any(box.intersects(r) for cell in cells for r in self.occupied.get(cell, ())):
                    continue
                if self._crosses_label(box, point):
                    if best is None:
                        best = box
                    continue
                crossing = any(box.contains(*v) for cell in cells for v in self.edges.get(cell, ()))
                if not crossing:
                    return box
                if best is None:
                    best = box
        if best is not None:
            warn("Check map leaders and paths." if self.en else "Revisa las líneas auxiliares y los rastros.")
        return best

    def draw(self):
        if self.rect.width() < 5*self.base or self.rect.height() < 4*self.base:
            raise ValueError("Amplía el mapa / Enlarge the map")
        self.p.fillRect(self.rect, self.bg)
        self.atlas()
        self._observations()
        self._segments()
        labels, markers = [], []
        margin = self.r * 1.65 + self.weight
        interior = self.rect.adjusted(margin, margin, -margin, -margin)
        for row in self.rows:
            kind = row["kind"]
            if kind not in ("track", "object", "radar", "ais", "sensor", "expired"):
                continue
            point = self.at(row)
            if not interior.contains(point):
                if self.rect.contains(point):
                    warn(("Marker at map edge · " if self.en else "Símbolo en el borde del mapa · ")+row["entity"])
                elif kind + "/" + row["entity"] in self.pins:
                    conflict(("Pinned label outside map · " if self.en else "Etiqueta fijada fuera del mapa · ")+row["entity"])
                continue
            markers.append((row, point))
            if kind in ("track", "object", "sensor", "expired") and (
                    "labels" in self.spec.layers or kind == "track" and "states" in self.spec.layers):
                labels.append((row, point))
            self._reserve(QRectF(point.x()-margin, point.y()-margin, 2*margin, 2*margin))
        self.framing()
        for row in self.rows:
            if row["kind"] == "pair":
                item = self._distance(row)
                if item:
                    labels.append(item)
        if labels:
            labels.sort(key=lambda pair: (pair[0]["kind"]+"/"+pair[0]["entity"] not in self.pins,
                                          pair[0]["kind"] != "pair",
                                          pair[0]["kind"] == "track", pair[1].y()))
            for row, point in labels:
                self._label(row, point)
        priority = ("radar", "ais", "sensor", "track", "object", "expired")
        for row, point in sorted(markers, key=lambda pair: priority.index(pair[0]["kind"])):
            self.marker(point, row["kind"], row.get("state", ""))
            if self.targets is not None and row["kind"] in ("track", "object", "sensor"):
                self.targets.append(((row["kind"], row["entity"]), point, None))
        if self.footer:
            area, flags, label = self.footer
            self.p.fillRect(area, self.bg)
            self.p.setFont(_font(self.style, .71))
            self.p.setPen(self.ink)
            self.p.drawText(self.rect, flags, label)


def draw(painter, rect, spec, scene, style, language, targets=None):
    _Map(painter, rect, spec, scene, style, language, targets).draw()
