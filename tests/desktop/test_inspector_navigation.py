"""Context and user navigation survive ordinary inspector refreshes."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Snapshot, MetricPoint, TrackSnapshot, ReportRecord
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.i18n import tr
from coastal_fusion.report_details import ReportDetails
from tests.recording_factory import write_current_recording


def populated_window(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    config = ScenarioConfig()
    sensor = config.sensors[0]
    track = TrackSnapshot('TR001', True, 'confirmed', 10., (1000., 2., 500., 1.),
        ((1., 0., 0., 0.),)*4, 10., 10., 3, (sensor.source_id,), 0.)
    frame = Snapshot(10., (track,), (), MetricPoint(10.,None,None,None,None,None,1,0), 10.)
    report = ReportRecord('radar-inspector', sensor.source_id, 'radar', 10., 10., 0.,
        sent_at=10., received_at=10., incorporated_at=10., decision_at=10.,
        status='incorporated', association='confirmed_update', track_number='TR001', values=(.3, 1100.))
    path = write_current_recording(tmp_path/'inspector.sqlite', config, [frame], [report])
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    window.selected_track = track.number
    window.refresh_properties()
    return window


def test_inspector_has_one_canonical_identity(qtbot, tmp_path):
    window = populated_window(qtbot, tmp_path)
    panel = window.properties
    assert panel.title.text() == 'TR001'
    assert panel.tabs.count() == 2 and panel.status.text() == tr('Updated')
    assert set(panel.summary_fields.fields) == {'position', 'movement', 'last_observation', 'position_uncertainty'}
    assert panel.technical_fields is None
    assert window.properties_dock.windowTitle().startswith(tr('Inspector'))


def test_inspector_keeps_expansion_and_row_object_on_refresh(qtbot, tmp_path):
    window = populated_window(qtbot, tmp_path)
    panel = window.properties
    panel.tabs.setCurrentIndex(1)
    item = panel.history.currentItem()
    assert item is not None and 'Radar' in item.text()
    assert panel._open_current.context() == QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut
    window.refresh_properties()
    assert panel.in_track_reports and panel.history.currentItem() is item
    assert panel.report_detail.isHidden()


def test_report_history_appends_and_only_follows_while_at_the_end(qtbot, tmp_path):
    window = populated_window(qtbot, tmp_path)
    window.resize(1350, 740)
    window.show()
    analysis = window.analysis
    qtbot.waitUntil(lambda: analysis.loading is None)
    assert analysis.recording.ready and analysis.recording_source.path == tmp_path/'inspector.sqlite'
    panel = window.properties
    config = window.editor.configuration
    preview = window.analysis.frame(0)
    frame_times = (20., 25., 30., 10.)
    frames = [replace(preview, time=stamp, local_time=stamp) for stamp in sorted(frame_times)]
    template = window.analysis.reader.reports()[0]
    reports = [
        replace(template, report_id=f'r-{second}', observed_at=second, sent_at=second,
                received_at=second+.1, decision_at=second+.2, incorporated_at=second+.2,
                message_text=f'Original message {second}')
        for second in reversed(range(1, 30))
    ]
    path = write_current_recording(tmp_path/'chronological.sqlite', config, frames, reports)
    analysis.open_recording(path)
    qtbot.waitUntil(lambda: analysis.loading is None)
    assert analysis.recording.ready and analysis.recording_source.path == path
    analysis.set_frame(1)
    analysis._add('map')
    page = analysis.recording.map_page
    canvas = page.canvas
    qtbot.waitUntil(lambda: not page.loading and canvas.scene is not None and bool(canvas.targets))
    assert canvas.isVisible() and analysis.frame(analysis.index).time == 20.
    point = next(p for key, p, box in canvas.targets if key == ('track', 'TR001') and box is None)
    qtbot.mouseClick(canvas, QtCore.Qt.MouseButton.LeftButton, pos=(point * canvas.scale).toPoint())
    qtbot.waitUntil(window.properties_dock.isVisible)
    assert panel.title.text() == 'TR001'
    panel.tabs.setCurrentIndex(1)
    history = panel.history
    bar = history.verticalScrollBar()
    qtbot.waitUntil(lambda: history.count() == 19 and bar.maximum() > 0)
    assert bar.value() == bar.maximum()
    identifier = lambda item: item.data(QtCore.Qt.ItemDataRole.UserRole)[3].report_id
    assert [identifier(history.item(index)) for index in range(history.count())] == [
        f'r-{second}' for second in range(1, 20)]

    history.setCurrentRow(2)
    selected = history.currentItem()
    history.scrollToItem(selected, QtWidgets.QAbstractItemView.ScrollHint.PositionAtCenter)
    qtbot.waitUntil(lambda: history.viewport().rect().contains(history.visualItemRect(selected).center()))
    point = history.visualItemRect(selected).center()
    before_open = bar.value()
    qtbot.mouseClick(history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
    qtbot.mouseDClick(history.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
    qtbot.waitUntil(lambda: getattr(window, '_individual_report_dialog', None) is not None)
    dialog = window._individual_report_dialog
    detail = dialog.findChild(ReportDetails)
    assert detail.findChild(QtWidgets.QPlainTextEdit) is None
    assert detail.raw_message == 'Original message 3'
    assert 0 <= before_open < bar.maximum()
    window.analysis.set_frame(2)
    assert history.count() == 24 and identifier(history.item(23)) == 'r-24'
    assert history.currentItem() is selected and bar.value() == before_open
    assert window._individual_report_dialog is dialog and detail.raw_message == 'Original message 3'

    bar.setValue(bar.maximum())
    window.analysis.set_frame(3)
    assert history.count() == 29 and identifier(history.item(28)) == 'r-29'
    assert history.currentItem() is selected and bar.value() == bar.maximum()
    window.analysis.set_frame(0)
    assert history.count() == 9 and identifier(history.item(8)) == 'r-9'
    assert history.currentItem() is selected
    dialog.close()


def test_position_uses_chosen_geographic_representation(qtbot, tmp_path):
    window = populated_window(qtbot, tmp_path)
    window.preferences['coordinate_format'] = 'WGS84'
    window.refresh_properties()
    assert '°' in window.properties.summary_fields.fields['position'][1].text()


def test_ordinary_inspector_does_not_claim_continuous_observation(qtbot, tmp_path):
    window = populated_window(qtbot, tmp_path)
    panel = window.properties
    assert not {'state_reason', 'maintenance', 'predicted'}.intersection(panel.summary_fields.fields)
    assert 'Radar' in panel.sources.text()
    assert panel.technical_button.parent() is panel.tabs.widget(1)
    panel.open_technical_details()
    paths = panel.technical_fields._paths()
    assert ('predicted',) in paths
    assert {('internal', field) for field in ('state', 'covariance', 'internal_time', 'distinct_hits')} <= set(paths)
    panel.technical_dialog.close()


def test_source_reordering_preserves_current_leaf_and_expanded_history(qtbot):
    from coastal_fusion.element_inspector import ElementInspector,inspector_row
    widget=ElementInspector()
    qtbot.addWidget(widget)
    first=inspector_row('radar','Radar',children=[inspector_row('last','Last observation','1 s')])
    second=inspector_row('ais','AIS',children=[inspector_row('last','Last observation','2 s')])
    widget.present(('track','TR001'),[first,second])
    item=widget.topLevelItem(0)
    item.setExpanded(True)
    leaf=item.child(0)
    widget.setCurrentItem(leaf)
    widget.present(('track','TR001'),[second,first])
    assert widget.topLevelItem(1) is item and item.isExpanded()
    assert widget.currentItem() is leaf


def test_compact_inspector_keeps_origin_and_age_in_the_visible_value(qtbot):
    from PySide6 import QtWidgets
    from coastal_fusion.element_inspector import ElementInspector, inspector_row, inspector_section

    widget = ElementInspector()
    qtbot.addWidget(widget)
    widget.resize(256, 410)
    widget.show()
    rows = [inspector_row('origin', tr('Last position update'), '04:48.500', 'Radar', '01:51.500'),
            inspector_section('sources', tr('Sensors and maintenance'),
                              [inspector_row('radar', 'Radar', 'Prediction')], expanded=True)]
    widget.present(('track', 'TR004'), rows)

    def painted_value(item):
        option = QtWidgets.QStyleOptionViewItem()
        widget.itemDelegate().initStyleOption(option, widget.indexFromItem(item, 1))
        return option.text

    item, support = widget.topLevelItem(0), widget.topLevelItem(1)
    qtbot.waitUntil(lambda: widget.compact and widget.isColumnHidden(2) and widget.isColumnHidden(3))
    assert painted_value(item) == '04:48.500 · Radar · AoI 01:51.500'
    assert widget.visualItemRect(item).height() >= 2 * widget.fontMetrics().height()
    assert not widget.horizontalScrollBar().isVisible() and widget.horizontalScrollBar().value() == 0
    assert widget.columnWidth(0) + widget.columnWidth(1) == widget.viewport().width()
    widget.setCurrentItem(support.child(0))
    widget.resize(725, 410)
    qtbot.waitUntil(lambda: not widget.compact and not widget.isColumnHidden(3))
    assert painted_value(item) == '04:48.500'
    assert (item.text(2), item.text(3)) == ('Radar', '01:51.500')
    assert widget.headerItem().text(3) == 'AoI'
    assert widget.headerItem().toolTip(2) and widget.headerItem().toolTip(3)
    assert support.isExpanded() and widget.currentItem() is support.child(0)


def test_windows_accessible_inspector_routes_help_without_opening_a_tooltip(qtbot, monkeypatch):
    from PySide6 import QtCore, QtGui, QtWidgets
    from coastal_fusion.element_inspector import ElementInspector, inspector_row

    monkeypatch.setattr(QtGui.QGuiApplication, 'platformName', lambda: 'windows')
    monkeypatch.setattr(QtGui.QAccessible, 'isActive', lambda: True)
    widget = ElementInspector()
    qtbot.addWidget(widget)
    widget.resize(380, 410)
    widget.show()
    hint = 'Observation time.\nThe full timestamp remains available.'
    widget.present(('track', 'TR004'), [inspector_row('sample', 'Observation', '04:48.500', tooltip=hint)])
    item = widget.topLevelItem(0)
    index = widget.indexFromItem(item, 0)
    point = widget.visualRect(index).center()
    assert widget.indexAt(point) == index
    QtWidgets.QToolTip.hideText()
    event = QtGui.QHelpEvent(QtCore.QEvent.Type.ToolTip, point, widget.viewport().mapToGlobal(point))
    with qtbot.waitSignal(widget.field_help_requested) as emitted:
        QtWidgets.QApplication.sendEvent(widget.viewport(), event)
    assert emitted.args == ['Observation time. The full timestamp remains available.']
    assert index.data(QtCore.Qt.ItemDataRole.ToolTipRole) == hint
    assert not QtWidgets.QToolTip.isVisible()
