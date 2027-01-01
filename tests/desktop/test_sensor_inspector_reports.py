"""Causal Inspector filtering and stable sensor report navigation."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, Snapshot, TrackSnapshot
from coastal_fusion.i18n import tr
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.sensor_reports_verification import verify_sensor_reports
from tests.recording_factory import write_current_recording


def _item_data(item):
    return item.data(QtCore.Qt.ItemDataRole.UserRole)[5]


def test_sensor_report_history_respects_replay_and_updates_in_place(qtbot, tmp_path):
    config = ScenarioConfig(vessels=[])
    radar, ais = config.sensors[:2]
    track = TrackSnapshot('TR001', True, 'confirmed', 0., (1000., 2., 500., 1.),
                          ((1., 0., 0., 0.),)*4, 0., 0., 3, (radar.source_id,), 0.)
    frames = [Snapshot(stamp, (replace(track, time=stamp),), (),
              MetricPoint(stamp, None, None, None, None, None, 1, 0), stamp)
              for stamp in (3., 6., 14., 20., 25.)]
    anchor = ReportRecord('anchor', radar.source_id, 'radar', 1., 1., 0.,
                          sent_at=1., received_at=1.5, incorporated_at=5., decision_at=5.,
                          status='incorporated', association='confirmed_update', track_number='TR001',
                          values=(.3, 1100.))
    repetitive = [replace(anchor, report_id=f'r-{second}', observed_at=float(second),
                           sent_at=float(second), received_at=second+.1,
                           incorporated_at=second+.2, decision_at=second+.2)
                  for second in reversed(range(7, 25))]
    unrelated = replace(anchor, report_id='other-source', source_id=ais.source_id, kind='ais',
                        values=(1000., 500.), received_at=1.6, track_number='TR002')
    duplicate = replace(anchor, received_at=5.1, decision_at=5.1, incorporated_at=None, track_number=None,
                        status='duplicate', association='duplicate')
    unassociated = replace(anchor, report_id='unassociated', received_at=5.2, decision_at=5.2,
                           incorporated_at=5.2, track_number=None, association='unassociated')
    rejected = replace(anchor, report_id='rejected', received_at=5.3, decision_at=5.3,
                       incorporated_at=None, track_number=None, status='rejected_out_of_sequence',
                       association='', reason='Delayed observation')
    unreceived = replace(anchor, report_id='lost', received_at=None, incorporated_at=None,
                         decision_at=None, track_number=None, status='dropped_channel')
    path = write_current_recording(tmp_path / 'sensor-replay.sqlite', config, frames,
                                  [unassociated, unrelated, *repetitive, rejected, duplicate, anchor, unreceived])
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    window.resize(980, 710)
    window.show()
    window.spaces.setCurrentIndex(2)
    window.analysis.open_recording(path)
    window.analysis.set_frame(0)
    window._inspect_from_space(2, window._select_sensor, radar.source_id)
    panel, history = window.properties, window.properties.history
    panel.tabs.setCurrentIndex(1)
    qtbot.waitUntil(lambda: history.count() == 1)
    early = history.item(0)
    assert _item_data(early)['status'] == 'pending_fusion'
    assert not _item_data(early)['track_number'] and 'TR001' not in early.text()

    window.analysis.set_frame(1)
    assert history.count() == 4 and history.item(0) is early
    assert _item_data(early)['status'] == 'incorporated' and 'TR001' in early.text()
    assert [(_item_data(history.item(i))['report_id'], _item_data(history.item(i))['status'])
            for i in range(4)] == [('anchor', 'incorporated'), ('anchor', 'duplicate'),
                                   ('unassociated', 'incorporated'), ('rejected', 'rejected_out_of_sequence')]
    assert tr('Duplicate reception') in history.item(1).text()
    assert tr('Processed without track association') in history.item(2).text()

    window.analysis.set_frame(2)
    bar = history.verticalScrollBar()
    qtbot.waitUntil(lambda: history.count() == 11 and bar.maximum() > 0)
    assert bar.value() == bar.maximum()
    history.setCurrentItem(early)
    history.scrollToItem(early, QtWidgets.QAbstractItemView.ScrollHint.PositionAtTop)
    qtbot.waitUntil(lambda: bar.value() == 0)
    window.analysis.set_frame(3)
    assert history.count() == 17 and history.currentItem() is early and bar.value() == 0
    bar.setValue(bar.maximum())
    window.analysis.set_frame(4)
    assert history.count() == 22 and bar.value() == bar.maximum() and history.currentItem() is early
    received = [_item_data(history.item(i))['received_at'] for i in range(history.count())]
    assert received == sorted(received)
    assert all(_item_data(history.item(i))['source_id'] == radar.source_id for i in range(history.count()))

    window.analysis.set_frame(0)
    assert history.count() == 1 and history.currentItem() is early
    assert _item_data(early)['status'] == 'pending_fusion' and 'TR001' not in early.text()
    window._inspect_from_space(2, window._select_track, 'TR001')
    panel.tabs.setCurrentIndex(1)
    assert history.count() == 0
    window.analysis.set_frame(1)
    assert history.count() == 1 and _item_data(history.item(0))['report_id'] == 'anchor'
    window._inspect_from_space(2, window._select_sensor, ais.source_id)
    panel.tabs.setCurrentIndex(1)
    assert history.count() == 1 and _item_data(history.item(0))['report_id'] == 'other-source'


def test_sensor_reports_on_live_tcp_and_recorded_replay(qtbot, tmp_path):
    result = verify_sensor_reports(tmp_path / 'sensor-verify', capture_screenshots=False)
    assert result['passed'], result['errors']
