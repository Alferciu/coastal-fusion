"""Recording study embedded in Analysis. One source session, one fixed inspector."""
from dataclasses import replace
from math import isfinite
from statistics import median

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtCore import Qt

from . import i18n
from .figure_models import Annotation
from .figure_service import chart_tile
from .posthoc import recorded_parameters
from .rc_common import control_icon
from .rc_study_editor import Editor, FAMILIES, PARTS, options, DEFAULT_LIFE, DEFAULT_PROCESS
from .analysis_contracts import Capability
from .rc_study_view import Legend, RecordingGraph, VisibleSeries, stamp
from .study_controls import describe_query
from .study_data import localize
from .study_events import report_statuses
from .study_models import PanelSpec, PlotStyle, StudySpec
from .study_panels import Caption, QueryProgress, tool
from .study_window import StudyWindow


def scheduled_windows(config, execution):
    """Union of planned outages of one or more sources, in session seconds."""
    # Do not project a plan across clock restarts without a single verified offset.
    if len(execution.get("time_segments", ())) > 1:
        return ()
    offset = execution.get("session_offset", 0.)
    if not isinstance(offset, (float, int)) or not isfinite(offset):
        return ()
    windows = []
    for sensor in config.get("sensors", ()):
        for win in sensor.get("blackout_windows", ()):
            if not isinstance(win, (list, tuple)) or len(win) != 2:
                continue
            if not all(isinstance(x, (float, int)) and isfinite(x) for x in win):
                continue
            left = max(win[0] + offset, execution.get("session_start", 0.))
            right = win[1] + offset
            if execution.get("session_end") is not None:
                right = min(right, execution["session_end"])
            if left < right:
                windows.append((left, right))
    merged = []
    for left, right in sorted(windows):
        if merged and left <= merged[-1][1]:
            merged[-1] = merged[-1][0], max(right, merged[-1][1])
        else:
            merged.append((left, right))
    return tuple(merged)


def source_support(control, session):
    """Read clocks from the checked source, never infer a producer stop from a missing cost."""
    ends, references, parameters, windows = {}, {}, {}, {}
    limits = []
    for source in session.sources:
        reader = source.reader
        source.check_revision()
        runs = {e["id"]: e for e in reader.executions()}
        meta = reader.metadata
        for scope in source.info.scopes:
            try:
                parameters[scope] = recorded_parameters(source.gospa_parameters(scope))
            except (KeyError, ValueError, TypeError):
                pass
            run = runs.get(scope.execution, {})
            cfg = meta.get("campaign_configuration") or run.get("configuration") or meta["configuration"]
            windows[scope] = scheduled_windows(cfg, run)
        if reader.variant is not None:
            # Compact grid stores reference presence separately from publication.
            times = frozenset(t for t, in reader.connection.execute("SELECT time FROM campaign_reference"))
            references.update(dict.fromkeys(source.info.scopes, times))
            if times:
                limits.extend((min(times), max(times)))
            if reader.last_time is not None:
                limits.append(reader.last_time)
        else:
            refs, last = {}, {}
            for row in source.publications(control=control):
                last[row.scope] = row.time
                if row.truth_ids is not None:
                    refs.setdefault(row.scope, set()).add(row.time)
            references.update(refs)
            limits.extend(last.values())
            for scope, times in refs.items():
                execution = runs.get(scope.execution, {})
                end = execution.get("session_end")
                if (execution.get("state") == "completed" and execution.get("end_reason") == "producer_ended"
                        and end is not None and end == max(times) and last[scope] > end):
                    ends[scope] = end
        control.checkpoint()
        source.check_revision()
    return ends, references, parameters, windows, max(limits, default=None)


class StudyPage(W.QWidget):
    composeRequested = C.Signal(object)
    appendRequested = C.Signal(object)
    requestPublication = C.Signal(float)
    ready = C.Signal()
    failed = C.Signal(str)

    # Share the existing splitter, panel ordering and geometry mechanics.
    t = StudyWindow.t
    _adapt_height = StudyWindow._adapt_height
    arrange = StudyWindow.arrange
    move_panel = StudyWindow.move_panel
    reveal = StudyWindow.reveal
    peers = StudyWindow.peers
    legend_hover = StudyWindow.legend_hover
    focus_only = StudyWindow.focus_only
    focus_key = StudyWindow.focus_key
    toggle = StudyWindow.toggle

    def __init__(self, jobs, service, lang, parent=None):
        super().__init__(parent)
        self.jobs, self.service, self.lang = jobs, service, lang[:2]
        self.current = self.maximum = self.editor = self._adding = None
        self.infos = self.scopes = ()
        self.caps = set()
        self.panels = []
        self._editors = {}
        self._span = self._pinned = self._reading = None
        self._for_figure = False
        self.time_format = "clock"
        self.linked = True
        self.ends, self.references, self.parameters, self.windows, self.last = {}, {}, {}, {}, None
        self._build()
        self.shortcut = G.QShortcut(G.QKeySequence(Qt.Key_Escape), self)
        self.shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self.release_cursor)
        self.help_key = G.QShortcut(G.QKeySequence(Qt.Key_F1), self)
        self.help_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.help_key.activated.connect(self.details)

    def _build(self):
        t = self.t
        self.setStyleSheet("""
            QWidget#head {background:#142739; border-left:3px solid transparent}
            QWidget#head[active=true] {background:#182f42; border-left:3px solid #53dec6}
            QWidget#head QToolButton {background:transparent; color:#bcd3df; border:none; padding:2px 6px}
            QWidget#head QToolButton:hover {background:#294958}
            QWidget#head QToolButton::menu-indicator {image:none}
            QLabel#headline {font-weight:600; color:#e7f2f9; background:transparent}
            QPushButton#applyStudy {background:#106c69; border:1px solid #22a8a0; padding:5px 7px;
                                   border-radius:3px; color:white; font-weight:600}
            QPushButton#applyStudy:disabled {background:#20394b; border-color:#33596e; color:#86a3b8}
            QPushButton#applyStudy:hover:enabled {background:#147e79}
            QSplitter::handle {background:#213b4d}
            QSplitter::handle:hover {background:#4b948f}
        """)
        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.split = W.QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(4)
        outer.addWidget(self.split, 1)
        self.left = W.QWidget()
        self.left.setMinimumWidth(222)
        column = W.QVBoxLayout(self.left)
        column.setContentsMargins(0, 2, 0, 3)
        column.setSpacing(1)
        head = W.QHBoxLayout()
        head.setContentsMargins(12, 0, 6, 0)
        self.heading = W.QLabel()
        self.heading.setObjectName("headline")
        head.addWidget(self.heading, 1)
        self.collapse = tool(head, "◧", t("Plegar configuración", "Collapse configuration"), self.toggle_config)
        self.collapse.setAutoRaise(True)
        self.collapse.setText("")
        self.collapse.setIcon(control_icon("fold"))
        column.addLayout(head)
        self.deck = W.QStackedWidget()
        self.deck.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        column.addWidget(self.deck, 1)
        self.pending = Caption()
        self.pending.setStyleSheet("color:#ffc677;padding:1px 8px")
        self.status = W.QStackedWidget()
        self.status.setFixedHeight(self.fontMetrics().height() + 8)
        self.progress_bar = QueryProgress()
        self.status.addWidget(self.pending)
        self.status.addWidget(self.progress_bar)
        column.addWidget(self.status)
        bottom = W.QHBoxLayout()
        bottom.setContentsMargins(10, 0, 10, 6)
        self.discard = W.QPushButton()
        self.discard.clicked.connect(self.cancel_add)
        self.discard.setEnabled(False)
        bottom.addWidget(self.discard, 1)
        self.apply_btn = W.QPushButton()
        self.apply_btn.setObjectName("applyStudy")
        self.apply_btn.clicked.connect(self.apply)
        bottom.addWidget(self.apply_btn, 1)
        height = max(self.fontMetrics().height() + 16, 34)
        for button in (self.apply_btn, self.discard):
            button.setFixedHeight(height)
            button.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.jobs.progress.connect(self.progress)
        column.addLayout(bottom)
        self.split.addWidget(self.left)
        center = W.QWidget()
        layout = W.QVBoxLayout(center)
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(5)
        self.strip = W.QWidget()
        row = W.QHBoxLayout(self.strip)
        row.setContentsMargins(0, 0, 0, 0)
        self.keys = Legend(self)
        self.key_area = W.QScrollArea()
        self.key_area.setWidget(self.keys)
        self.overflow = Caption()
        self.overflow.setParent(self.key_area.viewport())
        self.overflow.setStyleSheet("color:#b4cadb")
        self.overflow.hide()
        self.key_area.setFrameShape(W.QFrame.NoFrame)
        self.key_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.key_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.key_area.setFixedHeight(self.fontMetrics().height()+10)
        self.series_btn = tool(row, t("Series", "Series"), t("Visibilidad y resaltado", "Visibility and highlights"),
                               self.show_series, checked=False)
        row.addWidget(self.key_area, 1)
        layout.addWidget(self.strip)
        self.strip.hide()
        self.viewport = W.QScrollArea()
        self.viewport.setFrameShape(W.QFrame.NoFrame)
        self.viewport.setWidgetResizable(True)
        self.viewport.setMinimumWidth(210)
        self.stack = W.QSplitter(Qt.Vertical)
        self.stack.setHandleWidth(7)
        self.stack.setChildrenCollapsible(False)
        self.viewport.setWidget(self.stack)
        self.viewport.viewport().installEventFilter(self)
        self.key_area.viewport().installEventFilter(self)
        layout.addWidget(self.viewport, 1)
        self.split.addWidget(center)
        self.legend = VisibleSeries(self.lang)
        self.legend.setMinimumWidth(250)
        self.legend.visualChanged.connect(self.visual)
        self.legend.focusChanged.connect(self.focus_only)
        self.legend.hovered.connect(self.legend_hover)
        self.split.addWidget(self.legend)
        self.legend.hide()
        self.split.setStretchFactor(1, 1)
        self.split.setSizes((326, 1024, 288))
        self.footer = W.QWidget()
        self.footer.setFixedHeight(max(34, self.fontMetrics().height()+12))
        self.footer.setStyleSheet("background:#142739")
        foot = W.QHBoxLayout(self.footer)
        foot.setContentsMargins(12, 0, 8, 0)
        self.timestamp = W.QLabel()
        self.timestamp.setStyleSheet("color:#54e4cb; font-weight:600")
        self.feedback = Caption()
        foot.addWidget(self.timestamp)
        foot.addSpacing(8)
        foot.addWidget(self.feedback, 1)
        outer.addWidget(self.footer)
        self._labels()
        self.apply_btn.setEnabled(False)

    def _labels(self):
        self.heading.setText(self.t("Configuración", "Configuration"))
        self.discard.setText(self.t("Cancelar", "Cancel"))
        self.apply_btn.setText(self.t("Añadir", "Add") if self._adding else self.t("Aplicar", "Apply"))
        self.series_btn.setText(self.t("Series", "Series"))
        self.legend.set_language(self.lang)
        for button, label in ((self.collapse, self.t("Plegar configuración", "Collapse configuration")),
                              (self.series_btn, self.t("Visibilidad y resaltado", "Visibility and highlights"))):
            button.setToolTip(label)
            button.setAccessibleName(label)

    def eventFilter(self, watched, event):
        if event.type() == C.QEvent.Resize:
            if watched is self.viewport.viewport() and self.panels:
                self._adapt_height()
            elif watched is self.key_area.viewport():
                self._compact_key()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        if not hasattr(self, "_shown"):
            self._shown = True
            self.split.setSizes((255 if self.width() < 1050 else 326, max(210, self.width()-330), 290))

    def toggle_config(self):
        visible = self.left.isHidden()
        if visible and self.width() < 900:
            self.series_btn.setChecked(False)
            self.show_series(False)
        self.left.setVisible(visible)

    def _compact_key(self):
        target = self.key_area.viewport()
        fits = self.keys.width() <= target.width()
        self.keys.setVisible(fits)
        self.overflow.setVisible(not fits)
        if not fits:
            self.overflow.setGeometry(target.rect())
            self.overflow.display(self.t("Consulta las curvas en Series.", "See the Series panel for the curves."))

    def show_series(self, on):
        self.legend.setVisible(on)
        if on and self.width() < 900:
            self.left.hide()
        if on:
            active = self.current
            if active and len(active.entries) < 2:
                target = next((p for p in self.panels if not p.isHidden() and len(p.entries) > 1), active)
                self.activate(target)
            self._legend()

    def options(self):
        return tuple((key, self.t(*name)) for key, name in FAMILIES.items())

    def unavailable(self, key):
        if options(self.caps).get(key):
            return ""
        if key in ("subset", "sensitivity"):
            return self.t("Se necesitan posiciones individuales de trazas y objetos de referencia.",
                          "Individual positions of tracks and reference objects are required.")
        if key in ("aoi", "availability", "contributors"):
            return self.t("No se guardaron edades en esta grabación.", "No ages were recorded.")
        if key == "lifecycle":
            return self.t("Faltan estados o eventos de trazas.", "Missing track states or events.")
        if key in ("gospa", "components"):
            return self.t("GOSPA no se guardó.", "GOSPA was not recorded.")
        return self.t("Faltan publicaciones o asociaciones.", "Missing publications or assignments.")

    def open_recording(self, recording):
        self._clear()
        self._feedback(self.t("Abriendo la grabación…", "Opening recording…"))
        self.jobs.submit(self, self._opened, self.jobs.session.open, path=recording.path,
                         variant=recording.reader.variant, fingerprint=recording.info.fingerprint)

    def _opened(self, infos, error):
        if error or not infos:
            reason = i18n.tr(str(error)) if error else self.t("Sin ejecuciones", "No runs")
            self._feedback(reason)
            self.failed.emit(reason)
            return
        self.set_sources(infos)

    def set_sources(self, infos):
        if self.panels:
            self._clear()
        self.infos = tuple(infos)
        self.scopes = tuple(s for info in infos for s in info.scopes)
        self.caps = set().union(*(i.capabilities for i in infos))
        self.jobs.submit(self, self._supported, source_support, self.jobs.session)

    def _supported(self, support, error):
        if error:
            reason = i18n.tr(str(error))
            self._feedback(reason)
            self.failed.emit(reason)
            return
        self.ends, self.references, self.parameters, self.windows, self.last = support
        available = options(self.infos[0].capabilities)
        scopes = frozenset(self.infos[0].scopes)
        if available["gospa"]:
            self.add(StudySpec("gospa", scopes, mode="individual", statistics=("mean",)))
        if available["aoi"]:
            population = "track" if Capability.TRACK_AGES in self.caps else "original"
            self.add(StudySpec("aoi", scopes, population=population, mode="aggregate", statistics=("mean",)), activate=not self.panels)
        if not self.panels and available["events"]:
            self.add(StudySpec("events", scopes, event_kinds=DEFAULT_PROCESS, mode="individual"))
        if not self.panels:
            self._feedback(self.t("Abre el mapa para consultar la referencia.", "Open the map to inspect the reference."))
        self.ready.emit()

    def interruptions(self, scopes):
        spans = {self.windows.get(s, ()) for s in scopes}
        return next(iter(spans)) if len(spans) == 1 else ()

    def add_metric(self, key, for_figure=False):
        if self.unavailable(key) or not self.scopes:
            self._feedback(self.t("Esta gráfica necesita otra fuente.", "This chart needs another source."))
            return
        if self._adding:
            self.cancel_add()
        current = self.current.spec.query if self.current else StudySpec(scopes=frozenset(self.infos[0].scopes))
        query = StudySpec(key, current.scopes, current.start, current.end, statistics=("mean",),
                          mode="aggregate" if key in ("aoi", "attribution") else "individual")
        if key in ("events", "lifecycle"):
            query = replace(query, metric="events", event_kinds=DEFAULT_LIFE if key == "lifecycle" else DEFAULT_PROCESS)
        elif key == "subset":
            query = replace(query, compare_full=Capability.GOSPA in self.caps)
        elif key == "sensitivity":
            query = replace(query, cutoffs=())  # The editor resolves them from the recorded cutoff.
        if key in ("aoi", "contributors", "availability") and current.metric in ("aoi", "contributors", "availability"):
            query = replace(query, tracks=current.tracks, objects=current.objects, states=current.states,
                            population=current.population, attributes=current.attributes)
        if key == "contributors" and not for_figure:
            panel = self.find_contributors(query)
            if panel:
                self.configure(panel)
                self.reveal(panel)
                return
        self._adding = RecordingGraph(self, PanelSpec(query, style=PlotStyle(time_format=self.time_format),
                                                    linked=self.linked))
        self._adding.setParent(self)
        self._adding.hide()
        self._for_figure = bool(for_figure)
        self._edit(self._adding)
        self.left.show()

    def find_contributors(self, query):
        return next((p for p in self.panels if p.spec.query == query), None)

    def cancel_add(self):
        if not self._adding:
            panel = self.current
            if panel:
                if panel.busy:
                    self.cancel(panel)
                editor = self._editors.pop(panel)
                self.jobs.cancel(editor)
                self.deck.removeWidget(editor)
                editor.deleteLater()
                self._edit(panel)
            return
        target, self._adding = self._adding, None
        self._destroy_panel(target)
        self._edit(self.current)
        if self._for_figure:
            self._for_figure = False
            self.appendRequested.emit(())

    def _insert(self, panel):
        if self.maximum:
            self.maximize(self.maximum)
        sizes = self.stack.sizes()
        heights = [h for p, h in zip(self.panels, sizes) if not p.folded and h > 0]
        self.stack.addWidget(panel)
        panel.show()
        self.panels.append(panel)
        self._adapt_height()
        self.arrange(sizes + [round(median(heights))] if heights else [])

    def add(self, query, *, activate=True, compute=True, template=None):
        spec = template or PanelSpec(query, linked=self.linked, style=PlotStyle(time_format=self.time_format))
        panel = RecordingGraph(self, spec)
        self._insert(panel)
        if activate:
            self.activate(panel)
        if compute:
            self.calculate(panel, query)
        return panel

    def _edit(self, panel):
        self.editor = None
        self._labels()
        self.status.setCurrentWidget(self.pending)
        self.discard.setEnabled(bool(self._adding))
        if not panel:
            self.apply_btn.setEnabled(False)
            self.pending.display("")
            return
        if panel not in self._editors:
            self._editors[panel] = Editor(self, panel, panel is self._adding)
            self.deck.addWidget(self._editors[panel])
        self.editor = self._editors[panel]
        self.deck.setCurrentWidget(self.editor)
        self.changed(self.editor)

    def progress(self, panel, status):
        if (panel is self._adding or panel in self.panels) and panel.busy:
            n, total, _ = status
            panel.progress_counts = n, total
            if self.editor and self.editor.panel is panel:
                self._progress_bar(panel)

    def _progress_bar(self, panel):
        self.progress_bar.display(self.t("Calculando…", "Calculating…"), *panel.progress_counts)
        self.status.setCurrentWidget(self.progress_bar)

    def changed(self, editor):
        if editor is not self.editor:
            return
        self.discard.setEnabled(bool(self._adding or editor.dirty or editor.panel.busy))
        if editor.panel.busy:
            self.apply_btn.setEnabled(False)
            self._progress_bar(editor.panel)
            return
        self.status.setCurrentWidget(self.pending)
        try:
            editor.query()
        except ValueError as error:
            self.apply_btn.setEnabled(False)
            self.pending.display(str(error))
            return
        self.apply_btn.setEnabled(True)
        if editor.dirty and not self._adding:
            message = self.t("● Cambios pendientes", "● Pending changes")
        else:
            message = ""
        self.pending.display(message)

    def activate(self, panel):
        if self.current is panel:
            return
        if self.current:
            self.current.active(False)
            self.current.visual()
        self.current = panel
        panel.active(True)
        if not self._adding:
            self._edit(panel)
        self.legend.reset_filters()
        self._legend()
        C.QTimer.singleShot(0, self, lambda: self.reveal(panel))
        self._read(panel, self._reading)

    def configure(self, panel):
        if self._adding:
            self.cancel_add()
        if self.maximum and self.maximum is not panel:
            self.maximize(self.maximum)
        if panel.folded:
            panel.fold()
        self.activate(panel)
        self.left.show()
        self.editor.verticalScrollBar().setValue(0)
        self.editor.family.setFocus(Qt.OtherFocusReason)

    def maximize(self, panel):
        StudyWindow.maximize(self, panel)
        self._legend()

    def duplicate(self, panel):
        other = self.add(panel.spec.query, compute=False, template=panel.spec, activate=False)
        other.markers = getattr(panel, "markers", False)
        other.shade = getattr(panel, "shade", False)
        other.install(panel.spec, panel.data)
        other.chart.set_range(*panel.chart.time_range)
        other.chart.set_cursor(self._reading)
        self.activate(other)

    def _destroy_panel(self, panel):
        self.jobs.cancel(panel)
        editor = self._editors.pop(panel, None)
        if editor:
            self.jobs.cancel(editor)
            self.deck.removeWidget(editor)
            editor.deleteLater()
        panel.chart.set_link_group(None)
        panel.hide()
        panel.setParent(None)
        panel.deleteLater()

    def remove(self, panel):
        if self.maximum:
            self.maximize(self.maximum)
        self.panels.remove(panel)
        for p in self.panels:
            if p.auxiliary is panel:
                p.auxiliary = None
                if p in self._editors:
                    with C.QSignalBlocker(self._editors[p].count):
                        self._editors[p].count.setChecked(False)
        self._destroy_panel(panel)
        if panel is self.current:
            self.current = None
            if self.panels:
                self.activate(self.panels[0])
            elif not self._adding:
                self._edit(None)
        if not self.panels:
            self._span = None
            self._feedback(self.t("Añade una gráfica para continuar.", "Add a chart to continue."))
        self._legend()
        self.fit()

    def apply(self):
        editor = self.editor
        if not editor:
            return
        try:
            query = editor.query()
        except ValueError:
            self.changed(editor)
            return
        # A preset matching an existing chart selects it. Duplicating a chart
        # deliberately is still available in the header menu.
        if self._adding and not self._for_figure and editor.revision == 0:
            existing = next((p for p in self.panels if p.spec.query == query and p.entries), None)
            if existing:
                self.cancel_add()
                self.configure(existing)
                self.reveal(existing)
                return
        self.calculate(editor.panel, query, fit=True, editor=editor)

    def calculate(self, panel, query, *, fit=False, editor=None):
        panel.busy = True
        panel.pending = query, fit
        panel.progress_counts = 0, None
        is_new = panel is self._adding
        language = self.lang
        if editor:
            revision = editor.revision
            style = replace(panel.spec.style, grid=editor.grid.isChecked(), legend=editor.legend.isChecked())
            name = editor.title.text().strip()
            parts = set(editor.parts.selected())
            contributors = editor.count.isChecked() and query.metric == "aoi"
            show_reduced = editor.reduced.isChecked()
            markers = editor.markers.isChecked()
            shading = editor.shade.isChecked() and not editor.shade.isHidden()
        if self.editor and self.editor.panel is panel:
            self.changed(self.editor)

        def finish(data, error):
            panel.busy = False
            panel.pending = None
            panel.status = ""
            active_editor = self._editors.get(panel)
            dirty = editor and active_editor and active_editor.revision != revision
            if not error and language != self.lang:
                data = localize(data, self.lang)
            if error or not (data.events or data.series) and (is_new or panel.entries):
                reason = i18n.tr(str(error)) if error else data.note
                panel.status = reason or self.t("Sin datos para esta selección.", "No data for this selection.")
                panel.update_caption()
                self._feedback(panel.status)
                if self.editor and self.editor.panel is panel:
                    self.changed(self.editor)
                return
            spec = panel.spec if query.metric == panel.spec.query.metric else PanelSpec(query, linked=panel.spec.linked)
            keys = {s.key for s in data.series} | {e.kind for e in data.events}
            spec = replace(spec, query=query, hidden=spec.hidden & keys, highlighted=spec.highlighted & keys)
            if editor:
                if query.metric == "subset":
                    spec = replace(spec, hidden=frozenset(s.key for s in data.series
                                                         if not show_reduced and s.parameters is not None))
                if query.metric == "components":
                    spec = replace(spec, hidden=frozenset(s.key for s in data.series
                                                         if s.style_key.split("|")[-1] in PARTS.keys()-parts))
                spec = replace(spec, style=replace(style, time_format=self.time_format), title=name)
                panel.markers = markers
                panel.shade = shading
                if not dirty and active_editor:
                    active_editor.dirty = False
                    active_editor.base = query
            panel.install(spec, data)
            if active_editor and not dirty and query.evolution:
                active_editor.refresh()
            if is_new:
                self._adding = None
                self._insert(panel)
                self.activate(panel)
            if editor:
                if contributors:
                    count = replace(query, metric="contributors", mode="individual", evolution=False)
                    if panel.auxiliary not in self.panels:
                        existing = self.find_contributors(count)
                        panel.auxiliary = existing or self.add(count, activate=False)
                        panel.owns_count = not existing
                    elif panel.auxiliary.spec.query != count:
                        if getattr(panel, "owns_count", False):
                            self.calculate(panel.auxiliary, count, fit=True)
                        else:
                            existing = self.find_contributors(count)
                            panel.auxiliary = existing or self.add(count, activate=False)
                            panel.owns_count = not existing
                elif panel.auxiliary in self.panels:
                    if getattr(panel, "owns_count", False):
                        self.remove(panel.auxiliary)
                    else:
                        panel.auxiliary = None
            if self.editor and self.editor.panel is panel:
                self.changed(self.editor)
            self.fit(panel, requested=(query.start, query.end))
            panel.chart.set_cursor(self._reading)
            self._legend()
            self._read(self.current, self._reading)
            if is_new and self._for_figure:
                self._for_figure = False
                self.appendRequested.emit(self.document(panel))
        self.jobs.submit(panel, finish, self.jobs.session.query, query, self.lang)

    def cancel(self, panel):
        StudyWindow.cancel(self, panel)
        self._feedback(panel.status)
        if self.editor:
            self.changed(self.editor)

    def _legend(self):
        for p in self.panels:
            p.update_buttons()
            p.keys.reset((p,))
        visible = [p for p in self.panels if not p.folded and not p.isHidden()]
        signature = visible[0].keys.signature() if visible else ()
        shared = bool(signature) and all(p.keys.signature() == signature for p in visible[1:])
        for p in self.panels:
            p.keys.setVisible(not shared and bool(p.keys.items))
        self.keys.reset(visible[:1] if shared else ())
        self._compact_key()
        show = any(p.keys.items or p.spec.hidden or len(p.entries) > 1 for p in self.panels)
        self.strip.setVisible(show)
        if not show:
            self.series_btn.setChecked(False)
            self.legend.hide()
            self.key_area.show()
        if self.current:
            panel = self.current
            self.legend.set_items(panel.entries, dict(panel.spec.overrides))
            self.legend.set_visual(panel.spec.hidden, panel.spec.highlighted, panel.suppressed(), panel.spec.context_only)

    def visual(self, hidden, highlighted):
        panel = self.current
        panel.spec = replace(panel.spec, hidden=frozenset(hidden), highlighted=frozenset(highlighted))
        panel.visual()
        self._legend()
        self._read(panel, self._reading)

    def set_linked(self, on):
        self.linked = bool(on)
        for panel in self.panels:
            self.link(panel, self.linked)

    def link(self, panel, on):
        panel.spec = replace(panel.spec, linked=on)
        panel.chart.set_link_group(self if on else None)
        with C.QSignalBlocker(panel.link):
            panel.link.setChecked(on)
        panel.link_action.setChecked(on)
        self.fit(panel)

    def set_time_format(self, mode):
        self.time_format = mode
        for panel in self.panels:
            panel.spec = replace(panel.spec, style=replace(panel.spec.style, time_format=mode))
            panel.refresh_style()
        for editor in self._editors.values():
            editor.set_time_format(mode)
        self._read(self.current, self._reading)

    def navigate(self, panel, start, end):
        if panel.spec.linked:
            self._span = start, end
        for other in self.peers(panel):
            other.chart.set_range(start, end)

    def fit(self, panel=None, *, requested=None):
        panel = panel or self.current
        if not panel:
            return
        peers = self.peers(panel)
        bounds = []
        for other in peers:
            q, useful = other.spec.query, other.chart.support()
            if useful or q.start is not None and q.end is not None:
                a, b = useful or (q.start, q.end)
                bounds.append((q.start if q.start is not None else a, q.end if q.end is not None else b))
        if bounds:
            # A bounded recording query also sets the viewport of its linked
            # peers. Otherwise their full support would widen the new tile.
            span = (requested if requested and None not in requested and requested[0] < requested[1]
                    else (min(a for a, _ in bounds), max(b for _, b in bounds)))
            for other in peers:
                other.chart.useful_span = span
            self.navigate(panel, *span)
        else:
            self._feedback(self.t("Sin muestras visibles.", "No visible samples."))

    def whole(self, panel):
        if self.last is not None:
            self.navigate(panel, 0., self.last)

    def pin(self, value):
        """Playback is authoritative. Hover never replaces its stored instant."""
        self._pinned = value
        for panel in self.panels:
            panel.chart.set_cursor(value)
        self._read(self.current, value)

    def inspect(self, panel, time):
        if time is None:
            self.release_cursor()
            return
        for peer in self.peers(panel):
            peer.chart.set_cursor(time)
        self._read(panel, time)

    def select_time(self, time):
        # The transport snaps this request to an actual publication and calls pin.
        self.pin(time)
        self.requestPublication.emit(time)

    def release_cursor(self):
        self.pin(self._pinned)

    def _read(self, panel, value):
        self._reading = value
        self.legend.set_cursor(value)
        if value is None or not panel:
            self.timestamp.setText("")
            self._feedback()
            return
        # A snapped report keeps the recorded sub-millisecond logical time.
        precise = any(p.data.events and next(p.chart._timeline.at(value), None) for p in self.peers(panel))
        self.timestamp.setText(stamp(round(value, 6 if precise else 3), self.time_format, self.lang))
        parts = []
        for item in dict.fromkeys((panel, *self.peers(panel))):
            if item.folded or item.isHidden() or not item.entries:
                continue
            states = report_statuses(item.data, value, self.lang)
            text = next((f"{key}  {state}" for key, state in states), "") if states else item.reading(value)
            if text:
                parts.append(text)
                break
        self._feedback("".join(parts))

    def _feedback(self, message=""):
        self.feedback.display(message)

    def document(self, panel=None):
        items = [panel] if panel is not None else self.panels
        if not items or any(p.busy or not p.entries for p in items):
            raise ValueError(self.t("Espera a que haya datos en las gráficas.", "Wait for the chart data."))
        tiles = []
        for p in items:
            tile = chart_tile(p, p.caption.value)
            start, end = tile.window
            notes = tuple(Annotation("span", x=max(a, start), end=min(b, end))
                          for a, b in p.chart.outages if a < end and b > start)
            tiles.append(replace(tile, annotations=notes))
        return tuple(tiles)

    def compose(self, panel=None):
        self.composeRequested.emit(panel)

    def details(self, panel=None):
        panel = panel or self.current
        if not panel:
            return
        t = self.t
        q = panel.spec.query
        dialog = W.QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle(t("Información de la gráfica", "Chart information"))
        layout = W.QVBoxLayout(dialog)
        text = W.QPlainTextEdit()
        text.setReadOnly(True)
        note = ""
        if panel.chart.reference_end is not None:
            note = t("La simulación terminó. La consola conserva temporalmente las trazas y calcula la edad de sus observaciones.",
                     "The simulation ended. Tracking continues temporarily, including the age of observations.")
        text.setPlainText("\n\n".join(filter(None, (panel.caption.value, panel.data.description,
            panel.data.note, note, describe_query(q, self.scopes, self.lang, compact=True, data=panel.data),
            t("Tiempos de sesión. El origen de una observación, su incorporación y la publicación pueden diferir.",
              "Session times. Observation, incorporation and publication can occur at different times."),
            ))))
        layout.addWidget(text)
        button = W.QPushButton(t("Cerrar", "Close"))
        button.clicked.connect(dialog.close)
        layout.addWidget(button)
        dialog.resize(min(750, self.width()), min(600, self.height()))
        dialog.show()

    def retranslate(self, language):
        if self.lang == language[:2]:
            return
        self.lang = language[:2]
        self._labels()
        for panel in (*self.panels, *((self._adding,) if self._adding else ())):
            panel.retranslate()
            if not panel.busy:
                span = panel.chart.time_range
                panel.install(panel.spec, localize(panel.data, self.lang))
                panel.chart.set_range(*span)
                panel.chart.set_cursor(self._reading)
        for panel, editor in tuple(self._editors.items()):
            self.jobs.cancel(editor)
            self.deck.removeWidget(editor)
            fresh = Editor(self, panel, panel is self._adding, previous=editor)
            self._editors[panel] = fresh
            self.deck.addWidget(fresh)
            editor.deleteLater()
        self._edit(self._adding or self.current)
        self._legend()
        self._read(self.current, self._reading)

    def _clear(self):
        self.jobs.cancel(self)
        for panel in tuple(self.panels):
            self._destroy_panel(panel)
        if self._adding:
            self._destroy_panel(self._adding)
        self.current = self.editor = self.maximum = self._adding = None
        self.panels.clear()
        self.scopes = self.infos = ()
        self._span = self._pinned = self._reading = None
        self._for_figure = False
        self._edit(None)
        self._legend()

    def closeEvent(self, event):
        self._clear()
        super().closeEvent(event)
