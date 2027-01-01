"""Verify recorded reference in the Windows Analysis workspace."""

from contextlib import closing, contextmanager
from hashlib import file_digest
import json
from math import isclose
from pathlib import Path
from shutil import copyfile
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from . import __version__, desktop_controls, i18n
from .autonomous_reception_verification import verify_autonomous
from .campaign_analysis_verification import _wait_for
from .campaign_capture import capture_campaign
from .campaign_store import campaign_variants, process_variant
from .config import ScenarioConfig
from .i18n import tr
from .product_window import ProductWindow


@contextmanager
def _isolated_window(folder):
    folder.mkdir()

    def private_settings():
        return QtCore.QSettings(str(folder / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

    with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
        window = ProductWindow(recording_directory=folder / "recordings", reception_port=0, causal_input=True)
        try:
            window.resize(1440, 900)
            window.show()
            QtWidgets.QApplication.processEvents()
            yield window
        finally:
            window.close()
            QtWidgets.QApplication.processEvents()


def _cartagena(path):
    scenario = ScenarioConfig.load_scenario(path)
    if scenario.duration != 915:
        raise AssertionError("The default verification scenario must be definitive Cartagena.")
    return scenario


def _drawn_positions(pane):
    return [
        (float(east), float(north))
        for item in pane.map.items_by_layer.get("truth", ())
        if item.isVisible() and hasattr(item, "getData")
        for east, north in zip(*item.getData())
    ]


def _assert_reference(pane, stamp, expected):
    frame = pane.frame(pane.index)
    if frame.time != stamp or pane.map.snapshot.time != stamp:
        raise AssertionError(f"Analysis did not retain the selected publication at {stamp:g} s.")
    positions = {point.truth_id: (point.state[0], point.state[2]) for point in frame.truth}
    if (positions.keys() != expected.keys() or any(
        not isclose(value, expected[identifier][axis], abs_tol=1e-6)
        for identifier, coords in positions.items()
        for axis, value in enumerate(coords)
    )):
        raise AssertionError(f"Analysis reference positions differ from the source at {stamp:g} s: {positions!r}.")
    if any(point.time != stamp for point in frame.truth):
        raise AssertionError(f"A reference point carries a timestamp other than {stamp:g} s.")
    _wait_for(lambda: sorted(_drawn_positions(pane)) == sorted(positions.values()),
              f"The map did not draw the selected reference at {stamp:g} s.", timeout=5)
    return {"time": stamp, "vessels": len(positions), "east_north_m": positions}


def _seek(pane, stamp):
    times = pane.reader.times(limit=pane.frame_count)
    if stamp not in times:
        raise AssertionError(f"There is no publication at the requested instant {stamp:g} s.")
    pane.slider.setValue(times.index(stamp))


def _save(window, path):
    window.analysis.map.auto_fit()
    QtWidgets.QApplication.processEvents()
    if not window.grab().save(str(path)):
        raise OSError(f"Could not save Analysis screenshot at {path}.")


def _sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _verify_live(window, screenshot, *, test_mode, scenario_path):
    scenario = _cartagena(scenario_path)
    window.spaces.setCurrentIndex(0)
    window.console_processing.setCurrentIndex(window.console_processing.findData("available"))
    window.console_test_mode.setChecked(test_mode)
    window.activate_reception()
    receiver = window.receiver
    expected = {}
    stamps = (2.0, 8.0)
    try:
        window.editor.set_configuration(scenario)
        if test_mode:
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(10.))
        if window.truth_check.isChecked():
            raise AssertionError("Live reference visibility must be off throughout capture.")
        window.start_simulator()
        simulator = window.simulator
        _wait_for(lambda: receiver.latest_snapshot is not None
                  and receiver.latest_snapshot.time >= stamps[-1]
                  and simulator.display_snapshot()["time"] >= stamps[-1],
                  "Cartagena did not publish the tested interval.")
        if not simulator.running or simulator.error or simulator.connection_error:
            raise AssertionError(f"Cartagena simulation failed: {simulator.error or simulator.connection_error}.")
        if window.truth_check.isChecked() or window.console_map.live_truth:
            raise AssertionError("The Console drew live reference during the recording.")
        if test_mode:
            for stamp in stamps:
                truth = simulator.truth_at(stamp - simulator.session_offset)
                expected[stamp] = {point.truth_id: (point.state[0], point.state[2]) for point in truth}
        capture = receiver.last_recording_path
    finally:
        if window.simulator:
            window.stop_simulator()
        window.stop_reception()

    _wait_for(lambda: capture not in window.pending_recording_evaluations,
              "The desktop did not finish evaluating the stopped recording.")
    with closing(sqlite3.connect(capture.as_uri() + "?mode=ro", uri=True)) as db:
        saved = dict(db.execute("SELECT time,json_extract(metrics,'$.gospa') FROM evaluations WHERE time IN (?,?)", stamps))
    window._open_managed_recording(capture)
    pane = window.analysis
    if not pane.truth_check.isEnabled() or pane.truth_check.isChecked():
        raise AssertionError("Analysis cannot opt in to the captured live reference.")
    pane.truth_check.click()
    evidence = []
    for stamp in stamps:
        _seek(pane, stamp)
        frame = pane.frame(pane.index)
        if len(frame.truth) != 4 or frame.metrics.truth_count != 4:
            raise AssertionError(f"Cartagena must have four recorded vessels at {stamp:g} s.")
        if (saved.get(stamp) is None or frame.metrics.gospa != saved[stamp]
                or pane.metrics.item(0, 1).text() != f"{saved[stamp]:.3f} m"):
            raise AssertionError("Analysis did not display the GOSPA stored at the selected publication.")
        points = expected.get(stamp, {point.truth_id: (point.state[0], point.state[2]) for point in frame.truth})
        evidence.append(_assert_reference(pane, stamp, points))
    start, end = [sample["east_north_m"]["service"] for sample in evidence]
    _, speed_east, _, speed_north = next(vessel.initial_state for vessel in scenario.vessels
                                         if vessel.truth_id == "service")
    elapsed = stamps[1] - stamps[0]
    if not (isclose(end[0] - start[0], speed_east * elapsed, abs_tol=1e-4)
            and isclose(end[1] - start[1], speed_north * elapsed, abs_tol=1e-4)):
        raise AssertionError("Recorded service vessel motion does not match the sampled time interval.")
    _save(window, screenshot)
    pane.truth_check.click()
    _wait_for(lambda: not _drawn_positions(pane), "Recorded reference remains visible after unchecking.", timeout=5)
    return {"clock": receiver.clock_mode, "policy": "available", "seed": scenario.seed,
            "overlay_during_capture": False, "publications": pane.frame_count,
            "samples": evidence, "hidden_after_unchecking": True}


def _assert_missing_reference(window, path):
    window._open_managed_recording(path)
    pane = window.analysis
    if (not pane.frame_count or pane.truth_check.isEnabled() or pane.truth_check.isChecked()
            or tr("No recorded reference") not in pane.label.text() or pane.frame(pane.index).truth):
        raise AssertionError(f"Analysis did not explain the lack of recorded reference: {pane.label.text()!r}.")
    return {"reference": False, "label": tr("No recorded reference"), "publications": pane.frame_count}


def _verify_no_reference(window, screenshot):
    autonomous = verify_autonomous(window)
    path = window.receiver.last_recording_path
    _wait_for(lambda: path not in window.pending_recording_evaluations,
              "The autonomous recording was not released.")
    evidence = _assert_missing_reference(window, path)
    _save(window, screenshot)
    return {**evidence, "autonomous": autonomous}


def _copy_sqlite(recording, path):
    source = Path(recording).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    for suffix in ("", "-wal", "-shm"):
        member = source.with_name(source.name + suffix)
        if member.exists():
            copyfile(member, path.with_name(path.name + suffix))
    return str(source)


def _campaign_copy(folder, recording, scenario_path):
    path = folder / "verification-campaign.sqlite"
    if recording:
        return path, _copy_sqlite(recording, path)
    scenario = _cartagena(scenario_path)
    scenario.recorded_until = 9.0
    capture_campaign(scenario, path, rate=0)
    for variant in campaign_variants(.25, (1, 2, 5, 10)):
        result = process_variant(path, variant)
        if result["status"] != "completed":
            raise AssertionError(f"Headless variant did not finish: {result!r}.")
    return path, "bounded headless verification capture"


def _verify_campaign(window, path, screenshot):
    stamps = (2.0, 8.0)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        stored = {
            stamp: {point["truth_id"]: (point["state"][0], point["state"][2]) for point in json.loads(payload)}
            for stamp, payload in db.execute("SELECT time, truth FROM campaign_reference WHERE time IN (?, ?)", stamps)
        }
        reference_samples = db.execute("SELECT COUNT(*) FROM campaign_reference").fetchone()[0]
        variants = {identifier for identifier, in db.execute(
            "SELECT id FROM campaign_variants WHERE json_extract(data, '$.status')='completed'")}
    if set(stored) != set(stamps) or not all(stored.values()):
        raise AssertionError("The headless SQLite is missing the selected Cartagena reference.")
    window._open_managed_recording(path)
    pane = window.analysis
    actual = {pane.variant_selector.itemData(index) for index in range(pane.variant_selector.count())
              if pane.variant_selector.model().item(index).isEnabled()}
    if len(variants) < 2 or actual != variants or not pane.truth_check.isEnabled():
        raise AssertionError("The multivariant recording or its reference is unavailable in Analysis.")
    pane.truth_check.click()
    measurements = []
    for stamp in stamps:
        _seek(pane, stamp)
        for index in range(pane.variant_selector.count()):
            if pane.variant_selector.itemData(index) not in variants:
                continue
            pane.variant_selector.setCurrentIndex(index)
            if not pane.truth_check.isChecked() or pane.reader.variant != pane.variant_selector.currentData():
                raise AssertionError("Selecting a variant cleared the reference or failed to switch the recording.")
            row = _assert_reference(pane, stamp, stored[stamp])
            measurements.append({"variant": pane.reader.variant, **row})
    _save(window, screenshot)
    return {"reference_samples": reference_samples, "samples": measurements}


def verify_recorded_reference(output, *, scenario_path, campaign_recording=None, recent_recording=None):
    """Check Analysis in three recording workflows without touching desktop data."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="recorded-reference-", dir=output) as temporary:
        folder = Path(temporary)
        campaign, campaign_source = _campaign_copy(folder, campaign_recording, scenario_path)
        campaign_digest = _sha256(campaign)
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        app.setStyle("Fusion")
        i18n.set_language("es_ES", persist=False)
        checks = {}
        with _isolated_window(folder / "normal") as window:
            checks["live_normal"] = _verify_live(window, output / "analisis-directo-normal.png",
                                                 test_mode=False, scenario_path=scenario_path)
        with _isolated_window(folder / "test") as window:
            checks["live_test"] = _verify_live(window, output / "analisis-directo-pruebas.png",
                                               test_mode=True, scenario_path=scenario_path)
            checks["campaign"] = _verify_campaign(window, campaign, output / "analisis-multivariante.png")
        if _sha256(campaign) != campaign_digest:
            raise AssertionError("Opening the recording in Analysis changed the headless SQLite.")
        with _isolated_window(folder / "autonomous") as window:
            checks["autonomous"] = _verify_no_reference(window, output / "analisis-autonomo.png")
            if recent_recording:
                recent = folder / "recent-dev4.sqlite"
                original = _copy_sqlite(recent_recording, recent)
                checks["recent_dev4_recording"] = {"original": original, **_assert_missing_reference(window, recent)}
    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "launcher": sys.executable,
                "campaign_source": campaign_source, "campaign_sha256": campaign_digest,
                "checks": checks, "passed": True}
    (output / "recorded-reference-verification.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n",
                                                                 encoding="utf-8")
    return evidence
