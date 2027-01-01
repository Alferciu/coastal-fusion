"""Integrated campaign views using a small, closed test archive. No replay."""
from dataclasses import replace
from statistics import median
from time import monotonic,sleep

import pytest
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtTest import QTest

from coastal_fusion import i18n
from coastal_fusion.campaign_view import question
from coastal_fusion.figure_service import FigureService
from coastal_fusion.rc_campaign import CampaignWorkspace
from coastal_fusion.rc_campaign_controls import choose
from coastal_fusion.rc_campaign_data import Draft,seconds,stamp
from coastal_fusion.rc_campaign_plot import _runs
from coastal_fusion.study_jobs import StudyJobs
from coastal_fusion.study_models import Series
from tests.batch_statistics_factory import write_example_batch


def settled(page,application):
    start = monotonic()
    while page.busy:
        application.processEvents()
        sleep(.01)
        assert monotonic()-start<20
    for _ in range(5):
        application.processEvents()
    assert not page.error_text, page.error_text
    assert page.prepared


@pytest.fixture
def workspace(qapp,tmp_path,monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR",str(tmp_path/"analysis"))
    series,_ = write_example_batch(tmp_path/"seed",include_immediate=True)
    owner = W.QWidget()
    jobs = StudyJobs(owner)
    service = FigureService(jobs.session)
    page = CampaignWorkspace(jobs,service,"es")
    page.resize(1400,800)
    page.show()
    try:
        page.load((series,))
        settled(page,qapp)
        yield page
    finally:
        page.shutdown()
        jobs.pool.submit(service.close)
        jobs.shutdown()
        page.close()
        page.deleteLater()


def test_selection_inspection_and_display_only(workspace,qapp):
    page = workspace
    ed = page.controls
    assert len(page.prepared.data)==1
    assert len(page.prepared.data[0].series)==2
    assert ed.uncertainty.currentData()=="none"
    for which in ("condition","variant"):
        assert ed.selectors[which].isExpanded()
    ed.selectors["condition"].set_selected(page.catalogue.items["condition"])
    ed.selectors["seed"].set_selected([6017,6018])
    ed.start.setText("00:00")
    ed.end.setText("00:04")
    assert page.pending
    previous = page.prepared
    ed.selectors["variant"].set_selected([])
    assert not page.apply.isEnabled() and page.prepared is previous
    ed.selectors["variant"].set_selected(["cycles-1","available-0.52"])
    choose(ed.uncertainty,"band")
    ed.individuals.setChecked(True)
    page.apply.click()
    settled(page,qapp)
    assert not page.pending
    doc = page.prepared
    assert len(doc.data)==2
    assert all(len(question(t)[0].scopes)==4 for t in doc.figure.tiles)
    assert len({t.x_group for t in doc.figure.tiles})==1
    assert len({t.y_group for t in doc.figure.tiles})==1
    values = doc.data[0].series
    assert {s.kind for s in values}=={"mean","band","individual"}
    assert values[0].y[-1] is None
    assert values[0].y[0]==pytest.approx(10.5)
    assert doc.data[0].rows[0]["n"]==2
    assert any("6017" in s.label for s in values)
    panel = page.current
    page.toggle_series(panel)
    qapp.processEvents()
    page.visible.set_selected(["cycles-1"])
    page.stars.set_selected(["cycles-1"])
    assert "available-0.52" in panel.ctx.hidden and panel.ctx.stars=={"cycles-1"}
    assert page.prepared is doc and not page.pending
    page.toggle_series(panel)
    settled(page,qapp)
    page.grab()
    expected = [(p.geometry(),p.area) for p in panel.charts]
    assert len({p.area.getRect() for p in panel.charts})==1
    plot = panel.charts[0]
    for i in range(45):
        pt = C.QPointF(plot.area.left()+plot.area.width()*i/44,plot.area.center().y())
        event = G.QMouseEvent(C.QEvent.MouseMove,pt,pt,C.Qt.NoButton,C.Qt.NoButton,C.Qt.NoModifier)
        W.QApplication.sendEvent(plot,event)
        qapp.processEvents()
        assert [(p.geometry(),p.area) for p in panel.charts]==expected
    page.set_time_format("s")
    assert ed.end.text()=="4" and not page.pending
    assert all(tile.time_format=="s" for tile in page.prepared.figure.tiles)
    assert all(a is b for a,b in zip(page.prepared.data,doc.data))


def test_add_reorder_cancel_and_retranslate(workspace,qapp):
    page = workspace
    old = page.current
    page.controls.selectors["seed"].set_selected([6019])
    page.add("box")
    assert len(page.controls.selectors["seed"].selected())==3
    page.stop()
    assert page.controls.selectors["seed"].selected()==(6019,)
    assert page.pending and len(page.panels)==1
    added = []
    page.added.connect(added.append)
    page.add("paired")
    assert page.controls.pair_ci.isChecked()
    assert page.controls.baseline.currentData() not in page.controls.selectors["variant"].model.rows
    page.calculate()
    settled(page,qapp)
    assert len(added)==1 and len(page.panels)==2
    second = page.current
    assert second.ctx.spec.baseline=="immediate"
    assert len(second.ctx.spec.scopes)==9
    page.move_panel(second,-1)
    assert page.panels[0] is second
    page.maximise(second)
    assert old.isHidden()
    page.maximise(second)
    page.select(old)
    assert page.pending and page.controls.family.currentData()=="time"
    page.controls.selectors["condition"].setExpanded(False)
    i18n.set_language("en_GB",persist=False)
    page.retranslate("en")
    qapp.processEvents()
    assert page.controls.selectors["seed"].selected()==(6019,)
    assert not page.controls.selectors["condition"].isExpanded()
    assert page.pending and page.prepared.figure.language=="en"
    assert "Mean GOSPA" in page.current.ctx.title
    assert "Available groups" in page.current.ctx.legend["available-0.52"]
    assert page.current.ctx.document.data[0].result is old.ctx.document.data[0].result
    page.current.fold()
    assert page.current.folded
    page.remove(page.current)
    assert len(page.panels)==1 and not page.pending
    page.remove(page.current)
    assert page.prepared is None


def test_categorical_views_and_scientific_support(workspace,qapp):
    page = workspace
    ed = page.controls
    for which in ("variant","condition"):
        ed.selectors[which].set_selected(page.catalogue.items[which])
    for key in ("box","stack","aoi","availability","paired"):
        page.configure(key)
        if key=="aoi":
            choose(ed.uncertainty,"std")
        page.calculate()
        settled(page,qapp)
        assert not page.grab().isNull()
        doc = page.prepared
        assert all(r["n"]==3 for data in doc.data for r in data.rows)
        if key=="box":
            assert len(doc.data)==1 and len(doc.data[0].rows)==12
            for row in doc.data[0].rows:
                data = [s["value"] for s in doc.data[0].samples if s["group"]==row["group"]]
                assert row["median"]==median(data)
        elif key=="stack":
            assert len(doc.data)==2 and len({t.y_group for t in doc.figure.tiles})==1
            ed.selectors["component"].set_selected(["missed"])
            page.calculate()
            settled(page,qapp)
            assert all(r["metric"]=="missed" for d in page.prepared.data for r in d.rows)
            assert page.prepared.figure.title.startswith("Componentes seleccionados")
            assert "G = Grupos disponibles" in page.prepared.figure.title
        elif key=="aoi":
            assert page.current.ctx.view.uncertainty=="std"
            ed.selectors["attribute"].set_selected(page.catalogue.items["attribute"])
            page.calculate()
            settled(page,qapp)
            for chart in page.current.charts:
                chart.grab()
                assert chart.hits
        elif key=="availability":
            assert page.current.ctx.unit=="%" and doc.data[0].unit=="fraction"
        else:
            assert len(doc.data)==1 and len(doc.data[0].rows)==10
            assert all(r["variant"]!=r["baseline"] for r in doc.data[0].rows)


def test_real_campaign_navigation(workspace,qapp):
    page = workspace
    page.set_linked(True)
    original_panel = page.current
    page.add("time")
    QTest.mouseClick(page.controls.selectors["condition"].mark,C.Qt.LeftButton)
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    settled(page,qapp)
    panel = page.current
    QTest.mouseClick(panel.max_button,C.Qt.LeftButton)
    settled(page,qapp)
    page.grab()
    assert len(panel.charts)>1 and page.maximised is panel
    plot = panel.charts[0]
    original = panel.ctx.window
    geometry = [(p.geometry(),p.area) for p in panel.charts]
    middle = plot.area.center().toPoint()
    wheel = G.QWheelEvent(middle,plot.mapToGlobal(middle),C.QPoint(),C.QPoint(0,120),
                         C.Qt.NoButton,C.Qt.NoModifier,C.Qt.NoScrollPhase,False)
    W.QApplication.sendEvent(plot,wheel)
    qapp.processEvents()
    assert panel.ctx.window[0]>original[0]
    zoom = panel.ctx.window
    assert original_panel.ctx.window==zoom
    end = middle+C.QPoint(50,0)
    QTest.mousePress(plot,C.Qt.LeftButton,pos=middle)
    QTest.mouseMove(plot,end)
    QTest.mouseRelease(plot,C.Qt.LeftButton,pos=end)
    assert panel.ctx.window[0]<zoom[0]
    QTest.mouseDClick(plot,C.Qt.LeftButton,pos=middle)
    assert panel.ctx.window==pytest.approx(original)
    s = next(s for s in plot.facet.tables[0].series if s.kind=="mean")
    def point(i):
        return C.QPoint(round(plot._x(s.x[i])),round(plot._y(s.y[i])))
    QTest.mouseClick(plot,C.Qt.LeftButton,pos=point(1))
    assert all(p.cursor==s.x[1] for p in panel.charts)
    assert original_panel.charts[0].cursor==s.x[1]
    assert panel.ctx.number(s.y[1]) in page.status.value
    QTest.mouseMove(plot,point(2))
    assert plot.cursor==s.x[2] and panel.ctx.number(s.y[2]) in page.status.value
    W.QApplication.sendEvent(plot,C.QEvent(C.QEvent.Leave))
    assert plot.cursor==s.x[1] and panel.ctx.number(s.y[1]) in page.status.value
    W.QApplication.sendEvent(plot,wheel)
    page.adjust()
    page.grab()
    assert panel.ctx.window==original
    assert [(p.geometry(),p.area) for p in panel.charts]==geometry
    page.set_linked(False)
    W.QApplication.sendEvent(plot,wheel)
    assert original_panel.ctx.window==original!=panel.ctx.window


def test_campaign_with_preserved_states(workspace,qapp,tmp_path):
    from coastal_fusion.compact_source import write_compact
    from tests.analysis.test_compact_source import _fixture
    page = workspace
    folder = tmp_path/"states"
    folder.mkdir()
    for seed in (9,10):
        sqlite = tmp_path/f"{seed}.sqlite"
        _,pairs = _fixture(sqlite,seed=seed)
        write_compact(sqlite,folder/f"{seed}.cfc","base",continuity=pairs)
    page.load([folder],archive=True)
    settled(page,qapp)
    assert page.catalogue.states
    ed = page.controls
    assert page.configure("cut")
    assert ed.cuts.selected()==(50.,75.,100.,150.,200.)
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    settled(page,qapp)
    assert page.current.ctx.family=="cut"
    page.add("subset")
    assert ed.kind.currentData()=="subset"
    assert tuple(ed.kind.itemData(i) for i in range(ed.kind.count()))==page.catalogue.kinds
    split = ed.kind.findData("object")
    assert ed.kind.itemDelegate().starts=={ed.kind.findData("aoi"),split}
    QTest.keyClick(ed.kind,C.Qt.Key_Up)
    assert ed.kind.currentData()=="object"
    QTest.keyClick(ed.kind,C.Qt.Key_Up)
    assert ed.kind.currentData()=="contributors"
    QTest.keyClick(ed.kind,C.Qt.Key_Down)
    QTest.keyClick(ed.kind,C.Qt.Key_Down)
    assert ed.kind.currentData()=="subset"
    assert ed.selectors["object"].selected()==("boat",) and page.apply.isEnabled()
    QTest.mouseClick(ed.selectors["object"].unmark,C.Qt.LeftButton)
    assert not page.apply.isEnabled() and page.notice.value
    QTest.mouseClick(ed.selectors["object"].mark,C.Qt.LeftButton)
    assert ed.original.isChecked() and ed.exclusion.isChecked()
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    settled(page,qapp)
    assert tuple(question(t)[0].mode for t in page.prepared.figure.tiles)==("sensitivity","original")
    assert not page.prepared.figure.style.shared_legend
    assert page.panels[0].legend is not page.panels[1].legend
    page.remove(page.panels[0])
    assert page.configure("object")
    QTest.mouseClick(ed.contributions.mark,C.Qt.LeftButton)
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    settled(page,qapp)
    assert len(page.prepared.data)==3
    assert page.configure("contributors")
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    settled(page,qapp)
    assert page.current.ctx.spec.population=="track"


def test_campaign_selection_keeps_exclusion_recipe(workspace):
    cat = workspace.catalogue
    names = dict(a="Mercante fondeado",b="Lancha de servicio",c="Auxiliar",d="Pesquero",e="Otro")
    cat = replace(cat,states=True,items={**cat.items,"object":names})
    draft = replace(workspace.current.ctx.draft,kind="object",mode="subset")
    def build(keys,**overrides):
        edited = replace(draft,selections={**draft.selections,"object":tuple(keys)},**overrides)
        return edited.build(cat,"es","s","group")
    for selected,suffix in (("bcde","sin mercante fondeado"),("acde","sin lancha de servicio"),
                            ("abc","(3 de 5 objetos)"),("a","mercante fondeado")):
        original,subset = build(selected).tiles
        assert suffix in subset.title.lower()
        spec = question(subset)[0]
        assert spec.mode=="subset" and spec.exclude
        assert set(spec.entities)==set(names)-set(selected)
        assert not question(original)[0].entities
        assert len(build(selected,original=False).tiles)==1
        assert question(build(selected,exclusion=False).tiles[0])[0].mode=="original"
    for only in (False,True):
        tiles = build(names,original=only).tiles
        assert len(tiles)==1 and question(tiles[0])[0].mode=="original"
    with pytest.raises(ValueError,match="al menos un objeto"):
        build("")


def test_unavailable_and_single_recording(workspace,qapp,tmp_path):
    page = workspace
    assert {"cut","subset"}<=set(page.unavailable)
    assert not page.configure("cut")
    old = page.prepared
    redirected,failed = [],[]
    page.singleRecording.connect(redirected.append)
    page.failed.connect(failed.append)
    folder = tmp_path/"folder"
    folder.mkdir()
    page.load([folder])
    while page.busy:
        QTest.qWait(5)
    assert failed and page.prepared is old
    path = folder/"example.sqlite"
    path.touch()
    page.load([folder])
    settled(page,qapp)
    assert redirected==[str(path.resolve())]
    assert page.prepared is old


def test_series_button_and_information(workspace,qapp):
    page = workspace
    panel = page.current
    series = panel.series_button
    start = series.mapTo(page,C.QPoint())
    QTest.mouseClick(series,C.Qt.LeftButton)
    settled(page,qapp)
    assert page.series.isVisible() and series.mapTo(page,C.QPoint())==start
    assert not page.area.horizontalScrollBar().isVisible()
    QTest.mouseClick(series,C.Qt.LeftButton)
    page.details(panel)
    info = page.center.currentWidget()
    model = info.findChild(W.QTableView).model()
    assert not set(model.keys).intersection(("source","support_sha256","group","execution"))
    assert not info.findChildren(W.QComboBox)[-1].model().item(2).isEnabled()


def test_campaign_presets_and_cancel(workspace,qapp):
    page = workspace
    c = page.controls
    assert page.cancel.height()==page.apply.height()
    QTest.mouseClick(c.selectors["seed"].header,C.Qt.LeftButton)
    QTest.mouseClick(c.selectors["seed"].unmark,C.Qt.LeftButton)
    view = c.selectors["seed"].view
    QTest.mouseClick(view.viewport(),C.Qt.LeftButton,pos=view.visualRect(view.model().index(0,0)).center())
    assert c.selectors["seed"].selected()==(6017,)
    assert not c.uncertainty.isEnabled()
    assert not c.family.model().item(c.family.findData("box")).isEnabled()
    QTest.mouseClick(page.cancel,C.Qt.LeftButton)
    assert not page.pending and len(c.selectors["seed"].selected())==3
    for key in ("omissions","false_tracks","contributors","aoi_time","aoi_box","aoi_mean","mean"):
        assert page.configure(key)
        assert c.snapshot().uncertainty=="none"
        assert page.apply.isEnabled()
        QTest.mouseClick(page.apply,C.Qt.LeftButton)
        settled(page,qapp)
        assert page.current.ctx.spec.metrics and page.prepared.data[0].rows
    old = page.prepared
    assert page.configure("object")  # Fixture omits the boat at t=1 yet reports zero missed cost.
    QTest.mouseClick(page.apply,C.Qt.LeftButton)
    while page.busy:
        QTest.qWait(5)
    assert page.error_text and page.prepared is old and not page.progress_bar.isVisible()


def test_grouping_and_availability(workspace):
    cat = workspace.catalogue
    assert not cat.states and "sensitivity" not in cat.kinds
    selection = {k:tuple(v) for k,v in cat.items.items()}
    with pytest.raises(ValueError,match="posiciones"):
        Draft(selection,"sensitivity","cut").build(cat,"es","s","group")
    draft = Draft(selection,"aoi","time")
    fig = draft.build(cat,"es","s","group")
    assert len(fig.tiles)==len(selection["attribute"])*len(selection["condition"])
    assert len({t.y_group for t in fig.tiles})==len(selection["attribute"])
    assert len({t.x_group for t in fig.tiles})==1
    assert len({question(t)[0].metrics for t in fig.tiles})==len(selection["attribute"])
    selection["variant"] = ("available-0.52","cycles-1")
    compact = Draft(selection,"components","stack").build(cat,"es","s","group")
    assert len(compact.tiles)==1 and "G = Grupos disponibles" in compact.tiles[0].title
    assert len(question(compact.tiles[0])[0].scopes)==12


def test_dense_line_keeps_extrema_gaps_and_original_data():
    values = (0,1,6,0,-13,1,0,None,1,3)
    series = Series("a","A","m",tuple(range(10)),values,"mean")
    lines = list(_runs(series,lambda x:x*.01,float))
    assert [[v for _,v in line] for line in lines]==[[0,6,-13,0],[1,3]]
    assert series.y==values
    assert stamp(59.9996,"mm:ss","es")=="01:00"
    assert seconds("01:02,123")==pytest.approx(62.123)
    with pytest.raises(ValueError):
        seconds("00:60")


def test_cut_selection_is_explicit_and_restorable(workspace):
    # Only exercise the editor contract, never estimate missing states.
    editor = workspace.controls
    cat = replace(workspace.catalogue,states=True,cutoffs=(100.,))
    editor.set_catalogue(cat,"es")
    editor.configure("cut")
    assert editor.cuts.selected()==(50.,75.,100.,150.,200.)
    editor.cuts.set_selected([50.])
    with pytest.raises(ValueError,match="dos cortes"):
        editor.snapshot().build(cat,"es","s","group")
    editor.extra_cut.setText("82,125")
    editor.add_cut.click()
    draft = editor.snapshot()
    editor.cuts.set_selected([])
    editor.restore(draft)
    figure = editor.snapshot().build(cat,"es","s","group")
    assert question(figure.tiles[0])[0].cutoffs==(50.,82.125)
