"""Cursor summary of applied studies. No re-query, interpolation or new reduction."""
from bisect import bisect_left, bisect_right
from itertools import chain

from PySide6 import QtCore, QtWidgets as W

from .study_controls import ATTRIBUTES, METRICS
from .study_events import report_statuses
from .study_format import clock_time, format_time, format_value
from .study_names import scope_labels
from .study_panels import Caption, tool


def sample_at(series, time):
    if time is None:
        return None
    if series.interval and series.x and series.x[0] <= time <= series.x[-1]:
        return 0
    i = bisect_right(series.x, time) - 1
    return i if i >= 0 and series.x[i] == time else None


def measurement(series, i, style, lang, *, raw=False, include_support=True):
    bounds = series.kind in ("band", "ci")
    values = (series.low[i], series.high[i]) if bounds else (series.y[i],)
    if raw:
        unit = {"fraction": ("fracción", "fraction")[lang == "en"], "count": ""}.get(series.unit, series.unit)
        digits = ("—" if v is None else str(v) if lang == "en" else str(v).replace(".", ",") for v in values)
        text = (" – ".join(digits) + " " + unit).strip()
    else:
        text = " – ".join(format_value(x, series.unit, lang, style.decimals, age_unit=style.age_unit,
                                      show_unit=j == len(values)-1) for j, x in enumerate(values))
    if i < len(series.details):
        detail = series.details[i]
        if series.entity and detail.startswith("n="):
            detail = ("Population · " if lang == "en" else "Población · ") + detail
        if raw or (include_support and series.kind != "individual" and detail.startswith("n=")):
            text = (text + "   " + detail).strip()
    return text


def _counts(p, t, *, compact=False):
    terms = (("Selección", "Selection", p.selected if p.explicit else None), ("Presentes", "Present", p.present),
             ("Elegibles", "Eligible", p.eligible), ("Aportan", "Contributing", p.contributors),
             ("Sin atributo", "No attribute", p.missing), ("Ausentes", "Absent", p.absent),
             ("Excluidos", "Excluded", p.excluded), ("Sin pareja", "Unmatched", p.unmatched))
    separator = " · " if compact else "    ·    "
    return separator.join(f"{t(es, en)} {format_value(n, 'count', t('es', 'en'))}"
                          for i, (es, en, n) in enumerate(terms)
                          if n is not None and (not compact or i < 4 or n))


def _members(data, p, t, *, full=False):
    groups = ((p.absent_ids, "ausente", "absent"), (p.excluded_ids, "excluido", "excluded"),
              (p.missing_ids, "sin atributo", "no attribute"), (p.unmatched_ids, "sin pareja", "unmatched"))
    if full:
        groups += ((p.contributor_ids, "aporta", "contributes"),)
    for ids, es, en in groups:
        for key in ids:
            label = data.member_label(p.scope, p.kind, key)
            if full and label != key:
                label += f" [{key}]"
            yield f"{label} {t(es, en)}"


def _support(p, t):
    if p.contributors is None or p.selected is None or p.kind == "original":
        return _counts(p, t)
    n, total = p.contributors, p.selected
    if p.kind == "track":
        unit = t("traza" if total == 1 else "trazas", "track" if total == 1 else "tracks")
    else:
        unit = t("objeto" if total == 1 else "objetos", "object" if total == 1 else "objects")
    total_text = format_value(total, "count", t("es", "en"))
    n_text = format_value(n, "count", t("es", "en"))
    if not p.explicit and n == total and total:
        return f"{total_text} {unit} " + (t("aporta valor", "contributes") if total == 1
                                          else t("aportan valor", "contribute"))
    if p.explicit:
        qualifier = "seleccionad" + ("a" if p.kind == "track" else "o") + ("" if total == 1 else "s")
        noun = t(unit + " " + qualifier, "selected " + unit)
    else:
        noun = t(unit + " en la publicación", unit + " in publication")
    verb = t("aporta valor", "contributes") if n == 1 else t("aportan valor", "contribute")
    return f"{n_text} {t('de', 'of')} {total_text} {noun} {verb}"


def _at_event(data, time):
    events = data.events
    i = bisect_left(events, time, key=lambda e: e.time)
    while i < len(events) and events[i].time == time:
        yield events[i]
        i += 1


def detailed_readings(panel, time):
    """Expand on demand, including every group and untouched source value."""
    t, language = panel.owner.t, panel.owner.lang
    data = panel.data
    if time is None:
        yield t("Fija el cursor para ver lecturas exactas.", "Set the cursor for exact readings.")
        return
    shown = round(time, 6) if data.events else time
    yield t("Cursor", "Cursor") + "   " + format_time(shown, language)
    if data.report_id:
        yield t("Informe", "Report") + "  " + data.report_id
    for lane, status in report_statuses(data, time, language):
        yield lane + "    " + status
    for e in _at_event(data, time):
        fields = (e.lane, e.label, e.detail if e.detail != repr(e.scope) else "", e.report_id)
        yield " · ".join(dict.fromkeys(filter(None, fields)))
    populations = data.populations_at(time)
    labels = scope_labels((p.scope for p in populations), language, metadata=panel.owner.editor.metadata)
    for p in populations:
        attr = t(*ATTRIBUTES[p.attribute]) if p.attribute in ATTRIBUTES else p.attribute
        yield " · ".join(filter(None, (labels[p.scope], attr, p.reason)))
        yield _counts(p, t)
        yield " · ".join(_members(data, p, t, full=True))
    for s in data.series:
        i = sample_at(s, time)
        value = t("Sin muestra", "No sample") if i is None else measurement(s, i, panel.spec.style, language, raw=True)
        yield f"{s.label}    {value}"


def identifiers(data, time):
    """Keep long internal keys copyable outside the primary readings."""
    for s in data.series:
        yield f"{s.label}\n{s.key}"
    if data.report_id:
        yield data.report_id
    if time is not None:
        for event in _at_event(data, time):
            yield "\n".join(filter(None, (event.label, event.report_id, repr(event.scope), event.detail)))


def _leaders(panel):
    """Use applied analytical results even when visibility is filtered."""
    seen = set()
    fallback = () if panel.primary or panel.spec.highlighted else panel.data.series
    for series in chain((panel.by_key[k] for k in sorted(panel.spec.highlighted) if k in panel.by_key),
                        panel.primary, fallback):
        if series.key not in seen:
            seen.add(series.key)
            yield series


def _title(panel, s):
    q, t = panel.spec.query, panel.owner.t
    if q.scopes and len(q.scopes) == 1 and not s.interval:
        if q.metric == "gospa" and s.kind == "individual":
            return "GOSPA"
        if q.metric == "aoi" and len(q.attributes) == 1 and not s.entity and s.kind == "mean":
            return t("AoI media", "Mean AoI")
        if len(panel.data.series) == 1 and s.kind == "individual" and not s.entity and not s.parameters:
            return t(*METRICS[q.metric])
    if s.kind == "mean" and q.metric == "gospa" and not s.interval and s.label == t("Media", "Mean"):
        return t("GOSPA medio", "Mean GOSPA")
    if s.kind in ("ci", "band") and s.label.count(" · ") == 1 and not s.interval:
        return s.label.partition(" · ")[0]
    return s.label


def _linked(panel):
    """Only add an unambiguous reading for the identical run.

    Other scopes, subset/attribution, weighting and per-member selections
    retain their own readouts. Never combine or pool panels here.
    """
    q = panel.spec.query
    if not panel.spec.linked or not q.scopes or len(q.scopes) != 1:
        return None
    want_age = q.metric == "gospa"
    if want_age and (len(panel.data.series) != 1 or panel.data.series[0].kind != "individual"):
        return None
    match = None
    for peer in panel.owner.peers(panel):
        other = peer.spec.query
        if other.scopes != q.scopes or peer is panel:
            continue
        if want_age:
            if (other.metric != "aoi" or other.weighting != "instant" or other.by_entity
                    or len(other.attributes) != 1 or other.evolution):
                continue
            series = next((s for s in peer.primary if s.kind == "mean" and not s.interval), None)
            if series is None:
                continue
        else:
            if other.metric != "gospa" or len(peer.data.series) != 1 or peer.data.series[0].kind != "individual":
                continue
            series = peer.data.series[0]
        if match:
            return None
        match = peer, series
    return match


class Summary(W.QFrame):
    """Progressive disclosure with width-bounded previews and complete details."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("summary")
        self.setStyleSheet("""
            QFrame#summary {background:#162e40; border-top:2px solid #489eaa}
            QLabel#instant {font-size:15px; font-weight:600; color:#87eadb}
            QLabel#metric {font-size:16px; font-weight:600; color:#f3f9ff}
            QLabel#support {font-size:14px; font-weight:600; color:#ffda8b}
        """)
        t = owner.t
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 6, 6)
        layout.setSpacing(3)
        row = W.QHBoxLayout()
        layout.addLayout(row)
        self.instant = Caption("instant")
        self.readings = Caption("metric")
        row.addWidget(self.instant, 2)
        row.addWidget(self.readings, 5)
        self.menu_button = tool(row, "⋯", t("Configurar resumen", "Configure summary"))
        menu = W.QMenu(self.menu_button)
        self.options = []
        for label in (t("Lectura vinculada compatible", "Compatible linked reading"),
                      t("Población e informes", "Population and reports"),
                      t("Desglose de población", "Population breakdown"),
                      t("Identificadores de incidencias", "Exception IDs")):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(self.refresh)
            self.options.append(action)
        self.menu_button.setMenu(menu)
        self.menu_button.setPopupMode(W.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.fold = tool(row, "−", t("Plegar o abrir resumen", "Collapse or expand summary"), checked=False)
        self.fold.toggled.connect(self.refresh)
        self.support = Caption("support")
        self.counts = Caption()
        layout.addWidget(self.support)
        layout.addWidget(self.counts)
        self.time = None
        self.hide()

    def _preview(self, parts, label):
        # Format just enough entries for the viewport. The full collection is
        # available from Details and never restricted by the display width.
        texts, width = [], 0
        for part in parts:
            if part:
                texts.append(part)
                width += label.fontMetrics().horizontalAdvance(part)
                if width > max(1, self.width()):
                    break
        return "   ·   ".join(texts)

    def cursor(self, time):
        self.time = time
        self.refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != self.width() and hasattr(self, "time"):
            self.refresh()

    def refresh(self):
        owner, time = self.owner, self.time
        panel = owner.current
        self.setVisible(panel is not None)
        if not panel:
            return
        lang, t = owner.lang, owner.t
        linked, population, breakdown, ids = (a.isChecked() for a in self.options)
        folded = self.fold.isChecked()
        self.fold.setText("+" if folded else "−")
        data = panel.data
        pops = data.populations_at(time)
        publication = any(p.present is not None for p in pops)
        values, support, counts = "", "", ""
        if time is None:
            values = t("Escribe un instante en Cursor o señala la gráfica.",
                       "Enter a cursor time or point to the plot.")
        elif data.events or data.report_id:
            events = tuple(_at_event(data, time))
            publication |= any(e.kind == "publication" for e in events)
            statuses = report_statuses(data, time, lang)
            if statuses:
                code = data.report_id
                values = t("Informe", "Report") + "  " + ("…" + code[-10:] if len(code) > 16 else code)
                if population:
                    support = self._preview((lane + "  " + status for lane, status in statuses), self.support)
            else:
                values = self._preview((e.lane + " · " + e.label for e in events), self.readings)
        elif data.series:
            peer_result = _linked(panel) if linked else None
            context = panel
            if peer_result and peer_result[0].spec.query.metric == "aoi":
                if sample_at(peer_result[1], time) is not None and sample_at(data.series[0], time) is not None:
                    context = peer_result[0]
                    pops = context.data.populations_at(time)

            def readings():
                nonlocal publication
                pairs = [(panel, _leaders(panel))]
                if peer_result:
                    pairs.append((peer_result[0], (peer_result[1],)))
                for peer, series in pairs:
                    sampled = False
                    supports = set()
                    for s in series:
                        i = sample_at(s, time)
                        if i is None:
                            continue
                        sampled = True
                        if not s.interval and not peer.spec.query.evolution and s.y and s.y[i] is not None:
                            publication = True
                        name = _title(peer, s)
                        if peer is not panel and peer.spec.query.metric == "gospa":
                            name = ("GOSPA" if self.width() < 620 and panel.spec.query.metric == "aoi"
                                    else t("GOSPA original", "Original GOSPA"))
                        support = (s.scope, s.entity, s.attribute, s.parameters, s.interval,
                                   s.details[i] if i < len(s.details) else "")
                        show_n = support not in supports
                        if s.kind != "individual":
                            supports.add(support)
                        yield name + "  " + measurement(s, i, peer.spec.style, lang, include_support=show_n)
                    if peer is panel and not sampled:
                        # A peer must not stand in for the missing active sample.
                        return
            values = self._preview(readings(), self.readings)
            if pops and population:
                if len(pops) == 1:
                    p = pops[0]
                    support = _support(p, t)
                    if context is not panel:
                        attribute = t(*ATTRIBUTES[p.attribute]) if p.attribute in ATTRIBUTES else p.attribute
                        support = " · ".join(filter(None, ("AoI", attribute, support)))
                    if panel.interval_summary and publication:
                        support = t("En este instante · ", "At this time · ") + support
                    if ids:
                        detail = self._preview(_members(context.data, p, t), self.support)
                        if detail:
                            support += "     ·     " + detail
                    if breakdown and p.contributors is not None and p.kind != "original":
                        counts = _counts(p, t)
                    if p.reason == "missing_publication":
                        support = t("Sin publicación", "No publication") + (" · " + support if support else "")
                else:
                    support = t(f"{len(pops)} poblaciones por ejecución y atributo · Ver Detalles",
                                f"{len(pops)} populations by run and attribute · See Details")
        prefix = t("PUBLICACIÓN", "PUBLICATION") if publication else t("CURSOR", "CURSOR")
        heading = prefix
        if time is not None:
            shown = round(time, 6) if panel.data.events else time
            stamp = format_time(shown, lang)
            heading += "   " + stamp + "  (" + clock_time(shown, lang) + ")"
            prefix = heading
            width = (self.width()-100)*2/7
            if self.instant.fontMetrics().horizontalAdvance(prefix) > width:
                prefix = stamp
        self.instant.display(prefix)
        self.instant.setToolTip(heading)
        self.instant.setMaximumWidth(self.instant.fontMetrics().horizontalAdvance(prefix)+14)
        self.readings.display(values or t("Sin muestra en este instante", "No sample at this time"))
        for label, text in ((self.support, support), (self.counts, counts)):
            compact = text
            if text and label is self.counts and label.fontMetrics().horizontalAdvance(text) > self.width()-18:
                compact = _counts(pops[0], t, compact=True)
            label.display(compact or text)
            label.setToolTip(text)
            label.setVisible(bool(text) and not folded)
