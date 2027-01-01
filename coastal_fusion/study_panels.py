"""Panel geometry and purely visual operations for the scientific workspace."""
from PySide6 import QtCore, QtWidgets as W

from .study_chart import StudyChart
from .study_controls import METRICS
from .study_events import EVENTS
from .study_models import PanelData, Series
from .study_names import scope_labels

Qt = QtCore.Qt

STYLE = """
QWidget {background:#111e2b; color:#e0edf7; font:13px 'Segoe UI'}
QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {
    background:#0b1824; border:1px solid #406078; border-radius:4px; padding:5px 6px;
    selection-background-color:#285a79}
QWidget#study {background:#0b1520}
QWidget#head {background:#1b3245; border-left:3px solid #304f65}
QWidget#head[active=true] {background:#204259; border-left:3px solid #5ae0cc}
QLabel {background:transparent}
QLabel#studyHint {color:#bed5e6}
QLabel#studySection, QToolButton#studySection {background:#1e394d; color:#e6f4ff; padding:6px 7px;
    text-align:left; font-size:14px; font-weight:600; border:0; border-radius:3px}
QToolButton#studySection:hover {background:#2c536c}
QLabel#headline {color:#f3f9ff; font-size:15px; font-weight:600}
QLabel#number {color:#71efda; font-size:15px; font-weight:600}
QLabel#warning {color:#ffcf80; padding:3px 8px}
QPushButton, QToolButton {background:#203c51; border:1px solid #476781; padding:5px 8px; border-radius:4px}
QToolButton {padding:4px 7px; font-weight:600}
QToolButton[symbol=true] {font:16px 'Segoe UI Symbol'; padding:2px 6px; min-width:15px}
QToolButton::menu-indicator {image:none}
QPushButton#primary, QToolButton:checked {background:#225774; border-color:#4585a6; color:#effaff}
QPushButton:hover, QToolButton:hover, QPushButton#primary:hover {background:#32617d}
QPushButton:disabled, QToolButton:disabled {background:#142637; border-color:#263e51; color:#7f9aae}
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus {border:1px solid #66cafa}
QToolTip {color:#eff9ff; background:#1d384b; border:1px solid #52758d; padding:5px}
QCheckBox {spacing:6px; padding:2px 0}
QTabWidget::pane {border:0}
QTabBar::tab {padding:8px 11px; font-weight:600; background:#162939; color:#c6deed; border-bottom:2px solid #243b4c}
QTabBar::tab:selected {background:#1f3b50; color:#f1faff; border-bottom:2px solid #56d4ca}
QSplitter::handle {background:#233e51}
QSplitter::handle:hover {background:#4188a7}
QScrollBar:vertical {background:#102131; width:12px; margin:0}
QScrollBar:horizontal {background:#102131; height:12px; margin:0}
QScrollBar::handle {background:#40617a; min-height:22px; min-width:22px; border-radius:3px}
QScrollBar::add-line, QScrollBar::sub-line {height:0;width:0}
QScrollBar::add-page, QScrollBar::sub-page {background:transparent}
QMenu {background:#152c3e; border:1px solid #3b5f77}
QMenu::item {padding:6px 16px}
QMenu::item:selected {background:#2b5672}
"""


def bar():
    widget = W.QWidget()
    widget.setObjectName("head")
    layout = W.QHBoxLayout(widget)
    layout.setContentsMargins(9, 5, 6, 5)
    layout.setSpacing(6)
    return widget


def tool(layout, label, tip, action=None, *, checked=None):
    item = W.QToolButton()
    item.setProperty("symbol", len(label) == 1)
    item.setText(label)
    item.setToolTip(tip)
    item.setAccessibleName(tip)
    item.setAutoRaise(False)
    if checked is not None:
        item.setCheckable(True)
        item.setChecked(checked)
    if action is not None:
        item.clicked.connect(action)
    layout.addWidget(item)
    return item


class QueryProgress(W.QProgressBar):
    """Sidebar indicator. Counts are worker checkpoints, including large file sizes."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Ignored)
        self.setStyleSheet("QProgressBar{border:0;background:#142739;text-align:center;color:white}"
                           "QProgressBar::chunk{background:#166a68}")

    def display(self, label, completed=0, total=None):
        if total and completed is not None and 0 <= completed <= total:
            label += f"  {completed}/{total}"
            # Keep large byte counts out of Qt's signed 32-bit range.
            self.setRange(0, 1000)
            self.setValue(round(1000 * completed / total))
        else:
            self.setRange(0, 0)
        self.setFormat(label)
        self.setAccessibleName(label)
        self.setToolTip(label)


class Caption(W.QLabel):
    """Elide metadata only in the compact bar. Keep all of it accessible."""

    def __init__(self, name="studyHint"):
        super().__init__()
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        self.value = ""

    def display(self, text):
        self.value = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._fit()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(self.value, Qt.TextElideMode.ElideRight,
                                                   max(1, self.contentsRect().width()-2)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class Side(W.QWidget):
    def __init__(self, title, child, t, parent=None):
        super().__init__(parent)
        self.child = child
        self.folded = False
        self.expanded = 318
        self.title = title
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.header = bar()
        self.label = W.QLabel(title)
        self.label.setObjectName("headline")
        self.header.layout().addWidget(self.label, 1)
        self.collapse = tool(self.header.layout(), "−", t("Plegar", "Collapse"), self.fold)
        self.close_btn = tool(self.header.layout(), "×", t("Ocultar", "Hide"))
        layout.addWidget(self.header)
        layout.addWidget(child, 1)
        self.rail = W.QToolButton()
        self.rail.setText("＋")
        self.rail.setToolTip(title)
        self.rail.clicked.connect(self.fold)
        self.rail.hide()
        layout.addWidget(self.rail, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.setMinimumWidth(254)

    def fold(self):
        splitter = self.parentWidget()
        sizes = splitter.sizes()
        index = splitter.indexOf(self)
        self.folded = not self.folded
        self.header.setVisible(not self.folded)
        self.child.setVisible(not self.folded)
        self.rail.setVisible(self.folded)
        if self.folded:
            self.expanded = sizes[index]
            self.setFixedWidth(36)
            sizes[index] = 36
        else:
            self.setMaximumWidth(16777215)
            self.setMinimumWidth(254)
            sizes[index] = self.expanded
        sizes[1] = max(170, splitter.width() - sizes[0] - sizes[2] - 2*splitter.handleWidth())
        splitter.setSizes(sizes)


class Graph(W.QWidget):
    """Individual panel. The chart owns drawing, the window owns synchronization."""

    chart_type = StudyChart

    def __init__(self, owner, spec):
        super().__init__()
        self.owner = owner
        self.spec = spec
        self.data = PanelData()
        self.entries = ()
        self.folded = False
        self.busy = False
        self.pending = None
        self.editor_draft = None
        self.individuals = self.bands = frozenset()
        self.interval_summary = False
        self._drag = None
        self.status = ""
        self._height = 220
        t = owner.t
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = bar()
        head = self.header.layout()
        self.ordinal = W.QLabel()
        self.ordinal.setObjectName("number")
        head.addWidget(self.ordinal)
        self.caption = Caption("headline")
        self.caption.setCursor(Qt.CursorShape.OpenHandCursor)
        self.caption.installEventFilter(self)
        titles = W.QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.caption)
        self.subtitle = Caption()
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.stop = tool(head, "■", t("Cancelar consulta", "Cancel query"), lambda: owner.cancel(self))
        self.stop.hide()
        self.link = tool(head, t("Vincular", "Link"), t("Compartir tiempo y cursor", "Share time and cursor"),
                         lambda on: owner.link(self, on), checked=spec.linked)
        self.fold_btn = tool(head, "−", t("Plegar o desplegar", "Collapse or expand"), self.fold)
        self.max_btn = tool(head, "□", t("Maximizar o restaurar", "Maximise or restore"), lambda: owner.maximize(self))
        self.extra = tool(head, "⋯", t("Opciones del panel", "Panel options"))
        menu = W.QMenu(self.extra)
        for label, fn in (
            (t("Configurar", "Configure"), lambda: owner.configure(self)),
            (t("Añadir a figura…", "Add to figure…"), lambda: owner.compose(self)),
            (t("Duplicar", "Duplicate"), lambda: owner.duplicate(self)),
            (t("Subir", "Move up"), lambda: owner.move_panel(self, -1)),
            (t("Bajar", "Move down"), lambda: owner.move_panel(self, 1)),
            (t("Ajustar vista", "Fit view"), lambda: owner.fit(self)),
            (t("Detalles del cálculo", "Calculation details"), lambda: owner.details(self)),
            (t("Eliminar panel", "Remove panel"), lambda: owner.remove(self))):
            menu.addAction(label, fn)
        self.extra.setMenu(menu)
        self.extra.setPopupMode(W.QToolButton.ToolButtonPopupMode.InstantPopup)
        layout.addWidget(self.header)
        self.message = Caption("warning")
        self.message.hide()
        layout.addWidget(self.message)
        self.chart = self.chart_type(owner.lang)
        self.chart.setMinimumHeight(132)
        layout.addWidget(self.chart, 1)
        self.chart.set_link_group(owner if spec.linked else None)
        self.chart.activated.connect(lambda: owner.activate(self))
        self.chart.rangeChanged.connect(lambda l, r: owner.navigate(self, l, r))
        self.chart.cursorMoved.connect(lambda x: owner.inspect(self, x))
        self.chart.hovered.connect(lambda key: owner.focus_key(self, key))
        self.chart.toggleHighlight.connect(lambda key: owner.toggle(self, key))
        self.update_caption()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QtCore.QEvent.Type.MouseButtonPress:
            self.owner.activate(self)
            self._drag = event.globalPosition().toPoint()
        elif kind == QtCore.QEvent.Type.MouseButtonRelease and self._drag is not None:
            pos = event.globalPosition().toPoint()
            if (self._drag - pos).manhattanLength() > W.QApplication.startDragDistance():
                for index, panel in enumerate(self.owner.panels):
                    if panel.isVisible() and panel.rect().contains(panel.mapFromGlobal(pos)):
                        self.owner.move_panel(self, index - self.owner.panels.index(self))
                        break
            self._drag = None
        elif kind == QtCore.QEvent.Type.MouseButtonDblClick:
            self.owner.maximize(self)
        return super().eventFilter(watched, event)

    def fold(self):
        if self.owner.maximum is not None:
            self.owner.maximize(self.owner.maximum)
        self.folded = not self.folded
        self.fold_btn.setText("+" if self.folded else "−")
        self.chart.setVisible(not self.folded)
        self.subtitle.setVisible(not self.folded and bool(self.subtitle.value))
        self.message.setVisible(bool(self.message.value) and not self.folded)
        if self.folded:
            self._height = self.height()
            self.setFixedHeight(self.header.sizeHint().height())
        else:
            self.setMaximumHeight(16777215)
            self.setMinimumHeight(0)
            sizes = self.owner.stack.sizes()
            sizes[self.owner.stack.indexOf(self)] = self._height
            self.owner.stack.setSizes(sizes)

    def update_caption(self):
        t = self.owner.t
        q = self.spec.query
        title = self.spec.title or t(*METRICS[q.metric])
        if self.data.unit and self.spec.style.show_unit:
            unit = self.spec.style.age_unit if self.data.unit == "s" and q.metric != "events" else self.data.unit
            unit = {"count": t("n.º", "count"), "fraction": "%"}.get(unit, unit)
            title += f" ({unit})"
        scope = next(iter(q.scopes)) if q.scopes and len(q.scopes) == 1 else None
        variant = ""
        if scope:
            variant = scope_labels((scope,), self.owner.lang, metadata=self.owner.editor.metadata)[scope]
        elif q.scopes:
            title += f"   ·   {len(q.scopes)} " + t("ejecuciones", "runs")
        self.caption.display(title)
        label = "   |   ".join(filter(None, (self.data.description, variant)))
        self.subtitle.display(label)
        self.subtitle.setVisible(not self.folded and bool(label))
        self.caption.setToolTip("\n".join(filter(None, (title, label, repr(scope) if scope else ""))))
        self.message.display(self.status or self.data.note)
        self.message.setVisible(bool(self.message.value) and not self.folded)
        self.stop.setVisible(self.busy)

    def active(self, on):
        self.header.setProperty("active", on)
        self.header.style().unpolish(self.header)
        self.header.style().polish(self.header)
        self.header.update()

    def install(self, spec, data):
        self.spec, self.data = spec, data
        kinds = dict.fromkeys(e.kind for e in data.events)
        self.entries = data.series or tuple(
            Series(key, self.owner.t(*EVENTS[key]), "", (), (), "event") for key in EVENTS if key in kinds)
        self.individuals = frozenset(s.key for s in data.series if s.kind == "individual")
        self.bands = frozenset(s.key for s in data.series if s.kind in {"band", "ci"})
        self.by_key = {s.key: s for s in data.series}
        self.primary = tuple(s for s in data.series if s.kind != "individual" or s.reference)
        self.interval_summary = any(s.interval for s in self.primary)
        self.chart.set_data(data)
        self.status = ""
        self.busy = False
        self.pending = None
        self.refresh_style()

    def refresh_style(self):
        self.chart.set_style(self.spec.style, dict(self.spec.overrides))
        self.visual()
        self.update_caption()

    def suppressed(self):
        hidden = self.individuals - self.spec.highlighted if self.spec.context_only else frozenset()
        return hidden if self.spec.style.bands else hidden | self.bands

    def visual(self, hover=""):
        self.chart.set_visual(self.spec.hidden | self.suppressed(), self.spec.highlighted, hover)
