"""A track report viewer exposes only bounded, already-associated evidence."""
from dataclasses import replace
import hashlib
import json
import math

import pytest
from PySide6 import QtCore, QtWidgets
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage

from coastal_fusion.analysis_tables import DetailTable, PageBar
from coastal_fusion.associated_reports import AssociatedReportsDialog, associated_report_page, inspector_report_updates
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import ReportRecord
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.presentation import report_at_time
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.report_details import ReportDetails
from tests.recording_factory import write_current_recording


RADAR = "3d537c4b-59a1-4db9-9281-4ea44fc5a301"
AIS = "5b16be03-d45c-4a40-9177-1186a0dbf8e9"


def report(identifier, **changes):
    base = ReportRecord(identifier, RADAR, "radar", 1., 1., 0., sent_at=1.,
        received_at=1.2, incorporated_at=2., decision_at=2., status="incorporated",
        association="confirmed_update", track_number="TR001", values=(.5, 1200.),
        message_text="Original SAPIENT content\nrange_bearing { azimuth: 60 range: 1200 }",
        execution_id="world-1", observed_utc="2026-01-01T00:00:01Z", received_wall_at=1767225601.2)
    return replace(base, **changes)


def configuration():
    return ScenarioConfig(vessels=[], sensors=[
        SensorConfig(node_id=RADAR, name="Radar prepared"),
        SensorConfig(node_id=AIS, kind="ais", name="AIS prepared")])


@pytest.fixture
def causal_recording(tmp_path):
    records = [report("known"), report("undated", decision_at=None),
        report("future-decision", decision_at=12., message_text="FUTURE SECRET"),
        report("future-incorporation", incorporated_at=12.),
        report("future-reception", received_at=12.),
        report("future-origin", observed_at=12.),
        report("future-send", sent_at=12.), report("not-received", received_at=None),
        report("duplicate", status="duplicate", association="duplicate", incorporated_at=None),
        report("unassociated", track_number=None, association="unassociated"),
        report("other-track", track_number="TR002"),
        report("other-world", execution_id="world-2")]
    return write_current_recording(tmp_path / "associated.sqlite", configuration(), reports=records)


def test_only_associated_reports_available_at_cutoff_are_returned(causal_recording):
    with RecordingReader(causal_recording) as reader:
        result = associated_report_page(reader, "TR001", 5., execution_id="world-1")
    assert result["total"] == 2 and result["pages"] == 1
    assert [row["report_id"] for row in result["rows"]] == ["known", "undated"]
    assert all(row["status"] == "incorporated" and row["track_number"] == "TR001"
               for row in result["rows"])
    assert "FUTURE SECRET" not in json.dumps(result)
    assert not any(row["report_id"] == "duplicate" for row in result["rows"])


def test_exact_cutoff_includes_decision_while_earlier_time_does_not(causal_recording):
    with RecordingReader(causal_recording) as reader:
        before = associated_report_page(reader, "TR001", 1.99, execution_id="world-1")
        at = associated_report_page(reader, "TR001", 2., execution_id="world-1")
    assert before["total"] == 0 and before["rows"] == []
    assert [row["report_id"] for row in at["rows"]] == ["known", "undated"]


def test_execution_filter_does_not_mix_another_world(causal_recording):
    with RecordingReader(causal_recording) as reader:
        scoped = associated_report_page(reader, "TR001", 5., execution_id="world-2")
        unscoped = associated_report_page(reader, "TR001", 5.)
    assert [row["report_id"] for row in scoped["rows"]] == ["other-world"]
    assert unscoped["total"] == 3


def test_projection_keeps_original_message_and_full_clocks(causal_recording):
    with RecordingReader(causal_recording) as reader:
        row = associated_report_page(reader, "TR001", 5., execution_id="world-1")["rows"][0]
    assert row["message_text"] == report("known").message_text
    assert row["observed_utc"] == "2026-01-01T00:00:01Z"
    assert row["received_wall_at"] == 1767225601.2
    assert row["received_at"] == 1.2 and row["incorporated_at"] == row["decision_at"] == 2.
    assert row["execution_id"] == "world-1"


@pytest.mark.parametrize("cutoff", [None, True, math.inf, math.nan, "5"])
def test_invalid_cutoff_is_rejected_without_fabricating_a_time(causal_recording, cutoff):
    with RecordingReader(causal_recording) as reader:
        with pytest.raises(ValueError, match="finite relative session time"):
            associated_report_page(reader, "TR001", cutoff)


def test_sql_pages_are_bounded_and_source_action_filters_apply_before_count(tmp_path):
    records = [report(f"r-{index}", source_id=AIS if index % 2 else RADAR,
        kind="ais" if index % 2 else "radar",
        association="attribute_update" if index % 2 else "confirmed_update") for index in range(410)]
    path = write_current_recording(tmp_path / "many.sqlite", configuration(), reports=records)
    with RecordingReader(path) as reader:
        queries = []
        reader.connection.set_trace_callback(queries.append)
        first = associated_report_page(reader, "TR001", 5.)
        second = associated_report_page(reader, "TR001", 5., page=2)
        last = associated_report_page(reader, "TR001", 5., page=99)
        selected = associated_report_page(reader, "TR001", 5., source_id=AIS,
            association="attribute_update", page=2)
        absent = associated_report_page(reader, "TR001", 5., source_id=AIS, association="confirmed_update")
    assert [len(value["rows"]) for value in (first, second, last)] == [200, 200, 10]
    assert first["total"] == second["total"] == last["total"] == 410
    assert last["page"] == last["pages"] == 3
    assert first["rows"][-1]["report_id"] == "r-199" and second["rows"][0]["report_id"] == "r-200"
    assert selected["total"] == 205 and len(selected["rows"]) == 5
    assert all(row["source_id"] == AIS and row["association"] == "attribute_update"
               for row in selected["rows"])
    assert absent["total"] == 0
    page_queries = [query for query in queries if query.startswith("SELECT data FROM reports")]
    assert page_queries and all(" LIMIT 200 OFFSET " in query for query in page_queries)


def test_read_only_query_preserves_the_recording(causal_recording):
    before = hashlib.sha256(causal_recording.read_bytes()).hexdigest()
    with RecordingReader(causal_recording) as reader:
        associated_report_page(reader, "TR001", 5.)
        with pytest.raises(Exception, match="readonly"):
            reader.connection.execute("DELETE FROM reports")
        assert reader.report_count == 12
    assert hashlib.sha256(causal_recording.read_bytes()).hexdigest() == before


def test_sensor_updates_are_ordered_by_receipt_and_refresh_decisions_in_both_directions(tmp_path):
    records = [
        report("future-arrival", received_at=8., incorporated_at=9., decision_at=9.),
        report("first", received_at=2., incorporated_at=6., decision_at=6.),
        report("duplicate", received_at=3., incorporated_at=None, decision_at=7., status="duplicate"),
        report("rejected", received_at=4., incorporated_at=None, decision_at=5.,
               status="rejected_out_of_sequence", track_number=None),
        report("unassociated", received_at=5., incorporated_at=5., decision_at=5., track_number=None),
        report("loss", received_at=None, incorporated_at=None, status="dropped_channel"),
        report("other-sensor", source_id=AIS),
    ]
    path = write_current_recording(tmp_path / "source-updates.sqlite", configuration(), reports=records)
    with RecordingReader(path) as reader:
        def updates(time, since=None):
            return {record.report_id: (stamp, row, report_at_time(record, time))
                    for stamp, row, record in inspector_report_updates(
                        reader, None, time, None, source_id=RADAR, since=since)}

        before = updates(5.)
        forward = updates(7., since=5.)
        rewind = updates(5., since=7.)
    assert tuple(before) == ("first", "duplicate", "rejected", "unassociated")
    assert [entry[2]["status"] for entry in before.values()] == [
        "pending_fusion", "pending_fusion", "rejected_out_of_sequence", "incorporated"]
    assert before["unassociated"][2]["track_number"] is None
    assert before["first"][2]["track_number"] is None and forward["first"][2]["track_number"] == "TR001"
    assert before["first"][:2] == forward["first"][:2] == rewind["first"][:2]
    assert forward["duplicate"][2]["status"] == "duplicate"
    assert rewind == before


def test_sensor_updates_include_linked_and_unlinked_wire_rejections_without_crossing_executions(tmp_path):
    config = configuration()
    path = tmp_path / "wire-rejections.sqlite"
    store = RecordingStore(path, config.to_dict(), "test")
    message = SapientMessage(node_id=RADAR)
    message.timestamp.FromDatetime(config.timestamp(4.))
    message.detection_report.report_id = "repeated"
    message.detection_report.range_bearing.azimuth = 60.
    payload = message.SerializeToString()
    try:
        store.execution_id = "world-1"
        store.write_event({"kind": "execution_started", "time": 0., "execution_id": "world-1"})
        first_frame = store.write_frame(RADAR, "detection_report", 5., 10., payload)
        store.add_report(report("repeated", observed_at=4., received_at=5.,
            incorporated_at=5., decision_at=5., received_wall_at=10., message_text=str(message)))
        repeated_frame = store.write_frame(RADAR, "detection_report", 5., 11., payload)
        store.write_event({"kind": "duplicate_report_received", "time": 5., "source_id": RADAR,
            "report_id": "repeated", "error": "A previously received identifier."})

        store.execution_id = "world-2"
        store.write_event({"kind": "execution_started", "time": 5., "execution_id": "world-2"})
        store.write_frame(RADAR, "detection_report", 5., 12., payload)  # No rejection in this execution.
        message.detection_report.report_id = "malformed"
        malformed = message.SerializeToString() + b"\xff"  # Partial message, original size retained.
        invalid_frame = store.write_frame(RADAR, "detection_report", 5., 13., malformed)
        store.write_event({"kind": "rejected_message", "time": 5., "source_id": RADAR,
            "frame_id": invalid_frame, "error": "Malformed wire payload."})
        control_frame = store.write_frame(RADAR, "status_report", 5., 14., b"\xff")
        store.write_event({"kind": "rejected_message", "time": 5., "source_id": RADAR,
            "frame_id": control_frame, "error": "Control frame only."})
    finally:
        store.close()

    with RecordingReader(path) as reader:
        entries = inspector_report_updates(reader, None, 5., None, source_id=RADAR, source_kind="radar")
        unchanged = inspector_report_updates(reader, None, 6., None, source_id=RADAR, since=5.1)
        assert reader.report_count == 1
    assert first_frame < repeated_frame < invalid_frame
    assert unchanged == []
    assert [row for _, row, _ in entries] == [1, -repeated_frame, -invalid_frame]
    assert [record.status for _, _, record in entries] == ["incorporated", "duplicate", "invalid"]
    assert entries[1][2].reason == "A previously received identifier."
    assert entries[2][2].reason == "Malformed wire payload."
    assert entries[2][2].payload_bytes == len(malformed)
    assert entries[2][2].execution_id == "world-2"


def test_dialog_reuses_existing_table_viewer_and_page_controls(qtbot, causal_recording):
    dialog = AssociatedReportsDialog(causal_recording, "TR001", 5., execution_id="world-1")
    qtbot.addWidget(dialog)
    assert isinstance(dialog.table, DetailTable) and isinstance(dialog.pages, PageBar)
    assert dialog.table.rowCount() == 2 and dialog.pages.page.maximum() == 1
    assert "TR001" in dialog.windowTitle() and "00:05.000" in dialog.scope_label.text()
    assert dialog.source_filter.findData(RADAR) >= 0 and dialog.source_filter.findData(AIS) == -1
    dialog.source_filter.setCurrentIndex(dialog.source_filter.findData(RADAR))
    set_language('en_GB', persist=False)
    assert dialog.windowTitle() == 'Associated reports · TR001'
    assert dialog.source_filter.itemText(0) == 'All sources'
    assert dialog.source_filter.currentText() == 'Radar prepared'
    assert dialog.pages.previous.text() == 'Previous'
    set_language('es_ES', persist=False)
    assert dialog.windowTitle() == 'Informes asociados · TR001'
    assert dialog.source_filter.itemText(0) == tr('All sources')
    assert dialog.source_filter.currentText() == 'Radar prepared'
    assert dialog.table.rowCount() == 2
    dialog.reject()
    assert dialog.reader.connection is None


def test_dialog_source_names_do_not_scan_future_registration_or_configuration(qtbot, tmp_path, monkeypatch):
    future = configuration().to_dict()
    future["sensors"][0]["name"] = "FUTURE SOURCE NAME"
    path = write_current_recording(tmp_path / "future-names.sqlite", configuration(),
        reports=[report("known")], executions=[{"id": "future", "number": 2,
            "session_start": 20., "session_end": None, "configuration": future}])
    monkeypatch.setattr(RecordingReader, "source_names", lambda *_: pytest.fail("Unbounded future names queried"))
    dialog = AssociatedReportsDialog(path, "TR001", 5.)
    qtbot.addWidget(dialog)
    assert dialog.source_filter.itemText(dialog.source_filter.findData(RADAR)) == "Radar prepared"
    assert "FUTURE SOURCE NAME" not in str(dialog.table._details)
    dialog.close()


def test_dialog_filters_reset_page_and_display_only_the_selected_source(qtbot, tmp_path):
    records = [report(f"r-{index}", source_id=AIS if index % 2 else RADAR,
        kind="ais" if index % 2 else "radar",
        association="attribute_update" if index % 2 else "confirmed_update") for index in range(410)]
    path = write_current_recording(tmp_path / "dialog-many.sqlite", configuration(), reports=records)
    dialog = AssociatedReportsDialog(path, "TR001", 5.)
    qtbot.addWidget(dialog)
    dialog.pages.page.setValue(3)
    assert dialog.table.rowCount() == 10
    dialog.source_filter.setCurrentIndex(dialog.source_filter.findData(AIS))
    assert dialog.pages.page.value() == 1 and dialog.pages.page.maximum() == 2
    assert dialog.table.rowCount() == 200 and all(row["source_id"] == AIS for row in dialog.table._details)
    dialog.pages.next.click()
    assert dialog.pages.page.value() == 2 and dialog.table.rowCount() == 5
    dialog.decision_filter.setCurrentIndex(dialog.decision_filter.findData("confirmed_update"))
    assert dialog.pages.page.value() == 1 and dialog.table.rowCount() == 0
    dialog.close()


def test_associated_reports_open_the_same_structured_detail_with_optional_raw_message(qtbot, causal_recording):
    dialog = AssociatedReportsDialog(causal_recording, "TR001", 5., execution_id="world-1")
    qtbot.addWidget(dialog)
    detail = dialog.table.open_details(0, 0)
    panel = detail.findChild(ReportDetails)
    assert panel.original_fields.fields
    fields = panel.processing_fields.fields
    assert fields['received_at'][1].toolTip() == '1.2 s'
    assert fields['incorporated_at'][1].toolTip() == '2.0 s'
    assert panel.findChild(QtWidgets.QPlainTextEdit) is None
    panel.raw_button.click()
    view = panel.raw_dialog.findChild(QtWidgets.QPlainTextEdit)
    assert view.toPlainText() == report("known").message_text
    assert "FUTURE SECRET" not in view.toPlainText()
    panel.raw_dialog.close()
    detail.close()
    dialog.close()


def test_parent_close_releases_dialog_reader_without_worker_threads(qtbot, causal_recording):
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    dialog = AssociatedReportsDialog(causal_recording, "TR001", 5., parent=parent)
    qtbot.addWidget(dialog)
    parent.show()
    dialog.show()
    parent.close()
    assert dialog.reader.connection is None
    assert not dialog.isVisible()
