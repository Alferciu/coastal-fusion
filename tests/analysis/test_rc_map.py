"""Use the published map geometry, including overlapping recording symbols."""
import json
from types import SimpleNamespace

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from coastal_fusion import project_paths
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.figure_map import MISSING_PLAN, PAIR_HELP, MapEditor
from coastal_fusion.figure_map_data import has_plan
from coastal_fusion.rc_map import MapPage, scenario_unavailable
from coastal_fusion.study_jobs import StudyJobs
from coastal_fusion.study_names import object_names, public_identity
from tests.analysis.test_sources import _snapshots
from tests.recording_factory import write_current_recording


def test_catalogue_is_for_captions_only(monkeypatch, tmp_path):
    examples = tmp_path / "scenarios" / "Examples"
    examples.mkdir(parents=True)
    monkeypatch.setattr(project_paths, "data_root", lambda: tmp_path)
    public = dict(name="Anonymous", epoch="2026-01-01", origin_latitude=20., origin_longitude=31.,
                  origin_height=0., sensors=[dict(node_id="unique", east=19)])
    complete = dict(public, vessels=[dict(truth_id="X", display_name="Launch", birth_time=5.)], duration=10.)
    (examples / "original.json").write_text(json.dumps(complete))
    assert object_names(public, {}) == {"X": "Launch"}
    assert not object_names(public, {}, recorded_only=True)
    assert not has_plan(public, "nominal")
    assert not object_names(dict(public, sensors=[dict(node_id="unique", east=20)]), {})
    reader = SimpleNamespace(configuration=public,metadata={})
    assert scenario_unavailable(reader, "nominal", "es") == MISSING_PLAN[0]
    assert scenario_unavailable(reader, "nominal", "en") == MISSING_PLAN[1]
    assert scenario_unavailable(reader, "schedule", "es").startswith("La grabación")
    reader.metadata["campaign_configuration"] = complete
    assert not scenario_unavailable(reader, "schedule", "en")
    (examples / "other.json").write_text(json.dumps(complete))
    assert not object_names(public, {})
    assert object_names(public, complete) == {"X": "Launch"}
    assert object_names(dict(public, control_events=[
        dict(action="create",vessel=dict(truth_id="new", display_name="New"))]), {}) == {"new":"New"}


def test_frozen_labels_outside_workspace(monkeypatch, tmp_path):
    import sys
    package = tmp_path / "dist" / "_internal"
    (package / "assets").mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(package), raising=False)
    monkeypatch.setenv("COASTAL_FUSION_DATA_DIR", str(tmp_path / "workspace"))
    monkeypatch.chdir(tmp_path)
    source = dict(name="Independent", epoch="2026-01-01", origin_latitude=20., origin_longitude=31.,
                  origin_height=0., sensors=[dict(node_id="a", east=19), dict(node_id="b", east=20)])
    key = public_identity(source)
    asset = dict(format="public-recording-labels-v1", scenarios={key: dict(labels={"v": "Cargo"})})
    (package / "assets" / "recording_labels.json").write_text(json.dumps(asset))
    assert object_names(source, {}) == {"v":"Cargo"}
    assert object_names(dict(source, sensors=list(reversed(source["sensors"]))), {}) == {"v":"Cargo"}
    assert not object_names(dict(source, origin_height=1.), {})
    assert not object_names(dict(source, sensors=source["sensors"][:1]), {})
    assert not object_names(dict(source, sensors=[dict(node_id="a"), dict(node_id="b")]), {})
    assert object_names(source, dict(vessels=[dict(truth_id="v", display_name="Recorded")])) == {"v":"Recorded"}


def _show_help(widget, point, expected):
    event = G.QHelpEvent(C.QEvent.ToolTip, point, widget.mapToGlobal(point))
    W.QApplication.sendEvent(widget, event)
    assert W.QToolTip.text() == expected
    W.QToolTip.hideText()


def test_map_clicks_disabled_plan_and_pan(qtbot,tmp_path):
    cfg = ScenarioConfig().to_dict()
    for key in ("duration", "vessels", "truth_step"):
        cfg.pop(key, None)
    path = write_current_recording(tmp_path / "fixture.sqlite", cfg, tuple(_snapshots())[:2])
    host = W.QWidget()
    qtbot.addWidget(host)
    jobs = StudyJobs(host)
    opened = []
    jobs.submit(host,lambda source,error: opened.append((source,error)),jobs.session.open,path)
    qtbot.waitUntil(lambda: bool(opened))
    assert opened[0][1] is None
    page = MapPage(jobs,opened[0][0][0].scopes,0.,"es")
    qtbot.addWidget(page)
    page.resize(1220,680)
    page.show()
    try:
        qtbot.waitUntil(lambda: not page.loading)
        canvas = page.canvas
        assert canvas.scene, page.status.text()
        qtbot.waitUntil(lambda: bool(canvas.targets))
        chosen = []
        page.selected.connect(lambda *args: chosen.append(args))
        target = next(pos for key,pos,box in canvas.targets if key[0]=="track" and box is None)
        click = (target*canvas.scale).toPoint()
        qtbot.mouseClick(canvas,C.Qt.LeftButton,pos=click)
        assert chosen[-1] == ("track","TR001")
        qtbot.mouseClick(canvas,C.Qt.LeftButton,pos=click)
        assert chosen[-1] == ("object","boat")
        qtbot.mouseClick(canvas,C.Qt.LeftButton,pos=click)
        page.seek(.25)
        qtbot.waitUntil(lambda: not page.loading)
        assert chosen[-1] == ("track","TR001") and page.spec.time == .25
        qtbot.mousePress(canvas,C.Qt.LeftButton,pos=click)
        qtbot.mouseRelease(canvas,C.Qt.LeftButton,pos=click+C.QPoint(25,40))
        qtbot.waitUntil(lambda: not page.loading)
        assert page.spec.roi is not None
        old = page.spec
        model = page.layers.model
        nominal = model.index(model.keys.index("nominal"))
        assert not nominal.flags() & C.Qt.ItemIsEnabled
        assert nominal.data(C.Qt.ToolTipRole) == MISSING_PLAN[0]
        page.layers.view.scrollTo(nominal)
        _show_help(page.layers.view.viewport(),page.layers.view.visualRect(nominal).center(),MISSING_PLAN[0])
        qtbot.mouseClick(page.layers.view.viewport(),C.Qt.LeftButton,pos=page.layers.view.visualRect(nominal).center())
        assert not page.pending and page.spec == old and page.canvas.scene
        pairs = model.index(model.keys.index("pairs"))
        assert pairs.data() == "Correspondencias GOSPA y distancias"
        page.layers.view.scrollTo(pairs)
        _show_help(page.layers.view.viewport(),page.layers.view.visualRect(pairs).center(),PAIR_HELP[0])
        page.layers.mark.click()
        assert "nominal" not in page.layers.selected()
        page.reset.click()
        assert not page.pending and set(page.layers.selected()) == set(old.layers)
        page.retranslate("en")
        assert nominal.data(C.Qt.ToolTipRole) == MISSING_PLAN[1]
        assert pairs.data(C.Qt.ToolTipRole) == PAIR_HELP[1]
        editor = MapEditor((old.scope,), "es", inline=True)
        qtbot.addWidget(editor)
        editor.load(old, canvas.scene)
        editor.show()
        box = editor.layers["nominal"]
        assert not box.isEnabled()
        _show_help(box, box.rect().center(), MISSING_PLAN[0])
    finally:
        jobs.shutdown()
        qtbot.waitUntil(lambda:not jobs.session.sources)
