"""Drive the real reader, StudyJobs queue and desktop with deterministic interleavings."""
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
import json
import sqlite3
from threading import Event

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.analysis_queries import RecordingCheck
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.recording_dialog import RecordingManagerDialog
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_jobs import StudySession
from coastal_fusion.study_models import CurveStyle
from tests.analysis.test_sources import _snapshots
from tests.recording_factory import write_current_recording


def recording(folder, name, *, pending=False):
    frames = list(_snapshots())
    stored = [replace(s, truth=(), metrics=replace(s.metrics, gospa=None),
                      tracks=tuple(replace(t, identity="123", identity_at=t.time, identity_aoi=0.,
                                           identity_source="ais") for t in s.tracks))
              for s in frames] if pending else frames
    path = write_current_recording(folder / f"{name}.sqlite", ScenarioConfig(), stored,
                                   name=name, session_id=name)
    if pending:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE live_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)")
            db.executemany("INSERT INTO live_reference VALUES (?,?)",
                           [(s.time, json.dumps([asdict(p) for p in s.truth])) for s in frames])
    return path.resolve()


@pytest.fixture
def desktop(qtbot, tmp_path, monkeypatch):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()  # Each test decides when the desktop consumes finished writes.
    window.resize(1300, 800)
    window.show()
    window.spaces.setCurrentIndex(2)
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    yield window
    window.close()
    assert not warnings


def settle(qtbot, pane, path):
    qtbot.waitUntil(lambda: pane.loading is None and pane.reader is not None
                    and pane.recording.ready and not pane.recording.jobs.pending, timeout=10000)
    assert pane.recording_source.path == path
    assert pane.recording is pane.source.currentData() is pane.active
    assert pane.source.currentData().name == path.stem
    assert pane.reader.metadata["session_id"] == path.stem


@contextmanager
def hold_first_open(monkeypatch, path):
    entered, release, finished = Event(), Event(), Event()
    original = StudySession.open

    def controlled(self, control, *args, **kwargs):
        if kwargs.get("path") != path or entered.is_set():
            return original(self, control, *args, **kwargs)
        entered.set()
        try:
            assert release.wait(12)
            return original(self, control, *args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(StudySession, "open", controlled)
    try:
        yield entered, release, finished
    finally:
        release.set()


def test_last_valid_manager_request_wins_and_releases_superseded_worker(desktop, qtbot, tmp_path, monkeypatch):
    a = desktop.analysis
    first, second, last = (recording(tmp_path, name) for name in ("A", "B", "C"))
    with hold_first_open(monkeypatch, first) as (entered, release, finished):
        a.open_recording(first)
        qtbot.waitUntil(entered.is_set)
        old = a.loading
        assert old is a.source.currentData()
        assert a.open_button.isEnabled()
        a.open_recording(first, cursor_time=.25)
        assert a.recording is old and a.index == 1
        with pytest.raises(ValueError):
            a.open_recording(tmp_path / "missing.sqlite")
        assert a.recording is old
        a.open_recording(second)
        dialog = RecordingManagerDialog(desktop)
        qtbot.addWidget(dialog)
        dialog.open_requested.connect(desktop._open_managed_recording)
        dialog.show()
        dialog.table.selectRow(next(i for i, row in enumerate(dialog.rows) if row["path"] == last))
        button = next(b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text() == "Abrir seleccionada")
        qtbot.mouseClick(button, QtCore.Qt.LeftButton)
        assert dialog.result() == QtWidgets.QDialog.Accepted
        assert a.recording_source.path == last and a.source.currentData() is a.recording
        release.set()
        qtbot.waitUntil(finished.is_set)
        settle(qtbot, a, last)
        assert old.jobs.pool is None and not old.jobs.pending
        assert old not in a.sources
        assert a.stack.currentWidget() is a.recording.page
        assert all(scope.source == a.recording_source.info.fingerprint for scope in a.recording.page.scopes)


def test_close_pending_load_restores_previous_selection(desktop, qtbot, tmp_path, monkeypatch):
    a = desktop.analysis
    first, second = recording(tmp_path, "A"), recording(tmp_path, "B")
    a.open_recording(first, cursor_time=.25)
    settle(qtbot, a, first)
    with hold_first_open(monkeypatch, second) as (entered, release, finished):
        a.open_recording(second)
        qtbot.waitUntil(entered.is_set)
        assert a.close_button.isVisible()
        a.close_button.click()
        release.set()
        qtbot.waitUntil(finished.is_set)
        settle(qtbot, a, first)
        assert a.index == 1 and len(a.sources) == 1


def test_immediate_reopen_reads_all_publications_while_first_study_is_pending(desktop, qtbot, tmp_path, monkeypatch):
    a = desktop.analysis
    path = (tmp_path / "Growing.sqlite").resolve()
    store = RecordingStore(path, ScenarioConfig().to_dict(), path.stem)
    store.set_metadata("recording_name", path.stem)
    first, second, last = _snapshots()
    with hold_first_open(monkeypatch, path) as (entered, release, finished):
        try:
            store.write_snapshot(first)
            store.write_snapshot(second)
            a.open_recording(path)
            qtbot.waitUntil(entered.is_set)
            assert a.frame_count == 2
            store.write_snapshot(last)
        finally:
            store.close()
        a.open_recording(path)
        assert a.frame_count == 3
        release.set()
        qtbot.waitUntil(finished.is_set)
        settle(qtbot, a, path)
        with RecordingReader(path) as reader:
            assert a.frame_count == reader.snapshot_count
            assert [a.frame(i) for i in range(3)] == [reader.snapshot(i) for i in range(3)]


def test_request_inside_validation_dialog_is_not_lost(desktop, qtbot, tmp_path, monkeypatch):
    a = desktop.analysis
    first, second = recording(tmp_path, "A"), recording(tmp_path, "B")
    release = Event()
    original = RecordingCheck.run

    def blocked(check):
        if check.path == first:
            assert release.wait(10)
        original(check)

    def choose():
        try:
            assert a._opening is not None
            a.open_recording(second, cursor_time=.25)
        finally:
            release.set()

    monkeypatch.setattr(RecordingCheck, "run", blocked)
    QtCore.QTimer.singleShot(0, choose)
    a.open_recording(first)
    qtbot.waitUntil(lambda: a.recording_source is not None and a.recording_source.path == second)
    settle(qtbot, a, second)
    assert a.index == 1


def evaluate(desktop, qtbot, path):
    desktop._queue_recording_evaluation(path)
    future = desktop._recording_evaluations[path]
    qtbot.waitUntil(future.done, timeout=8000)
    assert future.result() == 3


@pytest.mark.parametrize("poll_in_dialog", [False, True])
def test_write_during_first_integrity_scan_is_rechecked(desktop, qtbot, tmp_path, monkeypatch, poll_in_dialog):
    a = desktop.analysis
    path = recording(tmp_path, "A", pending=True)
    original = RecordingSource._describe
    entered, release = Event(), Event()

    def blocked(source, digest):
        original(source, digest)
        if source.path == path and not entered.is_set():
            entered.set()
            assert release.wait(20)

    def write():
        try:
            assert entered.wait(5)
            desktop._queue_recording_evaluation(path)
            assert desktop._recording_evaluations[path].result(timeout=8) == 3
            if poll_in_dialog:
                desktop._show_recording_evaluation_results()
        finally:
            release.set()

    monkeypatch.setattr(RecordingSource, "_describe", blocked)
    QtCore.QTimer.singleShot(0, write)
    a.open_recording(path, cursor_time=.25, show_reference=True)
    desktop._show_recording_evaluation_results()
    settle(qtbot, a, path)
    assert len(a.sources) == 1 and a.index == 1 and a.truth_check.isChecked()
    assert a.frame(a.index).metrics.gospa == 0.


@pytest.mark.parametrize("poll_first", [False, True])
def test_local_evaluation_and_open_finish_in_either_order(desktop, qtbot, tmp_path, monkeypatch, poll_first):
    a = desktop.analysis
    path = recording(tmp_path, "A", pending=True)
    opened = []
    a.recording_opened.connect(lambda: opened.append(a.reader))
    with hold_first_open(monkeypatch, path) as (entered, release, finished):
        a.open_recording(path, cursor_time=.25, show_reference=True)
        qtbot.waitUntil(entered.is_set)
        original = a.reader
        assert a.frame(a.index).metrics.gospa is None
        evaluate(desktop, qtbot, path)
        if not poll_first:
            release.set()
            qtbot.waitUntil(lambda: not a.loading.jobs.pending)
            assert a.reader is original
        desktop._show_recording_evaluation_results()
        release.set()
        qtbot.waitUntil(finished.is_set)
        settle(qtbot, a, path)
        desktop._show_recording_evaluation_results()
        assert opened == [original, a.reader] and a.reader is not original
        assert len(a.sources) == 1 and a.truth_check.isChecked()
        assert a.frame(a.index).time == .25 and a.frame(a.index).metrics.gospa == 0.
        assert any(p.spec.query.metric == "gospa" and p.entries for p in a.recording.page.panels)


def test_reload_preserves_tables_chart_selection_and_map(desktop, qtbot, tmp_path):
    a = desktop.analysis
    background = recording(tmp_path, "B")
    a.open_recording(background)
    settle(qtbot, a, background)
    path = recording(tmp_path, "A", pending=True)
    a.open_recording(path, cursor_time=.25, show_reference=True)
    settle(qtbot, a, path)
    page = a.recording.page
    panel = next(p for p in page.panels if p.spec.query.metric == "aoi")
    page.activate(panel)
    page.calculate(panel, replace(panel.spec.query, mode="individual",
                                  attributes=("position", "ais_identity")))
    settle(qtbot, a, path)
    keys = {s.attribute: s.key for s in panel.entries}
    page.visual([keys["position"]], [keys["ais_identity"]])
    page.navigate(panel, .12, .38)
    style = CurveStyle(color="#ff0000", width=2.)
    panel.spec = replace(panel.spec, title="Personalizada", overrides=((keys["ais_identity"], style),))
    a.table_button.click()
    a.tabs.setCurrentIndex(1)
    a.track_filter.setText("TR001")
    a._add("map")
    settle(qtbot, a, path)
    m = a.recording.map_page
    m.select("track", "TR001")
    old = a.reader
    opened = []
    a.recording_opened.connect(lambda: opened.append(a.recording_source.path))
    evaluate(desktop, qtbot, path)
    desktop._show_recording_evaluation_results()
    settle(qtbot, a, path)
    assert a.reader is not old and a.frame(a.index).time == .25
    assert opened == [path] and len(a.sources) == 2
    assert a.truth_check.isChecked() and a.recording.tables
    assert a.tabs.currentIndex() == 1 and a.track_filter.text() == "TR001"
    assert a.stack.currentWidget() is a.recording.map_page
    assert a.recording.map_page.selection == ("track", "TR001")
    assert a.recording.map_page.spec.scope.source == a.recording_source.info.fingerprint
    restored = next(p for p in a.recording.page.panels if p.spec.title == "Personalizada")
    new_keys = {s.attribute: s.key for s in restored.entries}
    assert new_keys.keys() == keys.keys() and set(new_keys.values()).isdisjoint(keys.values())
    assert restored.spec.hidden == {new_keys["position"]}
    assert restored.spec.highlighted == {new_keys["ais_identity"]}
    assert dict(restored.spec.overrides)[new_keys["ais_identity"]] == style
    assert set(dict(restored.spec.overrides)) <= {s.key for s in restored.entries}
    assert restored.chart.time_range == pytest.approx((.12, .38))
    assert any(p.spec.query.metric == "gospa" and p.entries for p in a.recording.page.panels)


def test_cancel_changed_evaluation_retires_stale_reader(desktop, qtbot, tmp_path, monkeypatch):
    a = desktop.analysis
    first, second = recording(tmp_path, "A"), recording(tmp_path, "B", pending=True)
    for path in (first, second):
        a.open_recording(path)
        settle(qtbot, a, path)
    old = a.recording
    evaluate(desktop, qtbot, second)
    monkeypatch.setattr(a, "_check_recording", lambda *args: None)
    desktop._show_recording_evaluation_results()
    assert old not in a.sources and old.jobs.pool is None
    settle(qtbot, a, first)


@pytest.mark.parametrize("close", [False, True])
def test_old_evaluation_does_not_take_focus_or_reopen_closed_source(desktop, qtbot, tmp_path, close):
    a = desktop.analysis
    first, second = recording(tmp_path, "A", pending=True), recording(tmp_path, "B")
    a.open_recording(first, cursor_time=.25)
    settle(qtbot, a, first)
    if close:
        a.close_active()
    a.open_recording(second)
    settle(qtbot, a, second)
    evaluate(desktop, qtbot, first)
    desktop._show_recording_evaluation_results()
    settle(qtbot, a, second)
    assert len(a.sources) == (1 if close else 2) and a.index == 0
    with RecordingReader(first) as reader:
        assert reader.snapshot(1).metrics.gospa == 0.
    if not close:
        a.source.activated.emit(0)
        qtbot.waitUntil(lambda: a.reader is not None and a.frame(a.index).metrics.gospa is not None)
        settle(qtbot, a, first)
        assert a.frame(a.index).time == .25
