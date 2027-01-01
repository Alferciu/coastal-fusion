"""Scale groups constrain actual printed units, including a one-off legend or a wider label."""
from dataclasses import replace

import pytest

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.campaign_plot import Categories
from coastal_fusion.figure_io import export_figure, open_recipe, validate_regeneration
from coastal_fusion.figure_models import Figure, Prepared, Publication, Tile, validate
from coastal_fusion.figure_plot import Plot
from coastal_fusion.figure_render import preview
from coastal_fusion.figure_scales import group_scales
from coastal_fusion.figure_service import materialize
from coastal_fusion.study_models import PanelData, PanelSpec, PlotStyle, Series, StudySpec
from tests.analysis.test_campaign_panels import batch, fonts, panel


@pytest.mark.parametrize("weighted", [False, True])
def test_one_legend_does_not_change_physical_scale(qapp, batch, tmp_path, monkeypatch, weighted):
    control = WorkControl()
    seen = []
    draw = Categories.draw

    def audit(p, *args):
        seen.append((p.limits, p.ticks, p.pos(0.)-p.pos(1.), bool(p.legend.rows)))
        draw(p, *args)
    monkeypatch.setattr(Categories, "draw", audit)
    t = replace(panel(batch, "stack"), y_group="components")
    fig = Figure((t,)*3, height=185., width=180., rows=(1.,1.4,1.3) if weighted else (),
                 style=Publication(shared_legend=True))
    prepared = materialize(fig, (batch,), control)
    _, boxes = preview(prepared, control)
    assert len({round(b.height(), 6) for b in boxes}) == 1
    assert [s[-1] for s in seen] == [True,False,False]
    for bounds, ticks, scale, _ in seen:
        assert bounds == seen[0][0] and ticks == seen[0][1] and len(ticks) >= 2
        assert scale == pytest.approx(seen[0][2], abs=1e-10)
    export_figure(prepared, (batch,), tmp_path, "same", control)
    recipe = tmp_path/"same.json"
    with open_recipe(recipe, control) as (decoded, sources):
        assert decoded == fig
        again = materialize(decoded, sources, control)
        validate_regeneration(again, recipe)
        assert preview(again, control)[1] == boxes


def test_horizontal_comparisons_share_physical_width(qapp, batch, monkeypatch):
    t = replace(panel(batch, "dot", horizontal=True, uncertainty="ci"), y_group="contrast")
    fig = Figure((t,t), width=314., height=160., columns=2, widths=(1.25, 1.))
    control = WorkControl()
    _, boxes = preview(materialize(fig, (batch,), control), control)
    assert boxes[0].width() == pytest.approx(boxes[1].width())


def _chart(metric="gospa", unit="m", height=5., **style):
    spec = PanelSpec(StudySpec(metric), style=PlotStyle(**style))
    tile = Tile(spec, (0., 20.), legend="none")
    trace = Series("a", "Trace", unit, (0.,10.,20.), (0.,height/2,height))
    return tile, PanelData((trace,), unit=unit)


@pytest.mark.parametrize("metric,unit", [("coverage","fraction"),("aoi","s")])
def test_automatic_link_respects_units_and_quantities(metric, unit):
    t,d = _chart(metric,unit)
    other,_ = _chart("availability" if unit=="fraction" else "other",unit)
    converted = replace(t, percentage=False) if unit=="fraction" else _chart("aoi","s",age_unit="h")[0]
    fig = Figure((t,other,t,converted,other))
    data = (d,)*5
    new = group_scales(fig,data)
    assert [s.y_group for s in new.tiles] == ["Y1","Y2","Y1","","Y2"]
    linked = group_scales(fig,data,1)
    assert [s.y_group for s in linked.tiles] == ["","Y1","","","Y1"]
    assert all(not s.y_group for s in fig.tiles)


def test_same_units_alone_do_not_make_a_valid_link(qapp):
    t,d = _chart("coverage","fraction",.75)
    other,_ = _chart("availability","fraction",.55)
    fig = Figure(tuple(replace(s,y_group="same") for s in (t,other)), language="en")
    with pytest.raises(ValueError,match="Incompatible scales"):
        preview(Prepared(fig,(d,d)),WorkControl())


def test_linked_columns_match_even_with_different_clock_labels(qapp, monkeypatch):
    t,d = _chart()
    a = replace(t,x_group="T",y_group="Y")
    b = replace(a,time_format="milliseconds")
    fig = Figure((a,b),columns=2,width=290.,widths=(1.,1.9))
    ticks = []
    draw = Plot.draw
    def audit(p,*args):
        ticks.append([x-p.inner.left() for x,_ in p.x_ticks])
        draw(p,*args)
    monkeypatch.setattr(Plot,"draw",audit)
    _, boxes = preview(Prepared(fig,(d,d)),WorkControl())
    assert boxes[0].width() == pytest.approx(boxes[1].width())
    assert len(ticks[0]) >= 2 and ticks[0] == pytest.approx(ticks[1])


def test_manual_bounds_must_not_silently_hide_values(qapp,batch):
    t,d = _chart(y_range=(0.,2.))
    image,_ = preview(Prepared(Figure((t,),language="en"),(d,)),WorkControl())
    assert "outside the Y range" in image.text("preflight")
    stack = panel(batch,"stack")
    stack = replace(stack,panel=replace(stack.panel,style=PlotStyle(y_range=(2.,10.))))
    control = WorkControl()
    prepared = materialize(Figure((stack,),language="en"),(batch,),control)
    with pytest.raises(ValueError,match="includes zero"):
        preview(prepared,control)


@pytest.mark.parametrize("kind", ["band", "ci", "interval"])
def test_linked_scales_ignore_undrawn_values(qapp, monkeypatch, kind):
    t, _ = _chart()
    x = (0., 10., 20.)
    if kind == "interval":
        visible = Series("a", "Current", "m", x, (1., 1.5, 2.))
        outside = Series("b", "Outside", "m", (-10., -1.), (100., 100.), interval=True)
        values = (visible, outside)
    else:
        # The mean is available for inspection but is not a curve in this panel.
        # An incomplete pair cannot expand the range either.
        values = (Series("a", "Bounds", "m", x, (100., 100., 100.), kind,
                         (1., None, 1.), (2., 200., 2.)),)
    data = PanelData(values, unit="m")
    linked = replace(t, y_group="Y")
    seen = []
    draw = Plot.draw

    def audit(p, *args):
        seen.append(p.limits)
        draw(p, *args)
    monkeypatch.setattr(Plot, "draw", audit)
    proof, _ = preview(Prepared(Figure((t, linked, linked), height=215.), (data,)*3), WorkControl())
    assert seen == [(.91, 2.09)]*3
    assert not proof.text("preflight")


def test_incompatible_horizontal_dimensions_are_explicit(batch):
    t = replace(panel(batch, "cut"), x_group="x")
    time = replace(panel(batch, "time"), x_group="x")
    with pytest.raises(ValueError,match="cutoffs"):
        validate(Figure((t,time),language="en"))
