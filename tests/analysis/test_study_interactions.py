"""Exercise the actual modeless workspace, including late worker completions."""
from dataclasses import replace
from threading import Event

from PySide6 import QtCore
import pytest

from coastal_fusion import i18n
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_window import StudyWindow
from tests.analysis.test_sources import _snapshots
from tests.batch_statistics_factory import write_example_batch
from tests.recording_factory import write_current_recording


def _idle(qtbot, window):
    qtbot.waitUntil(lambda: not window.jobs.pending, timeout=10000)


def _select(combo, key):
    index = combo.findData(key)
    assert index >= 0
    combo.setCurrentIndex(index)


def _recording(path, run="test"):
    # Two distinct runs have a TR001 each and valid zero-valued measurements.
    return write_current_recording(path, ScenarioConfig(), _snapshots(), session_id=run)


@pytest.fixture
def study(qtbot, tmp_path):
    path = _recording(tmp_path / "source.sqlite")
    window = StudyWindow()
    session = window.jobs.session
    window.resize(1360, 800)
    window.show()
    try:
        with RecordingSource(path) as source:
            window.open_recording(source)
        _idle(qtbot, window)
        assert [p.spec.query.metric for p in window.panels] == ["gospa", "aoi", "contributors"]
        assert all(p.entries and not p.busy for p in window.panels)
        yield window
    finally:
        if not window.is_closed:
            window.close()
        qtbot.waitUntil(lambda: not session.sources)


def _delay_next(monkeypatch, window, *, catalogue=False):
    """Release a completed result after a newer action, even if cancelled."""
    ready, release = Event(), Event()
    session = window.jobs.session
    original = session.query

    def delayed(control, query, language, **kwargs):
        data = original(control, query, language, **kwargs)
        if catalogue == kwargs.get("catalogue", False) and not ready.is_set():
            ready.set()
            if not release.wait(10):
                raise TimeoutError("Test did not release its study response.")
            if not catalogue:
                data = replace(data, note="obsolete")
        return data

    monkeypatch.setattr(session, "query", delayed)
    return ready, release


def test_homonyms_selection_and_independent_visual_edits(study, qtbot, monkeypatch):
    panel, editor = study.current, study.editor
    original = panel.data
    selection = editor.selector
    assert editor.dimension.currentData() == "tracks"
    assert len(selection.selected) == 2
    assert {key.identifier for key in selection.selected} == {"TR001"}
    selection.none_button.click()
    editor.submit.click()
    assert panel.data is original and not study.jobs.pending
    assert "vacía" in study.feedback.value
    selection.search.setText("second TR001")
    selection.mark_results.click()
    selection.search.setText("first")
    assert len(selection.selected) == 1
    editor.submit.click()
    _idle(qtbot, study)
    assert {key.scope.execution for key in panel.spec.query.tracks} == {"second"}
    data = panel.data
    individual, = (s for s in data.series if s.kind == "individual")
    assert individual.x == (.5,) and individual.y == (0.,)
    assert any(s.kind == "mean" and s.y == (0.,) for s in data.series)
    query = panel.spec.query
    calls = []
    monkeypatch.setattr(study.jobs.session, "query", lambda *args, **kwargs: calls.append(args))
    legend = study.legend
    index = legend.model.index(0)
    key = index.data(QtCore.Qt.ItemDataRole.UserRole)
    legend.model.setData(index, QtCore.Qt.CheckState.Unchecked, QtCore.Qt.ItemDataRole.CheckStateRole)
    study.toggle(panel, key)
    assert panel.spec.hidden == panel.spec.highlighted == {key}
    study.pin(.5)
    assert legend.cursor_time == .5
    legend.reset.click()
    assert not panel.spec.hidden and not panel.spec.highlighted
    editor.tabs.setCurrentIndex(2)
    editor.title.setText("My series")
    editor.lower.setText("3")
    editor.upper.setText("2")
    editor.submit.click()
    assert not panel.spec.title and panel.spec.style.y_range is None
    editor.lower.setText("0,25")
    editor.flags["grid"].setChecked(False)
    _select(editor.age_unit, "ms")
    editor.submit.click()
    assert panel.spec.title == "My series" and not panel.spec.style.grid
    assert panel.spec.style.y_range == (.25, 2.) and panel.spec.style.age_unit == "ms"
    assert legend._detail(individual).endswith(" ms")
    assert panel.data is data and panel.spec.query == query
    assert calls == [] and not study.jobs.pending


@pytest.mark.parametrize("operation", ["cancel", "supersede", "remove"])
def test_late_query_cannot_replace_the_active_result(study, qtbot, monkeypatch, operation):
    panel = study.current
    before = panel.data
    ready, release = _delay_next(monkeypatch, study)
    try:
        study.editor.end.setText("0,25")
        study.editor.submit.click()
        qtbot.waitUntil(ready.is_set)
        obsolete = study.jobs.pending[panel]
        assert panel.busy and panel.data is before
        if operation == "cancel":
            panel.stop.click()
        elif operation == "supersede":
            study.editor.end.setText("0")
            study.editor.submit.click()
        else:
            study.remove(panel)
        assert obsolete.control.cancelled
    finally:
        release.set()
    qtbot.waitUntil(obsolete.future.done)
    _idle(qtbot, study)
    assert all(p.data.note != "obsolete" and not p.busy for p in study.panels)
    if operation == "cancel":
        assert panel.data is before and panel.spec.query.end is None
        assert "Cancelado" in panel.status
    elif operation == "supersede":
        assert panel.spec.query.end == 0.
        assert all(t == 0. for s in panel.data.series for t in s.x)
    else:
        assert panel not in study.panels and study.current is study.panels[0]
        study.add_metric("aoi")
        _idle(qtbot, study)
        # A newly added panel may also provide a default percentile band.
        assert all(series in study.current.data.series for series in before.series)


def test_cancel_catalogue_then_restore_the_population(study, qtbot, monkeypatch):
    editor = study.editor
    selected = editor.selector.selected
    ready, release = _delay_next(monkeypatch, study, catalogue=True)
    try:
        study.activate(study.panels[0])
        study.activate(study.panels[1])
        qtbot.waitUntil(ready.is_set)
        assert not editor.selector.isEnabled()
        catalogue = study.jobs.pending["catalogue"]
        study.stop.click()
        assert catalogue.control.cancelled and not study.jobs.pending
        _select(editor.dimension, "runs")
    finally:
        release.set()
    qtbot.waitUntil(catalogue.future.done)
    assert editor.selector.selected == frozenset(study.scopes)
    _select(editor.dimension, "tracks")
    _idle(qtbot, study)
    assert editor.selector.isEnabled() and editor.selector.selected == selected


def test_duplicate_reorder_fold_restore_and_link_cursor(study, qtbot):
    original = study.current
    study.pin(.25)
    study.left_time.setText("0,1")
    study.right_time.setText("0,4")
    study.apply_range()
    assert all(p.chart.time_range == (.1, .4) for p in study.panels)
    study.duplicate(original)
    other = study.current
    assert other is not original and other.data is original.data
    assert other.chart.time_range == original.chart.time_range
    assert other.chart._cursor == original.chart._cursor == study.legend.cursor_time
    study.move_panel(other, -2)
    assert study.stack.widget(1) is study.panels[1] is other
    assert [p.ordinal.text() for p in study.panels] == ["01", "02", "03", "04"]
    other.fold_btn.click()
    assert other.folded and other.chart.isHidden()
    other.max_btn.click()
    assert not other.folded and study.maximum is other
    assert all(p.isHidden() for p in study.panels if p is not other)
    other.max_btn.click()
    assert study.maximum is None and all(not p.isHidden() for p in study.panels)
    other.link.click()
    study.navigate(other, .2, .3)
    study.pin(.2)
    assert all(p.chart._cursor == .2 for p in study.panels)
    assert not other.spec.linked and original.chart.time_range == (.1, .4)
    study.activate(original)
    assert study.legend.cursor_time == original.chart._cursor
    other.link.click()
    assert all(p.chart.time_range == (.1, .4) for p in study.panels)
    assert all(p.chart._cursor == study.legend.cursor_time for p in study.panels)
    for panel in tuple(study.panels):
        study.remove(panel)
    assert study.current is None and not study.editor.isEnabled() and not study.legend.model.keys
    study.add_metric("gospa")
    _idle(qtbot, study)
    assert len(study.panels) == 1 and study.current.entries


def test_change_language_retains_panel_configuration_and_running_query(study, qtbot, monkeypatch):
    current = study.current
    study.pin(.25)
    study.panels[0].fold_btn.click()
    study.right.collapse.click()
    current.max_btn.click()
    ready, release = _delay_next(monkeypatch, study)
    try:
        study.editor.end.setText("0,25")
        study.editor.submit.click()
        qtbot.waitUntil(ready.is_set)
        i18n.set_language("en_GB", persist=False)
    finally:
        release.set()
    _idle(qtbot, study)
    assert study.lang == "en" and study.editor.tabs.tabText(0) == "Data"
    assert study.current is study.maximum and study.current.spec.query.metric == "aoi"
    assert study.current.spec.query.end == .25 and study.current.data.note != "obsolete"
    assert study.editor.query().end == .25
    assert study.panels[0].folded and study.right.folded
    assert study.current.chart._cursor == study.legend.cursor_time == .25
    study.maximum.max_btn.click()
    assert all(not p.isHidden() for p in study.panels)


def test_failed_apply_keeps_last_result_and_next_apply_recovers(study, qtbot, monkeypatch):
    session = study.jobs.session
    panel = study.current
    previous = panel.data, panel.spec
    real_query = session.query

    def fail(*args, **kwargs):
        raise ValueError("unavailable source revision")

    monkeypatch.setattr(session, "query", fail)
    study.editor.end.setText("0,25")
    study.editor.submit.click()
    _idle(qtbot, study)
    assert "unavailable source revision" in panel.status
    assert (panel.data, panel.spec) == previous
    monkeypatch.setattr(session, "query", real_query)
    study.editor.submit.click()
    _idle(qtbot, study)
    assert not panel.status and panel.spec.query.end == .25


def test_event_visibility_is_separate_from_requesting_publications_only(study, qtbot):
    study.add_metric("events")
    _idle(qtbot, study)
    graph, editor = study.current, study.editor
    data = graph.data
    assert {e.kind for e in data.events} == {"publication", "first_confirmation"}
    assert all(s.kind == "event" for s in graph.entries)
    assert study.legend.model.keys == {"publication", "first_confirmation"}
    study.visual(frozenset({"first_confirmation"}), frozenset({"publication"}))
    assert graph.data is data and not study.jobs.pending
    assert editor.dimension.currentData() == "event_kinds"
    editor.selector.none_button.click()
    editor.selector.search.setText("publication")
    editor.selector.mark_results.click()
    editor.submit.click()
    _idle(qtbot, study)
    assert graph.spec.query.event_kinds == ("publication",)
    assert [(e.kind, e.time) for e in graph.data.events] == [
        ("publication", 0.), ("publication", .25), ("publication", .5)]
    assert study.legend.model.keys == {"publication"}
    assert not graph.spec.hidden and graph.spec.highlighted == {"publication"}
    assert graph.chart.time_range == study.panels[0].chart.time_range


def test_reload_precise_cuts_and_switch_between_policy_families(qtbot):
    from coastal_fusion.study_controls import Editor, describe_query
    from coastal_fusion.study_models import Scope, StudySpec

    scopes = tuple(Scope("file", "scenario", "normal", seed, variant, policy, str(seed))
                   for variant, policy in (("fast", "instant"), ("timed", "cycle")) for seed in range(2))
    q = StudySpec("sensitivity", frozenset(scopes[:2]), cutoffs=(100.000011, 100.000022),
                  percentiles=(5.0001, 99.99998))
    editor = Editor("es")
    qtbot.addWidget(editor)
    editor.load(q, scopes)
    assert editor.query() == q
    assert "100.000011" in describe_query(q, scopes, "en")
    _select(editor.dimension, "variant")
    editor.selector.none_button.click()
    editor.selector.search.setText("timed")
    editor.selector.mark_results.click()
    assert editor.selection() == frozenset(scopes[2:])
    _select(editor.dimension, "runs")
    assert editor.selector.selected == editor.selection()
    editor.selector.all_button.click()
    assert editor.selection() == frozenset(scopes)


def test_batch_button_reuses_index_and_replacement_closes_previous_workspace(qtbot, tmp_path):
    from coastal_fusion.batch_results_dialog import BatchResultsDialog

    dialog = BatchResultsDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        assert not dialog.study_button.isEnabled()
        write_example_batch(tmp_path)
        dialog.load(tmp_path)
        qtbot.waitUntil(lambda: not dialog.busy)
        dialog.study_button.click()
        w = dialog.study
        _idle(qtbot, w)
        assert w.jobs.session.sources == (dialog._analysis.source,)
        assert w.current.entries and dialog.open_study() is w
        dialog.load(tmp_path)
        qtbot.waitUntil(lambda: not dialog.busy)
        assert w.is_closed and dialog.study is None
    finally:
        dialog.shutdown()


def test_batch_filters_select_across_scopes_and_keep_valid_denominators(qtbot, tmp_path):
    source = analyze_batch(*write_example_batch(tmp_path)).source
    window = StudyWindow(language="en")
    session = window.jobs.session
    window.show()
    try:
        window.open_batch(source)
        _idle(qtbot, window)
        assert len(window.panels) == 1
        panel, editor = window.current, window.editor
        assert panel.spec.query.weighting == "seed_series"
        assert len(panel.spec.query.scopes) == 3
        for key in ("policy", "condition", "seed"):
            _select(editor.dimension, key)
            editor.selector.all_button.click()
        for key, value in (("variant", "cycles-2"), ("condition", "baseline")):
            _select(editor.dimension, key)
            selector = editor.selector
            selector.none_button.click()
            selector.search.setText(value)
            selector.mark_results.click()
            assert selector.selected == {value}
        _select(editor.dimension, "runs")
        editor.submit.click()
        _idle(qtbot, window)
        assert {k.variant for k in panel.spec.query.scopes} == {"cycles-2"}
        assert {k.condition for k in panel.spec.query.scopes} == {"baseline"}
        assert {k.seed for k in panel.spec.query.scopes} == {6017, 6018, 6019}
        stats = {s.kind: s for s in panel.data.series}
        assert stats["mean"].details == ("n=3/3", "n=3/3", "n=3/3", "n=2/3", "n=0/3")
        assert stats["ci"].low != stats["band"].low
        assert stats["mean"].y[-1] is None
        _select(editor.dimension, "seed")
        editor.selector.none_button.click()
        editor.selector.search.setText("6017")
        editor.selector.mark_results.click()
        editor.submit.click()
        _idle(qtbot, window)
        assert all(s.kind != "ci" for s in panel.data.series)
        assert "two or more" in panel.data.note
    finally:
        window.close()
        qtbot.waitUntil(lambda: not session.sources)


def test_recording_change_closes_old_study_and_reopens_with_new_source(qtbot, tmp_path, monkeypatch):
    first, second = (_recording(tmp_path / f"{name}.sqlite", name) for name in ("first", "second"))
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    release = None
    try:
        pane.open_recording(first, cursor_time=.25)
        previous = pane.open_study()
        _idle(qtbot, previous)
        assert previous.legend.cursor_time == .25
        fingerprint = previous.infos[0].fingerprint
        session = previous.jobs.session
        ready, release = _delay_next(monkeypatch, previous)
        previous.editor.submit.click()
        qtbot.waitUntil(ready.is_set)
        pending = previous.jobs.pending[previous.current]
        pane.open_recording(second, cursor_time=.5)
        assert previous.is_closed and pending.control.cancelled and pane.study is None
        release.set()
        current = pane.open_study()
        _idle(qtbot, current)
        qtbot.waitUntil(lambda: not session.sources)
        assert current is not previous and current.infos[0].fingerprint != fingerprint
        assert current.legend.cursor_time == .5
        assert all(p.entries and p.data.note != "obsolete" for p in current.panels)
        pane.close_recording()
        assert current.is_closed and pane.study is None
    finally:
        if release:
            release.set()
        pane.close_recording()
        pane.dock_workspace.shutdown()
