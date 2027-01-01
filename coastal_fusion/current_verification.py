"""Owned Windows/Qt verification of the current local candidate."""
from copy import deepcopy
from datetime import datetime, timezone
import faulthandler
import hashlib
import json
import math
import os
import sys
from pathlib import Path
import threading
import time
import traceback


def _validation_scenario():
    path = os.environ.get('COASTAL_FUSION_VALIDATION_SCENARIO')
    if not path:
        raise ValueError('Set COASTAL_FUSION_VALIDATION_SCENARIO to the definitive Cartagena JSON for this check.')
    return Path(path).resolve()


def verify_current(output):
    if os.environ.get('COASTAL_FUSION_VERIFY_SIMULATOR_HELP') == '1':
        from .simulator_help_verification import verify_simulator_help
        paths = os.environ.get('COASTAL_FUSION_VERIFY_ACADEMIC_SCENARIOS', '')
        return verify_simulator_help(output, academic_paths=tuple(filter(None, paths.split(os.pathsep))))
    if batch := os.environ.get('COASTAL_FUSION_VERIFY_BATCH_RESULTS'):
        from .batch_ui_verification import verify_batch_ui
        comparison = os.environ.get('COASTAL_FUSION_BATCH_CLI_REFERENCE')
        synthetic = os.environ.get('COASTAL_FUSION_BATCH_SYNTHETIC')
        return verify_batch_ui(batch, output, cli_reference=comparison, synthetic_batch=synthetic)
    if os.environ.get('COASTAL_FUSION_VERIFY_GOSPA_FINALIZATION') == '1':
        from .gospa_finalization_verification import verify_gospa_finalization
        recent = os.environ.get('COASTAL_FUSION_GOSPA_RECENT_SQLITE')
        campaign = os.environ.get('COASTAL_FUSION_GOSPA_CAMPAIGN_SQLITE')
        return verify_gospa_finalization(output, recent_recording=recent, campaign_recording=campaign,
                                          scenario_path=_validation_scenario())
    if os.environ.get('COASTAL_FUSION_VERIFY_RECORDED_REFERENCE') == '1':
        from .analysis_reference_verification import verify_recorded_reference
        campaign = os.environ.get('COASTAL_FUSION_RECORDED_REFERENCE_CAMPAIGN_SQLITE')
        recent = os.environ.get('COASTAL_FUSION_RECORDED_REFERENCE_RECENT_SQLITE')
        return verify_recorded_reference(output, campaign_recording=campaign, recent_recording=recent,
                                         scenario_path=_validation_scenario())
    if os.environ.get('COASTAL_FUSION_VERIFY_CARTAGENA') == '1':
        from .cartagena_execution_verification import verify_cartagena
        return verify_cartagena(output, _validation_scenario())
    if os.environ.get('COASTAL_FUSION_VERIFY_DESKTOP_FIXES') == '1':
        from .desktop_fixes_verification import verify_desktop_fixes
        return verify_desktop_fixes(output)
    if campaign_recording := os.environ.get('COASTAL_FUSION_VERIFY_CAMPAIGN_SQLITE'):
        from .campaign_analysis_verification import verify_campaign_analysis
        return verify_campaign_analysis(campaign_recording, output)
    if os.environ.get('COASTAL_FUSION_VERIFY_DIRECT_REPLAY') == '1':
        from .direct_replay_verification import verify_direct_replay
        return verify_direct_replay(output)
    if os.environ.get('COASTAL_FUSION_VERIFY_AIS_NAVIGATION') == '1':
        from .track_summary_verification import verify_track_summary
        return verify_track_summary(output, navigation_only=True)
    if os.environ.get('COASTAL_FUSION_VERIFY_TRACK_SUMMARY') == '1':
        from .track_summary_verification import verify_track_summary
        return verify_track_summary(output)
    if os.environ.get('COASTAL_FUSION_VERIFY_SENSOR_REPORTS') == '1':
        from .sensor_reports_verification import verify_sensor_reports
        return verify_sensor_reports(output)

    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from dataclasses import replace
    from . import desktop_controls, i18n
    from .analysis_controls import cost_unit, format_time
    from .config import ScenarioConfig, VesselConfig
    from .geometry import enu_to_wgs84
    from .geographic_formats import geographic_to_enu
    from .product_window import ProductWindow
    from .project_paths import data_root, recordings_directory
    from .reception import ReceptionService
    from .recording import RecordingReader
    from .resource_diagnostics import owned_tcp
    from .simulator import SimulatorService
    from .source_connections import STATE_COLOR_ROLE, TECHNICAL_ERROR_HELP
    from .temporal import DEFAULT_DATA_GROUP_WAIT

    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    settings_before = i18n.settings, desktop_controls.settings
    private_settings = lambda: QtCore.QSettings(str(folder/'preferences.ini'), QtCore.QSettings.Format.IniFormat)
    i18n.settings = desktop_controls.settings = private_settings
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle('Fusion')
    i18n.set_language('es_ES', persist=False)
    checks, captures, errors, recordings = [], [], [], []
    endpoints = set()
    original_exception = __import__('sys').excepthook
    original_thread_exception = threading.excepthook
    window = None
    native = (folder/'native-faults.txt').open('w', encoding='utf-8')
    faulthandler.enable(file=native)

    def capture_error(kind, value, trace):
        errors.append(''.join(traceback.format_exception(kind, value, trace)))

    __import__('sys').excepthook = capture_error
    threading.excepthook = lambda event: capture_error(event.exc_type, event.exc_value, event.exc_traceback)

    def check(name, condition, **facts):
        checks.append(dict(check=name, passed=bool(condition), **facts))
        if not condition:
            raise AssertionError(name)

    def pump(milliseconds=50):
        QtTest.QTest.qWait(milliseconds)
        app.processEvents()

    def wait_until(predicate, description, seconds=15):
        deadline = time.monotonic()+seconds
        while not predicate():
            if errors:
                raise RuntimeError(errors[-1])
            if time.monotonic() >= deadline:
                raise TimeoutError(description)
            app.processEvents()
            time.sleep(.015)  # Let the study's Python worker advance between Qt polls.
        app.processEvents()

    def wait_recording(path):
        pane = window.analysis
        wait_until(lambda: pane.loading is None and pane.recording is not None
                   and pane.recording.ready and pane.recording_source.path == Path(path).resolve()
                   and not pane.recording.jobs.pending, f'Opening study for {path.name}')
        return pane.recording.page

    def click(button):
        # A stretched QCheckBox only accepts input over its indicator/text;
        # the geometric widget centre may be outside that interactive area.
        point = QtCore.QPoint(8, button.height()//2) if isinstance(button, QtWidgets.QCheckBox) else button.rect().center()
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton, pos=point)
        pump()

    def capture(name, widget=None):
        pump(80)
        target = folder/(name+'.png')
        if not (window if widget is None else widget).grab().save(str(target)):
            raise OSError(str(target))
        captures.append(str(target))

    def verify_status_bar_and_about(version):
        status = window.statusBar()
        grip = status.findChild(QtWidgets.QSizeGrip)
        hints = app.styleHints()
        try:
            for scheme in (QtCore.Qt.ColorScheme.Unknown, QtCore.Qt.ColorScheme.Light, QtCore.Qt.ColorScheme.Dark):
                hints.setColorScheme(scheme)
                for maximized in (False, True):
                    (window.showMaximized if maximized else window.showNormal)()
                    pump(120)
                    state = 'maximized' if maximized else 'restored'
                    image = status.grab().toImage()
                    background = image.pixel(10, image.height() // 2)
                    corner = range(image.width() - 64, image.width())
                    check(f'Status bar corner stays uniform in {scheme.name} when {state}',
                          all(image.pixel(x, y) == background for x in corner for y in range(image.height())) and
                          window.isMaximized() == maximized and status.isSizeGripEnabled() and
                          grip is not None and grip.isVisible() == (not maximized) and
                          grip.cursor().shape() == QtCore.Qt.CursorShape.SizeFDiagCursor,
                          color=image.pixelColor(10, image.height() // 2).name())
                    if scheme == QtCore.Qt.ColorScheme.Unknown:
                        target = folder / f'00-status-corner-{state}.png'
                        region = QtCore.QRect(window.width() - 520, window.height() - 120, 520, 120)
                        if not window.grab(region).save(str(target)):
                            raise OSError(f'Could not save {target.name}.')
                        captures.append(str(target))
        finally:
            hints.setColorScheme(QtCore.Qt.ColorScheme.Unknown)
            window.showNormal()
            pump(120)

        about_text = []

        def capture_about():
            dialog = app.activeModalWidget()
            if not isinstance(dialog, QtWidgets.QMessageBox):
                return
            try:
                about_text.append(dialog.text())
                capture('00-about-version', dialog)
            finally:
                dialog.accept()

        about = next(action for action in window.findChildren(QtGui.QAction)
                     if action.text() == i18n.tr('About Coastal Fusion'))
        QtCore.QTimer.singleShot(120, capture_about)
        about.trigger()
        check('About displays the exact application version', about_text == [f'Coastal Fusion\n{version}'],
              version=version)

    def verify_batch_help():
        from .help_dialog import HelpDialog

        try:
            for language, section, suffix in (('es_ES', 'Ejecución por lotes', 'es'),
                                               ('en_GB', 'Batch execution', 'en')):
                window.language_actions[language].trigger()
                help_action = next(action for action in window.findChildren(QtGui.QAction)
                                   if action.shortcut() == QtGui.QKeySequence('F1'))
                shown = []

                def inspect_dialog():
                    dialog = app.activeModalWidget()
                    if not isinstance(dialog, HelpDialog):
                        if dialog is not None:
                            dialog.close()
                        return
                    try:
                        shown.append((dialog.windowTitle(), dialog.browser.toPlainText()))
                        dialog.browser.scrollToAnchor('batch-runs')
                        capture(f'00-batch-help-{suffix}', dialog)
                    finally:
                        dialog.accept()

                QtCore.QTimer.singleShot(120, inspect_dialog)
                help_action.trigger()
                check(f'F1 exposes the current batch instructions in {language}',
                      help_action.text() == i18n.tr('Help')
                      and len(shown) == 1 and shown[0][0] == i18n.tr('Help')
                      and all(term in shown[0][1] for term in
                              (section, '--condition', '--workers', '--resume-batch', 'series.csv',
                               'campaign-summary.json')))
        finally:
            window.language_actions['es_ES'].trigger()

    def hover_publication(graph, stamp, value=None):
        chart = graph.chart
        rect = chart.plot_rect()
        y = rect.center().y() if value is None else chart._y(value, rect)
        point = QtCore.QPointF(chart._x(stamp, rect), y)
        event = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, point,
            QtCore.QPointF(chart.mapToGlobal(point)), QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier)
        app.sendEvent(chart, event)

    def verify_reload(path):
        # Reproduce a pending evaluation on a private copy of this run's test capture.
        # Its saved independent reference is the input, its completed GOSPA the oracle.
        from contextlib import closing
        import sqlite3
        target = folder / 'pending-evaluation.sqlite'
        with RecordingReader(path) as source, closing(sqlite3.connect(target)) as db:
            source.connection.backup(db)
            expected = source.snapshot(1).metrics.gospa
            with db:
                db.execute('CREATE TABLE live_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)')
                db.execute('INSERT INTO live_reference SELECT time, truth FROM evaluations')
                db.execute('DELETE FROM evaluations')
        pane = window.analysis
        pane.open_recording(target, cursor_time=1., show_reference=True)
        old = pane.reader
        check('Pending reference opens before the initial study completes',
              pane.loading is not None and pane.frame(pane.index).metrics.gospa is None)
        window._queue_recording_evaluation(target)
        # Deliver completion before Qt publishes the study's first ready signal.
        written = window._recording_evaluations[target].result(timeout=15)
        window._show_recording_evaluation_results()
        wait_until(lambda: pane.reader is not None and pane.reader is not old and not pane.loading,
                   'Reloading the newly evaluated recording')
        study = wait_recording(target)
        total = next(panel for panel in study.panels if panel.spec.query.metric == 'gospa')
        series = total.entries[0]
        frame = pane.frame(pane.index)
        check('Automatic GOSPA reload preserves the publication and displays the saved result',
              written > 0 and expected is not None and old.connection is None and frame.time == 1.
              and pane.truth_check.isChecked() and target not in window._recording_evaluations
              and frame.metrics.gospa == series.y[series.x.index(frame.time)] == expected
              and pane.source.currentData() is pane.recording
              and sum(ctx.paths == (target,) for ctx in pane.sources) == 1,
              publication=frame.time, expected=expected, displayed=series.y[series.x.index(frame.time)],
              written=written)
        pane.close_recording()

    def visible_map():
        pane = window.analysis
        pane._add('map')
        page = pane.recording.map_page
        wait_until(lambda: not page.loading and page.canvas.scene is not None
                   and page.canvas.spec.time == pane.frame(pane.index).time, 'Reading the selected map publication')
        return page

    def verify_creation_form(form, entry, *, screenshot=False):
        before = form.size()
        combo = form.ais_equipment
        form.form_scroll.ensureWidgetVisible(combo)
        equipment = {}
        combo.setFocus()
        for key in ('A', 'B_SO', 'B_CS', 'none'):
            index = combo.findData(key)
            tip = combo.itemData(index, QtCore.Qt.ItemDataRole.ToolTipRole)
            # Native popup placement can vary with screen fit. Exercise the
            # same user selection through the focused combo's keyboard path.
            QtTest.QTest.keyClick(combo, QtCore.Qt.Key.Key_Home)
            for _ in range(index):
                QtTest.QTest.keyClick(combo, QtCore.Qt.Key.Key_Down)
            equipment[key] = bool(tip) and combo.toolTip() == tip and form.vessel_configuration().ais_class == key
        combo.setCurrentIndex(combo.findData('B_CS'))
        check(f'{entry} creation form keeps usable dimensions and offers direct AIS options',
              all(equipment.values()) and form.isVisible() and form.size() == before and
              not form.form_scroll.horizontalScrollBar().isVisible() and
              form.findChildren(QtWidgets.QScrollArea) == [form.form_scroll],
              initial=(before.width(),before.height()), equipment=equipment)
        if screenshot:
            capture('02a-create-vessel', form)
            form.resize(before.width(), 220)
            pump()
            bar = form.form_scroll.verticalScrollBar()
            original = (combo.currentIndex(), form.speed.value(), form.heading.value())
            scrolled = []
            for field in (combo, form.speed.lineEdit(), form.heading):
                form.form_scroll.ensureWidgetVisible(field, 0, 0)
                initial = bar.value()
                direction = -120 if initial < bar.maximum() else 120
                position = field.rect().center()
                wheel = QtGui.QWheelEvent(position, field.mapToGlobal(position), QtCore.QPoint(),
                    QtCore.QPoint(0, direction), QtCore.Qt.MouseButton.NoButton,
                    QtCore.Qt.KeyboardModifier.NoModifier, QtCore.Qt.ScrollPhase.NoScrollPhase, False)
                app.sendEvent(field, wheel)
                scrolled.append(bar.value() != initial)
            check('Wheeling the vessel form scrolls without changing AIS, speed or course',
                  all(scrolled) and original == (combo.currentIndex(), form.speed.value(), form.heading.value()),
                  fields_scrolled=scrolled)
            form.resize(before)
            pump()

    def press_f6():
        window.activateWindow()
        window.raise_()
        pump(20)
        QtTest.QTest.keyClick(QtWidgets.QApplication.focusWidget() or window, QtCore.Qt.Key.Key_F6)
        app.processEvents()

    def map_click(widget, east, north, button=None):
        """Send Qt pointer events through the visible map viewport, not its slots."""
        scene_point = widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north))
        position = widget.mapFromScene(scene_point)
        if not widget.viewport().rect().contains(position):
            raise AssertionError('Verification map point is outside the visible viewport.')
        QtTest.QTest.mouseClick(widget.viewport(), button or QtCore.Qt.MouseButton.LeftButton, pos=position)
        pump()

    def config(duration=2.):
        value = ScenarioConfig(name='Cartagena verification', duration=duration, fusion_period=1.,
            truth_step=.25, interactive=True, origin_latitude=37.59, origin_longitude=-.98)
        value.tracking.confirmation_hits = 1
        value.tracking.timeout = .75
        value.vessels[0].display_name = 'Verification vessel'
        for source in value.sensors:
            source.period, source.offset = .25, 0.
        return value

    def run_scenario(rate=1):
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(rate))
        window.start_simulator()
        wait_until(lambda: window.simulator.state not in {'running','paused'}, 'Simulator completion')
        if window.receiver.test_mode:
            wait_until(lambda: window.receiver.recording_path is None, 'Visible test maintenance completion')
        window.refresh()
        check(f'Simulator execution at {rate}× completes without service errors', not window.simulator.error)

    def verify_late_reception(policy):
        scene = ScenarioConfig(name=f'Late reception {policy}', duration=6., fusion_period=1.,
                               truth_step=.25, interactive=True)
        scene.tracking.confirmation_hits = 1
        scene.vessels.extend([
            VesselConfig(truth_id='second', identity='224000002', initial_state=[2000,2,900,1]),
            VesselConfig(truth_id='third', identity='224000003', initial_state=[2800,2,1400,1]),
        ])
        for source in scene.sensors:
            source.period, source.offset = .25, 0.
        # This control isolates a late attachment whose first group fits
        # before the first publication on the re-anchored grid.
        control_wait = .25
        receiver = ReceptionService(recording_path=folder/'recordings',
                                    desktop_temporal_mode=policy, desktop_cycle_interval=5.,
                                    data_group_wait=control_wait if policy == 'available' else None)
        simulator = SimulatorService(scene, ('127.0.0.1',50000), None)
        try:
            simulator.start(background=False)
            simulator.step_to(.3)
            receiver.activate(port=0)
            endpoints.update((receiver.endpoint, receiver.control_endpoint))
            with receiver.changed:
                # Reproduce the captured clock origin while reception is still idle.
                receiver.current_time = .00006
            simulator.set_destination(receiver.endpoint, receiver.control_endpoint,
                                      console_processing=(policy,5.))
            simulator.step_to(1. if policy == 'available' else 5.)
            check(f'Console attaches to a running Simulator in {policy} mode',
                  simulator.connection_state == 'connected' and not simulator.error and simulator.running,
                  error=simulator.error, connection_error=simulator.connection_error)
            with RecordingReader(receiver.recording_path) as reader:
                execution = reader.executions()[0]
                reports = reader.reports(limit=500)
                frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
                events = reader.events(limit=reader.event_total)
                recordings.append(str(reader.path))

            first_origin = .10006
            first_reports = [row for row in reports if row.observed_at == first_origin]
            first_publication = next((frame for frame in frames if frame.tracks), None)
            expected_incorporation = first_origin + control_wait if policy == 'available' else 4.60006
            expected_publication = .60006 if policy == 'available' else expected_incorporation
            check(f'Late reception {policy} publishes three confirmed tracks from real SAPIENT reports',
                  execution['configuration']['temporal_mode'] == policy
                  and execution['local_start'] == .4 and execution['session_offset'] == -.39994
                  and len(first_reports) == 9
                  and all(row.received_at == first_origin and row.incorporated_at is not None
                          and math.isclose(row.incorporated_at, expected_incorporation, abs_tol=1e-9)
                          and row.status == 'incorporated' for row in first_reports)
                  and first_publication is not None and first_publication.time == expected_publication
                  and len(first_publication.tracks) == 3
                  and all(track.confirmed for track in first_publication.tracks),
                  policy=policy, local_start=execution['local_start'],
                  session_offset=execution['session_offset'],
                  received_at=first_origin, incorporated_at=sorted({row.incorporated_at for row in first_reports}, key=str),
                  first_report_statuses=sorted({row.status for row in first_reports}),
                  publications=[(frame.time,len(frame.tracks)) for frame in frames])
            if policy == 'available':
                first_groups = [row for row in events if row.get('kind') == 'source_group_closed'
                                and row.get('observed_at') == first_origin]
                check('Late reception closes all three public groups after the receipt window',
                      len(first_groups) == 3 and all(math.isclose(row['time'], expected_incorporation, abs_tol=1e-9)
                          and row['closure'] == 'bounded_wait' and row['received_count'] == 3
                          for row in first_groups))
        finally:
            simulator.stop()
            receiver.stop()

    def verify_inspector_secondary_receiver(window):
        from .report_details import ReportDetails
        scene = ScenarioConfig(name='Inspector secondary AIS', duration=4., fusion_period=1.,
                               truth_step=.25, interactive=True, temporal_mode='available')
        scene.tracking.confirmation_hits = 1
        ais = next(source for source in scene.sensors if source.kind == 'ais')
        copy = deepcopy(ais)
        copy.node_id = 'f22f3d98-e4eb-47c5-9c36-6fc08016cb9b'
        copy.name = 'Secondary AIS receiver'
        scene.sensors.append(copy)
        receiver = ReceptionService(recording_path=folder/'recordings', desktop_temporal_mode='available')
        receiver.activate(port=0)
        endpoints.update((receiver.endpoint, receiver.control_endpoint))
        simulator = SimulatorService(scene, receiver.endpoint, receiver.control_endpoint)
        try:
            simulator.start(background=False)
            simulator.step_to(2.)
            path = receiver.recording_path
            check('Secondary AIS receiver capture completes over real SAPIENT',
                  path is not None and not simulator.error)
        finally:
            simulator.stop()
            receiver.stop()
        recordings.append(str(path))
        window.spaces.setCurrentIndex(2)
        window.analysis.open_recording(path)
        wait_recording(path)
        frames = [window.analysis.frame(index) for index in range(window.analysis.frame_count)]
        index = max(index for index, frame in enumerate(frames) if frame.tracks)
        window.analysis.set_frame(index)
        number = frames[index].tracks[0].number
        window._inspect_from_space(2, window._select_track, number)
        inspector = window.properties
        inspector.tabs.setCurrentIndex(1)
        wait_until(lambda: any(inspector.history.item(i).data(QtCore.Qt.ItemDataRole.UserRole)[3].status == 'duplicate'
                               for i in range(inspector.history.count())), 'Duplicate AIS report in the Inspector')
        duplicate_index = next(index for index in range(inspector.history.count()) if
            inspector.history.item(index).data(QtCore.Qt.ItemDataRole.UserRole)[3].status == 'duplicate')
        item = inspector.history.item(duplicate_index)
        inspector.history.scrollToItem(item)
        pump(50)
        pos = inspector.history.visualItemRect(item).center()
        QtTest.QTest.mouseClick(inspector.history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pos)
        QtTest.QTest.mouseDClick(inspector.history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pos)
        pump(50)
        _, source, _, duplicate, _, _ = item.data(QtCore.Qt.ItemDataRole.UserRole)
        dialog = window._individual_report_dialog
        detail = dialog.findChild(ReportDetails)
        fields = detail.processing_fields.fields
        check('Double-click opens the actual duplicate as structured fields without a permanent message',
              source in {ais.name, copy.name} and fields['status'][1].text() == i18n.tr('duplicate')
              and 'decision_at' in fields and 'incorporated_at' not in fields
              and detail.original_fields.fields and detail.findChild(QtWidgets.QPlainTextEdit) is None)
        capture('06-inspector-secondary-ais', dialog)
        click(detail.raw_button)
        raw = detail.raw_dialog.findChild(QtWidgets.QPlainTextEdit)
        check('The optional original message retains the duplicate receiver text',
              raw.toPlainText() == duplicate.message_text)
        capture('06-inspector-original-message', detail.raw_dialog)
        detail.raw_dialog.close()
        dialog.close()
        window.analysis.close_recording()

    report = {'started_at': datetime.now(timezone.utc).isoformat(),
        'executable': sys.executable,
        'executable_sha256': hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest() if getattr(sys,'frozen',False) else None,
        'method': 'Automated native Qt widget actions, loopback SAPIENT/TCP and read-only SQLite',
        'qt_platform': app.platformName(), 'checks': checks, 'errors': errors, 'captures': captures}
    screen = app.primaryScreen()
    if screen is not None:
        report['screen'] = {
            'logical_size': (screen.size().width(), screen.size().height()),
            'device_pixel_ratio': screen.devicePixelRatio(),
        }
    frozen = getattr(sys, 'frozen', False)
    try:
        if frozen:
            check('The packaged app has its own example, profiles and offline map',
                  all((Path(sys._MEIPASS) / resource).is_file() for resource in
                      ('scenarios/Examples/cartagena_demonstration.json',
                       'profiles/garmin_gmr18_xhd3.json', 'assets/maps/iberia.sqlite'))
                  and not (Path(sys._MEIPASS)/'default_data').exists())
        window = ProductWindow(recording_directory=folder/'recordings', reception_port=0)
        window.resize(1600,1000)
        window.show()
        pump(150)
        check('Three workspaces start with an empty scene and normal mode', window.spaces.count()==3 and
              not window.test_mode.isChecked() and not window.editor.configuration.sensors and not window.editor.configuration.vessels)
        check('Test mode control lives in Simulator and Console shows only a notice',
              window.simulation_page.isAncestorOf(window.test_mode) and not window.console.isAncestorOf(window.test_mode)
              and window.console_test_notice.isHidden())
        window.language_actions['en_GB'].trigger()
        window.language_actions['en_GB'].trigger()
        english_marked = window.language_actions['en_GB'].isChecked() and not window.language_actions['es_ES'].isChecked()
        window.language_actions['es_ES'].trigger()
        check('Language menu marks the selected language and follows language changes',
              english_marked and window.language_actions['es_ES'].isChecked() and not window.language_actions['en_GB'].isChecked())
        check('An empty scenario has no mandatory origin dialog and no active cancellation tool',
              not window.editor.origin_confirmed and window._origin_dialog is None and not window.cancel_tool_action.isEnabled())
        from . import __version__
        check('The window exposes the exact source version', __version__ in window.windowTitle(), version=__version__)
        if app.platformName() == 'windows':
            verify_status_bar_and_about(__version__)
            verify_batch_help()
        check('Main and application use the Coastal Fusion window icon',
              not window.windowIcon().pixmap(32, 32).isNull() and
              window.windowIcon().cacheKey() == app.windowIcon().cacheKey())
        check('Analysis starts at the source chooser with a hidden single-row metrics header',
              window.analysis.stack.currentWidget() is window.analysis.welcome
              and window.analysis.metrics.verticalHeader().isHidden())
        check('No ordinary clock selector or Analysis execution selector remains', not hasattr(window,'clock_mode') and
              not hasattr(window.analysis,'execution_selector'))
        check('Advanced Live controls are absent from the ordinary product',
              not any(hasattr(window, name) for name in ('guide_button','quick_dock','quick_panel','quick_speed','quick_course')))
        check('The offline atlas opens without tile workers', window.console_map._atlas is not None and
              not hasattr(window.console_map,'_tile_loader'))
        capture('01-empty-iberian-map')

        window.source_history_action.trigger()
        pump()
        history = window._source_history_dialog
        check('Empty historical-source view opens and identifies its empty state', history.isVisible() and
              history.empty_label.isVisible() and history.sources_table.rowCount()==0)
        history.close()
        click(window.receive_button)
        endpoints.update((window.receiver.endpoint, window.receiver.control_endpoint))
        empty_capture = window.receiver.recording_path
        empty_time = window.receiver.current_time
        press_f6()
        pump(250)
        waiting = window.receiver.statistics()
        check('Empty reception creates no scientific cycles or advancing logical clock',
              window.receiver.latest_snapshot is None and waiting['time']==empty_time and waiting['snapshot_cache']==0 and waiting['frames_received']==0,
              initial_time=empty_time, current_time=waiting['time'])
        check('F6 is discoverable and idle reception does not start or pause a clock',
              'F6' in window.pause_experiment_action.toolTip() and
              window.pause_experiment_action.shortcut().toString() == 'F6' and
              any(window.pause_experiment_action in menu.actions() for menu in window.menuBar().findChildren(QtWidgets.QMenu)) and
              not window.pause_experiment_action.isEnabled() and not waiting['paused'])
        click(window.stop_receive_button)
        stopped_time = window.receiver.current_time
        pump(250)
        empty_threads = [worker.name for worker in threading.enumerate() if worker.is_alive() and worker.name.startswith('reception-')]
        check('Stopping empty reception freezes time and releases its owned sockets and workers',
              not window.receiver.is_active and window.receiver.current_time==stopped_time and not empty_threads and
              not owned_tcp({os.getpid()}, endpoints)['owned_sockets'])
        with RecordingReader(empty_capture) as reader:
            check('An empty closed capture contains no invented reports or publications', reader.report_count==reader.snapshot_count==0)
        recordings.append(str(empty_capture))

        demonstration = ScenarioConfig.load(window.editor.catalog.demonstration_path)
        demonstration.validate(require_sources=True)
        check('The packaged external Cartagena demonstration has six vessels and three sources',
              len(demonstration.vessels)==6 and {source.kind for source in demonstration.sensors}=={'radar','ais','eoir'},
              path=str(window.editor.catalog.demonstration_path))
        examples = list(window.editor.catalog.demonstration_path.parent.glob('*.json'))
        check('Packaged scenarios are shared and contain no policy or publication override',
              {example.stem for example in examples} >= {'cartagena_demonstration', 'cartagena_retardos_experimentales',
                  'fast_target_demonstration', 'cartagena_evaluacion_integral'} and all(
              not any(word in example.stem for word in ('dev14', 'available', 'reference'))
              and not {'temporal_mode', 'fusion_period', 'cycle_interval', 'data_group_wait', 'group_timeout'}.intersection(
                  json.loads(example.read_text(encoding='utf-8-sig'))) for example in examples))
        integral_path = window.editor.catalog.demonstration_path.with_name('cartagena_evaluacion_integral.json')
        integral = ScenarioConfig.load(integral_path)
        integral.validate(require_sources=True)
        check('The packaged integral evaluation opens from the scenario library',
              any(item.path == integral_path.resolve() for item in window.editor.catalog.list_library())
              and {source.kind for source in integral.sensors if source.enabled} == {'radar', 'ais', 'eoir'},
              path=str(integral_path), seconds=integral.duration, seed=integral.seed)
        from unittest.mock import patch
        from tempfile import TemporaryDirectory
        from .profiles import profile_directory
        check('Example and profile resources and the recording folder resolve independently',
              integral_path.parent == data_root()/'scenarios'/'Examples' and
              profile_directory() == data_root()/'profiles' and
              window.editor.catalog.recordings_dir == recordings_directory())
        library = folder/'file-libraries'
        library.mkdir()
        ScenarioConfig(name='External exercise').save_scenario(library/'external.json')
        profile_raw = (profile_directory()/'garmin_gmr18_xhd3.json').read_text(encoding='utf-8-sig')
        (library/'external-profile.json').write_text(profile_raw, encoding='utf-8')
        window.catalog.ensure_directory('own')
        with (TemporaryDirectory(prefix='verification-', dir=window.catalog.user_root) as scenario_directory,
              TemporaryDirectory(prefix='verification-', dir=profile_directory()) as sensor_directory):
            scenario_folder, sensor_folder = Path(scenario_directory), Path(sensor_directory)
            ScenarioConfig(name='Continuous').save_scenario(scenario_folder/'harbour.json')
            (sensor_folder/'radar').mkdir()
            (sensor_folder/'radar'/'nested.json').write_text(profile_raw, encoding='utf-8')
            with patch.object(QtWidgets.QFileDialog, 'getExistingDirectory', side_effect=[scenario_directory, sensor_directory]):
                window.choose_scenario_directory()
                window.editor.choose_profile_directory()
            window.editor.sensor_profile.setCurrentIndex(1)
            relative_card = f'{sensor_folder.name}\\radar\\nested.json' in window.editor.sensor_profile_info.toPlainText()
            window.editor.open_external_profile(library/'external-profile.json')
            external_card = window.editor.sensor_profile_info.toPlainText()
            window.open_scenario(library/'external.json')
            i18n.set_language('en_GB', persist=False)
            i18n.set_language('es_ES', persist=False)
            check('Profile and scenario folders persist independently and external files leave them unchanged',
                  relative_card and 'external-profile.json' in external_card and str(library) not in external_card
                  and private_settings().value('scenarioDirectory') == scenario_directory
                  and private_settings().value('sensorProfileDirectory') == sensor_directory
                  and window.scenario_library.findText('Continuous') > 0)
        private_settings().remove('scenarioDirectory')
        private_settings().remove('sensorProfileDirectory')
        window.editor.reload_sensor_profiles(profile_directory())
        window.new_scenario()
        window._reload_scenario_library()
        window.spaces.setCurrentIndex(0)
        pump()
        session_width = window.session_name.width()
        window.test_mode.setChecked(True)
        pump()
        check('Test mode notice retains the width of the session field',
              window.console_test_notice.isVisible() and window.session_name.width() == session_width)
        window.test_mode.setChecked(False)
        places = window.console_map._atlas.metadata['places']
        expected_places = {'Cartagena','Cádiz','Ferrol','Barcelona','Vigo','Valencia','Algeciras','Lisboa',
                           'Baleares','Canarias','Ceuta','Melilla','Alborán','Chafarinas','Vélez de la Gomera','Alhucemas'}
        check('The single offline atlas includes all sixteen named areas', expected_places.issubset(places), places=sorted(places))
        for name in ('Baleares','Canarias','Ceuta','Melilla','Alborán','Chafarinas','Vélez de la Gomera','Alhucemas'):
            place = places[name]
            latitude, longitude = place['latitude'], place['longitude']
            bounds = place.get('bbox', (longitude-.06,latitude-.06,longitude+.06,latitude+.06))
            resolution = 3 if max(bounds[2]-bounds[0], bounds[3]-bounds[1]) < .2 else 200
            view = window.console_map._atlas.query(bounds, resolution)
            check(name+' has offline geometry in its named-area view', bool(view.features), feature_count=len(view.features))

        scene = config()
        window.editor.set_configuration(scene)
        window._editor_changed(scene)

        window.apply_preferences({**window.preferences, 'show_legend':False})
        pump()
        check('Legend preference hides every map legend and persists', not desktop_controls.load_presentation()['show_legend'] and
              all(not widget._legend.isVisible() for widget in (window.console_map,window.sim_map,window.analysis.map)))
        window.apply_preferences({**window.preferences, 'show_legend':True})
        legend_button = window.console_map._legend_button
        auto_fit_button = window.console_map._auto_fit_button
        check('Console map exposes L by A without a legend tooltip',
              window.console_map._legend.isVisible() and not window.console_map._legend.toolTip()
              and legend_button.isVisible() and legend_button.isChecked() and auto_fit_button.isVisible()
              and bool(legend_button.toolTip()))
        click(legend_button)
        check('Clicking L hides and saves the legend in both applicable maps',
              not window.console_map._legend.isVisible() and not legend_button.isChecked()
              and not window.analysis.map._legend_button.isChecked()
              and not desktop_controls.load_presentation()['show_legend'])
        click(legend_button)
        check('Clicking L again restores the saved visible legend',
              window.console_map._legend.isVisible() and legend_button.isChecked()
              and desktop_controls.load_presentation()['show_legend'])
        window.spaces.setCurrentIndex(2)
        pump()
        check('Analysis offers individual recordings and campaigns before a source is loaded',
              window.analysis.open_button.isVisible() and window.analysis.campaign_open.isVisible())
        def visible_menu_entries(menu_title):
            menu = next(action.menu() for action in window.menuBar().actions() if action.text() == i18n.tr(menu_title))
            return {action.text() for action in menu.actions() if action.isVisible()}
        check('Analysis presents its own file commands',
              i18n.tr('Open recording…') in visible_menu_entries('File') and
              i18n.tr('Scenario parameters…') not in visible_menu_entries('File'))
        from .map_credits import MapCreditsDialog
        credits = MapCreditsDialog(window)
        check('Map footer and credits identify all geographic sources',
              'IGN/SCNE' in window.console_map._attribution.text() and
              all(name in credits.browser.toPlainText() for name in ('IGN/SCNE', 'DGT Portugal', 'Natural Earth', 'OpenStreetMap')))
        credits.deleteLater()
        window.spaces.setCurrentIndex(0)
        pump()
        canvas = window.console_map
        origin = canvas._origin()
        canvas.auto_fit()
        pump()
        fitted = canvas.camera_state()
        canvas.setRange(xRange=(1000,1100), yRange=(2000,2100), padding=0)
        pump()
        zoomed = canvas.camera_state()
        click(auto_fit_button)
        after = canvas.camera_state()
        check('A restores map auto-fit and keeps the legend preference and geographic origin',
              not math.isclose(zoomed['meters_per_pixel'],fitted['meters_per_pixel'])
              and math.isclose(after['meters_per_pixel'],fitted['meters_per_pixel'])
              and all(math.isclose(value,expected,abs_tol=1e-7)
                      for value,expected in zip(after['center'],fitted['center']))
              and canvas._origin()==origin and desktop_controls.load_presentation()['show_legend']
              and canvas._attribution.isVisible())
        window.spaces.setCurrentIndex(1)
        pump()
        check('Simulator has no legend and exposes scenario commands',
              not window.sim_map._legend.isVisible() and not window.sim_map._legend_button.isVisible() and
              window.sim_map._auto_fit_button.isVisible() and
              i18n.tr('Scenario parameters…') in visible_menu_entries('File') and
              i18n.tr('Open recording…') not in visible_menu_entries('File'))
        window.sim_map.set_editing_enabled(True)
        window.sim_map.set_editable_selection([])
        window.sim_map.refresh()
        coverage = window.sim_map.items_by_layer.get('coverage', [])
        outlines = [item for item in coverage if hasattr(item, 'opts') and item.opts.get('pen') is not None and
                    item.opts['pen'].style()==QtCore.Qt.PenStyle.DashLine]
        check('All three sensor coverage outlines exist before a drag or selection', len(outlines)==3,
              visible_coverage_items=len(coverage))

        prepared = window.editor.configuration
        vessel = prepared.vessels[0]
        window.editor.set_editable_selection([('vessel', vessel.truth_id)])
        clean_title = window.windowHandle().title()
        window.copy_action.trigger()
        window.paste_action.trigger()
        pasted = window.editor.configuration
        dirty_title = window.windowHandle().title()
        check('Object paste creates an independent vessel identity in one undo command',
              len(pasted.vessels) == len(prepared.vessels)+1 and
              pasted.vessels[-1].truth_id != vessel.truth_id and pasted.vessels[-1].identity != vessel.identity)
        window.undo_action.trigger()
        check('Undo restores the complete scenario before paste', window.editor.configuration == prepared)
        window.redo_action.trigger()
        check('Redo preserves the identifiers allocated by paste', window.editor.configuration == pasted)
        with TemporaryDirectory(prefix='verification-', dir=window.catalog.user_root) as scenario_directory:
            window.editor.save_scenario(Path(scenario_directory)/'saved-scenario.json')
        check('An asterisk follows the version only while an actual scenario edit is unsaved',
              clean_title.strip().endswith(__version__) and dirty_title.endswith(' *') and
              not window.isWindowModified() and window.windowHandle().title().strip() == clean_title.strip(),
              clean=clean_title, edited=dirty_title, saved=window.windowHandle().title())
        window.undo_action.trigger()

        def press_f5():
            # A synthetic map click does not restore native activation after
            # the vessel dialog closes. F5 needs the active Qt window.
            window.showNormal()
            window.raise_()
            window.activateWindow()
            QtWidgets.QApplication.setActiveWindow(window)
            window.setFocus()
            pump(100)
            QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_F5)
            pump()

        count = len(window.editor.configuration.vessels)
        press_f5()
        form = window._vessel_dialog
        check('F5 opens the prepared-simulator form with explicit zero speed', form is not None and
              form.vessel_configuration().initial_state[1]==form.vessel_configuration().initial_state[3]==0)
        verify_creation_form(form, 'F5', screenshot=True)
        click(form.pick_button)
        check('F5 map placement uses the single prepared form mode', window.sim_map.interaction_mode=='place_vessel_form')
        window.sim_map.setRange(xRange=(-500,1500),yRange=(-500,1500),padding=0)
        pump()
        map_click(window.sim_map, 400, 300)
        created = window.editor.configuration.vessels[-1]
        check('One map placement creates exactly one stationary vessel and closes the form',
              len(window.editor.configuration.vessels)==count+1 and window._vessel_dialog is None and
              created.initial_state[1]==created.initial_state[3]==0)
        press_f5()
        form = window._vessel_dialog
        check('F5 reopens the vessel form after map placement', form is not None and form.isVisible())
        click(form.pick_button)
        QtTest.QTest.keyClick(window.sim_map, QtCore.Qt.Key.Key_Escape)
        pump()
        check('Escape cancels prepared vessel placement without adding another object', window._vessel_dialog is None and
              window.sim_map.interaction_mode=='select' and len(window.editor.configuration.vessels)==count+1)

        editor_tab = window.editor.tabs.currentIndex()
        window.editor.tabs.setCurrentIndex(window.editor.PAGE_KEYS.index('Vessels'))
        pump()
        click(window.editor.add_vessel_button)
        check('Simulator Add vessel opens the same form before altering the scenario',
              window._vessel_dialog is not None and len(window.editor.configuration.vessels)==count+1)
        verify_creation_form(window._vessel_dialog, 'Simulator Add vessel')
        window.editor.tabs.setCurrentIndex(editor_tab)
        click(window._vessel_dialog.vector_button)
        window.sim_map.setRange(xRange=(-500,1500), yRange=(-500,1500), padding=0)
        pump()
        viewport = window.sim_map.viewport()
        start = window.sim_map.mapFromScene(window.sim_map.getViewBox().mapViewToScene(QtCore.QPointF(400,300)))
        end = window.sim_map.mapFromScene(window.sim_map.getViewBox().mapViewToScene(QtCore.QPointF(640,420)))
        QtTest.QTest.mousePress(viewport, QtCore.Qt.MouseButton.MiddleButton, pos=start)
        QtTest.QTest.mouseMove(viewport, end)
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.MouseButton.MiddleButton, pos=end)
        pump()
        origin, tip = window.sim_map._vessel_vector_start, window.sim_map._vessel_vector_end
        check('Prepared middle drag shows a velocity preview without creating a vessel',
              origin is not None and tip is not None and bool(window.sim_map.items_by_layer.get('tool_preview')) and
              len(window.editor.configuration.vessels)==count+1)
        horizon = window.sim_map.preferences.get('vector_seconds',60)
        expected = [origin[0], (tip[0]-origin[0])/horizon, origin[1], (tip[1]-origin[1])/horizon]
        QtTest.QTest.mouseClick(viewport, QtCore.Qt.MouseButton.RightButton, pos=end)
        pump()
        created = window.editor.configuration.vessels[-1]
        check('Right click creates one vessel with the configured graphical velocity',
              len(window.editor.configuration.vessels)==count+2 and
              all(abs(a-b)<1e-9 for a,b in zip(created.initial_state,expected)) and
              window._vessel_dialog is None and window.sim_map.interaction_mode=='select')
        capture('02-prepared-graphical-vessel')
        window.create_vessel_form()
        click(window._vessel_dialog.vector_button)
        map_click(window.sim_map,400,300,QtCore.Qt.MouseButton.MiddleButton)
        QtTest.QTest.keyClick(window.sim_map,QtCore.Qt.Key.Key_Escape)
        pump()
        check('Escape cancels a graphical vessel preview without creating an object',
              window._vessel_dialog is None and window.sim_map.interaction_mode=='select' and
              not window.sim_map.items_by_layer.get('tool_preview') and len(window.editor.configuration.vessels)==count+2)
        check('Workspace navigation and common pause stay above the dock area',
              window.navigation_toolbar.isVisible() and not window.navigation_toolbar.isMovable() and
              not window.navigation_toolbar.isFloatable() and window.spaces.tabBar().isHidden() and
              window.pause_experiment_action in window.experiment_toolbar.actions())

        # Reset only the private verification scenario; annotations are visual,
        # and these Qt actions must not submit measurements to the receiver.
        window.editor.set_configuration(scene)
        window._editor_changed(scene)
        shapes = {'point':[(100,100)], 'line':[(150,150),(450,250)],
                  'polygon':[(400,400),(650,400),(650,700)], 'circle':[(750,200),(850,300)]}
        scientific_before = deepcopy(window.editor.configuration.to_dict())
        for space in (0,1):
            window.spaces.setCurrentIndex(space)
            widget = window.console_map if space==0 else window.sim_map
            for kind, points in shapes.items():
                if space==0:
                    window._start_console_annotation(kind, label='Native '+kind)
                else:
                    window.editor.request_annotation(kind)
                widget.setRange(xRange=(-500,1500),yRange=(-500,1500),padding=0)
                pump()
                for east,north in points:
                    map_click(widget,east,north)
                if kind!='point':
                    QtTest.QTest.keyClick(widget,QtCore.Qt.Key.Key_Return)
                    pump()
            annotations = window._console_annotations if space==0 else window.editor.configuration.annotations
            check(('Console' if space==0 else 'Simulator')+' annotations support four shapes through Qt map input',
                  {item['kind'] for item in annotations}==set(shapes))
        scientific_after = deepcopy(window.editor.configuration.to_dict())
        scientific_before.pop('annotations', None)
        scientific_after.pop('annotations', None)
        check('Annotations do not alter scientific configuration or submit sensor observations',
              scientific_after==scientific_before and window.receiver.statistics()['frames_received']==0 and
              window.receiver.latest_snapshot is None)
        window.editor.set_configuration(scene)
        window._editor_changed(scene)
        window.spaces.setCurrentIndex(0)
        before = deepcopy(window.editor.configuration.to_dict())
        for name in ('Cartagena','Vigo','Lisboa'):
            place = window.console_map._atlas.metadata['places'][name]
            east,north = geographic_to_enu(place['latitude'],place['longitude'],window.sim_map._origin())
            window.sim_map.setRange(xRange=(east-4000,east+4000),yRange=(north-3000,north+3000),padding=0)
            restored = enu_to_wgs84(east,north,*window.sim_map._origin())
            check(name+' viewport preserves WGS84 and physical objects', abs(restored[0]-place['latitude'])<1e-8 and
                  abs(restored[1]-place['longitude'])<1e-8 and window.editor.configuration.to_dict()==before)
        window.sim_map.auto_fit()

        click(window.receive_button)
        endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
        normal = window.receiver.recording_path
        check('Normal reception records before Simulator starts', normal is not None and normal.is_file())
        run_scenario()
        check('Stopping Simulator does not split normal recording', window.receiver.is_active and window.receiver.recording_path==normal)
        run_scenario()
        check('Second normal execution uses the same recording', window.receiver.recording_path==normal)
        click(window.stop_receive_button)
        with RecordingReader(normal) as reader:
            frozen_count = reader.snapshot_count,reader.report_count
            check('Normal recording contains both causal worlds', len(reader.executions())==2)
        pump(1200)
        with RecordingReader(normal) as reader:
            check('Stopped reception never appends to its closed capture', (reader.snapshot_count,reader.report_count)==frozen_count)
        recordings.append(str(normal))
        capture('02-normal-capture-closed')

        window.spaces.setCurrentIndex(1)
        click(window.test_mode)
        window.spaces.setCurrentIndex(0)
        check('Simulator Test mode enables the shared Console notice',
              window.receiver.test_mode and not window.console_test_notice.isHidden())
        window.console_processing.setCurrentIndex(window.console_processing.findData('available'))
        click(window.receive_button)
        endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
        check('Test reception waits without creating an empty file', window.receiver.recording_path is None)
        test_files, track_sets = [],[]
        for rate in (1, 10):
            run_scenario(rate)
            path = window.receiver.last_recording_path
            test_files.append(path)
            with RecordingReader(path) as reader:
                effective = reader.executions()[0]['configuration']
                check('Console records effective available with fixed one-second publications',
                      effective.get('temporal_mode') == 'available' and effective['fusion_period'] == 1.)
                frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
                track_sets.append(sorted({track.number for frame in frames for track in frame.tracks}))
                check('Test capture starts at zero and contains a closed expiry tail', frames[0].time==0 and not frames[-1].tracks)
                check('Unreferenced post-run tail has no invented GOSPA', all(frame.metrics.gospa is None for frame in frames if frame.time>scene.duration))
            check('Test receiver remains available between files', window.receiver.is_active and window.receiver.recording_path is None)
        check('Successive tests produce separate files with continuous canonical IDs', test_files[0]!=test_files[1] and track_sets==[['TR001'],['TR002']], track_sets=track_sets)
        recordings.extend(str(path) for path in test_files)

        window.spaces.setCurrentIndex(2)
        analysis = window.analysis
        verify_reload(test_files[0])
        analysis.open_recording(test_files[0])
        previous = analysis.reader
        check('First synthetic study is still loading when the next recording is requested',
              analysis.loading is not None)
        analysis.open_recording(test_files[-1])
        study = wait_recording(test_files[-1])
        gospa, age = [next(p for p in study.panels if p.spec.query.metric == key)
                      for key in ('gospa', 'aoi')]
        study.activate(age)
        wait_until(lambda: not study.jobs.pending, 'Historical track inventory')
        editor = study.editor
        tracks = editor.groups['tracks'].model.rows
        check('Consecutive recording opens display only the requested study and track catalogue',
              analysis.source.currentData() is analysis.recording and analysis.reader is not previous
              and analysis.recording_source.path == test_files[-1].resolve()
              and analysis.reader is analysis.recording_source.reader
              and analysis.reader.path == analysis.recording_source.read_path
              and {item.identifier for item in tracks} == {'TR002'}
              and all(panel.spec.query.scopes == frozenset(study.scopes) for panel in study.panels),
              source=str(analysis.recording_source.path), tracks=sorted(t.identifier for t in tracks))
        attributes = ('radar_position', 'ais_position', 'ais_identity', 'eoir_classification')
        editor.attr.setCurrentIndex(editor.attr.findData('all'))
        editor.attributes.set_selected(attributes)
        editor.individual.setChecked(True)
        editor.mean.setChecked(False)
        click(study.apply_btn)
        wait_until(lambda: not study.jobs.pending, 'Applying four individual AoI attributes')
        check('Four independent AoI attributes are available in the active study',
              set(age.spec.query.attributes) == set(attributes) and age.spec.query.mode == 'individual'
              and {s.attribute for s in age.entries} == set(attributes)
              and all(s.entity and s.entity.identifier == 'TR002' for s in age.entries),
              attributes=sorted(s.attribute for s in age.entries))
        published = {s.attribute:(s.x, s.y) for s in age.entries}
        study.calculate(age, replace(age.spec.query, tracks=frozenset(tracks), evolution=True))
        wait_until(lambda: not study.jobs.pending, 'Loading the reconstructed AoI series')
        analysis.set_frame(analysis.frame_count-1)
        check('Historical AoI retains an expired canonical track and distinguishes reconstruction',
              analysis.aoi_track.findData('TR002') >= 0 and not analysis.frame(analysis.index).tracks
              and any(s.key.startswith('history|') for s in age.entries)
              and all(s.entity.identifier == 'TR002' for s in age.entries)
              and {s.attribute:(s.x, s.y) for s in age.entries if not s.key.startswith('history|')} == published)
        eligible = [i for i in range(analysis.frame_count) if analysis.frame(i).truth and analysis.frame(i).tracks]
        analysis.set_frame(eligible[-1])
        page = visible_map()
        scene_rows = page.canvas.scene.rows
        check('Recorded reference shows only the selected publication positions',
              'references' in page.spec.layers and 'reference_history' not in page.spec.layers and
              sorted((r['x'],r['y']) for r in scene_rows if r['kind']=='object' and r['drawn']) ==
              sorted((point.state[0],point.state[2]) for point in analysis.frame(analysis.index).truth)
              and not any(r['kind']=='reference_history' and r['drawn'] for r in scene_rows))
        page.layers.set_selected(set(page.layers.selected()) - {'references'})
        click(page.apply)
        wait_until(lambda: not page.loading, 'Disabling the recorded reference')
        page.canvas.repaint()
        check('Disabling reference removes symbols and labels',
              'references' not in page.canvas.spec.layers
              and not any(r['kind']=='object' and r['drawn'] for r in page.canvas.scene.rows)
              and not any(key[0]=='object' for key, _, _ in page.canvas.targets))
        target = next(pos for key,pos,box in page.canvas.targets if key == ('track','TR002') and box is None)
        QtTest.QTest.mouseClick(page.canvas, QtCore.Qt.MouseButton.LeftButton,
                                pos=(target*page.canvas.scale).toPoint())
        wait_until(lambda: window.properties_dock.isVisible() and window.properties.title.text() == 'TR002',
                   'Inspecting the selected map symbol')
        inspector = window.properties
        check('Inspector shows a single canonical identity and contributing sources in Summary',
              inspector.title.text() == 'TR002' and bool(inspector.sources.text())
              and inspector.tabs.count() == 2 and inspector.tabs.currentIndex() == 0)
        capture('03a-inspector-summary', window.properties_dock)
        original_width = window.properties_dock.width()
        window.resizeDocks([window.properties_dock], [240], QtCore.Qt.Orientation.Horizontal)
        pump(50)
        check('Narrow Inspector Summary keeps all operational groups in the available width',
              inspector.title.isVisible() and inspector.status.isVisible()
              and all(value.width() > 0 for _, value in inspector.summary_fields.fields.values()))
        capture('03a-inspector-summary-narrow', window.properties_dock)
        window.resizeDocks([window.properties_dock], [original_width], QtCore.Qt.Orientation.Horizontal)
        pump(50)
        inspector.tabs.setCurrentIndex(1)
        window.analysis.set_frame(max(eligible[0],eligible[-1]-1))
        wait_until(lambda: not page.loading and inspector.in_track_reports and inspector.history.count() > 0,
                   'Loading Inspector reports at the selected publication')
        check('Inspector keeps the Reports view while the selected track is still present',
              inspector.in_track_reports and inspector.history.count() > 0)
        capture('03a-inspector-reports', window.properties_dock)
        inspector.tabs.setCurrentIndex(0)
        click(analysis.back_to_charts)
        samples = [analysis.frame(i).metrics for i in range(analysis.frame_count)]
        series, = gospa.entries
        check('GOSPA connector preserves recorded valid values and missing-reference gaps',
              series.connect and series.x == tuple(m.time for m in samples)
              and series.y == tuple(m.gospa for m in samples)
              and None in series.y and 'referencia' in gospa.reading(series.x[-1]))
        publication = samples[eligible[0]].time
        hover_publication(gospa, publication, samples[eligible[0]].gospa)
        check('Graph point values appear alongside the synchronised chart cursor',
              gospa.chart._cursor == age.chart._cursor == study._reading == publication
              and study.feedback.isVisible() and study.feedback.value == gospa.reading(publication)
              and 'GOSPA' in study.feedback.value and study.timestamp.text())
        # The current editor snaps near data, but leaves the cursor free in a gap.
        study.navigate(age, 0., 2.)
        hover_publication(gospa, .5)
        check('Free chart cursor between publications never invents a sample',
              math.isclose(study._reading, .5) and 'Sin muestra' in study.feedback.value)
        hover_publication(age, 1.001)
        check('AoI snaps to a nearby publication without altering stored ages',
              age.chart._cursor == 1. and 'TR002' in study.feedback.value
              and all((s.x,s.y) == published[s.attribute] for s in age.entries
                      if not s.key.startswith('history|')))
        click(analysis.fit_button)

        def wheel(graph, *, shift=False):
            chart = graph.chart
            point = chart.plot_rect().center()
            event = QtGui.QWheelEvent(point, chart.mapToGlobal(point),
                QtCore.QPoint(), QtCore.QPoint(0, 120), QtCore.Qt.MouseButton.NoButton,
                QtCore.Qt.KeyboardModifier.ShiftModifier if shift else QtCore.Qt.KeyboardModifier.NoModifier,
                QtCore.Qt.ScrollPhase.NoScrollPhase, False)
            app.sendEvent(chart, event)
            app.processEvents()
            return chart.time_range

        graphs = (gospa, age)
        for label, graph in zip(('GOSPA','AoI'), graphs):
            whole = graph.chart.time_range
            zoom = wheel(graph)
            check(f'{label} wheel zooms linked time axes',
                  zoom[1]-zoom[0] < whole[1]-whole[0] and all(g.chart.time_range == zoom for g in graphs))
            panned = wheel(graph, shift=True)
            check(f'{label} Shift+wheel pans the linked publication window without changing its span',
                  panned[0] < zoom[0] and math.isclose(panned[1]-panned[0], zoom[1]-zoom[0])
                  and all(g.chart.time_range == panned for g in graphs))
            inspected_index = analysis.index
            analysis.set_frame(inspected_index + 1)
            check(f'{label} manual interval survives navigation to the next publication',
                  all(g.chart.time_range == panned and g.chart._cursor == analysis.frame(analysis.index).time
                      for g in graphs))
            capture('03b-analysis-manual-scales-'+label.lower())
            analysis.set_frame(inspected_index)
            QtTest.QTest.mouseDClick(graph.chart, QtCore.Qt.MouseButton.LeftButton,
                                     pos=graph.chart.plot_rect().center().toPoint())
            check(f'{label} double click restores the shared useful interval',
                  all(g.chart.time_range == whole for g in graphs))

        # Build the three independent component views with the same controls
        # as the operator. Ordinates now autoscale to the visible series.
        for graph in graphs:
            click(graph.fold_btn)
        components = {}
        order = analysis.reader.configuration['metrics']['p']
        for field in ('localisation','missed','false'):
            analysis._add('components')
            wait_until(lambda: not study.jobs.pending, 'Component editor')
            study.editor.parts.set_selected([field])
            click(study.apply_btn)
            wait_until(lambda: not study.jobs.pending, 'Applying '+field)
            panel = study.current
            shown = [s for s in panel.entries if s.key not in panel.spec.hidden]
            check(f'GOSPA {field} preserves recorded values and cost units',
                  panel.spec.query.metric == 'components' and len(shown) == 1
                  and shown[0].unit == cost_unit(order) and shown[0].style_key == field
                  and shown[0].x == series.x and shown[0].y == tuple(getattr(m,field) for m in samples))
            components[field] = panel
        app.processEvents()
        plots = [panel.chart for panel in components.values()]
        rects = [plot.plot_rect() for plot in plots]
        check('All three GOSPA component plots reserve aligned legible space',
              all(rect.height() >= 45. for rect in rects)
              and len({(rect.left(),rect.width()) for rect in rects}) == 1)
        check('GOSPA component plots align time while preserving independent cost scales',
              len({p._y_range for p in plots}) > 1 and len({p.time_range for p in plots}) == 1)
        capture('03b-gospa-components')
        stamps = [m.time for m in samples if m.gospa is not None]
        for _ in range(8):
            for stamp in stamps:
                hover_publication(components['localisation'], stamp)
                if not all(p._cursor == stamp for p in plots):
                    raise AssertionError(f'Component cursor diverged at {stamp}')
        app.sendEvent(plots[0], QtCore.QEvent(QtCore.QEvent.Type.Leave))
        check('Repeated GOSPA hover restores one playback guide per component',
              all(p._cursor == analysis.frame(analysis.index).time for p in plots)
              and [p.plot_rect() for p in plots] == rects)
        initial = plots[0].time_range
        common = wheel(components['false'])
        check('Component wheel zooms all linked time axes together',
              common != initial and all(p.time_range == common for p in plots))
        for name, panel in components.items():
            panel.link_action.trigger()
            independent = wheel(panel)
            check(f'Unlinking {name} permits independent zoom without moving the other components',
                  not panel.spec.linked and independent != common
                  and all(other.time_range == common for other in plots if other is not panel.chart))
            panel.link_action.trigger()
            common = panel.chart.time_range
            check(f'Relinking {name} restores a shared time range',
                  panel.spec.linked and all(other.time_range == common for other in plots))
        capture('03b-gospa-component-manual-scales')
        for panel in components.values():
            study.remove(panel)
        for graph in graphs:
            click(graph.fold_btn)
        click(analysis.fit_button)
        menu = gospa.extra.menu()
        menu.popup(gospa.extra.mapToGlobal(gospa.extra.rect().bottomLeft()))
        wait_until(menu.isVisible, 'Chart options menu')
        check('Graph menu contains only current application plotting actions',
              [a.text() for a in menu.actions() if not a.isSeparator()] ==
              ['Configurar', 'Añadir a figura…', 'Duplicar', 'Subir', 'Bajar', 'Ajustar vista',
               'Información de la gráfica', 'Eliminar panel', 'Vincular tiempo', 'Ver toda la grabación'])
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key.Key_Escape)
        page = visible_map()
        page.select('track','TR002')
        reports = analysis.reader.reports(limit=200)
        for kind in ('radar', 'ais', 'eoir'):
            received_report = next(row for row in reports if row.kind == kind)
            for _ in range(4):
                window._inspect_from_space(2, window._select_report, received_report.report_id)
                inspector.open_technical_details()
                pump(20)
                inspector.technical_dialog.close()
                window.refresh_properties()
            detail = inspector.report_detail
            check('Inspector separates the structured original '+kind+' fields from report processing',
                  detail.original_fields.fields and 'observed_at' in detail.processing_fields.fields
                  and detail.raw_message == received_report.message_text
                  and detail.findChild(QtWidgets.QPlainTextEdit) is None and inspector.tabs.currentIndex() == 1 and not errors)
            capture(f'04b-inspector-{kind}', window.properties_dock)
        check('EOIR RangeBearing keeps azimuth without an invented range',
              'azimuth' in detail.original_fields.fields and 'range' not in detail.original_fields.fields
              and detail.original_fields.fields['azimuth'][1].text().endswith(' deg')
              and set(detail.converted_fields.fields) == {'decoded_bearing'}
              and detail.converted_fields.fields['decoded_bearing'][0].text() == i18n.tr('Bearing from east'))
        ray = next((segment for segment in analysis.map._segment_hits
                    if segment[2] == ('report', received_report.report_id)), None)
        check('EOIR ray retains the received direction with a finite selectable extent',
              ray is not None and 0 < math.dist(ray[0], ray[1]) < math.inf
              and abs(math.remainder(math.atan2(ray[1][1]-ray[0][1], ray[1][0]-ray[0][0])
                                     - received_report.values[0], math.tau)) < 1e-8)
        map_time = analysis.map.presentation_now
        anchored_report = next((row for row in reports if row.kind == 'eoir' and row.track_number
                                and row.incorporated_at is not None and row.incorporated_at <= map_time), None)
        if anchored_report is not None:
            window._inspect_from_space(2, window._select_report, anchored_report.report_id)
            anchored_ray = next((segment for segment in analysis.map._segment_hits
                                 if segment[2] == ('report', anchored_report.report_id)), None)
            positions = [(now, state) for now, state in analysis.map._history_by_track.get(
                (anchored_report.execution_id, anchored_report.track_number), ())
                if state is not None and now <= map_time]
            before = [(now, state) for now, state in positions if now <= anchored_report.incorporated_at]
            if anchored_ray is not None and positions:
                instant, (east, vx, north, vy) = before[-1] if before else positions[0]
                dt = max(0.0, anchored_report.incorporated_at-instant)
                angle = anchored_report.values[0]
                origin = anchored_ray[0]
                projected = (east+dt*vx-origin[0])*math.cos(angle)+(north+dt*vy-origin[1])*math.sin(angle)
                check('Associated EOIR ray stops at the projection of a published estimate',
                      projected > 0 and math.isclose(math.dist(*anchored_ray[:2]), projected, abs_tol=1e-7))
        window._inspect_from_space(2, window._select_track, 'TR002')
        def technical_rows():
            inspector.open_technical_details()
            rows = {path: item for path, item in inspector.technical_fields._paths().items()}
            inspector.technical_dialog.close()
            return rows

        inspected = technical_rows()
        uncertainty_label, uncertainty_value = inspector.summary_fields.fields['position_uncertainty']
        check('Track Summary keeps uncertainty and moves internal state and maintenance behind technical details',
              set(inspector.summary_fields.fields) >= {'position', 'movement', 'last_observation', 'position_uncertainty'}
              and uncertainty_value.text().endswith(' m') and uncertainty_label.toolTip()
              and ('predicted',) in inspected and all(('internal', field) in inspected for field in
                  ('state', 'covariance', 'internal_time', 'distinct_hits')))
        check('Track technical details are accessible in Reports without placing controls on Summary',
              inspector.technical_button.parent() is inspector.tabs.widget(1) and not inspector.technical_button.isVisible())
        eoir_sources = {sensor.source_id for sensor in scene.sensors if sensor.kind == 'eoir'}
        check('EOIR technical support has no calculated geometry or interleaved original message',
              any(len(path) == 2 and path[0] == 'sources' and path[1] in eoir_sources for path in inspected)
              and all(path[-1] not in {'geometry', 'original_measurement'} for path in inspected
                      if len(path) >= 3 and path[0] == 'sources' and path[1] in eoir_sources))
        inspector.open_technical_details()
        capture('04a-inspector-technical', inspector.technical_dialog)
        inspector.technical_dialog.close()
        legend = window.analysis.map._legend
        legend_rects = [cell['rect'] for cell in legend._grid_cells()[0]]
        # A compact map hides the overlay instead of sizing the hidden widget.
        layout_width = legend.width() if legend.isVisible() else legend.sizeHint().width()
        check('Legend grid uses bounded non-overlapping cells',
              bool(legend_rects) and all(rect.left() >= 0 and rect.width() > 0 and
                  rect.right() <= layout_width for rect in legend_rects) and
              all(not first.intersects(second) for index, first in enumerate(legend_rects)
                  for second in legend_rects[index+1:]),
              overlay_visible=legend.isVisible(), layout_width=layout_width)
        def legend_cells(reference):
            analysis.map.set_reference_visibility(reference)
            return legend._grid_cells()[0]
        without_reference = legend_cells(False)
        with_reference = legend_cells(True)
        check('Reference legend row leaves the other columns fixed and fits both labels on one line',
              with_reference[:len(without_reference)] == without_reference
              and with_reference[-2]['lines'] == [i18n.tr('Reference')+':']
              and with_reference[-1]['lines'] == [i18n.tr('Vessel')]
              and with_reference[-2]['rect'].top() == with_reference[-1]['rect'].top())
        analysis.map.set_reference_visibility(analysis.truth_check.isChecked())
        inspector.tabs.setCurrentIndex(1)
        wait_until(lambda: inspector.history.count() > 0, 'Reading the selected track report history')
        check('Associated reports are chronological with source, kind and times without a technical ID list',
              inspector.history.count() > 0 and all(
                  inspector.history.item(index).data(QtCore.Qt.ItemDataRole.UserRole)[3].report_id
                  not in inspector.history.item(index).text() for index in range(inspector.history.count()))
              and [inspector.history.item(index).data(QtCore.Qt.ItemDataRole.UserRole)[0]
                   for index in range(inspector.history.count())] == sorted(
                   inspector.history.item(index).data(QtCore.Qt.ItemDataRole.UserRole)[0]
                   for index in range(inspector.history.count())))
        report_time = analysis.map.snapshot.time
        accepted = [row for row in analysis.reader.reports(limit=500)
                    if row.status == 'incorporated' and row.track_number and row.incorporated_at <= report_time]
        for kind in ('radar', 'ais'):
            selected_report = next(row for row in accepted if row.kind == kind)
            window._inspect_from_space(2, window._select_report, selected_report.report_id)
            inspected_report = inspector.report_detail.processing_fields.fields
            check(f'{kind} report shows compact times with field-level help',
                  all(inspected_report[field][0].text() == i18n.tr(label) and
                      inspected_report[field][0].toolTip() and '.' in inspected_report[field][1].text()
                      for field, label in (('observed_at', 'Observation'), ('received_at', 'Reception'),
                                           ('incorporated_at', 'Incorporation'))))
            if kind == 'ais':
                check('AIS report preserves communicated equipment class and raw sensor attributes',
                      (selected_report.ais_class is None or technical_rows()[('ais_class',)].text(1) == selected_report.ais_class)
                      and inspector.report_detail.raw_message == selected_report.message_text)
        window._inspect_from_space(2, window._select_track, 'TR002')
        window.analysis.map.track_reports_requested.emit('TR002')
        pump()
        associated = window._track_report_dialogs[-1]
        check('Track double-click signal opens the existing scoped report viewer',
              associated.isVisible() and associated.table.rowCount() > 0 and
              associated.at_time == window.analysis.map.snapshot.time)
        check('Associated report details contain only information available at the selected instant',
              all(row['incorporated_at'] <= associated.at_time and row['received_at'] <= associated.at_time
                  for row in associated.table._details))
        associated.close()
        pump()
        check('Closing associated reports releases its read-only reader', associated.reader.connection is None)
        window.spaces.setCurrentIndex(0)
        window.refresh()
        pump()
        source_table = window.sources_table
        appearance = [source_table.source_at(index)['source_id'] for index in range(source_table.rowCount())]
        header = source_table.horizontalHeader()
        QtTest.QTest.mouseClick(header.viewport(), QtCore.Qt.MouseButton.LeftButton,
            pos=QtCore.QPoint(header.sectionViewportPosition(0)+30, header.height()//2))
        pump()
        names = [source_table.item(index,0).text().casefold() for index in range(source_table.rowCount())]
        check('Source header click sorts names without losing source identifiers',
              bool(names) and names == sorted(names) and all(source_table.source_at(index)['source_id']
                  for index in range(source_table.rowCount())), names=names, sort_column=source_table._sort_column)
        source_table.restore_appearance_order()
        check('Source table restores session appearance order',
              [source_table.source_at(index)['source_id'] for index in range(source_table.rowCount())] == appearance)
        check('Receipt tooltip matches its fixed field and leaves raw clocks to technical details',
              all(source_table.item(index,4).text() in source_table.item(index,4).toolTip()
                  and 'Unix:' not in source_table.item(index,4).toolTip() for index in range(source_table.rowCount())))
        check('Source state combines connection and report activity in eight columns',
              source_table.columnCount() == 8 and source_table.headers[2] == 'State' and
              all(source_table.item(index,2).data(STATE_COLOR_ROLE)
                  for index in range(source_table.rowCount())))
        source_table.horizontalScrollBar().setValue(0)
        source_table.selectRow(0)
        pump()
        state_rect = source_table.visualRect(source_table.model().index(0,2))
        expected_pilot = source_table.item(0,2).data(STATE_COLOR_ROLE)
        pilot_image = source_table.viewport().grab().toImage()
        pixel_ratio = pilot_image.devicePixelRatio()
        observed_pilot = pilot_image.pixelColor(
            round((state_rect.left()+12)*pixel_ratio),
            round(state_rect.center().y()*pixel_ratio)).name()
        check('Selected source pilot retains its explicit state colour',
              source_table.item(0,2).isSelected() and observed_pilot == expected_pilot,
              expected=expected_pilot, observed=observed_pilot)
        check('Source error help identifies technical message rejection without a global tooltip',
              not source_table.toolTip() and
              source_table.horizontalHeaderItem(7).toolTip() == i18n.tr(TECHNICAL_ERROR_HELP))
        source_id = source_table.source_at(0)['source_id']
        window._inspect_from_space(0,window._select_sensor,source_id)
        check('Accepted registration stays available separately from connection state in the Inspector',
              inspector.summary_fields.fields['registration'][1].text() == i18n.tr('Accepted'))
        window.spaces.setCurrentIndex(2)
        window._inspect_from_space(2, window._select_track, 'TR002')
        capture('03-analysis-current-recording')
        for index,page in ((1,window.simulation_page),(2,window.analysis)):
            content = window.sim_map if index == 1 else analysis.recording.map_page.canvas
            window.workspace_windows.detach(index)
            host = window.workspace_windows.windows[index]
            wait_until(lambda: host.isVisible() and content.isVisible(), 'Detached workspace visibility')
            check('Detached workspace reuses the same widgets', host.centralWidget() is page)
            check('Detached workspace inherits the application icon', not host.windowIcon().pixmap(32,32).isNull())
            check('Detached workspace shows its content',page.isVisible() and content.isVisible())
            if index == 2:
                host.move(window.screen().availableGeometry().topLeft() + QtCore.QPoint(50,60))
                host.resize(1150,770)
                pump()
                geometry, size = host.geometry(), host.size()
                window.spaces.setCurrentIndex(1)
                window.spaces.setCurrentIndex(0)
                check('Detached Analysis keeps its live map in place across workspace switches',
                      content.isVisible() and content.scene is not None
                      and content.width() >= 500 and content.height() >= 270
                      and (host.geometry().topLeft()-geometry.topLeft()).manhattanLength() < 12)
            host.close()
            wait_until(lambda: window.spaces.widget(index) is page, 'Workspace restoration')
            check('Closing a detached workspace preserves reception and restores its tab',
                  window.spaces.widget(index) is page and window.receiver.is_active)
        window.spaces.setCurrentIndex(2)
        window.workspace_actions[2].trigger()
        host = window.workspace_windows.windows[2]
        wait_until(lambda: host.isVisible() and content.isVisible(), 'Reopening detached Analysis')
        check('Reopening detached Analysis restores map size and selection',
              host.size() == size and analysis.recording.map_page.selection == ('track','TR002'))
        window.workspace_actions[2].trigger()
        check('Analysis docks through its workspace action',
              2 not in window.workspace_windows.windows and window.spaces.widget(2) is analysis)
        view_menu = next(action.menu() for action in window.menuBar().actions()
                         if action.text() == i18n.tr('View'))
        windows_menu = next(action.menu() for action in view_menu.actions()
                            if action.text() == i18n.tr('Workspace windows'))
        check('Workspace windows only lists Simulator and Analysis',
              windows_menu.actions() == list(window.workspace_actions.values()))

        for panel in window._panel_docks:
            window.spaces.setCurrentIndex(0 if panel in (window.sources_dock,window.properties_dock) else 2)
            panel.show()
            content = panel.widget()
            panel.setFloating(True)
            pump()
            title = panel.titleBarWidget()
            check(f'{panel.objectName()} has explicit floating title-bar controls',
                  panel.isFloating() and title.dock_button.isVisible() and title.close_button.isVisible())
            click(title.close_button)
            check(f'{panel.objectName()} can be hidden and recovered by its panel action',
                  not panel.isVisible() and panel.widget() is content
                  and panel.toggleViewAction().isEnabled())
            panel.toggleViewAction().trigger()
            pump()
            check(f'{panel.objectName()} is restored as the same floating panel',
                  panel.isVisible() and panel.isFloating() and panel.widget() is content)
            click(title.dock_button)
            check(f'{panel.objectName()} returns to the dock through its Acoplar button',
                  not panel.isFloating() and panel.widget() is content)

        # The map and charts now live in a single detachable workspace. Native
        # title gestures still belong to the Console's source and Inspector docks.
        window.spaces.setCurrentIndex(0)
        source_dock, inspector_dock = window.sources_dock, window.properties_dock
        dock_state = window.saveState()
        title = inspector_dock.titleBarWidget()
        click(title.dock_button)
        origin = inspector_dock.pos()
        handle = QtCore.QPoint(40, title.height()//2)

        def drag_panel(panel, destination, modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
            grip = panel.titleBarWidget()
            start = grip.mapToGlobal(QtCore.QPoint(40, grip.height()//2))
            event_type, button = QtCore.QEvent.Type, QtCore.Qt.MouseButton
            for kind, position, changed, pressed in (
                (event_type.MouseButtonPress, start, button.LeftButton, button.LeftButton),
                (event_type.MouseMove, start + QtCore.QPoint(25, 0), button.NoButton, button.LeftButton),
                (event_type.MouseMove, destination, button.NoButton, button.LeftButton),
                (event_type.MouseButtonRelease, destination, button.LeftButton, button.NoButton),
            ):
                event = QtGui.QMouseEvent(kind, QtCore.QPointF(grip.mapFromGlobal(position)),
                                          QtCore.QPointF(position), changed, pressed, modifiers)
                QtWidgets.QApplication.sendEvent(grip, event)
                pump(70)

        drag_panel(inspector_dock, title.mapToGlobal(handle+QtCore.QPoint(95, 60)),
                   QtCore.Qt.KeyboardModifier.ControlModifier)
        check('Title-bar dragging moves a floating panel freely',
              inspector_dock.isFloating() and inspector_dock.pos() != origin)
        QtTest.QTest.mouseDClick(title, QtCore.Qt.MouseButton.LeftButton, pos=handle)
        wait_until(lambda: not inspector_dock.isFloating(), 'Docking the Inspector')
        check('Double-click docks the Inspector', not inspector_dock.isFloating())
        click(title.dock_button)
        drag_panel(inspector_dock,source_dock.mapToGlobal(source_dock.rect().center()))
        check('Native title drag groups Source connections and Inspector as tabs',
              not inspector_dock.isFloating() and inspector_dock in window.tabifiedDockWidgets(source_dock))
        for dock in (source_dock, inspector_dock):
            dock.raise_()
            wait_until(lambda: not dock.visibleRegion().isEmpty(), 'Selecting the dock tab')
            check(f'{dock.objectName()} becomes visible when selecting its dock tab',
                  not dock.visibleRegion().isEmpty())
        check('Panel reset restores independent docked panels',
              window.restoreState(dock_state) and not window.tabifiedDockWidgets(source_dock)
              and not inspector_dock.isFloating())
        # Exercise the actual A/L controls on a live MapView. The recorded
        # map uses independent layer switches instead of a popup legend.
        canvas = window.console_map
        original_min, original_max = canvas.minimumSize(), canvas.maximumSize()
        for width, height in ((430,145),(275,295)):
            canvas.setFixedSize(width,height)
            pump(90)
            buttons = (canvas._legend_button,canvas._auto_fit_button)
            check(f'Compact Console map {width} by {height} retains A and L without a clipped legend',
                  not canvas._legend.isVisible() and canvas._legend_button.isChecked()
                  and all(button.isVisible() and canvas.rect().contains(
                      QtCore.QRect(button.mapTo(canvas,QtCore.QPoint()),button.size())) for button in buttons)
                  and not any(scroll.isVisible() for scroll in canvas._legend.findChildren(QtWidgets.QScrollBar)),
                  viewport=(canvas.width(),canvas.height()))
            click(canvas._legend_button)
            popup = canvas._legend_popup
            check(f'L opens the complete compact legend at {width} by {height}',
                  popup.isVisible() and canvas._legend_popup_preference.isChecked()
                  and canvas._legend_popup_view.isVisible()
                  and not any(scroll.isVisible() for scroll in popup.findChildren(QtWidgets.QScrollBar)))
            if width == 430:
                capture('03c-console-compact-legend',popup)
            popup.hide()
            pump()
        canvas.setMinimumSize(original_min)
        canvas.setMaximumSize(original_max)
        wait_until(lambda: canvas._legend.isVisible(), 'Recovering the full-size legend')
        check('Growing the Console map restores the preferred inline legend',
              canvas._legend.isVisible() and canvas._legend_button.isChecked())
        window.spaces.setCurrentIndex(2)
        click(analysis.back_to_charts)
        age.extra.menu().actions()[3].trigger()
        check('AoI moves ahead of GOSPA with its chart and data attached',
              study.panels[:2] == [age,gospa] and study.stack.widget(0) is age and bool(age.entries))
        click(age.max_btn)
        check('Maximising AoI preserves the other panel',
              age.chart.isVisible() and gospa.isHidden() and gospa.entries[0] is series)
        click(age.max_btn)
        age.extra.menu().actions()[4].trigger()
        check('Restoring Analysis returns the independent linked panels to their original order',
              study.panels[:2] == [gospa,age] and gospa.chart.isVisible() and age.chart.isVisible()
              and gospa.chart.time_range == age.chart.time_range)
        click(analysis.table_button)
        check('The recording table opens alongside the active study',
              analysis.tables.isVisible() and analysis.stack.currentWidget() is study)
        metric_table = analysis.metrics
        metric_header = metric_table.horizontalHeader()

        def metric_widths():
            return tuple(metric_header.sectionSize(column) for column in range(metric_table.columnCount()))

        initial_widths, selected_frame = metric_widths(), analysis.index
        displayed_metrics = set()
        publications = range(min(analysis.frame_count, 30))
        for index in publications:
            analysis.slider.setValue(index)
            displayed_metrics.add(tuple(metric_table.item(0, column).text() for column in range(1, 8)))
        pump()
        check('Recorded publications change metrics without resizing column headers',
              len(displayed_metrics) > 1 and metric_widths() == initial_widths and
              metric_table.horizontalHeaderItem(0).text() == 'Tiempo',
              publications=len(publications), different_metric_rows=len(displayed_metrics), widths=initial_widths)
        metric_header.resizeSection(0, max(initial_widths[0]+37, metric_table.viewport().width()))
        adjusted_widths = metric_widths()
        analysis.set_frame(0)
        analysis.rate.setCurrentIndex(analysis.rate.findData(10))
        click(analysis.play_button)
        wait_until(lambda: analysis.index >= 3, 'Analysis metrics playback advances')
        click(analysis.play_button)
        check('Playback preserves manually resized columns and scrolls overflowing values',
              adjusted_widths != initial_widths and metric_widths() == adjusted_widths and
              metric_table.horizontalScrollBar().maximum() > 0, widths=adjusted_widths)
        analysis.rate.setCurrentIndex(analysis.rate.findData(1))
        analysis.set_frame(selected_frame)
        wait_until(lambda: 'registros' in analysis.report_pages.label.text(), 'Analysis report pagination')
        row_index = next(index for index, row in enumerate(analysis.reports._details)
                         if row['association'] == 'new_candidate')
        reason_item = analysis.reports.item(row_index, 7)
        original_reason = analysis.reports._details[row_index]['reason']
        check('Analysis shows a short report reason with complete original detail',
              reason_item.text() == 'Inicia candidata' and original_reason == 'Unassigned kinematic report initiated a track.'
              and reason_item.data(QtCore.Qt.ItemDataRole.UserRole) == original_reason
              and reason_item.toolTip() == i18n.tr(original_reason))
        i18n.set_language('en_GB',persist=False)
        check('Short report reasons update when the language changes',
              reason_item.text() == 'Starts candidate' and reason_item.toolTip() == original_reason)
        check('Metric widths remain stable and Analysis timestamps have short bilingual captions',
              metric_widths() == adjusted_widths and metric_table.horizontalHeaderItem(0).text() == 'Time' and
              [analysis.reports.horizontalHeaderItem(i).text() for i in (2, 3, 4)] ==
              ['Observation', 'Reception', 'Incorporation'])
        metric_header.resizeSection(0, initial_widths[0])
        window.spaces.setCurrentIndex(0)
        pump()
        # Render the already stored frame even if the periodic Console timer
        # has not ticked since switching back from the Analysis workspace.
        window.refresh()
        check('Console last publication changes language while TCP is idle',
              window.console_publication.text().startswith('Last publication:'))
        window.spaces.setCurrentIndex(2)
        check('Analysis changes loaded recording labels, filters and pagination to English',
              all(label in analysis.label.text() for label in
                  ('Sources:', 'Publications:', 'Recording duration:', 'Recording interval:', 'Simulated time:')) and
              analysis.track_filter.placeholderText() == 'All tracks' and
              analysis.report_category.itemText(analysis.report_category.findData('incorporated')) == 'Processed' and
              analysis.report_pages.previous.text() == 'Previous' and analysis.report_pages.next.text() == 'Next' and
              analysis.report_pages.page_label.text() == 'Page' and
              all(label in analysis.report_pages.label.text() for label in ('shown', 'records')))
        capture('04-analysis-english')
        i18n.set_language('es_ES',persist=False)
        check('Analysis restores Spanish without changing the active recording',
              all(label in analysis.label.text() for label in
                  ('Fuentes:', 'Publicaciones:', 'Duración:', 'Intervalo de grabación:', 'Tiempo simulado:')) and
              analysis.track_filter.placeholderText() == 'Todas las trazas' and
              analysis.report_category.itemText(analysis.report_category.findData('incorporated')) == 'Procesados' and
              analysis.report_pages.page_label.text() == 'Página')

        # One live available-mode path is also exercised by the packaged EXE.
        # Its publication grid must not become a processing cycle, and normal
        # mathematical projection must not appear as a missing sensor update.
        window.analysis.close_recording()
        window.spaces.setCurrentIndex(0)
        click(window.stop_receive_button)
        window.console_processing.setCurrentIndex(window.console_processing.findData('available'))
        asynchronous = ScenarioConfig(name='Available one-second verification',
            duration=8., fusion_period=1., truth_step=.25, temporal_mode='available',
            origin_latitude=37.59, origin_longitude=-.98)
        asynchronous.sensors = [source for source in asynchronous.sensors if source.kind == 'radar']
        asynchronous.tracking.confirmation_hits = 1
        radar = asynchronous.sensors[0]
        radar.period, radar.offset, radar.send_delay, radar.delay, radar.delay_jitter = 5., 0., 0., .25, 0.
        window.editor.set_configuration(asynchronous)
        window._editor_changed(asynchronous)
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
        click(window.receive_button)
        endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
        window.start_simulator()
        wait_until(lambda: window.simulator.current_time >= .3, 'Available producer starts')
        press_f6()
        paused = window.simulator.current_time,window.receiver.current_time
        pump(120)
        check('Available pause freezes both producer and receiver clocks', window.simulator.paused and
              (window.simulator.current_time,window.receiver.current_time)==paused, clocks=paused)
        press_f6()
        wait_until(lambda: window.simulator.current_time >= 5., 'Available producer reaches final seconds')
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(1))
        check('The manually selected 1× rate applies before automatic completion',
              window.simulator.state=='running' and window.simulator.display_snapshot()['rate']==1. and window.sim_rate.currentData()==1,
              producer_time=window.simulator.current_time)
        press_f6()
        show_reference = window.truth_check.isChecked()
        window.truth_check.setChecked(True)
        window.refresh()
        for language, caption, connection, image in (
                ('es_ES', 'Última publicación:', 'Conectado', 'consola-directo-es'),
                ('en_GB', 'Last publication:', 'connected', 'consola-directo-en')):
            i18n.set_language(language, persist=False)
            pump()
            layout = window.console.layout()
            status_row = layout.itemAt(1).layout()
            check(f'Console keeps a compact status row with live tracks and reference in {language}',
                  window.simulator.paused and window.console_map.live_truth and window.console_map.snapshot.tracks
                  and layout.count() == 3 and layout.itemAt(2).widget() is window.console_map
                  and status_row.count() == 3 and status_row.itemAt(0).widget() is window.console_test_notice
                  and status_row.itemAt(1).widget() is window.console_status
                  and status_row.itemAt(2).widget() is window.console_publication
                  and window.console_publication.isVisible() and window.console_publication.text().startswith(caption)
                  and 'GOSPA' not in window.console_status.text() and 'AoI' not in window.console_status.text())
            check(f'Simulator connection status follows the interface language in {language}',
                  connection in window.sim_status.text().split(' · '), status=window.sim_status.text())
            capture(image)
        i18n.set_language('es_ES', persist=False)
        window.truth_check.setChecked(show_reference)
        press_f6()
        window.refresh()
        pump(50)
        emitting_map_size = window.console_map.size()
        wait_until(lambda: window.simulator.state not in {'running','paused'}, 'Available producer completion')
        wait_until(lambda: window.receiver.statistics()['effective_clock_mode']=='coasting', 'Available paced maintenance begins')
        window.refresh()
        pump(50)
        check('Automatic completion keeps the Console map size and single-line reception status',
              window.console_map.size() == emitting_map_size and '\n' not in window.console_status.text(),
              before=[emitting_map_size.width(), emitting_map_size.height()],
              after=[window.console_map.width(), window.console_map.height()])
        path = window.receiver.last_recording_path
        frame = window.console_map.snapshot
        check('Available automatic completion leaves live Console tracks and a recording',
              window.receiver.is_active and window.receiver.recording_path == path and
              window.simulator.current_time == asynchronous.duration and frame is not None and
              frame.time >= asynchronous.duration and bool(frame.tracks) and
              window.receiver.statistics()['coasting_rate'] == 1. and window.sim_rate.currentData()==1,
              producer_time=window.simulator.current_time,
              receiver_time=window.receiver.current_time, publication=frame.time if frame else None)
        live_track = frame.tracks[0]
        window._inspect_from_space(0, window._select_track, live_track.number)
        inspector.tabs.setCurrentIndex(1)
        live_technical = technical_rows()
        live_radar = live_technical[('sources', radar.source_id)]
        check('Live SAPIENT/TCP Inspector separates source identity, state and type',
              live_radar.text(0) == radar.name and live_radar.toolTip(1) == radar.source_id
              and live_radar.child(0).text(0) == i18n.tr('State')
              and live_radar.child(1).text(0) == i18n.tr('Type') and live_radar.child(1).text(1) == 'Radar')
        inspector.tabs.setCurrentIndex(0)
        capture('05a-live-post-run-maintenance')
        for rate in (2, 5, 10, 1):
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(rate))
            # Compare two samples of the new clock segment. The first receiver
            # publication can also contain time accrued at the previous rate.
            with window.receiver.lock:
                previous_wall = time.monotonic()
                previous_clock = window.receiver._wall_clock_time(previous_wall)
                before_publication = window.receiver.current_time
            pump(270)
            with window.receiver.lock:
                current_wall = time.monotonic()
                current_clock = window.receiver._wall_clock_time(current_wall)
                after_publication = window.receiver.current_time
            elapsed = current_wall-previous_wall
            delta = current_clock-previous_clock
            check(f'Available tail retains {rate}× from the Simulator selector',
                  window.sim_rate.currentData()==rate and window.receiver.statistics()['coasting_rate']==rate and
                  math.isclose(delta, elapsed*rate, rel_tol=1e-9, abs_tol=1e-8) and
                  before_publication < after_publication <= current_clock+1e-8,
                  simulated_elapsed=delta, wall_elapsed=elapsed,
                  receiver_clock_before=before_publication, receiver_clock_after=after_publication)
        press_f6()
        tail_clock = window.receiver.current_time
        tail_frame = window.receiver.latest_snapshot
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
        pump(450)
        check('Paused post-run maintenance freezes publications and metrics',
              window.receiver.statistics()['paused'] and window.receiver.current_time==tail_clock and
              window.receiver.latest_snapshot==tail_frame and window.receiver.recording_path==path and
              window.receiver.statistics()['coasting_rate']==10.)
        press_f6()
        wait_until(lambda: window.receiver.current_time > tail_clock, 'Available post-run maintenance resumes')
        check('Resumed post-run maintenance excludes paused wall time',
              window.receiver.current_time < tail_clock+4.5 and not window.receiver.statistics()['paused'])
        wait_until(lambda: window.receiver.recording_path is None, 'Available paced maintenance finishes')
        check('Available paced maintenance closes the finished capture without stopping reception',
              window.receiver.is_active and not window.receiver.latest_snapshot.tracks and
              window.receiver.statistics()['effective_clock_mode']=='waiting')
        with RecordingReader(path) as reader:
            asynchronous_frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
            asynchronous_reports = reader.reports(limit=100)
            recorded_wait = reader.configuration['data_group_wait']
            expirations = [event for event in reader.events() if event.get('kind')=='track_expired']
        check('Available post-run expiry remains on the logical grid without simulated truth',
              [event['time'] for event in expirations] == [31.] and
              all(not frame.truth and frame.metrics.gospa is None
                  for frame in asynchronous_frames if frame.time > asynchronous.duration),
              expiry_times=[event['time'] for event in expirations])
        expected_receipts = [.25, 5.25]
        expected_incorporations = [round(stamp + DEFAULT_DATA_GROUP_WAIT, 6) for stamp in expected_receipts]
        check('Available radar incorporates after the receiver window between one-second publications',
              len(asynchronous_reports)==2 and all(row.status=='incorporated' for row in asynchronous_reports) and
              recorded_wait == DEFAULT_DATA_GROUP_WAIT and all(stamp < incorporation < math.ceil(stamp)
                  for stamp, incorporation in zip(expected_receipts, expected_incorporations)) and
              [row.observed_at for row in asynchronous_reports]==[0.,5.] and
              [row.received_at for row in asynchronous_reports]==expected_receipts and
              [row.incorporated_at for row in asynchronous_reports]==expected_incorporations and
              not window.simulator.error and not window.simulator.connection_error,
              group_wait_s=recorded_wait,
              report_times=[(row.observed_at,row.received_at,row.incorporated_at) for row in asynchronous_reports])
        by_time = {frame.time:frame for frame in asynchronous_frames}
        check('Available evaluations use every integer instant on the one-second output grid',
              [frame.time for frame in asynchronous_frames if frame.time<=8.]==list(range(9)))
        at_five,at_six,at_seven = (by_time[value].tracks[0] for value in (5.,6.,7.))
        check('Available projected positions move at consecutive output instants',
              at_six.state != at_seven.state and at_six.last_kinematic_at==at_seven.last_kinematic_at==5.)
        check('Later incorporation does not rewrite the preceding publication or rejuvenate prediction',
              at_five.last_kinematic_at==0. and at_five.position_aoi==5. and
              at_six.position_aoi==1. and at_seven.position_aoi==2. and at_six.predicted)
        recordings.append(str(path))
        window.spaces.setCurrentIndex(2)
        window.analysis.open_recording(path)
        available = wait_recording(path)
        age = next(panel for panel in available.panels if panel.spec.query.metric == 'aoi')
        available.activate(age)
        wait_until(lambda: not available.jobs.pending, 'Available recording track inventory')
        selected = frozenset(t for t in available.editor.groups['tracks'].model.rows if t.identifier == at_six.number)
        check('Available recording has the expected historical radar track', len(selected) == 1)
        available.calculate(age, replace(age.spec.query, mode='individual', tracks=selected,
                                         attributes=('radar_position','position'), evolution=True))
        wait_until(lambda: not available.jobs.pending, 'Available incorporation-time AoI history')
        window.analysis.set_frame(next(index for index,frame in enumerate(asynchronous_frames) if frame.time==6.))
        page = visible_map()
        # MapPage paints the study. The Inspector still uses the shared snapshot
        # adapter to resolve aliases, status and presentation preferences.
        window.analysis.map.refresh()
        pump(100)
        check('Available normal projection keeps the Updated map state and approved nonprediction symbol',
              any(r['kind'] == 'track' and r['entity'] == at_six.number and r['drawn']
                  and (r['x'],r['y']) == (at_six.state[0],at_six.state[2]) for r in page.canvas.scene.rows) and
              window.analysis.map.display_track_status(at_six)=='Updated' and
              bool(window.analysis.map.items_by_layer.get('confirmed')) and
              not window.analysis.map.items_by_layer.get('prediction_state'))
        def trajectory():
            history = window.analysis.map.items_by_layer['history'][0]
            return list(zip(history.xData, history.yData))
        full_trajectory = trajectory()
        presentation = desktop_controls.PresentationDialog(window.preferences, window)
        presentation.changed.connect(window.apply_preferences)
        presentation.show()
        pump()
        slider = presentation.track_history_interval
        QtTest.QTest.keyClick(slider, QtCore.Qt.Key.Key_End)
        pump()
        coarse_trajectory = trajectory()
        check('Trajectory detail immediately thins the map and persists in preferences',
              slider.accessibleName()==i18n.tr('Trajectory detail') and slider.value()==10 and
              desktop_controls.load_presentation()['track_history_interval']==10 and
              len(full_trajectory)>len(coarse_trajectory) and
              (full_trajectory[0], full_trajectory[-1])==(coarse_trajectory[0], coarse_trajectory[-1]),
              full_vertices=len(full_trajectory), reduced_vertices=len(coarse_trajectory))
        QtTest.QTest.keyClick(slider, QtCore.Qt.Key.Key_Home)
        pump()
        check('Analysis restores all visible recorded vertices at one-second detail',
              trajectory()==full_trajectory and window.analysis.frame(window.analysis.index).tracks[0]==at_six)
        presentation.close()
        def displayed_trail(interval):
            page.inputs['interval'].setValue(interval)
            click(page.apply)
            wait_until(lambda: not page.loading, 'Applying map trail sampling')
            return [(r['x'],r['y']) for r in page.canvas.scene.rows
                    if r['kind']=='track_history' and r['drawn'] and r['entity']==at_six.number]

        coarse = displayed_trail(10.)
        full = displayed_trail(1.)
        check('Recorded map resamples trails without changing their endpoints',
              len(full)>len(coarse)>=2 and (full[0],full[-1])==(coarse[0],coarse[-1])
              and full[-1]==(at_six.state[0],at_six.state[2]))
        page.select('track',at_six.number)
        check('Available Inspector agrees with the map activity state',
              inspector.status.text() == i18n.tr('Updated'), displayed=inspector.status.text())
        for instant, status, next_phase, remaining in ((21., 'Prediction', 'LOST', 4),
                                                       (25., 'LOST', 'DROP', 5),
                                                       (31., 'DROP', None, None)):
            analysis.set_frame(next(index for index, frame in enumerate(asynchronous_frames) if frame.time == instant))
            wait_until(lambda: not page.loading and page.canvas.spec.time == instant, 'Loading '+status)
            page.select('track',at_six.number)
            rows = technical_rows()
            if next_phase is None:
                marker = rows[('drop_marker',)]
                detail_ok = marker.text(1) == '5 s' and ('maintenance',) not in rows
                displayed = marker.text(1)
            else:
                expected = rows[('maintenance', 'expected_until')]
                drop = rows[('maintenance', 'drop_at')]
                displayed = rows[('maintenance', 'next_phase')].text(1)
                detail_ok = (displayed == i18n.tr('{phase} · {time} · {seconds} s left',
                                                  phase=i18n.tr(next_phase), time=format_time(instant + remaining),
                                                  seconds=remaining)
                             and expected.text(2) == drop.text(2) == radar.name
                             and i18n.tr('· {seconds} s projected', seconds=5) in expected.text(1))
            check(f'Available {status} Inspector shows its recorded maintenance timeline',
                  inspector.status.text() == i18n.tr(status) and detail_ok and ('state_reason',) not in rows
                  and ('position' in inspector.summary_fields.fields) == (status != 'DROP'),
                  displayed=displayed)
            capture(f'05b-inspector-{status.lower()}', window.properties_dock)
        analysis.set_frame(next(index for index, frame in enumerate(asynchronous_frames) if frame.time == 6.))
        click(analysis.back_to_charts)
        from .plot_readout import age_at
        curves = {s.attribute:(s.x, tuple(v if v is not None else math.nan for v in s.y))
                  for s in age.entries if s.key.startswith('history|')}
        points = {s.attribute:s for s in age.entries if not s.key.startswith('history|')}
        incorporation = expected_incorporations[-1]
        probe = (incorporation + at_six.time) / 2
        before = (expected_receipts[-1] + incorporation) / 2
        available.navigate(age, 5., 6.)
        hover_publication(age, incorporation)
        check('Packaged AoI uses incorporation availability between publications and preserves published points',
              all(math.isclose(age_at(curves[field], before), before) and
                  math.isclose(age_at(curves[field], probe), probe-at_six.last_kinematic_at) and
                  curves[field][0].count(incorporation)==2 and
                  points[field].y[points[field].x.index(5.)]==5. and
                  points[field].y[points[field].x.index(6.)]==1.
                  for field in ('radar_position','position')) and
              age.chart._cursor == available._reading == incorporation,
              incorporation=incorporation, before=before, after=probe)
        capture('05-available-one-second-analysis')
        run_scenario(10)
        repeated_path = window.receiver.last_recording_path
        check('Available producer can restart into another closed test capture', repeated_path != path and
              not window.simulator.error and not window.simulator.connection_error)
        recordings.append(str(repeated_path))
        window.spaces.setCurrentIndex(0)
        click(window.stop_receive_button)
        window.console_processing.setCurrentIndex(window.console_processing.findData('reference'))
        check('Reference defaults to a configurable five-second cycle independently of publication',
              window.console_cycle.value()==5. and window.receiver.desktop_cycle_interval==5.)
        click(window.receive_button)
        endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
        window.start_simulator()
        wait_until(lambda: window.receiver.latest_snapshot is not None and
                   window.receiver.latest_snapshot.time>=5. and window.receiver.latest_snapshot.tracks,
                   'Reference receives the same scenario before a manual stop')
        window.stop_simulator()
        manual_path = window.receiver.recording_path
        check('Manual Simulator Stop keeps reference tracks and the Console active',
              window.simulator.state=='stopped' and window.receiver.is_active and
              window.receiver.statistics()['post_run_active'] and manual_path is not None and
              bool(window.receiver.latest_snapshot.tracks))
        wait_until(lambda: window.receiver.recording_path is None, 'Manual reference maintenance finishes')
        with RecordingReader(manual_path) as reader:
            manual_marker = reader.executions()[0]
            check('Console records effective reference with fixed one-second publications',
                  manual_marker['configuration']['temporal_mode']=='reference' and
                  manual_marker['configuration']['fusion_period']==1.)
            check('Manual reference tail records the selected policy and one-second output',
                  manual_marker['configuration']['temporal_mode']=='reference' and
                  manual_marker['configuration']['fusion_period']==1. and
                  manual_marker['configuration']['cycle_interval']==5. and
                  not reader.snapshot(reader.snapshot_count-1).tracks)
            report_row = reader.reports(limit=1)[0]
            check('Reference holds the delayed radar report for the five-second cycle while publishing each second',
                  reader.times(limit=6)==[0.,1.,2.,3.,4.,5.] and
                  not any(reader.snapshot(index).tracks for index in range(5)) and
                  bool(reader.snapshot(5).tracks) and report_row.observed_at==0. and
                  report_row.received_at==.25 and report_row.incorporated_at==5.)
        recordings.append(str(manual_path))

        def report_opacities(widget):
            def opacity(colors):
                return max((color >> 24 for color in colors), default=0)

            return {
                'ais': opacity(item[4] for item in widget._point_batches.get('ais', ())),
                'eoir': opacity(rgba for layer, rgba, *_ in widget._line_batches if layer == 'eoir'),
            }

        inspector_runs = []
        final_receipts = []
        window.apply_preferences({**window.preferences, 'observation_history_seconds': 30.})
        for policy, manual in (('available', False), ('reference', True)):
            scene = config(duration=20.)
            window.editor.set_configuration(scene)
            window._editor_changed(scene)
            click(window.stop_receive_button)
            window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
            click(window.receive_button)
            endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
            window._clear_selection()
            window.start_simulator()
            path = window.receiver.recording_path
            incoming = window.receiver.statistics()['frames_received']
            toggles, frames = 0, set()
            started = time.monotonic()
            while window.simulator.state == 'running' and time.monotonic()-started < 10.:
                pump(15)
                if manual and window.receiver.current_time >= 12.:
                    window.stop_simulator()
                    break
                frame = window.console_map.snapshot
                track = next((row for row in frame.tracks if row.identity), None) if frame else None
                if track is None:
                    continue
                if track.number != window.selected_track:
                    window._inspect_from_space(0, window._select_track, track.number)
                inspector = window.properties
                if 'identity' not in inspector.attribute_fields.fields:
                    continue
                tabs = inspector.tabs.tabBar()
                next_view = 1 - inspector.tabs.currentIndex()
                QtTest.QTest.mouseClick(tabs, QtCore.Qt.MouseButton.LeftButton, pos=tabs.tabRect(next_view).center())
                if inspector.tabs.currentIndex() == next_view and inspector.title.text() == track.number:
                    toggles += 1
                    frames.add(frame.time)
            frame_delta = window.receiver.statistics()['frames_received']-incoming
            inspector_runs.append(dict(policy=policy, toggles=toggles, publications=len(frames), frames=frame_delta))
            wait_until(lambda: window.simulator.state == ('stopped' if manual else 'completed'),
                       'Verification Simulator reaches the requested stop')
            wait_until(lambda: len(window.receiver.sources()) == 3
                       and all(not source['connected'] for source in window.receiver.sources()),
                       'All three Simulator sockets disconnect on stop')
            widget = window.console_map
            latest_ais = max((record for record, *_ in widget._visible_reports() if record.kind == 'ais'),
                             key=lambda record: (record.received_at, record.observed_at, record.report_id))
            widget.set_selected_report(latest_ais.report_id)
            phase = 'manual Simulator Stop' if manual else 'automatic Simulator completion'
            original = report_opacities(widget)
            current = widget._observation_display_now()
            receipts = {source['source_id']: source.get('last_detection_received_at')
                        for source in window.receiver.sources()}
            wait_until(lambda: widget._observation_display_now() >= current+4., 'Received markers fade after stop')
            faded = report_opacities(widget)
            wait_until(lambda: not any(report_opacities(widget).values()), 'Received markers finish their original budget')
            check(f'Recent reports fade and expire after {phase}',
                  all(0 < faded[kind] < original[kind] for kind in original)
                  and not widget.items_by_layer.get('selected_report')
                  and widget.selected_report == latest_ais.report_id
                  and widget._observation_display_now() >= latest_ais.received_at+30.,
                  before=original, faded=faded, selected_report_received_at=latest_ais.received_at,
                  display_clock=widget._observation_display_now())
            after = window.receiver.sources()
            final_receipts.append(window.receiver.is_active and path is not None and all(
                not source['connected'] and source.get('disconnected_wall') is not None
                and source.get('last_detection_received_at') == receipts[source['source_id']]
                and receipts[source['source_id']] is not None for source in after))
            wait_until(lambda: window.receiver.recording_path is None, 'Verification capture closes normally')
            with RecordingReader(path) as reader:
                final_receipts[-1] &= reader.report(latest_ais.report_id).received_at == latest_ais.received_at
            recordings.append(str(path))
        check('Switching Summary and Reports preserves the selected track while reports arrive',
              all(run['toggles'] >= 4 and run['publications'] >= 2 and run['frames'] > 0 for run in inspector_runs),
              runs=inspector_runs)
        check('Disconnected sources retain their actual final receipt during visual cleanup', all(final_receipts))
        check('Reference legend uses the standard symbol gap',
              with_reference[-1]['text_indent'] == next(cell['text_indent'] for cell in without_reference if cell['style']))
        scene = config(duration=60.)
        window.editor.set_configuration(scene)
        window._editor_changed(scene)
        window.start_simulator()
        wait_until(lambda: bool(window.receiver.view_result(report_limit=1).reports), 'Original reception receives reports')
        simulator = window.simulator
        first_session = window.receiver.session_id
        click(window.stop_receive_button)
        stopped_at = simulator.current_time
        check('Processing selector unlocks when reception stops while the Simulator continues',
              window.console_processing.isEnabled() and window.console_cycle.isEnabled() and simulator.running)
        window.console_processing.setCurrentIndex(window.console_processing.findData('available'))
        click(window.receive_button)
        endpoints.update((window.receiver.endpoint,window.receiver.control_endpoint))
        wait_until(lambda: bool(window.receiver.view_result(report_limit=1).reports), 'New reception receives reports')
        path = window.receiver.recording_path
        with RecordingReader(path) as reader:
            marker = reader.executions()[0]
            check('Next reception adopts the chosen policy without restarting the Simulator',
                  simulator is window.simulator and simulator.running and window.receiver.session_id != first_session
                  and not window.console_processing.isEnabled() and marker['local_start'] >= stopped_at
                  and marker['configuration']['temporal_mode']=='available')
        for policy in ('reference', 'available'):
            verify_late_reception(policy)
        verify_inspector_secondary_receiver(window)
        replay_path = os.environ.get('COASTAL_FUSION_VERIFY_TR004_RECORDING')
        if replay_path:
            from shutil import copyfile
            from .map_view import TRACK_CIRCLE_PEN_WIDTH

            recording = Path(replay_path).resolve(strict=True)
            replay_folder = folder / 'replay'
            replay_folder.mkdir()
            replay = replay_folder / recording.name
            for entry in recording.parent.glob(recording.name + '*'):
                copyfile(entry, replay_folder / entry.name)
            window.spaces.setCurrentIndex(2)
            analysis.open_recording(replay)
            wait_recording(replay)
            analysis.set_frame(400)
            frame = analysis.frame(analysis.index)
            track = next(item for item in frame.tracks if item.number == 'TR004')
            east, ve, north, vn = track.state
            canvas = analysis.map
            canvas.set_preferences(desktop_controls.default_presentation() | {'show_legend': False})
            canvas.set_selected_track(track.number)
            pump()
            view = canvas.getViewBox()
            bounds = view.sceneBoundingRect()
            half_width, half_height = bounds.width()*0.4075/2, bounds.height()*0.4075/2
            view.setRange(xRange=(east-half_width, east+half_width), yRange=(north-half_height, north+half_height), padding=0)
            pump()
            history = canvas.items_by_layer['history'][0]
            vector = canvas.items_by_layer['velocity'][0]
            e_scale, n_scale = view.viewPixelSize()
            tip_e, tip_n = vector.xData[-1], vector.yData[-1]
            trail_gap = min(math.hypot((x-east)/e_scale, (y-north)/n_scale)
                            for x, y in zip(history.xData, history.yData) if math.isfinite(x))
            arrow_gap = math.hypot((vector.xData[0]-east)/e_scale, (vector.yData[0]-north)/n_scale)
            clearance = (canvas.preferences['symbol_size'] + 7 + TRACK_CIRCLE_PEN_WIDTH + 1.1) / 2
            horizon = canvas.preferences['vector_seconds']
            check('Recorded Cartagena TR004 separates its earlier trail from its actual forward vector',
                  frame.time == 400. and canvas.display_track_status(track) == 'Prediction'
                  and math.isclose(arrow_gap, clearance, abs_tol=1e-6) and trail_gap >= clearance + 3 - 1e-6
                  and math.isclose(tip_e, east+ve*horizon, abs_tol=1e-8)
                  and math.isclose(tip_n, north+vn*horizon, abs_tol=1e-8)
                  and history.opts['pen'].color().alphaF() < vector.opts['pen'].color().alphaF(),
                  arrow_gap_px=arrow_gap, trail_gap_px=trail_gap, vector_length_m=math.hypot(ve, vn)*horizon)
            capture('06-cartagena-tr004-vector', canvas)
            window._inspect_from_space(2, window._select_track, track.number)
            _, cadence = inspector.summary_fields.fields['ais_cadence']
            check('Recorded Cartagena TR004 shows the effective AIS cadence and no technical button in Summary',
                  cadence.text().startswith('180 s') and not inspector.technical_button.isVisible(),
                  displayed=cadence.text())
            capture('06-cartagena-inspector-cadence', window.properties_dock)
            inspector.tabs.setCurrentIndex(1)
            inspector.open_technical_details()
            fields = inspector.technical_fields
            technical = fields._paths()
            ais_id, ais_support = next((key, item) for key, item in track.kinematic_supports.items()
                                       if item['kind'] == 'ais')
            heading = technical[('sources', ais_id)]
            check('Cartagena AIS support keeps its full identifier and uses the recorded deadlines',
                  heading.text(1) == heading.toolTip(1) == ais_id and heading.text(0) == ais_support['name']
                  and not heading.text(2) and not heading.text(3)
                  and heading.child(0).text(0) == i18n.tr('State')
                  and heading.child(1).text(0) == i18n.tr('Type') and heading.child(1).text(1) == 'AIS'
                  and technical[('sources', ais_id, 'interval')].text(1) == '180 s · ' + i18n.tr('Estimated interval')
                  and bool(technical[('internal', 'covariance')].toolTip(0))
                  and ('state_reason',) not in technical)
            navigation = technical[('sources', ais_id, 'navigation_status')]
            check('Cartagena AIS shows the actual anchored declaration from the recorded MMSI',
                  navigation.text(0) == i18n.tr('Navigation status') and navigation.text(1) == i18n.tr('At anchor')
                  and not navigation.text(2) and '00:00.000' in navigation.toolTip(0),
                  displayed=navigation.text(1))
            camera_heading = technical[('sources', track.classification_source)]
            check('Cartagena EOIR has its own causal class and no kinematic state',
                  [camera_heading.child(i).text(0) for i in range(2)] == [i18n.tr('Type'), i18n.tr('Classification')]
                  and camera_heading.child(0).text(1) == 'EO/IR'
                  and camera_heading.child(1).text(1) == i18n.tr(track.classification)
                  and not camera_heading.child(1).text(2) and bool(camera_heading.child(1).text(3))
                  and format_time(track.classification_at) in camera_heading.child(1).toolTip(0)
                  and fields.headerItem().text(2) == i18n.tr('Origin') and fields.headerItem().text(3) == 'AoI'
                  and ('sources', track.classification_source, 'support_state') not in technical)
            technical[('sources',)].setExpanded(True)
            technical[('maintenance',)].setExpanded(False)
            for index in range(technical[('sources',)].childCount()):
                technical[('sources',)].child(index).setExpanded(True)
            inspector.technical_dialog.resize(750, 690)
            fields.scrollToItem(technical[('sources',)])
            capture('06-cartagena-inspector-maintenance', inspector.technical_dialog)
            id_option = QtWidgets.QStyleOptionViewItem()
            id_index = fields.indexFromItem(heading, 1)
            fields.itemDelegate().initStyleOption(id_option, id_index)
            id_width = id_option.fontMetrics.horizontalAdvance(ais_id)
            check('Wide technical details display a complete source identifier when there is room',
                  id_option.text == ais_id and fields.columnWidth(1) - 10 >= id_width
                  and not id_option.features & QtWidgets.QStyleOptionViewItem.ViewItemFeature.WrapText,
                  text_pixels=id_width, available_pixels=fields.columnWidth(1) - 10)
            sources = technical[('sources',)]
            for index in range(sources.childCount()):
                child = sources.child(index)
                child.setExpanded(child is camera_heading)
            fields.scrollToItem(sources, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop)
            capture('06-cartagena-inspector-eoir', inspector.technical_dialog)
            heading.setExpanded(True)
            inspector.technical_dialog.resize(420, 590)
            pump()
            check('Narrow technical details keep separate source names and identifiers with no horizontal scrolling',
                  fields.compact and fields.horizontalScrollBar().maximum() == 0
                  and fields.header().length() == fields.viewport().width() and fields.columnWidth(1) - 10 < id_width
                  and heading.text(0) == ais_support['name'] and heading.text(1) == heading.toolTip(1) == ais_id,
                  header_pixels=fields.header().length(), viewport_pixels=fields.viewport().width(),
                  horizontal_range=fields.horizontalScrollBar().maximum())
            fields.scrollToItem(heading, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop)
            capture('06-cartagena-inspector-maintenance-narrow', inspector.technical_dialog)
            inspector.technical_dialog.close()
        countdown_path = os.environ.get('COASTAL_FUSION_VERIFY_AIS_COUNTDOWN_RECORDING')
        if countdown_path:
            from shutil import copyfile

            recording = Path(countdown_path).resolve(strict=True)
            replay_folder = folder / 'ais-countdown'
            replay_folder.mkdir()
            for entry in recording.parent.glob(recording.name + '*'):
                copyfile(entry, replay_folder / entry.name)
            window.spaces.setCurrentIndex(2)
            analysis.open_recording(replay_folder / recording.name)
            wait_recording(replay_folder / recording.name)
            indices = {analysis.frame(index).time: index for index in range(analysis.frame_count)}

            def observed_forecasts():
                own_frame = analysis.frame(analysis.index)
                own_track = next(track for track in own_frame.tracks if track.number == 'TR017')
                ais_source_id = next(key for key, item in own_track.kinematic_supports.items() if item['kind'] == 'ais')
                actual_rows = inspector.technical_fields._paths()
                global_next = actual_rows[('maintenance', 'next_phase')]
                own_next = actual_rows[('sources', ais_source_id, 'next_phase')]
                return (global_next.text(1), own_next.text(1)), global_next, own_next

            observed = []
            for instant, target in ((113., 118.), (114., 118.), (115., 120.), (116., 120.)):
                analysis.set_frame(indices[instant])
                window._inspect_from_space(2, window._select_track, 'TR017')
                inspector.open_technical_details()
                values, global_next, own_next = observed_forecasts()
                expected = i18n.tr('{phase} · {time} · {seconds} s left', phase=i18n.tr('Prediction'),
                                   time=format_time(target), seconds=int(target - instant))
                observed.append({'publication': instant, 'target': target, 'global': values[0], 'source': values[1]})
                check(f'Captured TR017 forecast at {instant:g} s comes from the logical deadline',
                      values == (expected, expected) and global_next.text(0) == i18n.tr('Next change')
                      and own_next.text(0) == i18n.tr('Next support change') and bool(global_next.text(2)),
                      **observed[-1])

            inspector.technical_dialog.resize(770, 720)
            countdown_fields = inspector.technical_fields
            countdown_fields._paths()[('maintenance',)].setExpanded(True)
            countdown_fields.scrollToItem(global_next, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop)
            pump()
            forecast_box = countdown_fields.visualItemRect(global_next)
            check('TR017 replay shows the global forecast in the technical details',
                  not forecast_box.isEmpty() and countdown_fields.viewport().rect().intersects(forecast_box))
            capture('06-tr017-next-change-renewal', inspector.technical_dialog)
            analysis.set_frame(indices[113.])
            analysis.rate.setCurrentIndex(analysis.rate.findData(10.0))
            analysis.toggle_play()
            wait_until(lambda: analysis.index >= indices[115.], 'TR017 accelerated playback did not advance')
            analysis.stop_playback()
            paused_index = analysis.index
            paused = observed_forecasts()[0]
            pump(150)
            check('TR017 forecast remains fixed during a paused accelerated replay',
                  analysis.rate.currentData() == 10.0 and analysis.index == paused_index and observed_forecasts()[0] == paused)
            analysis.set_frame(indices[113.])
            check('Historical seek restores the original TR017 forecast without using elapsed wall time',
                  observed_forecasts()[0] == (observed[0]['global'], observed[0]['source']))
            analysis.rate.setCurrentIndex(analysis.rate.findData(1.0))
            inspector.technical_dialog.close()
        if os.environ.get('COASTAL_FUSION_VERIFY_INTEGRAL_TAIL') == '1':
            analysis.close_recording()
            window.spaces.setCurrentIndex(0)
            if window.simulator and window.simulator.running:
                window.stop_simulator()
            if window.receiver.is_active:
                window.stop_reception()
            window.test_mode.setChecked(True)
            window.console_processing.setCurrentIndex(window.console_processing.findData('available'))
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
            window.open_scenario(integral_path)
            window.spaces.setCurrentIndex(0)
            click(window.receive_button)
            endpoints.update((window.receiver.endpoint, window.receiver.control_endpoint))
            window.start_simulator()
            duration = window.simulator.configuration.duration
            wait_until(lambda: window.simulator.current_time >= duration - 5, 'Integral scenario reaches its final seconds',
                       seconds=90)
            window.refresh()
            before_end = window.console_map.size()
            check('Integral scenario is visible in the Console before completion',
                  window.console_map.isVisible() and bool(window.console_map.snapshot.tracks))
            capture('07-integral-before-end')
            wait_until(lambda: window.receiver.statistics().get('post_run_active'),
                       'Integral scenario enters live maintenance')
            path = window.receiver.recording_path
            window.refresh()
            check('Integral scenario ends with the same map size and active live maintenance',
                  window.simulator.state == 'completed' and window.receiver.is_active and path is not None
                  and window.console_map.isVisible() and window.console_map.snapshot.time >= duration
                  and window.console_map.size() == before_end and '\n' not in window.console_status.text(),
                  before=[before_end.width(), before_end.height()],
                  after=[window.console_map.width(), window.console_map.height()])
            capture('07-integral-live-maintenance')
            press_f6()
            before_pause = window.receiver.current_time, window.receiver.latest_snapshot
            pump(400)
            check('Integral maintenance can pause without changing its map layout or logical clock',
                  window.receiver.statistics()['paused']
                  and (window.receiver.current_time, window.receiver.latest_snapshot) == before_pause
                  and window.console_map.size() == before_end)
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(5))
            check('Integral tail uses the selected 5× rate while paused',
                  window.receiver.statistics()['coasting_rate'] == 5.)
            press_f6()
            wait_until(lambda: window.receiver.current_time > before_pause[0], 'Integral maintenance resumes')
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(10))
            wait_until(lambda: window.receiver.recording_path is None,
                       'Integral maintenance completes and closes its recording', seconds=90)
            with RecordingReader(path) as reader:
                tail_expirations = [event for event in reader.events(limit=2000)
                                    if event.get('kind') == 'track_expired' and event['time'] > duration]
            check('Integral tail records DROP events and leaves the Console ready for reception',
                  window.receiver.is_active and not window.receiver.latest_snapshot.tracks
                  and bool(tail_expirations) and window.console_map.size() == before_end,
                  expirations=[event['track_number'] for event in tail_expirations])
            recordings.append(str(path))
        check('Native Qt callbacks did not raise unhandled exceptions',not errors)
    except Exception:
        errors.append(traceback.format_exc())
    finally:
        if window is not None:
            owned_tcp({os.getpid()},endpoints)
            query_worker = window.analysis._query_worker
            contexts = tuple(window.analysis.sources)
            sessions = [ctx.jobs.session for ctx in contexts]
            readers = [ctx.candidate.reader for ctx in contexts if ctx.candidate]
            started=time.perf_counter()
            window.close()
            query_worker_closed = query_worker is None or not query_worker.isRunning()
            def running_workers():
                return [thread.name for thread in threading.enumerate() if thread.is_alive() and
                        (thread.name.startswith(('coastal-simulator','reception-','study_', 'recording-gospa_'))
                         or 'process_request_thread' in thread.name)]

            # Session and evaluation executors release their readers asynchronously.
            while time.perf_counter()-started < 10 and (window.isVisible() or running_workers()):
                app.processEvents()
                time.sleep(.015)
            app.processEvents()
            checks.append({'check': 'Closing joins the read-only Analysis query worker',
                           'passed': query_worker_closed})
            checks.append({'check': 'Closing releases study readers and evaluation jobs',
                           'passed': not window.isVisible() and not window.analysis.sources
                           and window.analysis.reader is None and not window.pending_recording_evaluations
                           and all(reader.connection is None for reader in readers)
                           and all(not session.sources for session in sessions)})
            report['close_seconds']=time.perf_counter()-started
            remaining=running_workers()
            sockets=owned_tcp({os.getpid()},endpoints)['owned_sockets']
            timers=[timer.objectName() for timer in window.findChildren(QtCore.QTimer) if timer.isActive()]
            report['cleanup']={'threads':remaining,'sockets':sockets,'timers':timers}
            checks.append({'check':'Closing releases owned services, sockets and timers','passed':not remaining and not sockets and not timers})
        report.update(recordings=recordings,finished_at=datetime.now(timezone.utc).isoformat(),
                      passed=not errors and all(check['passed'] for check in checks))
        (folder/'verification.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        __import__('sys').excepthook=original_exception
        threading.excepthook=original_thread_exception
        i18n.settings,desktop_controls.settings=settings_before
        faulthandler.disable()
        native.close()
    return report
