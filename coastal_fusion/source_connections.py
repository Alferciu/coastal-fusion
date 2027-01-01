"""Session-local source table presentation; original receiver clocks stay intact."""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .i18n import register_translations, tr
from .presentation_units import reception_instant


register_translations({
    'State': 'Estado',
    'Activity': 'Actividad',
    'Last message': 'Último mensaje',
    'Registration pending': 'Registro pendiente',
    'Registration rejected': 'Registro rechazado',
    'Reports arriving': 'Llegando informes',
    'No recent reports': 'Sin informes recientes',
    'Age: {seconds:.1f} s': 'Antigüedad: {seconds:.1f} s',
    'Age unavailable': 'Antigüedad no disponible',
    'Latest message of any type: registration, status or observation.':
        'Último mensaje de cualquier tipo: registro, estado u observación.',
    'Latest received observation report. Control messages do not update it.':
        'Último informe de observación recibido. Los mensajes de control no lo actualizan.',
    'Reception of the last admitted detection.':
        'Recepción de la última detección admitida.',
    'Transport connection does not imply an accepted SAPIENT registration.':
        'La conexión de transporte no implica un registro SAPIENT aceptado.',
    'Green: connected; brighter pulse: report received; red: disconnected. Silence between reports is normal.':
        'Verde: conectada; pulso más intenso: informe recibido; rojo: desconectada. El silencio entre informes es normal.',
    'Waiting for the next report': 'A la espera del siguiente informe',
    'Registration: {state}': 'Registro: {state}',
    'Latest technical message rejection (format, registration or admission). Cleared by the next valid message.':
        'Último rechazo técnico de mensaje (formato, registro o admisión). Se borra con el siguiente mensaje válido.',
    'No current technical message rejection.': 'Sin rechazo técnico de mensaje vigente.',
    'Restore first-appearance order': 'Restablecer orden de aparición',
})

SOURCE_ID_ROLE = int(QtCore.Qt.ItemDataRole.UserRole) + 20
SORT_ROLE = SOURCE_ID_ROLE + 1
STATE_COLOR_ROLE = SORT_ROLE + 1
STATE_ACTIVE_ROLE = STATE_COLOR_ROLE + 1

CONNECTED_COLOR = '#35956b'
REPORT_COLOR = '#69f2a5'
DISCONNECTED_COLOR = '#e66b73'
STATE_HELP = ('Green: connected; brighter pulse: report received; red: disconnected. '
              'Silence between reports is normal.')
TECHNICAL_ERROR_HELP = ('Latest technical message rejection (format, registration or admission). '
                        'Cleared by the next valid message.')


def _finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError, OverflowError):
        return None


def source_time(row, *, observation=False):
    """One original timestamp supplies both the visible time and ordinary help."""
    prefix = 'last_detection_received' if observation else 'last_received'
    wall, logical = row.get(prefix + '_wall'), row.get(prefix + '_at')
    text, technical = reception_instant(wall, logical)
    wall_value = _finite(wall)
    logical_value = _finite(logical)
    if wall_value is not None and technical.startswith(tr('Local physical reception') + ':'):
        meaning = tr('Local physical reception')
        key = (0, wall_value)
    elif logical_value is not None:
        meaning = tr('Relative session time')
        key = (1, logical_value)
    else:
        meaning, key = tr('No data'), (2, 0.0)
    age = _finite(row.get('observation_age_wall_seconds' if observation else 'age_wall_seconds'))
    short_age = tr('Age unavailable') if age is None else tr('Age: {seconds:.1f} s', seconds=max(0., age))
    return text, meaning + ': ' + text + '\n' + short_age, technical, key


class SourceValueItem(QtWidgets.QTableWidgetItem):
    def __lt__(self, other):
        left, right = self.data(SORT_ROLE), other.data(SORT_ROLE)
        return left < right if left is not None and right is not None else super().__lt__(other)


class SourceStateDelegate(QtWidgets.QStyledItemDelegate):
    """Draw the lamp independently of selected-text palette/stylesheet colors."""
    def paint(self, painter, option, index):
        prepared = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(prepared, index)
        text = prepared.text
        prepared.text = ''
        widget = prepared.widget
        style = widget.style() if widget is not None else QtWidgets.QApplication.style()
        style.drawControl(QtWidgets.QStyle.ControlElement.CE_ItemViewItem, prepared, painter, widget)
        painter.save()
        try:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            lamp = QtCore.QRectF(prepared.rect.left()+7., prepared.rect.center().y()-5., 10., 10.)
            painter.setPen(QtGui.QPen(QtGui.QColor('#0c1722'), 1.))
            painter.setBrush(QtGui.QColor(index.data(STATE_COLOR_ROLE) or DISCONNECTED_COLOR))
            painter.drawEllipse(lamp)
            selected = bool(prepared.state & QtWidgets.QStyle.StateFlag.State_Selected)
            role = QtGui.QPalette.ColorRole.HighlightedText if selected else QtGui.QPalette.ColorRole.Text
            painter.setPen(prepared.palette.color(role))
            painter.setFont(prepared.font)
            text_rect = prepared.rect.adjusted(23, 0, -4, 0)
            visible = prepared.fontMetrics.elidedText(text, QtCore.Qt.TextElideMode.ElideRight, max(0, text_rect.width()))
            painter.drawText(text_rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter, visible)
        finally:
            painter.restore()


class SourceConnectionsTable(QtWidgets.QTableWidget):
    """Sort raw values and keep selection/source actions independent of row index."""
    headers = ['Source', 'Type', 'State', 'Last message',
               'Last report', 'Received', 'Rejected', 'Technical error']
    ACTIVITY_SECONDS = .65

    def __init__(self, parent=None):
        super().__init__(0, len(self.headers), parent)
        self.setHorizontalHeaderLabels([tr(name) for name in self.headers])
        self.setProperty('header_keys', self.headers)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self._rows_by_id = {}
        self._appearance = {}
        self._activity = {}
        self._session = None
        self._sort_column = -1
        self._sort_order = QtCore.Qt.SortOrder.AscendingOrder
        header = self.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.sectionClicked.connect(self._sort_requested)
        for column, width in enumerate((180, 70, 155, 145, 145, 85, 85, 220)):
            self.setColumnWidth(column, width)
        self.setItemDelegateForColumn(2, SourceStateDelegate(self))
        self.horizontalHeaderItem(2).setToolTip(tr(STATE_HELP))
        self.horizontalHeaderItem(3).setToolTip(tr('Latest message of any type: registration, status or observation.'))
        self.horizontalHeaderItem(4).setToolTip(tr('Reception of the last admitted detection.'))
        self.horizontalHeaderItem(7).setToolTip(tr(TECHNICAL_ERROR_HELP))

    def source_at(self, row):
        item = self.item(row, 0) if row >= 0 else None
        return self._rows_by_id.get(item.data(SOURCE_ID_ROLE)) if item is not None else None

    def _sort_requested(self, column):
        if self._sort_column == column:
            self._sort_order = (QtCore.Qt.SortOrder.DescendingOrder
                                if self._sort_order == QtCore.Qt.SortOrder.AscendingOrder
                                else QtCore.Qt.SortOrder.AscendingOrder)
        else:
            self._sort_column = column
            self._sort_order = QtCore.Qt.SortOrder.AscendingOrder
        self.horizontalHeader().setSortIndicatorShown(True)
        self.horizontalHeader().setSortIndicator(column, self._sort_order)
        self.sortItems(column, self._sort_order)

    def restore_appearance_order(self):
        self._sort_column = -1
        self.horizontalHeader().setSortIndicatorShown(False)
        self.set_sources(list(self._rows_by_id.values()), session_id=self._session)

    def set_sources(self, rows, *, session_id=None, wall_now=None, monotonic_now=None):
        wall_now = time.time() if wall_now is None else wall_now
        monotonic_now = time.monotonic() if monotonic_now is None else monotonic_now
        if session_id != self._session:
            self._session = session_id
            self._appearance.clear()
            self._activity.clear()
        selected = {item.data(SOURCE_ID_ROLE) for item in self.selectedItems()}
        current = self.source_at(self.currentRow())
        current_id = current.get('source_id') if current else None
        self._rows_by_id = {row['source_id']: row for row in rows}
        for row in rows:
            self._appearance.setdefault(row['source_id'], len(self._appearance))
        rows = sorted(rows, key=lambda row: self._appearance[row['source_id']])
        self.setUpdatesEnabled(False)
        blocker = QtCore.QSignalBlocker(self)
        try:
            self.setRowCount(len(rows))
            for index, row in enumerate(rows):
                identifier = row['source_id']
                message = source_time(row)
                report = source_time(row, observation=True)
                connected = bool(row.get('connected'))
                connection = tr('Connected' if connected else 'Disconnected')
                registration = tr('Accepted' if row.get('registered') else 'Rejected' if row.get('last_error') else 'Pending')
                if not row.get('registered'):
                    connection += ' · ' + tr('Registration rejected' if row.get('last_error') else 'Registration pending')
                # Use only received detection events. Refreshing a row or a control
                # heartbeat is not activity; rapid reports share one short pulse.
                token = (row.get('messages_received', 0), row.get('last_received_wall'),
                         row.get('last_content'))
                previous = self._activity.get(identifier)
                report_wall = _finite(row.get('last_detection_received_wall'))
                recent = report_wall is not None and 0 <= wall_now - report_wall < self.ACTIVITY_SECONDS
                if previous is not None and previous[0] != token and row.get('last_content') == 'detection_report':
                    pulse_until = monotonic_now + self.ACTIVITY_SECONDS
                else:
                    pulse_until = previous[1] if previous is not None else -math.inf
                self._activity[identifier] = (token, pulse_until)
                bright = connected and (recent or monotonic_now < pulse_until)
                state_help = (tr('Connected') + ' · ' + tr('Reports arriving' if bright else 'Waiting for the next report')
                              if connected else tr('Disconnected'))
                state_help += '\n' + tr('Registration: {state}', state=registration)
                error = tr(row.get('last_error', ''))
                error_help = ((error + '\n') if error else tr('No current technical message rejection.')+'\n') + tr(TECHNICAL_ERROR_HELP)
                values = [row.get('name') or identifier,
                          tr('EO/IR' if row.get('kind') == 'eoir' else row.get('kind', '').upper()),
                          connection, message[0], report[0],
                          row.get('messages_received', 0), row.get('messages_rejected', 0),
                          error]
                for column, value in enumerate(values):
                    text = str(value)
                    item = self.item(index, column)
                    if not isinstance(item, SourceValueItem):
                        item = SourceValueItem()
                        self.setItem(index, column, item)
                    if item.text() != text:
                        item.setText(text)
                    if item.data(SOURCE_ID_ROLE) != identifier:
                        item.setData(SOURCE_ID_ROLE, identifier)
                    key = ((0, int(connected), int(bool(row.get('registered'))), text.casefold()) if column == 2
                           else message[3] if column == 3
                           else report[3] if column == 4 else (0, int(value)) if column in (5, 6)
                           else (0, text.casefold()))
                    sort_key = (*key, self._appearance[identifier])
                    if item.data(SORT_ROLE) != sort_key:
                        item.setData(SORT_ROLE, sort_key)
                    help_text = (state_help if column == 2 else message[1] if column == 3
                                 else report[1] if column == 4 else error_help if column == 7 else text)
                    if item.toolTip() != help_text:
                        item.setToolTip(help_text)
                state_item = self.item(index, 2)
                color = REPORT_COLOR if bright else CONNECTED_COLOR if connected else DISCONNECTED_COLOR
                if state_item.data(STATE_COLOR_ROLE) != color:
                    state_item.setData(STATE_COLOR_ROLE, color)
                if state_item.data(STATE_ACTIVE_ROLE) != bright:
                    state_item.setData(STATE_ACTIVE_ROLE, bright)
                state_item.setData(QtCore.Qt.ItemDataRole.AccessibleTextRole, connection)
                state_item.setData(QtCore.Qt.ItemDataRole.AccessibleDescriptionRole, state_help)
            if self._sort_column >= 0:
                self.sortItems(self._sort_column, self._sort_order)
            self.clearSelection()
            self.setCurrentItem(None)
            for index in range(self.rowCount()):
                identifier = self.item(index, 0).data(SOURCE_ID_ROLE)
                if identifier in selected:
                    for column in range(self.columnCount()):
                        self.item(index, column).setSelected(True)
                if identifier == current_id:
                    self.setCurrentItem(self.item(index, 0), QtCore.QItemSelectionModel.SelectionFlag.NoUpdate)
        finally:
            del blocker
            self.setUpdatesEnabled(True)
        self._refresh_reception_tooltip()

    def _refresh_reception_tooltip(self):
        # An already-open native tooltip is a snapshot, not a live item binding.
        # Refresh only this table's currently hovered reception field.
        if not self.isVisible() or not self.window().isActiveWindow() or not QtWidgets.QToolTip.isVisible():
            return
        position = QtGui.QCursor.pos()
        index = self.indexAt(self.viewport().mapFromGlobal(position))
        if not index.isValid() or index.column() not in (3, 4):
            return
        text = self.item(index.row(), index.column()).toolTip()
        if text != QtWidgets.QToolTip.text():
            QtWidgets.QToolTip.showText(position, text, self.viewport(), self.visualRect(index))
