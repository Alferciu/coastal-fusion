"""Revisions, publication checks and app-level controls on an immutable fixture."""
from dataclasses import replace
from time import monotonic, sleep

import numpy as np
import pytest
from PySide6 import QtWidgets as W
from PySide6.QtCore import QRectF, QTimer

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.campaign_plot import _stack_groups
from coastal_fusion.campaign_view import View
from coastal_fusion.figure_models import Figure, Prepared, Publication, Tile, placement
from coastal_fusion.figure_plot_marks import Ink, _steps
from coastal_fusion.figure_render import preview
from coastal_fusion.figure_service import materialize
from coastal_fusion.i18n import language, set_language, translate_widget_tree
from coastal_fusion.rc_figure import FigurePage, _height
from coastal_fusion.study_jobs import StudyJobs
from coastal_fusion.study_models import CurveStyle, PanelData, PanelSpec, Series, StudySpec
from tests.analysis.test_campaign_panels import batch, fonts, panel
from tests.analysis.test_figure_plot import svg


@pytest.fixture
def page(qapp, batch):
    host = W.QWidget()
    jobs = StudyJobs(host)
    jobs.session.sources = (batch,)
    editor = FigurePage(jobs)
    editor.resize(1280, 780)
    editor.show()

    def finish():
        until = monotonic()+20
        while editor.busy and monotonic()<until:
            qapp.processEvents()
            sleep(.01)
        qapp.processEvents()
        assert not editor.busy, editor.status.value

    try:
        yield editor,finish
    finally:
        editor.dispose()
        jobs.shutdown()
        editor.close()


def test_composition_round_trip_and_conflicts(page, batch, tmp_path):
    editor, finish = page
    tile = panel(batch, "time")
    editor.set_time_format("s")
    assert editor.set_document((tile,), (("time", "Time"),))
    finish()
    assert editor.publish.isEnabled(), editor.status.value
    assert editor.figure.tiles[0].time_format == "s"
    requested = []
    editor.addRequested.connect(requested.append)
    editor.add_menu.actions()[0].menu().actions()[0].trigger()
    assert requested == ["time"]
    editor.append_document((replace(tile,title="Second"),))
    finish()
    assert editor.dirty()
    editor.move(1,-1)
    assert editor.included.selected() == (1,0)
    assert editor.figure.tiles[0].title == "Second"
    editor.included.set_selected(())
    finish()
    assert not editor.publish.isEnabled()
    assert not editor.export_to(tmp_path, "empty")
    editor.included.set_selected((1,))
    editor.theme.setCurrentIndex(1)
    editor.format.setCurrentIndex(editor.format.findData("svg"))
    editor.csv.setChecked(True)
    finish()
    assert editor.figure.style.dark and len(editor.figure.tiles)==1
    assert editor.export_to(tmp_path, "chart"),editor.status.value
    finish()
    assert {p.suffix for p in editor.last_files} == {".svg",".csv",".json"}
    assert not editor.dirty()
    recipe = tmp_path/"chart.json"
    data = recipe.read_bytes()
    assert not editor.export_to(tmp_path, "chart")
    assert data == recipe.read_bytes()
    original = editor.figure
    assert editor.restore(recipe)
    finish()
    assert editor.figure == original == editor.prepared.figure
    editor.store.setChecked(False)
    assert editor.export_to(tmp_path, "standalone")
    finish()
    assert {p.suffix for p in editor.last_files} == {".svg",".csv"}
    editor.title.setText("X"*500)
    editor.title.editingFinished.emit()
    finish()
    assert not editor.publish.isEnabled()
    assert not editor.export_to(tmp_path, "bad")
    assert not list(tmp_path.glob("bad.*"))


def test_relocated_campaign_figure_only_requests_its_manifest(page,batch,tmp_path,monkeypatch):
    editor,finish = page
    assert editor.set_document((panel(batch,"time"),))
    finish()
    assert editor.export_to(tmp_path,"original",only_recipe=True)
    finish()
    moved = tmp_path/"elsewhere"/"moved.json"
    moved.parent.mkdir()
    moved.write_bytes((tmp_path/"original.json").read_bytes())
    prompts = []
    def select(_parent,_title,_folder,pattern):
        prompts.append(pattern)
        if len(prompts)>1:
            return "",""
        return str(tmp_path/"seed"/"campaign-summary.json"),""
    monkeypatch.setattr(W.QMessageBox,"question",lambda *_:W.QMessageBox.Yes)
    monkeypatch.setattr(W.QFileDialog,"getOpenFileName",select)
    assert editor.restore(moved)
    finish()
    assert len(prompts)==1 and "campaign-summary.json" in prompts[0]
    assert editor.directory==moved.parent and editor.prepared


def test_save_navigation_and_pending_changes(page, batch, tmp_path, monkeypatch):
    editor, finish = page
    assert editor.save_btn.isVisible() and not editor.save_btn.isEnabled() and editor.save_btn.toolTip()
    tile = panel(batch, "time")
    assert editor.set_document((tile, replace(tile, title="Another")))
    finish()
    for i in (1,0,1):
        editor.target.setCurrentIndex(i)
    editor.maximise.click()
    assert editor.save_btn.isVisible() and editor.save_btn.isEnabled()
    editor.maximise.click()
    assert not editor.dirty() and editor.confirm_leave()
    editor.title.setText("Edited")
    editor.title.setModified(True)
    assert editor.dirty()
    def choose(action):
        def click():
            dialog = W.QApplication.activeModalWidget()
            dialog.button(action).click()
        QTimer.singleShot(0,click)
        return editor.confirm_leave()
    assert not choose(W.QMessageBox.Cancel)
    finish()
    assert editor.dirty() and editor.figure.tiles[1].title == "Edited"
    monkeypatch.setattr(W.QFileDialog,"getSaveFileName",lambda *a,**kw: ("",""))
    assert not choose(W.QMessageBox.Save) and editor.dirty()
    dest = tmp_path / "edit.json"
    monkeypatch.setattr(W.QFileDialog,"getSaveFileName",lambda *a,**kw: (str(dest),""))
    assert choose(W.QMessageBox.Save)
    assert dest.is_file() and not editor.dirty()
    editor.theme.setCurrentIndex(1)
    finish()
    assert editor.dirty() and choose(W.QMessageBox.Discard)
    monkeypatch.setattr(W.QFileDialog,"getOpenFileName",lambda *a,**kw: (str(dest),""))
    QTimer.singleShot(0,lambda: W.QApplication.activeModalWidget().button(W.QMessageBox.Discard).click())
    editor.open_btn.click()
    finish()
    assert not editor.dirty() and editor.figure.tiles[1].title == "Edited"
    assert not editor.figure.style.dark


def test_full_rows_and_locale_keep_publication(page,batch):
    editor, finish = page
    tile = panel(batch, "time")
    doc = Figure((tile,tile,tile), columns=2, width=270, height=198, rows=(1.,1.4),
                 widths=(1.1,1.), formats=("pdf",))
    prepared = materialize(doc,(batch,),WorkControl())
    editor.set_document(prepared)
    finish()
    assert editor.publish.isEnabled(),editor.status.value
    editor.layout_target.setCurrentIndex(2)
    editor.full_row.setChecked(True)
    finish()
    assert editor.target.currentIndex() == 2
    assert placement(editor.figure)[0] == [(0,0,1),(0,1,1),(1,0,2)]
    assert editor.figure.widths == doc.widths and editor.figure.rows == doc.rows
    assert editor.publish.isEnabled(), editor.status.value
    assert not editor.groups["titles"].isExpanded() and not editor.groups["typography"].isExpanded()
    editor.subtitle.setText("Subtítulo")
    editor.subtitle.editingFinished.emit()
    editor.font_size.setValue(7.6)
    editor.row_index.setCurrentIndex(1)
    editor.row_weight.setValue(1.35)
    editor.row_index.setCurrentIndex(0)
    editor.row_weight.setValue(.88)
    finish()
    assert editor.figure.subtitle == "Subtítulo" and editor.figure.style.font_size == 7.6
    assert editor.figure.rows == (.88,1.35)
    assert editor.publish.isEnabled(), editor.status.value
    original = editor.figure
    before = language()
    editor.title.setText("TR001")
    editor.title.setModified(True)
    try:
        for locale, button, option in (("en_GB","Export PDF…","Dark"),("es_ES","Exportar PDF…","Oscuro")):
            set_language(locale, persist=False)
            editor.retranslate(locale)
            translate_widget_tree(editor)
            assert editor.publish.text() == button
            assert option.lower() in editor.theme.itemText(1).lower()
            assert editor.title.text()=="TR001" and editor.title.isModified()
            assert editor.figure == original
    finally:
        set_language(before,persist=False)


def test_linked_map_frames_preserve_instants_and_separate_windows(page,batch,monkeypatch):
    from coastal_fusion.figure_service import map_tile
    from coastal_fusion.figure_map import MapSpec
    editor, _ = page
    monkeypatch.setattr(editor, "_refresh", lambda:None)
    scope = batch.info.scopes[0]
    a = map_tile(MapSpec(scope,1.,roi=(1.,2.,120.,160.)),group="A")
    b = map_tile(MapSpec(scope,2.,roi=(4.,7.,35.,36.)))
    g = replace(panel(batch,"time"),x_group="common")
    h = replace(g,x_group="")
    i = replace(g,x_group="transient",window=(1.,2.))
    editor.set_document(Figure((a,b,g,h,i)))
    editor.axis_target.setCurrentIndex(1)
    editor.map_group.setText("A")
    editor.map_group.editingFinished.emit()
    editor.pan(0,.01,.01,1.25)
    assert editor.figure.tiles[0].map.roi == editor.figure.tiles[1].map.roi != a.map.roi
    assert editor.figure.tiles[1].map.time == b.map.time
    editor.axis_target.setCurrentIndex(3)
    editor.x_group.setText("common")
    editor.x_group.editingFinished.emit()
    assert editor.figure.tiles[3].x_group=="common"
    editor.axis_target.setCurrentIndex(4)
    editor.x_group.setText("common")
    editor.x_group.editingFinished.emit()
    assert editor.x_group.text()=="transient" and editor.figure.tiles[4]==i


def test_stepped_counts_never_bridge_absences(qapp):
    t = np.array([0.,1.,2.,3.,5.,6.,7.])
    mask = np.array([True,True,False,True,True,True,False])
    assert list(_steps(t, mask, 1.)) == [(0,2),(3,4),(4,6)]
    s = Series("n","n","count",tuple(t),(3.,1.,None,2.,0.,1.,None),
               kind="count",connect=False,step_period=1.)
    tile = Tile(PanelSpec(StudySpec("contributors")), (0.,7.), legend="none")
    _,_,tree = svg([(tile,PanelData((s,),unit="count"),QRectF(0,0,4200,1600))])
    # Grid and tick marks are two-point polylines, the two steps have three vertices.
    lines = [p for p in tree.findall(".//{*}polyline") if len(p.attrib["points"].split()) > 2]
    assert len(lines)==2
    for line in lines:
        coords = [tuple(map(float,p.split(","))) for p in line.attrib["points"].split()]
        assert len(coords)==3 and coords[0][1]==coords[1][1] and coords[1][0]==coords[2][0]
    assert s.y == (3.,1.,None,2.,0.,1.,None)


def test_long_legend_blocked_and_not_abbreviated(qapp):
    s = Series("n","series"*500,"m",(0.,1.),(1.,2.))
    tile = Tile(PanelSpec(StudySpec()),(0.,1.))
    doc = Prepared(Figure((tile,),language="en"),(PanelData((s,),unit="m"),))
    image,_=preview(doc,WorkControl())
    assert "Legend entries" in image.text("conflicts")
    with pytest.raises(ValueError,match="Legend entries"):
        svg([(tile,doc.data[0],QRectF(0,0,4800,1800))])
    style=CurveStyle("#47dfc7",1.9,"solid","none")
    assert Ink(Publication(),"en").trace(tile.panel,s,0,1,style).color=="#0067a1"
    assert Ink(Publication(dark=True),"en").trace(tile.panel,s,0,1,style).color==style.color


def test_stack_conditions_have_separate_captions():
    columns = [("base","available-0.7"),("base","cycles-2"),("delay","immediate"),("delay","custom")]
    labels, groups = _stack_groups(columns, View(aliases=(("custom","Manual"),)),False)
    assert list(labels.values()) == ["G","2 s","I","Manual"]
    assert [(a,b) for a,b,name in groups] == [(0,2),(2,4)]
    assert _height(Figure((Tile(PanelSpec(StudySpec("schedule")),(0.,1.)),))) >= 191.
