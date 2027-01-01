"""Display-only adapters for the embedded recording view."""
from bisect import bisect_left, bisect_right
from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets as W
from PySide6.QtCore import QPointF, QRectF, Qt

from .study_chart import StudyChart
from .study_controls import ATTRIBUTES, METRICS
from .study_drawing import MARKERS, PALETTE, band_brush, curve_pen, curve_style, draw_marker
from .study_format import clock_time, format_time, format_value
from .study_lists import StudyLegend
from .study_models import CurveStyle
from .study_panels import Graph

REFERENCE_METRICS = {"gospa", "components", "localisation", "missed", "false",
                     "subset", "sensitivity", "attribution", "attribution_missed",
                     "attribution_localisation", "coverage", "residual", "false_count",
                     "identity_changes", "omitted_count"}


def title(query, t):
    metric = query.metric
    if metric == "sensitivity":
        return t("GOSPA según la distancia de corte", "GOSPA by cutoff distance")
    if metric == "events" and query.event_kinds and not query.report:
        from .rc_study_editor import LIFE, PROCESS, FAMILIES
        if set(query.event_kinds).issubset(LIFE):
            return t(*FAMILIES["lifecycle"])
        if set(query.event_kinds).issubset(PROCESS):
            return t(*FAMILIES["events"])
    if metric == "events" and query.report:
        return t("Recorrido del informe", "Report timeline")
    if metric in {"aoi", "contributors", "availability"}:
        suffix = t(*ATTRIBUTES[query.attributes[0]]) if len(query.attributes) == 1 else ""
        if metric == "aoi":
            mean = query.mode == "aggregate" and query.statistics == ("mean",)
            if query.attributes == ("position",):
                return (t("Edad media de la posición conjunta", "Mean joint position age") if mean
                        else t("Edad de la posición conjunta", "Joint position age"))
            name = t("Edad media", "Mean age") if mean else t("Edad", "Age")
        elif metric == "contributors":
            name = t("Contribuyentes", "Contributors")
        else:
            name = t("Disponibilidad", "Availability")
        return " · ".join(filter(None, (name, suffix)))
    return t(*METRICS[metric])


def stamp(x, mode, language):
    return clock_time(x, language) if mode == "clock" else format_time(x, language)


class VisibleSeries(StudyLegend):
    """Visibility and emphasis only. Do not expose implementation keys in tooltips."""
    editable = False

    def _update_counts(self):
        super()._update_counts()
        self.reference.setText(self._text("Resaltar corte original", "Highlight original cutoff"))

    def _tooltip(self, item):
        return "\n".join(dict.fromkeys(filter(None, (item.label, item.caption, self._detail(item)))))


class EmbeddedChart(StudyChart):
    embedded = True
    outages = ()
    reference_end = None
    mark_reference = False
    useful_span = None
    selected = QtCore.Signal(float)

    def set_data(self, data):
        super().set_data(data)
        self._bounds = {}
        for key, sample in self._samples.items():
            valid = sample.valid
            if valid.any():
                self._bounds[key] = (float(sample.x[valid.argmax()]), float(sample.x[-1-valid[::-1].argmax()]))
        for event in data.events:
            left, right = self._bounds.get(event.kind, (event.time, event.time))
            self._bounds[event.kind] = min(left, event.time), max(right, event.time)
        if self._timeline.spans:
            self._bounds["lifetimes"] = self._home

    def support(self):
        intervals = [span for key, span in self._bounds.items() if key not in self._hidden]
        if intervals:
            return min(a for a, _ in intervals), max(b for _, b in intervals)
        return None

    def reset_view(self):
        self._navigate(*(self.useful_span or self.support() or self._home))

    def mouseReleaseEvent(self, event):
        click = (self._drag and event.button() == Qt.LeftButton
                 and (self._drag[0]-event.position()).manhattanLength() <= 3)
        super().mouseReleaseEvent(event)
        if click and self._cursor is not None and self.plot_rect().contains(event.position()):
            self.selected.emit(self._cursor)

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        if event.button() == Qt.LeftButton:
            self._inspect(event.position())
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag and not event.buttons() & Qt.LeftButton:
            self._drag = None
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def _inspect(self, pos):
        old = self._hover, self._cursor, self._hover_event
        super()._inspect(pos)
        if self._cursor == old[1] and (self._hover != old[0] or self._hover_event is not old[2]):
            self.cursorMoved.emit(self._cursor)

    def _hit(self, pos, rect):
        t, key = super()._hit(pos, rect)
        if self._timeline.lanes:
            return t, key
        value = self._time(pos.x(), rect)
        if t == value:
            return (t, key)
        # A dense grid must not attract the pointer throughout the entire
        # interval. Keep a narrow, stable region centred on each publication.
        candidates = [self._samples[key]] if key else self._visible_rows
        for sample in candidates:
            x = sample.source.x
            i = bisect_left(x, t)
            if i == len(x) or x[i] != t:
                continue
            j = i-1 if value < t else bisect_right(x, t)
            if j < 0 or j >= len(x):
                return t, key
            ratio = .46 if self._cursor == t else .38
            if abs(value-t) <= abs(x[j]-t)*ratio:
                return t, key
        return value, key

    def _curve(self, sample, hover=False):
        style = super()._curve(sample, hover)
        if getattr(sample, "step_period", None):
            return replace(style, line="solid", marker="none")
        return style

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._cursor is None or self._timeline.lanes or not self._has_values:
            return
        for sample in self._readout_rows:
            s = sample.source
            if self._hover and self._hover != s.key:
                continue
            i = bisect_right(s.x, self._cursor)-1
            if i < 0 or s.x[i] != self._cursor or not sample.valid[i]:
                continue
            rect = self.plot_rect()
            point = QPointF(self._x(self._cursor, rect), self._y(sample.values[0][i], rect))
            if rect.contains(point):
                with QtGui.QPainter(self) as painter:
                    painter.setRenderHint(QtGui.QPainter.Antialiasing)
                    painter.setPen(QtGui.QPen(QtGui.QColor("#dfedf6"), 1.4))
                    painter.setBrush(QtGui.QColor(self._curve(sample).color))
                    painter.drawEllipse(point, 3.8, 3.8)
                return

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.ToolTip:
            return True  # The fixed inspector replaces the floating values.
        return super().event(event)

    def focusInEvent(self, event):
        if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
            self.activated.emit()
        super().focusInEvent(event)

    def _render(self, painter, rect):
        super()._render(painter, rect)
        if self.outages:
            painter.save()
            painter.setClipRect(rect)
            for start, stop in self.outages:
                if start < self._span[1] and stop > self._span[0]:
                    left = self._x(max(start, self._span[0]), rect)
                    right = self._x(min(stop, self._span[1]), rect)
                    painter.fillRect(QRectF(left, rect.top(), right-left, rect.height()),
                                     QtGui.QColor(239, 191, 110, 31))
            painter.restore()
        end = self.reference_end
        if end is None or end >= self._span[1]:
            return
        painter.save()
        painter.setClipRect(rect)
        x = self._x(max(end, self._span[0]), rect)
        if self.mark_reference:
            post = QRectF(x, rect.top(), rect.right()-x, rect.height())
            painter.fillRect(post, QtGui.QColor(62, 92, 116, 35))
            painter.setPen(QtGui.QColor("#afc9db"))
            text = self._tr("Fin de la referencia", "End of reference") + " · " + stamp(
                end, self._style.time_format, self._es)
            extra = self._tr("GOSPA sin evaluar", "GOSPA not evaluated")
            fm = painter.fontMetrics()
            if fm.horizontalAdvance(text) + 18 <= post.width() and fm.height()*3 < post.height():
                painter.drawText(post.adjusted(9, 6, -5, -4), Qt.AlignmentFlag.AlignLeft, text)
                painter.drawText(post.adjusted(9, 10+fm.height(), -5, -4), Qt.AlignmentFlag.AlignLeft, extra)
        if end >= self._span[0]:
            painter.setPen(QtGui.QPen(QtGui.QColor("#7895ac"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        painter.restore()


class RecordingGraph(Graph):
    chart_type = EmbeddedChart

    def __init__(self, owner, spec):
        super().__init__(owner, spec)
        self.ordinal.hide()
        self.subtitle.hide()
        self.link.hide()
        self.header.installEventFilter(self)
        self.header.layout().setContentsMargins(10, 2, 4, 2)
        # Size the header with its final buttons before the splitter shows it.
        self._header_icons()
        self.keys = Legend(owner, inline=True)
        self.layout().insertWidget(1, self.keys)
        self.keys.hide()
        self.extra.menu().addAction("", self.link.click).setCheckable(True)
        link = self.extra.menu().actions()[-1]
        link.setChecked(self.spec.linked)
        self.link.toggled.connect(link.setChecked)
        self.link_action = link
        self.extra.menu().addAction("", lambda: owner.whole(self))
        self.retranslate()
        self.chart.toggleHighlight.disconnect()
        self.chart.selected.connect(owner.select_time)
        self.extra.menu().aboutToShow.connect(self.update_buttons)
        self.auxiliary = None

    def retranslate(self):
        t = self.owner.t
        self.chart.set_language(self.owner.lang)
        labels = (("Configurar", "Configure"), ("Añadir a figura…", "Add to figure…"),
                  ("Duplicar", "Duplicate"), ("Subir", "Move up"), ("Bajar", "Move down"),
                  ("Ajustar vista", "Fit view"), ("Información de la gráfica", "Chart information"),
                  ("Eliminar panel", "Remove panel"), ("Vincular tiempo", "Link time"),
                  ("Ver toda la grabación", "Show whole recording"))
        for action, text in zip(self.extra.menu().actions(), labels, strict=True):
            action.setText(t(*text))
        for button, label in ((self.stop, t("Cancelar consulta", "Cancel query")),
                              (self.extra, t("Opciones del panel", "Panel options")),
                              (self.fold_btn, t("Plegar o desplegar", "Collapse or expand")),
                              (self.max_btn, t("Maximizar o restaurar", "Maximise or restore"))):
            button.setToolTip(label)
            button.setAccessibleName(label)

    def _header_icons(self):
        from .rc_common import control_icon

        for button, icon in ((self.fold_btn, "expand" if self.folded else "fold"),
                             (self.max_btn, "restore" if self.owner.maximum is self else "maximize"),
                             (self.extra, "more")):
            button.setText("")
            button.setIcon(control_icon(icon))

    def update_buttons(self):
        owner = self.owner
        index = owner.panels.index(self)
        self.max_btn.setEnabled(len(owner.panels) > 1)
        self._header_icons()
        actions = self.extra.menu().actions()
        actions[1].setEnabled(bool(self.entries and not self.busy))
        actions[3].setEnabled(index > 0 and not owner.maximum)
        actions[4].setEnabled(index+1 < len(owner.panels) and not owner.maximum)
        actions[-1].setEnabled(owner.last is not None)

    def fold(self):
        super().fold()
        self.owner._legend()

    def update_caption(self):
        value = self.spec.title or title(self.spec.query, self.owner.t)
        self.caption.display(value)
        self.caption.setToolTip("\n".join(filter(None, (value, self.data.description, self.data.note))))
        # A query in flight belongs to the sidebar. Inserting a status row or
        # stop button here would move the previous plot and its linked axes.
        self.message.display("" if self.entries else self.status or self.data.note)
        self.message.setVisible(bool(self.message.value) and not self.folded)

    def install(self, spec, data):
        q = spec.query
        scopes = q.scopes or self.owner.scopes
        self.chart.outages = self.owner.interruptions(scopes) if getattr(self, "shade", False) else ()
        ends = {self.owner.ends.get(scope) for scope in scopes}
        self.chart.reference_end = next(iter(ends)) if len(ends) == 1 else None
        self.chart.mark_reference = q.metric in {"gospa", "components", "sensitivity", "subset",
                                                "localisation", "missed", "false"}
        # Save presentation overrides with the tile. The scientific series are immutable.
        overrides = {}
        markers = getattr(self, "markers", False)
        contrasts, occurrences = {}, {}
        palette = tuple(c for c in PALETTE if c != "#ffd15c")
        for i, series in enumerate(data.series):
            if q.metric in {"sensitivity", "subset"}:
                # The original has its own swatch. Every other curve uses a
                # successive colour before reusing one with a new line type.
                original = series.reference or q.metric == "subset" and series.parameters is None
                index = contrasts.setdefault(series.parameters, len(contrasts))
                colour = "#ffd15c" if original else palette[index % len(palette)]
                lines = ("solid", "dash", "dashdot", "dot")
                rank = occurrences.get(index, 0)
                occurrences[index] = rank + 1
                group = rank + index // len(palette)
                line = lines[(group + int(original)) % len(lines)]
                symbol = MARKERS[group % len(MARKERS)] if markers or group >= len(lines) else "none"
                overrides[series.key] = CurveStyle(colour, 2.5 if original else 1.8, line, symbol)
            elif series.connect and series.kind in ("individual", "mean"):
                single = len(data.series) == 1 or series.kind == "mean" and len(scopes) == len(q.attributes) == 1
                if single and not series.entity:
                    overrides[series.key] = CurveStyle("#47dfc7", 2.2, "solid", "circle" if markers else "none")
                elif len(data.series) <= 10 or markers:
                    # Reserve teal for the aggregate. Use each individual's
                    # stable shape and colour even after filtering by identity.
                    base = curve_style(series, i, len(data.series))
                    colour = "#70bbff" if base.color == "#55debc" else ""
                    overrides[series.key] = CurveStyle(color=colour, marker="auto" if markers else "none",
                                                       opacity=-1.)
        spec = replace(spec, overrides=tuple(overrides.items()))
        super().install(spec, data)
        for sample in self.chart._samples.values():
            if sample.source.unit == "count":
                sample.step_period = sample.source.step_period

    def reading(self, time):
        """Use only the original publication grid, including repeated timestamps."""
        chart, q, t = self.chart, self.spec.query, self.owner.t
        if self.data.events:
            values = chart._event_readings(time, False)
            return next(values, t("Sin evento", "No event"))
        current = chart._hover or chart._legend_hover
        chart._measure()
        samples = chart._readout_rows
        preferred = dict.fromkeys((current, *sorted(chart._highlights)))
        if any(preferred):
            priority = [chart._samples[k] for k in preferred if k in chart._samples and k not in chart._hidden]
            if priority:
                samples = priority
        elif len(samples) > 1 and samples[0].source.kind == "mean" and len(q.attributes) == 1:
            samples = [s for s in samples if s.source.kind == "mean"]
        result, published, missing = [], False, None
        for sample in samples:
            s = sample.source
            i = bisect_right(s.x, time)-1
            if i < 0 or s.x[i] != time and not (s.interval and time <= s.x[-1]):
                continue
            published = True
            if not sample.valid[i]:
                missing = s.scope
                continue
            name = s.label
            if len(self.entries) == 1 or s.kind == "mean" and len(samples) == 1:
                name = {"gospa": "GOSPA", "aoi": t("AoI media", "Mean AoI") if s.kind == "mean"
                        else s.label, "contributors": t("Contribuyentes", "Contributors")}.get(q.metric, name)
            value = " – ".join(format_value(values[i], s.unit, self.owner.lang, show_unit=k == len(sample.values)-1)
                               for k, values in enumerate(sample.values))
            result.append(f"{name}  {value}")
            if s.key == current and s.entity:
                other = 0
                for candidate in chart._visible_rows:
                    peer = candidate.source
                    if peer is s or peer.entity is None or peer.attribute != s.attribute:
                        continue
                    j = bisect_right(peer.x, time)-1
                    if j >= 0 and peer.x[j] == time and peer.y[j] == s.y[i]:
                        other += 1
                if other:
                    result.append(t(f"Coincide con {other} más", f"Matches {other} others"))
            # A single readout is stable even when thousands of items are
            # active. The Series list exposes each original value at this time.
            if q.metric != "subset" or current or len(q.scopes or ()) > 1:
                break
        populations = self.data.populations_at(time)
        if result:
            if len(populations) == 1:
                p = populations[0]
                if p.contributors is not None and p.eligible is not None:
                    if q.metric == "contributors":
                        return t(f"Contribuyentes  {p.contributors} de {p.eligible}",
                                 f"Contributors  {p.contributors} of {p.eligible}")
                    if q.metric in {"aoi", "availability"}:
                        result.append(t(f"{p.contributors} de {p.eligible} aportan valor",
                                        f"{p.contributors} of {p.eligible} contribute"))
            return "   ·   ".join(result)
        if published and q.metric in REFERENCE_METRICS:
            if chart.reference_end is not None and time > chart.reference_end:
                return t("Sin referencia simulada", "No simulated reference")
            if time in self.owner.references.get(missing, ()):
                return t("Sin evaluación disponible", "No evaluation available")
            return t("Sin referencia en este instante", "No reference at this time")
        if q.metric == "aoi" and q.population == "track" and not q.states and populations and all(
                p.eligible == 0 for p in populations):
            return t("Sin trazas confirmadas", "No confirmed tracks")
        if published:
            return t("Sin valor disponible", "No value available")
        return t("Sin muestra en este instante", "No sample at this time")


class Legend(W.QWidget):
    """Compact keys when they fit. The searchable Series panel handles overflow."""
    def __init__(self, owner, inline=False):
        super().__init__()
        self.owner = owner
        self.inline = inline
        self.content_width = 0
        if inline:
            self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.items = []
        self.setMouseTracking(True)

    def reset(self, panels):
        items, seen, left = [], set(), 8
        for panel in panels:
            if not panel.spec.style.legend or panel.folded or panel.isHidden():
                continue
            if len(panel.entries) < 2 and panel.spec.query.metric not in {"events", "aoi", "sensitivity", "subset"}:
                continue
            if (len(panel.entries) == 1 and not panel.entries[0].entity and not panel.data.events
                    and panel.spec.query.metric not in {"sensitivity", "subset"}):
                continue
            styles = dict(panel.spec.overrides)
            for i, series in enumerate(panel.entries):
                if series.key in panel.spec.hidden | panel.suppressed():
                    continue
                highlighted = series.key in panel.spec.highlighted
                style = curve_style(series, i, len(panel.entries), styles.get(series.key), highlighted)
                label = ("★ " if highlighted else "") + series.label
                identity = label, style, series.kind
                if identity in seen:
                    continue
                seen.add(identity)
                right = left + self.fontMetrics().horizontalAdvance(label) + 48
                items.append((left, right, panel, series, label, style))
                left = right
        self.items = items
        self.content_width = left
        self.setFixedHeight(self.fontMetrics().height() + 10)
        if not self.inline:
            self.setFixedWidth(left)
        self.update()

    def signature(self):
        return tuple((p.spec.query.metric, s.key, s.kind, s.unit, label, style)
                     for _, _, p, s, label, style in self.items)

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            if self.inline and self.width() < self.content_width:
                painter.setPen(QtGui.QColor("#b4cadb"))
                painter.drawText(self.rect().adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter,
                                 self.owner.t("Ver leyenda en Series", "View legend in Series"))
                return
            y = self.height()/2
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            for x, right, panel, series, text, style in self.items:
                if x > event.rect().right():
                    break
                if right < event.rect().left():
                    continue
                painter.setPen(curve_pen(style))
                if series.kind in ("band", "ci"):
                    painter.setBrush(band_brush(style, series.kind))
                    painter.drawRect(QRectF(x, y-5, 23, 10))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    painter.drawLine(QPointF(x, y), QPointF(x+23, y))
                    draw_marker(painter, QPointF(x+11.5, y), style)
                painter.setPen(QtGui.QColor("#deebf5"))
                painter.drawText(QRectF(x+30, 0, right-x-30, self.height()),
                                 Qt.AlignmentFlag.AlignVCenter, text)

    def mousePressEvent(self, event):
        if self.inline and self.width() < self.content_width and self.items:
            self.owner.activate(self.items[0][2])
            self.owner.series_btn.setChecked(True)
            self.owner.show_series(True)
            return
        for x, right, panel, series, *_ in self.items:
            if x <= event.position().x() <= right:
                self.owner.activate(panel)
                self.owner.visual(panel.spec.hidden.symmetric_difference((series.key,)), panel.spec.highlighted)
                return
