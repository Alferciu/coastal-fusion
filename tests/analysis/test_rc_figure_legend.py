"""Legend edits only affect publication artwork and the editable recipe."""
from dataclasses import replace
import json

from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QLineEdit
import pytest

from coastal_fusion.analysis_contracts import Entity, Scope, WorkControl
from coastal_fusion.figure_io_recipe import SCHEMA, VERSION, _read, plain
from coastal_fusion.figure_models import Figure, Publication, Tile
from coastal_fusion.figure_plot import Plot, aoi_pairs
from coastal_fusion.figure_plot_marks import Ink
from coastal_fusion.rc_figure_legend import LegendDialog
from coastal_fusion.study_models import PanelData, PanelSpec, Series, StudySpec
from tests.analysis.test_figure_plot import svg


RECT = QRectF(0, 0, 5400, 3000)


@pytest.fixture
def chart(qapp):
    scope = Scope("recording", condition="base", variant="available")
    track = Entity(scope, "track", "TR002")
    attrs = ("radar_position", "eoir_classification")
    query = StudySpec("aoi", frozenset({scope}), attributes=attrs, tracks=frozenset({track}),
                      mode="individual", evolution=True)
    points = tuple(Series(a, "TR002 · "+a, "s", (0., 1.), (1., 2.),
                          connect=False, attribute=a, scope=scope, entity=track) for a in attrs)
    lines = tuple(replace(s, key="history|"+s.key, label=s.label+" · Reconstructed",
                          connect=True, x=(0., .5, .5, 1.), y=(1., 1.5, .5, 1.)) for s in points)
    return Tile(PanelSpec(query), (0., 1.)), PanelData(points+lines)


def _plot(tile, data):
    return Plot(tile, data, RECT, Ink(Publication(), "es"), WorkControl())


def _recipe(tmp_path, tile, *, omit_legend_edits=False):
    content = plain(Figure((tile,)))
    if omit_legend_edits:
        for key in ("legend_aliases", "legend_hidden"):
            del content["tiles"][0][key]
    path = tmp_path / "figure.json"
    path.write_text(json.dumps(dict(schema=SCHEMA, version=VERSION, panels=[{}],
                                    sources=[{}], figure=content)), encoding="utf-8")
    return _read(path)[1].tiles[0]


def test_paired_swatches_use_real_pens_and_preserve_curves(chart, tmp_path):
    tile, data = chart
    before = _plot(_recipe(tmp_path, tile, omit_legend_edits=True), data)
    assert len(before.legend.entries) == 4
    paired = _recipe(tmp_path, replace(tile, legend_mode="paired"))
    plot = _plot(paired, data)
    assert [name for name, *_ in plot.legend.entries] == ["Posición radar", "Clasificación EO/IR"]
    assert [s for _, s in plot.traces] == [s for _, s in before.traces]
    for i, (_, style, kind) in enumerate(plot.legend.entries):
        assert kind == "paired"
        assert style.point == plot.traces[i][1] and style.point.marker != "none"
        assert style.curve == plot.traces[i+2][1] and style.curve.line != "none"
        assert style.point.color == style.curve.color
    _, text, _ = svg([(paired, data, RECT)])
    assert "Radar position" in text and "EO/IR classification" in text
    assert not any("TR002" in t or "Reconstructed" in t for t in text if t)


def test_never_pair_a_mean_a_different_run_or_ambiguous_curves(chart):
    tile, data = chart
    pub, _, line, _ = data.series
    other = replace(pub.scope, variant="cycle-2", condition="degraded")
    entity = replace(pub.entity, scope=other)
    foreign = replace(line, key="history|new", scope=other, entity=entity)
    assert not aoi_pairs(tile, [pub, replace(line, entity=None)], "es")
    assert not aoi_pairs(tile, [pub, foreign], "es")
    assert not aoi_pairs(tile, [pub, line, replace(pub, key="dup")], "es")
    multi = [pub, line, foreign, replace(pub, key="new", scope=other, entity=entity)]
    labels = {name for _, name in aoi_pairs(tile, multi, "es").values()}
    assert len(labels) == 2 and all("TR002" in n for n in labels)
    assert any("degraded" in n for n in labels)
    second = replace(pub.entity, identifier="TR003")
    others = [replace(s, entity=second, key=s.key+"-3") for s in (pub, line)]
    labels = {name for _, name in aoi_pairs(tile, [pub, line, *others], "es").values()}
    assert labels == {"TR002 · Posición radar", "TR003 · Posición radar"}


def test_qt_legend_modes_filter_edit_hide_reset_and_persist(chart, qtbot, tmp_path):
    tile, data = chart
    dlg = LegendDialog(None, tile, data, "es")
    qtbot.addWidget(dlg)
    dlg.show()
    view = dlg.table
    dlg.mode.setCurrentIndex(dlg.mode.findData("paired"))
    assert view.model().rowCount() == 2
    dlg.search.setText("radar")
    assert view.model().rowCount() == 1
    view.edit(view.model().index(0, 1))
    editor = view.findChild(QLineEdit)
    qtbot.keyClicks(editor, "Radar")
    qtbot.keyClick(editor, Qt.Key_Return)
    qtbot.waitUntil(lambda: view.model().index(0, 1).data() == "Radar", timeout=1500)
    dlg.search.clear()
    view.setCurrentIndex(view.model().index(1, 3))
    qtbot.keyClick(view, Qt.Key_Space)
    paired = dlg.result_tile()
    assert paired == _recipe(tmp_path, paired)
    plot = _plot(paired, data)
    assert [name for name, *_ in plot.legend.entries] == ["Radar"]
    assert len(plot.traces) == 4 and not paired.panel.hidden
    dlg.reset.click()
    assert dlg.result_tile() == tile
    dlg.mode.setCurrentIndex(dlg.mode.findData("custom"))
    for row in (0, 1):
        assert view.model().setData(view.model().index(row, 2), "Context", Qt.EditRole)
    custom = dlg.result_tile()
    assert custom == _recipe(tmp_path, custom)
    assert custom == _recipe(tmp_path, custom, omit_legend_edits=True)
    _, text, _ = svg([(custom, data, RECT)])
    assert text.count("Context") == 1
    dlg.reset.click()
    assert dlg.result_tile() == tile
