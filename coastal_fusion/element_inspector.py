"""Incremental contextual inspection, preserving the user's tree navigation."""
import math

from PySide6 import QtCore, QtGui, QtWidgets
from .analysis_controls import TimeText, format_age, format_time
from .i18n import language, register_translations, tr
from .maintenance import AIS_INTERVALS_BEFORE_LOST, EPSILON, maintenance_phase
from .plot_readout import ordinary_number


register_translations({
    'Inspector':'Inspector', 'Advanced details':'Detalle avanzado',
    'Sources':'Fuentes', 'Source history':'Historial de fuentes',
    'Last observation':'Última observación', 'Reported measurement':'Medida comunicada',
    'Calculated geometry':'Geometría calculada', 'Reference instant':'Instante de referencia',
    'Sensor':'Sensor', 'Radar report':'Informe radar', 'AIS report':'Informe AIS',
    'EO/IR observation':'Observación EO/IR', 'ENU origin':'Origen ENU',
    'Calculated distance':'Distancia calculada', 'Calculated bearing':'Demora calculada',
    'Observation':'Observación', 'Reception':'Recepción', 'Incorporation':'Incorporación',
    'The time the sensor observed the measurement.':'Instante en que el sensor tomó la medida.',
    'The logical reception time recorded by the Console.':'Instante lógico de recepción registrado por la Consola.',
    'The processing time at which this report was used.':'Instante de procesamiento en que se utilizó el informe.',
    'The cycle that resolved the report without associating it with a track.':
        'Ciclo que resolvió el informe sin asociarlo a una traza.',
    'Processing cycle':'Ciclo de procesamiento',
    'Processed without track association':'Procesado sin asociación a traza',
    'Time at which this estimate was published.':'Instante en que se publicó esta estimación.',
    'Age since the last valid radar or AIS position observation, in seconds.':'Segundos desde la última observación válida de posición por radar o AIS.',
    'Updated means an expected radar or AIS contribution is still within its window. The estimate can be projected and its age still increases.':
        'Actualizada indica que al menos un apoyo radar o AIS sigue dentro de su plazo esperado. La estimación puede estar proyectada y su antigüedad sigue aumentando.',
    'No new position observation incorporated in time. The published position is projected.':
        'Sin nueva observación de posición incorporada en plazo. La posición publicada está proyectada.',
    'Recoverable phase. The projected position is still published. A compatible, admissible position report received in full by the deadline can recover the same track number.':
        'Fase recuperable. La posición proyectada sigue publicándose. Un informe de posición compatible y admisible recibido completo dentro del plazo puede recuperar el mismo número de traza.',
    'Horizontal σ (major axis)': 'σ horizontal (eje mayor)',
    'Standard deviation along the major axis of the published East/North position covariance, in metres. It describes the spread estimated by the filter.':
        'Desviación típica del eje mayor de la covarianza de posición Este/Norte publicada, en metros. Describe la dispersión estimada por el filtro.',
    'Identity reported by AIS. Age starts at the observation that supplied this MMSI, which can remain visible after AIS position support has expired.':
        'Identidad comunicada por AIS. Su antigüedad parte de la observación que aportó este MMSI, que puede seguir visible tras vencer el apoyo de posición AIS.',
    'Category reported by EO/IR. Age starts at the observation that supplied this class.':'Categoría comunicada por EO/IR. Su antigüedad parte de la observación que aportó esta clase.',
    'State propagated to the publication time without adding a measurement.':'Estado propagado al instante de publicación sin añadir una medida.',
    'Track maintenance': 'Mantenimiento de la traza',
    'AIS cadence': 'Cadencia AIS',
    'Not determined': 'No determinada',
    'Estimated cadence': 'Estimada', 'Reported cadence': 'Comunicada', 'Fixed cadence': 'Fija',
    'Estimated interval': 'Estimado', 'Reported interval': 'Comunicado', 'Fixed interval': 'Fijo',
    'Provenance unavailable': 'Procedencia no disponible',
    'Effective interval from the recorded kinematic support.': 'Intervalo utilizado por el apoyo cinemático registrado.',
    'Estimated from the information available to the tracker.': 'Estimada con los datos disponibles para el seguimiento.',
    'The report declared a fixed interval of {period} s.': 'El informe comunicó un intervalo fijo de {period} s.',
    'Fixed interval from the receiver context.': 'Intervalo fijo del contexto del receptor.',
    'Expected interval': 'Intervalo esperado',
    'Radar sweep period': 'Periodo de barrido',
    'Applies from the last position observation of this source.': 'Se aplica desde la última observación de posición de esta fuente.',
    'Rule': 'Regla',
    '{prediction}/{lost}/{drop} sweeps': '{prediction}/{lost}/{drop} barridos',
    'Thresholds for Prediction, LOST and DROP, in that order.': 'Umbrales de Predicción, LOST y DROP, en ese orden.',
    'Prediction after 1 interval. LOST at {count} intervals (k={count}).':
        'Predicción tras 1 intervalo. LOST a los {count} intervalos (k={count}).',
    'LOST gives {seconds} s for complete receipt. A compatible, admissible report can be incorporated later.':
        'LOST da {seconds} s para recibir el informe completo. Un informe compatible y admisible puede incorporarse después.',
    'Recorded thresholds': 'Umbrales registrados',
    'This recording uses different AIS maintenance timings. The rows below show its original deadlines.':
        'Esta grabación usa otros plazos de mantenimiento AIS. Las filas siguientes muestran sus límites originales.',
    'Fallback': 'Respaldo',
    'After {time}': 'Tras {time}', 'From {time}': 'Desde {time}', 'Deadline {time}': 'Límite {time}',
    'Next change': 'Próximo cambio',
    'Next support change': 'Próximo cambio del apoyo',
    '{phase} · {time} · {seconds} s left': '{phase} · {time} · quedan {seconds} s',
    '· {seconds} s projected': '· {seconds} s previstos',
    'Recorded times and projected durations if the current supports remain unchanged.':
        'Instantes registrados y duraciones previstas si se mantienen los apoyos actuales.',
    'The deadline is inclusive. DROP is instantaneous.':
        'El límite es inclusivo. DROP es instantáneo.',
    'Track forecast across its supports. Remaining time is measured from the selected publication. A new measurement can move the deadline.':
        'Previsión de la traza con sus apoyos. El tiempo restante parte de la publicación consultada. Una nueva medida puede cambiar el plazo.',
    'Forecast for this source only. Remaining time is measured from the selected publication. An incorporated measurement can move the deadline.':
        'Previsión de esta fuente. El tiempo restante parte de la publicación consultada. Una medida incorporada puede cambiar el plazo.',
    'State of this source’s kinematic support. The track also depends on its other supports.':
        'Estado del apoyo cinemático de esta fuente. La traza también depende de sus otros apoyos.',
    'No classification reported': 'No comunicada',
    'Classification observation': 'Observación de la clasificación',
    'Source that supplied the data or determines the deadline.':
        'Fuente que aportó el dato o determina el plazo.',
    'Age of information at the selected publication, measured from the observation that supplied the value.':
        'Antigüedad de la información en la publicación consultada, desde la observación que aportó el dato.',
    'Latest recorded reception of a contribution from this source.':
        'Última recepción registrada de una aportación de esta fuente.',
    'Latest incorporation of a contribution from this source.':
        'Última incorporación de una aportación de esta fuente.',
    'DROP marker': 'Marca DROP',
    'Time the grey X remains visible after logical deletion.':
        'Tiempo que permanece visible la X gris tras la eliminación lógica.',
    'Internal tracking fields': 'Variables del seguimiento',
    'Published estimated state (East, East speed, North, North speed), in m and m/s.':
        'Estado estimado en la publicación (este, velocidad este, norte, velocidad norte), en m y m/s.',
    'Covariance matrix of that published state. Entries use the products of the units of the corresponding components.':
        'Covarianza del estado publicado. Cada entrada combina las unidades de las dos componentes correspondientes.',
    'Time of the internal filter state before projection to the publication, in session seconds.':
        'Instante del estado interno antes de proyectarlo a la publicación, en segundos de sesión.',
    'Number of distinct observation times used for kinematic updates. Counts toward confirmation.':
        'Número de instantes de observación distintos con actualizaciones cinemáticas. Se utiliza para confirmar la traza.',
    'Origin of the latest incorporated kinematic observation, in session seconds.':
        'Origen de la última observación cinemática incorporada, en segundos de sesión.',
    'Seconds from the last kinematic observation to the publication.':
        'Segundos entre la última observación cinemática y la publicación.',
    'Seconds from the observation that supplied the AIS identity to the publication.':
        'Segundos entre la observación que aportó la identidad AIS y la publicación.',
    'Seconds from the observation that supplied the EO/IR class to the publication.':
        'Segundos entre la observación que aportó la clase EO/IR y la publicación.',
    'Recorded identifiers of sources that have contributed to the track.':
        'Identificadores registrados de las fuentes que han aportado datos a la traza.',
    'Sensors and maintenance':'Sensores y mantenimiento', 'Movement':'Movimiento',
    'Last position update':'Última medida', 'Projected position':'Posición proyectada', 'Publication':'Publicación',
    'The track was deleted. A later report requires a new initiation.':
        'La traza se eliminó. Un informe posterior requiere una nueva iniciación.',
    'Historical contribution':'Aportación histórica', 'Deletion':'Eliminación',
    'The receiver uses finite fallback deadlines when the period is unavailable.':
        'La Consola aplica plazos de respaldo finitos cuando no dispone del periodo.',
    'Reported AIS equipment class. The class is independent of vessel classification and navigation status.':
        'Clase de equipo AIS comunicada. Es independiente de la clasificación de embarcación y del estado de navegación.',
    'No admissible AIS report available here communicates an equipment class.':
        'Ningún informe AIS admisible disponible aquí comunica una clase de equipo.',
    'AIS class':'Clase AIS', 'Reported':'Comunicada', 'Unknown':'Desconocida', 'MMSI':'MMSI',
    'Expired':'Vencido',
})


_SOURCE_ID_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1


class _InspectorText(str):
    def __new__(cls, label, tooltip, section=False, expanded=False, source_identifier=False):
        item = super().__new__(cls, label)
        item.exact = tooltip
        item.section = section
        item.expanded = expanded
        item.source_identifier = source_identifier
        return item


def inspector_row(key, label, value='', origin='', age='', children=(), *, tooltip=''):
    label = _InspectorText(label, tooltip) if tooltip else str(label)
    columns = tuple(text if isinstance(text, str) else str(text) for text in (label, value, origin, age))
    return key, columns, tuple(children)


def inspector_section(key, label, children, *, expanded=False, tooltip=''):
    return key, (_InspectorText(label, tooltip or label, section=True, expanded=expanded), '', '', ''), tuple(children)


def horizontal_major_axis_std(covariance):
    """Return the largest horizontal standard deviation in metres for (E, vE, N, vN)."""
    try:
        east, north = covariance[0][0], covariance[2][2]
        cross = covariance[0][2] / 2 + covariance[2][0] / 2
        variance = east / 2 + north / 2 + math.hypot((east - north) / 2, cross)
    except (IndexError, TypeError):
        return None
    return math.sqrt(variance) if math.isfinite(variance) and variance >= 0 else None


_AIS_CLASSES = {'A': 'A', 'B_SO': 'B SO', 'B_CS': 'B CS'}


def ais_class_row(report, publication, source=''):
    """Only a class carried by a decoded AIS report is presented as reported."""
    equipment = _AIS_CLASSES.get(report.ais_class) if report is not None else None
    if equipment is None:
        return inspector_row('ais_class', tr('AIS class'), tr('Unknown'),
            tooltip=tr('No admissible AIS report available here communicates an equipment class.'))
    help_text = tr('Reported AIS equipment class. The class is independent of vessel classification and navigation status.')
    return inspector_row('ais_class', tr('AIS class'), equipment, source,
        format_age(max(0., publication - report.observed_at)),
        tooltip=f"{help_text}\n{tr('Observation')} {format_time(report.observed_at)}")


def latest_reported_ais_class(track, reports, execution_id):
    """Memory equivalent of the recording's class lookup."""
    return max((report for report in reports if report.kind == 'ais' and report.status == 'incorporated'
                and report.track_number == track.number and report.identity == track.identity
                and report.execution_id == execution_id and report.ais_class in _AIS_CLASSES
                and all(stamp is not None and stamp <= track.time for stamp in (
                    report.observed_at, report.received_at, report.incorporated_at))
                and all(stamp is None or stamp <= track.time for stamp in (report.sent_at, report.decision_at))),
               key=lambda report: (report.observed_at, report.incorporated_at, report.report_id), default=None)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _positive_period(value):
    return _finite(value) and value > 0


def _duration(seconds):
    return f'{seconds:.9g}'


def _maintenance_seconds(seconds):
    """Use display milliseconds without rounding a positive countdown to zero."""
    spanish = language() == 'es_ES'
    if 0 < seconds < .001:
        return '<' + ordinary_number(.001, spanish=spanish)
    return ordinary_number(seconds, spanish=spanish).rstrip('0').rstrip('.,')


def _ais_cadence(track, identifier, reports, *, interval_label=False):
    support = track.kinematic_supports.get(identifier, {})
    period = support.get('period')
    if not _positive_period(period):
        return tr('Not determined'), ''
    origin = support.get('observed_at')
    evidence = max((report for report in reports
                    if report.kind == 'ais' and report.source_id == identifier
                    and report.track_number == track.number and report.status == 'incorporated'
                    and _finite(origin) and abs(report.observed_at - origin) <= EPSILON
                    and report.received_at is not None and report.incorporated_at is not None
                    and max(report.received_at, report.incorporated_at) <= track.time + EPSILON
                    and all(stamp is None or stamp <= track.time + EPSILON
                            for stamp in (report.sent_at, report.decision_at))),
                   key=lambda report: (report.incorporated_at, report.received_at, report.report_id), default=None)
    if evidence is None or evidence.ais_mode not in ('nominal', 'fixed'):
        mode, explanation = 'Provenance unavailable', 'Provenance unavailable'
    elif evidence.ais_mode != 'fixed':
        mode = 'Estimated interval' if interval_label else 'Estimated cadence'
        explanation = 'Estimated from the information available to the tracker.'
    elif _positive_period(evidence.ais_fixed_period):
        mode = 'Reported interval' if interval_label else 'Reported cadence'
        explanation = tr('The report declared a fixed interval of {period} s.', period=_duration(evidence.ais_fixed_period))
    else:
        mode = 'Fixed interval' if interval_label else 'Fixed cadence'
        explanation = 'Fixed interval from the receiver context.'
    return f'{_duration(period)} s · {tr(mode)}', tr(explanation)


def ais_cadence_row(track, sources, reports):
    """Expose the actual per-source period. The last AIS class is not a period."""
    identifiers = {identifier: str(support.get('name') or identifier)
                   for identifier, support in track.kinematic_supports.items() if support.get('kind') == 'ais'}
    identifiers.update({source['source_id']: source['name'] for source in sources
                        if source['kind'] == 'ais' and source['source_id'] not in identifiers})
    if not identifiers:
        return None
    lines, help_lines = [], [tr('Effective interval from the recorded kinematic support.')]
    for identifier, name in sorted(identifiers.items(), key=lambda item: (item[1].casefold(), item[0])):
        if list(identifiers.values()).count(name) > 1:
            name = f'{name} · {_short_identifier(identifier)}' if name != identifier else _short_identifier(identifier)
        value, explanation = _ais_cadence(track, identifier, reports)
        deadline = track.kinematic_supports.get(identifier, {}).get('drop_at')
        if _finite(deadline) and track.time > deadline + EPSILON:
            value += f' · {tr("Expired")}'
        if len(identifiers) > 1:
            value = f'{name} · {value}'
        lines.append(value)
        help_lines.append(f'{name} · {explanation or tr("Not determined")}')
    return inspector_row('ais_cadence', tr('AIS cadence'), '\n'.join(lines),
                         tooltip='\n'.join(help_lines))


def _maintenance_rows(deadlines, publication, *, confirmed=True, supports=None):
    if not deadlines or not all(_finite(deadlines.get(key)) for key in ('expected_until', 'lost_at', 'drop_at')):
        return []
    expected, lost, drop = (deadlines[key] for key in ('expected_until', 'lost_at', 'drop_at'))
    if expected > lost or lost > drop:
        return []
    context = tr('Recorded times and projected durations if the current supports remain unchanged.')
    def controllers(key, time):
        return ' · '.join(dict.fromkeys(
            str(support.get('name') or identifier) for identifier, support in sorted((supports or {}).items())
            if _finite(support.get(key)) and abs(support[key] - time) <= EPSILON))

    rows = []
    for key, phase, label, time, duration in (
            ('expected_until', 'Prediction', 'After {time}', expected, lost - expected),
            ('lost_at', 'LOST', 'From {time}', lost, drop - lost),
            ('drop_at', 'DROP', 'Deadline {time}', drop, None)):
        if not confirmed and key != 'drop_at':
            continue
        stamp = format_time(time)
        value = tr(label, time=stamp)
        exact = stamp.exact
        if duration is not None:
            value += ' ' + tr('· {seconds} s projected', seconds=_maintenance_seconds(duration))
            exact += ' ' + tr('· {seconds} s projected', seconds=repr(duration))
        rows.append(inspector_row(key, tr(phase), TimeText(value, exact), controllers(key, time),
                                  tooltip=tr('The deadline is inclusive. DROP is instantaneous.')
                                  if key == 'drop_at' else context))
    if publication <= drop + EPSILON:
        phase = maintenance_phase(deadlines, publication, confirmed)
        next_phase, deadline = {
            'updated': ('Prediction', 'expected_until'), 'prediction': ('LOST', 'lost_at'),
            'lost': ('DROP', 'drop_at'), 'candidate': ('DROP', 'drop_at'),
        }[phase]
        next_time = deadlines[deadline]
        remaining = max(0., next_time - publication)
        stamp = format_time(next_time)
        display = tr('{phase} · {time} · {seconds} s left', phase=tr(next_phase), time=stamp,
                     seconds=_maintenance_seconds(remaining))
        exact = tr('{phase} · {time} · {seconds} s left', phase=tr(next_phase), time=stamp.exact,
                   seconds=repr(remaining))
        tooltip = tr('Forecast for this source only. Remaining time is measured from the selected publication. An incorporated measurement can move the deadline.'
                     if supports is None else
                     'Track forecast across its supports. Remaining time is measured from the selected publication. A new measurement can move the deadline.')
        rows.append(inspector_row('next_phase', tr('Next support change' if supports is None else 'Next change'),
                    TimeText(display, f'{exact}\n{tooltip}'), controllers(deadline, next_time), tooltip=tooltip))
    return rows


def maintenance_summary(track, *, dropped=None):
    """Project the presentation from the recorded combined deadlines."""
    if dropped is not None:
        deleted_at, visible_until = dropped
        return [inspector_row('drop_marker', tr('DROP marker'), f'{_duration(max(0., visible_until - deleted_at))} s',
                    tooltip=tr('Time the grey X remains visible after logical deletion.'))]
    rows = _maintenance_rows(track.maintenance, track.time, confirmed=track.confirmed, supports=track.kinematic_supports)
    return [inspector_section('maintenance', tr('Track maintenance'), rows, expanded=True,
                tooltip=tr('Recorded times and projected durations if the current supports remain unchanged.'))] if rows else []


def _short_identifier(identifier):
    return f'{identifier[:8]}…' if len(identifier) > 8 else identifier


def source_header(name, identifier, children):
    return inspector_row(identifier, name, _InspectorText(identifier, identifier, source_identifier=True),
                         children=children)


def source_observation_row(origin, publication):
    return inspector_row('observation', tr('Observation'), format_time(origin),
                         age=format_age(None if origin is None else max(0., publication - origin)),
                         tooltip=tr('The time the sensor observed the measurement.'))


def sensor_support_row(key, support, track, tracking, reports, children):
    publication = track.time
    phase = 'Expired' if publication > support['drop_at'] + EPSILON else {
        'updated': 'Updated', 'prediction': 'Prediction', 'lost': 'LOST',
    }[maintenance_phase(support, publication)]
    origin, period = support['observed_at'], support.get('period')
    radar = support['kind'] == 'radar'
    if _positive_period(period) and radar:
        value, cadence_help = f'{_duration(period)} s', tr('Applies from the last position observation of this source.')
        rule = tr('{prediction}/{lost}/{drop} sweeps', prediction=tracking.radar_prediction_sweeps,
                  lost=tracking.radar_lost_sweeps, drop=tracking.radar_drop_sweeps)
        rule_help = tr('Thresholds for Prediction, LOST and DROP, in that order.')
    elif _positive_period(period):
        value, cadence_help = _ais_cadence(track, key, reports, interval_label=True)
        if (_finite(origin) and abs(support['expected_until'] - origin - period) <= EPSILON
                and abs(support['lost_at'] - origin - AIS_INTERVALS_BEFORE_LOST * period) <= EPSILON):
            rule = tr('Prediction after 1 interval. LOST at {count} intervals (k={count}).',
                      count=AIS_INTERVALS_BEFORE_LOST)
            rule_help = tr('LOST gives {seconds} s for complete receipt. A compatible, admissible report can be incorporated later.',
                           seconds=_duration(support['drop_at'] - support['lost_at']))
        else:
            rule = tr('Recorded thresholds')
            rule_help = tr('This recording uses different AIS maintenance timings. The rows below show its original deadlines.')
    else:
        value, cadence_help = tr('Not determined'), tr('Provenance unavailable')
        rule = tr('Fallback')
        rule_help = tr('The receiver uses finite fallback deadlines when the period is unavailable.')
    kind = 'Radar' if radar else 'AIS'
    details = [inspector_row('support_state', tr('State'), tr(phase), tooltip=tr(
                   'State of this source’s kinematic support. The track also depends on its other supports.')),
               inspector_row('type', tr('Type'), kind), source_observation_row(origin, publication),
               inspector_row('interval', tr('Radar sweep period' if radar else 'Expected interval'), value,
                             tooltip=cadence_help),
               inspector_row('rule', tr('Rule'), rule, tooltip=rule_help),
               *_maintenance_rows(support, publication, confirmed=track.confirmed)]
    return source_header(support['name'], key, (*details, *children))


_INTERNAL_TRACK_HELP = {
    'state': 'Published estimated state (East, East speed, North, North speed), in m and m/s.',
    'covariance': 'Covariance matrix of that published state. Entries use the products of the units of the corresponding components.',
    'internal_time': 'Time of the internal filter state before projection to the publication, in session seconds.',
    'distinct_hits': 'Number of distinct observation times used for kinematic updates. Counts toward confirmation.',
    'last_kinematic_at': 'Origin of the latest incorporated kinematic observation, in session seconds.',
    'position_aoi': 'Seconds from the last kinematic observation to the publication.',
    'identity_aoi': 'Seconds from the observation that supplied the AIS identity to the publication.',
    'classification_aoi': 'Seconds from the observation that supplied the EO/IR class to the publication.',
    'source_ids': 'Recorded identifiers of sources that have contributed to the track.',
}


def internal_track_rows(track):
    return inspector_section('internal', tr('Internal tracking fields'), [
        inspector_row(key, key, str(getattr(track, key)), tooltip=tr(help_text))
        for key, help_text in _INTERNAL_TRACK_HELP.items()])


class _InspectorFields(QtWidgets.QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(_SOURCE_ID_ROLE):
            option.features &= ~QtWidgets.QStyleOptionViewItem.ViewItemFeature.WrapText
            option.textElideMode = QtCore.Qt.TextElideMode.ElideRight
            return
        if self.parent().compact and index.column() == 1:
            origin = index.siblingAtColumn(2).data()
            age = index.siblingAtColumn(3).data()
            if age and age != '—':
                age = f"AoI {age}"
            context = ' · '.join(text for text in (origin, age) if text and text != '—')
            if context:
                option.text = ' · '.join(filter(None, (option.text, context)))

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        view = self.parent()
        if view.compact and index.column() > 1:
            return size
        item = view.itemFromIndex(index)
        style = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(style, index)
        width = (view.viewport().width() if item is not None and item.isFirstColumnSpanned()
                 else view.columnWidth(index.column())) - 10
        if index.column() == 0:
            ancestor = index
            while ancestor.isValid():
                width -= view.indentation()
                ancestor = ancestor.parent()
        if width > 0 and style.text and not index.data(_SOURCE_ID_ROLE):
            rect = QtCore.QRect(0, 0, width, 2048)
            height = style.fontMetrics.boundingRect(rect, QtCore.Qt.TextFlag.TextWordWrap, style.text).height()
            size.setHeight(max(size.height(), height + 6))
        return size


class ElementInspector(QtWidgets.QTreeWidget):
    """Keyed rows update in place; age updates never close a source section."""

    field_help_requested = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selection_token = None
        self.compact = False
        self.setItemDelegate(_InspectorFields(self))
        self.retranslate_headers()
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        for column, width in enumerate((138, 175, 118, 83)):
            self.setColumnWidth(column, width)
        self.setIndentation(13)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

    def retranslate_headers(self):
        self.setHeaderLabels([tr('Property'), tr('Value'), tr('Origin'), 'AoI'])
        header = self.headerItem()
        header.setToolTip(2, tr('Source that supplied the data or determines the deadline.'))
        header.setToolTip(3, tr(
            'Age of information at the selected publication, measured from the observation that supplied the value.'))

    def viewportEvent(self, event):
        if (event.type() == QtCore.QEvent.Type.Resize
                and event.size().width() != event.oldSize().width()):
            # Scrollbar visibility can change after the outer widget was resized.
            QtCore.QTimer.singleShot(0, self, self._fit_columns)
        if (event.type() == QtCore.QEvent.Type.ToolTip
                and QtGui.QGuiApplication.platformName() == 'windows'
                and QtGui.QAccessible.isActive()):
            # Opening a native tooltip while UI Automation inspects an expanding
            # tree can block the Windows event dispatcher. Keep the help in the
            # model and show it within the existing application window.
            help_text = self.indexAt(event.pos()).data(QtCore.Qt.ItemDataRole.ToolTipRole)
            if help_text:
                self.field_help_requested.emit(' '.join(help_text.splitlines()))
            event.accept()
            return True
        return super().viewportEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_columns()

    def _fit_columns(self):
        width = self.viewport().width()
        compact = self.contentsRect().width() < 550
        layout_changed = compact != self.compact
        if layout_changed:
            self.compact = compact
            for column in (2, 3):
                self.setColumnHidden(column, compact)
            self.header().setStretchLastSection(False)
            self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff if compact
                                              else QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        if compact:
            self.setColumnWidth(0, max(100, min(170, round(width * .43))))
            self.setColumnWidth(1, max(self.header().minimumSectionSize(), width - self.columnWidth(0)))
            self.horizontalScrollBar().setValue(0)
        else:
            header_metrics = self.header().fontMetrics()
            origin_width = max(round(width * .15), header_metrics.horizontalAdvance(self.headerItem().text(2)) + 16)
            age_width = max(round(width * .11), header_metrics.horizontalAdvance(self.headerItem().text(3)) + 16)
            property_width = round(width * .32)
            value_width = width - property_width - origin_width - age_width
            for column, column_width in enumerate((property_width, value_width, origin_width, age_width)):
                self.setColumnWidth(column, column_width)
        if layout_changed:
            # Qt can keep hidden section widths in the horizontal scroll range.
            self.header().resizeSections(QtWidgets.QHeaderView.ResizeMode.Interactive)
        self.doItemsLayout()

    def clear(self):
        self.selection_token = None
        super().clear()

    def present(self, selection_token, rows):
        if selection_token != self.selection_token:
            self.clear()
            self.selection_token = selection_token
        vertical = self.verticalScrollBar().value()
        horizontal = self.horizontalScrollBar().value()
        before=self._paths()
        expanded={path for path,item in before.items() if item.isExpanded()}
        current = self.currentItem()
        selected=next((path for path,item in before.items() if item is current),None)
        self.setUpdatesEnabled(False)
        try:
            self._synchronize(self.invisibleRootItem(), rows)
            after=self._paths()
            for path,item in after.items():
                if path in expanded and not item.isExpanded():
                    item.setExpanded(True)
            if selected in after and self.currentItem() is not after[selected]:
                with QtCore.QSignalBlocker(self):self.setCurrentItem(after[selected])
        finally:
            self.setUpdatesEnabled(True)
        self.verticalScrollBar().setValue(vertical)
        self.horizontalScrollBar().setValue(0 if self.compact else horizontal)

    def _paths(self):
        paths={}
        def visit(parent,prefix):
            for index in range(parent.childCount()):
                item=parent.child(index)
                path=prefix+(item.data(0,QtCore.Qt.ItemDataRole.UserRole),)
                paths[path]=item
                visit(item,path)
        visit(self.invisibleRootItem(),())
        return paths

    def _synchronize(self, parent, rows):
        existing = {parent.child(i).data(0, QtCore.Qt.ItemDataRole.UserRole): parent.child(i)
                    for i in range(parent.childCount())}
        desired = set()
        for index, (key, columns, children) in enumerate(rows):
            desired.add(key)
            item = existing.get(key)
            if item is None:
                item = QtWidgets.QTreeWidgetItem()
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole, key)
                parent.insertChild(index, item)
                label = columns[0]
                if getattr(label, 'section', False):
                    item.setFirstColumnSpanned(True)
                    font = item.font(0)
                    font.setBold(True)
                    item.setFont(0, font)
                    item.setExpanded(label.expanded)
            elif parent.indexOfChild(item) != index:
                parent.takeChild(parent.indexOfChild(item))
                parent.insertChild(index, item)
            for column, text in enumerate(columns):
                if item.text(column) != text:
                    item.setText(column, text)
                is_source_id = getattr(text, 'source_identifier', False)
                if bool(item.data(column, _SOURCE_ID_ROLE)) != is_source_id:
                    item.setData(column, _SOURCE_ID_ROLE, is_source_id)
                tooltip = getattr(text, 'exact', text)
                if item.toolTip(column) != tooltip:
                    item.setToolTip(column, tooltip)
            self._synchronize(item, children)
        for key, item in existing.items():
            if key not in desired:
                parent.takeChild(parent.indexOfChild(item))
