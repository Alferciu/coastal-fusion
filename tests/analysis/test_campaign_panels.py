"""Campaign panels, lab interaction and reproducibility on a closed synthetic batch."""
import csv
from dataclasses import replace
import json
from time import perf_counter, sleep
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.batch_statistics import open_batch_source
from coastal_fusion.campaign_dialog import CampaignDialog
from coastal_fusion.campaign_plot import extent
from coastal_fusion.campaign_table import ordered, export
from coastal_fusion.campaign_view import View, campaign_tile, question
from coastal_fusion.experiment_data import ExperimentSpec
from coastal_fusion.figure_io import export_figure, open_recipe, validate_regeneration
from coastal_fusion.figure_models import Figure
from coastal_fusion.figure_render import preview
from coastal_fusion.figure_service import materialize
from coastal_fusion.figure_window import Composer
from coastal_fusion.study_window import StudyWindow
from tests.batch_statistics_factory import write_example_batch


@pytest.fixture(autouse=True,scope="module")
def fonts(qapp):
    ids=[]
    if not QFontDatabase.families():
        for path in Path("C:/Windows/Fonts").glob("segoeui*.ttf"):
            ids.append(QFontDatabase.addApplicationFont(str(path)))
    yield
    for i in ids:
        if i >= 0:
            QFontDatabase.removeApplicationFont(i)


@pytest.fixture
def batch(tmp_path,monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR",str(tmp_path/"cache"))
    return open_batch_source(*write_example_batch(tmp_path/"seed",include_immediate=True))


def panel(batch,family,**kw):
    scopes = tuple(s for s in batch.info.scopes if s.condition=="baseline")
    args = {}
    if family in ("stack","share"):
        args.update(metrics=("localisation","missed","false"))
    if family=="time":
        args.update(weighting="seed_series")
    if family=="dot":
        args.update(baseline="available-0.52")
    return campaign_tile(ExperimentSpec(scopes,**args),View(family,category="variant",**kw),"Test",window=(0.,4.))


@pytest.mark.parametrize("kind,opts",[
    ("stack",{}),("share",{}),("box",dict(individuals=True)),("dot",dict(uncertainty="ci")),
    ("dot",dict(uncertainty="std",horizontal=True)),("time",dict(uncertainty="both",highlights=(6018,))),
    ("table",{}),("bar",dict(values=True))])
def test_statistics_draw_and_reopen(qapp,batch,tmp_path,kind,opts):
    tile=panel(batch,kind,**opts)
    figure=Figure((tile,),height=140,width=204,dpi=100,language="en")
    control=WorkControl()
    study=materialize(figure,(batch,),control)
    image,_=preview(study,control)
    assert not image.isNull()
    data=study.data[0]
    if kind=="box":
        limits=extent(tile,data)
        assert limits[1] > max(r["max"] for r in data.rows)
    if kind=="dot":
        assert len(data.rows)==5 and all(r["n"]==3 for r in data.rows)
    if kind=="time":
        assert any(s.reference and "6018" in s.label for s in data.series)
    export_figure(study,(batch,),tmp_path,"view",control)
    recipe=tmp_path/"view.json"
    assert json.loads(recipe.read_bytes())["version"]==2
    with open_recipe(recipe,control) as (decoded,sources):
        assert decoded==figure
        rebuilt=materialize(decoded,sources,control)
        validate_regeneration(rebuilt,recipe,control)
    with (tmp_path/"view.csv").open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.DictReader(stream))
    assert len(rows)==len(data.samples)+len(data.rows)+len(data.result.excluded)
    assert all(r["weighting"]==question(tile)[0].weighting for r in rows)


def test_execution_groups_do_not_collapse_null_run_ids(batch):
    q=ExperimentSpec(batch.info.scopes,group_by=("execution",),weighting="execution")
    tile=campaign_tile(q,View("table"),"Each run")
    rows=materialize(Figure((tile,)),(batch,),WorkControl()).data[0].rows
    assert len(rows)==36 and {r["n"] for r in rows}=={1}
    assert len({(r["condition"],r["seed"],r["variant"]) for r in rows})==36


def test_restyle_keeps_population_and_does_not_read_again(batch,monkeypatch):
    tile=panel(batch,"box")
    fig=Figure((tile,))
    control=WorkControl()
    prior=materialize(fig,(batch,),control)
    def unexpected(*args,**kwargs):
        pytest.fail("A visual change triggered another reduction")
    monkeypatch.setattr("coastal_fusion.experiment_data.compute",unexpected)
    edited=replace(fig,tiles=(panel(batch,"bar"),))
    refreshed=materialize(edited,(batch,),control,prior)
    assert refreshed.data[0].result is prior.data[0].result


@pytest.mark.parametrize("language", ["es", "en"])
def test_campaign_table_translates_latex_and_preserves_exchange_csv(tmp_path, language):
    from coastal_fusion.campaign_table import friendly
    data = [dict(reason="missing_reference_object", mode="original", unit="fraction", mean=1/3)]
    control = WorkControl()
    assert friendly("reason", data[0]["reason"], language) == (
        "Falta el objeto de referencia" if language == "es" else "Missing reference object")
    keys = tuple(data[0])
    csv = export(control, tmp_path/"data.csv", keys, data, [0], language).read_text(encoding="utf-8-sig")
    assert csv == "reason,mode,unit,mean\nmissing_reference_object,original,fraction,0.3333333333333333\n"
    tex = export(control, tmp_path/"data.tex", keys, data, [0], language).read_text(encoding="utf-8")
    if language == "es":
        assert "Motivo & Análisis & Unidad & Media" in tex
        assert "Resultados originales & fracción & 0,3333333333333333" in tex
    else:
        assert "Reason & Analysis & Unit & Mean" in tex
        assert "Original results & fraction & 0.3333333333333333" in tex


def test_ordered_table_exports_precision_and_escapes_latex(tmp_path):
    control=WorkControl()
    rows=[dict(x=1/3,id="a_b"),dict(x=0,id="a_b"),dict(x=None,id="b")]
    ids=ordered(control,rows,("id",),"es","a","x",False)
    assert ids==[1,0]
    for ext in ("csv","tex"):
        name=tmp_path/("table."+ext)
        export(control,name,("id","x"),rows,ids)
        contents=name.read_text(encoding="utf-8-sig")
        assert str(1/3) in contents
        if ext=="tex":
            assert r"a\_b" in contents
        with pytest.raises(FileExistsError):
            export(control,name,("id",),rows,ids)
        assert contents==name.read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("language",["es","en"])
def test_scientific_lab_controls(qapp,batch,language,tmp_path):
    w=StudyWindow(language=language)
    editor=w.composer=Composer(w,())
    lab=CampaignDialog(editor,editor.figure)
    def settle():
        deadline=perf_counter()+12
        while lab.busy and perf_counter()<deadline:
            qapp.processEvents()
            sleep(.01)
        assert not lab.busy,lab.status.text()
    try:
        lab.resize(1160,680)
        lab.show()
        lab.load([tmp_path/"seed"])
        settle()
        fields=lab.controls
        lab.busy=True
        lab.progress(lab,(2**35,2**36,"sha256"))
        assert lab.bar.value()==500
        lab.busy=False
        assert len(fields.selected())==36
        selector=fields.selectors["seed"]
        selector._select(frozenset({6017,6019}))
        selector.search.setText("6018")
        assert len(fields.selected())==24
        fields.intervals.setPlainText("a | 0 | 2\nb | 2 | 4")
        fields.union.setChecked(True)
        lab.calculate()
        settle()
        assert lab.image,lab.status.text()
        assert len(lab.table.result.rows)==12
        assert not lab.detail.toPlainText().strip()==""
        previous=lab.prepared
        lab.load([tmp_path/"absent.csv"])
        settle()
        assert lab.prepared is previous and lab.status.text()
        lab.calculate()
        lab.cancel()
        assert not lab.busy and lab.prepared is previous
        lab.calculate(True)
        settle()
        query,_=question(lab.composed.tiles[0])
        assert len(query.scopes)==24 and query.union
        assert lab.proof[0].figure==lab.composed
        restored=CampaignDialog(editor,lab.composed,0)
        lab=restored
        lab.show()
        settle()
        assert len(lab.controls.selected()) == 24
        lab.controls.selectors["seed"].all_button.click()
        assert len(lab.controls.selected()) == 36
        # A failed chart or a rejected composition cannot replace the original.
        original=lab.figure
        lab.controls.title.setText("too wide"*800)
        lab.calculate(True)
        settle()
        assert lab.isVisible() and lab.figure is original and lab.status.text()
        lab.reject()
        scope=tuple(s for s in batch.info.scopes if s.variant=="immediate" and s.condition=="baseline")
        series=campaign_tile(ExperimentSpec(scope,weighting="seed_series"),View("time"),"Time",window=(0.,12.))
        series=replace(series,x_group="link")
        lab=CampaignDialog(editor,Figure((series,series),height=200.),1)
        lab.show()
        settle()
        lab.fit.setChecked(True)
        lab.calculate(True)
        settle()
        first,second=lab.composed.tiles
        assert first.window==second.window and first.window!=series.window
    finally:
        if lab.isVisible():
            lab.reject()
        editor.disposal_approved=True
        editor.close()
        w.close()
