"""Native scientific analysis of a recording or a validated batch."""
from dataclasses import replace
import math
from statistics import median
from PySide6 import QtCore, QtWidgets as W

from . import i18n
from .study_controls import Editor, METRICS, describe_query, real
from .study_jobs import StudyJobs
from .study_lists import StudyLegend
from .study_models import PanelSpec, PlotStyle, StudySpec
from .study_format import format_time, format_value
from .study_panels import STYLE, Caption, Graph, Side, tool
from .study_summary import Summary, detailed_readings, identifiers

Qt = QtCore.Qt


class StudyWindow(W.QMainWindow):
    """Modeless companion to playback. A source change creates a fresh session."""

    def __init__(self, parent=None, *, language=None):
        # A separate native window keeps the playback controls accessible
        # and isolates dynamically translated labels from the static UI tree.
        super().__init__()
        if parent:
            self.setWindowIcon(parent.windowIcon())
            parent.destroyed.connect(self.close)
        self.lang = (language or i18n.language())[:2]
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(self.t("Análisis científico", "Scientific analysis") + " · Coastal Fusion")
        self.setStyleSheet(STYLE)
        self.panels = []
        self.current = self.maximum = None
        self.scopes = ()
        self.infos = ()
        self._span = self._pinned = None
        self.is_closed = False
        self.composer = None
        self.jobs = StudyJobs(self)
        self.jobs.progress.connect(self.progress)
        self._toolbar()
        self._layout()
        size = self.screen().availableGeometry().size()
        self.resize(min(1560, size.width()*19//20), min(980, size.height()*9//10))
        self._enabled(False)
        self._feedback(self.t("Abriendo el origen…", "Opening source…"))
        i18n.signals.language_changed.connect(self.retranslate)

    def present(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        old = event.oldSize().width()
        for action in self.time_labels:
            action.setVisible(self.width() >= 930)
        if old >= 1080 > self.width() and self.legend_btn.isChecked():
            self.legend_btn.click()
        if old >= 710 > self.width() and self.config_btn.isChecked():
            self.config_btn.click()

    def t(self, es, en):
        return en if self.lang == "en" else es

    def _toolbar(self):
        t = self.t
        actions = W.QToolBar()
        self.actions_bar = actions
        actions.setMovable(False)
        actions.setFloatable(False)
        actions.setStyleSheet("QToolBar {spacing:5px; padding:5px; border:0; background:#142739}")
        self.addToolBar(actions)
        self.config_btn = tool(actions, t("Configurar", "Configure"), t("Mostrar configuración", "Show configuration"),
                               lambda on: self.side(self.left, on), checked=True)
        self.add_btn = tool(actions, "+ Panel ▾", t("Añadir panel", "Add panel"))
        menu = W.QMenu(self.add_btn)
        for key, names in METRICS.items():
            if key in ("attribution", "subset", "aoi", "events"):
                menu.addSeparator()
            menu.addAction(self.t(*names), lambda checked=False, k=key: self.add_metric(k))
        menu.addSeparator()
        menu.addAction(t("Campaña…","Campaign…"),lambda:self.campaign())
        self.add_btn.setMenu(menu)
        self.add_btn.setPopupMode(W.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.compose_btn = tool(actions, t("Componer…", "Compose…"),
                                t("Componer y exportar figuras", "Compose and export figures"),
                                lambda: self.compose())
        self.origin = Caption("headline")
        self.origin.setMinimumWidth(45)
        self.origin.setSizePolicy(W.QSizePolicy.Policy.Expanding, W.QSizePolicy.Policy.Preferred)
        actions.addWidget(self.origin)
        self.back = tool(actions, "‹", t("Desplazar a la izquierda", "Pan left"), lambda: self.pan(-1))
        self.forward = tool(actions, "›", t("Desplazar a la derecha", "Pan right"), lambda: self.pan(1))
        self.fit_btn = tool(actions, t("Ajustar", "Fit"), t("Restaurar escala temporal", "Reset time scale"),
                            lambda: self.fit(self.current))
        self.left_time, self.right_time, self.cursor = (W.QLineEdit() for _ in range(3))
        self.time_labels = []
        for field, title in zip((self.left_time, self.right_time, self.cursor),
                                (t("Desde", "From"), t("Hasta", "To"), t("Cursor", "Cursor"))):
            if field == self.cursor:
                actions.addSeparator()
            label = t("Vista (s)", "View (s)") if field == self.left_time else (
                "–" if field == self.right_time else "Cursor (s)")
            action = actions.addWidget(W.QLabel(label))
            action.setVisible(self.width() >= 930)
            self.time_labels.append(action)
            field.setPlaceholderText(title)
            field.setToolTip(title + " (s) · Enter")
            field.setAccessibleName(field.toolTip())
            field.setFixedWidth(max(72, field.fontMetrics().horizontalAdvance("0000.0000")+18))
            actions.addWidget(field)
            field.returnPressed.connect(self.pin_time if field == self.cursor else self.apply_range)
        self.legend_btn = tool(actions, t("Leyenda", "Legend"), t("Mostrar leyenda", "Show legend"),
                               lambda on: self.side(self.right, on), checked=True)

    def _layout(self):
        t = self.t
        body = W.QWidget()
        body.setObjectName("study")
        self.setCentralWidget(body)
        layout = W.QVBoxLayout(body)
        layout.setContentsMargins(7, 5, 7, 5)
        layout.setSpacing(5)
        self.split = W.QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(5)
        layout.addWidget(self.split, 1)
        self.editor = editor = Editor(self.lang)
        editor.metadata = getattr(self.jobs.session, "metadata", {})
        editor.applyRequested.connect(self.apply)
        editor.changed.connect(self._dirty)
        editor.catalogueRequested.connect(self.catalogue)
        editor.styleRequested.connect(self.apply_style)
        editor.editCurve.connect(self.edit_curve)
        editor.resetStyle.connect(self.reset_style)
        self.left = Side(t("Configuración", "Configuration"), editor, t)
        self.left.close_btn.clicked.connect(self.config_btn.click)
        self.split.addWidget(self.left)
        self.viewport = W.QScrollArea()
        self.viewport.setFrameShape(W.QFrame.Shape.NoFrame)
        self.viewport.setWidgetResizable(True)
        self.viewport.setMinimumWidth(204)
        self.stack = W.QSplitter(Qt.Orientation.Vertical)
        self.stack.setHandleWidth(5)
        self.stack.setChildrenCollapsible(False)
        self.viewport.setWidget(self.stack)
        self.viewport.viewport().installEventFilter(self)
        centre = W.QWidget()
        centre_layout = W.QVBoxLayout(centre)
        centre_layout.setContentsMargins(0, 0, 0, 0)
        centre_layout.setSpacing(4)
        centre_layout.addWidget(self.viewport, 1)
        self.summary = Summary(self)
        centre_layout.addWidget(self.summary)
        self.split.addWidget(centre)
        self.legend = legend = StudyLegend(self.lang)
        legend.visualChanged.connect(self.visual)
        legend.focusChanged.connect(self.focus_only)
        legend.hovered.connect(self.legend_hover)
        legend.editRequested.connect(self.edit_curve)
        box = W.QScrollArea()
        box.setFrameShape(W.QFrame.Shape.NoFrame)
        box.setWidgetResizable(True)
        box.setWidget(legend)
        legend.box.setContentsMargins(9, 8, 9, 8)
        self.right = Side(t("Leyenda", "Legend"), box, t)
        self.right.close_btn.clicked.connect(self.legend_btn.click)
        self.split.addWidget(self.right)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([320, 900, 310])
        footer = W.QHBoxLayout()
        layout.addLayout(footer)
        self.feedback = Caption()
        footer.addWidget(self.feedback, 1)
        self.stop = tool(footer, t("Cancelar", "Cancel"), t("Cancelar tarea en curso", "Cancel current task"),
                         self.stop_work)
        self.info = tool(footer, t("Detalles", "Details"), t("Método y procedencia", "Method and provenance"),
                         lambda: self.details(self.current))

    def eventFilter(self, watched, event):
        if (event.type() == QtCore.QEvent.Type.Resize and watched is self.viewport.viewport()
                and self.panels):
            # With less than two panels of vertical space, favour one readable
            # plot. Keep the others immediately reachable by scrolling.
            previous = self.panels[0].chart.minimumHeight()
            self._adapt_height()
            if self.current and previous != self.panels[0].chart.minimumHeight():
                active = self.current
                QtCore.QTimer.singleShot(0, self, lambda: self.reveal(active))
        return super().eventFilter(watched, event)

    def _adapt_height(self):
        header = self.panels[0].header.sizeHint().height()
        height = self.viewport.viewport().height()
        minimum = height - header if height < 2*(132+header) else 132
        for panel in self.panels:
            panel.chart.setMinimumHeight(max(132, minimum))

    def showEvent(self, event):
        super().showEvent(event)
        if not hasattr(self, "_shown"):
            self._shown = True
            if self.width() < 1080:
                self.legend_btn.click()
            if self.width() < 710:
                self.config_btn.click()

    def _enabled(self, on):
        self.add_btn.setEnabled(bool(self.scopes))
        self.compose_btn.setEnabled(on)
        for widget in (self.editor, self.legend, self.fit_btn, self.info, self.cursor,
                       self.back, self.forward, self.left_time, self.right_time):
            widget.setEnabled(on)

    def campaign(self,standalone=False):
        from .figure_window import Composer
        if self.composer is None:
            self.composer = Composer(self, ())
            if standalone:
                self.composer.destroyed.connect(self.close)
        editor = self.composer
        editor.show()
        editor.raise_()
        editor.activateWindow()
        if not editor.busy:
            editor.campaign(True)
        return editor

    def compose(self, panel=None):
        from .figure_window import Composer
        selected = [panel] if panel is not None else self.panels
        if self.composer is None:
            if not selected or any(p.busy or not p.entries for p in selected):
                self._feedback(self.t("Espera a que haya datos o elige un panel con resultados.",
                                      "Wait for data or choose a panel with results."))
                return
            self.composer = Composer(self, selected)
        elif panel is not None and not self.composer.busy and panel.entries:
            self.composer.append_panel(panel)
        self.composer.show()
        self.composer.raise_()
        self.composer.activateWindow()
        return self.composer

    def open_recording(self, recording):
        self.origin.display(recording.info.scopes[0].scenario or recording.path.name)
        self._open(path=recording.path, variant=recording.reader.variant, fingerprint=recording.info.fingerprint)

    def open_batch(self, batch):
        self.origin.display(self.t("Lote", "Batch") + " · " + (batch.info.scopes[0].scenario or "CSV"))
        self._open(batch=batch)

    def _open(self, **kwargs):
        self.stop.show()
        self.jobs.submit("source", self._ready, self.jobs.session.open, **kwargs)

    def _ready(self, infos, error):
        if error or not infos or not infos[0].scopes:
            self._feedback(str(error) if error else self.t("No hay ejecuciones.", "No runs."))
            return
        self.infos = infos
        self.editor.metadata = getattr(self.jobs.session, "metadata", {})
        self.scopes = tuple(s for info in infos for s in info.scopes)
        batch = infos[0].kind == "series.csv"
        initial = self.scopes[0]
        if batch:
            selected = frozenset(s for s in self.scopes if s.scenario == initial.scenario and
                                 s.condition == initial.condition and s.variant == initial.variant)
            self.add(StudySpec("gospa", selected, mode="aggregate", statistics=("mean", "band", "ci"),
                               weighting="seed_series"))
        else:
            selected = frozenset(infos[0].scopes)
            self.add(StudySpec("gospa", selected, mode="individual"))
            self.add(StudySpec("aoi", selected, statistics=("mean",)))
            self.add(StudySpec("contributors", selected, mode="individual"), activate=False)
        self._feedback()

    def side(self, side, show):
        side.setVisible(show)
        if show and side.folded:
            side.fold()
        if show and self.width() < 840:
            peer = self.legend_btn if side is self.left else self.config_btn
            if peer.isChecked():
                peer.click()

    def configure(self, panel):
        self.activate(panel)
        if not self.config_btn.isChecked():
            self.config_btn.click()
        if self.left.folded:
            self.left.fold()

    def add_metric(self, metric):
        q = self.current.spec.query if self.current else StudySpec(scopes=frozenset(self.scopes[:1]))
        new = StudySpec(metric, q.scopes, q.start, q.end, mode="both" if metric == "aoi" else "individual",
                        population="object" if metric == "coverage" else "track")
        panel = self.add(new, compute=metric != "subset")
        self.configure(panel)
        self.editor.tabs.setCurrentIndex(0)
        if metric == "subset":
            panel.status = self.t("Elige los objetos y aplica el subconjunto.", "Select objects and apply the subset.")
            panel.update_caption()

    def add(self, query, *, activate=True, compute=True, template=None):
        if self.maximum:
            self.maximize(self.maximum)
        sizes = self.stack.sizes()
        heights = [h for p, h in zip(self.panels, sizes) if not p.folded and h > 0]
        panel = Graph(self, template or PanelSpec(query))
        self.stack.addWidget(panel)
        self.panels.append(panel)
        self._adapt_height()
        self.arrange(sizes + [round(median(heights))] if heights else [])
        self._enabled(True)
        if activate:
            self.activate(panel)
            QtCore.QTimer.singleShot(0, self, lambda: self.reveal(panel))
        if compute:
            self.calculate(panel, query)
        return panel

    def reveal(self, panel):
        if panel in self.panels:
            self.viewport.ensureWidgetVisible(panel, 0, 0)

    def duplicate(self, panel):
        other = self.add(panel.spec.query, compute=False, template=panel.spec)
        other.install(panel.spec, panel.data)
        other.chart.set_range(*panel.chart.time_range)
        other.chart.set_cursor(self._pinned)
        self.editor.query_applied(other)
        self._legend(other)

    def arrange(self, sizes):
        for i, panel in enumerate(self.panels, 1):
            panel.ordinal.setText(f"{i:02}")
        self.stack.setSizes(sizes or [p.header.sizeHint().height() if p.folded else 230 for p in self.panels])

    def move_panel(self, panel, offset):
        index = self.panels.index(panel)
        to = min(max(0, index+offset), len(self.panels)-1)
        if to != index:
            sizes = self.stack.sizes()
            sizes.insert(to, sizes.pop(index))
            self.panels.insert(to, self.panels.pop(index))
            self.stack.insertWidget(to, panel)
            for i, item in enumerate(self.panels, 1):
                item.ordinal.setText(f"{i:02}")
            self.stack.setSizes(sizes)
            self.reveal(panel)

    def remove(self, panel):
        if self.maximum:
            self.maximize(self.maximum)
        sizes = self.stack.sizes()
        sizes.pop(self.panels.index(panel))
        self.cancel(panel)
        self.panels.remove(panel)
        if panel is self.current:
            self.current = None
            self.jobs.cancel("catalogue")
        panel.chart.set_link_group(None)
        panel.hide()
        panel.setParent(None)
        panel.deleteLater()
        if self.panels:
            self.arrange(sizes)
            self.activate(self.current or self.panels[0])
            self.summary.refresh()
        else:
            self._span = None
            self.summary.hide()
            self.legend.set_items((), {})
            self._enabled(False)
            self._feedback(self.t("Añade un panel para continuar.", "Add a panel to continue."))

    def maximize(self, panel):
        if panel.folded:
            panel.fold()
        restoring = self.maximum is panel
        if not restoring:
            self._sizes = self.stack.sizes()
        self.maximum = None if restoring else panel
        for other in self.panels:
            other.setVisible(restoring or panel is other)
        panel.max_btn.setText("□" if restoring else "↙")
        if restoring and len(self.panels) == len(self._sizes):
            self.stack.setSizes(self._sizes)
        self.activate(panel)
        self.reveal(panel)

    def activate(self, panel):
        if self.current is panel:
            return
        if self.current:
            self.current.editor_draft = self.editor.snapshot()
            self.current.active(False)
            self.current.visual()
        self.jobs.cancel("catalogue")
        self.current = panel
        panel.active(True)
        self.editor.open_panel(panel, self.scopes, panel.editor_draft)
        self.legend.reset_filters()
        self._legend(panel)
        self._range_fields(panel.chart.time_range)
        self._feedback()

    def _legend(self, panel):
        self.legend.age_unit = panel.spec.style.age_unit
        self.legend.decimals = panel.spec.style.decimals
        self.legend.set_items(panel.entries, dict(panel.spec.overrides))
        self.legend.set_visual(panel.spec.hidden, panel.spec.highlighted, panel.suppressed(), panel.spec.context_only)
        self.legend.set_cursor(self._pinned)
        self.summary.cursor(self._pinned)

    def _dirty(self):
        self._feedback()

    def catalogue(self, scopes):
        def display(result, error):
            if scopes != self.editor.selection():
                return
            if error:
                self.editor.message(str(error))
            else:
                self.editor.catalogue = result
                self.editor.refresh_dimension()
            self._feedback()
        self.jobs.submit("catalogue", display, self.jobs.session.query, StudySpec(scopes=scopes),
                         self.lang, catalogue=True)
        self._feedback()

    def apply(self):
        try:
            query = self.editor.query()
        except ValueError as exc:
            self._feedback(self.t("Revisa la selección o los números. ", "Check selection or numbers. ") + str(exc))
            return
        self.calculate(self.current, query, fit=True)

    def calculate(self, panel, query, *, fit=False):
        panel.busy = True
        panel.pending = query, fit
        panel.status = self.t("Calculando…", "Calculating…")
        panel.update_caption()

        def display(data, error):
            panel.busy = False
            panel.pending = None
            if error:
                reason = i18n.tr(str(error)) or self.t("Recursos insuficientes. Reduce el intervalo o la selección.",
                                                       "Insufficient resources. Narrow the interval or selection.")
                panel.status = self.t("Consulta fallida · ", "Query failed · ") + reason
                panel.update_caption()
                self._feedback(panel.status)
                return
            spec = panel.spec
            if query.metric != spec.query.metric:
                spec = PanelSpec(query, linked=spec.linked)
            old_span = panel.chart.time_range if panel.entries else None
            keys = {s.key for s in data.series} | {e.kind for e in data.events}
            spec = replace(spec, query=query, hidden=spec.hidden.intersection(keys),
                           highlighted=spec.highlighted.intersection(keys))
            panel.install(spec, data)
            start, end = panel.chart.time_range
            span = (query.start if query.start is not None else start, query.end if query.end is not None else end)
            if span[0] > span[1]:
                span = panel.chart.time_range
            if not fit:
                span = (self._span if spec.linked else old_span) or span
            if panel.entries:
                panel.chart.set_range(*span)
                self.navigate(panel, *panel.chart.time_range)
                panel.chart.set_cursor(self._pinned)
            elif spec.linked and self._span:
                panel.chart.set_range(*self._span)
            if panel is self.current:
                self.editor.query_applied(panel)
                self._legend(panel)
                self._range_fields(panel.chart.time_range)
            else:
                self.summary.refresh()
            self._feedback()
        self.jobs.submit(panel, display, self.jobs.session.query, query, self.lang)
        self._feedback()

    def cancel(self, panel):
        self.jobs.cancel(panel)
        panel.busy = False
        panel.pending = None
        panel.status = self.t("Cancelado · se conserva la vista anterior", "Cancelled · previous view retained")
        panel.update_caption()
        self._feedback()

    def stop_work(self):
        for key in tuple(self.jobs.pending):
            if key is self.composer:
                self.composer.cancel()
                continue
            if key in self.panels:
                self.cancel(key)
            else:
                self.jobs.cancel(key)
                if key == "catalogue":
                    self.editor.message(self.t("Lectura cancelada. Vuelve a elegir la lista.",
                                               "Read cancelled. Choose the list again."))
        self._feedback(self.t("Cancelado", "Cancelled"))

    def progress(self, key, status):
        completed, total, stage = status
        if stage:
            done = format_value(completed, "count", self.lang)
            goal = format_value(total, "count", self.lang)
            text = self.t("Consultando", "Reading") + (f" · {done} / {goal}" if total
                                                       else f" · {done}" if completed else "…")
            if key in self.panels:
                if key.status == text:
                    return
                key.status = text
                key.update_caption()
            else:
                self._feedback(text)

    def _feedback(self, message=""):
        self.stop.setVisible(bool(self.jobs.pending))
        if not message and self.jobs.pending:
            message = self.t("Consultas en curso", "Pending queries") + f" · {len(self.jobs.pending)}"
        if not message and self.current and (self.editor.query_dirty or self.editor.style_dirty):
            message = self.t("Borrador de este panel · Las gráficas conservan los ajustes aplicados.",
                             "Panel draft · Charts still use the applied settings.")
        if not message and self.current:
            message = self.current.status or self.current.data.note or self.t(
                "Rueda para acercar · Arrastra para desplazar · Doble clic para ajustar · Pulsa en una curva para resaltarla",
                "Wheel to zoom · Drag to pan · Double-click to fit · Click a curve to highlight it")
        self.feedback.display(message)

    def link(self, panel, on):
        panel.spec = replace(panel.spec, linked=on)
        panel.chart.set_link_group(self if on else None)
        with QtCore.QSignalBlocker(panel.link):
            panel.link.setChecked(on)
        if on:
            peer = next((p for p in self.panels if p is not panel and p.spec.linked), None)
            if peer:
                panel.chart.set_range(*peer.chart.time_range)
            self.navigate(panel, *panel.chart.time_range)
            panel.chart.set_cursor(self._pinned)
        elif not any(p.spec.linked for p in self.panels):
            self._span = None
        self.activate(panel)
        self._range_fields(panel.chart.time_range)
        self.summary.refresh()

    def peers(self, panel):
        return [p for p in self.panels if p is panel or (panel.spec.linked and p.spec.linked)]

    def navigate(self, panel, start, end):
        if panel.spec.linked:
            self._span = start, end
        for other in self.peers(panel):
            other.chart.set_range(start, end)
            if other is self.current:
                self._range_fields(other.chart.time_range)

    def fit(self, panel):
        panel.chart.reset_view()

    def pan(self, direction):
        a, b = self.current.chart.time_range
        shift = max(-a, direction * .25*(b-a))
        self.navigate(self.current, a+shift, b+shift)

    def _range_fields(self, span):
        for field, value in zip((self.left_time, self.right_time), span):
            field.setText(format_time(value, self.lang, suffix=False))
            field.setCursorPosition(0)

    def apply_range(self):
        try:
            start, end = real(self.left_time.text()), real(self.right_time.text())
            if start >= end or not math.isfinite(end - start):
                raise ValueError()
        except ValueError:
            self._feedback(self.t("Revisa el intervalo visible.", "Check the visible range."))
            return
        self.navigate(self.current, start, end)

    def pin_time(self):
        try:
            value = real(self.cursor.text()) if self.cursor.text().strip() else None
        except ValueError:
            self._feedback(self.t("Instante no válido.", "Invalid instant."))
            return
        self.pin(value)

    def pin(self, value):
        self._pinned = value
        self.cursor.setText("" if value is None else format_time(value, self.lang, suffix=False))
        for panel in self.panels:
            panel.chart.set_cursor(value)
        self.legend.set_cursor(value)
        self.summary.cursor(value)

    def inspect(self, panel, value):
        for other in self.peers(panel):
            target = self._pinned if value is None else value
            other.chart.set_cursor(target)
            if other is self.current:
                self.legend.set_cursor(target)
                self.summary.cursor(target)

    def focus_key(self, panel, key):
        if panel is self.current:
            self.legend.set_hovered(key)

    def toggle(self, panel, key):
        self.activate(panel)
        self.visual(panel.spec.hidden, panel.spec.highlighted.symmetric_difference((key,)))

    def legend_hover(self, key):
        if self.current:
            self.current.visual(key)

    def focus_only(self, enabled):
        panel = self.current
        if panel:
            panel.spec = replace(panel.spec, context_only=enabled)
            self.visual(panel.spec.hidden, panel.spec.highlighted)

    def visual(self, hidden, highlighted):
        panel = self.current
        panel.spec = replace(panel.spec, hidden=frozenset(hidden), highlighted=frozenset(highlighted))
        panel.visual()
        self.legend.set_visual(hidden, highlighted, panel.suppressed(), panel.spec.context_only)
        self.summary.refresh()

    def apply_style(self):
        try:
            style = self.editor.appearance()
        except ValueError:
            self._feedback(self.t("Revisa ambos extremos de Y.", "Check both Y bounds."))
            return
        panel = self.current
        panel.spec = replace(panel.spec, style=style, title=self.editor.title.text().strip())
        panel.refresh_style()
        self.editor.load_style(panel)
        self._legend(panel)
        self._feedback()

    def reset_style(self):
        panel = self.current
        panel.spec = replace(panel.spec, style=PlotStyle(), title="", overrides=())
        panel.refresh_style()
        self.editor.load_style(panel)
        self._legend(panel)

    def edit_curve(self, key=""):
        from .study_pen import edit_curves
        panel = self.current
        if not panel.entries:
            self._feedback(self.t("Sin series para editar.", "No series to edit."))
            return
        overrides = edit_curves(self, self.lang, panel.entries, dict(panel.spec.overrides), key)
        if overrides is not None:
            panel.spec = replace(panel.spec, overrides=tuple(overrides.items()))
            panel.refresh_style()
            self._legend(panel)

    def details(self, panel):
        q = panel.spec.query
        dialog = W.QDialog(self)
        dialog.setWindowTitle(self.t("Método y procedencia", "Method and provenance"))
        layout = W.QVBoxLayout(dialog)
        tabs = W.QTabWidget()
        layout.addWidget(tabs)
        text = W.QPlainTextEdit()
        text.setReadOnly(True)
        time = self._pinned
        data = panel.data
        readings = "\n".join(detailed_readings(panel, time))
        text.setPlainText("\n\n".join(filter(None, (panel.caption.value, panel.subtitle.value, panel.data.note, panel.status,
            describe_query(q, self.scopes, self.lang, data=data),
            readings,
            self.t("Procedencia", "Provenance"), "\n".join(
                dict.fromkeys(f"{i.kind} · {i.version or '—'} · SHA-256 {i.fingerprint}" for i in self.infos))))))
        tabs.addTab(text, self.t("Consulta y valores originales", "Query and original values"))
        raw = W.QPlainTextEdit()
        raw.setReadOnly(True)
        tabs.addTab(raw, self.t("Identificadores completos", "Full identifiers"))

        def display_keys(index):
            if index == 1 and raw.document().isEmpty():
                scopes = (repr(s) for s in self.scopes if q.scopes is None or s in q.scopes)
                raw.setPlainText("\n\n".join(scopes) + "\n\n" + "\n\n".join(identifiers(data, time)))

        tabs.currentChanged.connect(display_keys)
        layout.addWidget(W.QPushButton(self.t("Cerrar", "Close"), clicked=dialog.accept))
        dialog.resize(min(860, self.width()), min(680, self.height()))
        dialog.exec()
        dialog.deleteLater()

    def retranslate(self, language):
        if self.is_closed or self.lang == language[:2]:
            return
        from .study_data import localize
        if self.current:
            self.current.editor_draft = self.editor.snapshot()
        summary_options = [o.isChecked() for o in self.summary.options]
        folded_summary = self.summary.fold.isChecked()
        self.lang = language[:2]
        self.setWindowTitle(self.t("Análisis científico", "Scientific analysis") + " · Coastal Fusion")
        # Rebuild the editor around the same immutable data, without reading
        # the source again. Restart only the requests that are still pending.
        origin = self.origin.value
        sides = self.config_btn.isChecked(), self.legend_btn.isChecked()
        fold_states = [(side.folded, side.expanded) for side in (self.left, self.right)]
        sizes = self.split.sizes(), self._sizes if self.maximum else self.stack.sizes()
        active = self.panels.index(self.current) if self.current else None
        maximized = self.maximum is not None
        previous = [(p.spec, p.data, p.chart.time_range, p.folded, p.pending, p.editor_draft) for p in self.panels]
        self.jobs.cancel("catalogue")
        for p in self.panels:
            self.jobs.cancel(p)
            p.chart.set_link_group(None)
        self.removeToolBar(self.actions_bar)
        self.actions_bar.deleteLater()
        self.takeCentralWidget().deleteLater()
        self.panels = []
        self.current = self.maximum = None
        self._toolbar()
        self._layout()
        for action, enabled in zip(self.summary.options, summary_options):
            action.setChecked(enabled)
        self.summary.fold.setChecked(folded_summary)
        if self.infos and self.infos[0].kind == "series.csv":
            origin = self.t("Lote", "Batch") + " · " + (self.infos[0].scopes[0].scenario or "CSV")
        self.origin.display(origin)
        self._enabled(False)
        for spec, data, span, folded, pending, draft in previous:
            panel = self.add(spec.query, activate=False, compute=False, template=spec)
            panel.editor_draft = draft
            panel.install(spec, localize(data, self.lang))
            panel.chart.set_range(*span)
            if folded:
                panel.fold()
            if pending:
                self.calculate(panel, pending[0], fit=pending[1])
        for side, (folded, width) in zip((self.left, self.right), fold_states):
            if folded:
                side.fold()
                side.expanded = width
        for btn, visible in zip((self.config_btn, self.legend_btn), sides):
            if not visible:
                btn.click()
        self.split.setSizes(sizes[0])
        self.stack.setSizes(sizes[1])
        if active is not None:
            self.activate(self.panels[active])
            if maximized:
                self.maximize(self.current)
            self.pin(self._pinned)

    def closeEvent(self, event):
        if self.composer and not self.composer.close():
            event.ignore()
            return
        self.is_closed = True
        self.jobs.shutdown()
        super().closeEvent(event)
