"""Recorded runs keep independent contexts, metrics and local playback ranges."""
from dataclasses import replace
import pytest
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Snapshot, MetricPoint, TrackSnapshot, TruthPoint
from tests.recording_factory import write_current_recording
from coastal_fusion.product_window import AnalysisPane
from coastal_fusion.i18n import set_language


@pytest.fixture
def session_pane(qtbot,tmp_path):
    config=ScenarioConfig()
    path=tmp_path/'named-session.sqlite'
    markers, snapshots = [], []
    for run in range(3):
        start=run*20.
        origin_config=replace(config,origin_latitude=36.5+run)
        marker=dict(id=f'run-{run+1}',number=run+1,scenario_name=f'Scenario {run+1}',seed=42+run,
            session_start=start,session_end=start+10,session_offset=start,local_start=0.,local_end=10.,configuration=origin_config.to_dict(),speeds=[{'local_time':0.,'rate':1 if run==0 else 10}])
        markers.append(marker)
        for local in (0.,5.,10.):
            t=start+local
            track=TrackSnapshot(f'TR{run+1:03d}',True,'confirmed',t,(1000.,2.,500.,1.),
                ((1.,0.,0.,0.),)*4,t,t,3,(),0.)
            metric=MetricPoint(t,3.+run,(3.+run)**2,0.,0.,1,1,0)
            truth=TruthPoint('boat',t,(1000.,2.,500.,1.),'Small boat','224000001',execution_id=marker['id'])
            snapshots.append(Snapshot(t,(track,),(truth,),metric,t,execution_id=marker['id'],local_time=local))
    write_current_recording(path, config, snapshots, executions=markers,
                            session_id='private-session-key', name='Cartagena checks', mode='normal')
    pane=AnalysisPane({'distance_unit':'NM','speed_unit':'kt','coordinate_format':'WGS84'})
    qtbot.addWidget(pane)
    pane.resize(1300,900)
    pane.show()
    pane.open_recording(path)
    qtbot.waitUntil(lambda: pane.recording.ready and not pane.recording.jobs.pending, timeout=10000)
    yield pane
    pane.close_recording()


def test_normal_recording_world_boundaries_keep_metric_breaks_and_named_header(session_pane):
    pane=session_pane
    pane.set_frame(8)
    curves = pane.recording.page.panels[0].data.series
    assert len({line.scope.execution for line in curves}) == 3
    assert all(len(line.x)==3 and max(line.x)-min(line.x)==10 for line in curves)
    assert 'Cartagena checks' in pane.label.text()
    assert 'private-session-key' not in pane.label.text()
    assert not hasattr(pane, 'execution_boundaries')
    assert '00:00.000 – 00:50.000' in pane.label.text()


def test_one_recording_has_one_global_axis_and_preserves_canonical_ids(session_pane):
    pane = session_pane
    assert not hasattr(pane, 'execution_selector')
    assert pane.slider.minimum() == 0 and pane.slider.maximum() == 8
    pane.set_frame(4)
    assert pane.index == 4 and pane.frame(4).tracks[0].number == 'TR002'
    chart = pane.recording.page.panels[0]
    points = sorted(point for curve in chart.data.series for point in zip(curve.x,curve.y))
    assert [time for time,_ in points] == [0., 5., 10., 20., 25., 30., 40., 45., 50.]
    assert points[-1][1] == 5.
    assert chart.chart._cursor == 25.
    assert pane.config.origin_latitude == 37.5
    pane.restart_playback()
    assert pane.index == 0 and not pane._playing
    assert pane.config.origin_latitude == 36.5


def test_tables_and_translation_do_not_change_recorded_results(session_pane,qtbot):
    pane=session_pane
    pane.set_frame(4)
    expected=pane.frame(4)
    pane.table_button.click()
    pane.tabs.setCurrentIndex(2)
    set_language('en_GB',persist=False)
    assert pane.tabs.currentIndex()==2 and pane.table_button.text()=="Tables"
    pane.table_button.click()
    assert pane.frame(4)==expected
    assert pane.metrics.horizontalHeaderItem(2).toolTip()


def test_reference_off_stays_off_even_when_truth_layer_is_enabled(session_pane):
    pane=session_pane
    pane.map.preferences['layers']['truth']=True
    pane.truth_check.setChecked(True)
    pane.set_frame(4)
    assert any(item.isVisible() for item in pane.map.items_by_layer.get('truth',[]))
    pane.truth_check.setChecked(False)
    pane._reference_changed(False)
    pane.set_frame(4)
    assert not any(item.isVisible() for item in pane.map.items_by_layer.get('truth',[]))


def test_recording_opens_on_charts_with_inspection_panels_embedded(session_pane,qtbot):
    pane=session_pane
    assert pane.stack.currentWidget() is pane.recording.page
    assert not pane.tables.isVisible()
    pane.table_button.click()
    qtbot.waitUntil(pane.tables.isVisible)
    assert pane.tabs.isVisible() and pane.recording.page.isVisible()
    assert pane.tabs.count()==4 and pane.recording.page.height()>100
    pane.table_button.click()
    assert pane.stack.currentWidget() is pane.recording.page
