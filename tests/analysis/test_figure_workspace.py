"""Integration through the real workspace, worker queue, proof and file actions."""
from dataclasses import replace
import json

import pytest
from PySide6 import QtWidgets as W

from coastal_fusion.figure_annotations import NoteDialog, annotate
from coastal_fusion.figure_models import Annotation, Figure, Tile, change_tile, letter, placement, validate
from coastal_fusion.figure_render import _synchronise
from coastal_fusion.study_models import PanelSpec, StudySpec
from tests.analysis.test_study_interactions import study, _idle


@pytest.fixture(autouse=True)
def discard_fixture_edits(monkeypatch):
    # These tests deliberately leave unsaved examples for the study fixture to close.
    monkeypatch.setattr("coastal_fusion.figure_guard.prompt", lambda editor: W.QMessageBox.Discard)


def applied(window, qtbot):
    _idle(qtbot, window)
    assert window.figure == window.proof.figure == window.prepared.figure, window.status.value
    assert window.edited() == window.figure, window.status.value


def test_compose_copy_link_and_reorder(study, qtbot):
    originals = [(p.spec, p.data, p.chart.time_range) for p in study.panels]
    study.compose_btn.click()
    c = study.composer
    applied(c, qtbot)
    assert len(c.figure.tiles) == 3
    assert len({(box.left(), box.right()) for box in c.proof.boxes}) == 1
    editor = c.inspector
    editor.fields["title"].setText("Resultados")
    editor.fields["start"].setText("0,25")
    editor.fields["end"].setText("1,125")
    editor.fields["height"].setText("220")
    c.apply_btn.click()
    applied(c, qtbot)
    assert {t.window for t in c.figure.tiles} == {(.25, 1.125)}
    assert c.figure.title == "Resultados"
    c.operate("duplicate")
    applied(c, qtbot)
    assert len(c.figure.tiles) == 4 and c.index == 1
    c.operate("down")
    applied(c, qtbot)
    assert c.index == 2 and c.figure.tiles[2] == c.figure.tiles[0]
    c.operate("remove")
    applied(c, qtbot)
    c.undo.click()
    applied(c, qtbot)
    assert len(c.figure.tiles) == 4
    c.redo.click()
    applied(c, qtbot)
    assert len(c.figure.tiles) == 3
    assert originals == [(p.spec, p.data, p.chart.time_range) for p in study.panels]
    before = c.figure
    c.proof.zoom(1)
    c.proof.adjust(1.25)
    c.side.click()
    assert c.figure is before and not editor.isVisible() and c.proof.factor == 1.25


def test_panel_action_append_and_reopen_in_fresh_composer(study, qtbot, tmp_path):
    c = study.compose(study.panels[0])
    applied(c, qtbot)
    c.inspector.fields["height"].setText("132")
    study.compose(study.panels[1])
    applied(c, qtbot)
    assert len(c.figure.tiles) == 2
    recipe = tmp_path / "figure.json"
    c.export_to(tmp_path, "figure", only_recipe=True)
    applied(c, qtbot)
    assert c.last_files == (recipe,)
    saved = recipe.read_bytes()
    assert json.loads(saved)["figure"]["formats"] == ["pdf","svg","png","csv"]
    c.export_to(tmp_path, "figure")
    assert not c.last_files and recipe.read_bytes() == saved and not (tmp_path/"figure.pdf").exists()
    figure, proof = c.figure, c.proof.image
    c.close()
    assert study.composer is None
    other = study.compose(study.panels[2])
    applied(other, qtbot)
    other.restore(recipe)
    applied(other, qtbot)
    assert other.figure == figure and other.proof.image == proof
    other.restore(recipe, replace(other.figure, height=280))
    applied(other, qtbot)
    assert len(other.figure.tiles) == 4
    assert other.figure.tiles[0].x_group != other.figure.tiles[2].x_group


def test_bad_proof_never_exports_previous_revision(study, qtbot, tmp_path):
    c = study.compose()
    applied(c, qtbot)
    original = c.proof.figure
    c.inspector.fields["margin"].setText("800")
    c.apply_btn.click()
    _idle(qtbot, c)
    assert c.proof.figure == original and c.figure != original
    c.export_to(tmp_path, "bad")
    assert not c.last_files and not c.busy and not list(tmp_path.glob("bad.*"))
    c.undo.click()
    applied(c, qtbot)
    c.inspector.fields["decimals"].setText("-1")
    assert c.edited() is None
    c.inspector.fields["decimals"].setText("5")
    c.inspector.fields["width"].setText("200")
    c.apply_btn.click()
    c.cancel()
    assert not c.busy and not c.jobs.pending
    c.apply_btn.click()
    applied(c, qtbot)
    assert c.figure.width == 200 and c.proof.figure.width == 200


def test_notes_validate_sample_and_share_only_linked_time(study, qtbot):
    c = study.compose()
    applied(c, qtbot)
    dialog = NoteDialog(c, c.prepared, 0)
    dialog.kind.setCurrentIndex(dialog.kind.findData("sample"))
    s = dialog.curves[0]
    dialog.fields["x"].setText(str(s.x[0]))
    dialog.locked.setChecked(True)
    dialog.confirm()
    assert dialog.result() == W.QDialog.Accepted
    assert dialog.note.series == s.key and dialog.note.y == s.y[0] and dialog.note.locked
    fig = annotate(c.figure, 0, dialog.note)
    assert not fig.tiles[1].annotations
    line = Annotation("vertical", .5)
    shared = annotate(fig, 1, line, linked=True)
    assert all(line in t.annotations for t in shared.tiles)
    c.show_figure(shared)
    applied(c, qtbot)
    c.show_figure(annotate(fig, 0, replace(dialog.note, y=12.34), dialog.note))
    _idle(qtbot, c)
    assert c.proof.figure == shared and c.figure != shared


def test_layout_units_and_physical_ranges(study, qtbot):
    c = study.compose()
    applied(c, qtbot)
    a, b, d = c.figure.tiles
    with pytest.raises(ValueError):
        list(_synchronise([replace(t, y_group="1") for t in (a,b,d)], c.prepared.data,"es"))
    panel = replace(a, y_group="1")
    peer = replace(panel, panel=replace(panel.panel, style=replace(panel.panel.style, y_range=(-3.,5.))))
    same = list(_synchronise((panel,peer), (c.prepared.data[0],)*2, "en"))
    assert same[0].panel.style.y_range == same[1].panel.style.y_range
    assert same[0].panel.style.y_range[0] <= -3
    assert panel.panel.style.y_range is None
    fig = replace(c.figure, tiles=(replace(a,span=2),b,d), columns=2, rows=(1.,2.),widths=(3.,1.))
    assert placement(fig) == ([(0,0,2),(1,0,1),(1,1,1)], 2, 2)
    validate(fig)
    with pytest.raises(ValueError):
        validate(replace(fig, rows=(1.,)))
    assert [letter(i) for i in (0,25,26,701,702)] == ["(a)","(z)","(aa)","(zz)","(aaa)"]


def test_group_scales_from_editor_and_undo(study, qtbot):
    c = study.compose(study.panels[0])
    applied(c, qtbot)
    c.inspector.fields["height"].setText("150")
    c.operate("duplicate")
    applied(c, qtbot)
    c.inspector.link_peers.trigger()
    applied(c, qtbot)
    group = c.figure.tiles[0].y_group
    assert group and c.inspector.fields["y_group"].text() == group == c.figure.tiles[1].y_group
    c.inspector.scale_actions.menu().actions()[-1].trigger()
    applied(c, qtbot)
    assert all(not tile.y_group for tile in c.figure.tiles)
    c.undo.click()
    applied(c, qtbot)
    assert all(tile.y_group == group for tile in c.figure.tiles)


def test_unlinked_edits_keep_query_interval():
    panel = PanelSpec(StudySpec(start=0., end=30.))
    tile = Tile(panel, (3., 12.))
    fig = Figure((tile,tile))
    changed = change_tile(fig, 0, replace(tile, window=(4., 7.)))
    assert changed.tiles[1] == tile and changed.tiles[0].panel == panel
    assert changed.tiles[0].window == (4.,7.)


def test_map_requires_a_real_instant_and_recovers_in_place(study, qtbot):
    study.pin(.12345)
    c = study.compose(study.panels[0])
    applied(c, qtbot)
    c.inspector.fields["height"].setText("180")
    c.inspector.map_btn.click()
    _idle(qtbot, study)
    assert c.figure.tiles[-1].map is not None
    assert c.figure != c.proof.figure
    editor = c.inspector.map_editor
    editor.time.setText("0,25")
    for key, box in editor.layers.items():
        box.setChecked(key in ("tracks", "references", "north", "scale"))
    c.apply_btn.click()
    applied(c, qtbot)
    assert c.figure.tiles[-1].map.time == .25
    assert c.figure.tiles[-1].map.roi
    c.inspector.fields["map_group"].setText("link")
    c.operate("duplicate")
    applied(c, qtbot)
    c.pan(2, .1, -.2, 1.15)
    applied(c, qtbot)
    assert c.figure.tiles[1].map == c.figure.tiles[-1].map


def test_unavailable_schedule_can_be_removed(study, qtbot, monkeypatch):
    c = study.compose(study.panels[0])
    applied(c, qtbot)
    monkeypatch.setattr(W.QInputDialog, "getItem", lambda *args: (args[3][0], True))
    c.add_schedule()
    _idle(qtbot, study)
    assert c.figure.tiles[-1].panel.query.metric == "schedule"
    assert c.figure != c.proof.figure
    c.operate("remove")
    applied(c, qtbot)
    assert len(c.figure.tiles) == 1
    assert not c.inspector.clock.model().item(c.inspector.clock.findData("observation")).isEnabled()


def test_open_from_analysis_without_loading_playback(study, qtbot, tmp_path, monkeypatch):
    from coastal_fusion.analysis_panel import AnalysisPane
    c = study.compose()
    applied(c, qtbot)
    c.export_to(tmp_path, "detached", only_recipe=True)
    applied(c, qtbot)
    first, = c.last_files
    fig = c.figure
    c.close()
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *args: (str(first), ""))
    pane.recipe_button.click()
    container = pane.recipe_study
    other = container.composer
    applied(other, qtbot)
    assert other.isVisible() and other.figure == fig and pane.recording_source is None
    assert container.jobs.session.sources == () and other.service.external
    other.close()
    qtbot.waitUntil(lambda: container.is_closed)
    pane.close()
