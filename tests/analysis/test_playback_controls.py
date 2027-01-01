"""Playback input must not compete with its own timer or invent missing ages."""
from dataclasses import asdict
from PySide6 import QtCore, QtWidgets
import pytest
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import RunResult, Snapshot, MetricPoint, TrackSnapshot
from coastal_fusion.product_window import AnalysisPane
from coastal_fusion.i18n import language, set_language, tr
from tests.recording_factory import write_result, write_current_recording


def track(number, time, identity_age=None, confirmed=True):
    return TrackSnapshot(number,confirmed,"confirmed",time,(1000.,2.,500.,1.),
        ((1.,0.,0.,0.),(0.,1.,0.,0.),(0.,0.,1.,0.),(0.,0.,0.,1.)),
        time,time-2,2,("radar",),2.,identity_aoi=identity_age)


@pytest.fixture
def pane(qtbot,tmp_path):
    result=RunResult("analysis-regression",ScenarioConfig().to_dict())
    for i in range(400):
        gospa = 123. if i % 2 else 3.
        metrics = MetricPoint(float(i), gospa, gospa**2, 0., 0., 2, 2, 0)
        result.snapshots.append(Snapshot(float(i), (track("TR001", float(i)), track("TR002", float(i), 10.)),
                                         (), metrics, float(i)))
    path=write_result(tmp_path/'recording.sqlite',result)
    widget=AnalysisPane({'distance_unit':'NM','speed_unit':'kt'})
    qtbot.addWidget(widget)
    widget.resize(1200,900)
    widget.show()
    widget.open_recording(path)
    qtbot.waitUntil(lambda: widget.recording.ready and not widget.recording.jobs.pending and widget.aoi_track.count()>1, timeout=20000)
    yield widget
    widget.close_recording()


def test_scrubbing_holds_timer_then_resumes_only_previous_play_state(pane):
    pane.toggle_play()
    pane.slider.sliderPressed.emit()
    assert not pane._playing and not pane.timer.isActive()
    pane.slider.setValue(20)
    pane.slider.sliderReleased.emit()
    assert pane._playing and pane.index==20
    pane.stop_playback()
    pane.slider.sliderPressed.emit()
    pane.slider.setValue(30)
    pane.slider.sliderReleased.emit()
    assert not pane._playing and not pane.timer.isActive()


def test_opening_other_recording_cancels_pending_scrub_resume(pane,tmp_path):
    pane.toggle_play()
    pane.slider.sliderPressed.emit()
    pane.close_recording()
    pane.slider.sliderReleased.emit()
    assert not pane._playing and not pane.timer.isActive()


def test_analysis_restart_returns_to_first_recorded_instant_paused(pane):
    pane.set_frame(25)
    pane.toggle_play()
    pane.restart_button.click()
    assert pane.index==0 and not pane._playing
    assert f"{tr('Recording interval')}: 00:00.000 – 06:39.000" in pane.label.text()
    assert "00:00.000 · 1/400" in pane.label.text()


def test_full_history_is_not_silently_cut_to_240_frames(pane):
    pane.set_frame(399)
    assert len(pane.recording.page.panels[0].data.series[0].x)==400


def test_empty_recording_keeps_previous_map_metrics_and_playback_controls(pane, tmp_path):
    pane.set_frame(399)
    previous = pane.recording
    empty = write_current_recording(tmp_path / "empty.sqlite", ScenarioConfig())
    with pytest.raises(ValueError):
        pane.open_recording(empty)
    assert pane.recording is previous and pane.index == 399
    assert pane.map.snapshot is not None and pane.metrics.rowCount()==1
    assert pane.play_button.isEnabled() and pane.previous_button.isEnabled()
    assert not pane.next_button.isEnabled()


def test_steps_are_disabled_only_at_their_own_recording_boundary(pane):
    assert not pane.previous_button.isEnabled() and pane.next_button.isEnabled()
    pane.set_frame(1)
    assert pane.previous_button.isEnabled() and pane.next_button.isEnabled()
    pane.set_frame(399)
    assert pane.previous_button.isEnabled() and not pane.next_button.isEnabled()


def test_aoi_mean_excludes_absent_attribute_not_zero(pane):
    pane.set_frame(20)
    assert pane.metrics.item(0,6).text()=='00:10.000'
    index = pane.aoi_track.findData('TR001')
    assert index >= 0
    pane.aoi_track.setCurrentIndex(index)
    assert pane.metrics.item(0,6).text()=='—'


def test_metric_columns_preserve_widths_during_scrubbing_playback_and_language_switch(pane, qtbot):
    pane.table_button.click()
    table = pane.metrics
    header = table.horizontalHeader()

    def widths():
        return tuple(header.sectionSize(column) for column in range(table.columnCount()))

    assert header.sectionResizeMode(0) == QtWidgets.QHeaderView.ResizeMode.Interactive
    assert not header.stretchLastSection()
    initial = widths()
    pane.slider.setValue(1)
    assert table.item(0, 1).text() == "123,000 m"
    assert table.item(0, 2).text() == "15129,000 m²"
    table.selectRow(0)
    qtbot.wait(30)
    assert widths() == initial

    header.resizeSection(0, table.viewport().width())
    adjusted = widths()
    assert adjusted[0] != initial[0]
    qtbot.waitUntil(lambda: table.horizontalScrollBar().maximum() > 0)
    pane.slider.setValue(2)
    assert table.item(0, 1).text() == "3,000 m"
    assert table.item(0, 0).toolTip() == "2.0 s"
    pane.rate.setCurrentIndex(pane.rate.findData(10))
    pane.toggle_play()
    qtbot.waitUntil(lambda: pane.index >= 6)
    pane.stop_playback()
    assert widths() == adjusted

    original_language = language()
    try:
        for locale, time, observation, reception, incorporation in (
            ("es_ES", "Tiempo", "Observación", "Recepción", "Incorporación"),
            ("en_GB", "Time", "Observation", "Reception", "Incorporation"),
        ):
            set_language(locale, persist=False)
            assert widths() == adjusted
            assert table.horizontalHeaderItem(0).text() == time
            pane.slider.setValue(1)
            assert table.item(0, 1).text() == ("123,000 m" if locale == "es_ES" else "123.000 m")
            assert pane.rate.itemText(0) == ("0,5×" if locale == "es_ES" else "0.5×")
            assert [pane.reports.horizontalHeaderItem(i).text() for i in (2, 3, 4)] == [observation, reception, incorporation]
            assert [pane.continuity.horizontalHeaderItem(i).text() for i in (2, 3)] == [observation, incorporation]
    finally:
        set_language(original_language, persist=False)


def test_folded_tables_keep_transport_and_reset_on_close(pane):
    assert not pane.tables.isVisible() and pane.play_button.isVisible()
    pane.slider.setValue(2)
    assert "00:02" in pane.now.text()
    pane.table_button.click()
    assert "00:02.000" in pane.label.text() and pane.play_button.isVisible()
    pane.close_recording()
    assert not pane.transport.isVisible() and not pane.tables.isVisible()
    assert pane.open_button.isVisible() and pane.welcome.isVisible()


def test_independent_temporal_windows_become_linked_on_request(pane):
    page = pane.recording.page
    gospa, aoi = page.panels
    page.set_linked(False)
    page.navigate(gospa,20,30)
    page.navigate(aoi,35,50)
    pane.set_frame(350)
    assert gospa.chart.time_range == (20,30) and aoi.chart.time_range == (35,50)
    page.set_linked(True)
    page.navigate(gospa,55,80)
    assert gospa.chart.time_range == aoi.chart.time_range == (55,80)


def test_manual_axis_ranges_persist_through_playback_and_recenter(pane, qtbot):
    page = pane.recording.page
    pane.set_frame(150)
    page.navigate(page.current,140,200)
    pane.rate.setCurrentIndex(pane.rate.findData(10))
    pane.toggle_play()
    qtbot.waitUntil(lambda: pane.index >= 152, timeout=3000)
    pane.stop_playback()
    assert all(panel.chart.time_range==(140,200) for panel in page.panels)
    pane.fit_button.click()
    assert all(panel.chart.time_range==(0.,399.) for panel in page.panels)


def test_explicit_time_units_keep_curve_data_in_seconds(pane):
    from coastal_fusion.analysis_controls import cost_unit
    pane.set_frame(399)
    assert "06:39" in pane.now.text()
    pane.set_clock("s")
    assert "399" in pane.now.text()
    assert pane.recording.page.panels[0].data.series[0].x[-1]==399.
    assert cost_unit(2)=='m²' and cost_unit(3)=='m³'
    assert cost_unit(1.5)=='m^(1.5)'
