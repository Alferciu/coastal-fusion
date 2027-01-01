"""Inline recording controls, with deterministic stored samples and no simulation."""
from dataclasses import replace

import pytest
from PySide6 import QtWidgets as W

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord
from coastal_fusion.figure_service import FigureService
from coastal_fusion.rc_study import StudyPage
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_jobs import StudyJobs
from tests.analysis.test_study_data import _RUN, _row
from tests.analysis.test_study_interactions import _idle, _select
from tests.recording_factory import write_current_recording


@pytest.fixture
def recording(qtbot, tmp_path, request):
    kind = getattr(request, "param", "complete")
    frames = []
    end = 13. if kind == "gap" else 11.
    for stamp, origin in ((10., 9.), (end, 10.25)):
        ages = (1., 9.) if kind == "multiple" else (1.,)
        snapshot = _row(stamp, ages=ages, gospa=100.).snapshot
        track = replace(snapshot.tracks[0], last_kinematic_at=origin, position_aoi=stamp-origin)
        frames.append(replace(snapshot, tracks=(track, *snapshot.tracks[1:])))
    reports = [ReportRecord(f"R{i}", "radar", "radar", origin, None, None, incorporated_at=stamp,
                            status="incorporated", association="confirmed_update", track_number="TR001",
                            execution_id=_RUN.execution)
               for i, (stamp, origin) in enumerate(((9.5, 9.), (10.5, 10.25)))]
    path = write_current_recording(tmp_path / "source.sqlite", ScenarioConfig(fusion_period=1.), frames,
                                   reports if kind != "empty" else [])
    owner = W.QWidget()
    qtbot.addWidget(owner)
    jobs = StudyJobs(owner)
    page = StudyPage(jobs, FigureService(jobs.session), "es")
    qtbot.addWidget(page)
    page.resize(1360, 800)
    page.show()
    try:
        with RecordingSource(path) as source:
            page.open_recording(source)
        _idle(qtbot, page)
        yield page
    finally:
        page.close()
        jobs.shutdown()
        qtbot.waitUntil(lambda: not jobs.session.sources)


def _individual(qtbot, page):
    page.add_metric("aoi", True)
    _idle(qtbot, page)
    ed = page.editor
    assert ed.evolution.isVisible() and not ed.evolution.isChecked() and not ed.evolution.isEnabled()
    ed.individual.click()
    ed.mean.click()
    return ed


def test_reconstruction_keeps_publications_and_simulation_clock(recording, qtbot):
    ed = _individual(qtbot, recording)
    ed.evolution.click()
    assert ed.query().evolution and ed.query().tracks
    recording.retranslate("en")
    _idle(qtbot, recording)
    ed = recording.editor
    assert ed.evolution.isChecked() and "incorporations" in ed.evolution.toolTip()
    assert ed.evolution.text() == "Reconstruct between publications"
    _select(ed.population, "object")
    assert ed.evolution.isHidden() and not ed.query().evolution
    _select(ed.population, "track")
    ed.states.set_selected(["confirmed"])
    assert not ed.evolution.isEnabled() and not ed.query().evolution
    ed.states.set_selected(["confirmed", "coasting", "lost"])
    ed.start.setText("10")
    ed.end.setText("11")
    with qtbot.waitSignal(recording.appendRequested, timeout=10000) as signal:
        recording.apply_btn.click()
    tile, = signal.args[0]
    assert tile.clock == "simulation" and tile.panel.query.evolution
    published, history = recording.current.data.series
    assert published.x == (10., 11.) and published.y == (1., .75) and not published.connect
    assert history.entity == published.entity
    assert history.x == (10., 10.5, 10.5, 11.) and history.y == (1., 1.5, .25, .75)


@pytest.mark.parametrize("recording", ["gap", "empty", "multiple"], indirect=True)
def test_reconstruction_scope_and_missing_data(recording, qtbot, request):
    ed = _individual(qtbot, recording)
    kind = request.node.callspec.params["recording"]
    if kind == "empty":
        assert not ed.evolution.isEnabled() and "informes" in ed.evolution_note.text()
        return
    ed.evolution.click()
    if kind == "multiple":
        assert "media" in ed.evolution_note.text() and ed.query().tracks is None
        return
    recording.apply_btn.click()
    _idle(qtbot, recording)
    assert "ausentes" in recording.current.data.note
    assert recording.current.data.note in ed.evolution_note.text()
    assert len(recording.current.data.series) == 1
    assert recording.current.data.series[0].y == (1., None, 2.75)


@pytest.mark.parametrize("cost", ["localisation", "missed", "false"])
def test_single_cost_and_linked_time_window(recording, qtbot, cost):
    recording.add_metric("components", True)
    ed = recording.editor
    assert ed.parts.isVisible() and ed.query().metric == "components"
    _select(ed.metric_box, cost)
    assert ed.parts.isHidden() and ed.query().metric == cost
    ed.start.setText("10")
    ed.end.setText("10,5")
    with qtbot.waitSignal(recording.appendRequested, timeout=10000) as signal:
        recording.apply_btn.click()
    tile, = signal.args[0]
    assert tile.panel.query.metric == cost and tile.window == (10., 10.5)
    assert all(p.chart.time_range == tile.window for p in recording.panels)
    curve, = recording.current.data.series
    assert curve.unit == "m²" and curve.y == ((0.,) if cost == "localisation" else (5000.,))
    recording.duplicate(recording.current)
    assert recording.editor.family.currentData() == "components" and recording.editor.query().metric == cost
    _select(recording.editor.metric_box, "components")
    assert recording.editor.parts.isVisible() and len(recording.editor.parts.selected()) == 3
