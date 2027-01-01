"""Measure Windows Analysis browsing with a read-only SQLite recording.

The driver uses Qt actions to inspect reports, events and track histories.
Compare source trees by running them sequentially with the same recording.
"""
from __future__ import annotations

import argparse
import faulthandler
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            result.update(block)
    return result.hexdigest()


def intervals(values):
    ordered = sorted(value*1000 for value in values)
    return {"count": len(ordered), "p95_ms": ordered[min(len(ordered)-1, math.ceil(len(ordered)*.95)-1)] if ordered else None,
            "max_ms": max(ordered) if ordered else None,
            "mean_ms": statistics.mean(ordered) if ordered else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--visible", action="store_true")
    arguments = parser.parse_args()
    source, recording, output = arguments.source_root.resolve(), arguments.recording.resolve(), arguments.output.resolve()
    if not source.is_relative_to(ROOT) or not recording.is_relative_to(ROOT) or not output.is_relative_to(ROOT/"artifacts"):
        parser.error("Keep the source and recording under the project root and output under artifacts/.")
    if not (source/"coastal_fusion/analysis_panel.py").is_file() or not recording.is_file():
        parser.error("Provide a source tree containing the Analysis panel and an existing recording.")
    if output.exists():
        parser.error("Use a new output folder; an earlier measurement is preserved.")
    output.mkdir(parents=True)
    original_hash = digest(recording)
    os.environ["QT_QPA_PLATFORM"] = "windows" if arguments.visible else "offscreen"
    sys.path.insert(0, str(source))
    from PySide6 import QtCore, QtWidgets
    from coastal_fusion import i18n
    from coastal_fusion.analysis_panel import AnalysisPane
    from coastal_fusion.recording import RecordingReader
    spec = importlib.util.spec_from_file_location("analysis_resource_probe", ROOT/"coastal_fusion/resource_diagnostics.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    report = {"source_root": str(source), "recording": str(recording), "recording_sha256": original_hash,
              "driver_sha256": digest(__file__), "resource_probe_sha256": digest(ROOT/"coastal_fusion/resource_diagnostics.py"),
              "visible": arguments.visible, "method": "Qt actions on the Analysis panel running from source with read-only SQLite",
              "python": sys.version, "logical_cpus": os.cpu_count(), "actions": [], "errors": [],
              "status": "prepared"}
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    original_settings, original_accessor = QtCore.QSettings, i18n.settings
    original_enabled = i18n._settings_enabled
    private_ini = str(output/"private-settings.ini")
    class PrivateSettings(original_settings):
        def __init__(self, *args, **kwargs):
            super().__init__(private_ini, original_settings.Format.IniFormat)
    QtCore.QSettings = PrivateSettings
    i18n.settings = lambda: original_settings(private_ini, original_settings.Format.IniFormat)
    i18n._settings_enabled = False
    i18n.set_language("es_ES", persist=False)
    app.setStyle("Fusion")
    pane = AnalysisPane({"coordinate_format": "WGS84", "distance_unit": "NM", "speed_unit": "kt"})
    pane.resize(1500, 950)
    if arguments.visible:
        pane.show()
    process = probe.OwnedProcess(os.getpid())
    faults = (output/"native-faults.txt").open("w", encoding="utf-8")
    faulthandler.enable(file=faults, all_threads=True)
    heartbeat = QtCore.QTimer(pane)
    heartbeat.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
    heartbeat.setInterval(20)
    gaps, sampled = [], []
    previous = time.perf_counter()
    measuring = False
    def beat():
        nonlocal previous
        current = time.perf_counter()
        if measuring:
            gaps.append(current-previous)
            sampled.append(process.sample()["rss_bytes"])
        previous = current
    heartbeat.timeout.connect(beat)
    heartbeat.start()
    def pump(milliseconds=20):
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(milliseconds, loop.quit)
        loop.exec()
    def wait_until(predicate, label):
        deadline = time.monotonic()+45
        while not predicate():
            if time.monotonic() >= deadline:
                raise TimeoutError(label)
            pump(5)
        pump(5)  # Include delivery and layout of the final completed page.
    def history_ready():
        return pane._history_ready
    def action(kind, operation, ready=lambda: True, **details):
        started = time.perf_counter()
        operation()
        wait_until(ready, kind)
        elapsed = time.perf_counter()-started
        report["actions"].append({"kind": kind, "seconds": elapsed, **details})
    try:
        pump(250)
        with RecordingReader(recording) as reader:
            count = reader.report_count
            events = reader.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            historical = [row[0] for row in reader.connection.execute(
                "SELECT DISTINCT track_number FROM reports WHERE track_number IS NOT NULL ORDER BY track_number")]
            report["input_counts"] = {"reports": count, "events": events, "publications": reader.snapshot_count}
        initial = process.sample()
        cpu_start, wall_start = time.process_time(), time.perf_counter()
        previous, measuring = wall_start, True
        open_start = time.perf_counter()
        pane.open_recording(recording)
        report["open_call_seconds"] = time.perf_counter()-open_start
        pane.set_frame(pane.frame_count-1)
        wait_until(history_ready, "Complete history did not become ready")
        report["full_history_ready_seconds"] = time.perf_counter()-open_start
        for kind, control, refresh, table, total in (
            ("reports", pane.page, pane.refresh_reports, pane.reports, count),
            ("events", pane.event_page, pane.refresh_diagnostics, pane.events, events)):
            pages = max(1, math.ceil(total/200))
            for page in (1, 2, max(1, pages//2), pages, 1):
                page = min(page, pages)
                def navigate(page=page, control=control, refresh=refresh):
                    if control.value() == page:
                        refresh()
                    else:
                        control.setValue(page)
                action(kind+"_page", navigate, lambda table=table: table.isEnabled(), page=page,
                       max_rows=200, total=total)
                if table.rowCount() > 200:
                    raise AssertionError("A table loaded more than the requested page.")
        for identifier in [*historical[:2], "TR999", ""]:
            def select_report(identifier=identifier):
                pane.track_filter.setText(identifier)
                pane.report_filter_timer.stop()
                pane.refresh_reports()
            action("report_filter", select_report, lambda: pane.reports.isEnabled(), track=identifier or None)
        for identifier in historical[:2]:
            index = pane.aoi_track.findData(identifier)
            if index < 0:
                raise AssertionError("A recorded historical trace is absent from the selector.")
            action("aoi_track", lambda index=index: pane.aoi_track.setCurrentIndex(index), history_ready, track=identifier)
        wall, cpu = time.perf_counter()-wall_start, time.process_time()-cpu_start
        measuring = False
        final = process.sample()
        report["measurement"] = {"wall_seconds": wall, "cpu_seconds": cpu,
            "cpu_percent_one_core": cpu/wall*100, "cpu_percent_machine": cpu/wall*100/max(1, os.cpu_count() or 1),
            "rss_start_mib": initial["rss_bytes"]/1048576, "rss_end_mib": final["rss_bytes"]/1048576,
            "rss_peak_sampled_mib": max([initial["rss_bytes"], final["rss_bytes"], *sampled])/1048576,
            "gui_heartbeat": intervals(gaps), "instrumentation": "20 ms heartbeat also samples process RSS"}
        pane.grab().save(str(output/"analysis-window.png"))
        report["status"] = "passed"
    except Exception as error:
        report["errors"].append(repr(error))
        report["status"] = "failed"
    finally:
        measuring = False
        heartbeat.stop()
        started = time.perf_counter()
        try:
            pane.close_recording()
            pane.dock_workspace.shutdown()
            pane.close()
            pump(100)
            report["cleanup"] = {"close_seconds": time.perf_counter()-started,
                "reader_closed": pane.reader is None,
                "query_worker_closed": pane._query_worker is None,
                "active_qt_timers": [timer.objectName() for timer in pane.findChildren(QtCore.QTimer) if timer.isActive()]}
        except Exception as error:
            report["errors"].append("Close: "+repr(error))
            report["status"] = "failed"
        report["recording_sha256_after"] = digest(recording)
        if report["recording_sha256_after"] != original_hash:
            report["errors"].append("The original recording changed.")
            report["status"] = "failed"
        cleanup = report.get("cleanup", {})
        if not cleanup.get("reader_closed") or not cleanup.get("query_worker_closed") or cleanup.get("active_qt_timers"):
            report["errors"].append("Analysis resources remain open.")
            report["status"] = "failed"
        (output/"summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        QtCore.QSettings, i18n.settings, i18n._settings_enabled = original_settings, original_accessor, original_enabled
        faulthandler.disable()
        faults.close()
        process.close()
    print(json.dumps({"status": report["status"], "summary": str(output/"summary.json"), "errors": report["errors"]}), flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
