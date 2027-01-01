"""Exercise the workspace storage workflow in the real desktop application."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from . import __version__, desktop_controls, i18n
from .config import ScenarioConfig
from .offline_atlas import ATLAS_FILE, OfflineAtlas
from .product_window import ProductWindow
from .profiles import profile_directory
from .project_paths import (batch_directory, configuration_directory, data_root, individual_recordings_directory,
                            recordings_directory, scenario_directory, workspace_root)
from .recording import RecordingReader
from .recording_manager import list_recordings


def _recording_ready(pane, path):
    """Wait for the study and check both the requested file and its isolated SQLite reader."""
    deadline = monotonic() + 30
    while pane.loading is not None and monotonic() < deadline:
        QtWidgets.QApplication.processEvents()
        sleep(.01)
    source = pane.recording_source
    return (pane.loading is None and pane.recording is not None and pane.recording.ready
            and source is not None and source.path == path.resolve()
            and pane.reader is source.reader and pane.reader.path == source.read_path)


def verify_storage(output):
    if os.environ.get("COASTAL_FUSION_VERIFY_RECORDING_DELETION") == "1":
        return _verify_recording_deletion(output)
    if os.environ.get("COASTAL_FUSION_VERIFY_NATIVE_PICKERS") == "1":
        return _verify_native_pickers(output)
    if os.environ.get("COASTAL_FUSION_VERIFY_AIS_LOST") == "1":
        return _verify_ais_lost(output)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    library = data_root() / "scenarios"
    own = scenario_directory() / "Own"
    recordings = recordings_directory()
    individuals = individual_recordings_directory()
    settings = i18n.settings()
    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "cwd": str(Path.cwd()),
                "workspace": str(workspace_root()), "resources": str(data_root()),
                "configuration": str(configuration_directory()), "individuals": str(individuals),
                "batches": str(batch_directory()), "checks": {}}

    def check(name, condition):
        evidence["checks"][name] = bool(condition)
        if not condition:
            raise RuntimeError(f"Storage verification failed: {name}.")

    check("project INI", Path(settings.fileName()) == configuration_directory() / "preferences.ini")
    for folder in (own, individuals, configuration_directory(), output):
        folder.mkdir(parents=True, exist_ok=True)
    with (TemporaryDirectory(prefix="storage-check-", dir=own) as scenario_folder,
          TemporaryDirectory(prefix="storage-check-", dir=individuals) as recording_folder,
          TemporaryDirectory(prefix="storage-check-", dir=configuration_directory()) as preference_folder,
          TemporaryDirectory(prefix="storage-export-", dir=output) as export_folder):
        def private_settings():
            return QtCore.QSettings(str(Path(preference_folder) / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

        with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
            settings = private_settings()
            value = QtCore.QByteArray(b"coastal-fusion-storage")
            settings.setValue("validation/preference", value)
            settings.sync()
            check("typed preference round trip", private_settings().value("validation/preference") == value)
            window = ProductWindow(reception_port=0)
            try:
                window.show()
                QtTest.QTest.qWait(50)
                check("default recording path", window.recording_directory == individuals)
                check("scenario and profile paths", window.catalog.user_root == scenario_directory()
                      and window.catalog.bundled_root == library
                      and profile_directory() == data_root() / "profiles")
                with OfflineAtlas() as atlas:
                    check("readable offline atlas", atlas.path == ATLAS_FILE
                          and atlas.path.is_relative_to(data_root()))
                if getattr(sys, "frozen", False):
                    internal = Path(sys._MEIPASS)
                    check("bundled atlas and examples", (internal / "assets/maps/iberia.sqlite").is_file()
                          and (internal / "scenarios/Examples/cartagena_demonstration.json").is_file())
                example = library / "Examples" / "cartagena_demonstration.json"
                window.open_scenario(example)
                source = window.editor.get_configuration()
                scenario = replace(source, duration=4, control_events=[])
                window.editor.set_configuration(scenario)
                window.editor.scenario_name.setText("Storage validation")
                window.editor.scenario_name.editingFinished.emit()
                destination = Path(scenario_folder) / "edited.json"
                window.editor.save_scenario(destination)
                check("save and library discovery", any(entry.path == destination for entry in window.catalog.list_library()))
                check("saved scenario name", ScenarioConfig.load_scenario(destination).name == "Storage validation")
                try:
                    window.editor.save_scenario(Path(export_folder) / "blocked.json")
                except ValueError:
                    pass
                else:
                    raise RuntimeError("The scenario editor accepted a write outside its library.")
                window.open_scenario(destination)
                check("reopened edited scenario", window.editor.get_configuration().name == "Storage validation")
                window.recording_directory = Path(recording_folder)
                window.test_mode.setChecked(True)
                window.activate_reception()
                window.start_simulator()
                deadline = monotonic() + 30
                while window.simulator.running and monotonic() < deadline:
                    QtTest.QTest.qWait(50)
                check("complete TCP run", not window.simulator.running and window.simulator.state == "completed"
                      and not window.simulator.error and not window.receiver.statistics()["error"])
                recorded = window.receiver.recording_path or window.receiver.last_recording_path
                window.stop_reception()
                window.receiver.close_session()
                with RecordingReader(recorded) as reader:
                    evidence["reports"] = reader.report_count
                    evidence["publications"] = reader.snapshot_count
                    check("SQLite reports and publications", reader.report_count > 0 and reader.snapshot_count >= 5)
                rows, errors = list_recordings(recording_folder)
                check("recording catalog", not errors and len(rows) == 1 and rows[0]["path"] == recorded)
                for _ in range(2):
                    with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(recorded), "")) as chooser:
                        window.analysis.open_dialog()
                    check("open and recover recording", _recording_ready(window.analysis, recorded)
                          and chooser.call_args.args[2] == str(recordings))
                    if _ == 0:
                        window.analysis.close_recording()
                with patch.object(QtWidgets.QFileDialog, "getExistingDirectory", return_value=export_folder) as chooser:
                    window.analysis.export_dialog()
                check("Analysis export at explicit path", chooser.call_args.args[2] == recording_folder
                      and len(list(Path(export_folder).rglob("metrics.csv"))) == 1
                      and len(list(Path(export_folder).rglob("reports.csv"))) == 1)
            finally:
                window.close()
                app.processEvents()

    evidence["passed"] = True
    output.mkdir(parents=True, exist_ok=True)
    (output / "storage-verification.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return evidence


def _verify_ais_lost(output):
    """Check the scenario form and Inspector without writing personal preferences."""
    from .domain import MetricPoint, Snapshot, TrackSnapshot
    from .maintenance import ais_support
    from .recording import RecordingStore

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    output.mkdir(parents=True, exist_ok=True)
    previous_language = i18n.language()
    with TemporaryDirectory(prefix="ais-lost-", dir=output) as scratch:
        folder = Path(scratch)

        def private_settings():
            return QtCore.QSettings(str(folder / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

        with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
            window = ProductWindow(reception_port=0)
            try:
                window.timer.stop()
                window.open_scenario(data_root() / "scenarios" / "Examples" / "cartagena_demonstration.json")
                window.advanced_dialog.show()
                app.processEvents()
                fields = {path: widget for widget, path, _, _ in window.advanced._technical_fields}
                field = fields["tracking.ais_lost_max_seconds"]
                checks = {"reception margin outside the editable fields": "tracking.ais_receive_margin_seconds" not in fields,
                          "LOST default is 10 s": field.value() == 10.0}
                for code, phrase in (("es_ES", "tres intervalos"), ("en_GB", "three expected intervals")):
                    i18n.set_language(code, persist=False)
                    label = window.advanced.form.labelForField(field)
                    checks[f"LOST control and help in {code}"] = (
                        field.isVisible() and label.text() == i18n.tr("Maximum AIS LOST window (s)")
                        and phrase in field.toolTip())
                field.setValue(5.0)
                config = window.editor.get_configuration()
                destination = folder / "lost.json"
                config.save_scenario(destination)
                loaded = ScenarioConfig.load_scenario(destination)
                checks["scenario round trip retains 5 s"] = loaded.tracking.ais_lost_max_seconds == 5.0
                window.advanced_dialog.close()

                ais = next(sensor for sensor in config.sensors if sensor.kind == "ais")
                support = ais_support(0., 30., lost_max_seconds=loaded.tracking.ais_lost_max_seconds)
                deadlines = {name: getattr(support, name) for name in ("expected_until", "lost_at", "drop_at")}
                track = TrackSnapshot("TR001", True, "lost", 92., (1000., 2., 500., 1.), (), 0., 0., 2,
                                      (ais.source_id,), 92., predicted=True, maintenance=deadlines,
                                      kinematic_supports={ais.source_id: {**deadlines, "observed_at": 0.,
                                          "period": 30., "name": ais.name, "kind": "ais"}})
                capture = folder / "lost.sqlite"
                store = RecordingStore(capture, config.to_dict(), "verify-ais-lost")
                try:
                    store.write_snapshot(Snapshot(92., (track,), (),
                        MetricPoint(92., None, None, None, None, None, 1, 0), 0.))
                finally:
                    store.close()
                window.analysis.open_recording(capture)
                window.spaces.setCurrentIndex(2)
                window.selected_track = track.number
                window.refresh_properties()
                panel = window.properties
                panel.open_technical_details()
                for code in ("es_ES", "en_GB"):
                    i18n.set_language(code, persist=False)
                    window.refresh_properties()
                    rows = panel.technical_fields._paths()
                    checks[f"Inspector LOST duration and projection in {code}"] = (
                        panel.status.text() == i18n.tr("LOST") and rows[("predicted",)].text(1) == i18n.tr("Yes")
                        and rows[("sources", ais.source_id, "rule")].text(1) == i18n.tr(
                            "Prediction after 1 interval. LOST at {count} intervals (k={count}).", count=3)
                        and rows[("maintenance", "drop_at")].text(1) == i18n.tr("Deadline {time}", time="01:35.000"))
            finally:
                i18n.set_language(previous_language, persist=False)
                window.advanced_dialog.close()
                window.close()
                app.processEvents()
    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "checks": checks,
                "passed": all(checks.values())}
    (output / "storage-verification.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return evidence


def _verify_recording_deletion(output):
    from .recording import RecordingStore
    from .recording_dialog import RecordingManagerDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = recordings_directory()
    root.mkdir(exist_ok=True)
    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "checks": {}}

    def check(name, condition):
        evidence["checks"][name] = bool(condition)
        if not condition:
            raise RuntimeError(f"Recording deletion verification failed: {name}.")

    with TemporaryDirectory(prefix="delete-check-", dir=root) as scratch:
        folder = Path(scratch)
        subjects = [folder / name for name in ("selected.sqlite", "untouched.sqlite")]
        for path in subjects:
            store = RecordingStore(path, ScenarioConfig().to_dict(), path.stem)
            store.close("completed")
        untouched_hash = subjects[1].read_bytes()

        def private_settings():
            return QtCore.QSettings(str(folder / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

        with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
            window = ProductWindow(recording_directory=folder, reception_port=0)
            dialog = RecordingManagerDialog(window)
            try:
                window.show()
                dialog.show()
                app.processEvents()
                row = next(idx for idx, record in enumerate(dialog.rows) if record["path"] == subjects[0])
                dialog.table.selectRow(row)
                companions = [subjects[0].with_name(subjects[0].name + suffix)
                              for suffix in ("-wal", "-shm", "-journal")]
                for path in companions:
                    path.touch()

                prompts = []
                buttons = QtWidgets.QMessageBox.StandardButton

                def answer(choice):
                    def respond():
                        prompt = app.activeModalWidget()
                        if isinstance(prompt, QtWidgets.QMessageBox):
                            prompts.append((prompt.text(), prompt.standardButton(prompt.defaultButton())))
                            prompt.button(choice).click()
                    QtCore.QTimer.singleShot(0, respond)
                    dialog.remove_selected()

                answer(buttons.Cancel)
                check("explicit permanent confirmation and safe default",
                      len(prompts) == 1 and "permanent" in prompts[0][0].lower() and prompts[0][1] == buttons.Cancel)
                check("cancel keeps database, auxiliaries and selection", all(path.is_file() for path in [subjects[0], *companions])
                      and dialog.table.rowCount() == 2 and dialog.selected_paths() == [subjects[0]])
                answer(buttons.Yes)
                check("confirmation removes database and auxiliaries", len(prompts) == 2
                      and all(not path.exists() for path in [subjects[0], *companions]))
                check("immediate list refresh", dialog.table.rowCount() == 1 and dialog.rows[0]["path"] == subjects[1])
                check("unselected recording and directory preserved", subjects[1].read_bytes() == untouched_hash
                      and not any(path.is_dir() for path in folder.iterdir()) and not (root / ".papelera").exists())
            finally:
                dialog.close()
                window.close()
                app.processEvents()

    evidence["passed"] = True
    output.mkdir(parents=True, exist_ok=True)
    (output / "storage-verification.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return evidence


def _verify_native_pickers(output):
    from concurrent.futures import ThreadPoolExecutor
    import ctypes
    from ctypes import wintypes
    from time import sleep

    from PIL import ImageGrab
    from .domain import MetricPoint, Snapshot
    from .recording import RecordingStore

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    recordings = recordings_directory()
    output.mkdir(parents=True, exist_ok=True)
    if app.platformName() != "windows":
        raise RuntimeError("The native picker must be tested with the Windows Qt platform.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    visitor = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (visitor, wintypes.LPARAM)
    user32.EnumChildWindows.argtypes = (wintypes.HWND, visitor, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetDlgCtrlID.argtypes = (wintypes.HWND,)
    user32.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.PostMessageW.restype = wintypes.BOOL

    def window_text(handle, accessor):
        value = ctypes.create_unicode_buffer(1024)
        accessor(handle, value, len(value))
        return value.value

    def native_dialog():
        matches = []

        @visitor
        def find(handle, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
            if owner.value == os.getpid() and user32.IsWindowVisible(handle):
                if window_text(handle, user32.GetClassNameW) == "#32770":
                    matches.append(handle)
            return True

        deadline = monotonic() + 8
        while monotonic() < deadline:
            user32.EnumWindows(find, 0)
            if matches:
                return matches[0]
            sleep(0.05)
        raise RuntimeError("No native file dialog belonging to the verification process appeared.")

    def choose_path(selection, initial, pattern, capture):
        dialog = native_dialog()
        try:
            sleep(0.45)
            controls = {}

            @visitor
            def identify(handle, _):
                kind = window_text(handle, user32.GetClassNameW)
                identifier = user32.GetDlgCtrlID(handle)
                if user32.IsWindowVisible(handle):
                    controls[kind, identifier] = handle
                return True

            user32.EnumChildWindows(dialog, identify, 0)
            address = window_text(controls["ToolbarWindow32", 1001], user32.GetWindowTextW)
            if not address.casefold().endswith(str(initial).casefold()):
                raise RuntimeError(f"Unexpected native starting location: {address}")
            file_filter = None
            if pattern is not None:
                available = [window_text(handle, user32.GetWindowTextW)
                             for (kind, _), handle in controls.items() if kind in {"ComboBox", "ComboBoxEx32"}]
                file_filter = next((name for name in available if pattern in name), None)
                if file_filter is None:
                    raise RuntimeError(f"Unexpected native file type for {selection}: {available}")
            if capture:
                ImageGrab.grab(window=dialog).save(output / "selector-nativo-windows.png")
            fields = [handle for (kind, _), handle in controls.items() if kind == "Edit"]
            selection_field = controls.get(("Edit", 1148))
            if selection_field is None and len(fields) == 1:
                selection_field = fields[0]
            if selection_field is None:
                raise RuntimeError(f"Native selection field unavailable for {selection}: {tuple(controls)}")
            text = ctypes.create_unicode_buffer(str(selection))
            user32.SendMessageW(selection_field, 0x000C, 0, ctypes.addressof(text))
            if not user32.PostMessageW(dialog, 0x0111, 1, controls["Button", 1]):
                raise ctypes.WinError(ctypes.get_last_error())
            if pattern is None:
                # Typing a folder can first navigate into it. Accept again after navigation.
                sleep(0.65)
                if user32.IsWindowVisible(dialog):
                    address = window_text(controls["ToolbarWindow32", 1001], user32.GetWindowTextW)
                    if not address.casefold().endswith(str(selection).casefold()):
                        raise RuntimeError(f"Native picker did not navigate to the selected folder: {address}")
                    user32.PostMessageW(dialog, 0x0111, 1, controls["Button", 1])
                    sleep(0.65)
                    if user32.IsWindowVisible(dialog):
                        raise RuntimeError("Native picker did not accept the selected folder.")
            return {"class": "#32770", "directory": str(initial), "filter": file_filter}
        except Exception:
            user32.PostMessageW(dialog, 0x0010, 0, 0)
            raise

    checks = {}

    def verify_action(name, operation, selection, initial, pattern=None, capture=False):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(choose_path, selection, initial, pattern, capture)
            operation()
            checks[name] = future.result()

    catalog_root = scenario_directory()
    (catalog_root / "Own").mkdir(parents=True, exist_ok=True)
    recordings.mkdir(parents=True, exist_ok=True)
    with (TemporaryDirectory(prefix="native-picker-", dir=catalog_root / "Own") as scenario_folder,
          TemporaryDirectory(prefix="native-picker-", dir=recordings) as recording_folder,
          TemporaryDirectory(prefix="native-picker-", dir=output) as evaluation_folder):
        def settings():
            return QtCore.QSettings(str(Path(evaluation_folder) / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

        with patch.object(i18n, "settings", settings), patch.object(desktop_controls, "settings", settings):
            window = ProductWindow(reception_port=0)
            i18n.set_language("es_ES", persist=False)
            try:
                window.show()
                app.processEvents()
                example = window.catalog.demonstration_path
                verify_action("open scenario", window.open_scenario, example, window.catalog.open_directory, "*.json", capture=True)
                if window.editor.current_path != example:
                    raise RuntimeError("The selected example was not opened.")
                saved = Path(scenario_folder) / "native-scenario.json"
                verify_action("save scenario", window.editor.save_scenario, saved, catalog_root / "Own", "*.json")
                if not saved.is_file() or ScenarioConfig.load_scenario(saved).name != ScenarioConfig.load_scenario(example).name:
                    raise RuntimeError("The native save did not create the intended scenario.")
                profile = profile_directory() / "garmin_gmr18_xhd3.json"
                verify_action("import profile", window.editor.open_external_profile, profile, profile.parent, "*.json")
                if window.editor._external_profile is None:
                    raise RuntimeError("The selected profile was not loaded.")
                database = Path(recording_folder) / "native-recording.sqlite"
                recording = RecordingStore(database, ScenarioConfig().to_dict(), "native-picker")
                try:
                    # The analysis workspace requires at least one publication.
                    metrics = MetricPoint(0., None, None, None, None, None, 0, 0)
                    recording.write_snapshot(Snapshot(0., (), (), metrics, 0.))
                finally:
                    recording.close("completed")
                verify_action("open recording", window.analysis.open_dialog, database, recordings, "*.sqlite")
                if not _recording_ready(window.analysis, database):
                    raise RuntimeError("The selected recording was not opened.")
                destination = Path(evaluation_folder)
                verify_action("select export folder", window.analysis.export_dialog, destination, database.parent)
                if len(list(destination.rglob("metrics.csv"))) != 1:
                    raise RuntimeError("The files were not exported to the selected folder.")
            finally:
                window.close()
                app.processEvents()

    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "checks": checks, "passed": True}
    (output / "storage-verification.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return evidence
