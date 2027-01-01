"""Verify the track Inspector Summary at two widths and a shared logical instant."""

import json
import os
from pathlib import Path
import socket
import traceback

from PySide6 import QtCore, QtTest, QtWidgets

from . import desktop_controls, i18n
from .analysis_controls import format_time
from .config import ScenarioConfig, SensorConfig
from .domain import Observation
from .product_window import ProductWindow
from .protocol import SapientCodec
from .session_protocol import SessionClient
from .transport import receive_payload, send_payload


def verify_track_summary(output, *, navigation_only=False):
    """Capture the same track from a live TCP session and its recorded publication."""
    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    previous_appdata = os.environ.get('LOCALAPPDATA')
    previous_settings = i18n.settings, desktop_controls.settings
    previous_language = i18n.language()
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
        app.setStyle('Fusion')
    window = None
    result = {'passed': False, 'checks': [], 'captures': [], 'contexts': [], 'errors': []}

    def check(name, passed):
        result['checks'].append({'check': name, 'passed': bool(passed)})
        if not passed:
            raise AssertionError(name)

    def inspect(context, frame):
        inspector = window.properties
        track, = frame.tracks
        window._inspect_from_space(0 if context == 'consola' else 2, window._select_track, track.number)
        name, cadence = inspector.summary_fields.fields['ais_cadence']
        measure_name, measure = inspector.summary_fields.fields['last_observation']
        origin = format_time(track.last_kinematic_at)
        age = format_time(frame.time - track.last_kinematic_at)
        for width, label in ((240, 'estrecho'), (465, 'ancho')):
            window.resizeDocks([window.properties_dock], [width], QtCore.Qt.Orientation.Horizontal)
            QtTest.QTest.qWait(50)
            actual_width = window.properties_dock.width()
            label_width = name.contentsRect().width()
            cadence_text_width = name.fontMetrics().horizontalAdvance(name.text())
            shown = f'{context} · {label}'
            result['contexts'].append({'name': shown, 'dock_width': actual_width,
                'cadence_label_width': label_width, 'cadence_text_width': cadence_text_width,
                'last_measure': measure.text(), 'publication': frame.time, 'origin': track.last_kinematic_at})
            check(f'{shown}: the requested panel width was reached',
                  actual_width < 300 if label == 'estrecho' else actual_width >= 400)
            check(f'{shown}: summary heading, label and cadence value',
                  inspector.tabs.currentIndex() == 0 and inspector.estimate_heading.text() == 'Seguimiento'
                  and name.text() == 'Cadencia AIS' and cadence.text() == '30 s · Estimada')
            check(f'{shown}: Cadencia AIS fits on one line',
                  name.isVisible() and cadence_text_width <= label_width)
            check(f'{shown}: observation origin and its age follow the displayed publication',
                  measure_name.text() == 'Última medida' and measure.text() == f'{origin} · hace {age}'
                  and (frame.time, track.last_kinematic_at) == (116., 104.5))
            check(f'{shown}: value remains visible and the observation and projection help are available',
                  measure.isVisible() and measure.height() >= measure.heightForWidth(measure.width())
                  and 'observación' in measure_name.toolTip() and 'proyectada' in inspector.status.toolTip())
            path = folder / f'resumen-{context}-{label}.png'
            check(f'{shown}: screenshot recorded', window.properties_dock.grab().save(str(path)))
            result['captures'].append(path.name)

    def inspect_navigation(context, frame):
        inspector = window.properties
        dock = window.properties_dock
        tracks = {track.identity: track for track in frame.tracks}
        space = 0 if context == 'consola' else 2

        def verify_columns(shown):
            groups = (inspector.summary_fields.fields, inspector.attribute_fields.fields)
            labels, values = zip(*(row for group in groups for row in group.values()))
            label_columns = {widget.mapTo(inspector, QtCore.QPoint()).x() for widget in labels}
            value_columns = {widget.mapTo(inspector, QtCore.QPoint()).x() for widget in values}
            check(f'{shown}: the two Summary sections use the same columns',
                  len(label_columns) == len(value_columns) == 1
                  and next(iter(label_columns)) < next(iter(value_columns)))
            return next(iter(value_columns))

        for width, label in ((240, 'estrecho'), (465, 'ancho')):
            window.resizeDocks([dock], [width], QtCore.Qt.Orientation.Horizontal)
            shown = f'{context} · {label}'
            window._inspect_from_space(space, window._select_track, tracks['224000001'].number)
            QtTest.QTest.qWait(50)
            actual_width = dock.width()
            fields = inspector.attribute_fields.fields
            order = tuple(fields)
            check(f'{shown}: navigation status is below the AIS class',
                  inspector.tabs.currentIndex() == 0 and order[order.index('ais_class') + 1] == 'navigation_status'
                  and fields['ais_class'][1].text() == 'A')
            name, value = fields['navigation_status']
            help_text = value.toolTip()
            label_width = name.contentsRect().width()
            text_width = name.fontMetrics().horizontalAdvance(name.text())
            value_column = verify_columns(shown)
            gap = value_column - name.mapTo(inspector, QtCore.QPoint()).x() - text_width
            result['contexts'].append({'name': shown, 'dock_width': actual_width,
                'navigation_status': value.text(), 'tooltip': help_text,
                'navigation_label_width': label_width, 'navigation_text_width': text_width,
                'value_column': value_column, 'navigation_label_gap': gap})
            check(f'{shown}: reported Class A status is readable at the requested width',
                  (actual_width < 300 if label == 'estrecho' else actual_width >= 400)
                  and name.text() == 'Estado de navegación' and value.text() == 'Fondeado'
                  and all(widget.isVisible() and widget.height() >= widget.heightForWidth(widget.width())
                          for widget in (name, value)))
            check(f'{shown}: the full navigation label fits on one line with a visible gap',
                  text_width <= label_width and gap >= 12)
            check(f'{shown}: the navigation value fits in the visible column',
                  value.fontMetrics().horizontalAdvance(value.text()) <= value.contentsRect().width()
                  and value.mapTo(inspector, QtCore.QPoint(value.width(), 0)).x() <= inspector.width())
            check(f'{shown}: the tooltip shows the source, observation time and age',
                  all(text in help_text for text in ('AIS del muelle', '01:44.500', 'Antigüedad 00:11.500')))
            if context == 'analisis' and label == 'ancho':
                # Capture the inspector through its contributing sources, without the unused vertical space.
                bottom = inspector.sources.mapTo(dock, QtCore.QPoint(0, inspector.sources.height())).y()
                area = QtCore.QRect(0, 0, actual_width, min(dock.height(), bottom + 12))
                path = folder / 'estado-navegacion-inspector.png'
                check(f'{shown}: compact screenshot recorded', dock.grab(area).save(str(path)))
                result['captures'].append(path.name)
            for identity, equipment in (('224000002', 'A'), ('224000003', 'B CS')):
                window._inspect_from_space(space, window._select_track, tracks[identity].number)
                QtTest.QTest.qWait(20)
                fields = inspector.attribute_fields.fields
                check(f'{shown}: {equipment} without navigation does not display a status',
                      fields['ais_class'][1].text() == equipment and 'navigation_status' not in fields)
                check(f'{shown}: the value column stays aligned without {equipment} navigation status',
                      verify_columns(f'{shown} · {equipment} without status') == value_column)

    try:
        os.environ['LOCALAPPDATA'] = str(folder / 'LocalAppData')

        def private_settings():
            return QtCore.QSettings(str(folder / 'preferences.ini'), QtCore.QSettings.Format.IniFormat)

        i18n.settings = desktop_controls.settings = private_settings
        i18n.set_language('es_ES', persist=False)
        window = ProductWindow(recording_directory=folder / 'recordings', reception_port=0)
        window.resize(1360, 900)
        window.show()
        window.properties_dock.show()
        window.timer.stop()
        window.console_processing.setCurrentIndex(window.console_processing.findData('reference'))
        window.console_cycle.setValue(1.)
        window.test_mode.setChecked(True)
        window.activate_reception()
        sensor = SensorConfig(kind='ais', name='AIS del muelle')
        config = ScenarioConfig(vessels=[], sensors=[sensor], duration=116., fusion_period=1.)
        config.tracking.confirmation_hits = 1
        codec = SapientCodec(config)
        origin = 104.5
        cases = (('A', 'at_anchor'), ('A', None), ('B_CS', None)) if navigation_only else (('B_CS', None),)
        observations = []
        for index, (equipment, navigation) in enumerate(cases):
            report_id = codec.report_id(sensor.source_id, origin, index)
            observations.append(Observation(sensor.source_id, 'ais', report_id, report_id, origin,
                (1000. + 1800.*index, 500. + 900.*index), identity=f'22400000{index + 1}', ais_mode='nominal',
                ais_class=equipment, navigation_status=navigation,
                velocity_enu=(0. if navigation == 'at_anchor' else 3., 0.), velocity_std_enu=(.05, .05)))
        inspect_publication = inspect_navigation if navigation_only else inspect
        with SessionClient(window.receiver.control_endpoint, timeout=10) as clock:
            clock.begin(config)
            clock.begin_step(origin)
            with socket.create_connection(window.receiver.endpoint, timeout=5) as connection:
                registration = codec.registration(sensor, origin, ais_velocity=True, ais_profile=True)
                send_payload(connection, registration.SerializeToString())
                reply = codec.parse(receive_payload(connection))
                check('AIS source registered for the live Summary', reply.registration_ack.acceptance)
                send_payload(connection, codec.status(sensor, origin).SerializeToString())
                for observation in observations:
                    send_payload(connection, codec.detection(observation).SerializeToString())
                clock.commit_step(origin, {sensor.source_id: 2 + len(observations)})
                clock.begin_step(116.)
                clock.commit_step(116.)
                window.refresh()
                inspect_publication('consola', window.receiver.latest_snapshot)
                recording = Path(window.receiver.recording_path)
                clock.end(116.)

        window.stop_reception()
        window.spaces.setCurrentIndex(2)
        window.analysis.open_recording(recording)
        index = next(i for i in range(window.analysis.frame_count) if window.analysis.frame(i).time == 116.)
        window.analysis.set_frame(index)
        inspect_publication('analisis', window.analysis.frame(index))
        result['passed'] = True
    except Exception:
        result['errors'].append(traceback.format_exc())
    finally:
        if window is not None:
            window.close()
            app.processEvents()
        if previous_appdata is None:
            os.environ.pop('LOCALAPPDATA', None)
        else:
            os.environ['LOCALAPPDATA'] = previous_appdata
        i18n.settings, desktop_controls.settings = previous_settings
        i18n.set_language(previous_language, persist=False)
        (folder / 'verification.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n',
                                                  encoding='utf-8')
    return result
