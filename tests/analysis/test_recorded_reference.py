"""Analysis displays only reference recorded at the selected publication."""

from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
import math
import sqlite3

import pytest

from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.config import MetricConfig, ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TruthPoint
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.i18n import tr
from coastal_fusion.recording import EvaluationWriter, RecordingReader, RecordingStore


def _record(path):
    store = RecordingStore(path, ScenarioConfig(metrics=MetricConfig(cutoff=40.)).to_dict(), "test")
    try:
        for time in range(5):
            metrics = MetricPoint(time, None, None, None, None, None, 0, 0)
            store.write_snapshot(Snapshot(time, (), (), metrics, last_processed_at=None))
    finally:
        store.close()


def test_reference_overlay_joins_only_exact_publication_and_handles_empty_sample(qtbot, tmp_path):
    path = tmp_path / "live.sqlite"
    _record(path)
    points = {
        time: TruthPoint("boat", time, (100 * time, 2., 500., 1.), "Small boat", "224000001")
        for time in (1, 2.5, 3)
    }
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE live_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        rows = [(0, "[]"), *((time, json.dumps([asdict(point)])) for time, point in points.items())]
        connection.executemany("INSERT INTO live_reference VALUES (?,?)", rows)
    digest = sha256(path.read_bytes()).digest()

    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    pane.resize(1300, 900)
    pane.show()
    try:
        pane.open_recording(path)
        qtbot.waitUntil(lambda: pane._history_ready)
        assert pane.truth_check.isEnabled() and not pane.truth_check.isChecked()
        pane.truth_check.setChecked(True)
        assert tr("Recorded reference: {count} positions", count=0) in pane.label.text()
        assert pane.frame(0).metrics.truth_count == 0
        assert pane.frame(0).metrics.gospa == 0
        assert pane.metrics.item(0, 1).text() == "0,000 m"
        for time in (1, 3):
            pane.slider.setValue(time)
            frame = pane.frame(pane.index)
            assert frame.time == time and frame.truth == (points[time],)
            assert frame.metrics.gospa == pytest.approx(math.sqrt(800))
            assert (frame.metrics.localisation, frame.metrics.missed, frame.metrics.false) == (0, 800, 0)
            assert pane.metrics.item(0, 1).text() == "28,284 m"
            assert any(item.isVisible() for item in pane.map.items_by_layer.get("truth", ()))
        for time in (2, 4):
            pane.slider.setValue(time)
            assert pane.frame(pane.index).metrics.truth_count is None
            assert pane.frame(pane.index).metrics.gospa is None
            assert tr("No reference at this recorded instant") in pane.label.text()
            assert not any(item.isVisible() for item in pane.map.items_by_layer.get("truth", ()))
        x, y = pane.gospa_line.getData()
        assert list(x[:2]) == [0, 1] and x[3] == 3 and math.isnan(x[2])
        assert list(y[:2]) == pytest.approx([0, math.sqrt(800)]) and math.isnan(y[2])
        pane.slider.setValue(3)
        pane.truth_check.setChecked(False)
        assert not any(item.isVisible() for item in pane.map.items_by_layer.get("truth", ()))
    finally:
        pane.close_recording()
        pane.dock_workspace.shutdown()
    assert sha256(path.read_bytes()).digest() == digest
    with RecordingReader(path) as reader:
        assert reader.snapshot(1).metrics.gospa is None


def test_analysis_uses_saved_total_and_components_without_recomputing(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "saved.sqlite"
    _record(path)
    point = TruthPoint("boat", 1, (100., 2., 500., 1.), "Small boat", "224000001")
    with RecordingReader(path) as reader:
        metrics = replace(reader.snapshot(1).metrics, gospa=25., localisation=625.,
                          missed=0., false=0., truth_count=1)
    with closing(EvaluationWriter(path)) as writer:
        writer.update_evaluation(1, (point,), asdict(metrics))
    digest = sha256(path.read_bytes()).digest()

    def forbid_compute(*_):
        pytest.fail("Analysis recomputed a stored GOSPA publication.")

    monkeypatch.setattr(GospaEvaluator, "compute", forbid_compute)
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    try:
        pane.open_recording(path)
        qtbot.waitUntil(lambda: pane._history_ready)
        assert pane.frame(1).metrics == metrics
        pane.set_frame(1)
        assert pane.metrics.item(0, 1).text() == "25,000 m"
        assert pane._gospa_hover_points == [(1., 25.)]
        assert pane._metric_details[1]["localisation"] == 625
    finally:
        pane.close_recording()
        pane.dock_workspace.shutdown()
    assert sha256(path.read_bytes()).digest() == digest


def test_autonomous_recording_explains_the_disabled_reference_toggle(qtbot, tmp_path):
    path = tmp_path / "autonomous.sqlite"
    _record(path)
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    try:
        pane.open_recording(path)
        assert not pane.truth_check.isEnabled()
        assert tr("No recorded reference") in pane.label.text()
        pane.slider.setValue(3)
        assert tr("No recorded reference") in pane.label.text()
    finally:
        pane.close_recording()
        pane.dock_workspace.shutdown()
