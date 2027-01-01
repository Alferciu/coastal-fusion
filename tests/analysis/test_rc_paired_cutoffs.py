"""Composition of paired GOSPA requests on retained states, without replay."""
from dataclasses import replace

import pytest
from PySide6 import QtWidgets as W

from coastal_fusion.campaign_view import question
from coastal_fusion.compact_source import write_compact
from coastal_fusion.figure_service import FigureService
from coastal_fusion.rc_campaign import CampaignWorkspace
from coastal_fusion.rc_campaign_controls import choose
from coastal_fusion.study_jobs import StudyJobs
from tests.analysis.test_compact_source import _fixture
from tests.analysis.test_rc_campaign import settled


@pytest.fixture
def states(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR", str(tmp_path / "cache"))
    paths = []
    for seed in (2, 3):
        sqlite = tmp_path / f"{seed}.sqlite"
        _, pairs = _fixture(sqlite, seed=seed)
        paths.append(tmp_path / f"{seed}.cfc")
        write_compact(sqlite, paths[-1], "base", continuity=pairs)
    owner = W.QWidget()
    jobs = StudyJobs(owner)
    service = FigureService(jobs.session)
    page = CampaignWorkspace(jobs, service)
    page.resize(1400, 900)
    page.show()
    try:
        page.load(paths)
        settled(page, qapp)
        yield page
    finally:
        page.shutdown()
        jobs.pool.submit(service.close)
        jobs.shutdown()
        page.close()
        page.deleteLater()


def test_paired_cutoffs_are_distinct_interactive_rows(states, qapp):
    page = states
    page.add("cut")
    editor = page.controls
    choose(editor.family, "paired")
    choose(editor.baseline, "slow")
    editor.selectors["variant"].set_selected(["fast"])
    editor.look.header.click()
    editor.pair_values.click()
    choose(editor.pair_symbol, "square")
    assert editor.cuts.isVisible() and editor.pair_ci.isChecked()
    assert editor.pair_values.isVisible() and editor.pair_symbol.isVisible()
    editor.cuts.unmark.click()
    assert not page.apply.isEnabled()
    editor.cuts.mark.click()
    page.apply.click()
    settled(page, qapp)
    context = page.current.ctx
    assert context.spec.mode == "sensitivity" and context.spec.baseline == "slow"
    assert context.view.category == "c" and context.view.symbols == ("square",)
    assert context.view.values and context.view.uncertainty == "ci"
    assert context.categories == (50., 75., 100., 150., 200.)
    data, = context.document.data
    assert len(context.rows[id(data)]) == len(data.rows) == 5
    assert all(r["n"] == 2 and r["mean"] == 0. for r in data.rows)
    chart, = page.current.charts
    chart.grab()
    assert len(chart.hits) == 5
    assert all(f"{c:g} m" in hit[-1] for c, hit in zip(context.categories, chart.hits, strict=True))
    page.select(page.panels[0])
    page.select(page.panels[1])
    assert editor.snapshot() == context.draft


def test_paired_subset_single_cut_and_full_set_share_the_grid(states):
    editor = states.controls
    # Check query construction alone for a second, hypothetical object.
    cat = replace(states.catalogue, items={**states.catalogue.items,
                                          "object": {"boat": "Boat", "other": "Other"}})
    editor.set_catalogue(cat, "es")
    editor.configure("subset")
    editor.selectors["object"].set_selected(["boat"])
    choose(editor.family, "paired")
    choose(editor.baseline, "fast")
    editor.selectors["variant"].set_selected(["slow"])
    assert editor.cuts.selected() == (100.,)
    first, second = editor.snapshot().build(cat, "es", "s", "test").tiles
    full, view = question(first)
    sub, _ = question(second)
    assert full.mode == "sensitivity" and not full.entities
    assert sub.mode == "subset" and sub.entities == ("other",) and sub.exclude
    assert full.baseline == sub.baseline == "fast"
    assert full.cutoffs == sub.cutoffs == (100.,)
    assert dict(view.aliases)["slow"] == "100 m"
    editor.original.click()
    editor.extra_cut.setText("82,125")
    editor.add_cut.click()
    only, = editor.snapshot().build(cat, "es", "s", "test").tiles
    assert question(only)[0].cutoffs == (82.125, 100.)
    assert dict(question(only)[1].aliases)["82.125"] == "82,125 m"
    choose(editor.family, "dot")
    regular, = editor.snapshot().build(cat, "es", "s", "test").tiles
    assert not question(regular)[0].cutoffs and question(regular)[0].baseline is None
    assert not editor.cuts.isVisible()
