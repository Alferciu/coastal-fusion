"""Structured, read-only rendering of an individual recorded report."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .analysis_controls import format_time
from .element_inspector import inspector_row
from .i18n import register_translations, tr
from .inspector_fields import _label, _scroll, _section
from .sapient_measurement import original_sapient_measurement


register_translations({
    'Original SAPIENT fields': 'Campos originales SAPIENT',
    'View original message…': 'Ver mensaje original…',
    'Original SAPIENT message': 'Mensaje SAPIENT original',
    'Measurement type': 'Tipo de medida',
    'Coordinate system': 'Sistema de coordenadas',
    'Datum': 'Datum',
    'Azimuth': 'Acimut',
    'Elevation': 'Elevación',
    'Range': 'Alcance',
    'Azimuth error': 'Error de acimut',
    'Elevation error': 'Error de elevación',
    'Range error': 'Error de alcance',
    'Report detail': 'Detalle del informe',
    'Reception and processing': 'Recepción y procesamiento',
    'Converted by Coastal Fusion': 'Conversión de Coastal Fusion',
    'Local position (E, N)': 'Posición local (E, N)',
    'Bearing from east': 'Dirección desde el este',
    'Double-click an entry for its details.': 'Haz doble clic en un informe para ver su detalle.',
    'Duplicate reception': 'Recepción duplicada',
})

_COMPONENT_LABELS = {
    'azimuth': 'Azimuth', 'elevation': 'Elevation', 'range': 'Range',
    'azimuth_error': 'Azimuth error', 'elevation_error': 'Elevation error', 'range_error': 'Range error',
    'x': 'X', 'y': 'Y', 'z': 'Z',
}


def report_status_label(projected):
    status = projected['status']
    if status == 'incorporated' and projected['track_number'] is None:
        status = 'Processed without track association'
    if status == 'duplicate' and projected['kind'] != 'ais':
        status = 'Duplicate reception'
    return tr(status)


def report_fields(projected, original=None):
    """Keep verbatim protocol fields, processing metadata and derived geometry distinct."""
    original = original if original is not None else original_sapient_measurement(projected)
    if original['available']:
        sapient = [inspector_row('measurement_type', tr('Measurement type'), original['measurement_type'])]
        for field, value, unit in original['components']:
            label = tr(_COMPONENT_LABELS.get(field, field))
            formatted = f'{value!r} {unit}' if unit else repr(value)
            sapient.append(inspector_row(field, label, formatted, tooltip=field))
        for field, label in (('coordinate_system', 'Coordinate system'), ('datum', 'Datum'),
                             ('utm_zone', 'UTM zone'), ('identity', 'MMSI')):
            value = original[field]
            if value is not None:
                sapient.append(inspector_row(field, tr(label), str(value)))
        for index, classification in enumerate(original['classifications']):
            value = classification['type']
            if value:
                confidence = classification['confidence']
                display = f'{tr(value)} · {confidence:g}' if confidence is not None else tr(value)
                sapient.append(inspector_row(f'classification-{index}', tr('Classification'), display))
    else:
        sapient = [inspector_row('unavailable', tr('Measurement type'), tr(original['reason']))]

    processing = [inspector_row('status', tr('Status'), report_status_label(projected))]
    for field, label, hint in (
            ('observed_at', 'Observation', 'The time the sensor observed the measurement.'),
            ('received_at', 'Reception', 'The logical reception time recorded by the Console.'),
            ('incorporated_at', 'Incorporation', 'The processing time at which this report was used.'),
            ('decision_at', 'Decision', 'When the Console resolved the report.')):
        when = projected.get(field)
        if when is not None and (field != 'decision_at' or when != projected.get('incorporated_at')):
            processing.append(inspector_row(field, tr(label), format_time(when), tooltip=tr(hint)))
    if projected['track_number'] is not None:
        processing.append(inspector_row('track', tr('Track'), projected['track_number']))
    if projected['reason']:
        processing.append(inspector_row('reason', tr('Reason'), tr(projected['reason'])))

    values, kind = projected['values'], projected['kind']
    converted = []
    if kind == 'ais' and len(values) >= 2:
        converted.append(inspector_row('local_position', tr('Local position (E, N)'),
                         f'{values[0]:.3f}, {values[1]:.3f} m'))
    elif kind in ('radar', 'eoir') and values:
        converted.append(inspector_row('decoded_bearing', tr('Bearing from east'), f'{values[0]:.6g} rad'))
    return sapient, processing, converted


class ReportDetails(QtWidgets.QWidget):
    """One view for both map selections and individual entries from report lists."""

    field_help_requested = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        body = QtWidgets.QWidget()
        body.setStyleSheet('QLabel[inspector_role="section"] {font-weight: bold; color: #a4d5ed;}'
                           'QLabel[inspector_role="field"] {color: #a4bdd2;}')
        details = QtWidgets.QVBoxLayout(body)
        details.setContentsMargins(3, 5, 3, 5)
        details.setSpacing(12)
        details.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.title = _label(selectable=True)
        self.title.setStyleSheet('font-weight: bold;')
        details.addWidget(self.title)
        self.sections = []
        for title in ('Original SAPIENT fields', 'Reception and processing', 'Converted by Coastal Fusion'):
            group, heading, fields = _section(title, label_width=190)
            self.sections.append((title, group, heading, fields))
            details.addWidget(group)
        self.original_fields, self.processing_fields, self.converted_fields = (item[3] for item in self.sections)
        layout.addWidget(_scroll(body), 1)
        self.raw_button = QtWidgets.QPushButton()
        self.raw_button.setProperty('dynamic_text', True)
        self.raw_button.clicked.connect(self.open_raw_message)
        layout.addWidget(self.raw_button, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        self.raw_message = ''
        self.raw_dialog = None
        self.retranslate()

    def retranslate(self):
        for title, _, heading, _ in self.sections:
            heading.setText(tr(title))
        self.raw_button.setText(tr('View original message…'))

    def eventFilter(self, watched, event):
        if (event.type() == QtCore.QEvent.Type.ToolTip
                and QtGui.QGuiApplication.platformName() == 'windows' and QtGui.QAccessible.isActive()):
            if watched.toolTip():
                self.field_help_requested.emit(' '.join(watched.toolTip().splitlines()))
            return True
        return super().eventFilter(watched, event)

    def present(self, title, payload, original=None):
        self.title.setText(title)
        for rows, (_, group, _, fields) in zip(report_fields(payload, original), self.sections):
            fields.show_rows(rows, self)
            group.setVisible(bool(rows))
        self.raw_message = payload.get('message_text') or ''
        self.raw_button.setVisible(bool(self.raw_message))
        self.retranslate()

    def open_raw_message(self):
        if not self.raw_message:
            return
        if self.raw_dialog is not None and self.raw_dialog.isVisible():
            self.raw_dialog.raise_()
            return
        dialog = QtWidgets.QDialog(self.window())
        dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(tr('Original SAPIENT message'))
        dialog.resize(640, 450)
        layout = QtWidgets.QVBoxLayout(dialog)
        view = QtWidgets.QPlainTextEdit(self.raw_message)
        view.setObjectName('originalSapientText')
        view.setReadOnly(True)
        view.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(view)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setText(tr('Close'))
        close.rejected.connect(dialog.close)
        layout.addWidget(close)
        self.raw_dialog = dialog
        dialog.destroyed.connect(self._raw_closed)
        dialog.show()

    def _raw_closed(self, *_):
        self.raw_dialog = None


def open_report_detail(parent, title, payload, original=None, field_help=None):
    """Open a fixed report detail independently of newer arrivals or cursor movement."""
    dialog = QtWidgets.QDialog(parent)
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(tr('Report detail'))
    dialog.resize(560, 520)
    layout = QtWidgets.QVBoxLayout(dialog)
    details = ReportDetails(dialog)
    if field_help is not None:
        details.field_help_requested.connect(field_help)
    details.present(title, payload, original)
    layout.addWidget(details)
    dialog.show()
    return dialog
