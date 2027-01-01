"""Transactional native editing, publication-only transforms and warning semantics."""
from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest
from PySide6 import QtWidgets as W
from PySide6.QtCore import QRectF, QTimer

from coastal_fusion import figure_guard
from coastal_fusion.analysis_contracts import Entity, Scope, WorkControl
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.figure_labels import event_key
from coastal_fusion.figure_map import MapSpec, Scene
from coastal_fusion.figure_map_data import _extent
from coastal_fusion.figure_models import Annotation, Figure, Prepared, Publication, Tile
from coastal_fusion.figure_plot_scenario import instructions, schedule
from coastal_fusion.figure_render import preview
from coastal_fusion.figure_service import map_tile
from coastal_fusion.study_models import PanelSpec, PanelData, Series, StudySpec
from tests.analysis.test_figure_plot import svg
from tests.analysis.test_figure_scenario import plan
from tests.analysis.test_study_interactions import study, _idle, _recording


@pytest.fixture(autouse=True)
def prompts(monkeypatch):
    # The fixture finalizer must always be able to close its temporary study.
    answers = []
    monkeypatch.setattr(figure_guard, "prompt", lambda editor: answers.pop(0) if answers else W.QMessageBox.Discard)
    return answers


def test_pending_changes_cancel_save_fail_then_commit(study, qtbot, tmp_path, prompts, monkeypatch):
    c = study.compose()
    _idle(qtbot, study)
    assert not c.dirty()
    c.proof.zoom(1.)
    c.inspector.fields["width"].setText("155,0")
    assert not c.dirty()
    c.inspector.fields["width"].setText("x")
    assert c.dirty()
    prompts.extend((W.QMessageBox.Cancel, W.QMessageBox.Save))
    assert not study.close() and not c.close()
    assert not study.is_closed and not c.closing and c.dirty()
    c.inspector.fields["width"].setText("159")
    c.inspector.fields["title"].setText("Sin aplicar")
    before = c.figure
    prompts.extend([W.QMessageBox.Save]*3)
    path = tmp_path / "edited.json"
    files = iter(("", str(path), str(path)))
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a, **k: (next(files), ""))
    assert not c.close() and not path.exists()
    warnings = []
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: warnings.append(a))
    path.write_text("exists")
    assert not study.close()
    assert warnings and path.read_text() == "exists" and study.composer is c
    assert c.figure == c.proof.figure == before and c.edited().title == "Sin aplicar"
    path.unlink()
    assert c.close()
    assert study.composer is None and not prompts
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["figure"]["title"] == "Sin aplicar"
    assert saved["figure"]["width"] == 159.


def test_replacement_and_undo_no_false_positives(study, qtbot, tmp_path, prompts):
    c = study.compose()
    _idle(qtbot, study)
    c.export_to(tmp_path, "same", only_recipe=True)
    _idle(qtbot, study)
    assert c.last_files and not c.dirty()
    c.inspector.fields["title"].setText("applied")
    c.apply()
    _idle(qtbot, study)
    assert c.dirty()
    c.undo.click()
    _idle(qtbot, study)
    assert not c.dirty()
    c.redo.click()
    _idle(qtbot, study)
    assert c.dirty()
    prompts.extend([W.QMessageBox.Cancel, W.QMessageBox.Discard, W.QMessageBox.Discard])
    c.restore(c.last_files[0])
    assert not c.busy and c.figure.title == "applied"
    c.restore(tmp_path/"absent.json")
    _idle(qtbot, study)
    assert c.dirty() and c.figure.title == "applied"
    c.restore(c.last_files[0])
    _idle(qtbot, study)
    assert not c.dirty() and not c.previous and not prompts


def test_cancel_after_save_dialog_preserves_pending_revision(study, qtbot, tmp_path, prompts, monkeypatch):
    c = study.compose()
    _idle(qtbot, study)
    before = c.figure
    c.inspector.fields["title"].setText("draft")
    prompts.append(W.QMessageBox.Save)
    path = tmp_path / "draft.json"
    monkeypatch.setattr(W.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    def wait_for_cancel(control, *args):
        while True:
            control.checkpoint()
            time.sleep(.005)
    monkeypatch.setattr(c.service, "proof", wait_for_cancel)
    QTimer.singleShot(50, lambda: c.findChild(W.QProgressDialog).findChild(W.QPushButton).click())
    assert not c.close()
    assert c.figure == c.proof.figure == before and c.edited().title == "draft"
    assert not path.exists() and not c.jobs.pending and c.dirty()


def test_preflight_is_local_to_this_proof(qapp):
    data = PanelData((Series("a", "TR001", "m", (0.,1.,2.), (0.,2.,3.)),))
    tile = Tile(PanelSpec(StudySpec()), (0., 2.))
    outside = replace(tile, annotations=(Annotation("vertical", 3.),))
    page = Figure((outside,), language="en", style=Publication(font_size=6.5))
    image, _ = preview(Prepared(page, (data,)), WorkControl())
    assert "outside view" in image.text("preflight") and "7 pt" in image.text("preflight")
    image, _ = preview(Prepared(Figure((tile,)), (data,)), WorkControl())
    assert not image.text("preflight")


def test_cancel_before_recording_or_application_teardown(qtbot, tmp_path, prompts):
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    pane.open_recording(_recording(tmp_path/"one.sqlite"))
    study = pane.open_study()
    _idle(qtbot, study)
    c = study.compose()
    _idle(qtbot, study)
    c.inspector.fields["title"].setText("pending")
    old = pane.reader
    prompts.extend((W.QMessageBox.Cancel, W.QMessageBox.Cancel, W.QMessageBox.Discard))
    pane.open_recording(_recording(tmp_path/"two.sqlite", "next"))
    assert pane.reader is old and not study.is_closed
    assert not pane.close() and pane.reader is old and c.dirty()
    assert pane.close() and study.is_closed and not prompts


def test_preflight_all_editors_before_disposing_any():
    class Editor:
        disposal_approved = False
        def __init__(self, answer):
            self.answer = answer
        def confirm_leave(self):
            return self.answer
    windows = [SimpleNamespace(is_closed=False, composer=Editor(answer)) for answer in (True, False)]
    assert not figure_guard.confirm_all(windows)
    assert not any(w.composer.disposal_approved for w in windows)
    windows[1].composer.answer = True
    assert figure_guard.confirm_all(windows)
    assert all(w.composer.disposal_approved for w in windows)


def test_separate_extent_targets_and_sector_geometry():
    rows = (dict(drawn=True, kind="sensor", x=1., y=1.),
            dict(drawn=True, kind="sensor", x=3., y=2.),
            dict(drawn=False, kind="sensor", x=-9000., y=-9000.),
            dict(drawn=True, kind="coverage", x=1., y=1., range_m=10000., heading_deg=0., fov_deg=60.),
            dict(drawn=True, kind="vectors", x=1., y=1., target_x=4., target_y=5.))
    spec = MapSpec(Scope("x"), 0., padding=.25, fit_layers=("sensors",))
    assert _extent(rows, spec) == (2., 1.5, 3., 1.5)
    assert _extent(rows, replace(spec, fit_layers=("coverage",), padding=0.)) == pytest.approx(
        (1., 5001., 10000., 10000.))
    assert _extent(rows, replace(spec, fit_layers=("vectors",), padding=0.)) == (2.5, 3., 3., 4.)
    assert _extent(rows, replace(spec, fit_layers=("tracks",))) is None
    with pytest.raises(ValueError):
        replace(spec, padding=-1)
    with pytest.raises(ValueError):
        replace(spec, symbol_scale=0)


def test_map_inspector_fit_group_detach_and_detail(study, qtbot):
    study.pin(.25)
    c = study.compose(study.panels[0])
    _idle(qtbot, study)
    c.inspector.fields["height"].setText("245")
    c.add_map()
    _idle(qtbot, study)
    c.inspector.fields["map_group"].setText("linked")
    for key, box in c.inspector.map_editor.layers.items():
        box.setChecked(key in ("tracks", "references"))
    c.operate("duplicate")
    _idle(qtbot, study)
    c.inspector.map_editor.padding.setText("40")
    c.fit_maps()
    _idle(qtbot, study)
    a, b = c.figure.tiles[-2:]
    assert a.map_group == b.map_group == "linked"
    assert a.map.roi == b.map.roi and b.map.padding == .4
    c.fit_maps(False)
    _idle(qtbot, study)
    assert c.figure.tiles[-2].map_group and not c.figure.tiles[-1].map_group
    c.detail_map()
    _idle(qtbot, study)
    a, b = c.figure.tiles[-2:]
    assert not b.map_group and b.map.roi[2] == a.map.roi[2]/2


def test_pinned_collisions_and_clipping_warn_without_repositioning(qapp):
    spec = MapSpec(Scope("x"), 1., layers=("sensors", "labels"), roi=(0., 0., 100., 100.),
                   pins=(("sensor/A", .5, .5), ("sensor/B", .5, .5), ("sensor/C", .5, .5)))
    rows = tuple(dict(kind="sensor", entity=key, drawn=True, x=x, y=0., name=key)
                 for x,key in [(-20., "A"), (20., "B"), (300., "C")])
    page = Prepared(Figure((map_tile(spec, "Map"),), language="en"), (Scene(None, spec.roi, rows),))
    image, _ = preview(page, WorkControl())
    assert "overlaps" in image.text("preflight") and "outside map" in image.text("preflight")
    assert page.figure.tiles[0].map.pins == spec.pins


@pytest.mark.parametrize("count", (1, 4, 1024))
def test_grouped_and_custom_context_stays_display_only(qapp, count):
    scope = Scope("set")
    series = tuple(Series(str(i), f"TR{i}", "m", (0.,1.,2.), (1., None, 2.),
                          entity=Entity(scope, "track", str(i))) for i in range(count))
    panel = PanelSpec(StudySpec(), highlighted=frozenset({"0"}))
    data = PanelData(series)
    tile = Tile(panel, (0., 2.), legend_mode="grouped")
    rect = QRectF(0,0,5000,1800)
    _, labels, _ = svg([(tile, data, rect)])
    assert "TR0" in labels
    assert labels.count("Other tracks") == (count>1)
    custom = replace(tile, legend_mode="custom", legend_groups=tuple((s.key, "Secondary") for s in series))
    _, labels, _ = svg([(custom, data, rect)])
    assert "TR0" in labels and labels.count("Secondary") == (count>1)
    assert data.series == series and all(s.y[1] is None for s in series)


def test_projected_schedule_includes_return_and_first_course_change(plan, qapp):
    sources, query, _ = plan
    config = sources[0].reader.metadata["campaign_configuration"]
    ship = config["vessels"][0]
    ship.update(initial_state=[0.,2.,0.,1.])
    config["control_events"].extend([
        dict(action="visibility", time=9., vessel_id="v", visible=False),
        dict(action="visibility", time=11., vessel_id="v", visible=True),
        dict(action="course", time=15., vessel_id="v", heading_deg=0., speed=5.),
        dict(action="course", time=16., vessel_id="v", heading_deg=0., speed=2.)])
    data = schedule(sources, query, "es", WorkControl())
    before = tuple(data.events)
    display = list(instructions(data, False))
    by_kind = {e.kind:e for e in display}
    for kind, at in (("course", 5.3), ("stop", 8.), ("disappear", 9.), ("return", 11.),
                     ("resume",15.), ("speed",16.)):
        assert by_kind["planned_"+kind].time == at
    tile = Tile(PanelSpec(query), (0., 17.), clock="simulation",
                event_times=(event_key(by_kind["planned_return"]),))
    _, text, _ = svg([(tile,data,QRectF(0,0,5300,5000))])
    assert "11 s" in text and "9 s" not in text and "15 s" not in text
    narrow = Figure((replace(tile, window=(0., 8.)),), language="en", height=200.)
    image, _ = preview(Prepared(narrow, (data,)), WorkControl())
    assert "Selected labels" in image.text("preflight")
    assert data.events == before and all(e.status == "scheduled" for e in before)
