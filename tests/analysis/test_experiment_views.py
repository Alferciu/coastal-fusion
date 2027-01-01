"""Validate display units and statistics before entering the renderer."""
from dataclasses import replace

import pytest

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.campaign_view import COMPONENTS, View, campaign_tile, project
from coastal_fusion.campaign_plot import extent
from coastal_fusion.experiment_data import ExperimentSpec, Interval, compute
from tests.analysis.test_experiment_data import fake
from tests.analysis.test_posthoc import publication


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR", str(tmp_path / "cache"))
    values = (("gospa",100.),("localisation",0.),("missed",5000.),("false",5000.))
    return fake(publication(10., values=values), publication(11., values=values))


def show(source, view, **kwargs):
    query = ExperimentSpec(source.info.scopes, **kwargs)
    result = compute((source,), query)
    return campaign_tile(query, view, "test"), project(query, view, result, "en", WorkControl())


@pytest.mark.parametrize("view,changes,message", [
    (View("box",statistic="n"), {}, "original units"),
    (View("box",statistic="variance"), {}, "original units"),
    (View("bar",uncertainty="ci"), {}, "display intervals"),
    (View("dot",uncertainty="both"), {}, "either"),
    (View("dot",uncertainty="ci"), {"weighting":"publication"}, "independent"),
    (View("dot",uncertainty="band",statistic="variance"), {}, "location"),
    (View("time",individuals=True,statistic="n"), {"weighting":"seed_series"}, "location"),
    (View("cut",individuals=True), {"mode":"sensitivity","weighting":"publication"}, "per seed"),
    (View("bar",statistic="percentile"), {"percentiles":()}, "percentile"),
])
def test_prevent_unrepresentable_uncertainties_and_sample_units(source, view, changes, message):
    with pytest.raises(ValueError,match=message):
        show(source, view, **changes)


def test_empty_box_and_single_percentile(source):
    tile, data = show(source, View("box"), intervals=(Interval("empty",50.,55.),))
    row, = data.rows
    assert row["n"] == 0 and row["median"] is None
    assert extent(tile,data)[1] > 0
    tile, data = show(source, View("bar",statistic="percentile"),percentiles=(40.,))
    assert len(data.rows[0]["percentiles"]) == 1


def test_common_support_and_manual_scale(source):
    tile, data = show(source, View("stack"),metrics=COMPONENTS)
    tile = replace(tile,panel=replace(tile.panel, style=replace(tile.panel.style,y_range=(0.,20.))))
    data.rows[1]["n"] = 0
    with pytest.raises(ValueError,match="support"):
        extent(tile,data)


def test_expose_distinct_band_and_mean_interval(source):
    _, data = show(source, View("time",uncertainty="both",individuals=True),weighting="seed_series")
    assert [s.kind for s in data.series] == ["mean","band","ci","individual"]
    assert data.rows[0]["n"] == 1 and data.rows[0]["ci_low"] is None


def test_stacked_costs_require_identical_times_not_only_equal_seed_counts(source):
    a = publication(10., values=(("localisation",0.),("missed",5000.)))
    b = publication(11., values=(("localisation",0.),("false",5000.)))
    with pytest.raises(ValueError,match="common publication support"):
        show(fake(a,b), View("share"),metrics=COMPONENTS)
