"""Focused packaged verification of the shared Inspector reports tab."""
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import socket
import traceback

from PySide6 import QtCore, QtTest, QtWidgets

from . import desktop_controls, i18n
from .config import ScenarioConfig, SensorConfig
from .domain import Observation
from .product_window import ProductWindow
from .protocol import SapientCodec
from .report_details import ReportDetails
from .session_protocol import SessionClient
from .transport import receive_payload, send_payload


def verify_sensor_reports(output, *, capture_screenshots=True):
    """Exercise received detections, the shared viewer and replay on real local TCP."""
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
    summary = {'passed': False, 'checks': [], 'captures': [], 'errors': []}

    def check(name, condition):
        summary['checks'].append({'check': name, 'passed': bool(condition)})
        if not condition:
            raise AssertionError(name)

    def pump():
        QtTest.QTest.qWait(50)
        app.processEvents()

    def capture(name, widget):
        if capture_screenshots:
            path = folder / (name + '.png')
            pump()
            check(f'Captured {name}', widget.grab().save(str(path)))
            summary['captures'].append(path.name)

    def entries(panel):
        role = QtCore.Qt.ItemDataRole.UserRole
        return [panel.history.item(row).data(role)[5] for row in range(panel.history.count())]

    try:
        os.environ['LOCALAPPDATA'] = str(folder / 'LocalAppData')
        def private_settings():
            return QtCore.QSettings(str(folder / 'preferences.ini'), QtCore.QSettings.Format.IniFormat)

        i18n.settings = desktop_controls.settings = private_settings
        i18n.set_language('es_ES', persist=False)
        window = ProductWindow(recording_directory=folder / 'recordings', reception_port=0)
        window.resize(1360, 900)
        window.show()
        window.resizeDocks([window.properties_dock], [390], QtCore.Qt.Orientation.Horizontal)
        pump()
        window.console_processing.setCurrentIndex(window.console_processing.findData('reference'))
        window.console_cycle.setValue(1.)
        window.test_mode.setChecked(True)
        window.activate_reception()
        window.timer.stop()
        ais = SensorConfig(kind='ais', name='AIS del muelle')
        camera = SensorConfig(kind='eoir', name='EO/IR de la entrada')
        config = ScenarioConfig(vessels=[], sensors=[ais, camera], duration=5., fusion_period=1.)
        config.tracking.confirmation_hits = 1
        codec = SapientCodec(config)

        def send(connection, message):
            send_payload(connection, message.SerializeToString())

        def detection(sensor, instant, values, **attributes):
            code = codec.report_id(sensor.source_id, instant, 0)
            observation = Observation(sensor.source_id, sensor.kind, code, code, instant, values, **attributes)
            return codec.detection(observation)

        panel = window.properties
        with ExitStack() as session:
            clock = session.enter_context(SessionClient(window.receiver.control_endpoint, timeout=10))
            clock.begin(config)
            clock.begin_step(0.)
            sockets = {}
            for sensor in config.sensors:
                connection = session.enter_context(socket.create_connection(window.receiver.endpoint, timeout=5))
                sockets[sensor.source_id] = connection
                send(connection, codec.registration(sensor, 0.))
                acknowledgement = codec.parse(receive_payload(connection))
                check(f'{sensor.kind} registered over TCP', acknowledgement.registration_ack.acceptance)
                send(connection, codec.status(sensor, 0.))

            initial = detection(ais, 0., (1000., 500.), identity='224000001')
            camera_report = detection(camera, 0., (-math.pi/2,), classification='Small boat',
                                      classification_confidence=.8)
            send(sockets[ais.source_id], initial)
            send(sockets[camera.source_id], camera_report)
            clock.commit_step(0., {ais.source_id: 3, camera.source_id: 3})
            window.refresh()
            window._inspect_from_space(0, window._select_sensor, ais.source_id)
            panel.tabs.setCurrentIndex(1)
            pump()
            check('Live sensor uses the shared reports history', panel.history.count() == 1
                  and entries(panel)[0]['track_number'] == 'TR001')
            selected = panel.history.currentItem()

            clock.begin_step(1.)
            send(sockets[ais.source_id], initial)
            send(sockets[ais.source_id], initial)
            clock.commit_step(1., {ais.source_id: 2})
            window.refresh()
            pump()
            live = entries(panel)
            check('Same-wire duplicates at the same instant are separate and selection is preserved',
                  len(live) == 3 and all(row['status'] == 'duplicate'
                  and row['report_id'] == live[0]['report_id'] and row['received_at'] == 1. for row in live[1:])
                  and panel.history.currentItem() is selected)

            clock.begin_step(2.)
            rejected = detection(ais, 2., (1000., 500.), identity='224000001')
            rejected.detection_report.ClearField('location')
            send(sockets[ais.source_id], rejected)
            clock.commit_step(2., {ais.source_id: 1})
            window.refresh()
            pump()
            live = entries(panel)
            check('A recognizable rejected DetectionReport remains visible to its sensor',
                  len(live) == 4 and live[3]['status'].startswith(('invalid', 'rejected'))
                  and live[3]['received_at'] == 2. and live[3]['track_number'] is None)
            check('Live history orders received reports and identifies their source',
                  [row['received_at'] for row in live] == [0., 1., 1., 2.]
                  and all(row['source_id'] == ais.source_id for row in live))
            check('The sensor listing labels the associated track on its own row',
                  'TR001' in panel.history.item(0).text() and 'TR001' not in panel.history.item(3).text())
            capture('01-informes-del-sensor-en-directo', window.properties_dock)
            recording = Path(window.receiver.recording_path)
            clock.end(2.)

        window.stop_reception()
        window.spaces.setCurrentIndex(2)
        window.analysis.open_recording(recording)
        # Binding the completed study resets the replay cursor. Do not select
        # a frame on the provisional reader while that operation is pending.
        deadline = QtCore.QDeadlineTimer(15000)
        while window.analysis.loading is not None and not deadline.hasExpired():
            pump()
        check('Replay is ready before inspecting received reports',
              window.analysis.loading is None and window.analysis.recording is not None)
        frames = {window.analysis.frame(i).time: i for i in range(window.analysis.frame_count)}
        window.analysis.set_frame(frames[0.])
        window._inspect_from_space(2, window._select_sensor, ais.source_id)
        panel.tabs.setCurrentIndex(1)
        pump()
        check('Historical sensor hides receipts that are still in the future', len(entries(panel)) == 1
              and entries(panel)[0]['received_at'] == 0.)
        window.analysis.set_frame(frames[2.])
        check('Historical sensor shows the same four receptions at the later instant',
              [(row['report_id'], row['status'], row['received_at']) for row in entries(panel)] ==
              [(row['report_id'], row['status'], row['received_at']) for row in live])

        panel.history.scrollToItem(panel.history.item(0))
        pump()
        # A queued replay refresh may rebuild the list and delete its Qt items.
        # Resolve the original receipt again after processing the event queue.
        rows = entries(panel)
        check('The original reception remains first after the replay refresh',
              len(rows) == len(live) and all(rows[0][field] == live[0][field]
              for field in ('source_id', 'report_id', 'received_at', 'status')))
        point = panel.history.visualItemRect(panel.history.item(0)).center()
        QtTest.QTest.mouseClick(panel.history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
        QtTest.QTest.mouseDClick(panel.history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
        pump()
        dialog = getattr(window, '_individual_report_dialog', None)
        detail = dialog.findChild(ReportDetails) if dialog else None
        check('Double-click uses the existing structured SAPIENT report viewer',
              detail is not None and detail.original_fields.fields['measurement_type'][1].text()
              and detail.processing_fields.fields['track'][1].text() == 'TR001'
              and detail.raw_message == str(initial))
        capture('02-informe-sapient-desde-analisis', dialog)
        dialog.close()

        window._inspect_from_space(2, window._select_sensor, camera.source_id)
        panel.tabs.setCurrentIndex(1)
        camera_rows = entries(panel)
        check('Changing sensor includes its unassociated detections and excludes AIS',
              len(camera_rows) == 1 and camera_rows[0]['source_id'] == camera.source_id
              and camera_rows[0]['status'] == 'incorporated' and camera_rows[0]['track_number'] is None
              and 'TR001' not in panel.history.item(0).text())
        capture('03-informes-eoir-sin-asociar', window.properties_dock)
        summary['passed'] = True
    except Exception:
        summary['errors'].append(traceback.format_exc())
    finally:
        if window is not None:
            window.close()
            pump()
        if previous_appdata is None:
            os.environ.pop('LOCALAPPDATA', None)
        else:
            os.environ['LOCALAPPDATA'] = previous_appdata
        i18n.settings, desktop_controls.settings = previous_settings
        i18n.set_language(previous_language, persist=False)
        (folder / 'verification.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n',
                                                  encoding='utf-8')
    return summary
