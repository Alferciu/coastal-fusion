"""A source pilot represents transport and actual receipt, independently of selection."""
from copy import deepcopy

import pytest
from PySide6 import QtCore, QtGui

from coastal_fusion.i18n import tr
from coastal_fusion.source_connections import (
    CONNECTED_COLOR, DISCONNECTED_COLOR, REPORT_COLOR, SOURCE_ID_ROLE,
    STATE_ACTIVE_ROLE, STATE_COLOR_ROLE, STATE_HELP, TECHNICAL_ERROR_HELP,
    SourceConnectionsTable, SourceStateDelegate,
)


def source(identifier='source-b', name='Beta', **changes):
    row = dict(source_id=identifier, name=name, kind='ais', connected=True,
               registered=True, messages_received=2, messages_rejected=0,
               last_received_wall=100., last_received_at=20.,
               last_detection_received_wall=None, last_detection_received_at=None,
               age_wall_seconds=2., observation_age_wall_seconds=None,
               last_content='status_report', last_error='')
    row.update(changes)
    return row


@pytest.fixture
def table(qtbot):
    widget = SourceConnectionsTable()
    qtbot.addWidget(widget)
    widget.resize(1200, 230)
    return widget


def test_state_replaces_both_ordinary_columns_and_explains_transport(table):
    row = source()
    original = deepcopy(row)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    assert table.columnCount() == 8
    assert [table.horizontalHeaderItem(i).text() for i in range(8)] == [
        tr(name) for name in ('Source', 'Type', 'State', 'Last message',
                             'Last report', 'Received', 'Rejected', 'Technical error')]
    item = table.item(0, 2)
    assert item.text() == tr('Connected')
    assert item.data(STATE_COLOR_ROLE) == CONNECTED_COLOR
    assert item.data(STATE_ACTIVE_ROLE) is False
    assert item.data(QtCore.Qt.ItemDataRole.AccessibleTextRole) == tr('Connected')
    assert tr('Waiting for the next report') in item.toolTip()
    assert item.data(QtCore.Qt.ItemDataRole.AccessibleDescriptionRole) == item.toolTip()
    assert table.horizontalHeaderItem(2).toolTip() == tr(STATE_HELP)
    assert isinstance(table.itemDelegateForColumn(2), SourceStateDelegate)
    assert row == original


def test_report_pulse_coalesces_and_silence_keeps_transport_connected(table):
    row = source()
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    row.update(messages_received=3, last_received_wall=101.,
               last_detection_received_wall=101., last_content='detection_report')
    table.set_sources([row], wall_now=101., monotonic_now=21.)
    assert table.item(0, 2).data(STATE_ACTIVE_ROLE) is True
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == REPORT_COLOR
    row.update(messages_received=4, last_received_wall=101.1,
               last_detection_received_wall=101.1)
    table.set_sources([row], wall_now=101.1, monotonic_now=21.1)
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == REPORT_COLOR
    table.set_sources([row], wall_now=101.8, monotonic_now=21.8)
    assert table.item(0, 2).data(STATE_ACTIVE_ROLE) is False
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == CONNECTED_COLOR
    # AIS may legitimately remain silent for much longer than the pulse.
    table.set_sources([row], wall_now=1000., monotonic_now=920.)
    assert table.item(0, 2).text() == tr('Connected')
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == CONNECTED_COLOR
    assert row['connected'] and row['registered']
    assert row['last_detection_received_wall'] == 101.1


def test_control_messages_and_plain_refresh_do_not_create_activity(table):
    row = source()
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    for count, content in enumerate(('registration', 'status_report', 'status_report'), 3):
        row.update(messages_received=count, last_content=content,
                   last_received_wall=float(count+100))
        table.set_sources([row], wall_now=float(count+100), monotonic_now=float(count+20))
        assert table.item(0, 2).data(STATE_ACTIVE_ROLE) is False
        assert table.item(0, 2).data(STATE_COLOR_ROLE) == CONNECTED_COLOR
    table.set_sources([row], wall_now=200., monotonic_now=120.)
    assert table.item(0, 2).data(STATE_ACTIVE_ROLE) is False


@pytest.mark.parametrize('registered,error', [(True, ''), (False, ''), (False, 'Unsupported registration')])
def test_disconnection_is_red_even_immediately_after_a_received_report(table, registered, error):
    row = source(connected=False, registered=registered, last_error=error,
                 last_content='detection_report', last_detection_received_wall=100.)
    original = deepcopy(row)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    assert table.item(0, 2).text().startswith(tr('Disconnected'))
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == DISCONNECTED_COLOR
    assert table.item(0, 2).data(STATE_ACTIVE_ROLE) is False
    assert row == original


@pytest.mark.parametrize('error,expected', [('', 'Pending'), ('Unsupported registration', 'Rejected')])
def test_pending_or_rejected_registration_stays_distinct_from_connection(table, error, expected):
    row = source(registered=False, last_error=error)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    item = table.item(0, 2)
    assert item.text().startswith(tr('Connected'))
    assert tr('Registration rejected' if error else 'Registration pending') in item.text()
    assert tr('Registration: {state}', state=tr(expected)) in item.toolTip()
    assert item.data(STATE_COLOR_ROLE) == CONNECTED_COLOR
    assert row['registered'] is False and row['last_error'] == error


def test_error_help_describes_technical_message_rejection_not_scientific_tracking(table):
    row = source(last_error='Duplicate source/report identifier.', messages_rejected=1)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    assert table.item(0, 7).text() == tr(row['last_error'])
    assert tr(TECHNICAL_ERROR_HELP) == table.horizontalHeaderItem(7).toolTip()
    assert tr(row['last_error']) in table.item(0, 7).toolTip()
    assert tr(TECHNICAL_ERROR_HELP) in table.item(0, 7).toolTip()
    row['last_error'] = ''  # The receiver clears the field after a valid message.
    table.set_sources([row], wall_now=101., monotonic_now=21.)
    assert table.item(0, 7).text() == ''
    assert tr('No current technical message rejection.') in table.item(0, 7).toolTip()
    assert table.item(0, 6).text() == '1'  # History counter is not erased.


def test_numeric_and_time_sorting_selection_and_restore_keep_source_ids(table):
    rows = [source(), source('source-a', 'alpha', messages_received=10,
                            last_received_wall=100.+86400.)]
    table.set_sources(rows, wall_now=100000., monotonic_now=20.)
    table.selectRow(0)
    table.setCurrentCell(0, 0, QtCore.QItemSelectionModel.SelectionFlag.NoUpdate)
    table.horizontalHeader().sectionClicked.emit(5)
    assert [table.source_at(i)['source_id'] for i in range(2)] == ['source-b', 'source-a']
    table.horizontalHeader().sectionClicked.emit(3)
    assert [table.source_at(i)['source_id'] for i in range(2)] == ['source-b', 'source-a']
    table.horizontalHeader().sectionClicked.emit(0)
    assert table.source_at(0)['source_id'] == 'source-a'
    table.set_sources(rows, wall_now=100001., monotonic_now=21.)
    assert table.source_at(table.currentRow())['source_id'] == 'source-b'
    selected = {table.item(index.row(), 0).data(SOURCE_ID_ROLE) for index in table.selectedIndexes()}
    assert selected == {'source-b'}
    table.restore_appearance_order()
    assert table.source_at(0)['source_id'] == 'source-b'


def test_state_sort_does_not_reorder_rows_when_the_activity_pulses(table):
    rows = [source(), source('source-a', 'alpha')]
    table.set_sources(rows, wall_now=100., monotonic_now=20.)
    table.horizontalHeader().sectionClicked.emit(2)
    initial = [table.source_at(i)['source_id'] for i in range(2)]
    rows[1].update(messages_received=3, last_received_wall=101.,
                   last_detection_received_wall=101., last_content='detection_report')
    table.set_sources(rows, wall_now=101., monotonic_now=21.)
    assert [table.source_at(i)['source_id'] for i in range(2)] == initial


def lamp_pixels(table, expected):
    image = table.viewport().grab().toImage()
    ratio = image.devicePixelRatio()
    rect = table.visualItemRect(table.item(0, 2))
    # Inspect the left decoration area, excluding any text or selection border.
    pixels = [image.pixelColor(x, y).name()
              for x in range(round((rect.left()+4)*ratio), round((rect.left()+21)*ratio))
              for y in range(round((rect.top()+3)*ratio), round((rect.bottom()-3)*ratio))]
    return pixels.count(expected)


@pytest.mark.parametrize('connected,bright,color', [
    (True, False, CONNECTED_COLOR), (True, True, REPORT_COLOR),
    (False, False, DISCONNECTED_COLOR),
])
def test_selected_cell_preserves_the_actual_drawn_pilot_color(table, qtbot, connected, bright, color):
    # Force black selected text: a text-bullet indicator would become black.
    table.setStyleSheet('QTableWidget::item:selected { color: #000000; background: #28536b; }')
    row = source(connected=connected, last_content='detection_report' if bright else 'status_report',
                 last_detection_received_wall=100. if bright else None)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    table.show()
    qtbot.waitExposed(table)
    unselected = lamp_pixels(table, color)
    assert unselected >= 20
    table.selectRow(0)
    table.setCurrentCell(0, 2)
    qtbot.wait(10)
    assert table.item(0, 2).isSelected()
    assert lamp_pixels(table, color) >= 20
    # The periodic refresh keeps both the selection and the chosen pilot.
    table.set_sources([row], wall_now=100.1, monotonic_now=20.1)
    assert table.item(0, 2).isSelected()
    assert lamp_pixels(table, color) >= 20
    assert table.item(0, 2).data(STATE_COLOR_ROLE) == color


def test_reception_time_headers_and_short_help_stay_on_the_new_columns(table):
    row = source(last_detection_received_wall=99., last_detection_received_at=19.,
                 observation_age_wall_seconds=1.)
    table.set_sources([row], wall_now=100., monotonic_now=20.)
    assert table.item(0, 3).text() in table.item(0, 3).toolTip()
    assert table.item(0, 4).text() in table.item(0, 4).toolTip()
    assert len(table.item(0, 3).toolTip().splitlines()) == 2
    assert len(table.item(0, 4).toolTip().splitlines()) == 2
    assert 'Unix' not in table.item(0, 3).toolTip()
