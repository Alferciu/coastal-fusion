"""End-to-end desktop contract on tiny stored fixtures. No generation or tape replay."""
from dataclasses import replace
from hashlib import sha256
import json

import pytest
from PySide6 import QtCore as C, QtWidgets as W

from coastal_fusion import i18n
from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.figure_map import MapSpec, read_map
from coastal_fusion.rc_analysis import UnifiedAnalysis
from coastal_fusion.rc_common import Checks
from coastal_fusion.recording_source import RecordingSource
from tests.analysis.test_sources import _snapshots
from tests.recording_factory import write_current_recording


def test_filter_changes_only_visible_keys(qtbot):
    parent = W.QWidget()
    layout = W.QVBoxLayout(parent)
    qtbot.addWidget(parent)
    group = Checks("Trazas",[(i,f"TR{i:05d}") for i in range(12000)],[1,2,10010])
    small = Checks("Políticas",[(i,str(i)) for i in range(6)],[0])
    layout.addWidget(group)
    layout.addWidget(small)
    parent.resize(350,820)
    parent.show()
    assert group.search.isVisible() and not small.search.isVisible()
    assert not small.only.isVisible()
    assert group.stack.height() < parent.height()*.4
    group.search.setText("tr000")
    assert group.model.rowCount() == 100
    assert "100" in group.mark.toolTip()
    group.mark.click()
    assert set(group.selected()) == set(range(100))|{10010}
    group.setExpanded(False)
    assert small.isExpanded()
    group.setExpanded(True)
    group.only.click()
    group.unmark.click()
    assert group.selected() == (10010,)
    group.search.clear()
    assert group.model.rowCount() == 1
    group.only.click()
    assert group.model.rowCount() == 12000
    small.model.setData(small.model.index(2),C.Qt.Checked,C.Qt.CheckStateRole)
    assert set(small.selected()) == {0,2}
    assert "2 de 6" in small.counter.text()


def test_expiry_is_recorded_and_not_extrapolated(tmp_path):
    a,b,c = _snapshots()
    path = write_current_recording(tmp_path/"data.sqlite", ScenarioConfig(),
          (a,replace(b,tracks=()),c),events=[
              dict(kind="track_expired",execution_id="first",track_number="TR001",
                   time=.231,visual_lifetime_s=.2)])
    before = sha256(path.read_bytes()).digest()
    with RecordingSource(path) as src:
        scope = next(s for s in src.info.scopes if s.execution=="first")
        def expired(time,**kw):
            scene = read_map([src],MapSpec(scope,time,layers=("expired",),**kw),WorkControl())
            return [r for r in scene.rows if r["kind"]=="expired"]
        assert not expired(0.)
        assert not expired(.25,tracks=())
        row, = expired(.25)
        assert (row["entity"],row["time"],row["last_publication"],row["x"]) == ("TR001",.231,0.,5.)
        other = next(s for s in src.info.scopes if s.execution=="second")
        assert not any(r["kind"]=="expired" for r in
            read_map([src],MapSpec(other,.5,layers=("expired",)),WorkControl()).rows)
    assert sha256(path.read_bytes()).digest()==before


@pytest.mark.parametrize("language",["es_ES","en_GB"])
def test_open_inspect_compose_return_without_reopening(qtbot,tmp_path,language):
    i18n.set_language(language,persist=False)
    path = write_current_recording(tmp_path/"input.sqlite",ScenarioConfig(),_snapshots())
    window = UnifiedAnalysis({})
    qtbot.addWidget(window)
    window.resize(923,535)
    window.show()
    window.open_recording(path)
    ctx = window.recording
    try:
        qtbot.waitUntil(lambda:ctx.ready and not ctx.jobs.pending,timeout=15000)
        assert window.stack.currentWidget() is ctx.page
        assert window.rate.itemText(0) == ("0,5×" if language=="es_ES" else "0.5×")
        window.seek_time(.28)
        assert window.index == 1
        window.open_recording(path)
        assert window.recording is ctx
        assert not window.tables.isVisible() and not hasattr(window, "dock_workspace")
        window.table_button.click()
        assert window.tables.isVisible() and window.stack.currentWidget() is ctx.page
        assert window.tabs.count() == 4 and window.metrics.rowCount() == 1
        window.table_button.click()
        assert not window.tables.isVisible() and window.stack.currentWidget() is ctx.page
        window.set_clock("s")
        assert window.now.text().endswith(" s")
        window._fill_add()
        assert len(window.add_menu.actions()) >= 2
        window.compose()
        qtbot.waitUntil(lambda:not ctx.jobs.pending,timeout=15000)
        assert window.stack.currentWidget() is ctx.figure
        assert ctx.figure.prepared
        assert ctx.figure.service is ctx.service
        ctx.figure.back.emit()
        assert window.stack.currentWidget() is ctx.page
        assert window.index==1
    finally:
        window.shutdown_unified()
        window.close()
        qtbot.waitUntil(lambda:not ctx.jobs.session.sources,timeout=8000)


def test_source_switch_single_sqlite_and_rollback(qtbot,tmp_path,monkeypatch):
    from tests.batch_statistics_factory import write_example_batch
    first = tmp_path / "solo"
    first.mkdir()
    path = write_current_recording(first/"one.sqlite",ScenarioConfig(),_snapshots())
    other = write_current_recording(tmp_path/"two.sqlite",ScenarioConfig(name="Second"),_snapshots())
    batch = tmp_path / "campaign"
    write_example_batch(batch)
    window = UnifiedAnalysis({})
    qtbot.addWidget(window)
    window.show()
    warnings = []
    monkeypatch.setattr(W.QMessageBox,"warning",lambda *args:warnings.append(args[-1]))
    def settle():
        qtbot.waitUntil(lambda:window.loading is None and not any(ctx.jobs.pending for ctx in window.sources),
                        timeout=20000)
    try:
        window.load_campaign([first],archive=True)
        settle()
        assert not warnings and window.recording.paths == (path,)
        ctx = window.recording
        window.next_button.click()
        window.table_button.click()
        window.tabs.setCurrentIndex(2)
        window.open_recording(other)
        settle()
        second = window.recording
        assert second is not ctx and window.index==0 and not window.tables.isVisible()
        manifest = batch/"campaign-summary.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data.update(status="completed",passed=True)
        manifest.write_text(json.dumps(data),encoding="utf-8")
        window._campaign_choices()
        monkeypatch.setattr(W.QFileDialog,"getOpenFileNames",lambda *args:([str(manifest)],""))
        window.campaign_menu.actions()[0].trigger()
        settle()
        campaign = window.campaign
        assert campaign and campaign.page.prepared
        assert campaign.paths==(manifest,) and not campaign.page.catalogue.states
        window.load_campaign([batch])
        window.load_campaign([batch/"series.csv"])
        assert window.loading is None and window.source.count()==3
        monkeypatch.setattr(W.QFileDialog,"getOpenFileName",lambda *args:(str(manifest),""))
        window.campaign_menu.actions()[1].trigger()
        settle()
        assert warnings and "estados" in warnings.pop()
        assert window.active is campaign and len(window.sources)==3
        window.source.activated.emit(0)
        assert window.recording is ctx and window.index==1 and window.tabs.currentIndex()==2
        assert window.tables.isVisible() and window.stack.currentWidget() is ctx.page
        empty = tmp_path/"empty"
        empty.mkdir()
        window.load_campaign([empty])
        settle()
        assert warnings and window.active is ctx and window.index==1 and len(window.sources)==3
        window.load_campaign([path])
        settle()
        assert window.active is ctx and window.source.count()==3
        window.close_button.click()
        assert window.campaign is campaign and len(window.sources)==2
        window.close_button.click()
        assert window.active is second and window.source.count()==1
        window.close_button.click()
        assert not window.sources and window.stack.currentWidget() is window.welcome
    finally:
        window.shutdown_unified()


def test_compact_capture_and_archive_have_distinct_entry_points(qtbot,tmp_path,monkeypatch):
    from coastal_fusion.compact_source import write_compact
    from tests.analysis.test_compact_source import _fixture
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR",str(tmp_path/"indexes"))
    captures = []
    runs = []
    for seed in (9,10):
        sqlite = tmp_path/f"{seed}.sqlite"
        run,pairs = _fixture(sqlite,seed=seed)
        path = tmp_path/f"{seed}.cfc"
        receipt = write_compact(sqlite,path,"base",continuity=pairs)
        run.update(recording=None,compact=dict(receipt,path=path.name),series={"rows":receipt["rows"]})
        runs.append(run)
        captures.append(str(path))
    manifest = tmp_path/"campaign-summary.json"
    manifest.write_text(json.dumps(dict(status="completed",passed=True,retention="compact",
        requested_conditions=["base"],requested_seeds=[9,10],runs=runs)),encoding="utf-8")
    window = UnifiedAnalysis({})
    qtbot.addWidget(window)
    window.resize(1024,720)
    window.show()
    errors = []
    monkeypatch.setattr(W.QMessageBox,"warning",lambda *args:errors.append(args[-1]))
    def settle(count):
        qtbot.waitUntil(lambda:window.loading is None and not any(ctx.jobs.pending for ctx in window.sources),
                        timeout=20000)
        assert not errors and window.campaign.page.prepared and window.campaign.page.catalogue.states
        assert len(window.campaign.page.catalogue.items["seed"])==count
        assert window.top.minimumSizeHint().width() <= window.width() <= 1024
    try:
        monkeypatch.setattr(W.QFileDialog,"getOpenFileName",lambda *args:(captures[0],""))
        qtbot.mouseClick(window.compact_open,C.Qt.LeftButton)
        settle(1)
        assert "compacta" in window.source.currentText() and "9" in window.source.currentText()
        monkeypatch.setattr(W.QFileDialog,"getOpenFileName",lambda *args:(str(manifest),""))
        window._campaign_choices()
        window.campaign_menu.actions()[1].trigger()
        settle(2)
        assert window.campaign.archive and window.campaign.paths==(manifest,)
        assert "Estados conservados" in window.source.currentText()
        monkeypatch.setattr(W.QFileDialog,"getOpenFileNames",lambda *args:(captures,""))
        window.campaign_menu.actions()[-1].trigger()
        settle(2)
        assert len(window.sources)==3 and not window.campaign.archive
    finally:
        window.shutdown_unified()


def test_file_menu_offers_only_identifiable_analysis_sources(qtbot,tmp_path,monkeypatch):
    from coastal_fusion.product_window import ProductWindow
    owner = ProductWindow(recording_directory=tmp_path/"sessions",reception_port=0)
    qtbot.addWidget(owner)
    filters = []
    def choose(_parent,_title,_folder,pattern):
        filters.append(pattern)
        return "",""
    monkeypatch.setattr(W.QFileDialog,"getOpenFileName",choose)
    monkeypatch.setattr(W.QFileDialog,"getOpenFileNames",choose)
    try:
        owner.spaces.setCurrentIndex(2)
        owner._menu_context_changed()
        menu = owner.menuBar().actions()[0].menu()
        visible = {a.text():a for a in menu.actions() if a.isVisible()}
        visible["Abrir grabación…"].trigger()
        visible["Abrir captura compacta…"].trigger()
        campaign = visible["Abrir campaña…"].menu()
        for action in campaign.actions():
            if not action.isSeparator():
                action.trigger()
        visible["Abrir figura guardada…"].trigger()
        assert [p.split("(")[-1].rstrip(")") for p in filters]==[
            "*.sqlite","*.cfc","campaign-summary.json","campaign-summary.json","*.sqlite *.cfc","*.json"]
        i18n.set_language("en_GB",persist=False)
        assert campaign.title()=="Open campaign…"
        assert campaign.actions()[1].text()=="Retained states…"
        owner.spaces.setCurrentIndex(1)
        owner._menu_context_changed()
        assert not campaign.menuAction().isVisible()
    finally:
        owner.close()
