"""Exercise the actual figure drivers against closed SQLite and file-backed CSV fixtures."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
import csv
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from PySide6.QtGui import QFontDatabase, QImage, QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtSvg import QSvgRenderer
import pytest

from coastal_fusion import figure_io as io
from coastal_fusion.analysis_contracts import Entity, WorkControl
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.figure_map import MapSpec
from coastal_fusion.figure_models import Annotation, Figure, PanelSpec, Prepared, Tile
from coastal_fusion.figure_render import preview
from coastal_fusion.figure_service import map_tile, materialize
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_models import CurveStyle, PanelData, PlotStyle, Series, StudySpec
from tests.batch_statistics_factory import write_example_batch
from tests.recording_factory import write_current_recording


@pytest.fixture
def batch(tmp_path):
    return analyze_batch(*write_example_batch(tmp_path / "input")).source


@pytest.fixture
def prepared(batch):
    scopes = frozenset(s for s in batch.info.scopes if s.condition == "baseline" and s.variant == "available-0.52")
    q = StudySpec("gospa", scopes, mode="both", weighting="seed_series", statistics=("mean", "band", "ci"))
    tile = Tile(PanelSpec(q), (0., 4.), title="Per seed")
    fig = Figure((tile,), title="Study", width=153.7, height=94., dpi=150, language="en")
    return materialize(fig, (batch,), WorkControl())


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_isolated_dense_pdf_and_worker_error(tmp_path, qapp):
    sample = Series("a", "Synthetic", "m", tuple(range(40001)), tuple(x%17 for x in range(40001)))
    frame = Tile(PanelSpec(StudySpec("gospa")), (0.,40000.), legend="none")
    prepared = Prepared(Figure((frame,), language="en"),(PanelData((sample,),unit="m"),))
    path = tmp_path/"serie densa ñ.pdf"
    assert io._pdf(path, prepared, WorkControl()) == {"pages": 1}
    assert path.read_bytes().startswith(b"%PDF-")
    previous = sha256(path.read_bytes()).digest()
    with pytest.raises(OSError):
        io._pdf(path, prepared, WorkControl())
    assert sha256(path.read_bytes()).digest() == previous


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop font discovery")
@pytest.mark.parametrize("platform", ["windows", "offscreen"])
def test_dense_pdf_uses_selected_windows_font(tmp_path, qapp, monkeypatch, platform):
    arial = Path(os.environ["WINDIR"])/"Fonts"/"arial.ttf"
    if not arial.is_file():
        pytest.skip("This Windows image does not include Arial")
    monkeypatch.setenv("QT_QPA_PLATFORM", platform)
    handle = QFontDatabase.addApplicationFont(str(arial))
    assert handle >= 0
    try:
        tile = Tile(PanelSpec(StudySpec("gospa")), (0., 40000.), legend="none")
        series = Series("a", "Synthetic", "m", tuple(range(40001)), (2.,)*40001)
        figure = Figure((tile,), language="en", title="Font check")
        figure = replace(figure, style=replace(figure.style, font="Arial"))
        path = tmp_path/"custom.pdf"
        prepared = Prepared(figure, (PanelData((series,), unit="m"),))
        assert io._pdf(path, prepared, WorkControl()) == {"pages": 1}
        assert b"Arial" in path.read_bytes()
    finally:
        QFontDatabase.removeApplicationFont(handle)


def _rgb(image):
    converted = image.convertToFormat(QImage.Format_RGB32)
    return np.frombuffer(converted.bits(), np.uint8).reshape((image.height(), image.width(), 4))[:, :, :3].astype(float)


def test_native_drivers_worker_renders_physical_text_vectors_and_faithful_preview(tmp_path, qapp, batch, prepared):
    # The Qt offscreen plugin for Windows has no system font database.
    fonts = []
    if not QFontDatabase.families():
        for name in ("segoeui", "segoeuib", "seguisb", "seguisym"):
            path = Path("C:/Windows/Fonts") / (name + ".ttf")
            if path.is_file():
                fonts.append(QFontDatabase.addApplicationFont(str(path)))
    try:
        assert QFontDatabase.families()
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(io.export_figure, prepared, (batch,), tmp_path, "prueba", WorkControl()).result()
        pdf, svg, png, csv_file, recipe = result
        fig = prepared.figure
        first = json.loads(recipe.read_text(encoding="utf-8"))
        for path in result[:-1]:
            entry = first["files"][path.suffix[1:]]
            assert entry["name"] == path.name and entry["sha256"] == sha256(path.read_bytes()).hexdigest()
        assert first["files"]["csv"]["rows"] == len(_rows(csv_file))
        proof, _ = preview(prepared, WorkControl(), dpi=fig.dpi)
        raster = QImage(str(png))
        assert raster.size() == proof.size()
        assert raster.width() == round(fig.width * fig.dpi / 25.4)
        assert raster.height() == round(fig.height * fig.dpi / 25.4)
        assert raster.dotsPerMeterX() == raster.dotsPerMeterY() == round(fig.dpi / .0254)
        assert np.array_equal(_rgb(proof), _rgb(raster))

        doc = QPdfDocument()
        doc.load(str(pdf))
        assert doc.pageCount() == 1
        size = doc.pagePointSize(0)
        assert size.width() == pytest.approx(fig.width * 72 / 25.4, abs=.0001)
        assert size.height() == pytest.approx(fig.height * 72 / 25.4, abs=.0001)
        assert "Study" in doc.getAllText(0).text()
        assert b"/Subtype /Image" not in pdf.read_bytes()
        raster_pdf = doc.render(0, proof.size())
        doc.close()
        del doc
        root = ET.parse(svg)
        assert root.getroot().get("width") == f"{fig.width}mm"
        assert root.getroot().get("height") == f"{fig.height}mm"
        assert root.findall(".//{*}text") and not root.findall(".//{*}image")
        assert root.findall(".//{*}path") or root.findall(".//{*}polyline")
        raster_svg = QImage(proof.size(), QImage.Format_RGB32)
        raster_svg.fill(0xffffff)
        painter = QPainter(raster_svg)
        renderer = QSvgRenderer(str(svg))
        renderer.render(painter)
        painter.end()
        assert renderer.isValid()
        # Antialiasing and font rasterisation differ between native backends.
        for image in (raster_pdf, raster_svg):
            assert np.abs(_rgb(image) - _rgb(proof)).mean() < 5
    finally:
        for index in fonts:
            QFontDatabase.removeApplicationFont(index)


def test_round_trip_batch_including_relocation_and_source_verification(tmp_path, prepared, batch):
    control = WorkControl()
    fig = replace(prepared.figure, formats=("csv",))
    original = replace(prepared, figure=fig)
    csv_path, path = io.export_figure(original, (batch,), tmp_path / "proof", "test", control)
    assert str(tmp_path).replace("\\", "/") not in path.read_text(encoding="utf-8")
    rows = _rows(csv_path)
    stats = [r for r in rows if r["kind"] == "mean"]
    assert stats[0]["n"] == stats[0]["potential"] == "3" and stats[0]["unit"] == "m"
    assert stats[-1]["value"] == "" and stats[-1]["missing"] == "1"
    assert stats[-1]["n"] == "0" and stats[-1]["potential"] == "3"
    assert len({r["seed"] for r in rows if r["kind"] == "individual"}) == 3
    with io.open_recipe(path, control, existing=(batch,)) as (saved, handles):
        assert saved == fig and handles == (batch,)
        io.validate_regeneration(materialize(saved, handles, control), path)
    moved = tmp_path / "moved"
    (tmp_path / "input").rename(moved)
    with pytest.raises(io.SourceUnavailable) as exc, io.open_recipe(path, control):
        pytest.fail("Missing source accepted")
    assert exc.value.kind == "batch" and exc.value.fingerprint == batch.info.fingerprint
    locations = {batch.info.fingerprint: tuple(moved / p.name for p in batch._paths)}
    with io.open_recipe(path, control, locations) as (saved, handles):
        assert saved == fig
        io.validate_regeneration(materialize(saved, handles, control), path)
    # Even a valid, scientifically equivalent JSON with different bytes must not pass.
    with locations[batch.info.fingerprint][1].open("a", encoding="utf-8") as file:
        file.write(" ")
    with pytest.raises(io.SourceUnavailable), io.open_recipe(path, control, locations):
        pytest.fail("Modified batch accepted")


@pytest.mark.parametrize("dpi", [150, 300, 600, 203])
def test_png_resolution_is_physical_and_independent_of_screen(tmp_path, qapp, batch, prepared, dpi):
    fig = replace(prepared.figure, formats=("png",), dpi=dpi)
    sample = replace(prepared, figure=fig)
    path, _ = io.export_figure(sample, (batch,), tmp_path, "raster", WorkControl())
    image = QImage(str(path))
    assert (image.width(), image.height()) == tuple(round(v / 25.4 * dpi) for v in (fig.width, fig.height))
    assert image.dotsPerMeterX() == image.dotsPerMeterY() == round(dpi / .0254)


def _frame(t):
    state = (123.000000123 + t, 1., 45., 0.)
    track = TrackSnapshot("TR001", True, "updated", t, state, (), t, t-.1, 3, ("radar",), .1)
    reference = TruthPoint("boat", t, (123. + t, 1., 45., 0.), "ship", "", "exec")
    metrics = MetricPoint(t, 1., 1., 0., 0., 1, 1, 0)
    return Snapshot(t, (track,), (reference,), metrics, None, "exec")


def test_mixed_recipe_keeps_map_scope_history_events_and_all_sources(tmp_path, prepared, batch):
    original = write_current_recording(tmp_path / "original.sqlite", ScenarioConfig(fusion_period=1.),
                                       [_frame(float(t)) for t in range(4)])
    control = WorkControl()
    with RecordingSource(original) as src:
        scope, = src.info.scopes
        scope_set = frozenset({scope})
        spec = MapSpec(scope, 3., layers=("tracks", "references", "track_history"), interval=2.,
                   pins=(("track/TR001", .5, .2),))
        q = StudySpec("events", scope_set, event_kinds=("publication",))
        events = Tile(PanelSpec(q), (0., 3.))
        tracks = frozenset({Entity(scope, "track", "TR001")})
        aoi = Tile(PanelSpec(StudySpec("aoi", scope_set, tracks=tracks)), (0., 3.))
        figure = Figure((map_tile(spec), events, aoi, *prepared.figure.tiles), formats=("csv",), columns=2)
        proof = materialize(figure, (src, batch), control)
        witness = proof.data[1].events[0]
        events = replace(events, annotations=(Annotation("event", witness.time, event=witness, locked=True),))
        proof = materialize(replace(figure, tiles=(proof.figure.tiles[0], events, aoi, *prepared.figure.tiles)),
                            (src, batch), control)
        csv_path, path = io.export_figure(proof, (src, batch), tmp_path, "mix", control)
        rows = _rows(csv_path)
        assert len([r for r in rows if r["row"] == "event"]) == 4
        assert len([r for r in rows if r["row"] == "population"]) >= 4
        history = [r for r in rows if r["kind"] == "track_history"]
        assert [float(r["x"]) for r in history] == [123.000000123 + t for t in range(4)]
        assert history[1]["drawn"] == "False"
        assert {r["source"] for r in rows if r["row"] == "map"} == {src.info.fingerprint}
        assert len(json.loads(path.read_text(encoding="utf-8"))["sources"]) == 2
    new = tmp_path / "renamed.sqlite"
    original.rename(new)
    with pytest.raises(io.SourceUnavailable) as exc, io.open_recipe(path, control):
        pytest.fail("Missing recording accepted")
    assert exc.value.kind == "recording"
    with io.open_recipe(path, control, {scope.source: new}) as (fig, sources):
        assert fig == proof.figure and len(sources) == 2
        io.validate_regeneration(materialize(fig, sources, control), path)
    with new.open("ab") as file:
        file.write(b"\0")
    with pytest.raises(io.SourceUnavailable), io.open_recipe(path, control, {scope.source: new}):
        pytest.fail("Modified recording accepted")


def test_csv_preserves_precision_repeated_knots_absence_and_calculation_universe(tmp_path, prepared, batch):
    scope = min(prepared.figure.tiles[0].panel.query.scopes, key=repr)
    t = 2.0000000137135
    knot = Series("history|a", "AoI", "s", (1., t, t, 3.), (0., .12345678901234567, 1e-14, None), scope=scope)
    mean = Series("m", "Mean", "s", (1., 3.), (1.3125, 1.3125), interval=True, kind="mean",
                  details=("n=2/3", "n=2/3"), scope=scope)
    panel = PanelSpec(StudySpec("aoi", frozenset({scope})), PlotStyle(age_unit="min", decimals=1),
                      (("m", CurveStyle(color="#ff0000")),), hidden=frozenset({"history|a"}),
                      highlighted=frozenset({"m"}))
    model = Prepared(Figure((Tile(panel, (2., 4.)),), formats=("csv",)), (PanelData((knot, mean)),))
    path, recipe = io.export_figure(model, (batch,), tmp_path, "detail", WorkControl())
    rows = _rows(path)
    assert len(rows) == 5
    assert rows[0]["value"] == "0.0" and rows[0]["in_window"] == rows[0]["missing"] == "0"
    assert rows[3]["value"] == "" and rows[3]["missing"] == "1"
    for i in range(4):
        assert float(rows[i]["time_s"]) == knot.x[i] and rows[i]["unit"] == "s"
        assert rows[i]["row"] == "reconstruction" and rows[i]["visible"] == "0"
        if i < 3:
            assert float(rows[i]["value"]) == knot.y[i]
    assert rows[-1]["row"] == "interval" and rows[-1]["time_s"] == "" and rows[-1]["highlighted"] == "1"
    assert rows[-1]["n"] == "2" and rows[-1]["potential"] == "3"
    io.validate_regeneration(model, recipe)
    different = replace(knot, y=(0., .12345678901234567, 2e-14, None))
    with pytest.raises(ValueError):
        io.validate_regeneration(replace(model, data=(PanelData((different, mean)),)), recipe)


@pytest.mark.parametrize("stage", ["hash", "csv", "recipe", "publish"])
def test_cancellation_keeps_destination_pristine(stage, tmp_path, prepared, batch):
    prepared = replace(prepared, figure=replace(prepared.figure, formats=("csv",)))
    destination = tmp_path / "results"
    def interrupt(n, total, current):
        if current == stage:
            control.cancel()
    control = WorkControl(interrupt)
    with pytest.raises(CancelledError):
        io.export_figure(prepared, (batch,), destination, "check", control)
    assert not list(destination.iterdir())


def test_error_and_late_conflict_roll_back_only_own_files(tmp_path, prepared, batch, monkeypatch):
    destination = tmp_path / "result"
    sample = replace(prepared, figure=replace(prepared.figure, formats=("csv", "svg")))
    def fail(*args):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setitem(io._DRIVERS, "svg", fail)
        with pytest.raises(OSError, match="disk full"):
            io.export_figure(sample, (batch,), destination, "check", WorkControl())
    assert not list(destination.iterdir())

    competitor = destination / "check.json"
    def compete(n, total, stage):
        if stage == "publish":
            competitor.write_text("external")
    with pytest.raises(FileExistsError):
        io.export_figure(replace(sample, figure=replace(sample.figure, formats=("csv",))),
                         (batch,), destination, "check", WorkControl(compete))
    assert tuple(destination.iterdir()) == (competitor,) and competitor.read_text() == "external"
    with pytest.raises(FileExistsError):
        io.export_figure(sample, (batch,), destination, "check", WorkControl())


def test_recipe_only_and_strict_validation(tmp_path, prepared, batch):
    ctrl = WorkControl()
    for name in ("../escape", "", "a:b", "test\\f", "CON", "lpt2.txt", "a.", "a|b"):
        with pytest.raises(ValueError):
            io.output_paths(prepared.figure, tmp_path, name)
    path, = io.export_figure(prepared, (batch,), tmp_path, "recipe", ctrl, only_recipe=True)
    assert list(tmp_path.glob("recipe.*")) == [path]
    assert io.output_paths(prepared.figure, tmp_path, "recipe", only_recipe=True) == (path,)
    with io.open_recipe(path, ctrl) as (saved, _):
        assert saved == prepared.figure
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["files"] == {} and raw["figure"]["formats"] == ["pdf", "svg", "png", "csv"]
    assert raw["version"] == 2
    for version, width, unknown in ((3, 1, {}), (1, float("inf"), {}), (1, 1, {"unknown": "name"})):
        broken = dict(raw, version=version, figure=dict(raw["figure"], width=width, **unknown))
        path.write_text(json.dumps(broken), encoding="utf-8")
        with pytest.raises(ValueError), io.open_recipe(path, ctrl):
            pytest.fail("Malformed recipe opened")
