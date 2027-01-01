"""Panel editor. The check lists belong to the query, never to the renderer."""
from dataclasses import replace
import math
import re

from PySide6 import QtCore, QtWidgets as W

from .study_events import EVENTS
from .study_lists import StudyCheck, StudySelector
from .study_models import Choice, PlotStyle, StudySpec, scope_choices
from .study_names import dimension_label, exact, parameter_label, variant_labels

METRICS = {
    "gospa": ("GOSPA total", "Total GOSPA"),
    "components": ("Componentes de GOSPA", "GOSPA components"),
    "localisation": ("Coste de localización", "Localisation cost"),
    "missed": ("Coste de omisiones", "Omission cost"),
    "false": ("Coste de falsas trazas", "False track cost"),
    "attribution": ("Coste por objeto", "Cost by object"),
    "attribution_missed": ("Omisión por objeto", "Omission by object"),
    "attribution_localisation": ("Localización por objeto", "Localisation by object"),
    "residual": ("Falsas residuales", "Residual false tracks"),
    "omitted_count": ("Objetos omitidos", "Missed objects"),
    "false_count": ("Número de falsas trazas", "False track count"),
    "subset": ("GOSPA por selección de objetos", "GOSPA by object selection"),
    "sensitivity": ("GOSPA según la distancia de corte", "GOSPA by cutoff distance"),
    "aoi": ("Edad de la información", "Age of information"),
    "availability": ("Disponibilidad", "Availability"),
    "contributors": ("Contribuyentes", "Contributors"),
    "coverage": ("Cobertura de objetos", "Object coverage"),
    "identity_changes": ("Cambios de traza asociada", "Associated track changes"),
    "events": ("Cronología de eventos", "Event timeline"),
}
POPULATIONS = {"track": ("Por traza estimada", "By estimated track"), "object": ("Por objeto de referencia", "By reference object"),
               "original": ("Publicación original", "Original publication")}
ATTRIBUTES = {
    "position": ("Posición conjunta", "Joint position"),
    "radar_position": ("Posición radar", "Radar position"),
    "ais_position": ("Posición AIS", "AIS position"),
    "ais_identity": ("Identidad AIS", "AIS identity"),
    "eoir_classification": ("Clasificación EO/IR", "EO/IR classification"),
}
MODES = {"individual": ("Individuales", "Individual"),
         "aggregate": ("Estadísticas", "Statistics"),
         "both": ("Individuales y estadísticas", "Individual and statistics")}
WEIGHTS = {
    "instant": ("Por instante", "At each instant"),
    "publication": ("Cada publicación", "Each publication"),
    "observation": ("Cada observación", "Each observation"),
    "life": ("Cada vida u objeto", "Each life or object"),
    "seed_series": ("Semillas por instante", "Seeds at each instant"),
    "seed": ("Media de cada semilla", "Each seed mean"),
    "paired": ("Diferencias pareadas", "Paired differences"),
}
STATS = {"mean": ("Media", "Mean"), "median": ("Mediana", "Median"),
         "percentile": ("Percentiles", "Percentiles"), "band": ("Banda de percentiles", "Percentile band"),
         "ci": ("IC del 95 % entre semillas", "95% CI across seeds"), "count": ("Solo recuento n", "Count n only")}
PRESETS = {
    "individual": ("Individuales", "Individuals"),
    "mean": ("Media", "Mean"),
    "percentiles": ("Media y percentiles", "Mean and percentiles"),
    "ci": ("Media e intervalo de confianza", "Mean and confidence interval"),
    "iqr": ("Mediana y rango intercuartílico", "Median and interquartile range"),
    "custom": ("Personalizada", "Custom"),
}
STAT_SETS = {
    "mean": (("mean",), ()),
    "percentiles": (("mean", "band"), (10., 90.)),
    "ci": (("mean", "ci"), ()),
    "iqr": (("median", "band"), (25., 75.)),
}
WEIGHT_HELP = {
    "instant": ("Cada elemento válido cuenta una vez en cada instante.",
                "Each valid member counts once at each time."),
    "life": ("Primero se promedia cada vida u objeto. Cada media válida tiene el mismo peso.",
             "Average each life or object first. Give each valid mean equal weight."),
    "publication": ("Primero se promedia cada publicación. Cada publicación válida tiene el mismo peso.",
                    "Average each publication first. Give each valid publication equal weight."),
    "observation": ("Cada par válido de elemento y publicación tiene el mismo peso.",
                    "Each valid member and publication pair has equal weight."),
    "seed_series": ("En cada instante se promedian los elementos por semilla y después las semillas válidas.",
                    "At each time, average members per seed, then average the valid seeds."),
    "seed": ("Se promedian las publicaciones por semilla y después las semillas válidas.",
             "Average publications per seed, then average the valid seeds."),
    "paired": ("Variante menos referencia en instantes comunes. Cada semilla emparejada tiene el mismo peso.",
               "Variant minus baseline at shared times. Give each paired seed equal weight."),
}
DIMENSIONS = {
    "tracks": ("Trazas", "Tracks"), "objects": ("Objetos", "Objects"),
    "sensors": ("Sensores", "Sensors"), "variant": ("Variantes", "Variants"),
    "policy": ("Políticas", "Policies"), "condition": ("Condiciones", "Conditions"),
    "seed": ("Semillas", "Seeds"), "scenario": ("Escenarios", "Scenarios"),
    "runs": ("Ejecuciones", "Runs"), "event_kinds": ("Tipos de evento", "Event types"),
}
MEMBERS = ("tracks", "objects", "sensors")
AGES = ("aoi", "contributors", "availability")
OBJECTS = ("subset", "attribution", "attribution_missed", "attribution_localisation",
           "coverage", "identity_changes", "omitted_count")
STATES = {"candidate": ("Candidata", "Candidate"), "confirmed": ("Actualizada", "Updated"),
          "coasting": ("Predicción", "Prediction"), "lost": ("Perdida", "Lost")}


def num(value, en=True):
    """Round-trip editor values without grouping or trailing decimal zeros."""
    return "" if value is None else exact(value, "en" if en else "es")


def describe_query(q, scopes, language, *, compact=False, data=None):
    """Readable, copyable provenance for an applied query, independent of the viewport."""
    en = language.startswith("en")
    selected = [s for s in scopes if q.scopes is None or s in q.scopes]
    index = {s: i for i, s in enumerate(selected, 1)}
    lines = []

    def row(es, eng, value):
        lines.append(f"{eng if en else es}    {value}")

    def names(values, choices):
        return " · ".join(choices[v][en] for v in values)

    row("Métrica", "Metric", METRICS[q.metric][en])
    row("Intervalo inclusivo (s)", "Inclusive interval (s)", f"{num(q.start, en) or '…'} — {num(q.end, en) or '…'}")
    if q.metric in AGES:
        row("Población", "Population", POPULATIONS[q.population][en])
        row("Atributos", "Attributes", names(q.attributes, ATTRIBUTES))
        if q.population == "track":
            row("Estados", "States", names(q.states, STATES) or ("Confirmed" if en else "Confirmadas"))
    if q.metric in ("sensitivity", "subset"):
        for field, tag in (("cutoffs", "c (m)"), ("orders", "p"), ("alphas", "α")):
            row(tag, tag, " · ".join(num(n, en) for n in getattr(q, field)))
    if q.metric == "events":
        row("Eventos", "Events", names(q.event_kinds or EVENTS, EVENTS))
        if q.report:
            row("Filtro de informes", "Report filter", q.report)
    else:
        row("Representación", "Display", MODES[q.mode][en])
        if q.mode != "individual":
            row("Estadísticas", "Statistics", names(q.statistics, STATS))
            if {"band", "percentile"}.intersection(q.statistics):
                row("Percentiles", "Percentiles", " · ".join(num(n, en) for n in q.percentiles))
            row("Unidad de ponderación", "Weighting unit", WEIGHTS[q.weighting][en])
            if q.baseline:
                row("Variante de referencia", "Baseline variant", q.baseline)
            lines.append("n counts valid units out of the potential population for this weighting."
                         if en else "n indica las unidades válidas sobre las potenciales para esta ponderación.")
    for key in MEMBERS:
        members = getattr(q, key)
        if members is not None:
            label = DIMENSIONS[key]
            if key == "objects" and q.metric == "subset":
                label = (("Objetos excluidos", "Excluded objects") if q.exclude else
                         ("Objetos incluidos", "Included objects"))
            row(*label, len(members))
            if not compact or key == "objects" and data is not None:
                def caption(m):
                    return data.member_label(m.scope, m.kind, m.identifier) if data else m.identifier
                lines.extend(sorted(f"   [{index[m.scope]}]  {caption(m)}" for m in members if m.scope in index))
    lines.append("")
    row("Ejecuciones", "Runs", f"{len(selected)}/{len(scopes)}")
    if compact:
        return "\n".join(lines)
    for scope, i in index.items():
        parts = (scope.scenario, scope.condition, scope.seed, scope.policy, scope.variant, scope.execution)
        lines.append(f"[{i}]  " + " · ".join(str(v) for v in parts if v is not None))
    return "\n".join(lines)


def real(text):
    value = float(text.strip().replace(",", "."))
    if not math.isfinite(value):
        raise ValueError(text)
    return value


def vector(line):
    values = tuple(dict.fromkeys(real(n) for n in re.split(r"[;\s]+", line.text().strip())))
    if not values:
        raise ValueError(line.text())
    return values


def combo():
    widget = W.QComboBox()
    widget.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    widget.setMinimumContentsLength(4)
    widget.setProperty("literal_combo_items", True)
    widget.currentTextChanged.connect(widget.setToolTip)
    return widget


def choose(widget, key):
    widget.setCurrentIndex(max(0, widget.findData(key)))


def page(tabs, title):
    area = W.QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(W.QFrame.Shape.NoFrame)
    body = W.QWidget()
    layout = W.QVBoxLayout(body)
    layout.setContentsMargins(8, 9, 8, 8)
    layout.setSpacing(9)
    layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
    area.setWidget(body)
    tabs.addTab(area, title)
    return layout


def row(layout, *widgets):
    container = W.QWidget()
    strip = W.QHBoxLayout(container)
    strip.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        strip.addWidget(widget)
    layout.addWidget(container)
    return container


def hint(layout, text):
    label = W.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setObjectName("studyHint")
    label.setWordWrap(True)
    layout.addWidget(label)
    return label


def edits(layout, *placeholders):
    fields = [W.QLineEdit() for _ in placeholders]
    for widget, title in zip(fields, placeholders):
        widget.setPlaceholderText(title)
        widget.setAccessibleName(title)
        widget.setToolTip(title)
        widget.setMinimumWidth(28)
    row(layout, *fields)
    return fields


class Group(W.QWidget):
    """A collapsible group whose contents retain all edits and visibility rules."""

    def __init__(self, layout, title, *, grow=False):
        super().__init__()
        box = W.QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.head = W.QToolButton()
        self.head.setObjectName("studySection")
        self.head.setCheckable(True)
        self.head.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Fixed)
        self.head.setText(title)
        box.addWidget(self.head)
        body = W.QWidget()
        self.content = W.QVBoxLayout(body)
        self.content.setContentsMargins(4, 7, 4, 3)
        self.content.setSpacing(6)
        box.addWidget(body, 1)
        layout.addWidget(self)
        self.head.toggled.connect(body.setVisible)
        self.head.toggled.connect(self._toggle)
        self._grow = grow
        self.head.setChecked(True)

    def _toggle(self, expanded):
        arrow = QtCore.Qt.ArrowType
        self.head.setArrowType(arrow.DownArrow if expanded else arrow.RightArrow)
        policy = W.QSizePolicy.Policy
        self.setSizePolicy(policy.Expanding, policy.Expanding if expanded and self._grow else policy.Maximum)


class Editor(W.QWidget):
    """Edit a draft. Apply changes atomically, retaining the last good plot."""
    applyRequested = QtCore.Signal()
    styleRequested = QtCore.Signal()
    catalogueRequested = QtCore.Signal(object)
    editCurve = QtCore.Signal()
    resetStyle = QtCore.Signal()
    changed = QtCore.Signal()

    def __init__(self, language, parent=None):
        super().__init__(parent)
        self.lang = language
        self.en = language.startswith("en")
        self.scopes = ()
        self.metadata = {}
        self._selected = frozenset()
        self.loading = True
        self.catalogue = None
        self.members = {}
        self.filters = {}
        self._active_dimension = ""
        self._searches = {}
        self._applied = StudySpec()
        self._style = PlotStyle()
        self._title = ""
        self._originals = {}
        self._reference = None
        self._custom = False
        self.query_dirty = self.style_dirty = False
        t = self.t
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.tabs = W.QTabWidget()
        self.tabs.tabBar().setExpanding(True)
        layout.addWidget(self.tabs)
        self._data(page(self.tabs, t("Datos", "Data")))
        self._method(page(self.tabs, t("Método", "Method")))
        self._appearance(page(self.tabs, t("Estilo", "Style")))
        self.state = hint(layout, "")
        self.state.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.submit = W.QPushButton(t("Aplicar al panel", "Apply to panel"))
        self.submit.setObjectName("primary")
        self.submit.clicked.connect(self._submit)
        layout.addWidget(self.submit)
        self.dimension.currentIndexChanged.connect(self._select_dimension)
        self.selector.selectionChanged.connect(self._selection)
        self.metric_box.currentIndexChanged.connect(self._metric_changed)
        self.population.currentIndexChanged.connect(self._metric_changed)
        self.preset.currentIndexChanged.connect(self._preset_changed)
        for widget in (self.mode, self.weight, self.baseline):
            widget.currentIndexChanged.connect(self._visibility)
        self.groups = tuple(self.tabs.findChildren(Group))
        # Explicit registry. A draft can contain incomplete or invalid input.
        # It never requires a successful scientific query or a new source read.
        self._query_widgets = dict(metric=self.metric_box, population=self.population,
                                   mode=self.mode, weight=self.weight, baseline=self.baseline,
                                   start=self.start, end=self.end, report=self.report, exclude=self.exclude,
                                   evolution=self.evolution, by_entity=self.by_entity,
                                   percentiles=self.percentiles, **self.parameters, **self.states,
                                   **self.attributes, **self.statistics)
        self._style_widgets = dict(title=self.title, x_label=self.x_label, y_label=self.y_label,
                                   time_format=self.time_format, age_unit=self.age_unit,
                                   lower=self.lower, upper=self.upper, decimals=self.decimals, **self.flags)
        for widget in (*self._query_widgets.values(), *self._style_widgets.values()):
            if isinstance(widget, W.QLineEdit):
                widget.textChanged.connect(self._dirty)
            elif isinstance(widget, W.QComboBox):
                widget.currentIndexChanged.connect(self._dirty)
            elif isinstance(widget, W.QSpinBox):
                widget.valueChanged.connect(self._dirty)
            else:
                widget.toggled.connect(self._dirty)
        self.tabs.currentChanged.connect(self._tab)

    def t(self, es, en):
        return en if self.en else es

    def _dirty(self):
        if not self.loading:
            self._update_state()
            self.changed.emit()

    def _update_state(self):
        t = self.t
        try:
            self.query_dirty = self.query() != self._applied
        except ValueError:
            self.query_dirty = True
        try:
            self.style_dirty = self.appearance() != self._style or self.title.text().strip() != self._title
        except ValueError:
            self.style_dirty = True
        pending = []
        if self.query_dirty:
            pending.append(t("datos y método", "data and method"))
        if self.style_dirty:
            pending.append(t("estilo", "style"))
        if pending:
            self.state.setText(t("Pendiente · ", "Pending · ") + " · ".join(pending))
            self.state.setStyleSheet("color:#ffcf80; font-weight:600")
            self.state.setToolTip(t("El borrador se conserva al cambiar de panel. Aplica el estilo por separado.",
                                    "Your draft stays with this panel. Apply style changes separately."))
        else:
            self.state.setText(t("Configuración aplicada", "Settings applied"))
            self.state.setStyleSheet("color:#79daca")
            self.state.setToolTip(t("Los controles coinciden con el panel.", "Controls match this panel."))
        self._sync_preset()
        count = sum(box.isChecked() for box in self.states.values())
        text = self.t("confirmadas", "confirmed") if not count else str(count)
        self.states_head.head.setText(self.t("Estados · ", "States · ") + text)

    def _submit(self):
        if self.tabs.currentIndex() == 2:
            self.styleRequested.emit()
        else:
            self.applyRequested.emit()

    def _tab(self, index):
        self.submit.setText(self.t("Aplicar estilo", "Apply style") if index == 2
                            else self.t("Aplicar al panel", "Apply to panel"))

    def options(self, layout, choices):
        widget = combo()
        for key, names in choices.items():
            widget.addItem(names[self.en], key)
        layout.addWidget(widget)
        return widget

    def checks(self, layout, choices):
        boxes = {k: StudyCheck(names[self.en]) for k, names in choices.items()}
        for box in boxes.values():
            layout.addWidget(box)
        return boxes

    def _data(self, layout):
        t = self.t
        data = Group(layout, t("Métrica y representación", "Metric and display")).content
        self.metric_box = self.options(data, METRICS)
        self.metric_box.setAccessibleName(t("Métrica", "Metric"))
        self.population = self.options(data, POPULATIONS)
        self.population.setAccessibleName(t("Población", "Population"))
        self.mode = self.options(data, MODES)
        self.mode.setAccessibleName(t("Representación", "Display"))
        time = Group(layout, t("Intervalo de cálculo · s", "Calculation interval · s")).content
        row(time, W.QLabel(t("Desde", "From")), W.QLabel(t("Hasta", "To")))
        self.start, self.end = edits(time, t("Inicio", "Start"), t("Fin", "End"))
        self.summary = Group(layout, t("Selección", "Selection"), grow=True)
        data = self.summary.content
        self.origin = hint(data, "")
        self.origin.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        self.dimension = combo()
        self.dimension.setAccessibleName(t("Origen y selección de elementos", "Source and member selection"))
        data.addWidget(self.dimension)
        self.report, = edits(data, t("ID de informe o fragmento", "Report ID or fragment"))
        self.selector = StudySelector(self.lang)
        data.addWidget(self.selector, 1)
        self.help = hint(data, "")
        self.help.hide()

    def _method(self, layout):
        t = self.t
        self.event_help = Group(layout, t("Informes y publicaciones", "Reports and publications"))
        hint(self.event_help.content, t(
            "Filtra los informes por ID, traza o sensor en Datos. Las publicaciones son globales. Las transiciones entre estados se sitúan en la publicación que las muestra.",
            "Filter reports by ID, track or sensor in Data. Publications are global. State changes appear at the publication showing them."))
        self.attributes_head = Group(layout, t("Atributos y fuentes", "Attributes and sources"))
        self.attributes = self.checks(self.attributes_head.content, ATTRIBUTES)
        self.evolution = StudyCheck(t("Reconstruir entre publicaciones", "Reconstruct between publications"))
        self.attributes_head.content.addWidget(self.evolution)
        self.states_head = Group(layout, t("Estados", "States"))
        self.states = self.checks(self.states_head.content, STATES)
        hint(self.states_head.content, t("Sin marcas se usan las confirmadas.", "Leave unchecked for confirmed tracks."))
        self.params = Group(layout, t("Reevaluación de GOSPA", "GOSPA reevaluation"))
        sub = self.params.content
        self.exclude = StudyCheck(t("Excluir los objetos marcados", "Exclude checked objects"))
        sub.addWidget(self.exclude)
        self.params_help = hint(sub, "")
        form = W.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        self.parameters = {}
        for key, title in (("cutoffs", t("Corte c (m)", "Cut-off c (m)")),
                           ("orders", t("Orden p", "Order p")), ("alphas", "α")):
            field = W.QLineEdit()
            form.addRow(title, field)
            self.parameters[key] = field
        sub.addLayout(form)
        self.reference = hint(sub, "")
        self.restore_reference = W.QPushButton(t("Usar valores originales", "Use original values"))
        self.restore_reference.clicked.connect(self._restore_reference)
        sub.addWidget(self.restore_reference)
        self.stat_body = Group(layout, t("Representación estadística", "Statistical display"))
        self.preset = self.options(self.stat_body.content, PRESETS)
        self.preset.setAccessibleName(t("Configuración rápida", "Quick setup"))
        self.preset_help = hint(self.stat_body.content, "")
        self.weights_head = Group(layout, t("Ponderación", "Weighting"))
        sub = self.weights_head.content
        self.weight = self.options(sub, WEIGHTS)
        self.weight.setAccessibleName(t("Unidad de ponderación", "Weighting unit"))
        self.baseline_label = hint(sub, t("Variante de referencia", "Baseline variant"))
        self.baseline = combo()
        sub.addWidget(self.baseline)
        self.by_entity = StudyCheck(t("Agrupar también por elemento", "Also group by member"))
        sub.addWidget(self.by_entity)
        self.weight_help = hint(sub, "")
        self.weight_help.setToolTip(t(
            "Se separan origen, escenario, condición, política, variante y atributo. Solo las opciones por semilla agrupan ejecuciones compatibles.",
            "Source, scenario, condition, policy, variant and attribute stay separate. Only seed options pool compatible runs."))
        self.stats_head = Group(layout, t("Estadísticas", "Statistics"))
        sub = self.stats_head.content
        self.statistics = self.checks(sub, STATS)
        for key, check in self.statistics.items():
            check.toggled.connect(lambda on, k=key: self._stat_changed(k, on))
        self.levels_hint = hint(sub, t("Percentiles separados por espacios", "Space-separated percentiles"))
        self.percentiles, = edits(sub, "10 90")
        layout.addStretch()

    def _stat_changed(self, key, on):
        if not self.loading and on:
            for name, box in self.statistics.items():
                if (name == "count") != (key == "count"):
                    box.setChecked(False)

    def _sync_preset(self):
        key = "custom"
        if self.mode.currentData() == "individual":
            key = "individual"
        elif not self._custom:
            stats = tuple(k for k, b in self.statistics.items() if b.isChecked() and b.isEnabled())
            for name, (choices, levels) in STAT_SETS.items():
                if stats != choices:
                    continue
                try:
                    if not levels or vector(self.percentiles) == levels:
                        key = name
                except ValueError:
                    pass  # An incomplete number is still a valid draft.
        with QtCore.QSignalBlocker(self.preset):
            choose(self.preset, key)
        levels = any(self.statistics[k].isChecked() for k in ("band", "percentile"))
        self.percentiles.parentWidget().setVisible(levels)
        self.levels_hint.setVisible(levels)

    def _preset_changed(self):
        if self.loading:
            return
        key = self.preset.currentData()
        if not self.preset.model().item(self.preset.currentIndex()).isEnabled():
            self._sync_preset()
            return
        self._custom = key == "custom"
        if key == "custom":
            if self.mode.currentData() == "individual":
                choose(self.mode, "aggregate")
            self.stats_head.head.setChecked(True)
            self.tabs.widget(1).ensureWidgetVisible(self.stats_head.head)
            return
        self.loading = True
        if key == "individual":
            choose(self.mode, "individual")
        else:
            if self.mode.currentData() == "individual":
                choose(self.mode, "aggregate")
            stats, levels = STAT_SETS[key]
            for name, box in self.statistics.items():
                box.setChecked(name in stats)
            if levels:
                self.percentiles.setText(self._numbers(levels))
        self.loading = False
        self._visibility()
        self._dirty()

    def _ci_supported(self):
        """Check potential groups only. Valid support is decided by the reducer."""
        mode = self.weight.currentData()
        if mode not in ("seed", "seed_series", "paired"):
            return False
        groups = {}
        for scope in self.selection():
            if (scope.seed is None or scope.condition is None or not scope.scenario or not scope.variant
                    or scope.baseline is not None or scope.direction is not None):
                return False
            key = scope.source, scope.scenario, scope.condition, scope.variant
            seeds = groups.setdefault(key, set())
            if scope.seed in seeds:
                # Repeated runs from one seed are not independent units.
                return False
            seeds.add(scope.seed)
        if mode == "paired":
            ref = self.baseline.currentData()
            return any(v != ref and len(seeds & groups.get((source, sc, cond, ref), set())) >= 2
                       for (source, sc, cond, v), seeds in groups.items())
        return any(len(seeds) >= 2 for seeds in groups.values())

    def _appearance(self, layout):
        t = self.t
        sub = Group(layout, t("Título y etiquetas", "Title and labels")).content
        self.title, = edits(sub, t("Título automático", "Automatic title"))
        self.x_label, = edits(sub, t("Etiqueta X", "X label"))
        self.y_label, = edits(sub, t("Etiqueta Y", "Y label"))
        sub = Group(layout, t("Ejes y unidades", "Axes and units")).content
        grid = W.QFormLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        self.time_format = combo()
        self.age_unit = combo()
        for key, text in (("clock", "mm:ss"), ("s", "s"), ("ms", "ms"), ("min", "min"), ("h", "h")):
            self.time_format.addItem(text, key if key != "s" else "seconds")
            if key != "clock":
                self.age_unit.addItem(text, key)
        self.decimals = W.QSpinBox()
        self.decimals.setButtonSymbols(W.QAbstractSpinBox.ButtonSymbols.PlusMinus)
        self.decimals.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.decimals.setRange(0, 17)
        self.decimals.setValue(PlotStyle().decimals)
        self.decimals.setToolTip(t("Precisión visual. Se conserva el valor completo.",
                                   "Display precision. The full value is retained."))
        grid.addRow(t("Tiempo", "Time"), self.time_format)
        grid.addRow(t("Edad", "Age"), self.age_unit)
        grid.addRow(t("Decimales", "Decimals"), self.decimals)
        sub.addLayout(grid)
        self.range_hint = hint(sub, "")
        self.lower, self.upper = edits(sub, t("Y mín.", "Y min"), t("Y máx.", "Y max"))
        self.flags = self.checks(sub, {"grid": ("Cuadrícula", "Grid"), "show_unit": ("Mostrar unidad", "Show unit")})
        sub = Group(layout, t("Curvas y marcadores", "Curves and markers")).content
        self.pen = W.QPushButton(t("Editar serie o evento…", "Edit series or event…"))
        self.pen.clicked.connect(self.editCurve)
        sub.addWidget(self.pen)
        sub = Group(layout, t("Leyenda y bandas", "Legend and bands")).content
        self.flags.update(self.checks(sub, {"legend": ("Leyenda compacta", "Compact legend"),
                                            "bands": ("Bandas estadísticas", "Statistical bands")}))
        reset = W.QPushButton(t("Recuperar estilo inicial", "Reset style"))
        reset.clicked.connect(self.resetStyle)
        layout.addWidget(reset)
        layout.addStretch()

    def load_style(self, panel):
        self.loading = True
        self._style = style = panel.spec.style
        self._title = panel.spec.title
        self.title.setText(self._title)
        self.x_label.setText(style.x_label)
        self.y_label.setText(style.y_label)
        self._range_hint(panel)
        for field, value in zip((self.lower, self.upper), style.y_range or (None, None)):
            field.setText(num(value, self.en))
        choose(self.time_format, style.time_format)
        choose(self.age_unit, style.age_unit)
        self.decimals.setValue(style.decimals)
        for field, box in self.flags.items():
            box.setChecked(getattr(style, field))
        self.loading = False
        self._update_state()

    def _range_hint(self, panel):
        unit = {"fraction": self.t("fracción", "fraction"), "count": self.t("recuento", "count")}.get(
            panel.data.unit, panel.data.unit or "—")
        self.range_hint.setText(self.t("Rango Y original", "Original Y range") + f" · {unit}")

    def appearance(self):
        bounds = None
        if self.lower.text() or self.upper.text():
            bounds = real(self.lower.text()), real(self.upper.text())
            if not bounds[0] < bounds[1] or not math.isfinite(bounds[1] - bounds[0]):
                raise ValueError(self.t("Revisa el rango de Y.", "Check the Y range."))
        return PlotStyle(**{k: box.isChecked() for k, box in self.flags.items()},
                         y_range=bounds, time_format=self.time_format.currentData(),
                         age_unit=self.age_unit.currentData(), x_label=self.x_label.text().strip(),
                         y_label=self.y_label.text().strip(), decimals=self.decimals.value())

    def _numbers(self, values):
        return " ".join(num(n, self.en) for n in values)

    def _remember_search(self):
        if not self._active_dimension or not self.selector.isEnabled():
            return
        view = self.selector
        group = view.group.currentData()
        # A visible caption can change on translation. Keep an actual member
        # of the chosen group rather than its translated display string.
        exemplar = next((item.key for item in view.model.items if item.group == group), None) if group else None
        self._searches[self._active_dimension] = (view.search.text(), exemplar, view.only.isChecked(),
                                                   view.view.verticalScrollBar().value())

    @staticmethod
    def _values(widgets):
        def read(widget):
            if isinstance(widget, W.QLineEdit):
                return widget.text()
            if isinstance(widget, W.QComboBox):
                return widget.currentData()
            if isinstance(widget, W.QSpinBox):
                return widget.value()
            return widget.isChecked()
        return {key: read(widget) for key, widget in widgets.items()}

    def snapshot(self):
        """One lightweight draft per panel. No graphs, catalogues or widgets."""
        self._remember_search()
        return dict(query=self._values(self._query_widgets),
                    style=self._values(self._style_widgets) if self.style_dirty else {},
                    filters=self.filters.copy(), members=self.members.copy(), searches=self._searches.copy(),
                    dimension=self._active_dimension, tab=self.tabs.currentIndex(), en=self.en,
                    custom=self._custom,
                    groups=tuple(group.head.isChecked() for group in self.groups))

    def _restore(self, widgets, values, en):
        for key, value in values.items():
            widget = widgets[key]
            if isinstance(widget, W.QLineEdit):
                if self.en != en and key not in {"title", "x_label", "y_label", "report"}:
                    value = value.replace(",", ".") if self.en else value.replace(".", ",")
                widget.setText(value)
            elif isinstance(widget, W.QComboBox):
                choose(widget, value)
            elif isinstance(widget, W.QSpinBox):
                widget.setValue(value)
            else:
                widget.setChecked(value)

    def open_panel(self, panel, scopes, draft=None):
        self._originals = dict(panel.data.originals)
        self.load(panel.pending[0] if panel.pending else panel.spec.query, scopes, draft)
        self._set_applied(panel.spec.query)
        self.load_style(panel)
        if draft and draft["style"]:
            self.loading = True
            self._restore(self._style_widgets, draft["style"], draft["en"])
            self.loading = False
            self._update_state()

    def query_applied(self, panel):
        """A worker reply must never roll back edits made after submission."""
        self._originals = dict(panel.data.originals)
        self._show_reference()
        self._set_applied(panel.spec.query)
        if self.style_dirty:
            self._range_hint(panel)
            self._style = panel.spec.style
            self._title = panel.spec.title
            self._update_state()
        else:
            self.load_style(panel)

    def _set_applied(self, spec):
        # Ignore dormant options and normalise "all" aliases for comparison
        # only. Neither the published spec nor its data is modified.
        if spec.scopes is None:
            spec = replace(spec, scopes=frozenset(self.scopes))
        if spec.metric == "events":
            spec = StudySpec("events", spec.scopes, spec.start, spec.end, tracks=spec.tracks,
                             sensors=spec.sensors, report=spec.report, event_kinds=tuple(sorted(spec.event_kinds or EVENTS)))
        elif spec.mode == "individual":
            defaults = StudySpec()
            spec = replace(spec, statistics=defaults.statistics, percentiles=defaults.percentiles,
                           weighting=defaults.weighting, by_entity=False, baseline="")
        self._applied = spec

    def load(self, spec, scopes, draft=None):
        self.loading = True
        self.scopes = scopes
        self._set_applied(spec)
        self.catalogue = None
        self._active_dimension = ""
        self._searches = {}
        self.members = {name: getattr(spec, name) for name in MEMBERS}
        self.members["event_kinds"] = frozenset(spec.event_kinds or EVENTS)
        self.filters = {}
        selected = frozenset(scopes) if spec.scopes is None else spec.scopes
        self.available = {}
        variants = variant_labels(scopes, self.lang, metadata=self.metadata)
        for key in ("variant", "policy", "condition", "seed", "scenario"):
            values = tuple(dict.fromkeys(getattr(s, key) for s in scopes))
            if len(values) > 1:
                self.available[key] = tuple(Choice(v, variants[v] if key == "variant" and v in variants
                                                   else dimension_label(key, v, self.lang)) for v in values)
                chosen = frozenset(getattr(s, key) for s in selected)
                if len(chosen) < len(values):
                    self.filters[key] = chosen
        if self._select_scopes() != selected:
            self.filters = {"runs": selected}
        else:
            # Variant can imply policy. Redundant filters would then prevent
            # switching variants.
            for key in reversed(tuple(self.filters)):
                previous = self.filters.pop(key)
                if self._select_scopes() != selected:
                    self.filters[key] = previous
        self.available["runs"] = scope_choices(scopes, self.lang, metadata=self.metadata)
        self.available["event_kinds"] = tuple(Choice(k, v[self.en]) for k, v in EVENTS.items())
        self.baseline.clear()
        for name, label in variants.items():
            self.baseline.addItem(label, name)
            self.baseline.setItemData(self.baseline.count() - 1, name, QtCore.Qt.ItemDataRole.ToolTipRole)
        for widget, key in ((self.metric_box, spec.metric), (self.population, spec.population),
                            (self.mode, spec.mode), (self.weight, spec.weighting), (self.baseline, spec.baseline)):
            choose(widget, key)
        self.report.setText(spec.report)
        self.exclude.setChecked(spec.exclude)
        self.evolution.setChecked(spec.evolution)
        self.by_entity.setChecked(spec.by_entity)
        for key, edit in (*self.parameters.items(), ("percentiles", self.percentiles)):
            edit.setText(self._numbers(getattr(spec, key)))
        for key in ("attributes", "states", "statistics"):
            for name, check in getattr(self, key).items():
                check.setChecked(name in getattr(spec, key))
        self.start.setText(num(spec.start, self.en))
        self.end.setText(num(spec.end, self.en))
        self._custom = bool(draft and draft["custom"])
        if draft:
            self._restore(self._query_widgets, draft["query"], draft["en"])
            self.filters = draft["filters"].copy()
            self.members = draft["members"].copy()
            self._searches = draft["searches"].copy()
            self.tabs.setCurrentIndex(draft["tab"])
        for i, group in enumerate(self.groups):
            expanded = group is not self.states_head or bool(spec.states)
            group.head.setChecked(draft["groups"][i] if draft else expanded)
        self._selected = self._select_scopes()
        self.loading = False
        self._metric_changed(dimension=draft["dimension"] if draft else None)
        self._update_state()

    def _metric_changed(self, *_args, dimension=None):
        if self.loading:
            return
        self._visibility()
        metric = self.metric_box.currentData()
        keys = []
        if metric in AGES and self.population.currentData() != "original":
            keys.append("tracks" if self.population.currentData() == "track" else "objects")
        if metric in OBJECTS:
            keys.append("objects")
        if metric == "events":
            keys.extend(("event_kinds", "sensors", "tracks"))
        keys.extend(k for k in self.available if k != "event_kinds")
        with QtCore.QSignalBlocker(self.dimension):
            self.dimension.clear()
            for key in keys:
                self.dimension.addItem(DIMENSIONS[key][self.en], key)
            if dimension:
                choose(self.dimension, dimension)
        self._select_dimension()

    def _visibility(self):
        if self.loading:
            return
        t = self.t
        metric = self.metric_box.currentData()
        track = metric in AGES and self.population.currentData() == "track"
        event = metric == "events"
        self.population.setVisible(metric in AGES)
        self.attributes_head.setVisible(metric in AGES)
        self.states_head.setVisible(track)
        self.evolution.setVisible(track and metric == "aoi")
        self.params.setVisible(metric in ("sensitivity", "subset"))
        self.exclude.setVisible(metric == "subset")
        self.params_help.setText(t(
            "Separa valores con espacios. Se retiran solo las parejas válidas de los objetos excluidos. Se conservan las falsas residuales.",
            "Separate values with spaces. Only valid partners of excluded objects are removed. Residual false tracks are kept.")
            if metric == "subset" else t("Separa los valores con espacios.", "Separate values with spaces."))
        self._show_reference()
        self.mode.setVisible(not event)
        self.event_help.setVisible(event)
        self.report.parentWidget().setVisible(event)
        self.stat_body.setVisible(not event)
        self.weights_head.setVisible(not event)
        self.stats_head.setVisible(not event and self.mode.currentData() != "individual")
        member = metric.startswith("attribution") or (metric == "aoi" and self.population.currentData() != "original")
        weight = self.weight.currentData()
        seed = weight in ("seed", "paired", "seed_series")
        self.by_entity.setVisible(member and not seed)
        self.baseline.setVisible(weight == "paired")
        self.baseline_label.setVisible(weight == "paired")
        self.statistics["ci"].setEnabled(seed)
        # A scalar metric already has one value per publication. Avoid
        # advertising a mean when the read layer would return the raw series.
        supports_stats = member or weight not in {"instant", "life"}
        for key in STAT_SETS:
            enabled = self._ci_supported() if key == "ci" else supports_stats
            self.preset.model().item(self.preset.findData(key)).setEnabled(enabled)
        self.weight.model().item(self.weight.findData("life")).setEnabled(member)
        self.weight_help.setText(t(*WEIGHT_HELP[weight]))
        if not supports_stats:
            help_text = t("Ya hay un valor por publicación. Para promediar el intervalo elige «Cada publicación».",
                          "Already one value per publication. Choose “Each publication” to average the interval.")
        elif seed:
            help_text = t("El IC del 95 % requiere al menos dos semillas válidas en el grupo.",
                          "The 95% CI requires at least two valid seeds in the group.")
        else:
            help_text = t("El IC del 95 % requiere ponderación por semillas.",
                          "The 95% CI requires seed weighting.")
        self.preset_help.setText(help_text)

    def _show_reference(self):
        if self.metric_box.currentData() not in ("sensitivity", "subset"):
            return
        selected = self.selection()
        params = {self._originals.get(s) for s in selected}
        common = next(iter(params)) if len(params) == 1 else None
        self._reference = common
        self.restore_reference.setVisible(common is not None)
        if common:
            self.reference.setText(self.t("Original · ", "Original · ") + parameter_label(common, self.lang))
        elif params and None not in params:
            self.reference.setText(self.t("Los parámetros originales varían entre ejecuciones.",
                                          "Original parameters vary by run."))
        else:
            self.reference.setText(self.t("Sin referencia común verificada.", "No verified common reference."))

    def _restore_reference(self):
        if self._reference is not None:
            ref = self._reference
            for key, value in (("cutoffs", ref.c), ("orders", ref.p), ("alphas", ref.alpha)):
                self.parameters[key].setText(num(value, self.en))

    def _select_scopes(self):
        return frozenset(s for s in self.scopes if all(
            (s if name == "runs" else getattr(s, name)) in values for name, values in self.filters.items()))

    def selection(self):
        return self._selected

    def _summary(self):
        scopes = self.selection()
        title = self.t("Ejecuciones", "Runs") + f" · {len(scopes)}/{len(self.scopes)}"
        self.summary.head.setText(title)
        self.summary.head.setToolTip(self.t("Consulta la selección completa en Ejecuciones.",
                                            "Inspect the complete selection under Runs."))
        self.origin.setVisible(len(scopes) == 1 and self.dimension.currentData() != "runs")
        if len(scopes) == 1:
            scope = next(iter(scopes))
            self.origin.setText(next(item.label for item in self.available["runs"] if item.key == scope))
            details = scope.scenario, scope.variant, scope.condition, scope.seed, scope.execution
            self.origin.setToolTip(self.origin.text() + "\n" + " · ".join(str(v) for v in details if v is not None))

    def _select_dimension(self):
        self._remember_search()
        self._summary()
        self.selector.reset_filters()
        self._active_dimension = self.dimension.currentData()
        self.refresh_dimension()

    def refresh_dimension(self):
        key = self._active_dimension
        self.help.hide()
        if key in MEMBERS:
            if self.catalogue is None:
                self.selector.set_items(())
                self.selector.setEnabled(False)
                self.message(self.t("Leyendo identificadores…", "Reading identifiers…"))
                self.catalogueRequested.emit(self.selection())
                return
            items = tuple(item.localized(self.lang) for item in self.catalogue.get(key, ()))
            if not items:
                self.message(self.t("Sin datos individuales en esta selección.", "No individual data in this selection."))
        else:
            items = self.available.get(key, ())
        self.selector.setEnabled(True)
        checked = self.selection() if key == "runs" else self.members.get(key, self.filters.get(key))
        self.selector.set_items(items, checked)
        if key == "objects" and self.metric_box.currentData() == "subset" and checked is None and items:
            # Subsets need concrete keys even for "all". Reuse the model's
            # immutable set while editing, switching dimensions or panels.
            self.members[key] = self.selector.model.keys
        if key in self._searches:
            text, exemplar, only, scroll = self._searches[key]
            group = next((item.group for item in items if item.key == exemplar), "") if exemplar is not None else ""
            self.selector.search.setText(text)
            choose(self.selector.group, group)
            self.selector.only.setChecked(only)
            self.selector.view.verticalScrollBar().setValue(scroll)
        self._update_state()

    def message(self, text):
        self.help.setText(text)
        self.help.setVisible(bool(text))

    def _selection(self):
        key = self._active_dimension
        if key in self.members:
            values = self.selector.selected
            explicit = key == "event_kinds" or (key == "objects" and self.metric_box.currentData() == "subset")
            self.members[key] = values if explicit or values != self.selector.model.keys else None
        else:
            if key == "runs":
                self.filters.clear()
            else:
                self.filters.pop("runs", None)
            self.filters[key] = self.selector.selected
            self._selected = self._select_scopes()
            self.catalogue = None
            self.members.update(dict.fromkeys(MEMBERS))
            self._summary()
            self._visibility()
            self.message(self.t("Nuevo ámbito. Se incluyen sus elementos hasta que ajustes la selección.",
                                "New scope. All its members are included until you refine the selection."))
        self._dirty()

    def query(self):
        scopes = self.selection()
        if not scopes:
            raise ValueError(self.t("Elige al menos una ejecución.", "Select at least one run."))
        metric = self.metric_box.currentData()
        start, end = (real(e.text()) if e.text().strip() else None for e in (self.start, self.end))
        if start is not None and end is not None and start > end:
            raise ValueError(self.t("El inicio supera al fin.", "Start is after end."))
        fields = {}
        for k in MEMBERS:
            if self.dimension.findData(k) >= 0:
                fields[k] = self.members[k]
                if fields[k] == frozenset():
                    raise ValueError(self.t("La selección está vacía.", "The selection is empty."))
        if metric == "events":
            if not self.members["event_kinds"]:
                raise ValueError(self.t("Selecciona tipos de evento.", "Select event types."))
            fields.update(report=self.report.text().strip(), event_kinds=tuple(sorted(self.members["event_kinds"])))
        if metric == "subset" and fields["objects"] is None:
            if not self.catalogue or not self.catalogue["objects"]:
                raise ValueError(self.t("Consulta primero la lista de objetos.", "Open the object list first."))
            fields["objects"] = frozenset(i.key for i in self.catalogue["objects"])
        if metric in ("sensitivity", "subset"):
            fields.update({key: vector(line) for key, line in self.parameters.items()})
            fields["exclude"] = metric == "subset" and self.exclude.isChecked()
        if metric in AGES:
            fields["population"] = self.population.currentData()
            fields["attributes"] = tuple(k for k, box in self.attributes.items() if box.isChecked())
            if not fields["attributes"]:
                raise ValueError(self.t("Selecciona un atributo en Método.", "Choose an attribute under Method."))
            if fields["population"] == "track":
                fields["states"] = tuple(k for k, box in self.states.items() if box.isChecked())
                fields["evolution"] = metric == "aoi" and self.evolution.isChecked()
        if metric == "coverage":
            fields["population"] = "object"
        if metric != "events":
            fields["mode"] = self.mode.currentData()
            if fields["mode"] != "individual":
                fields["weighting"] = self.weight.currentData()
                fields["statistics"] = tuple(k for k, box in self.statistics.items()
                                             if box.isEnabled() and box.isChecked())
                if not fields["statistics"]:
                    raise ValueError(self.t("Selecciona una estadística en Método.", "Select a statistic under Method."))
                if any(k in fields["statistics"] for k in ("band", "percentile")):
                    fields["percentiles"] = vector(self.percentiles)
                    if not all(0 <= n <= 100 for n in fields["percentiles"]):
                        raise ValueError(self.t("Los percentiles van de 0 a 100.", "Percentiles range from 0 to 100."))
                    if "band" in fields["statistics"] and len(fields["percentiles"]) < 2:
                        raise ValueError(self.t("La banda requiere dos percentiles distintos.",
                                                "A band requires two distinct percentiles."))
                fields["by_entity"] = not self.by_entity.isHidden() and self.by_entity.isChecked()
                if fields["weighting"] == "paired":
                    fields["baseline"] = self.baseline.currentData() or ""
        return StudySpec(metric, scopes, start, end, **fields)
