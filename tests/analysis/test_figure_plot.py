"""Publication plots use the same physical primitives for proofs and final pages."""
from concurrent.futures import CancelledError
from dataclasses import replace
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from PySide6.QtCore import QBuffer, QIODevice, QRectF, QSize
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgGenerator

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.figure_models import Annotation, Figure, Prepared, Publication, Tile
from coastal_fusion.figure_plot import Plot, paint_plots, time_ticks
from coastal_fusion.figure_plot_marks import Ink, segments
from coastal_fusion.figure_render import preview
from coastal_fusion.study_models import CurveStyle, Event, PanelData, PanelSpec, PlotStyle, Series, StudySpec


def svg(plots, style=Publication(), language="en", control=None):
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    svg = QSvgGenerator()
    svg.setOutputDevice(output)
    svg.setResolution(720)
    svg.setSize(QSize(6000, 6000))
    p = QPainter(svg)
    try:
        boxes = paint_plots(p, plots, style, language, control or WorkControl())
    finally:
        p.end()
    tree = ET.fromstring(bytes(output.data()))
    assert not tree.findall(".//{*}image")
    return boxes, [node.text for node in tree.findall(".//{*}text")], tree


@pytest.fixture
def age(qapp):
    return Series("track-age", "TR107", "s", (900., 901., 902., 903., 904.), (0., .2, None, .4, 1.))


@pytest.mark.parametrize("fmt,label", [
    ("ms", "61:00"), ("hms", "01:01:00"), ("s", "3,660"), ("milliseconds", "3.66e+06"),
])
def test_time_formats_are_pure_labels(fmt, label):
    tile = Tile(PanelSpec(StudySpec()), (3660., 3665.), time_format=fmt)
    values = dict(time_ticks(tile, 5, False))
    assert 3660. in values
    if fmt == "milliseconds":
        assert float(values[3660.]) == 3660000.
    else:
        assert values[3660.] == label
    relative = dict(time_ticks(replace(tile, relative=True), 5, False))
    assert relative[3660.] in {"0", "00:00", "00:00:00"}
    assert tile.window == (3660., 3665.)


def test_zoom_to_microseconds_and_relative_minutes():
    tile = Tile(PanelSpec(StudySpec()), (256.966994, 256.966998), time_format="ms")
    readings = dict(time_ticks(tile, 5, True))
    assert "04:16,966994" in readings.values()
    assert len(set(readings.values())) == len(readings)
    tile = replace(tile, window=(240., 360.), relative=True, time_format="min")
    assert float(dict(time_ticks(tile, 4, False))[300.]) == 1.


def test_shared_layout_exact_units_and_native_vector_text(age):
    data = PanelData((age,), unit="s")
    p = PanelSpec(StudySpec(metric="aoi"), style=PlotStyle(age_unit="s"))
    tile = Tile(p, (900., 915.), x_group="A")
    panels = [(tile, data, QRectF(0, y, 5000, 1600)) for y in (0, 1700)]
    boxes, text, tree = svg(panels, Publication(shared_legend=True))
    assert boxes[0].left() == boxes[1].left() and boxes[0].right() == boxes[1].right()
    assert text.count("Time (mm:ss)") == 1 and text.count("15:00") == 1
    assert text.count("s") == 2 and text.count(age.label) == 1
    assert tree.findall(".//{*}polyline")
    other = replace(tile, panel=replace(p, style=replace(p.style, age_unit="ms")), clock="observation")
    boxes, text, _ = svg([panels[0], (other, data, panels[1][2])])
    assert boxes[0].left() == boxes[1].left()
    assert text.count("Time (mm:ss)") == 2  # Different clocks still require distinct axes.
    assert tile.clock == "publication" and other.clock == "observation"
    assert "ms" in text and "s" in text
    assert age.y == (0., .2, None, .4, 1.)


def test_auto_and_explicit_units_support_counts_and_proportions(age):
    p = PanelSpec(StudySpec(metric="coverage"), style=PlotStyle(y_range=(0., 1.)))
    tile = Tile(p, (900., 904.))
    data = PanelData((replace(age, unit="fraction"),), unit="fraction")
    rect = QRectF(0, 0, 4000, 1800)
    _, pct, _ = svg([(tile, data, rect)])
    _, plain, _ = svg([(replace(tile, percentage=False), data, rect)])
    assert "%" in pct and "100" in pct and "proportion" in plain and "1" in plain
    counts = replace(age, unit="count", y=(1., 1., 1., None, 3.), kind="count", connect=False)
    _, text, _ = svg([(replace(tile, panel=PanelSpec(StudySpec("contributors"))),
                       PanelData((counts,), unit="count"), QRectF(0, 0, 4000, 900))])
    assert "1" in text and "3" in text


def test_dynamic_context_and_priority_keep_scientific_population(age):
    rows = tuple(replace(age, key=f"k{i}", label=f"TR{i}") for i in range(500))
    data = PanelData(rows+(replace(age, key="avg", kind="mean", label="Mean"),))
    tile = Tile(PanelSpec(StudySpec("aoi"), hidden=frozenset({"k1"}), highlighted=frozenset({"k499"})),
                (900., 904.))
    rect = QRectF(0, 0, 4300, 1800)
    plot = Plot(tile, data, rect, Ink(Publication(), "en"), WorkControl())
    assert len(plot.traces) == 500
    _, text, _ = svg([(tile, data, rect)])
    assert "TR499" in text and "Mean" in text and "TR1" not in text
    assert "Other series" in text and not any(label.startswith("+") for label in text)
    tile = replace(tile, panel=replace(tile.panel, context_only=True))
    _, reduced, _ = svg([(tile, data, rect)])
    assert "Mean" in reduced and [label for label in reduced if label.startswith("TR")] == ["TR499"]
    assert len(data.series) == 501


def test_vector_clipping_preserves_jumps_without_spurious_horizontal_connections():
    x = np.array([0., 1., 1., 2., 3., 4.])
    y = np.array([.5, .5, 2., 2., .5, .5])
    clipped = list(segments(x, y, QRectF(.5, 0, 3., 1.)))
    assert len(clipped) == 2
    assert clipped[0][0].tolist() == [.5, 1., 1.]
    assert clipped[0][1].tolist() == [.5, .5, 1.]
    assert clipped[1][0].tolist() == pytest.approx([2.+2./3, 3., 3.5])
    assert clipped[1][1].tolist() == pytest.approx([1., .5, .5])


def test_absences_break_curves_and_isolated_zeros_remain_visible(age):
    p = PanelSpec(StudySpec("aoi"), PlotStyle(grid=False, y_range=(-1., 2.)),
                  overrides=((age.key, CurveStyle(color="#ff0000", marker="none")),))
    tile = Tile(p, (900., 904.), legend="none")
    data = PanelData((replace(age, y=(1., 1., None, 0., None)),), unit="s")
    prepared = Prepared(Figure((tile,), width=110, height=60), (data,))
    pic, (rect,) = preview(prepared, WorkControl(), dpi=216)
    def at(t, value):
        x = rect.left() + (t-900)/4 * rect.width()
        y = rect.bottom() - (value+1)/3 * rect.height()
        return pic.pixelColor(round(x*.3), round(y*.3)).name()
    assert at(900.5, 1) == "#ff0000"
    assert at(902, .5) == "#ffffff"
    assert at(903, 0) == "#ff0000"


def test_arrow_without_text_and_shared_run_encodings(age):
    p = PanelSpec(StudySpec("gospa"))
    tile = Tile(p, (900., 904.), annotations=(Annotation("arrow", x=901., y=.5),))
    data = PanelData(tuple(replace(age, key=key, label=key, unit="m", group=key, style_key=key+"|gospa")
                           for key in ("run A", "run B")))
    box = QRectF(0, 0, 4200, 1900)
    _, text, tree = svg([(tile, data, box)])
    assert tree.findall(".//{*}polygon")
    other = replace(tile, panel=PanelSpec(StudySpec("aoi", mode="aggregate")))
    means = PanelData(tuple(replace(s, unit="s", style_key="group:"+s.group+"|position", kind="mean")
                            for s in data.series))
    ink = Ink(Publication(), "es")
    g = Plot(tile, data, box, ink, WorkControl())
    a = Plot(other, means, box, ink, WorkControl())
    assert [s for _, s in g.traces] == [s for _, s in a.traces]
    assert all(s.source.kind == "mean" for s, _ in a.traces)


def test_events_keep_exact_clock_and_callouts_never_impute(age):
    event = Event(901.123456, "Cycle 1", "Reception", "reception")
    timeline = Tile(PanelSpec(StudySpec("events")), (900., 904.), clock="event", x_group="g")
    notes = (Annotation("event", event.time, event=event), Annotation("span", 901., end=903.),
             Annotation("sample", 901., .2, text="Reading", series=age.key),
             Annotation("arrow", 903., .4, text="Detail"),
             Annotation("horizontal", y=.7, text="Bound"))
    tile = Tile(PanelSpec(StudySpec("aoi")), (900., 904.), x_group="g", annotations=notes)
    data = PanelData((age,), unit="s")
    panels = [(timeline, PanelData(events=(event,)), QRectF(0, 0, 4400, 1800)),
              (tile, data, QRectF(0, 1900, 4400, 2100))]
    boxes, text, _ = svg(panels)
    assert "Reception · 901.123 s" in text
    assert tile.annotations[0].x == event.time == 901.123456
    assert "Detail" in text and "Reading" in text and "Bound" in text
    assert boxes[0].left() == boxes[1].left() and boxes[0].right() == boxes[1].right()
    missing = replace(notes[2], x=902.)
    with pytest.raises(ValueError, match="exact"):
        svg([(replace(tile, annotations=(missing,)), data, panels[1][2])])
    locked = Annotation("text", 902., .3, text="Too far", dx=900., locked=True)
    with pytest.raises(ValueError, match="Unlock"):
        svg([(replace(tile, annotations=(locked,)), data, panels[1][2])])


def test_native_hatches_and_cancelled_layout(age):
    limits = dict(low=(0., .1, None, .3, .9), high=(.1, .3, None, .5, 1.1))
    band = replace(age, kind="band", label="P10-P90", **limits)
    ci = replace(age, kind="ci", label="CI", **limits)
    tile = Tile(PanelSpec(StudySpec("aoi")), (900., 904.), legend="bottom")
    args = [(tile, PanelData((band, ci)), QRectF(0, 0, 4200, 2000))]
    _, text, tree = svg(args)
    assert {"P10-P90", "CI"} <= set(text)
    assert tree.findall(".//{*}path")
    ctl = WorkControl()
    ctl.cancel()
    with pytest.raises(CancelledError):
        svg(args, control=ctl)
