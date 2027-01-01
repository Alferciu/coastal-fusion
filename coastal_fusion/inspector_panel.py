"""Compact operational inspection and on-demand technical details."""
from __future__ import annotations

from bisect import bisect_right

from PySide6 import QtCore, QtGui, QtWidgets

from .analysis_controls import format_time
from .element_inspector import ElementInspector
from .i18n import register_translations, tr
from .inspector_fields import _label, _section, _scroll
from .presentation import EPSILON
from .report_details import ReportDetails


register_translations({
    'Summary': 'Resumen',
    'Technical details…': 'Detalle técnico…',
    'Select a track, report or sensor.': 'Selecciona una traza, un informe o un sensor.',
    'Tracking': 'Seguimiento',
    'Reported attributes': 'Atributos comunicados',
    'Contributing sources': 'Fuentes que han contribuido',
    'Uncertainty σ': 'Incertidumbre σ',
    'No associated reports at this instant.': 'No hay informes asociados en este instante.',
    'No reports received at this instant.': 'No hay informes recibidos en este instante.',
    'Track {track}': 'Traza {track}',
    'Observation {observation} · Reception {reception}':
        'Observación {observation} · Recepción {reception}',
    'Report query failed: {error}': 'Error al consultar informes: {error}',
})


class _ReportList(QtWidgets.QListWidget):
    """A wrapped list keeps source, status and clocks visible at narrow widths."""

    class Delegate(QtWidgets.QStyledItemDelegate):
        def sizeHint(self, option, index):
            style = QtWidgets.QStyleOptionViewItem(option)
            self.initStyleOption(style, index)
            width = max(40, self.parent().viewport().width() - 15)
            height = style.fontMetrics.boundingRect(QtCore.QRect(0, 0, width, 2048),
                QtCore.Qt.TextFlag.TextWordWrap, style.text).height()
            return QtCore.QSize(width, height + 10)

    def __init__(self):
        super().__init__()
        self.setItemDelegate(self.Delegate(self))
        self.setWordWrap(True)
        self.setTextElideMode(QtCore.Qt.TextElideMode.ElideNone)
        self.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSpacing(2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.doItemsLayout()


class InspectorPanel(QtWidgets.QWidget):
    """Summary and report history, with diagnostic fields behind one action."""

    field_help_requested = QtCore.Signal(str)
    reports_requested = QtCore.Signal()
    report_selected = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.token = None
        self.revision = 0
        self._technical_rows = ()
        self.technical_dialog = None
        self.technical_fields = None
        self._history_items = {}
        self._history_order = []
        self._history_until = None
        self.setMinimumWidth(210)
        self.setStyleSheet("""
            QLabel[inspector_role="title"] { color: #eef7ff; font-size: 19px; font-weight: bold; }
            QLabel[inspector_role="section"] { color: #a4d5ed; font-weight: bold; margin-top: 6px; }
            QLabel[inspector_role="field"] { color: #a4bdd2; }
            QLabel[inspector_role="status"] { color: #8cdbcc; font-weight: bold; }
            QListWidget { background: #0c1722; border: 1px solid #344e62; selection-color: #eef7ff; }
            QListWidget::item { padding: 3px 4px; }
            QListWidget::item:selected { background: #28536b; }
        """)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        layout.setSpacing(4)
        self.empty = _label(tr('Select a track, report or sensor.'), role='field')
        layout.addWidget(self.empty)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)

        summary = QtWidgets.QWidget()
        summary_layout = QtWidgets.QVBoxLayout(summary)
        summary_layout.setContentsMargins(3, 5, 3, 4)
        summary_layout.setSpacing(5)
        self.title = _label(role='title', selectable=True)
        self.status = _label(role='status')
        self.status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
        self.status.installEventFilter(self)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(self.title, 1)
        header.addWidget(self.status)
        summary_layout.addLayout(header)
        estimate, self.estimate_heading, self.summary_fields = _section('Tracking')
        summary_layout.addWidget(estimate)
        self.attributes, self.attributes_heading, self.attribute_fields = _section('Reported attributes', provenance_inline=False)
        summary_layout.addWidget(self.attributes)
        self.sources_heading = _label(role='section')
        self.sources = _label(selectable=True)
        summary_layout.addWidget(self.sources_heading)
        summary_layout.addWidget(self.sources)
        summary_layout.addStretch(1)
        self.tabs.addTab(_scroll(summary), tr('Summary'))

        report_page = QtWidgets.QWidget()
        report_layout = QtWidgets.QVBoxLayout(report_page)
        report_layout.setContentsMargins(2, 4, 2, 2)
        report_layout.setSpacing(5)
        self.history = _ReportList()
        report_layout.addWidget(self.history, 1)
        self.report_empty = _label(role='field')
        report_layout.addWidget(self.report_empty)
        self.report_detail = ReportDetails()
        self.report_detail.field_help_requested.connect(self.field_help_requested)
        report_layout.addWidget(self.report_detail, 1)
        self.tabs.addTab(report_page, tr('Reports'))

        self.technical_button = QtWidgets.QPushButton()
        self.technical_button.setProperty('dynamic_text', True)
        report_layout.addWidget(self.technical_button, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        self.technical_button.clicked.connect(self.open_technical_details)
        self.tabs.currentChanged.connect(self._view_changed)
        self.history.itemDoubleClicked.connect(self._open_report)
        self._open_current = QtGui.QShortcut(QtGui.QKeySequence('Return'), self.history)
        self._open_current.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._open_current.activated.connect(lambda: self._open_report(self.history.currentItem()))
        self.retranslate()
        self.clear()

    def retranslate(self):
        for widget, title in (
            (self.empty, 'Select a track, report or sensor.'), (self.technical_button, 'Technical details…'),
            (self.estimate_heading, 'Tracking'), (self.attributes_heading, 'Reported attributes'),
            (self.sources_heading, 'Contributing sources'),
        ):
            widget.setText(tr(title))
        self.tabs.setTabText(0, tr('Summary'))
        self.tabs.setTabText(1, tr('Reports'))
        self.history.setAccessibleDescription(tr('Double-click an entry for its details.'))
        self.report_detail.retranslate()
        if self.technical_dialog is not None:
            self.technical_dialog.setWindowTitle(tr('Advanced details'))
            self.technical_fields.retranslate_headers()

    def eventFilter(self, watched, event):
        if (event.type() == QtCore.QEvent.Type.ToolTip
                and QtGui.QGuiApplication.platformName() == 'windows' and QtGui.QAccessible.isActive()):
            if watched.toolTip():
                self.field_help_requested.emit(' '.join(watched.toolTip().splitlines()))
            return True
        return super().eventFilter(watched, event)

    @property
    def in_track_reports(self):
        return bool(self.token and self.token[0] == 'track' and self.tabs.currentIndex() == 1)

    @property
    def in_context_reports(self):
        return bool(self.token and self.token[0] in ('track', 'sensor') and self.tabs.currentIndex() == 1)

    def clear(self):
        if self.token is None and self.tabs.isHidden():
            return
        self.token = None
        self._technical_rows = ()
        self.empty.show()
        self.tabs.hide()
        self.technical_button.hide()
        self._reset_reports()
        if self.technical_dialog is not None:
            self.technical_dialog.hide()
            self.technical_fields.clear()

    def _reset_reports(self):
        self.revision += 1
        self._clear_history()
        self.report_detail.hide()

    def _clear_history(self):
        self.history.clear()
        self._history_items.clear()
        self._history_order.clear()
        self._history_until = None

    def _begin(self, token, view):
        changed = token != self.token
        if changed:
            if self.technical_dialog is not None:
                self.technical_dialog.hide()
            self._reset_reports()
        self.token = token
        self.empty.hide()
        self.tabs.show()
        self.tabs.tabBar().setVisible(token[0] != 'report')
        with QtCore.QSignalBlocker(self.tabs):
            if changed or token[0] == 'report':
                self.tabs.setCurrentIndex(view)

    def present_summary(self, token, title, status, rows, attributes=(), sources='', technical=()):
        history_context = token[0] in ('track', 'sensor')
        self._begin(token, int(history_context and self.in_context_reports))
        self.title.setText(title)
        self.estimate_heading.setText(tr('Tracking' if token[0] == 'track' else 'Details'))
        state, help_text = status
        self.status.setText(state)
        if self.status.property('state_text') != state:
            color = {tr('Prediction'): '#c49ef2', tr('LOST'): '#f2ac75', 'DROP': '#b3c4d2'}.get(state, '#8cdbcc')
            self.status.setStyleSheet(f'color: {color};')
            self.status.setProperty('state_text', state)
        self.status.setVisible(bool(state))
        self.status.setToolTip(help_text)
        label_column = None
        if token[0] == 'track':
            # Keep the same alignment when the selected track has no AIS state.
            labels = [tr('Navigation status')]
            labels.extend(columns[0] for _, columns, _ in (*rows, *attributes))
            metrics = self.fontMetrics()
            label_column = max(self.summary_fields.label_width,
                               max(metrics.horizontalAdvance(label) + 4 for label in labels))
        self.summary_fields.show_rows(rows, self, label_column=label_column)
        self.attributes.setVisible(bool(attributes))
        self.attribute_fields.show_rows(attributes, self, label_column=label_column)
        self.sources_heading.setVisible(bool(sources))
        self.sources.setVisible(bool(sources))
        self.sources.setText(sources)
        if not history_context:
            self.history.hide()
            self.report_detail.hide()
            self.report_empty.hide()
        self.set_technical(technical)

    def present_history(self, entries, *, until, reset=False, message=''):
        bar = self.history.verticalScrollBar()
        scroll = bar.value()
        follow = scroll == bar.maximum()
        changed = False
        if reset:
            self._clear_history()
            follow = True
        # A backward seek removes only reports that were not yet visible.
        if self._history_until is not None and until < self._history_until:
            while self._history_order and self._history_order[-1][0] > until + EPSILON:
                del self._history_items[self._history_order.pop()]
                self.history.takeItem(self.history.count() - 1)
                changed = True
        first = not self._history_order
        sensor_history = self.token[0] == 'sensor'
        role = QtCore.Qt.ItemDataRole.UserRole
        for entry in entries:
            identifier, source, kind, report, state, visible = entry
            item = self._history_items.get(identifier)
            if item is None:
                item = QtWidgets.QListWidgetItem()
                position = bisect_right(self._history_order, identifier)
                self._history_order.insert(position, identifier)
                self.history.insertItem(position, item)
                self._history_items[identifier] = item
            elif item.data(role) == entry:
                continue
            clocks = tr('Observation {observation} · Reception {reception}',
                        observation=format_time(report.observed_at), reception=format_time(report.received_at))
            if sensor_history and visible['track_number']:
                state += ' · ' + tr('Track {track}', track=visible['track_number'])
            item.setText(f'{source} · {kind}\n{clocks}\n{state}')
            item.setData(role, entry)
            changed = True
        if changed:
            if first and self._history_order:
                self.history.setCurrentRow(0)
            self.history.show()
            self.history.doItemsLayout()
            if follow:
                self.history.scrollToBottom()
            else:
                bar.setValue(scroll)
        available = self.history.count() > 0
        self.history.setVisible(available)
        self.report_empty.setVisible(not available or bool(message))
        self.report_empty.setText(message or tr('No reports received at this instant.' if sensor_history
                                                else 'No associated reports at this instant.'))
        self.report_detail.hide()
        self._history_until = until

    def _view_changed(self, index):
        if self.in_context_reports:
            self.reports_requested.emit()

    def _open_report(self, item):
        if item is not None:
            self.report_selected.emit(item.data(QtCore.Qt.ItemDataRole.UserRole))

    def present_report(self, token, title, payload, original, technical=()):
        self._begin(token, 1)
        self.history.hide()
        self.report_empty.hide()
        self.report_detail.show()
        self.report_detail.present(title, payload, original)
        self.set_technical(technical)

    def present_empty_report(self, token, message):
        self._begin(token, 1)
        self.report_detail.hide()
        self.history.hide()
        self.report_empty.setText(message)
        self.report_empty.show()
        self.set_technical(())

    def set_technical(self, rows):
        self._technical_rows = rows
        self.technical_button.setVisible(bool(rows))
        if self.token[0] == 'drop':
            self.tabs.tabBar().setVisible(bool(rows))
        if self.technical_dialog is not None and self.technical_dialog.isVisible():
            self.technical_fields.present(self.token, rows)

    def open_technical_details(self):
        if not self._technical_rows:
            return
        if self.technical_dialog is None:
            self.technical_dialog = QtWidgets.QDialog(self.window())
            self.technical_dialog.resize(630, 400)
            layout = QtWidgets.QVBoxLayout(self.technical_dialog)
            self.technical_fields = ElementInspector()
            self.technical_fields.field_help_requested.connect(self.field_help_requested)
            layout.addWidget(self.technical_fields)
            self.retranslate()
        self.technical_fields.present(self.token, self._technical_rows)
        self.technical_dialog.show()
        self.technical_dialog.raise_()
