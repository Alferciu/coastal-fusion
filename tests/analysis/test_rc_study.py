"""Checks for recording graphs. Read only deterministic local fixtures."""
from dataclasses import replace
import json

import pytest
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from coastal_fusion.figure_io_recipe import SCHEMA, VERSION, _read, plain
from coastal_fusion.figure_models import Figure, Tile
from coastal_fusion.figure_service import FigureService
from coastal_fusion.rc_study import StudyPage, scheduled_windows
from coastal_fusion.rc_study_editor import parse_time
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_jobs import StudyJobs
from coastal_fusion.study_models import PanelSpec, StudySpec
from tests.analysis.test_study_data import Archive, _compute, _entity, _row, _RUN
from tests.analysis.test_study_interactions import _recording, _idle


@pytest.mark.parametrize("clock,expected", [("", None), ("00:01,25", 1.25), ("1:23:59.9", 5039.9),
                                             ("257,000001", 257.000001), ("21:00", 1260.)])
def test_logical_clock(clock, expected):
    assert parse_time(clock) == expected
    for invalid in ("-1", "60:60", "00:60:59", "not a time", "01:-1", "1e999", "NaN"):
        with pytest.raises(ValueError):
            parse_time(invalid)


def test_comparison_keeps_both_validated_queries_unchanged():
    source = Archive([_row(gospa=100.), _row(1, gospa=0., positions=(0., 300.))])
    options = dict(mode="individual", start=0., end=1.)
    full, = _compute(source, "gospa", **options).series
    options.update(objects=_entity("A"), exclude=True)
    reduced, = _compute(source, "subset", **options).series
    before, after = _compute(source, "subset", compare_full=True, **options).series
    for name, old, layer in (("Original GOSPA", full, before), ("GOSPA excluding A", reduced, after)):
        assert layer.label == name
        assert replace(layer, label=old.label, labels=old.labels) == old
    assert before.key != after.key and after.y[0] != before.y[0]
    with pytest.raises(ValueError):
        _compute(source, "gospa", compare_full=True, mode="individual")


def test_count_support_and_empty_publications_are_distinct():
    rows = (_row(), _row(1, ages=()), _row(4))
    line, = _compute(Archive(rows), "contributors", mode="individual").series
    assert line.step_period == 1. and line.unit == "count"
    assert not line.connect and line.y == (2., 0., 2.) and line.x == (0., 1., 4.)


def test_existing_recipes_do_not_enable_a_second_evaluation(tmp_path):
    query = StudySpec("subset", frozenset({_RUN}), objects=_entity("A"), exclude=True, mode="individual")
    figure = Figure((Tile(PanelSpec(query), (0., 1.)),))
    content = plain(figure)
    del content["tiles"][0]["panel"]["query"]["compare_full"]
    path = tmp_path / "rc1.json"
    path.write_text(json.dumps(dict(schema=SCHEMA, version=VERSION, panels=[{}],
                                    sources=[{}], figure=content)), encoding="utf-8")
    assert _read(path)[1] == figure


@pytest.fixture
def page(qtbot, tmp_path):
    path = _recording(tmp_path / "source.sqlite")
    owner = W.QWidget()
    qtbot.addWidget(owner)
    jobs = StudyJobs(owner)
    pane = StudyPage(jobs, FigureService(jobs.session), "es")
    qtbot.addWidget(pane)
    pane.resize(1360, 800)
    pane.show()
    try:
        with RecordingSource(path) as source:
            pane.open_recording(source)
        _idle(qtbot, pane)
        yield pane
    finally:
        pane.close()
        jobs.shutdown()
        qtbot.waitUntil(lambda: not jobs.session.sources)


def test_no_interpolated_reading_or_geometry_jump_and_consistent_zoom(page, qtbot):
    gospa, age = page.panels
    assert [p.spec.query.metric for p in page.panels] == ["gospa", "aoi"]
    assert age.spec.query.mode == "aggregate" and age.spec.query.statistics == ("mean",)
    assert set(dict(page.options())) == {"gospa", "components", "omitted_count", "false_count", "aoi",
        "availability", "contributors", "events", "lifecycle", "attribution", "subset", "residual",
        "identity_changes", "sensitivity"}
    page.pin(0.)
    assert "0,00" in page.feedback.value
    page.navigate(age, 0., 2.)
    qtbot.waitUntil(lambda: gospa.chart.time_range == (0., 2.))

    def geometry():
        boxes = tuple(p.chart.plot_rect().getRect() for p in page.panels)
        assert len({(b[0], b[2]) for b in boxes}) == 1
        return page.footer.geometry().getRect(), boxes, page.apply_btn.geometry().getRect()

    W.QApplication.processEvents()
    stable = geometry()
    for i in range(41):
        chart = page.panels[i % 2].chart
        rect = chart.plot_rect()
        chart._inspect(C.QPointF(chart._x(i/40, rect), rect.center().y()))
        W.QApplication.processEvents()
        if i == 5:
            assert "Sin muestra" in page.feedback.value
        assert geometry() == stable
    page.select_time(.125)
    assert page._reading == .125
    page.pin(.25)
    assert page._reading == .25
    page.release_cursor()
    assert page._reading == .25
    page.fit()
    assert age.chart.time_range == gospa.chart.time_range == (0., .5)


def test_independent_draft_visibility_and_count(page, qtbot):
    gospa, age = page.panels
    page.activate(age)
    _idle(qtbot, page)
    ed = page.editor
    assert ed.groups["tracks"].isVisible()
    ed.individual.setChecked(True)
    ed.count.setChecked(True)
    assert ed.dirty and age.spec.query.mode == "aggregate"
    page.activate(gospa)
    assert page.editor.groups["tracks"].isHidden()
    page.activate(age)
    assert page.editor is ed and ed.individual.isChecked()
    page.apply_btn.click()
    _idle(qtbot, page)
    assert age.spec.query.mode == "both" and not ed.dirty
    count = age.auxiliary
    assert count in page.panels and count.spec.query.metric == "contributors"
    assert count.spec.query.scopes == age.spec.query.scopes
    items = age.entries
    individual = next(item for item in items if item.kind == "individual")
    page.visual({individual.key}, ())
    assert age.entries is items and age.spec.hidden == {individual.key}
    page.visual((), {individual.key})
    assert age.spec.highlighted == {individual.key}
    assert age.data.series == items
    assert len(page.document()) == 3 and page.document(age)[0].panel.query == age.spec.query
    page.remove(count)
    assert age.auxiliary is None and not ed.count.isChecked()
    ed.groups["tracks"].set_selected(())
    assert not page.apply_btn.isEnabled() and age.entries is items


def test_add_uses_open_session_and_cancel_does_not_add_a_panel(page, qtbot):
    initial = page.jobs.session.sources
    page.add_metric("aoi", True)
    page.cancel_add()
    _idle(qtbot, page)
    assert len(page.panels) == 2 and page.jobs.session.sources == initial
    page.add_metric("gospa", True)
    page.editor.start.setText("0,25")
    page.editor.end.setText("00:00,5")
    with qtbot.waitSignal(page.appendRequested, timeout=10000) as signal:
        page.apply_btn.click()
    tile, = signal.args[0]
    assert tile.panel.query.start == .25 and tile.panel.query.end == .5
    assert page.jobs.session.sources == initial
    page.retranslate("en")
    assert page.apply_btn.text().endswith("Apply")
    assert page.current.caption.value == "Total GOSPA"


def test_language_change_keeps_incomplete_selection_unapplied(page, qtbot):
    gospa, age = page.panels
    page.activate(age)
    _idle(qtbot, page)
    page.navigate(age, .1, .4)
    page.editor.groups["tracks"].set_selected(())
    page.editor.title.setText("A")
    page.editor.appearance.setExpanded(True)
    page.retranslate("en")
    _idle(qtbot, page)
    assert gospa.chart.time_range == age.chart.time_range == (.1, .4)
    assert page.editor.appearance.isExpanded()
    assert page.editor.title.text() == "A" and not age.spec.title
    assert not page.apply_btn.isEnabled() and page.editor.dirty
    assert "Empty selection" in page.pending.value
    assert not page.editor.groups["tracks"].selected()
    assert page.current.extra.menu().actions()[0].text() == "Configure"


def test_outage_union_only_on_shared_clock_and_clipped_to_figure(page, qtbot):
    cfg = {"sensors": [{"blackout_windows": [[0., .2], [.4, .8]]},
                       {"blackout_windows": [[.1, .25], [.4, .8]]}]}
    run = {"session_offset": 1., "session_end": 1.6}
    assert scheduled_windows(cfg, run) == ((1., 1.25), (1.4, 1.6))
    assert scheduled_windows(cfg, dict(time_segments=[{}, {}])) == ()
    page.windows = dict.fromkeys(page.scopes, scheduled_windows(cfg, {}))
    page.editor.refresh()
    assert not page.editor.shade.isHidden()
    page.editor.shade.setChecked(True)
    page.apply_btn.click()
    _idle(qtbot, page)
    page.navigate(page.current, .15, .41)
    tile, = page.document(page.current)
    assert [(a.x, a.end) for a in tile.annotations] == [(.15, .25), (.4, .41)]

def test_object_connectors_preserve_missing_values_and_stop_at_track_switch():
    rows = (_row(0.), _row(1.), _row(2., positions=(300., 5.)), _row(3., positions=(300., 5.)),
            _row(4., ages=()), _row(5.), _row(7.))
    panel = _compute(Archive(rows), population="object", objects=_entity("B"),
                     mode="both", statistics=("mean",))
    assert len(panel.series) == 2
    for series in panel.series:
        assert series.connect
        assert series.x == (0., 1., 2., 2., 3., 4., 5., 7., 7.)
        assert series.y == (2., 2., None, 1., 1., None, 2., None, 2.)

@pytest.mark.parametrize("key", ["contributors", "sensitivity"])
def test_transport_supersedes_transient_mouse_in_linked_and_maximised_views(page, qtbot, key):
    left = C.Qt.LeftButton
    page.add_metric(key)
    _idle(qtbot, page)
    assert page.apply_btn.isEnabled(), page.pending.value
    if key == "sensitivity":
        assert page.editor.cutoffs.selected() == (50., 75., 100., 150., 200.)
    qtbot.mouseClick(page.apply_btn, left)
    _idle(qtbot, page)
    panel = page.current
    assert panel.spec.query.metric == key
    assert len(page.panels) == 3
    chart = panel.chart
    qtbot.waitUntil(chart.isVisible)
    W.QApplication.processEvents()
    home = chart.time_range
    box = chart.plot_rect()
    center = box.center().toPoint()
    start = C.QPoint(round(chart._x(0., box))+1, center.y())
    global_pos = chart.mapToGlobal(center)

    def geometry():
        return page.footer.geometry().getRect(), [p.chart.plot_rect().getRect() for p in page.panels]

    def wheel():
        event = G.QWheelEvent(center, global_pos, C.QPoint(), C.QPoint(0,120), C.Qt.NoButton,
                              C.Qt.NoModifier, C.Qt.ScrollUpdate, False)
        W.QApplication.sendEvent(chart, event)
        assert chart.time_range != home

    with qtbot.waitSignal(page.requestPublication) as requested:
        qtbot.mouseClick(chart, left, pos=center)
    assert requested.args == [.25]
    assert all(p.chart._cursor == .25 for p in page.panels)
    qtbot.mouseDClick(chart, left, pos=center)
    page.pin(0.)
    assert all(p.chart._cursor == 0. for p in page.panels)
    assert page.timestamp.text() == "00:00" and page.feedback.value == panel.reading(0.)
    wheel()
    zoomed = chart.time_range
    qtbot.mousePress(chart, left, pos=center)
    qtbot.mouseMove(chart, center - C.QPoint(40, 0))
    qtbot.mouseRelease(chart, left, pos=center - C.QPoint(40, 0))
    assert chart.time_range[0] > zoomed[0]
    assert all(p.chart.time_range == chart.time_range for p in page.panels)
    qtbot.mouseDClick(chart, left, pos=center)
    assert all(p.chart.time_range == home for p in page.panels)
    W.QApplication.processEvents()
    stable = geometry()
    qtbot.mouseMove(chart, start)
    assert page._reading == 0.
    qtbot.mouseMove(chart, center)
    assert page._reading == .25 and page.feedback.value == panel.reading(.25)
    qtbot.mouseMove(chart, (start+center)/2)
    assert "Sin muestra" in page.feedback.value
    W.QApplication.sendEvent(chart, C.QEvent(C.QEvent.Leave))
    assert all(p.chart._cursor == 0. for p in page.panels)
    assert geometry() == stable
    qtbot.mouseClick(panel.max_btn, left)
    assert page.maximum is panel
    wheel()
    page.fit()
    assert chart.time_range == home
    qtbot.mouseClick(panel.max_btn, left)
    assert page.maximum is None


def test_inclusion_and_count_presets(page, qtbot):
    page.add_metric("subset")
    _idle(qtbot, page)
    ed = page.editor
    group = ed.groups["objects"]
    assert group.header.text() == "Objetos incluidos en el cálculo"
    assert set(group.selected()) == group.model.rows.keys() and page.apply_btn.isEnabled()
    assert ed.compare.isChecked() and ed.reduced.isChecked()
    qtbot.mouseClick(group.unmark, C.Qt.LeftButton)
    assert not group.selected() and not page.apply_btn.isEnabled()
    with pytest.raises(ValueError, match="al menos un objeto"):
        ed.query()
    qtbot.mouseClick(group.mark, C.Qt.LeftButton)
    assert not ed.query().exclude and ed.query().objects == frozenset(group.selected())
    page.cancel_add()
    page.activate(page.panels[1])
    _idle(qtbot, page)
    page.editor.count.setChecked(True)
    page.apply_btn.click()
    _idle(qtbot, page)
    count = page.current.auxiliary
    assert count
    page.add_metric("contributors")
    assert page.current is count and len(page.panels) == 3 and not page._adding
    page.add_metric("events")
    _idle(qtbot, page)
    assert page.editor.event_kinds.isVisible() and page.editor.event_kinds.selected() == ("publication",)
    assert not page.editor.lifecycle.isExpanded()
    page.cancel_add()
    page.add_metric("lifecycle")
    _idle(qtbot, page)
    assert page.editor.lifecycle.isExpanded() and not page.editor.event_kinds.isExpanded()

def test_dropdown_keyboard_and_independent_keys(page, qtbot):
    page.add_metric("sensitivity")
    _idle(qtbot, page)
    box = page.editor.family
    assert len(box.itemDelegate().starts) == 3
    for row in sorted(box.itemDelegate().starts):
        box.setCurrentIndex(row-1)
        qtbot.keyClick(box, C.Qt.Key_Down)
        assert box.currentIndex() == row and box.currentData()
        qtbot.keyClick(box, C.Qt.Key_Up)
        assert box.currentIndex() == row-1
    box.setCurrentIndex(box.findData("sensitivity"))
    _idle(qtbot, page)
    page.apply_btn.click()
    _idle(qtbot, page)
    sensitivity = page.current
    page.add_metric("subset")
    _idle(qtbot, page)
    page.apply_btn.click()
    _idle(qtbot, page)
    assert not page.keys.items
    assert page.current.keys.isVisible() and sensitivity.keys.isVisible()
    assert len(sensitivity.keys.items) == 5 * len(sensitivity.spec.query.scopes)
    assert len(page.current.entries) == len(page.current.spec.query.scopes)
    assert all(s.label.startswith("GOSPA original") for s in page.current.entries)


def test_exclusion_and_inclusion_recipes_keep_the_same_selection(tmp_path):
    source = Archive([_row(gospa=100.), _row(1, gospa=0., positions=(0., 300.))])
    results = []
    for exclude, name in ((True, "A"), (False, "B")):
        query = StudySpec("subset", frozenset({_RUN}), objects=_entity(name), exclude=exclude,
                          mode="individual", compare_full=True)
        content = plain(Figure((Tile(PanelSpec(query), (0., 1.)),)))
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(dict(schema=SCHEMA, version=VERSION, panels=[{}],
                                        sources=[{}], figure=content)), encoding="utf-8")
        restored = _read(path)[1].tiles[0].panel.query
        assert restored == query
        results.append([(s.label, s.x, s.y) for s in _compute(
            source, "subset", objects=restored.objects, exclude=restored.exclude,
            mode=restored.mode, compare_full=restored.compare_full).series])
    assert results[0] == results[1]


def test_selection_labels_identify_objects_and_preserve_ids():
    from coastal_fusion.study_selection import selection_label
    names = dict(a="Mercante fondeado", b="Lancha de servicio", c="Pesquero", d="TR4", e="ID5")
    assert selection_label("bcde", names) == "GOSPA sin mercante fondeado"
    assert selection_label("acde", names) == "GOSPA sin lancha de servicio"
    assert selection_label("cde", names) == "GOSPA de la selección (3 de 5 objetos)"
    assert selection_label("e", names) == "GOSPA para ID5"
    assert selection_label("abcde", names) == "GOSPA original"


def test_recording_editor_converts_exclusion_once(page, qtbot):
    from coastal_fusion.rc_study_editor import Editor
    page.add_metric("subset")
    _idle(qtbot, page)
    keys = page.editor.groups["objects"].selected()
    excluded = frozenset(keys[:1])
    panel = page._adding
    panel.spec = replace(panel.spec, query=replace(panel.spec.query, objects=excluded, exclude=True))
    restored = Editor(page, panel)
    qtbot.addWidget(restored)
    _idle(qtbot, page)
    assert set(restored.groups["objects"].selected()) == set(keys) - excluded
    restored.refresh()
    assert set(restored.groups["objects"].selected()) == set(keys) - excluded
    assert panel.spec.query.exclude and panel.spec.query.objects == excluded


def test_series_button_stays_in_place_and_cursor_uses_original_samples(page, qtbot):
    page.add_metric("sensitivity")
    _idle(qtbot, page)
    qtbot.mouseClick(page.apply_btn, C.Qt.LeftButton)
    _idle(qtbot, page)
    active = page.current
    qtbot.waitUntil(page.series_btn.isVisible)
    before = page.series_btn.mapTo(page, C.QPoint())
    qtbot.mouseClick(page.series_btn, C.Qt.LeftButton)
    qtbot.waitUntil(page.legend.isVisible)
    assert page.series_btn.mapTo(page, C.QPoint()) == before
    assert not page.key_area.horizontalScrollBar().isVisible()
    page.pin(0.)
    assert page.legend.cursor_time == 0. and page.feedback.value.count("Corte original") == 1
    assert len({style.color for _, style in active.spec.overrides}) == 5
    page.pin(.125)
    assert page.legend.cursor_time == .125 and "Sin muestra" in page.feedback.value
    assert page.discard.height() == page.apply_btn.height()
