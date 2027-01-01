"""Read-only inspection of track associations and sensor receipts."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import sqlite3

from google.protobuf.message import DecodeError
from PySide6 import QtCore, QtWidgets
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage

from .analysis_comparison import variant_label
from .analysis_controls import format_time
from .analysis_tables import DetailTable, PageBar
from .domain import ReportRecord
from .i18n import register_translations, signals, tr, translate_widget_tree
from .presentation import EPSILON, report_at_time
from .recording import RecordingReader, report_from_dict
from .report_details import open_report_detail
from .source_inspection import duplicate_report_entries_at
from .track_identity import canonical_track_number


PAGE_SIZE = 200

register_translations({
    "Associated reports · {track}": "Informes asociados · {track}",
    "Track {track} · information incorporated through relative session time {time}":
        "Traza {track} · información incorporada hasta el instante relativo de sesión {time}",
    "All sources": "Todas las fuentes",
    "All association decisions": "Todas las decisiones de asociación",
    "Association decision": "Decisión de asociación",
    "Relative session times. Duplicate receptions are listed separately in the Inspector.":
        "Tiempos relativos de sesión. Las recepciones duplicadas se muestran aparte en el Inspector.",
    "Associated report query failed: {error}": "Error al consultar informes asociados: {error}",
})


def _scope(reader, track_number, at_time, execution_id=None, source_id=None, association=None):
    track_number = canonical_track_number(track_number)
    if track_number is None:
        raise ValueError("An associated report query requires a track identifier.")
    if isinstance(at_time, bool) or not isinstance(at_time, (int, float)) or not math.isfinite(at_time):
        raise ValueError("The report cutoff must be a finite relative session time.")
    where, parameters = reader._report_selection(track_number=track_number, source_id=source_id,
        execution_id=execution_id, category="associated")
    # The final stored association is not evidence that it existed earlier.
    # NULL decision times are governed by the recorded incorporation.
    cutoff = at_time + EPSILON
    clauses = ["json_extract(data,'$.observed_at')<=?", "received_at<=?",
        "json_extract(data,'$.incorporated_at')<=?",
        "(json_extract(data,'$.decision_at') IS NULL OR json_extract(data,'$.decision_at')<=?)",
        "(json_extract(data,'$.sent_at') IS NULL OR json_extract(data,'$.sent_at')<=?)"]
    parameters.extend([cutoff] * len(clauses))
    if association is not None:
        clauses.append("json_extract(data,'$.association')=?")
        parameters.append(association)
    return where + " AND " + " AND ".join(clauses), parameters


def associated_report_page(reader, track_number, at_time, *, execution_id=None,
                           source_id=None, association=None, page=1):
    """Return at most 200 causal projected records; never replay tracking."""
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValueError("The report page must be a positive integer.")
    where, parameters = _scope(reader, track_number, at_time, execution_id, source_id, association)
    total = reader.connection.execute("SELECT COUNT(*) FROM reports" + where, parameters).fetchone()[0]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    query = "SELECT data FROM reports" + where + " ORDER BY id LIMIT ? OFFSET ?"
    values = reader.connection.execute(query, (*parameters, PAGE_SIZE, (page - 1) * PAGE_SIZE))
    records = []
    for (data,) in values:
        report = report_from_dict(json.loads(data))
        visible = report_at_time(report, at_time)
        # Keep complete original reception/origin clocks in the technical viewer.
        visible.update(execution_id=report.execution_id, observed_utc=report.observed_utc,
            observed_local_at=report.observed_local_at, received_wall_at=report.received_wall_at,
            requested_delay=report.requested_delay)
        records.append(visible)
    return {"rows": records, "page": page, "pages": pages, "total": total}


def _wire_receipts(reader, source_id, source_kind, rows, at_time, execution_id, since):
    events, frames = reader.source_receipt_rejections(source_id, at_time, execution_id, since=since)
    if not frames:
        return []
    linked = {event["frame_id"]: event for event in events if event.get("frame_id") is not None}
    events_by_interval = defaultdict(list)
    for event in events:
        if event.get("frame_id") is None:
            events_by_interval[(event["execution_id"], event["time"])].append(event)
    recorded = Counter((report.execution_id, report.received_at, report.received_wall_at, report.message_text)
                       for _, report in rows)
    unlinked_frames, receipts = defaultdict(list), []
    for identifier, received, wall_received, payload, execution in frames:
        interval = execution, received
        # A newly recorded rejection can already have a logical report (for
        # example, an invalid pending-capacity admission). Keep it only once.
        if identifier not in linked and interval not in events_by_interval:
            continue
        raw = SapientMessage()
        try:
            raw.ParseFromString(payload)
        except DecodeError:
            # The receiver can still identify a partial DetectionReport
            # without a decodable envelope.
            pass
        key = execution, received, wall_received, str(raw)
        if recorded[key]:
            recorded[key] -= 1
            continue
        item = (identifier, received, wall_received, execution, len(payload), raw)
        if identifier in linked:
            receipts.append((item, linked[identifier]))
        else:
            unlinked_frames[interval].append(item)

    for interval, items in unlinked_frames.items():
        # Older captures lack a frame ID. Match exact duplicate report IDs in
        # arrival order. Only display an individual error when it is unambiguous.
        duplicates = defaultdict(list)
        errors = []
        for event in events_by_interval[interval]:
            if event["kind"] == "duplicate_report_received":
                duplicates[event["report_id"]].append(event)
            else:
                errors.append(event.get("error", ""))
        other = []
        for item in items:
            candidates = duplicates[item[-1].detection_report.report_id]
            if candidates:
                receipts.append((item, candidates.pop(0)))
            else:
                other.append(item)
        if errors:
            error = errors[0] if len(other) == len(errors) == 1 else ""
            receipts.extend((item, {"kind": "rejected_message", "error": error})
                            for item in other[:len(errors)])
    if not receipts:
        return []
    executions = {marker["id"]: marker for marker in reader.executions()}
    epoch = reader.configuration.get("epoch")
    result = []
    for (identifier, received, wall_received, execution, payload_size, raw), event in receipts:
        marker = executions.get(execution, {})
        origin = marker.get("configuration", {}).get("epoch", epoch)
        observed_utc, observed_local = None, None
        if raw.HasField("timestamp"):
            try:
                instant = raw.timestamp.ToDatetime(tzinfo=timezone.utc)
                observed_utc = instant.isoformat()
                if origin:
                    observed_local = (instant - datetime.fromisoformat(origin.replace("Z", "+00:00"))).total_seconds()
            except (ValueError, OverflowError, TypeError):
                pass
        observed = None if observed_local is None else observed_local + marker.get("session_offset", 0.)
        status = "duplicate" if event["kind"] == "duplicate_report_received" else "invalid"
        report_id = raw.detection_report.report_id or event.get("report_id") or ""
        report = ReportRecord(report_id, source_id, source_kind or "", observed, None, None,
            received_at=received, decision_at=received, status=status, reason=event.get("error", ""),
            payload_bytes=payload_size, message_text=str(raw), execution_id=execution,
            observed_local_at=observed_local, observed_utc=observed_utc, received_wall_at=wall_received)
        result.append((received, -identifier, report))
    return result


def _source_report_updates(reader, source_id, at_time, execution_id, since, reports, source_kind):
    if isinstance(at_time, bool) or not isinstance(at_time, (int, float)) or not math.isfinite(at_time):
        raise ValueError("The report cutoff must be a finite relative session time.")
    if reader is not None:
        rows = reader.source_report_updates(source_id, at_time, execution_id, since=since)
        entries = [(report.received_at, identifier, report) for identifier, report in rows]
        entries.extend(_wire_receipts(reader, source_id, source_kind, rows, at_time, execution_id, since))
    else:
        low = None if since is None else min(at_time, since) - EPSILON
        high = None if since is None else max(at_time, since) + EPSILON
        entries = [(report.received_at, getattr(report, "_recording_id", number), report)
                   for number, report in enumerate(reports)
                   if report.source_id == source_id and (execution_id is None or report.execution_id == execution_id)
                   and report.received_at is not None and report.received_at <= at_time + EPSILON
                   and (low is None or any(stamp is not None and low <= stamp <= high
                       for stamp in (report.received_at, report.sent_at, report.decision_at, report.incorporated_at)))]
    return sorted(entries, key=lambda entry: (entry[0], entry[2].received_wall_at or 0., abs(entry[1])))


def inspector_report_updates(reader, track, at_time, execution_id, *, since=None, reports=(),
                             source_id=None, source_kind=None):
    """Read newly available associations and copies without rehydrating their history."""
    if source_id is not None:
        return _source_report_updates(reader, source_id, at_time, execution_id, since, reports, source_kind)
    if reader is not None:
        where, parameters = _scope(reader, track.number, at_time, execution_id)
        stamp = """MAX(received_at,json_extract(data,'$.observed_at'),json_extract(data,'$.incorporated_at'),
                      COALESCE(json_extract(data,'$.decision_at'),received_at),
                      COALESCE(json_extract(data,'$.sent_at'),received_at))"""
        query = f"SELECT {stamp},id,data FROM reports{where}"
        if since is not None:
            query += f" AND {stamp}>=?"
            parameters.append(since - EPSILON)
        entries = [(visible_at, row, report_from_dict(json.loads(data)))
                   for visible_at, row, data in reader.connection.execute(query, parameters)]
    else:
        entries = []
        for row, report in enumerate(reports):
            if (report.execution_id != execution_id or report.track_number != track.number
                    or report.status != "incorporated" or report.received_at is None
                    or report.incorporated_at is None):
                continue
            visible_at = max(value for value in (report.observed_at, report.sent_at, report.received_at,
                report.incorporated_at, report.decision_at) if value is not None)
            if visible_at <= at_time + EPSILON and (since is None or visible_at >= since - EPSILON):
                entries.append((visible_at, row, report))
    entries.extend(duplicate_report_entries_at(reader, track, at_time, execution_id,
                   reports=reports, since=since))
    return sorted(entries, key=lambda entry: (entry[0], entry[1]))


class _AssociatedReportTable(DetailTable):
    def open_details(self, row, column=0):
        if not 0 <= row < len(self._details):
            return
        report = self._details[row]
        source = self.item(row, 1).text()
        kind = {'radar': 'Radar report', 'ais': 'AIS report', 'eoir': 'EO/IR observation'}.get(report['kind'], 'Report')
        return open_report_detail(self, f'{source} · {tr(kind)}', report)


class AssociatedReportsDialog(QtWidgets.QDialog):
    """Keep the filtered full-history browser and use the same individual report viewer."""

    def __init__(self, path, track_number, at_time, execution_id=None, parent=None, *, variant=None, immutable=False):
        super().__init__(parent)
        self.track_number = canonical_track_number(track_number)
        if self.track_number is None:
            raise ValueError("Associated reports require a selected track.")
        self.at_time = at_time
        self.execution_id = execution_id
        self.reader = RecordingReader(path, variant=variant, immutable=immutable)
        try:
            self._variant = next((item for item in self.reader.variants() if item["id"] == self.reader.variant), None)
            where, parameters = _scope(self.reader, self.track_number, at_time, execution_id)
            choices = list(self.reader.connection.execute(
                "SELECT DISTINCT source_id,json_extract(data,'$.association') FROM reports" + where,
                parameters))
            configuration = self.reader.configuration_at(at_time)
            self._source_names = {source.get("node_id") or source.get("source_id"): source.get("name")
                for source in configuration.get("sensors", []) if source.get("name")}
            self._build(choices)
            self._query_error = None
            self.refresh()
        except Exception:
            self.reader.close()
            raise
        self.finished.connect(self.close_reader)
        reader = self.reader
        self.destroyed.connect(lambda *_: reader.close())
        if parent is not None:
            parent.installEventFilter(self)
        signals.language_changed.connect(self.retranslate)
        self.retranslate()

    def _build(self, choices):
        self.resize(1120, 540)
        layout = QtWidgets.QVBoxLayout(self)
        self.scope_label = QtWidgets.QLabel()
        self.scope_label.setProperty('dynamic_text', True)
        self.scope_label.setWordWrap(True)
        layout.addWidget(self.scope_label)
        filters = QtWidgets.QHBoxLayout()
        self.source_filter = QtWidgets.QComboBox()
        self.source_filter.setObjectName("associatedReportSourceFilter")
        self.source_filter.setProperty('literal_combo_items', True)
        self.source_filter.addItem("All sources", None)
        sources = {source for source, _ in choices}
        for source in sorted(sources, key=lambda value: (self._source_names.get(value, value).casefold(), value)):
            self.source_filter.addItem(self._source_names.get(source, source), source)
            self.source_filter.setItemData(self.source_filter.count()-1, source, QtCore.Qt.ItemDataRole.ToolTipRole)
        self.decision_filter = QtWidgets.QComboBox()
        self.decision_filter.setObjectName("associatedReportDecisionFilter")
        self.decision_filter.addItem("All association decisions", None)
        for association in sorted({action for _, action in choices if action}):
            self.decision_filter.addItem(association, association)
        filters.addWidget(QtWidgets.QLabel("Source"))
        filters.addWidget(self.source_filter, 1)
        filters.addWidget(QtWidgets.QLabel("Association decision"))
        filters.addWidget(self.decision_filter, 1)
        layout.addLayout(filters)
        note = QtWidgets.QLabel("Relative session times. Duplicate receptions are listed separately in the Inspector.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = _AssociatedReportTable(["Report", "Source", "Observation", "Reception",
            "Incorporation", "Status", "Association decision", "Reason"])
        self.table.setObjectName("associatedReportTable")
        layout.addWidget(self.table, 1)
        self.pages = PageBar()
        layout.addWidget(self.pages)
        self.error_label = QtWidgets.QLabel()
        self.error_label.setProperty('dynamic_text', True)
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setProperty('translation_text', 'Close')
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.source_filter.currentIndexChanged.connect(self._reset_page)
        self.decision_filter.currentIndexChanged.connect(self._reset_page)
        self.pages.changed.connect(self.refresh)

    def retranslate(self, *_):
        title = tr("Associated reports · {track}", track=self.track_number)
        if self._variant is not None:
            title += ' · ' + variant_label(self._variant)
        self.setProperty('translation_title', title)
        self.setWindowTitle(title)
        translate_widget_tree(self)
        self.scope_label.setText(tr("Track {track} · information incorporated through relative session time {time}",
                                    track=self.track_number, time=format_time(self.at_time)))
        with QtCore.QSignalBlocker(self.source_filter):
            self.source_filter.setItemText(0, tr("All sources"))
        self.pages.retranslate()
        self.table.retranslate()
        self.error_label.setText(tr("Associated report query failed: {error}", error=self._query_error)
                                 if self._query_error is not None else "")

    def _reset_page(self, *_):
        with QtCore.QSignalBlocker(self.pages.page):
            self.pages.page.setValue(1)
        self.refresh()

    def refresh(self, *_):
        if self.reader.connection is None:
            return
        try:
            result = associated_report_page(self.reader, self.track_number, self.at_time,
                execution_id=self.execution_id, source_id=self.source_filter.currentData(),
                association=self.decision_filter.currentData(), page=self.pages.page.value())
        except (sqlite3.Error, ValueError) as error:
            self.table.fill([], [])
            self.pages.update_page(1, 1, 0, 0)
            self._query_error = str(error)
            self.error_label.setText(tr("Associated report query failed: {error}", error=self._query_error))
            return
        self._query_error = None
        self.error_label.clear()
        rows = [[record["report_id"], self._source_names.get(record["source_id"], record["source_id"]),
            format_time(record["observed_at"]), format_time(record["received_at"]),
            format_time(record["incorporated_at"]), record["status"], record["association"],
            record["reason"]] for record in result["rows"]]
        self.table.fill(rows, result["rows"], translated_columns=(5, 6, 7))
        for index, record in enumerate(result["rows"]):
            self.table.item(index, 1).setToolTip(record["source_id"])
        self.pages.update_page(result["page"], result["pages"], result["total"], len(rows))

    def close_reader(self, *_):
        self.reader.close()

    def closeEvent(self, event):
        self.close_reader()
        super().closeEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QtCore.QEvent.Type.Close:
            self.close()
        return super().eventFilter(watched, event)
