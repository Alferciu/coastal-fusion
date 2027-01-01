"""Receipt clocks, sortable source identity and causal Inspector integration."""
from copy import deepcopy
from dataclasses import replace
import sqlite3

from PySide6 import QtCore, QtGui
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Snapshot, MetricPoint, RunResult
from coastal_fusion.i18n import tr
from coastal_fusion.presentation_units import reception_instant
from coastal_fusion.recording import RecordingReader
from coastal_fusion.source_connections import SourceConnectionsTable, source_time, STATE_COLOR_ROLE
from tests.recording_factory import write_current_recording
from tests.desktop.test_product_workflow import window
from tests.desktop.test_source_provenance_inspector import track, record, copy_record


def source(identifier='source-b', name='Beta', **changes):
    fields = dict(source_id=identifier, name=name, kind='ais', registered=True,
                  connected=True, messages_received=2, messages_rejected=0,
                  last_received_wall=1794774988.941973, last_received_at=20.,
                  last_detection_received_wall=1794774978.941973,
                  last_detection_received_at=10., age_wall_seconds=2.,
                  observation_age_wall_seconds=12., last_content='status_report')
    fields.update(changes)
    return fields


def table_rows(table):
    return [table.source_at(index)['source_id'] for index in range(table.rowCount())]


def inspector_items(widget):
    def visit(parent):
        for index in range(parent.childCount()):
            child = parent.child(index)
            yield child
            yield from visit(child)
    return {item.data(0, QtCore.Qt.ItemDataRole.UserRole): item
            for item in visit(widget.invisibleRootItem())}


def test_last_message_and_report_have_distinct_clocks_but_each_help_matches_its_cell(window):
    row = source()
    original = deepcopy(row)
    window._fill_sources_table(window.sources_table, [row])
    message, report = [window.sources_table.item(0, column) for column in (3, 4)]
    assert message.text() == reception_instant(row['last_received_wall'], 20.)[0]
    assert report.text() == reception_instant(row['last_detection_received_wall'], 10.)[0]
    assert message.text() != report.text()
    for item in (message, report):
        assert item.text() in item.toolTip()
        assert 'Unix' not in item.toolTip()
        assert '+01:00' not in item.toolTip()
        assert len(item.toolTip().splitlines()) == 2
    assert '12,0 s' in report.toolTip()
    assert row == original
    assert 'registration' in window.sources_table.horizontalHeaderItem(3).toolTip().lower() or \
        'registro' in window.sources_table.horizontalHeaderItem(3).toolTip().lower()


@pytest.mark.parametrize('physical', [None, float('nan'), 'bad', True, 1e30])
def test_relative_source_clock_remains_explicit_and_technical_detail_keeps_precision(physical):
    text, help_text, exact, key = source_time(source(
        last_received_wall=physical, last_received_at=39.100055))
    assert text == tr('Relative')+' 39.100 s'
    assert text in help_text and 'Unix' not in help_text
    assert '39.100055' in exact and key == (1, 39.100055)


def test_source_clock_full_values_move_to_technical_source_inspector(window, monkeypatch):
    row = source()
    monkeypatch.setattr(window.receiver, 'sources', lambda: [row])
    window._inspector_space = 0
    window.selected_sensor_id = row['source_id']
    window.refresh_properties()
    panel = window.properties
    fields = panel.summary_fields.fields
    assert fields['registration'][1].text() == tr('Accepted')
    assert fields['last_message'][1].text() == source_time(row)[0]
    assert 'last_received_wall' not in fields
    panel.open_technical_details()
    items = inspector_items(panel.technical_fields)
    assert repr(row['last_received_wall']) in items['last_received_wall'].text(1)
    assert 'Unix:' in items['last_message_clock_detail'].text(1)
    assert repr(row['last_received_at']) in items['last_received_at'].text(1)
    panel.technical_dialog.close()


@pytest.mark.parametrize('registered,error,expected', [
    (False, '', 'Pending'), (False, 'Unsupported registration', 'Rejected'),
    (True, '', 'Accepted'),
])
def test_transport_and_registration_are_distinct_and_reasons_are_retained(
        window, monkeypatch, registered, error, expected):
    row = source(registered=registered, last_error=error)
    monkeypatch.setattr(window.receiver, 'sources', lambda: [row])
    window._fill_sources_table(window.sources_table, [row])
    assert tr('Registered') not in [window.sources_table.item(0, column).text()
                                    for column in range(window.sources_table.columnCount())]
    window._inspector_space = 0
    window.selected_sensor_id = row['source_id']
    window.refresh_properties()
    fields = window.properties.summary_fields.fields
    assert fields['connection'][1].text() == tr('Connected')
    assert fields['registration'][1].text() == tr(expected)
    assert fields['error'][1].text() == (error or '—')
    if not registered:
        assert tr('Registration rejected' if error else 'Registration pending') in window.sources_table.item(0, 2).text()


def test_source_activity_is_a_real_report_pulse_not_a_refresh_or_control_message(qtbot):
    table = SourceConnectionsTable()
    qtbot.addWidget(table)
    row = source(last_received_wall=90., last_detection_received_wall=None)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    dark = table.item(0, 2).data(STATE_COLOR_ROLE)
    row.update(last_content='detection_report', messages_received=3,
               last_received_wall=100., last_detection_received_wall=100.)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    bright = table.item(0, 2).data(STATE_COLOR_ROLE)
    assert bright != dark
    table.set_sources([row], wall_now=100.7, monotonic_now=20.7)
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == dark
    row.update(last_content='status_report', messages_received=4, last_received_wall=101.)
    table.set_sources([row], wall_now=101., monotonic_now=21.)
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == dark


def test_sorting_uses_numbers_and_epochs_and_restores_first_appearance(qtbot):
    table = SourceConnectionsTable()
    qtbot.addWidget(table)
    rows = [source(), source('source-a', 'alpha', messages_received=10,
             last_received_wall=1794774988.941973+86400.)]
    table.set_sources(rows)
    assert table_rows(table) == ['source-b', 'source-a']
    table.horizontalHeader().sectionClicked.emit(0)
    assert table_rows(table) == ['source-a', 'source-b']
    table.horizontalHeader().sectionClicked.emit(0)
    assert table_rows(table) == ['source-b', 'source-a']
    table.horizontalHeader().sectionClicked.emit(5)
    assert table_rows(table) == ['source-b', 'source-a']  # 2 precedes 10.
    table.horizontalHeader().sectionClicked.emit(3)
    assert table_rows(table) == ['source-b', 'source-a']  # Identical clock face, next date.
    table.restore_appearance_order()
    assert table_rows(table) == ['source-b', 'source-a']
    table.set_sources(list(reversed(rows)))
    assert table_rows(table) == ['source-b', 'source-a']


def test_selection_and_row_actions_follow_source_identity_after_sort_refresh(qtbot):
    table = SourceConnectionsTable()
    qtbot.addWidget(table)
    rows = [source(), source('source-a', 'alpha', messages_received=10)]
    table.set_sources(rows)
    table.selectRow(0)
    table.setCurrentCell(0, 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate)
    table.horizontalHeader().sectionClicked.emit(0)
    rows[0]['messages_received'] = 20
    table.set_sources(rows)
    assert table.source_at(table.currentRow())['source_id'] == 'source-b'
    assert {table.source_at(index.row())['source_id'] for index in table.selectedIndexes()} == {'source-b'}
    table.set_sources([rows[1]])
    assert table.currentRow() == -1 and not table.selectedIndexes()


def test_console_eoir_inspection_omits_derived_geometry_without_private_access(window, tmp_path, monkeypatch):
    config = ScenarioConfig(vessels=[])
    sensor = next(item for item in config.sensors if item.kind == 'eoir')
    sensor.east, sensor.north, sensor.max_range_m = 10., 20., 1.
    estimate = track(source_ids=(sensor.source_id,), identity=None, identity_source=None)
    report = record(source=sensor.source_id, kind='eoir', values=(.3,), identity=None)
    frame = Snapshot(10., (estimate,), (), MetricPoint(10.,None,None,None,None,None,1,0), 8., 'run-1')
    path = write_current_recording(tmp_path/'no-private-inspector.sqlite', config, [frame], [report])

    class Forbidden:
        def __getattr__(self, name):
            raise AssertionError('Private simulator access: '+name)
        def __iter__(self):
            raise AssertionError('Private truth iteration')
        def __bool__(self):
            raise AssertionError('Private truth access')

    def forbidden_geometry(*args, **kwargs):
        raise AssertionError('EO/IR must not request geometry calculated from the track')

    monkeypatch.setattr('coastal_fusion.source_inspection.calculated_track_geometry', forbidden_geometry)

    with RecordingReader(path) as reader:
        denied = {'evaluations', 'snapshots', 'metadata', 'executions'}
        def authorize(action, table, *_):
            return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table in denied else sqlite3.SQLITE_OK
        reader.connection.set_authorizer(authorize)
        monkeypatch.setattr(window, '_current_reader', lambda: reader)
        window.console_map.configuration = config
        window.console_map.snapshot = replace(frame, truth=Forbidden())
        window._inspector_space = 0
        window.selected_track = estimate.number
        window.preferences['distance_unit'] = 'm'
        window.simulator = Forbidden()
        try:
            window.refresh_properties()
            panel = window.properties
            panel.open_technical_details()
            fields = panel.technical_fields._paths()
            assert not any(path[-1] in {'geometry', 'range', 'bearing', 'original_measurement'} for path in fields)
            panel.technical_dialog.close()
            panel.tabs.setCurrentIndex(1)
            panel.history.itemDoubleClicked.emit(panel.history.item(0))
            from coastal_fusion.report_details import ReportDetails
            detail = window._individual_report_dialog
            assert detail.findChild(ReportDetails).converted_fields.fields['decoded_bearing'][1].text() == '0.3 rad'
            detail.close()
            assert estimate.last_kinematic_at == 8.
        finally:
            window.simulator = None


def test_duplicate_reception_group_and_report_count_do_not_modify_the_track(window, tmp_path):
    config = ScenarioConfig(vessels=[])
    ais = next(item for item in config.sensors if item.kind == 'ais')
    other = deepcopy(ais)
    other.node_id, other.name = 'f22f3d98-e4eb-47c5-9c36-6fc08016cb9b', 'AIS copy'
    config.sensors.append(other)
    estimate = track(source_ids=(ais.source_id,), identity_source=ais.source_id,
                     report_ids=('canonical-report',))
    reports = [record('canonical-report', ais.source_id),
               copy_record('copy-report', other.source_id, track_number=None)]
    original = deepcopy(estimate)
    frame = Snapshot(10., (estimate,), (), MetricPoint(10.,None,None,None,None,None,1,0), 8., 'run-1')
    path = write_current_recording(tmp_path/'duplicate-inspector.sqlite', config, [frame], reports)
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    window._inspect_from_space(2, window._select_track, estimate.number)
    panel = window.properties
    assert panel.sources.text() == ais.name
    panel.tabs.setCurrentIndex(1)
    assert panel.history.count() == 2
    assert panel.history.item(0).text().startswith(ais.name)
    copy = panel.history.item(1)
    assert copy.text().startswith('AIS copy')
    panel.history.itemDoubleClicked.emit(copy)
    from coastal_fusion.report_details import ReportDetails
    detail = window._individual_report_dialog
    fields = detail.findChild(ReportDetails).processing_fields.fields
    assert fields['status'][1].text() == tr('duplicate')
    assert not {'incorporated_at', 'track'}.intersection(fields)
    panel.technical_button.click()
    assert ('internal', 'state') in panel.technical_fields._paths()
    panel.technical_dialog.close()
    detail.close()
    assert estimate == original and estimate.identity_aoi == 2.
    window._open_track_reports(2, estimate.number)
    dialog = window._track_report_dialogs[-1]
    assert dialog.at_time == frame.time
    assert dialog.table.rowCount() == 1
    assert dialog.table.item(0, 0).text() == 'canonical-report'
    dialog.close()


def test_completed_console_visual_policy_includes_inactive_reception(window, monkeypatch):
    values = []
    monkeypatch.setattr(window.console_map, 'set_console_reception_active',
                        lambda active, **kwargs: values.append((active, kwargs)))
    window.refresh()
    assert values[-1][0] is False and values[-1][1]['completed'] is True


def test_legend_preference_is_persisted_and_does_not_show_a_simulator_legend(window, qtbot):
    from coastal_fusion.desktop_controls import load_presentation
    window.apply_preferences({**window.preferences, 'show_legend': True})
    window.apply_preferences({**window.preferences, 'show_legend': False})
    assert not window.preferences['show_legend'] and not load_presentation()['show_legend']
    assert all(not widget.preferences['show_legend']
               for widget in (window.console_map, window.sim_map, window.analysis.map))
    window.apply_preferences({**window.preferences, 'show_legend': True})
    assert not window.console_map._legend.isHidden()
    assert window.analysis.map._legend_button.isChecked()
    window.spaces.setCurrentIndex(2)
    assert window.analysis.map.isHidden()
    assert window.analysis.stack.currentWidget() is window.analysis.welcome
    assert load_presentation()['show_legend']
    assert window.sim_map._legend.isHidden()


def test_already_open_receipt_tooltip_follows_a_new_report_without_moving_pointer(qtbot, monkeypatch):
    from PySide6 import QtTest, QtWidgets
    table = SourceConnectionsTable()
    qtbot.addWidget(table)
    table.resize(1300, 180)
    row = source()
    table.set_sources([row])
    table.show()
    table.activateWindow()
    table.raise_()
    qtbot.waitExposed(table)
    qtbot.wait(150)
    index = table.model().index(0, 4)
    point = table.visualRect(index).center()
    # A unit test supplies a coherent stationary hover; desktop mouse gestures
    # and the native popup reproduction are checked separately.
    monkeypatch.setattr(QtGui.QCursor, 'pos',
        lambda: table.viewport().mapToGlobal(table.visualRect(index).center()))
    qtbot.waitUntil(table.isActiveWindow)
    old_text = table.item(0, 4).text()
    QtWidgets.QToolTip.showText(table.viewport().mapToGlobal(point), table.item(0, 4).toolTip(), table.viewport())
    qtbot.waitUntil(QtWidgets.QToolTip.isVisible)
    try:
        row['last_detection_received_wall'] += 10.
        row['last_detection_received_at'] += 10.
        table.set_sources([row])
        qtbot.wait(30)
        assert old_text != table.item(0, 4).text()
        assert table.item(0, 4).text() in QtWidgets.QToolTip.text()
        assert QtWidgets.QToolTip.text() == table.item(0, 4).toolTip()
    finally:
        QtWidgets.QToolTip.hideText()


def test_legend_preference_does_not_reset_existing_per_map_label_offsets(window):
    window.apply_preferences({**window.preferences, 'show_legend': True})
    maps = (window.console_map, window.sim_map, window.analysis.map)
    for index, widget in enumerate(maps):
        widget.preferences['label_offsets'] = {'TR001': [11.+index, 12.+index]}
    before = [deepcopy(widget.preferences['label_offsets']) for widget in maps]
    window.apply_preferences({**window.preferences, 'show_legend': False})
    assert [widget.preferences['label_offsets'] for widget in maps] == before


@pytest.mark.parametrize('active,stats,presentation,expected', [
    (True, {'execution': {'id': 'run', 'state': 'completed'}, 'recording_state': 'waiting', 'paused': True},
     None, {'paused': False, 'completed': True}),
    (True, {'execution': {'id': 'run', 'state': 'running'}, 'paused': True},
     None, {'paused': True, 'completed': False}),
    (True, {'execution': {'id': 'new', 'state': 'running'}},
     {'execution_id': 'old', 'session_id': 'session', 'state': 'completed'},
     {'paused': False, 'completed': False}),
    (True, {'execution': {'id': 'run', 'state': 'running'}},
     {'execution_id': 'run', 'session_id': 'session', 'state': 'completed'},
     {'paused': False, 'completed': True}),
    (True, {'execution': {'id': 'new', 'state': 'running'}},
     {'execution_id': 'old', 'session_id': 'session', 'state': 'paused'},
     {'paused': False, 'completed': False}),
    (False, {'execution': {'id': 'run', 'state': 'running'}, 'paused': True},
     None, {'paused': False, 'completed': True}),
])
def test_visual_lifecycle_uses_the_current_execution_not_a_stale_pause(active, stats, presentation, expected):
    from coastal_fusion.product_window import _console_display_lifecycle
    assert _console_display_lifecycle(active, stats, presentation, 'session') == {
        **expected, 'clock_advancing': False, 'rate': None,
    }


@pytest.mark.parametrize('paused', [False, True])
def test_visual_lifecycle_uses_the_post_run_clock_and_rate_while_reception_continues(paused):
    from coastal_fusion.product_window import _console_display_lifecycle
    stats = {'execution': {'id': 'run', 'state': 'completed'},
             'post_run_active': True, 'coasting_rate': 10., 'paused': paused}
    assert _console_display_lifecycle(True, stats, None, 'session') == {
        'paused': paused, 'completed': True, 'clock_advancing': True, 'rate': 10.,
    }


def test_stopping_a_paused_test_continues_maintenance_and_can_pause_shared_clock(window, qtbot):
    from tests.desktop.test_product_workflow import small_configuration, set_scenario
    set_scenario(window, small_configuration(10.))
    window.test_mode.setChecked(True)
    window.activate_reception()
    window.start_simulator()
    qtbot.waitUntil(lambda: window.receiver.latest_snapshot is not None
                   and bool(window.receiver.latest_snapshot.tracks), timeout=15000)
    window.pause_simulator()
    qtbot.waitUntil(lambda: window.simulator.state == 'paused', timeout=5000)
    window.stop_simulator()
    window.spaces.setCurrentIndex(0)
    window.refresh()
    stats = window.receiver.statistics()
    assert stats['execution']['state'] == 'completed' and stats['post_run_active']
    assert window.console_map._console_reports_completed
    assert window.console_map._console_pause_started is None
    assert window.console_map._visible_reports()
    window.pause_experiment_action.trigger()
    snapshot, logical_time = window.receiver.latest_snapshot, window.receiver.current_time
    reader = window._current_reader()
    counts = (reader.report_count, reader.snapshot_count)
    qtbot.wait(300)
    window.refresh()
    assert window.console_map._visible_reports()
    assert window.receiver.latest_snapshot == snapshot and window.receiver.current_time == logical_time
    assert (reader.report_count, reader.snapshot_count) == counts


def test_three_ais_receivers_over_real_sapient_tcp_remain_separate_from_track_updates(window, qtbot):
    from tests.desktop.test_product_workflow import small_configuration, set_scenario, wait_for_completion
    config = small_configuration(.5)
    ais = next(item for item in config.sensors if item.kind == 'ais')
    for number, identifier in enumerate((
            '6b3f37ac-92c9-4c06-bb44-a28fab8c4731',
            'ecc99f6b-eb88-48bf-ab59-cf1f233a4732'), 1):
        copied = deepcopy(ais)
        copied.node_id, copied.name = identifier, 'AIS copy '+str(number)
        config.sensors.append(copied)
    set_scenario(window, config)
    window.test_mode.setChecked(True)
    window.activate_reception()
    window.start_simulator()
    wait_for_completion(qtbot, window)
    assert len(window.receiver.sources()) == 5
    path = window.receiver.last_recording_path
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    eligible = [index for index in range(window.analysis.frame_count)
                if window.analysis.frame(index).tracks]
    window.analysis.set_frame(eligible[-1])
    estimate = window.analysis.map.snapshot.tracks[0]
    before = deepcopy(estimate)
    window._inspect_from_space(2, window._select_track, estimate.number)
    panel = window.properties
    panel.tabs.setCurrentIndex(1)
    entries = [panel.history.item(index).data(QtCore.Qt.ItemDataRole.UserRole)
               for index in range(panel.history.count())]
    used = {entry[3].source_id for entry in entries if entry[3].status == 'incorporated'}
    duplicate = {entry[3].source_id for entry in entries if entry[3].status == 'duplicate'}
    ais_ids = {item.source_id for item in config.sensors if item.kind == 'ais'}
    assert len(used.intersection(ais_ids)) == 1
    assert len(duplicate) == 2 and used.isdisjoint(duplicate)
    assert used.intersection(ais_ids) | duplicate == ais_ids
    assert estimate == before
    reports = window.analysis.reader.reports(100)
    assert {item.source_id for item in reports} == {item.source_id for item in config.sensors}
    assert all(item.incorporated_at is None for item in reports if item.status == 'duplicate')
