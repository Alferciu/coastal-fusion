"""Track life spans, exact marker placement and display-only precision."""
from dataclasses import replace
import json
from types import SimpleNamespace

from PySide6.QtCore import QRectF
import pytest

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.figure_labels import event_choices
from coastal_fusion.figure_models import Tile
from coastal_fusion.rc_study_editor import DEFAULT_LIFE, LIFE
from coastal_fusion.rc_study_view import EmbeddedChart
from coastal_fusion.study_data import localize
from coastal_fusion.study_events import timeline
from coastal_fusion.study_models import PanelSpec, StudySpec
from coastal_fusion.study_timeline import Timeline
from tests.analysis.test_figure_plot import svg
from tests.analysis.test_study_events import sources


@pytest.fixture
def history(sources, monkeypatch):
    a, b = sources
    db = a.reader.connection
    db.execute("UPDATE events SET time=12")
    for number in ("TR001", "TR002"):
        report = dict(report_id=number+"-a", track_number=number, source_id="radar",
                      association="new_candidate", status="incorporated",
                      incorporated_at=1.1503290000000002)
        db.execute("INSERT INTO reports(data) VALUES(?)", (json.dumps(report),))

    def frames():
        for i in range(2, 12):
            yield dict(time=i, tracks=[dict(number=n, confirmed=i >= 3,
                                             status="updated" if i >= 3 else "candidate")
                                       for n in ("TR001", "TR002")])

    a.reader.iter_publications = b.reader.iter_publications = frames
    monkeypatch.setattr("coastal_fusion.study_events.recorded_incorporations",
                        lambda reader: [SimpleNamespace(number=n, confirmed=True, time=2.744911)
                                        for n in ("TR001", "TR002")])
    return sources


def test_track_rows_are_separate_per_policy_and_spans_end_at_evidence(history):
    q = StudySpec("events", event_kinds=DEFAULT_LIFE)
    assert set(LIFE) - set(DEFAULT_LIFE) == {"transition"}
    data = timeline(history, q, "es", WorkControl())
    view = Timeline(data.events, life=data.life, lifetimes=data.lifetimes)
    assert tuple(view.lanes) == ("TR001 · a", "TR002 · a", "TR001 · b", "TR002 · b")
    assert view.groups == {"TR001 · b"}
    for lane, events in view.lanes.items():
        assert tuple(e.kind for e in events) == DEFAULT_LIFE
        assert [e.time for e in events] == [1.1503290000000002, 2.744911, 3., 12.]
        assert view.spans[lane] == (events[0].time, events[-1].time)
        assert all(not view._labels(e, True) for e in events)
    cropped = timeline(history, replace(q, end=10.6), "es", WorkControl())
    assert {end for _, _, _, end in cropped.lifetimes} == {10.}
    assert localize(localize(data, "en"), "es") == data
    assert any("TR002" in c.label and "2,744911" in c.label
               for c in event_choices(data.events, "es", data.life))


def test_exact_ties_same_clock_different_members_and_display_precision(qtbot, history):
    data = timeline(history[:1], StudySpec("events", event_kinds=LIFE), "es", WorkControl())
    chart = EmbeddedChart("es")
    qtbot.addWidget(chart)
    chart.resize(900, 380)
    chart.set_data(data)
    chart.set_range(0, 1000)
    chart.show()
    chart.grab()
    view = chart._timeline
    points = {e: p for p, e in view.hits}
    assert tuple(view.lanes) == ("TR001", "TR002")
    first, second = view.lanes.values()
    assert len(points) == 10
    assert max(points[e].y() for e in first) < min(points[e].y() for e in second)
    assert len({points[e].y() for e in first}) == len(first)
    for event, point in points.items():
        assert point.x() == chart._x(event.time, chart.plot_rect())
        assert view.nearest(point) is event
    assert points[first[2]].x() == points[first[3]].x()
    moves = []
    chart.cursorMoved.connect(moves.append)
    for lane, number in ((first, "TR001"), (second, "TR002")):
        chart._inspect(points[lane[0]])
        assert chart._cursor == 1.1503290000000002
        assert chart.readout().startswith("1,150329 s") and number in chart.readout()
    assert len(moves) == 2
    chart._inspect(points[first[3]])
    assert "Candidata → Actualizada" in chart.readout()
    assert chart.readout().startswith("3 s")
    regular = timeline(history[:1], StudySpec("events", event_kinds=("creation", "incorporation")),
                       "es", WorkControl())
    labels = Timeline(regular.events)._labels(regular.events[0], True)
    assert labels[-1] == "1,15 s"


def test_figure_has_one_row_per_track_and_no_automatic_event_labels(qapp, history):
    q = StudySpec("events", event_kinds=DEFAULT_LIFE)
    data = timeline(history[:1], q, "en", WorkControl())
    tile = Tile(PanelSpec(q), (0., 14.), clock="event")
    _, text, _ = svg([(tile, data, QRectF(0, 0, 4800, 2600))])
    assert text.count("TR001") == text.count("TR002") == 1
    assert text.count("Confirmation") == 1
    assert all("Confirmation ·" not in label for label in text)
