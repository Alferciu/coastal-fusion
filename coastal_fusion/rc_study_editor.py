"""Inline, capability-aware editor for one recording query and its unapplied draft."""
from dataclasses import replace
from decimal import Decimal
import math

from PySide6 import QtCore as C, QtWidgets as W
from .analysis_contracts import Capability
from .rc_common import Fold, Checks
from .rc_menu import group_combo
from .study_controls import (AGES, ATTRIBUTES, DIMENSIONS, EVENTS, METRICS, OBJECTS,
                             POPULATIONS, STATES, combo, choose)
from .study_format import format_time, clock_time
from .study_events import LIFE
from .study_models import StudySpec
from .study_names import scope_labels

FAMILIES = {
    "gospa": ("Evolución temporal de GOSPA", "GOSPA over time"),
    "components": ("Componentes de GOSPA", "GOSPA components"),
    "omitted_count": METRICS["omitted_count"],
    "false_count": METRICS["false_count"],
    "sensitivity": METRICS["sensitivity"],
    "aoi": ("Evolución temporal de AoI", "AoI over time"),
    "availability": METRICS["availability"],
    "contributors": METRICS["contributors"],
    "attribution": ("Contribución al error", "Contribution to error"),
    "subset": METRICS["subset"],
    "residual": ("Coste residual de falsas trazas", "Residual false track cost"),
    "identity_changes": METRICS["identity_changes"],
    "events": ("Procesamiento de informes", "Report processing"),
    "lifecycle": ("Ciclo de vida de las trazas", "Track life cycle"),
}
DEFAULT_LIFE = tuple(k for k in LIFE if k != "transition")
PROCESS = ("observation", "reception", "incorporation", "rejection", "duplicate", "publication")
DEFAULT_PROCESS = tuple(k for k in PROCESS if k not in {"rejection", "duplicate"})
COMPONENTS = {"attribution": ("Coste total", "Total cost"),
              "attribution_localisation": ("Localización", "Localisation"),
              "attribution_missed": ("Omisión", "Omission")}
PARTS = {"localisation": ("Localización", "Localisation"), "missed": ("Omisiones", "Omissions"),
         "false": ("Falsas trazas", "False tracks")}


def parse_time(text):
    """Parse logical seconds and exact clock text, without a display round trip."""
    if not text.strip():
        return None
    parts = text.strip().replace(",", ".").split(":")
    if len(parts) > 3 or any(not item.isdigit() for item in parts[:-1]):
        raise ValueError
    try:
        seconds = Decimal(parts[-1])
    except ArithmeticError as exc:
        raise ValueError from exc
    if not seconds.is_finite() or seconds < 0 or len(parts) > 1 and seconds >= 60:
        raise ValueError
    if len(parts) == 3 and int(parts[1]) >= 60:
        raise ValueError
    total = sum(int(k)*60**i for i, k in enumerate(reversed(parts[:-1]), 1))
    value = float(total + seconds)
    if not math.isfinite(value):
        raise ValueError
    return value


def family(query):
    if query.metric in PARTS:
        return "components"
    if query.metric in COMPONENTS:
        return "attribution"
    if query.metric == "events" and query.event_kinds and set(query.event_kinds).issubset(LIFE):
        return "lifecycle"
    return query.metric


def options(caps):
    states = {Capability.TRACK_STATES, Capability.REFERENCE_STATES} <= caps
    pairs = states or Capability.ASSIGNMENTS in caps
    ages = Capability.TRACK_AGES in caps or Capability.AOI_MEANS in caps
    reports = bool(caps & {Capability.REPORTS, Capability.EVENTS, Capability.PUBLICATIONS})
    choices = {"gospa": Capability.GOSPA in caps, "components": Capability.GOSPA in caps,
               "omitted_count": pairs, "false_count": pairs, "residual": pairs,
               "aoi": ages, "contributors": ages, "availability": ages,
               "events": reports, "lifecycle": bool(caps & {Capability.EVENTS, Capability.TRACK_STATES}),
               "attribution": pairs, "identity_changes": pairs, "subset": states, "sensitivity": states}
    return {key: on and Capability.PUBLICATIONS in caps for key, on in choices.items()}


def _combo(group, choices, value):
    box = combo()
    for key, label in choices:
        box.addItem(label, key)
    choose(box, value)
    group.form.addWidget(box)
    return box


def _check(group, label, on):
    box = W.QCheckBox(label)
    box.setChecked(on)
    group.form.addWidget(box)
    return box


def _label(group, text):
    label = W.QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color:#a7c3d6")
    group.form.addWidget(label)
    return label


class Editor(W.QScrollArea):
    def __init__(self, owner, panel, adding=False, previous=None):
        super().__init__()
        self.owner, self.panel, self.adding = owner, panel, adding
        self.t, self.lang = t, lang = owner.t, owner.lang
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        self.setFrameShape(W.QFrame.NoFrame)
        self.content = W.QWidget()
        self.content.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Preferred)
        self.setWidget(self.content)
        outer = W.QVBoxLayout(self.content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._building = True
        self.dirty = adding
        self.error = ""
        self._catalogue_key = None
        self.catalogue = None
        self.requested = {}
        self.revision = 0
        self.clock = owner.time_format
        q, spec = panel.spec.query, panel.spec
        self.base = q
        self.chart = Fold(t("Gráfica", "Chart"))
        outer.addWidget(self.chart)
        choices = [(k, label) for k, label in owner.options() if not owner.unavailable(k)]
        if q.metric == "coverage":
            choices.append(("coverage", t(*METRICS["coverage"])))
        self.family = _combo(self.chart, choices, family(q))
        group_combo(self.family, [key for key, _ in choices])
        self.metric_box = _combo(self.chart, (), None)
        self._quantities(q.metric)
        self.attr_label = _label(self.chart, t("Atributo", "Attribute"))
        self.attr = _combo(self.chart, [(k, t(*name)) for k, name in ATTRIBUTES.items()]
                           + [("all", t("Varios atributos", "Multiple attributes"))],
                           q.attributes[0] if len(q.attributes) == 1 else "all")
        populations = [(k, t(*name)) for k, name in POPULATIONS.items() if (
            k == "track" and Capability.TRACK_AGES in owner.caps or
            k == "object" and Capability.TRACK_AGES in owner.caps and options(owner.caps)["attribution"] or
            k == "original" and Capability.AOI_MEANS in owner.caps)]
        self.population = _combo(self.chart, populations, q.population)
        self.hint = _label(self.chart, "")
        self.selection = Fold(t("Selección de datos", "Data selection"))
        outer.addWidget(self.selection)
        labels = scope_labels(owner.scopes, lang, compact=True, metadata=owner.jobs.session.metadata)
        self.scopes = Checks(t("Políticas temporales", "Timing policies"),
                             labels.items(), q.scopes or owner.scopes)
        self.selection.form.addWidget(self.scopes)
        self.parts = Checks(t("Componentes", "Components"), [(k, t(*label)) for k, label in PARTS.items()],
                            [k for k in PARTS if not any(s.style_key.split("|")[-1] == k
                             and s.key in spec.hidden for s in panel.data.series)])
        self.selection.form.addWidget(self.parts)
        self.attributes = Checks(t("Atributos", "Attributes"), [(k, t(*label)) for k, label in ATTRIBUTES.items()],
                                 q.attributes)
        self.selection.form.addWidget(self.attributes)
        self.report = _combo(self.selection, (), None)
        self.report.setEditable(True)
        self.report.setInsertPolicy(W.QComboBox.NoInsert)
        self.report.lineEdit().setPlaceholderText(t("Todos los informes", "All reports"))
        self.report.setEditText(q.report)
        self.report.completer().setFilterMode(C.Qt.MatchContains)
        self.report.completer().setCaseSensitivity(C.Qt.CaseInsensitive)
        life = self.family.currentData() == "lifecycle"
        self.event_kinds = Checks(t(*FAMILIES["events"]), expanded=not life)
        self.lifecycle = Checks(t(*FAMILIES["lifecycle"]), expanded=life)
        self.selection.form.addWidget(self.event_kinds)
        self.selection.form.addWidget(self.lifecycle)
        self.groups = {}
        for key in ("tracks", "objects", "sensors"):
            group = Checks(t(*DIMENSIONS[key]), expanded=key != "sensors" and q.metric != "events")
            self.selection.form.addWidget(group)
            self.groups[key] = group
            self.requested[key] = getattr(q, key)
        self.subset = q.metric == "subset"
        self.pending_exclusion = self.subset and q.exclude
        self.states = Checks(t("Estados", "States"), [(k, t(*label)) for k, label in STATES.items()],
                             q.states or ("confirmed", "coasting", "lost"), bool(q.states))
        self.selection.form.addWidget(self.states)
        self.interval = Fold(t("Intervalo temporal", "Time interval"), q.start is not None or q.end is not None)
        outer.addWidget(self.interval)
        self.bounds = W.QHBoxLayout()
        self.interval.form.addLayout(self.bounds)
        self.start, self.end = W.QLineEdit(), W.QLineEdit()
        for field, value, label in ((self.start, q.start, t("Inicio", "Start")),
                                    (self.end, q.end, t("Fin", "End"))):
            field.setMinimumWidth(30)
            field.setText(self._time(value))
            field.setPlaceholderText(label)
            field.setAccessibleName(label)
            self.bounds.addWidget(field)
        self.all_time = W.QPushButton(t("Todo el intervalo", "Full interval"))
        self.all_time.clicked.connect(self.start.clear)
        self.all_time.clicked.connect(self.end.clear)
        self.interval.form.addWidget(self.all_time)
        self.view = Fold(t("Representación", "Display"))
        outer.addWidget(self.view)
        self.individual = _check(self.view, t("Series individuales", "Individual series"), q.mode != "aggregate")
        self.evolution = _check(self.view, t("Reconstruir entre publicaciones",
                                             "Reconstruct between publications"), q.evolution)
        self.evolution.setToolTip(t(
            "Los puntos conservan las edades publicadas. Las líneas usan las incorporaciones registradas "
            "y el instante de observación. No añaden muestras a las estadísticas. Si faltan el periodo, "
            "las incorporaciones o publicaciones intermedias, solo se muestran los datos publicados.",
            "Points retain the published ages. Lines use recorded incorporations and observation times. "
            "They add no samples to the statistics. If the period, incorporations or intermediate "
            "publications are missing, only published data are shown."))
        self.evolution_note = _label(self.view, "")
        self.mean = _check(self.view, t("Media de seleccionadas", "Mean of selected"), q.mode != "individual")
        self.count = _check(self.view, t("Mostrar contribuyentes", "Show contributors"), bool(panel.auxiliary))
        self.compare = _check(self.view, t("GOSPA del conjunto completo", "Full set GOSPA"),
                              q.metric != "subset" or q.compare_full)
        self.reduced = _check(self.view, t("GOSPA de la selección", "Selection GOSPA"),
                              not (q.metric == "subset" and any(s.parameters and s.key in spec.hidden
                                                               for s in panel.data.series)))
        self.cutoffs = Checks(t("Distancias de corte", "Cutoff distances"))
        self._original_cut = None
        self.view.form.addWidget(self.cutoffs)
        self.appearance = Fold(t("Apariencia", "Appearance"), False)
        outer.addWidget(self.appearance)
        self.title = W.QLineEdit(spec.title)
        self.title.setPlaceholderText(t("Título automático", "Automatic title"))
        self.appearance.form.addWidget(self.title)
        self.grid = _check(self.appearance, t("Cuadrícula", "Grid"), spec.style.grid)
        self.legend = _check(self.appearance, t("Leyenda", "Legend"), spec.style.legend)
        self.markers = _check(self.appearance, t("Marcas de publicación", "Publication markers"),
                              getattr(panel, "markers", False))
        self.shade = _check(self.appearance, t("Sombrear interrupciones previstas", "Shade scheduled outages"),
                            getattr(panel, "shade", False))
        self.shade.setToolTip(t("Franjas de interrupción programada de una o varias fuentes.",
                                "Scheduled outages of one or more sources."))
        outer.addStretch(1)
        if previous is not None:
            self._restore(previous)
        self.family.currentIndexChanged.connect(self._family_changed)
        for widget in (self.metric_box, self.attr, self.population):
            widget.currentIndexChanged.connect(self.changed)
        for widget in self.findChildren(Checks):
            widget.changed.connect(self.changed)
        for widget in (self.individual, self.evolution, self.mean, self.count, self.compare, self.reduced,
                       self.grid, self.legend, self.markers, self.shade):
            widget.toggled.connect(self.changed)
        for widget in (self.start, self.end, self.title):
            widget.textChanged.connect(self.changed)
        self.report.editTextChanged.connect(self.changed)
        self._building = False
        self.refresh()

    def _restore(self, previous):
        """A language change is not an implicit Apply, even for an invalid draft."""
        self.dirty = previous.dirty
        self.revision = previous.revision
        self.base = previous.base
        for name in ("family", "attr", "population"):
            choose(getattr(self, name), getattr(previous, name).currentData())
        self._quantities(previous.metric_box.currentData())
        for name in ("states", "scopes", "parts", "attributes"):
            getattr(self, name).set_selected(getattr(previous, name).selected())
        for name in ("mean", "individual", "evolution", "markers", "grid", "legend", "compare",
                     "count", "reduced", "shade"):
            getattr(self, name).setChecked(getattr(previous, name).isChecked())
        for name in ("start", "end", "title"):
            old = getattr(previous, name)
            getattr(self, name).setText(old.text())
            getattr(self, name).setModified(old.isModified())
        self.report.setEditText(previous.report.currentText())
        for key, group in previous.groups.items():
            if group.model.rows:
                self.requested[key] = (None if group.model.checked == set(group.model.rows)
                                       else frozenset(group.selected()))
            else:
                self.requested[key] = previous.requested[key]
        self.subset = previous.subset
        self.pending_exclusion = previous.pending_exclusion
        for group, old in ((self.event_kinds, previous.event_kinds), (self.lifecycle, previous.lifecycle)):
            group.set_items([(k, self.t(*EVENTS[k])) for k in old.model.rows], old.selected())
        if previous.cutoffs.model.rows:
            self._cuts(previous._original_cut, previous.cutoffs.model.rows, previous.cutoffs.selected())
        for old, new in zip(previous.findChildren(Fold), self.findChildren(Fold), strict=True):
            new.setExpanded(old.isExpanded())
            if isinstance(new, Checks):
                new.search.setText(old.search.text())
                new.only.setChecked(old.only.isChecked())

    def _quantities(self, metric):
        with C.QSignalBlocker(self.metric_box):
            self.metric_box.clear()
            selected = self.family.currentData()
            if selected == "components":
                for key in ("components", *PARTS):
                    self.metric_box.addItem(self.t(*METRICS[key]), key)
            elif selected == "attribution":
                all_costs = options(self.owner.caps)["subset"]
                for key, label in COMPONENTS.items():
                    if all_costs or key == "attribution_missed":
                        self.metric_box.addItem(self.t(*label), key)
            elif selected:
                self.metric_box.addItem(self.family.currentText(), "events" if selected == "lifecycle" else selected)
            choose(self.metric_box, metric)
        self.metric_box.setVisible(self.metric_box.count() > 1)
        self.metric_box.setToolTip(self.t(
            "Elige la vista conjunta o un único coste para la gráfica y la exportación. "
            "Los costes se expresan en metros elevados al orden p de GOSPA. Los recuentos se eligen por separado.",
            "Select the combined view or a single cost to plot and export. "
            "Costs are measured in metres raised to the GOSPA order p. Select counts separately.")
            if selected == "components" else "")

    def _family_changed(self):
        key = self.family.currentData()
        self._quantities(key)
        if key in ("aoi", "attribution"):
            self.mean.setChecked(True)
            self.individual.setChecked(False)
        if key in ("events", "lifecycle"):
            self._event_groups(set(self.event_kinds.model.rows) | set(self.lifecycle.model.rows), reset=True)
        self.changed()

    def _event_groups(self, kinds, reset=False):
        life = self.family.currentData() == "lifecycle"
        if reset or not (self.event_kinds.model.rows or self.lifecycle.model.rows):
            chosen = (() if reset else self.base.event_kinds) or (DEFAULT_LIFE if life else DEFAULT_PROCESS)
        else:
            chosen = self.event_kinds.selected() + self.lifecycle.selected()
        for group, entries in ((self.event_kinds, PROCESS), (self.lifecycle, LIFE)):
            group.set_items([(k, self.t(*EVENTS[k])) for k in entries if k in kinds], chosen)
            if reset:
                group.setExpanded((group is self.lifecycle) == life)

    def _cuts(self, original, values, selected):
        self._original_cut = original
        def name(c):
            tag = self.t(" (corte original)", " (original cutoff)") if c == original else ""
            return format_time(c, self.lang, suffix=False) + " m" + tag
        self.cutoffs.set_items([(c, name(c)) for c in sorted(set(values))], selected)

    def _time(self, value):
        if value is None:
            return ""
        return clock_time(value, self.lang) if self.clock == "clock" else format_time(value, self.lang, suffix=False)

    def set_time_format(self, mode):
        self.clock = mode
        for field in (self.start, self.end):
            try:
                with C.QSignalBlocker(field):
                    field.setText(self._time(parse_time(field.text())))
            except (ValueError, ArithmeticError):
                pass

    def changed(self, *_):
        if self._building:
            return
        self.dirty = True
        self.revision += 1
        self.refresh()

    def _catalogue(self, scopes, events):
        key = scopes, events
        if key == self._catalogue_key:
            return
        self._catalogue_key = key
        self.catalogue = None
        self.error = ""
        for name, group in self.groups.items():
            current = set(group.model.rows)
            if current:
                self.requested[name] = None if group.model.checked == current else frozenset(group.selected())
                group.set_items((), ())
        if not scopes:
            self.owner.jobs.cancel(self)
            return
        language = self.lang
        session = self.owner.jobs.session

        def read(control):
            result = session.query(control, StudySpec(scopes=scopes), language, catalogue=True)
            if not events:
                return result, (), ()
            # Discover actual event kinds and public report IDs, once per selected scope.
            data = session.query(control, StudySpec("events", scopes, mode="individual"), language)
            kinds = {e.kind for e in data.events}
            reports = tuple(dict.fromkeys(e.report_id for e in data.events if e.report_id))
            return result, kinds, reports

        def done(data, error):
            if key != self._catalogue_key:
                return
            if error:
                self.error = str(error)
            else:
                self.catalogue, kinds, reports = data
                for name, group in self.groups.items():
                    items = []
                    labels = scope_labels(scopes, language, compact=True, metadata=session.metadata)
                    for row in self.catalogue[name]:
                        choice = row.localized(language)
                        label = row.label if len(scopes) == 1 else f"{row.label} · {labels[row.key.scope]}"
                        items.append((row.key, label, choice.identifier))
                    selected = self.requested[name]
                    if name == "objects" and self.pending_exclusion:
                        # Old recipes store unchecked references. Convert once, by scoped key.
                        selected = frozenset(x[0] for x in items).difference(selected or ())
                        self.requested[name] = selected
                        self.pending_exclusion = False
                    group.set_items(items, (x[0] for x in items) if selected is None else selected)
                if events:
                    self._event_groups(kinds)
                    saved = self.report.currentText()
                    with C.QSignalBlocker(self.report):
                        self.report.setModel(C.QStringListModel(["", *reports], self.report))
                        self.report.setEditText(saved)
                    self.report.setVisible(bool(reports))
            self.refresh()
        self.owner.jobs.submit(self, done, read)

    def _history_options(self, scopes):
        t = self.t
        tracks = self.groups["tracks"].model.checked
        states = set(self.states.selected())
        single = len(tracks) == len(scopes) and {entity.scope for entity in tracks} == scopes
        reason = ""
        if not self.individual.isChecked():
            reason = t("Activa Series individuales para reconstruir.", "Enable Individual series to reconstruct.")
        elif any(len(info.scopes) != 1 or Capability.REPORTS not in info.capabilities
                 for info in self.owner.infos if scopes.intersection(info.scopes)):
            reason = t("Cada fuente necesita informes y una sola ejecución identificable.",
                       "Each source needs reports and one identifiable run.")
        elif states != set(STATES) - {"candidate"} and not (single and states == set(STATES)):
            reason = t("Usa los estados predeterminados o una traza por ejecución con todos sus estados.",
                       "Use the default states or one track per run with all its states.")
        self.can_reconstruct = not reason
        self.evolution.setEnabled(self.can_reconstruct)
        if self.can_reconstruct and self.evolution.isChecked():
            if not self.dirty and self.panel.spec.query.evolution:
                reason = self.panel.data.note
            if not single and tracks:
                mean = t("Con varias trazas en una ejecución, se reconstruye la media de las "
                         "contribuyentes por atributo.",
                         "With multiple tracks in one run, the line reconstructs the mean of contributing "
                         "tracks per attribute.")
                reason = "\n".join(filter(None, (reason, mean)))
        self.evolution_note.setText(reason)
        self.evolution_note.setVisible(bool(reason))

    def refresh(self):
        t = self.t
        metric = self.metric_box.currentData()
        scopes = frozenset(self.scopes.selected())
        age = metric in AGES
        events = metric == "events"
        population = self.population.currentData()
        track = age and population == "track"
        self.attr_label.setVisible(age)
        self.attr.setVisible(age)
        self.population.setVisible(age and self.population.count() > 1)
        self.scopes.setVisible(len(self.owner.scopes) > 1)
        self.attributes.setVisible(age and self.attr.currentData() == "all")
        self.parts.setVisible(metric == "components")
        self.states.setVisible(track)
        processing = events and self.family.currentData() != "lifecycle"
        self.event_kinds.setVisible(processing and bool(self.event_kinds.model.rows))
        self.lifecycle.setVisible(events and bool(self.lifecycle.model.rows))
        self.report.setVisible(processing and self.report.count() > 1)
        if self.subset != (metric == "subset"):
            self.subset = metric == "subset"
            self.pending_exclusion = False
            group = self.groups["objects"]
            self.requested["objects"] = None
            with C.QSignalBlocker(group):
                group.set_selected(group.model.rows)
        title = (t("Objetos incluidos en el cálculo", "Objects included in calculation")
                 if self.subset else t(*DIMENSIONS["objects"]))
        heading = self.groups["objects"].header
        heading.setText(title)
        heading.setToolTip(title)
        self.groups["objects"].view.setAccessibleName(title)
        wanted = {"tracks": track or events, "objects": metric in OBJECTS or age and population == "object",
                  "sensors": processing and Capability.REPORTS in self.owner.caps}
        self.dimensions = [k for k, active in wanted.items() if active]
        if self.dimensions:
            self._catalogue(scopes, events)
        for k, group in self.groups.items():
            group.setVisible(wanted[k] and bool(group.model.rows))
        self.selection.setVisible(any(not g.isHidden() for g in (*self.groups.values(), self.parts, self.attributes,
                                   self.scopes, self.report, self.event_kinds, self.lifecycle, self.states)))
        self.member = metric == "aoi" and population != "original" or metric.startswith("attribution")
        self.individual.setVisible(self.member)
        history = metric == "aoi" and track
        self.evolution.setVisible(history)
        if history:
            self._history_options(scopes)
        else:
            self.can_reconstruct = False
            self.evolution_note.hide()
        self.mean.setVisible(self.member)
        self.count.setVisible(metric == "aoi")
        self.reduced.setVisible(metric == "subset")
        self.compare.setVisible(metric == "subset" and Capability.GOSPA in self.owner.caps)
        self.view.setVisible(self.member or metric in ("sensitivity", "aoi", "subset"))
        self.cutoffs.setVisible(metric == "sensitivity")

        self.markers.setVisible(not events)
        self.shade.setVisible(not events and bool(self.owner.interruptions(scopes)))
        hint = ""
        if age and population != "original":
            hint = (t("Sigue un identificador de traza.", "Follows one track identifier.") if track else
                    t("Sigue la traza asociada a cada objeto en cada publicación.",
                      "Follows the track matched to each object at each publication."))
        elif metric == "subset":
            hint = t("Selecciona los objetos de referencia que quieras incluir en la evaluación.",
                     "Select the reference objects to include in the evaluation.")
        elif metric.startswith("attribution"):
            hint = t("Mantiene las parejas originales y separa las falsas trazas.",
                     "Retains the original matches and keeps false tracks separate.")
        elif metric == "sensitivity":
            params = {self.owner.parameters.get(s) for s in scopes}
            if len(params) == 1 and None not in params:
                original = next(iter(params))
                if self._original_cut != original.c:
                    defaults = (original.c * .5, original.c * .75, original.c, original.c * 1.5, original.c * 2)
                    cuts = self.base.cutoffs if self.base.metric == "sensitivity" and self.base.cutoffs else defaults
                    self._cuts(original.c, (*defaults, *cuts), cuts)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        self.owner.changed(self)

    def query(self):
        t = self.t
        scopes = frozenset(self.scopes.selected())
        if not scopes:
            raise ValueError(t("Selecciona una política.", "Select a policy."))
        metric = self.metric_box.currentData()
        try:
            start, end = (parse_time(f.text()) for f in (self.start, self.end))
            if start is not None and end is not None and end < start:
                raise ValueError
        except (ValueError, ArithmeticError):
            raise ValueError(t("Revisa el intervalo temporal.", "Check the time interval.")) from None
        q = StudySpec(metric, scopes, start, end, mode="individual", statistics=("mean",))
        evolution = self.can_reconstruct and self.evolution.isChecked()
        if self.dimensions:
            if self.error:
                raise ValueError(self.error)
            if self.catalogue is None:
                raise ValueError(t("Leyendo selección…", "Loading selection…"))
            for key in self.dimensions:
                group = self.groups[key]
                if not group.model.rows and metric == "events":
                    continue
                keys = frozenset(group.model.checked)
                if not keys:
                    if metric == "subset":
                        raise ValueError(t("Selecciona al menos un objeto.", "Select at least one object."))
                    raise ValueError(t("Selección vacía · ", "Empty selection · ") + t(*DIMENSIONS[key]))
                if (len(keys) != len(group.model.rows) or metric == "subset"
                        or evolution and key == "tracks" and len(keys) == len(scopes)
                        or metric == "aoi" and key == "objects" and len(keys) == 1):
                    if metric != "events" and {k.scope for k in keys} != scopes:
                        raise ValueError(t("Selecciona miembros de cada ejecución.", "Select members in every run."))
                    q = replace(q, **{key: keys})
        if metric == "components" and not self.parts.selected():
            raise ValueError(t("Elige un componente.", "Select a component."))
        if metric == "events":
            life = self.family.currentData() == "lifecycle"
            kinds = (() if life else self.event_kinds.selected()) + self.lifecycle.selected()
            if not kinds:
                raise ValueError(t("Selecciona eventos.", "Select events."))
            return replace(q, event_kinds=kinds, report="" if life else self.report.currentText().strip())
        if metric in AGES:
            attrs = self.attributes.selected() if self.attr.currentData() == "all" else (self.attr.currentData(),)
            if not attrs:
                raise ValueError(t("Selecciona un atributo.", "Select an attribute."))
            states = self.states.selected()
            if not states and not self.states.isHidden():
                raise ValueError(t("Selecciona estados.", "Select states."))
            q = replace(q, population=self.population.currentData(), attributes=attrs,
                        states=states if not self.states.isHidden() and set(states) != set(STATES)-{"candidate"} else (),
                        evolution=evolution)
        if metric == "coverage":
            q = replace(q, population="object")
        if self.member:
            individual, mean = self.individual.isChecked(), self.mean.isChecked()
            if not individual and not mean:
                raise ValueError(t("Elige individuales o media.", "Choose individual series or mean."))
            q = replace(q, mode="both" if individual and mean else "individual" if individual else "aggregate")
        if metric == "subset" and not self.reduced.isChecked() and (self.compare.isHidden() or not self.compare.isChecked()):
            raise ValueError(t("Elige al menos una curva.", "Choose at least one curve."))
        if metric in ("subset", "sensitivity"):
            values = {self.owner.parameters.get(s) for s in scopes}
            if len(values) != 1 or None in values:
                raise ValueError(t("Elige ejecuciones con los mismos parámetros.",
                                   "Choose runs with matching parameters."))
            original = next(iter(values))
            try:
                cuts = (original.c,) if metric == "subset" else self.cutoffs.selected()
                if not cuts or min(cuts) <= 0:
                    raise ValueError
                for c in cuts:
                    replace(original, c=c)
            except (ValueError, ArithmeticError):
                raise ValueError(t("Revisa las distancias de corte.", "Check cutoff distances.")) from None
            q = replace(q, cutoffs=cuts, orders=(original.p,), alphas=(original.alpha,),
                        compare_full=not self.compare.isHidden() and self.compare.isChecked())
        return q
