"""Analysis must not lose a usable recording or expose a stale result."""
from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import sqlite3
import threading

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.analysis_queries import AnalysisQueries
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TruthPoint
from coastal_fusion.recording import RecordingReader, RecordingStore
from tests.recording_factory import write_current_recording


def _snapshots():
    for time in (0., .125, 3., 12.5):
        yield Snapshot(time, (), (), MetricPoint(time, None, None, None, None, None, 0, 0), None)


@pytest.fixture
def pane(qtbot, tmp_path):
    source = write_current_recording(tmp_path / "source.sqlite", ScenarioConfig(), _snapshots())
    view = AnalysisPane({})
    qtbot.addWidget(view)
    view.open_recording(source, cursor_time=3.1)
    qtbot.waitUntil(lambda: view._history_ready)
    yield view
    view.close_recording()
    view.dock_workspace.shutdown()


@pytest.mark.parametrize("damage", [
    "DELETE FROM metadata WHERE key='configuration'",
    """UPDATE metadata SET data='{"metrics":[]}' WHERE key='configuration'""",
    "DROP TABLE reports",
    "DELETE FROM snapshots WHERE id=2",
    "UPDATE snapshots SET time=-2 WHERE id=2",
    "UPDATE snapshots SET data='{}' WHERE id=2",
    "UPDATE snapshots SET data=json_set(data,'$.tracks',json('[{}]')) WHERE id=2",
    "INSERT INTO reports(data) VALUES('{}')",
    "INSERT INTO events(data) VALUES('null')",
])
def test_failed_open_keeps_previous_reader_worker_and_display(pane, tmp_path, damage):
    path = write_current_recording(tmp_path / "invalid.sqlite", ScenarioConfig(), _snapshots())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(damage)
    previous, worker = pane.reader, pane._query_worker
    snapshot, history = pane.map.snapshot, pane._history_cache[None]
    with pytest.raises(ValueError):
        pane.open_recording(path)
    assert pane.reader is previous and previous.snapshot(2).time == 3.
    assert pane._query_worker is worker and worker.isRunning()
    assert pane.map.snapshot == snapshot and pane.index == pane.slider.value() == 2
    assert pane._history_cache[None] is history


@pytest.mark.parametrize("locale", ["es_ES", "en_GB"])
def test_header_wraps_at_current_text_width_without_losing_actions(qtbot, pane, locale):
    from coastal_fusion import i18n

    i18n.set_language(locale, persist=False)
    buttons = (pane.open_button, pane.open_batch_button, pane.close_button, pane.export_button,
               pane.play_button, pane.restart_button, pane.previous_button, pane.next_button, pane.rate)
    pane.show()
    initial = pane.reader
    wide = pane.layout().itemAt(0).sizeHint().width() + 60
    for width in (wide, wide * 2 // 3, wide):
        pane.resize(width, 720)
        qtbot.waitUntil(lambda: pane.width() == width)
        pane.layout().activate()
        rects = [button.geometry() for button in buttons]
        assert all(pane.rect().contains(rect) and rect.bottom() < pane.truth_check.y() for rect in rects)
        assert all(not rect.intersects(other) for i, rect in enumerate(rects) for other in rects[:i])
        assert (rects[-1].top() > rects[0].bottom()) == (width < wide)
        assert pane.reader is initial and pane.index == 2


def test_damaged_variant_keeps_cursor_and_restores_selector(qtbot, tmp_path, pane):
    # Just the SQLite schema and synthetic publication rows. No capture or replay.
    from coastal_fusion.campaign_store import _SCHEMA
    from coastal_fusion.batch_export import AOI_COLUMNS
    config = ScenarioConfig()
    path = write_current_recording(tmp_path / "variants.sqlite", config, _snapshots())
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(_SCHEMA)
        db.execute("CREATE TABLE campaign_reference(time REAL PRIMARY KEY,truth TEXT NOT NULL)")
        for key in ("first", "second"):
            metadata = dict(id=key, policy="immediate", status="completed", configuration=config.to_dict())
            db.execute("INSERT INTO campaign_variants VALUES (?,?)", (key, json.dumps(metadata)))
            db.execute("INSERT INTO variant_snapshots SELECT ?,id,time,data FROM snapshots", (key,))
            flags = dict.fromkeys(AOI_COLUMNS.values(), False)
            flags.update(publication=True, reference=False, confirmed_tracks=0)
            db.execute("""INSERT INTO variant_evaluations
                          SELECT ?,time,1,0,json_extract(data,'$.metrics'),?,? FROM snapshots""",
                       (key, json.dumps(dict.fromkeys(AOI_COLUMNS.values())), json.dumps(flags)))
        db.execute("UPDATE variant_snapshots SET data='{}' WHERE id=2 AND variant_id='second'")
    pane.open_recording(path, cursor_time=3.)
    qtbot.waitUntil(lambda: pane._history_ready)
    worker, previous = pane._query_worker, pane.reader
    pane.track_filter.setText("TR001")
    pane.variant_selector.setCurrentIndex(1)
    assert previous.variant == pane.variant_selector.currentData() == "first"
    assert pane.reader is previous and pane._query_worker is worker and worker.isRunning()
    assert pane.index == 2 and pane.track_filter.text() == "TR001"
    assert pane.query_status.text()


def test_read_only_window_matches_reference_overlay_and_preserves_absence(tmp_path):
    path = tmp_path / "overlay.sqlite"
    frames = list(_snapshots())
    truth = TruthPoint("boat", .125, (1., 2., 3., 4.), "boat", "123")
    frames[1] = replace(frames[1], truth=(truth,), metrics=replace(
        frames[1].metrics, gospa=7.125, localisation=50.765625, missed=0., false=0., truth_count=1))
    write_current_recording(path, ScenarioConfig(), frames)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE live_reference(time REAL PRIMARY KEY,truth TEXT NOT NULL)")
        db.executemany("INSERT INTO live_reference VALUES (?, '[]')", ((.125,), (3.,)))
    digest = sha256(path.read_bytes()).digest()
    with RecordingReader(path) as reader:
        assert reader.validate_for_analysis() == 4
        rows = list(reader.iter_analysis_snapshots())
        assert rows == [reader.snapshot(i) for i in range(4)]
        assert [row.metrics.truth_count for row in rows] == [None, 1, 0, None]
        assert rows[1].metrics.gospa == 7.125
        assert list(reader.iter_analysis_snapshots(start=.125, end=3.)) == rows[1:3]
        assert list(reader.iter_analysis_snapshots(start=.126, end=2.)) == []
        with pytest.raises(ValueError):
            list(reader.iter_analysis_snapshots(start=3., end=.125))
        with pytest.raises(sqlite3.OperationalError):
            reader.connection.execute("DELETE FROM snapshots")
    assert sha256(path.read_bytes()).digest() == digest


def test_archive_opt_in_creates_no_sqlite_sidecars_and_rejects_journals(tmp_path):
    archive = tmp_path / "archived.sqlite"
    RecordingStore(archive, {}, "example").close()
    with RecordingReader(archive, immutable=True) as reader:
        assert reader.validate_for_analysis() == 0
    assert list(tmp_path.iterdir()) == [archive]
    archive.with_name(archive.name + "-wal").touch()
    with pytest.raises(ValueError, match="journal"):
        RecordingReader(archive, immutable=True)


def test_cancelled_validation_releases_transaction_and_reports_progress(tmp_path):
    source = write_current_recording(tmp_path / "cancel.sqlite", ScenarioConfig(), _snapshots())
    progress = []

    def observe(done, total, stage):
        progress.append((done, total, stage))
        if done == 2:
            control.cancel()

    control = WorkControl(observe)
    with RecordingReader(source) as reader:
        with pytest.raises(CancelledError):
            reader.validate_for_analysis(control=control)
        assert progress[-1] == (2, 4, "validate")
        assert not reader.connection.in_transaction
        assert reader.validate_for_analysis() == 4


def test_cancelling_a_long_check_preserves_the_open_session(pane, monkeypatch):
    previous = pane.reader
    cancelled = threading.Event()

    def slow_check(self, *, control):
        for _ in range(200):
            if control.cancelled:
                cancelled.set()
                control.checkpoint()
            cancelled.wait(.01)
        return 0

    monkeypatch.setattr(RecordingReader, "validate_for_analysis", slow_check)
    QtCore.QTimer.singleShot(100, lambda: QtWidgets.QApplication.activeModalWidget().reject())
    pane.open_recording(previous.path)
    assert cancelled.is_set()
    assert pane.reader is previous and pane.index == 2
    assert pane._query_worker.isRunning()


def test_superseded_history_stops_without_cancelling_another_panel(pane, qtbot, monkeypatch):
    started, release = threading.Event(), threading.Event()
    original = RecordingReader.iter_publications
    counts, results = [], []

    def slow_first_read(reader):
        slot = len(counts)
        counts.append(0)
        for frame in original(reader):
            if slot == 0:
                started.set()
                assert release.wait(5)
            counts[slot] += 1
            yield frame

    monkeypatch.setattr(RecordingReader, "iter_publications", slow_first_read)
    worker = AnalysisQueries(pane.reader.path)
    worker.completed.connect(lambda kind, token, result, error: results.append((token, error)))
    worker.start()
    try:
        worker.request("history", 1, panel="left")
        qtbot.waitUntil(started.is_set)
        worker.request("history", 2, panel="right")
        worker.request("history", 3, panel="left")
        worker.request("history", 4, panel="left")
        release.set()
        qtbot.waitUntil(lambda: len(results) >= 2)
        assert results == [(2, None), (4, None)]
        assert counts == [1, 4, 4]
    finally:
        release.set()
        worker.stop()
