"""Measure Windows desktop performance with six local SAPIENT streams.

Run each source tree in a separate process with the same driver and environment.
Routes remain inside all six configured coverages. The measurement covers the
Qt window running from source.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import faulthandler
import hashlib
import importlib.util
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import statistics
import sys
import threading
import time
import traceback
from uuid import NAMESPACE_URL, uuid5


TOOL_ROOT = Path(__file__).resolve().parents[1]
MIB = 1048576


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def statistics_ms(values):
    values = sorted(values)
    return dict(count=len(values), mean_ms=statistics.mean(values)*1000 if values else None,
        p95_ms=values[min(len(values)-1, int(.95*len(values)))]*1000 if values else None,
        longest_ms=values[-1]*1000 if values else None)


def raw_configuration():
    """Fixed workload for repeatable measurements across source trees."""
    vessels = []
    for index in range(6):
        east, north = 1000+index*700, 500+(index % 2)*1500
        vertices = [(east+200, north), (east+200, north+200), (east, north+200), (east, north)]
        vessels.append(dict(truth_id=f"load-vessel-{index}", identity=f"2240000{index:02d}",
            initial_state=[east, 2, north, 0], classification="Small boat", process_noise=0.,
            waypoints=[dict(east=x, north=y, speed=2.) for x, y in vertices], route_end="repeat"))
    sources = []
    for group in range(2):
        for kind in ("radar", "ais", "eoir"):
            name = f"Sustained {kind} {group}"
            sources.append(dict(kind=kind, name=name, node_id=str(uuid5(NAMESPACE_URL, name)),
                enabled=True, east=group*400, north=group*100, heading_deg=0., period=2., offset=0.,
                max_range_m=10000., fov_deg=360., bearing_std_deg=.4 if kind == "eoir" else .3,
                range_std_m=10., position_std_m=8., loss_probability=0., channel_loss_probability=0.,
                send_delay=0., delay=0., delay_jitter=0., blackout_windows=[], delay_windows=[],
                classification_accuracy=.9, classification_confidence=.9))
    return dict(name="Sustained 6 vessels - 6 sources", duration=600, fusion_period=5., fusion_start=0.,
        truth_step=1., seed=42, epoch="2026-01-01T00:00:00+00:00", origin_latitude=36.5,
        origin_longitude=-6.25, origin_height=0., vessels=vessels, sensors=sources, interactive=True,
        map_settings={}, live_limits=dict(max_speed=30., max_acceleration=2., max_turn_rate_deg=15.))


def source_hashes(root):
    paths = sorted((root/"coastal_fusion").glob("*.py"))
    paths += sorted((root/"sapient_msg").rglob("*.py"))
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}


def load_resource_probe():
    # Diagnostic tooling stays identical even while the imported product root changes.
    path = TOOL_ROOT/"coastal_fusion/resource_diagnostics.py"
    spec = importlib.util.spec_from_file_location("sustained_owned_resources", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, hashlib.sha256(path.read_bytes()).hexdigest()


class SustainedProfile:
    def __init__(self, arguments):
        self.args = arguments
        self.root = arguments.source_root.resolve()
        self.output = arguments.output.resolve()
        if (self.output/"summary.json").exists():
            raise FileExistsError("Use a new output directory; an earlier measurement is preserved.")
        self.output.mkdir(parents=True, exist_ok=True)
        sys.path.insert(0, str(self.root))
        from PySide6 import QtCore, QtWidgets
        from coastal_fusion import i18n
        from coastal_fusion.config import ScenarioConfig
        from coastal_fusion.product_window import ProductWindow
        from coastal_fusion.recording import RecordingReader
        self.QtCore, self.QtWidgets = QtCore, QtWidgets
        self.Reader = RecordingReader
        self.resource_probe, resource_hash = load_resource_probe()
        self.fault_file = (self.output/"native-faults.txt").open("w", encoding="utf-8")
        faulthandler.enable(file=self.fault_file, all_threads=True)
        original_settings = QtCore.QSettings
        self.original_settings, self.original_accessor = original_settings, i18n.settings
        self.original_settings_enabled = i18n._settings_enabled
        ini = str(self.output/"private-settings.ini")
        class PrivateSettings(original_settings):
            def __init__(self, *args, **kwargs):
                super().__init__(ini, original_settings.Format.IniFormat)
        QtCore.QSettings = PrivateSettings
        i18n.settings = lambda: original_settings(ini, original_settings.Format.IniFormat)
        i18n._settings_enabled = False
        i18n.set_language("es_ES", persist=False)
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.app.setStyle("Fusion")
        self.app.setQuitOnLastWindowClosed(False)
        self.errors, self.qt_messages = [], []
        self.original_exception = sys.excepthook
        self.original_thread_exception = threading.excepthook
        sys.excepthook = self.exception
        threading.excepthook = lambda arguments: self.exception(arguments.exc_type, arguments.exc_value, arguments.exc_traceback)
        self.original_qt_handler = QtCore.qInstallMessageHandler(self.qt_message)
        self.original_warning = QtWidgets.QMessageBox.warning
        QtWidgets.QMessageBox.warning = self.warning
        self.config = ScenarioConfig.from_dict(raw_configuration())
        self.window = ProductWindow(recording_directory=self.output/"recordings", reception_port=0)
        self.window.resize(1500, 950)
        self.window.show()
        self.process = self.resource_probe.OwnedProcess(os.getpid())
        self.endpoints, self.reader, self.reader_path = set(), None, None
        self.measuring, self.last_heartbeat = False, time.perf_counter()
        self.heartbeat_gaps, self.sampling_durations, self.save_durations = [], [], []
        self.last_saved_period = 0
        self.record = dict(status="prepared", started_at=datetime.now().astimezone().isoformat(),
            source_root=str(self.root), interpreter=sys.executable, driver_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            resource_probe_sha256=resource_hash, source_sha256=source_hashes(self.root), pid=os.getpid(),
            measurement="Qt window running from source with independent loopback TCP streams and progressive SQLite recording",
            configuration_input=raw_configuration(), configuration=self.config.to_dict(),
            configuration_input_sha256=digest(raw_configuration()), configuration_sha256=digest(self.config.to_dict()),
            configured_rate=arguments.rate, requested_wall_seconds=arguments.seconds, continuous=True, visible=arguments.visible,
            recording_limit_bytes=2048*MIB, versions=dict(python=sys.version, logical_cpu_count=os.cpu_count()),
            samples=[], boundaries=[], errors=self.errors, qt_messages=self.qt_messages,
            sampling_method=dict(interval_ms=1000, heartbeat_ms=20, summary_save_seconds=10,
                native_topology="Only outside measurement at lifecycle boundaries", max_samples=math.ceil(arguments.seconds)+5,
                note="Sampling and periodic JSON save overhead are measured separately; no reports or cycles are dropped."))
        for package in ("PySide6", "pyqtgraph", "stonesoup", "numpy", "scipy", "protobuf"):
            self.record["versions"][package] = version(package)
        self.heartbeat = QtCore.QTimer(self.window)
        self.heartbeat.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.heartbeat.setInterval(20)
        self.heartbeat.timeout.connect(self.beat)
        self.heartbeat.start()
        self.sampler = QtCore.QTimer(self.window)
        self.sampler.setInterval(1000)
        self.sampler.timeout.connect(self.sample)

    def exception(self, kind, value, trace):
        message = "".join(traceback.format_exception(kind, value, trace))
        self.errors.append(message)
        print(message, file=sys.stderr, flush=True)

    def qt_message(self, kind, context, text):
        self.qt_messages.append(dict(type=str(kind), message=text))

    def warning(self, *args, **kwargs):
        self.errors.append("Unexpected warning: "+" | ".join(str(item) for item in args[1:]))
        return self.QtWidgets.QMessageBox.StandardButton.Ok

    def pump(self, milliseconds):
        loop = self.QtCore.QEventLoop()
        self.QtCore.QTimer.singleShot(milliseconds, loop.quit)
        loop.exec()

    def beat(self):
        current = time.perf_counter()
        if self.measuring:
            self.heartbeat_gaps.append(current-self.last_heartbeat)
        self.last_heartbeat = current

    def recording_reader(self):
        path = self.window.receiver.recording_path
        if path is None:
            return self.reader
        if str(path) != self.reader_path:
            if self.reader is not None:
                self.reader.close()
            self.reader, self.reader_path = self.Reader(path), str(path)
        return self.reader

    def resources(self, label, *, topology=False):
        receiver, simulator = self.window.receiver, self.window.simulator
        reader = self.recording_reader()
        display = simulator.display_snapshot() if simulator else None
        sources = receiver.sources()
        result = dict(label=label, process=self.process.sample(), receiver=receiver.statistics(),
            sources={row["source_id"]: dict(messages=row.get("messages_received", 0), connected=row.get("connected"),
                registered=row.get("registered")) for row in sources},
            simulated_time=display["time"] if display else 0.,
            qt_objects=len(self.window.findChildren(self.QtCore.QObject)),
            qt_timers=len(self.window.findChildren(self.QtCore.QTimer)),
            active_qt_timers=[dict(name=timer.objectName(), interval_ms=timer.interval())
                for timer in self.window.findChildren(self.QtCore.QTimer) if timer.isActive()],
            map_graphics_items={name: sum(len(items) for items in widget.items_by_layer.values())
                for name, widget in (("console", self.window.console_map), ("simulator", self.window.sim_map), ("analysis", self.window.analysis.map))},
            sqlite=None if reader is None else dict(path=self.reader_path, report_count=reader.report_count,
                snapshot_count=reader.snapshot_count, last_time=reader.last_time))
        if display and display.get("truth"):
            distances = [math.hypot(point.state[0]-source.east, point.state[2]-source.north)
                for point in display["truth"] for source in self.config.sensors]
            result["coverage"] = dict(vessels=len(display["truth"]), maximum_distance_m=max(distances),
                all_in_range=all(value <= 10000 for value in distances), all_source_fov_deg=360)
        if topology:
            owned = {os.getpid()}
            result.update(native_topology_sampled=True, owned_os_thread_ids=self.resource_probe.owned_threads(owned)[os.getpid()],
                owned_children=sorted(self.resource_probe.owned_children(owned)-owned), tcp=self.resource_probe.owned_tcp(owned, self.endpoints),
                python_threads=[dict(name=thread.name, alive=thread.is_alive()) for thread in threading.enumerate()],
                map_scene_items={name: len(widget.scene().items()) for name, widget in
                    (("console", self.window.console_map), ("simulator", self.window.sim_map), ("analysis", self.window.analysis.map))})
            if simulator:
                result["simulator_caches"] = dict(recent_reports=len(simulator.recent_reports),
                    recent_commands=len(simulator.commands), pending_events=simulator.pending_event_count,
                    truth_history=len(simulator._world._history),
                    evaluation_cache=len(simulator.evaluation_sink.recent), history_limit=simulator.options.history_limit)
        return result

    def sample(self):
        if not self.measuring:
            return
        started = time.perf_counter()
        try:
            row = self.resources("running")
            row["wall_seconds"] = time.perf_counter()-self.started_wall
            self.record["samples"].append(row)
            if len(self.record["samples"]) > self.record["sampling_method"]["max_samples"]:
                raise RuntimeError("The diagnostic sample budget was exceeded.")
            period = int(row["wall_seconds"]//10)
            if period > self.last_saved_period:
                self.last_saved_period = period
                self.save()
                print(f"SUSTAINED {row['wall_seconds']:.0f}s: sim {row['simulated_time']:.1f}s, "
                    f"reports {row['sqlite']['report_count'] if row['sqlite'] else 0}, RSS {row['process']['rss_bytes']/MIB:.1f} MiB", flush=True)
        except Exception:
            self.exception(*sys.exc_info())
        finally:
            self.sampling_durations.append(time.perf_counter()-started)

    def save(self):
        started = time.perf_counter()
        pending = self.output/"summary.next.json"
        pending.write_text(json.dumps(self.record, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        for attempt in range(6):
            try:
                pending.replace(self.output/"summary.json")
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.005)
        self.save_durations.append(time.perf_counter()-started)

    def activity_windows(self, initial, final, elapsed):
        rows = [initial, *self.record["samples"], final]
        windows = []
        previous = initial
        for end in range(10, int(elapsed)+1, 10):
            candidates = [row for row in rows if row.get("wall_seconds", 0) >= end]
            current = candidates[0] if candidates else final
            a, b = previous["sqlite"], current["sqlite"]
            changes = {source.source_id: current["sources"].get(source.source_id, {}).get("messages", 0)-previous["sources"].get(source.source_id, {}).get("messages", 0)
                for source in self.config.sensors}
            windows.append(dict(start_wall_seconds=previous.get("wall_seconds", 0), end_wall_seconds=current.get("wall_seconds", elapsed),
                new_reports=b["report_count"]-a["report_count"], new_publications=b["snapshot_count"]-a["snapshot_count"],
                new_source_messages=changes, all_six_sources_active=all(count > 0 for count in changes.values())))
            previous = current
        return windows

    def run(self):
        self.pump(250)
        self.record["boundaries"].append(self.resources("initial_window", topology=True))
        self.window.recording_limit_mb, self.window.recording_limit_minutes = 2048, 0
        self.window.editor.set_configuration(self.config)
        self.window._editor_changed(self.config)
        self.window.test_mode.setChecked(True)
        self.window.execution_mode.setCurrentIndex(self.window.execution_mode.findData("continuous"))
        self.window.sim_rate.setCurrentIndex(self.window.sim_rate.findData(self.args.rate))
        self.window.spaces.setCurrentIndex(0)
        self.window.activate_reception()
        self.record["boundaries"].append(self.resources("reception_waiting", topology=True))
        self.window.start_simulator()
        deadline = time.monotonic()+15
        while len(self.window.receiver.sources()) < 6 or not all(row.get("registered") for row in self.window.receiver.sources()):
            if self.errors or time.monotonic() > deadline:
                raise RuntimeError("All six independent sources did not register.")
            self.pump(20)
        self.pump(250)
        initial = self.resources("measurement_start")
        initial["wall_seconds"] = 0.
        self.record["boundaries"].append(initial)
        self.started_wall, self.started_cpu = time.perf_counter(), time.process_time()
        self.started_simulated = initial["simulated_time"]
        self.last_heartbeat, self.measuring = self.started_wall, True
        self.record["status"] = "running"
        self.sampler.start()
        self.save()
        while time.perf_counter()-self.started_wall < self.args.seconds:
            if self.errors:
                raise RuntimeError(self.errors[-1])
            display = self.window.simulator.display_snapshot()
            if display["error"] or self.window.receiver.statistics()["error"]:
                raise RuntimeError(display["error"] or self.window.receiver.statistics()["error"])
            self.pump(100)
        display = self.window.simulator.display_snapshot()
        elapsed, cpu = time.perf_counter()-self.started_wall, time.process_time()-self.started_cpu
        self.measuring = False
        self.sampler.stop()
        self.window.pause_simulator()
        self.pump(150)
        self.window.refresh()
        final = self.resources("measurement_end_paused", topology=True)
        final["wall_seconds"] = elapsed
        self.record["boundaries"].append(final)
        reader = self.reader
        wire = dict(reader.connection.execute("SELECT content,COUNT(*) FROM frames WHERE direction='source_to_receiver' GROUP BY content"))
        decisions = dict(reader.connection.execute("SELECT status,COUNT(*) FROM reports GROUP BY status"))
        windows = self.activity_windows(initial, final, elapsed)
        rows = [initial, *self.record["samples"], final]
        self.record["measurement_result"] = dict(wall_seconds=elapsed, cpu_seconds=cpu,
            cpu_percent_one_core=cpu/elapsed*100, cpu_percent_machine=cpu/elapsed*100/max(1, os.cpu_count() or 1),
            simulated_seconds=display["time"]-self.started_simulated, achieved_rate=(display["time"]-self.started_simulated)/elapsed,
            event_loop_ticks=statistics_ms(self.heartbeat_gaps), diagnostic_sampling_callbacks=statistics_ms(self.sampling_durations),
            diagnostic_json_saves=statistics_ms(self.save_durations), rss_max_sampled_bytes=max(row["process"]["rss_bytes"] for row in rows),
            process_peak_rss_bytes=final["process"]["peak_rss_bytes"], handles_max_sampled=max(row["process"]["handle_count"] for row in rows),
            process_io_delta={key: value-initial["process"]["io"][key] for key, value in final["process"]["io"].items()},
            io_note="Counters between measurement-start and paused-end boundaries, including final pause/setup outside elapsed CPU measurement",
            wire_source_frames=wire, report_decisions=decisions,
            disk_recording_bytes=final["receiver"]["recording_bytes"], source_start_local_time=self.started_simulated)
        self.record["activity_10s"] = windows
        self.record["checks"] = dict(six_registered_sources=len(final["sources"]) == 6 and all(row["registered"] for row in final["sources"].values()),
            sustained_six_source_activity=bool(windows) and all(row["all_six_sources_active"] and row["new_reports"] > 0 for row in windows),
            all_six_vessels_in_sampled_coverage=all(row.get("coverage", {}).get("vessels") == 6 and row["coverage"]["all_in_range"] for row in rows),
            all_received_detection_reports_persisted=final["sqlite"]["report_count"] == wire.get("detection_report", 0),
            all_frames_persisted=final["receiver"]["frames_received"] == sum(wire.values()),
            all_published_cycles_evaluated=self.window.simulator.evaluation_sink.count == final["sqlite"]["snapshot_count"],
            receiver_cache_limits=all(all(row["receiver"].get(key, 0) <= row["receiver"]["history_limit"] for key in ("report_cache", "snapshot_cache", "pending_observations")) for row in rows),
            no_private_truth_in_receiver=self.window.receiver.latest_snapshot.truth == (),
            no_private_gospa_in_receiver=self.window.receiver.latest_snapshot.metrics.gospa is None,
            sources_unchanged=source_hashes(self.root) == self.record["source_sha256"])
        if not self.window.grab().save(str(self.output/"product-console-native.png")):
            raise RuntimeError("Native product screenshot could not be saved.")
        self.save()

    def close(self):
        try:
            self.measuring = False
            self.heartbeat.stop()
            self.sampler.stop()
            if self.reader:
                self.reader.close()
                self.reader = None
            started = time.perf_counter()
            self.window.close()
            self.pump(150)
            # Avoid reopening a closed capture merely to inspect shutdown.
            self.reader_path = None
            owned = self.resource_probe.owned_tcp({os.getpid()}, self.endpoints)
            threads = [thread.name for thread in threading.enumerate() if thread.is_alive() and
                (thread.name.startswith(("coastal-simulator", "reception-")) or "process_request_thread" in thread.name)]
            timers = [timer.objectName() for timer in self.window.findChildren(self.QtCore.QTimer) if timer.isActive()]
            cleanup = dict(window_hidden=not self.window.isVisible(), receiver_inactive=not self.window.receiver.is_active,
                simulator_inactive=not self.window.simulator or not self.window.simulator.running,
                project_python_threads=threads, owned_tcp_sockets=owned["owned_sockets"], active_qt_timers=timers,
                analysis_reader_closed=self.window.analysis.reader is None,
                console_reader_closed=self.window._recording_reader is None, close_seconds=time.perf_counter()-started,
                owned_children=sorted(self.resource_probe.owned_children({os.getpid()})-{os.getpid()}),
                owned_os_thread_ids=self.resource_probe.owned_threads({os.getpid()})[os.getpid()])
            self.record["cleanup"] = cleanup
            self.record.setdefault("checks", {})["resources_closed"] = all(cleanup[key] for key in
                ("window_hidden", "receiver_inactive", "simulator_inactive", "analysis_reader_closed", "console_reader_closed")) and not threads and not timers and not cleanup["owned_tcp_sockets"] and not cleanup["owned_children"]
            self.record["status"] = "passed" if not self.errors and all(self.record.get("checks", {}).values()) else "failed"
            self.record["finished_at"] = datetime.now().astimezone().isoformat()
            self.save()
        finally:
            self.process.close()
            self.QtWidgets.QMessageBox.warning = self.original_warning
            self.QtCore.qInstallMessageHandler(self.original_qt_handler)
            sys.excepthook, threading.excepthook = self.original_exception, self.original_thread_exception
            from coastal_fusion import i18n
            i18n.settings, i18n._settings_enabled = self.original_accessor, self.original_settings_enabled
            self.QtCore.QSettings = self.original_settings
            faulthandler.disable()
            self.fault_file.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=TOOL_ROOT)
    parser.add_argument("--seconds", type=float, default=300)
    parser.add_argument("--rate", type=float, choices=(1, 2, 5, 10), default=10)
    parser.add_argument("--visible", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 10 <= args.seconds <= 600:
        parser.error("Use 10–600 seconds; full comparison uses the same duration for each source root.")
    if not (args.source_root/"coastal_fusion/product_window.py").is_file():
        parser.error("The source root must contain the actual product implementation.")
    if not args.source_root.resolve().is_relative_to(TOOL_ROOT) or not args.output.resolve().is_relative_to(TOOL_ROOT):
        parser.error("Diagnostic sources and output must stay inside the project directory.")
    os.environ["QT_QPA_PLATFORM"] = "windows" if args.visible else "offscreen"
    profile = SustainedProfile(args)
    try:
        profile.run()
    except Exception:
        profile.exception(*sys.exc_info())
    finally:
        profile.close()
    print(json.dumps(dict(status=profile.record["status"], output=str(profile.output/"summary.json"),
        measurement=profile.record.get("measurement_result"), checks=profile.record.get("checks"), cleanup=profile.record.get("cleanup"))), flush=True)
    return 0 if profile.record["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
