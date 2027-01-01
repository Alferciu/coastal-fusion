"""Independent examples for historical Analysis, not copies of UI logic."""

from dataclasses import replace
import json
import sqlite3
import threading
import time

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.analysis_controls import format_age
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, Snapshot, TrackSnapshot
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_current_recording


def track(number, time, origin, *, confirmed=True, identity_origin=None, class_origin=None):
    return TrackSnapshot(number, confirmed, "confirmed" if confirmed else "candidate", time,
        (1000., 1., 500., 0.), ((1., 0., 0., 0.), (0., 1., 0., 0.),
        (0., 0., 1., 0.), (0., 0., 0., 1.)), origin, origin, 3,
        ("radar",), time-origin, identity="224000001" if identity_origin is not None else None,
        identity_source="ais" if identity_origin is not None else None, identity_at=identity_origin,
        identity_aoi=None if identity_origin is None else time-identity_origin,
        classification="Small boat" if class_origin is not None else None,
        classification_source="eoir" if class_origin is not None else None,
        classification_at=class_origin,
        classification_aoi=None if class_origin is None else time-class_origin)


def frame(time, *tracks):
    return Snapshot(time, tuple(tracks), (), MetricPoint(time, None, None, None, None,
        None, sum(t.confirmed for t in tracks), sum(not t.confirmed for t in tracks)), time)


@pytest.fixture
def recording(tmp_path):
    frames = [frame(9., track("TR001", 9., 8.25, identity_origin=8.25, class_origin=8.25)),
              frame(10., track("TR001", 10., 9.8, identity_origin=8.25, class_origin=8.25)),
              frame(11., track("TR002", 11., 10.75, confirmed=False)), frame(12.)]
    records = [ReportRecord("r1", "radar", "radar", 8.25, 8.4, .3,
        sent_at=8.4, received_at=8.7, incorporated_at=9., decision_at=9.,
        status="incorporated", association="updated", track_number="TR001"),
        ReportRecord("r2", "eoir", "eoir", 9., 9., 0., received_at=9., decision_at=10.,
            status="incorporated", association="ambiguous",
            reason="Several confirmed tracks are compatible with the bearing."),
        ReportRecord("r3", "radar", "radar", 8., 10., 0., received_at=10., decision_at=10.,
            status="rejected_out_of_sequence", reason="Older origin"),
        ReportRecord("r4", "ais", "ais", 10.75, 10.75, 0., received_at=10.8,
            status="pending_fusion")]
    return write_current_recording(tmp_path / "audit.sqlite", ScenarioConfig(vessels=[], sensors=[]),
        frames, records, [dict(kind="track_expired", track_number="TR001", time=10.5),
                         dict(kind="system_test", time=.00006, detail={"text": "x"*250})])


def test_small_positive_age_is_not_rounded_to_false_zero():
    assert format_age(.760) == "760.00 ms"
    assert format_age(.010) == "10.00 ms"
    assert format_age(.00006) == "0.06 ms"
    assert format_age(None) == "—"


def test_historical_selector_exists_at_start_and_includes_never_confirmed_trace(qtbot, recording):
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.open_recording(recording)
    qtbot.waitUntil(lambda: pane.aoi_track.findData("TR002") >= 0)
    assert pane.index == 0
    pane.aoi_track.setCurrentIndex(pane.aoi_track.findData("TR001"))
    pane.set_frame(3)
    assert pane.aoi_track.currentData() == "TR001"
    assert pane.metrics.item(0, 5).text() == "—"
    pane.set_frame(0)
    assert pane.aoi_track.findData("TR002") >= 0
    pane.close_recording()


def test_report_filter_distinguishes_processing_from_association(recording):
    with RecordingReader(recording) as reader:
        assert reader.report_total(category="associated") == 1
        assert reader.report_total(category="unassociated") == 1
        assert reader.report_total(category="rejected") == 1
        assert reader.report_total(category="pending") == 1
        assert [r.report_id for r in reader.reports(category="unassociated")] == ["r2"]
        assert reader.historical_track_numbers() == ["TR001", "TR002"]


def test_report_reason_summary_translates_without_changing_recorded_details(qtbot, recording):
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    set_language("es_ES", persist=False)
    pane.open_recording(recording)
    try:
        qtbot.waitUntil(lambda: pane.reports.rowCount() == 4)
        by_id = {pane.reports.item(index, 0).text(): index for index in range(pane.reports.rowCount())}
        candidate = pane.reports.item(by_id["r2"], 7)
        outside = pane.reports.item(by_id["r3"], 7)
        original = "Several confirmed tracks are compatible with the bearing."
        assert candidate.text() == "Ambigua" and outside.text() == "Fuera de secuencia"
        assert candidate.toolTip() == tr(original)
        assert candidate.data(QtCore.Qt.ItemDataRole.UserRole) == original
        set_language("en_GB", persist=False)
        assert candidate.text() == "Ambiguous" and outside.text() == "Out of sequence"
        assert candidate.toolTip() == original
        seen = []

        def inspect():
            dialog = QtWidgets.QApplication.activeModalWidget()
            seen.append(dialog.findChild(QtWidgets.QPlainTextEdit).toPlainText())
            dialog.reject()

        QtCore.QTimer.singleShot(20, inspect)
        pane.reports.open_details(by_id["r2"], 7)
        assert json.loads(seen[0])["reason"] == original
    finally:
        set_language("es_ES", persist=False)
        pane.close_recording()


def test_event_and_continuity_queries_are_paged_at_database_boundary(recording):
    with RecordingReader(recording) as reader:
        assert reader.event_total == 2
        assert len(reader.events(limit=1, offset=1)) == 1
        assert reader.continuity_total == 1
        rows = reader.continuity_summary(limit=1, offset=0)
        assert len(rows) == 1 and rows[0]["expired_at"] == 10.5
        assert reader.continuity_summary(limit=1, offset=1) == []


def test_source_name_comes_from_accepted_recorded_registration(recording):
    from coastal_fusion.config import SensorConfig
    from coastal_fusion.protocol import SapientCodec
    config = ScenarioConfig(vessels=[], sensors=[])
    codec = SapientCodec(config)
    accepted = SensorConfig(name="Received radar name")
    rejected = SensorConfig(name="Unaccepted name")
    with sqlite3.connect(recording) as connection:
        for source, valid in ((accepted, True), (rejected, False)):
            for content, direction, payload in (
                ("registration", "source_to_receiver", codec.registration(source).SerializeToString()),
                ("registration_ack", "receiver_to_source", codec.acknowledgement(source.source_id, accepted=valid).SerializeToString())):
                connection.execute("INSERT INTO frames(source_id,content,received_at,wall_received,direction,payload) VALUES(?,?,?,?,?,?)",
                    (source.source_id, content, 0., 0., direction, payload))
    with RecordingReader(recording) as reader:
        assert reader.source_names() == {accepted.source_id: "Received radar name"}


def test_reconstruction_uses_origin_and_exact_update_jump_without_rewriting_publications(qtbot, recording):
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.open_recording(recording)
    qtbot.waitUntil(lambda: pane._history_ready)
    pane.aoi_track.setCurrentIndex(pane.aoi_track.findData("TR001"))
    qtbot.waitUntil(lambda: pane._history_ready)
    # The combined reconstruction remains intact in the scientific history;
    # The chart displays source-position curves rather than this combined curve.
    ages = pane._history_cache['TR001']['ages']
    x, y = ages.evolution['position_aoi']
    # Before the update in cycle 10, age is 10-8.25; afterwards it is 10-9.8.
    assert [age for stamp, age in zip(x, y) if stamp == 10.] == pytest.approx([1.75, .2])
    assert [age for stamp, age in zip(x, y) if stamp == 10.5 and age == age] == pytest.approx([.7])
    assert all(not (stamp > 10.5 and age == age) for stamp, age in zip(x, y))
    original_x, original_y = ages.publication['position_aoi']
    assert original_x == [9., 10., 11., 12.]
    assert original_y[:2] == pytest.approx([.75, .2])
    with RecordingReader(recording) as reader:
        assert reader.snapshot(0).tracks[0].position_aoi == .75
        assert reader.snapshot(1).tracks[0].last_kinematic_at == 9.8
    pane.close_recording()


def test_detail_view_and_copy_keep_complete_unrounded_data(qtbot, recording, monkeypatch):
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.open_recording(recording)
    qtbot.waitUntil(lambda: pane.events.rowCount() == 2)
    assert pane.events.item(1, 0).text() == "00:00.000060"
    assert pane.events.item(1, 0).toolTip() == '6e-05 s'
    assert pane.events.item(1, 2).text() in ("System", "Sistema")
    assert pane.events.item(1, 3).text().endswith("…")
    pane.events.selectRow(1)
    class ClipboardSink:
        value = ""
        def setText(self, value):
            self.value = value
    clipboard = ClipboardSink()
    # Verify what the action copies without changing the user's OS clipboard.
    monkeypatch.setattr(QtWidgets.QApplication, "clipboard", lambda: clipboard)
    pane.events.copy_values()
    assert "x"*250 in clipboard.value
    seen = []
    def inspect():
        dialog = QtWidgets.QApplication.activeModalWidget()
        seen.append(dialog.findChild(QtWidgets.QPlainTextEdit).toPlainText())
        dialog.reject()
    QtCore.QTimer.singleShot(20, inspect)
    pane.events.open_details(1, 3)
    assert json.loads(seen[0])["time"] == .00006
    assert json.loads(seen[0])["detail"]["text"] == "x"*250
    pane.close_recording()


def test_large_pages_are_bounded_and_queries_run_off_the_gui_thread(qtbot, recording, monkeypatch):
    from coastal_fusion.analysis_queries import AnalysisQueries
    # A temporary current-schema recording, not a personal recording.
    with sqlite3.connect(recording) as connection:
        template = ReportRecord("", "radar", "radar", 8.25, 8.4, .3,
            sent_at=8.4, received_at=8.7, incorporated_at=9., decision_at=9.,
            status="incorporated", association="updated", track_number="TR001")
        from dataclasses import asdict
        rows = []
        for number in range(3000):
            value = asdict(replace(template, report_id=f"large-{number:06d}", message_text="SAPIENT "*400))
            rows.append(("radar", value["report_id"], 8.7, "TR001", "incorporated", json.dumps(value), None))
        connection.executemany("INSERT INTO reports(source_id,report_id,received_at,track_number,status,data,execution_id) VALUES(?,?,?,?,?,?,?)", rows)
        connection.executemany("INSERT INTO events(time,data) VALUES(?,?)",
            ((number/1000, json.dumps(dict(time=number/1000, kind="bulk", text="details "*400))) for number in range(3000)))
    gui_thread = threading.get_ident()
    observed = []
    original = AnalysisQueries.query
    def query(self, reader, kind, arguments):
        observed.append((kind, threading.get_ident()))
        return original(self, reader, kind, arguments)
    monkeypatch.setattr(AnalysisQueries, "query", query)
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.open_recording(recording)
    qtbot.waitUntil(lambda: pane.reports.rowCount() == 200 and pane.event_page.maximum() == 16)
    assert pane.page.minimum() == pane.event_page.minimum() == 1
    assert pane.page.maximum() == 16
    assert pane.continuity.rowCount() <= 200
    pane.page.setValue(2)
    pane.event_page.setValue(2)
    qtbot.waitUntil(lambda: pane.reports.item(0, 0).text() == "large-000196")
    assert pane.reports.rowCount() == pane.events.rowCount() == 200
    assert all(identifier != gui_thread for kind, identifier in observed)
    assert {kind for kind, _ in observed} >= {"history", "reports", "events", "continuity"}
    worker = pane._query_worker
    pane.close_recording()
    assert not worker.isRunning()


def test_changing_history_selection_keeps_playback_and_closing_cancels_worker(qtbot, recording):
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.open_recording(recording)
    qtbot.waitUntil(lambda: pane._history_ready)
    pane.toggle_play()
    anchor = (pane.index, pane._anchor_time, pane._anchor_wall)
    pane.aoi_track.setCurrentIndex(pane.aoi_track.findData("TR002"))
    assert (pane.index, pane._anchor_time, pane._anchor_wall) == anchor
    assert pane._playing and pane.timer.isActive()
    pane.stop_playback()
    worker = pane._query_worker
    pane.close_recording()
    assert pane._query_worker is None and not worker.isRunning()
    assert pane.reader is None and not pane.timer.isActive()


def test_closing_analysis_stops_deferred_map_work(qtbot, recording):
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    pane.show()
    pane.open_recording(recording)
    pane.map._view_changed()
    pane.map._released_drag_timer.start(0)
    assert pane.map._presentation_timer.isActive()
    assert pane.map._released_drag_timer.isActive()

    pane.close()

    assert pane.reader is None and pane._query_worker is None
    assert not pane.map._presentation_timer.isActive()
    assert not pane.map._released_drag_timer.isActive()
    pane.map._view_changed()
    assert not pane.map._presentation_timer.isActive()

