"""Stable, short source states and a real, identifiable history window."""
import time

from coastal_fusion.i18n import tr
from tests.desktop.test_product_workflow import window, small_configuration, set_scenario
from tests.reception.test_reception_service import Source


def test_source_history_has_an_explicit_empty_state(window):
    window.source_history_action.trigger()
    dialog = window._source_history_dialog
    assert dialog.isVisible()
    assert dialog.windowTitle() == tr('Historical sources')
    assert dialog.empty_label.isVisible()
    assert dialog.sources_table.rowCount() == 0
    assert not window.source_history_action.isCheckable()


def test_connection_table_has_fixed_widths_and_disconnected_sources_enter_history(window, qtbot):
    config = small_configuration()
    set_scenario(window, config)
    window.activate_reception()
    source = Source(window.receiver, config)
    try:
        qtbot.waitUntil(lambda: window.receiver.sources() and window.receiver.sources()[0].get('registered'))
        window.refresh()
        table = window.sources_table
        widths = [table.columnWidth(column) for column in range(table.columnCount())]
        assert table.horizontalHeaderItem(4).text() == tr('Last report')
        assert table.item(0, 2).text() == tr('Connected')
        assert table.item(0, 4).text() == tr('No data')
        source.detection(0)
        qtbot.waitUntil(lambda: window.receiver.sources()[0].get('last_detection_received_wall') is not None)
        window.refresh()
        assert table.item(0, 2).text() == tr('Connected')
        assert widths == [table.columnWidth(column) for column in range(table.columnCount())]
    finally:
        source.close()
    qtbot.waitUntil(lambda: window.receiver.statistics()['connections'] == 0)
    # Advance only this test's recorded disconnect instant past the 60 s visual
    # threshold. The source has really disconnected; science time is untouched.
    with window.receiver.lock:
        window.receiver._states[source.sensor.source_id]['disconnected_wall'] = time.time()-61
    window.refresh()
    assert table.rowCount() == 0
    window.source_history_action.trigger()
    dialog = window._source_history_dialog
    assert not dialog.empty_label.isVisible()
    assert dialog.sources_table.rowCount() == 1
    assert dialog.sources_table.item(0, 2).text() == tr('Disconnected')
