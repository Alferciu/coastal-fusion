"""Editor drafts and presets use immutable query keys, never display labels."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from coastal_fusion.analysis_contracts import Entity, Scope
from coastal_fusion.posthoc_gospa import GospaParameters
from coastal_fusion.study_controls import Editor, choose
from coastal_fusion.study_models import Choice, PanelData, PanelSpec, StudySpec


@pytest.fixture
def scopes():
    return tuple(Scope("file", "test", "baseline", seed, key, policy, f"{key}-{seed}")
                 for key, policy in (("fast", "available"), ("cycles-2", "cycles"))
                 for seed in (12, 14))


def _editor(qtbot, language="es"):
    editor = Editor(language)
    qtbot.addWidget(editor)
    return editor


def _panel(query, originals=()):
    return SimpleNamespace(spec=PanelSpec(query), data=PanelData(originals=originals), pending=None)


def test_presets_change_representation_but_keep_the_experimental_population(qtbot, scopes):
    editor = _editor(qtbot)
    panel = _panel(StudySpec("aoi", frozenset(scopes), 1.25, 2.5, weighting="life", by_entity=True,
                             attributes=("radar_position",), states=("confirmed",), statistics=("mean",)))
    editor.open_panel(panel, scopes)
    assert not editor.query_dirty and not editor.style_dirty
    expected = panel.spec.query
    for preset, names, percentiles in (
        ("iqr", ("median", "band"), (25., 75.)),
        ("percentiles", ("mean", "band"), (10., 90.)),
        ("mean", ("mean",), (10., 90.)),
    ):
        choose(editor.preset, preset)
        assert editor.query() == replace(expected, statistics=names, percentiles=percentiles)
        assert editor.query_dirty == (preset != "mean")
    choose(editor.preset, "custom")
    editor.statistics["band"].setChecked(True)
    editor.statistics["percentile"].setChecked(True)
    editor.percentiles.setText("0,003 10 87,5 99")
    assert editor.query() == replace(expected, statistics=("mean", "percentile", "band"),
                                      percentiles=(.003, 10., 87.5, 99.))
    for invalid in ("100 120", "5 5", "-1 90"):
        editor.percentiles.setText(invalid)
        with pytest.raises(ValueError):
            editor.query()
    choose(editor.preset, "individual")
    assert editor.query().mode == "individual"
    choose(editor.preset, "mean")
    assert editor.query() == replace(expected, mode="aggregate")
    assert panel.spec.query == expected


def test_ci_requires_seed_weighting_with_compatible_independent_seeds(qtbot, scopes):
    editor = _editor(qtbot, "en")
    q = StudySpec("gospa", frozenset(scopes), mode="aggregate", statistics=("mean",))
    editor.load(q, scopes)
    ci = editor.preset.model().item(editor.preset.findData("ci"))
    assert not ci.isEnabled()
    choose(editor.weight, "publication")
    assert not ci.isEnabled()
    for mode in ("seed", "seed_series", "paired"):
        choose(editor.weight, mode)
        assert ci.isEnabled()
        choose(editor.preset, "ci")
        assert editor.query() == replace(q, statistics=("mean", "ci"), weighting=mode,
                                         baseline="fast" if mode == "paired" else "")
    # Two distinct seeds belonging to different groups cannot supply one CI.
    for incompatible in (scopes[::3], (scopes[0], replace(scopes[1], condition="other")),
                         (scopes[0], replace(scopes[1], source="another")),
                         (scopes[0], replace(scopes[0], execution="again"))):
        editor.load(replace(q, scopes=frozenset(incompatible), weighting="seed_series"), incompatible)
        assert not ci.isEnabled()
    editor.load(replace(q, scopes=frozenset(scopes[:3]), weighting="paired", baseline="fast"), scopes)
    assert not ci.isEnabled()


def test_pending_input_and_filters_survive_panel_switch_translation_and_delayed_results(qtbot, scopes):
    editor = _editor(qtbot)
    panel = _panel(StudySpec("aoi", frozenset(scopes), start=.1))
    editor.open_panel(panel, scopes)
    members = tuple(Choice(Entity(scope, "track", "TR001"), "TR001", group=scope.execution) for scope in scopes)
    editor.catalogue = {"tracks": members}
    editor.refresh_dimension()
    editor.selector.none_button.click()
    choose(editor.selector.group, scopes[1].execution)
    editor.selector.search.setText("tr001")
    editor.selector.mark_results.click()
    editor.selector.only.setChecked(True)
    submitted = editor.query()
    assert submitted.tracks == {members[1].key}
    editor.tabs.setCurrentIndex(1)
    editor.attributes_head.head.click()
    editor.end.setText("1,2e")
    editor.lower.setText("-")
    editor.title.setText("AoI, 1.2")
    editor.decimals.setValue(6)
    assert editor.query_dirty and editor.style_dirty
    draft = editor.snapshot()
    editor.open_panel(_panel(StudySpec("gospa", frozenset(scopes))), scopes)
    assert not editor.query_dirty and not editor.style_dirty
    assert not editor.selector.search.text()
    other = _editor(qtbot, "en")
    other.open_panel(panel, scopes, draft)
    assert not other.selector.isEnabled()
    # Switch away before the catalogue arrives. Do not lose the saved filters.
    other.open_panel(panel, scopes, other.snapshot())
    other.catalogue = {"tracks": members}
    other.refresh_dimension()
    assert other.selector.selected == submitted.tracks
    assert other.selector.search.text() == "tr001"
    assert other.selector.group.currentData() == scopes[1].execution
    assert other.selector.only.isChecked() and other.selector.model.rowCount() == 1
    assert other.tabs.currentIndex() == 1 and not other.attributes_head.head.isChecked()
    panel.spec = replace(panel.spec, query=submitted)
    other.query_applied(panel)
    assert other.query_dirty and other.style_dirty
    assert other.end.text() == "1.2e" and other.lower.text() == "-"
    assert other.title.text() == "AoI, 1.2" and other.decimals.value() == 6
    other.end.clear()
    other.lower.clear()
    assert not other.query_dirty and other.style_dirty and other.query() == submitted
    panel.spec = replace(panel.spec, title=other.title.text(), style=other.appearance())
    other.load_style(panel)
    assert not other.style_dirty and not other.query_dirty
    assert panel.spec.style.decimals == 6 and panel.spec.query == submitted


def test_original_parameters_are_recorded_and_respect_active_scopes(qtbot, scopes):
    editor = _editor(qtbot)
    editor.metadata = {s: {"policy": "available", "group_wait": 1.125} for s in scopes[:2]}
    params = GospaParameters(82.000017, 1.5, 1.25)
    q = StudySpec("sensitivity", frozenset(scopes[:2]), mode="individual", cutoffs=(20., 60.))
    panel = _panel(q, tuple((s, params) for s in scopes[:2]))
    editor.open_panel(panel, scopes)
    assert editor.available["variant"][0].label == "Grupos disponibles · 1,125 s"
    assert editor.available["seed"][1].label == "Semilla 14"
    assert "82,000017" in editor.reference.text()
    editor.restore_reference.click()
    assert editor.query() == replace(q, cutoffs=(params.c,), orders=(params.p,), alphas=(params.alpha,))
    assert editor.query_dirty and panel.spec.query == q
    choose(editor.dimension, "runs")
    editor.selector.all_button.click()
    assert editor.restore_reference.isHidden()
    panel.data = PanelData(originals=panel.data.originals +
                           tuple((s, GospaParameters(47.)) for s in scopes[2:]))
    editor.query_applied(panel)
    assert editor.restore_reference.isHidden() and "varían" in editor.reference.text()


def test_subset_preserves_explicit_all_when_reopened_on_run_selector(qtbot, scopes):
    editor = _editor(qtbot)
    panel = _panel(StudySpec("subset", frozenset(scopes[:1]), mode="individual"))
    editor.open_panel(panel, scopes)
    objects = tuple(Choice(Entity(scopes[0], "object", str(j)), f"Member {j}") for j in range(50))
    editor.catalogue = {"objects": objects}
    editor.refresh_dimension()
    editor.selector.none_button.click()
    editor.selector.all_button.click()
    expected = frozenset(item.key for item in objects)
    assert editor.query().objects == expected
    panel.spec = replace(panel.spec, query=editor.query())
    editor.query_applied(panel)
    choose(editor.dimension, "runs")
    editor.open_panel(panel, scopes, editor.snapshot())
    assert not editor.query_dirty and editor.query().objects == expected


def test_actual_window_recovers_distinct_drafts_without_running_queries(qtbot, scopes):
    from coastal_fusion.study_window import StudyWindow

    window = StudyWindow(language="es")
    qtbot.addWidget(window)
    window.scopes = scopes
    first = window.add(StudySpec("gospa", frozenset(scopes), mode="individual"), compute=False)
    window.editor.end.setText("0,25")
    window.editor.tabs.setCurrentIndex(2)
    window.editor.title.setText("Panel A")
    second = window.add(StudySpec("components", frozenset(scopes), mode="individual"), compute=False)
    window.editor.start.setText("3,")
    window.editor.tabs.setCurrentIndex(1)
    window.activate(first)
    assert window.editor.end.text() == "0,25" and window.editor.tabs.currentIndex() == 2
    assert window.editor.title.text() == "Panel A"
    window.editor.submit.click()
    assert first.spec.title == "Panel A" and first.spec.query.end is None
    assert window.editor.query_dirty and not window.editor.style_dirty
    window.activate(second)
    window.retranslate("en")
    assert window.editor.start.text() == "3." and window.editor.tabs.currentIndex() == 1
    window.activate(window.panels[0])
    assert window.editor.end.text() == "0.25" and window.editor.title.text() == "Panel A"
    assert not window.jobs.pending
    window.close()
