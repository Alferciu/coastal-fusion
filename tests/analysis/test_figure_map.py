"""Publication maps use real clocks, independent identities and the local cartographic plane."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
import math
import sqlite3
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest
from PySide6 import QtCore, QtGui, QtSvg

from coastal_fusion.analysis_contracts import Scope, WorkControl
from coastal_fusion.analysis_contracts import Publication as Record
from coastal_fusion.figure_map import (MapEditor, MapSpec, Scene, common_roi, drag_roi, map_geometry,
                                      paint_map, read_map, transformed_roi)
from coastal_fusion.figure_models import Publication
from coastal_fusion.figure_io_recipe import plain, _decode


RUN = Scope("abc", seed=8901, variant="cycles-3", execution="test")


def member(i, *, track, identity, status):
    if track:
        return SimpleNamespace(number="TR107", state=(i*8., 8., 0., 0.), status=status, identity=identity)
    return SimpleNamespace(truth_id="X", state=(i*8., 8., -3., 0.), identity="real")


@pytest.fixture
def source():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE reports(id INTEGER PRIMARY KEY, received_at REAL, execution_id TEXT, data TEXT)")
    for i, (kind, receipt, run, values) in enumerate((
        ("radar", 9.5, RUN.execution, [math.pi/2, 120.]),
        ("eoir", 10., RUN.execution, [0.2]),
        ("ais", 10., RUN.execution, [39., -5.]),
        ("radar", 9.5, "other", [0., 300.]),
        ("radar", 10.1, RUN.execution, [0., 400.]),
    )):
        item = dict(kind=kind, source_id="s", report_id=str(i), received_at=receipt, execution_id=run,
                    values=values, observed_at=receipt-.123456, scheduled_send_at=None, requested_delay=None,
                    status="incorporated", incorporated_at=10.5, decision_at=10.5)
        db.execute("INSERT INTO reports(received_at,execution_id,data) VALUES(?,?,?)",
                   (receipt, run, json.dumps(item)))
    cfg = dict(origin_latitude=42.2, origin_longitude=-8.75, origin_height=0., fusion_period=1.,
               sensors=[dict(kind="radar", node_id="s", name="Station", east=10., north=4.,
                             fov_deg=90., heading_deg=30., max_range_m=1000.)])
    reader = SimpleNamespace(connection=db, configuration=cfg, metadata={}, executions=lambda: [])

    def publications(query, *, control):
        for i in (0, 1, 2, 3, 5, 6, 7, 8, 9, 10):
            if not query.accepts(RUN, i):
                continue
            tracks = () if i == 6 else (member(i, track=True, identity="A" if i <= 8 else "B",
                                               status="lost" if i == 2 else "confirmed"),)
            ref = None if i == 7 else (member(i, track=False, identity="real", status="reference"),)
            yield SimpleNamespace(time=i, snapshot=SimpleNamespace(tracks=tracks), published=True, reference=ref)
    yield SimpleNamespace(reader=reader, publications=publications,
                          info=SimpleNamespace(scopes=(RUN,)), check_revision=lambda: None)
    db.close()


def test_history_breaks_on_lost_missing_entity_gap_or_identity_change(source):
    q = MapSpec(RUN, 10., layers=("tracks", "references", "track_history", "reference_history"))
    result = read_map((source,), q, WorkControl())
    tracks = [r for r in result.rows if r["kind"] == "track_history"]
    assert [(r["time"], r["segment"]) for r in tracks] == [
        (0, 1), (1, 1), (2, 2), (3, 3), (5, 4), (7, 5), (8, 5), (9, 6), (10, 6)]
    assert [(r["time"], r["segment"]) for r in result.rows if r["kind"] == "reference_history"] == [
        (0, 1), (1, 1), (2, 1), (3, 1), (5, 2), (6, 2), (8, 3), (9, 3), (10, 3)]
    trimmed = replace(q, tracks=(), start=0., end=3., interval=2.)
    rows = read_map((source,), trimmed, WorkControl()).rows
    assert not any(r["kind"] in ("track", "track_history") for r in rows)
    # Endpoints survive visual sampling. Intermediate values remain in the data.
    assert [(r["time"], r["drawn"]) for r in rows if r["kind"] == "reference_history"] == [
        (0, True), (1, False), (2, True), (3, True)]


def test_scope_and_exact_frame_are_mandatory_and_zero_time_is_valid(source):
    q = MapSpec(RUN, 0., layers=("tracks",), tracks=("TR107", "TR108"))
    rows = read_map((source,), q, WorkControl()).rows
    assert any(r.get("entity") == "TR107" and r["x"] == 0. for r in rows)
    assert any(r.get("entity") == "TR108" and r["state"] == "absent" and "x" not in r for r in rows)
    with pytest.raises(ValueError, match="No sample"):
        read_map((source,), replace(q, time=.000001), WorkControl())
    with pytest.raises(ValueError, match="recording"):
        read_map((source,), replace(q, scope=replace(RUN, variant="other")), WorkControl())
    with pytest.raises(ValueError, match="route"):
        read_map((source,), replace(q, layers=("nominal",)), WorkControl())
    control = WorkControl()
    control.cancel()
    with pytest.raises(CancelledError):
        read_map((source,), q, control)


def test_observation_projection_is_causal_and_keeps_angle_and_range(source):
    q = MapSpec(RUN, 10., layers=("ais", "radar", "eoir", "sensors", "coverage"))
    rows = read_map((source,), q, WorkControl()).rows
    arrivals = {r["kind"]: r for r in rows if r.get("receipt") is not None}
    assert [r["id"] for r in arrivals.values()] == ["0", "1", "2"]
    assert all(r["state"] == "pending_fusion" and r["receipt"] <= 10. for r in arrivals.values())
    assert arrivals["radar"]["y"] == pytest.approx(124.)
    assert arrivals["radar"]["x"] == pytest.approx(10.)
    assert arrivals["radar"]["range_m"] == 120.
    assert arrivals["eoir"]["azimuth_rad"] == .2 and "range_m" not in arrivals["eoir"]
    assert arrivals["ais"]["x"] == 39. and arrivals["ais"]["y"] == -5.
    assert arrivals["ais"]["observation"] == 10.-.123456
    assert next(r["heading_deg"] for r in rows if r["kind"] == "coverage") == 30.


def test_velocity_layer_does_not_depend_on_position_symbols(source):
    q = MapSpec(RUN, 10., layers=("vectors",), vector_seconds=12.5)
    scene = read_map((source,), q, WorkControl())
    vectors = [r for r in scene.rows if r["drawn"]]
    assert [(r["source_kind"], r["x"], r["target_x"]) for r in vectors] == [
        ("track", 80., 180.), ("object", 80., 180.)]
    assert scene.fit[0] == 130. and scene.fit[2] > 100.


def test_nominal_routes_use_recorded_plan_and_never_fill_missing_reference(source):
    cfg = source.reader.configuration
    cfg.update(duration=10., truth_step=.5, sensors=[], vessels=[
        dict(truth_id="X", initial_state=[5., 3., 12., 0.], process_noise=.5, birth_time=2.)])
    original = json.dumps(cfg)
    q = MapSpec(RUN, 7., layers=("references", "nominal"), objects=("X",))
    scene = read_map((source,), q, WorkControl())
    assert scene.nominal_available
    assert [(r["time"], r["x"]) for r in scene.rows if r["kind"] == "nominal"] == [
        (2.+.5*i, 5.+1.5*i) for i in range(17)]
    assert [r["state"] for r in scene.rows if r["kind"] == "object"] == ["missing_reference"]
    assert json.dumps(cfg) == original
    del cfg["vessels"][0]["initial_state"]
    with pytest.raises(ValueError, match="route"):
        read_map((source,), q, WorkControl())


@pytest.mark.parametrize(("distance", "expected"), [(99.999987, "matched"), (100., "not_matched"),
                                                    (101., "not_matched")])
def test_distance_is_untruncated_and_assignment_keeps_unselected_members(source, distance, expected):
    a = member(0, track=False, identity="A", status="reference")
    b = member(0, track=False, identity="B", status="reference")
    a.time = b.time = 10.
    a.execution_id = b.execution_id = RUN.execution
    b.truth_id, b.state = "Y", (200., 0., -3., 0.)
    tr = member(0, track=True, identity="A", status="confirmed")
    tr.confirmed, tr.time, tr.state = True, 10., (distance, 0., -3., 0.)
    snapshot = SimpleNamespace(time=10., execution_id=RUN.execution, tracks=(tr,))
    pub = Record(RUN, 10., True, 1, ("X", "Y"), None, (), snapshot, (a, b))
    source.gospa_parameters = lambda scope: {"c": 100., "p": 2., "alpha": 2.}
    source.publications = lambda *a, **k: (pub,)
    q = MapSpec(RUN, 10., tracks=("TR107",), objects=("X",), layers=("pairs",))
    rows = read_map((source,), q, WorkControl()).rows
    pair = next(r for r in rows if r["kind"] == "pair")
    assert pair["distance_m"] == distance and pair["state"] == expected
    assert pair["method"] == "reconstructed" and pair["reference_count"] == 2
    assert pair["entity"] == "X" and pair["track_number"] == "TR107"
    if distance == 101:
        rows = read_map((source,), replace(q, objects=None), WorkControl()).rows
        assert [(r["entity"], r["distance_m"]) for r in rows if r["kind"] == "pair"] == [("Y", 99.)]


def test_shared_frame_is_physical_and_requires_common_origin():
    a = Scene((1., 2., 3.), (0., 0., 100., 50.), ())
    b = replace(a, fit=(100., 25., 100., 50.))
    assert common_roi([a, b]) == (50., 12.5, 200., 75.)
    assert transformed_roi(a.fit, dx=.3, dy=-.1, zoom=2) == (30., -5., 50., 25.)
    box = QtCore.QRectF(100., 100., 501., 791.)
    _, scale = map_geometry(a.fit, box, Publication())
    offset = drag_roi(a.fit, box, Publication(), 10., 10.)
    assert transformed_roi(a.fit, *offset)[:2] == pytest.approx((-10./scale, 10./scale))
    with pytest.raises(ValueError):
        common_roi([a, replace(b, origin=None)])
    with pytest.raises(ValueError):
        common_roi([a, replace(b, origin=(1., 2., 0.))])


@pytest.mark.parametrize("fields", [
    {"duration": -1}, {"start": 2., "end": 1.}, {"end": 20.}, {"interval": 0.},
    {"roi": (0., 0., math.nan, 10.)}, {"pins": (("track/TR107", 1.01, .5),)},
])
def test_bad_configuration_does_not_render(fields):
    with pytest.raises(ValueError):
        MapSpec(RUN, 10., **fields)


@pytest.mark.parametrize("language", ["es", "en"])
def test_editor_retains_source_precision_and_scoped_pins(qtbot, source, language):
    q = MapSpec(RUN, 10., roi=(0., 0., 560., 250.), interval=.025,
                layers=("tracks", "labels", "scale", "north"), pins=(("track/TR107", .23, .79),))
    editor = MapEditor((replace(RUN, seed=3), replace(RUN)), language)
    qtbot.addWidget(editor)
    editor.load(q, read_map((source,), q, WorkControl()))
    assert editor.scope.currentData() == RUN and editor.scope.currentIndex() == 1
    assert editor.value() == q
    assert _decode(plain(q), MapSpec) == q
    editor.x.setText("25,001")
    editor.alias.setText("Test")
    edited = editor.value()
    assert edited.pins == (("track/TR107", .25001, .79),)
    assert edited.aliases == (("track/TR107", "Test"),)
    assert edited.roi == q.roi
    editor.selectors[0].none_button.click()
    assert editor.value().tracks == ()
    assert editor.value().roi == q.roi
    editor.fixed.setChecked(False)
    assert editor.value().roi is None


def test_native_svg_keeps_cartographic_credit_scale_and_vector_geometry(qtbot, source, tmp_path):
    q = MapSpec(RUN, 10., roi=(0., 0., 10000., 8000.), layers=(
        "atlas", "sensors", "coverage", "tracks", "references", "legend", "scale", "north"))
    scene = read_map((source,), q, WorkControl())
    assert len(scene.atlas_sha256) == 64 and scene.atlas
    path = tmp_path / "atlas.svg"
    device = QtSvg.QSvgGenerator()
    device.setFileName(str(path))
    device.setSize(QtCore.QSize(3500, 2800))
    p = QtGui.QPainter(device)
    try:
        paint_map(p, QtCore.QRectF(0, 0, 3500, 2800), q, scene, Publication(), "en")
    finally:
        p.end()
    svg = path.read_text(encoding="utf-8")
    assert "<image" not in svg and "<polyline" in svg
    labels = "".join("".join(ElementTree.fromstring(svg).itertext()).split())
    assert "CCBY4.0" in labels and "IGN/SCNE" in labels and "DGTPortugal" in labels
    assert "2km" in labels and "Reference" in labels


def test_pinned_label_cannot_erase_attribution(qtbot, source):
    q = MapSpec(RUN, 10., roi=(70., 0., 300., 200.), layers=("tracks", "labels"),
                pins=(("track/TR107", .5, .969),))
    data = read_map((source,), q, WorkControl())
    scene = replace(data, credits="CC BY 4.0 · IGN/SCNE 2023–2026 · DGT Portugal")
    image = QtGui.QImage(310, 260, QtGui.QImage.Format_RGB32)
    painter = QtGui.QPainter(image)
    try:
        painter.scale(.1, .1)
        with pytest.raises(ValueError, match="attribution"):
            paint_map(painter, QtCore.QRectF(0., 0., 3100., 2600.), q, scene, Publication(), "en")
        # A failed proof restores the painter state and a moved label can be rendered.
        centered = replace(q, pins=(("track/TR107", .62, .7),))
        paint_map(painter, QtCore.QRectF(0., 0., 3100., 2600.), centered, scene, Publication(), "en")
    finally:
        painter.end()
