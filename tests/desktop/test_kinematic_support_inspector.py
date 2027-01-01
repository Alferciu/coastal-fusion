"""Published maintenance support is inspectable independently of AIS identity."""

from dataclasses import replace
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.configuration_panel import ConfigurationEditor
from coastal_fusion.domain import MetricPoint, ReportRecord, Snapshot, TrackSnapshot
from coastal_fusion.element_inspector import (
    ais_cadence_row, horizontal_major_axis_std, latest_reported_ais_class, maintenance_summary, sensor_support_row,
)
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.maintenance import ais_support
from coastal_fusion.maintenance_display_verification import verify_inspector_maintenance
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_current_recording


def test_recorded_kinematic_support_keeps_its_origin_at_the_viewed_publication(qtbot, tmp_path):
    config = ScenarioConfig()
    radar, ais, eoir = config.sensors[:3]
    track = TrackSnapshot(
        'TR001', True, 'confirmed', 90.0, (1000.0, 2.0, 500.0, 1.0),
        ((9., 0., 4., 0.), (0., 9100., 0., 0.), (4., 0., 9., 0.), (0., 0., 0., 18000.)),
        89.0, 89.0, 3, (radar.source_id, ais.source_id, eoir.source_id), 1.0,
        identity='224000001', identity_source=ais.source_id, identity_at=0.0, predicted=True,
        classification='Small vessel', classification_source=eoir.source_id, classification_at=86.0,
        maintenance={'expected_until': 104., 'lost_at': 109., 'drop_at': 114.},
        kinematic_supports={
            radar.source_id: {
                'name': radar.name, 'kind': 'radar', 'observed_at': 89.0, 'period': 5.0,
                'expected_until': 104.0, 'lost_at': 109.0, 'drop_at': 114.0,
            },
            ais.source_id: {
                'name': ais.name, 'kind': 'ais', 'observed_at': 0.0, 'period': 30.0,
                'expected_until': 30.0, 'lost_at': 80.0, 'drop_at': 90.0,
            },
        },
    )
    later = replace(track, time=91., position_aoi=2.,
                    covariance=((25., 0., 0., 0.), (0., 9100., 0., 0.),
                                (0., 0., 9., 0.), (0., 0., 0., 18000.)))
    snapshots = [Snapshot(time, (sample,), (),
                          MetricPoint(time, None, None, None, None, None, 1, 0), time)
                 for sample in (track, later) for time in (sample.time,)]
    path = write_current_recording(tmp_path / 'maintenance.sqlite', config, snapshots)
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    window.analysis.set_frame(0)
    window.selected_track = track.number
    window.refresh_properties()

    panel = window.properties
    panel.tabs.setCurrentIndex(1)
    panel.open_technical_details()
    rows = panel.technical_fields._paths()
    support = rows[('sources',)]
    support.setExpanded(True)
    radar_row, ais_row = rows[('sources', radar.source_id)], rows[('sources', ais.source_id)]
    radar_path, ais_path = ('sources', radar.source_id), ('sources', ais.source_id)
    for sensor, heading, kind, state in ((radar, radar_row, 'Radar', 'Updated'), (ais, ais_row, 'AIS', 'LOST')):
        assert heading.text(0) == sensor.name
        assert heading.text(1) == sensor.source_id
        assert heading.toolTip(1) == sensor.source_id
        assert heading.text(2) == heading.text(3) == ''
        assert heading.child(0).text(0) == tr('State') and heading.child(0).text(1) == tr(state)
        assert heading.child(1).text(0) == tr('Type') and heading.child(1).text(1) == kind
    assert rows[(*radar_path, 'observation')].text(1) == '01:29.000'
    assert rows[(*radar_path, 'observation')].text(3) == '00:01.000'
    assert rows[(*ais_path, 'observation')].text(1) == '00:00.000'
    assert rows[(*ais_path, 'interval')].text(1) == f'30 s · {tr("Provenance unavailable")}'
    assert rows[(*ais_path, 'navigation_status')].text(1) == tr('No navigation status reported')
    assert rows[(*ais_path, 'drop_at')].text(1) == tr('Deadline {time}', time='01:30.000')
    assert ('identifier',) not in {path[len(ais_path):] for path in rows if path[:len(ais_path)] == ais_path}
    eoir_row = rows[('sources', eoir.source_id)]
    assert eoir_row.text(0) == eoir.name and eoir_row.toolTip(1) == eoir.source_id
    assert eoir_row.child(0).text(0) == tr('Type') and eoir_row.child(0).text(1) == 'EO/IR'
    assert eoir_row.child(1).text(0) == tr('Classification')
    assert eoir_row.child(1).text(1) == tr(track.classification) and not eoir_row.child(1).text(2)
    assert eoir_row.child(1).text(3) == '00:04.000'
    assert '01:26.000' in eoir_row.child(1).toolTip(0)
    assert ('sources', eoir.source_id, 'support_state') not in rows
    assert 'm/s' in rows[('internal', 'state')].toolTip(0)
    assert rows[('internal', 'identity_aoi')].toolTip(0)
    assert ('state_reason',) not in rows
    observation = panel.summary_fields.fields['last_observation'][1]
    uncertainty = panel.summary_fields.fields['position_uncertainty'][1]
    cadence = panel.summary_fields.fields['ais_cadence'][1]
    assert rows[('predicted',)].text(1) == tr('Yes')
    assert panel.status.text() == tr('Updated')
    assert observation.text() == tr('{time} · {age} ago', time='01:29.000', age='00:01.000')
    assert uncertainty.text() == '3.61 m'
    assert cadence.text() == f'30 s · {tr("Provenance unavailable")}'

    dialog, fields = panel.technical_dialog, panel.technical_fields
    index = fields.indexFromItem(ais_row, 1)
    option = QtWidgets.QStyleOptionViewItem()
    fields.itemDelegate().initStyleOption(option, index)
    identifier_width = option.fontMetrics.horizontalAdvance(ais.source_id)
    # Offscreen and native Windows Qt can use different fonts for the same dialog.
    dialog.resize(max(780, math.ceil((identifier_width + 32) / .4)), 700)
    qtbot.waitUntil(lambda: not fields.compact and fields.horizontalScrollBar().maximum() == 0
                    and not fields.verticalScrollBar().isVisible())
    assert option.text == ais.source_id and option.textElideMode == QtCore.Qt.TextElideMode.ElideRight
    assert not option.features & QtWidgets.QStyleOptionViewItem.ViewItemFeature.WrapText
    assert fields.columnWidth(1) > identifier_width
    dialog.resize(400, 240)
    qtbot.waitUntil(lambda: fields.compact and fields.horizontalScrollBar().maximum() == 0
                    and fields.verticalScrollBar().isVisible())
    assert fields.columnWidth(1) < identifier_width
    assert fields.header().length() == fields.viewport().width()
    assert ais_row.text(1) == ais_row.toolTip(1) == ais.source_id

    window.analysis.map.set_clock_time(110.)
    window.refresh_properties()
    assert observation.text().endswith('00:01.000')
    assert uncertainty.text() == '3.61 m'
    assert panel.status.text() == tr('Updated')

    window.analysis.set_frame(1)
    window.refresh_properties()
    assert support.isExpanded()
    assert ais_row.child(0).text(1) == tr('Expired')
    assert rows[(*ais_path, 'observation')].text(3) == '01:31.000'
    assert cadence.text().endswith(tr('Expired'))
    assert rows[(*radar_path, 'observation')].text(3) == '00:02.000'
    assert panel.attribute_fields.fields['identity'][1].text().startswith('224000001')
    assert observation.text().endswith('00:02.000')
    assert uncertainty.text() == '5.00 m'

    window.analysis.set_frame(0)
    window.refresh_properties()
    assert observation.text().endswith('00:01.000')
    assert uncertainty.text() == '3.61 m'
    panel.technical_dialog.close()


def test_horizontal_major_axis_uses_east_north_cross_covariance_and_not_velocity_or_trace():
    covariance = ((9., 0., 4., 0.), (0., 9100., 0., 0.), (4., 0., 9., 0.), (0., 0., 0., 18000.))
    assert horizontal_major_axis_std(covariance) == pytest.approx(math.sqrt(13.))
    assert horizontal_major_axis_std(covariance) != pytest.approx(math.sqrt(18.))
    assert horizontal_major_axis_std(()) is None


def test_mixed_maintenance_displays_independent_boundaries_and_conditional_durations():
    track = TrackSnapshot('TR001', True, 'coasting', 45., (0., 0., 0., 0.), (), 0., 28., 2, (), 17.,
        maintenance={'expected_until': 43., 'lost_at': 80., 'drop_at': 90.}, kinematic_supports={
            'radar': {'name': 'West radar', 'kind': 'radar', 'expected_until': 43., 'lost_at': 48., 'drop_at': 53.},
            'ais': {'name': 'Harbour AIS', 'kind': 'ais', 'expected_until': 30., 'lost_at': 80., 'drop_at': 90.},
        })
    section, = maintenance_summary(track)
    rows = {key: columns for key, columns, children in section[2]}
    assert rows['expected_until'][1:3] == (
        f"{tr('After {time}', time='00:43.000')} {tr('· {seconds} s projected', seconds=37)}", 'West radar')
    assert rows['lost_at'][1:3] == (
        f"{tr('From {time}', time='01:20.000')} {tr('· {seconds} s projected', seconds=10)}", 'Harbour AIS')
    assert rows['drop_at'][1:3] == (tr('Deadline {time}', time='01:30.000'), 'Harbour AIS')
    assert rows['next_phase'][1] == tr('{phase} · {time} · {seconds} s left', phase=tr('LOST'),
                                       time='01:20.000', seconds=35)
    assert rows['next_phase'][2] == 'Harbour AIS'
    section, = maintenance_summary(replace(track, time=81.))
    next_phase = next(columns[1] for key, columns, _ in section[2] if key == 'next_phase')
    assert next_phase == tr('{phase} · {time} · {seconds} s left', phase=tr('DROP'), time='01:30.000', seconds=9)
    deletion, = maintenance_summary(track, dropped=(91., 96.))
    assert deletion[0] == 'drop_marker' and deletion[1][1] == '5 s'


def test_maintenance_seconds_are_rounded_only_in_visible_fields(qapp):
    assert verify_inspector_maintenance(qapp)['passed']


@pytest.mark.parametrize('period,mode,declared,provenance', [
    (2, 'nominal', None, 'Estimated cadence'), (5, 'fixed', 5, 'Reported cadence'),
    (10, 'nominal', None, 'Estimated cadence'), (15, 'fixed', None, 'Fixed cadence'),
    (30, 'nominal', None, 'Estimated cadence'), (180, 'nominal', None, 'Estimated cadence'),
])
def test_ais_cadence_is_the_recorded_effective_period_and_provenance(period, mode, declared, provenance):
    support = ais_support(10., period)
    fields = dict(name='Harbour AIS', kind='ais', observed_at=support.observed_at, period=support.period,
                  expected_until=support.expected_until, lost_at=support.lost_at, drop_at=support.drop_at)
    track = TrackSnapshot('TR001', True, 'confirmed', 11., (0., 0., 0., 0.), (), 10., 10., 2,
                          ('ais',), 1., kinematic_supports={'ais': fields})
    base = ReportRecord('report', 'ais', 'ais', 10., 10.1, 0., sent_at=10.1, received_at=10.2,
        incorporated_at=10.5, decision_at=10.5, status='incorporated', track_number=track.number,
        ais_mode=mode, ais_fixed_period=declared)
    future = replace(base, report_id='future', ais_mode='fixed', ais_fixed_period=99, decision_at=11.1)
    row = ais_cadence_row(track, (), [base, future])
    assert row[1][1] == f'{period} s · {tr(provenance)}'
    assert 'Harbour AIS' in row[1][0].exact
    header = sensor_support_row('ais', fields, track, ScenarioConfig().tracking, [base, future], ())
    technical = {key: columns for key, columns, children in header[2]}
    assert technical['interval'][1] == f'{period} s · {tr(provenance.replace("cadence", "interval"))}'
    assert technical['rule'][1] == tr('Prediction after 1 interval. LOST at {count} intervals (k={count}).', count=3)
    assert technical['rule'][0].exact == tr(
        'LOST gives {seconds} s for complete receipt. A compatible, admissible report can be incorporated later.',
        seconds=min(10, period))


def test_inspector_preserves_previous_ais_deadlines_in_historical_playback():
    fields = {'name': 'Harbour AIS', 'kind': 'ais', 'observed_at': 10., 'period': 30.,
              'expected_until': 40., 'lost_at': 90., 'drop_at': 100.}
    track = TrackSnapshot('TR001', True, 'confirmed', 11., (0., 0., 0., 0.), (), 10., 10., 2,
                          ('ais',), 1., kinematic_supports={'ais': fields})
    header = sensor_support_row('ais', fields, track, ScenarioConfig().tracking, (), ())
    technical = {key: columns[1] for key, columns, children in header[2]}
    assert technical['rule'] == tr('Recorded thresholds')
    assert technical['lost_at'].startswith(tr('From {time}', time='01:30.000'))
    assert technical['drop_at'] == tr('Deadline {time}', time='01:40.000')


def test_ais_cadence_does_not_infer_for_display_and_distinguishes_multiple_sources():
    track = TrackSnapshot('TR001', True, 'coasting', 15., (0., 0., 0., 0.), (), 10., 10., 2, (), 5.,
        kinematic_supports={
            'ais-a': {'kind': 'ais', 'name': 'West AIS', 'observed_at': 10., 'period': 180., 'drop_at': 550.},
            'ais-b': {'kind': 'ais', 'name': 'Harbour AIS', 'observed_at': 10., 'period': None, 'drop_at': 40.},
        })
    report = ReportRecord('report', 'ais-a', 'ais', 10., 10., 0., received_at=10., incorporated_at=10.,
        status='incorporated', track_number=track.number, ais_mode='nominal', ais_class='A')
    revised = replace(track, kinematic_supports={**track.kinematic_supports,
        'ais-a': {**track.kinematic_supports['ais-a'], 'period': 30., 'drop_at': 100.}})
    for snapshot, interval in ((track, 180), (revised, 30)):
        text = ais_cadence_row(snapshot, (), [report])[1][1]
        assert text.splitlines() == [f'Harbour AIS · {tr("Not determined")}',
                                     f'West AIS · {interval} s · {tr("Estimated cadence")}']
        assert snapshot.kinematic_supports['ais-a']['observed_at'] == 10.


def test_reported_ais_class_uses_causal_accepted_evidence_for_same_identity_and_execution(tmp_path):
    track = TrackSnapshot('TR001', True, 'confirmed', 10., (0., 0., 0., 0.), (), 8., 8., 2, ('ais-a',), 2.,
                          identity='224000001')
    report = ReportRecord('known', 'ais-a', 'ais', 1., 1., 0., sent_at=1., received_at=1.,
        incorporated_at=2., decision_at=2., status='incorporated', track_number=track.number,
        identity=track.identity, ais_mode='nominal', ais_class='B_SO', execution_id='world')
    later = replace(report, report_id='later', observed_at=8., sent_at=8., received_at=8.,
                    incorporated_at=8., decision_at=8., ais_class='B_CS')
    reports = [report, replace(later, report_id='class-absent', ais_class=None)]
    for key, update in (
            ('foreign-identity', {'identity': '224000002'}), ('foreign-execution', {'execution_id': 'other'}),
            ('wrong-track', {'track_number': 'TR002'}), ('rejected', {'status': 'rejected_late'}),
            ('pending', {'status': 'pending_fusion'}), ('after-observation', {'observed_at': 10.1}),
            ('after-reception', {'received_at': 10.1}), ('after-decision', {'decision_at': 10.1}),
            ('after-incorporation', {'incorporated_at': 10.1}), ('after-send', {'sent_at': 10.1})):
        reports.append(replace(later, report_id=key, **update))
    path = write_current_recording(tmp_path / 'class-evidence.sqlite', {}, reports=reports)
    with RecordingReader(path) as reader:
        for time, expected in ((0., None), (10., report), (11., None)):
            identity = track.identity if time != 11. else '224000009'
            estimate = replace(track, time=time, identity=identity)
            memory = latest_reported_ais_class(estimate, reports, 'world')
            stored = reader.track_ais_class_at(estimate.number, estimate.time, estimate.identity, 'world')
            assert memory == stored == expected


@pytest.mark.parametrize('kind,equipment,expected', [
    ('radar', None, None), ('ais', None, 'Unknown'), ('ais', 'A', 'A'), ('ais', 'B_SO', 'B SO'), ('ais', 'B_CS', 'B CS'),
])
def test_report_inspector_uses_compact_times_and_only_shows_received_ais_metadata(qtbot, tmp_path, kind, equipment, expected):
    from PySide6 import QtCore

    config = ScenarioConfig(vessels=[])
    sensor = next(sensor for sensor in config.sensors if sensor.kind == kind)
    report = ReportRecord('visible', sensor.source_id, kind, .750123, .8, 0., sent_at=.8, received_at=1.250123,
        incorporated_at=2.500123, decision_at=2.500123, status='incorporated', track_number='TR001',
        identity='224000020' if kind == 'ais' else None, ais_class=equipment,
        navigation_status='at_anchor' if equipment == 'A' else None)
    frames = [Snapshot(time, (), (), MetricPoint(time, None, None, None, None, None, 0, 0), time)
              for time in (1., 3.)]
    path = write_current_recording(tmp_path / 'compact-report.sqlite', config, frames, [report])
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    window.analysis.set_frame(0)
    window._inspect_from_space(2, window._select_report, report.report_id)
    panel = window.properties
    assert not panel.report_empty.isHidden() and panel.report_detail.isHidden()
    window.analysis.set_frame(1)
    window.refresh_properties()
    rows = panel.report_detail.processing_fields.fields
    for field, label, value, exact in (
            ('observed_at', 'Observation', '00:00.750', '0.750123 s'),
            ('received_at', 'Reception', '00:01.250', '1.250123 s'),
            ('incorporated_at', 'Incorporation', '00:02.500', '2.500123 s')):
        name, display = rows[field]
        assert name.text() == tr(label) and name.toolTip() != name.text()
        assert display.text() == value and display.toolTip() == exact
    panel.open_technical_details()
    technical = panel.technical_fields._paths()
    try:
        if kind == 'ais':
            assert technical[('identity',)].text(1) == '224000020'
            assert (('ais_class',) in technical) == (equipment is not None)
            if equipment:
                assert technical[('ais_class',)].text(1) == equipment
        else:
            assert ('ais_class',) not in technical and technical[('identity',)].text(1) == 'None'
        assert (('navigation_status',) in technical) == (equipment == 'A')
    finally:
        panel.technical_dialog.close()


def test_editor_applies_lost_and_drop_marker_durations_in_seconds(qtbot):
    editor = ConfigurationEditor()
    qtbot.addWidget(editor)
    fields = {path: widget for widget, path, _, _ in editor._technical_fields}
    lost = fields['tracking.ais_lost_max_seconds']
    marker = fields['tracking.drop_display_seconds']
    assert lost.value() == 10.0
    assert marker.value() == 5.0
    lost.setValue(4.5)
    marker.setValue(3.0)
    assert editor.configuration().tracking.ais_lost_max_seconds == 4.5
    assert editor.configuration().tracking.drop_display_seconds == 3.0
    assert 'tracking.radar_drop_display_sweeps' not in fields


@pytest.mark.parametrize('language,label,help_phrase', (
    ('es_ES', 'Duración máxima de LOST en AIS (s)', 'tres intervalos esperados'),
    ('en_GB', 'Maximum AIS LOST window (s)', 'three expected intervals'),
))
def test_ais_lost_is_the_only_grace_setting_and_persists_in_scenario(qtbot, tmp_path, language, label, help_phrase):
    editor = ConfigurationEditor(portable_scenarios=True)
    qtbot.addWidget(editor)
    set_language(language, persist=False)
    fields = {path: widget for widget, path, _, _ in editor._technical_fields}
    lost = fields['tracking.ais_lost_max_seconds']
    assert 'tracking.ais_receive_margin_seconds' not in fields
    assert 'ais_receive_margin_seconds' not in editor.json_editor.toPlainText()
    assert editor.form.labelForField(lost).text() == label
    assert help_phrase in lost.toolTip()
    assert lost.value() == 10.0
    lost.setValue(5.0)
    destination = tmp_path / 'lost.json'
    editor.configuration().save_scenario(destination)
    loaded = ScenarioConfig.load_scenario(destination)
    assert loaded.tracking.ais_lost_max_seconds == 5.0
    assert editor.draft_configuration().tracking.ais_lost_max_seconds == 5.0
