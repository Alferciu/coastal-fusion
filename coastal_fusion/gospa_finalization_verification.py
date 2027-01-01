"""Verify finalized desktop GOSPA and read-only Analysis using real recordings."""

from contextlib import closing
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import get_ident
from unittest.mock import patch

from PySide6 import QtWidgets

from . import __version__, i18n
from .analysis_reference_verification import (
    _assert_missing_reference, _cartagena, _copy_sqlite, _isolated_window, _save, _seek, _sha256,
    _verify_campaign,
)
from .autonomous_reception_verification import verify_autonomous
from .campaign_analysis_verification import _wait_for
from .config import MetricConfig
from .evaluation import GospaEvaluator
from .recording import snapshot_from_dict


_FIELDS = ("gospa", "localisation", "missed", "false")


def _read_sqlite(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def _metric_rows(path):
    """Compare persisted metrics against exact-time reference and confirmed tracks."""
    with _read_sqlite(path) as database:
        metadata = {key: json.loads(data) for key, data in database.execute("SELECT key,data FROM metadata")}
        config = metadata["configuration"]
        evaluator = GospaEvaluator(
            MetricConfig(**config["metrics"]), datetime.fromisoformat(config["epoch"].replace("Z", "+00:00")),
        )
        publications = database.execute("""
            SELECT s.time,s.data,r.truth,e.truth,e.metrics FROM snapshots s
            LEFT JOIN live_reference r USING(time)
            LEFT JOIN evaluations e USING(time)
            ORDER BY s.time
        """).fetchall()
    expected, saved = {}, {}
    for stamp, raw_frame, reference, saved_truth, raw_metrics in publications:
        if reference is not None:
            frame = snapshot_from_dict({**json.loads(raw_frame), "truth": json.loads(reference)})
            expected[stamp] = evaluator.compute(frame.tracks, frame.truth, stamp)
        if raw_metrics is None:
            continue
        values = json.loads(raw_metrics)
        saved[stamp] = tuple(values[field] for field in _FIELDS)
        if reference is None or json.loads(saved_truth) != json.loads(reference) or saved[stamp] != expected[stamp]:
            raise AssertionError(f"Stored GOSPA disagrees with the matching recorded inputs at {stamp:g} s.")
    return expected, saved, [item[0] for item in publications], config["metrics"]


def _assert_curve(curve, expected, description):
    times, values = curve.getData()
    drawn = {} if times is None else {
        float(stamp): float(value) for stamp, value in zip(times, values)
        if math.isfinite(stamp) and math.isfinite(value)
    }
    if drawn.keys() != expected.keys() or any(
        not math.isclose(value, expected[stamp], rel_tol=1e-10, abs_tol=1e-9) for stamp, value in drawn.items()
    ):
        raise AssertionError(f"Analysis did not plot the {description} values at their exact publication times.")


def _assert_metrics(window, path, expected, params, *, missing=()):
    window._open_managed_recording(path)
    pane = window.analysis
    _wait_for(lambda: pane._history_ready, "Analysis did not load GOSPA history.")
    if not pane.truth_check.isEnabled():
        raise AssertionError("The reference layer is unavailable for a recording with reference.")
    _assert_curve(pane.gospa_curve, {stamp: values[0] for stamp, values in expected.items()}, "total GOSPA")
    order = params["p"]
    pane.gospa_view.setCurrentIndex(pane.gospa_view.findData(order))
    for index, field in enumerate(_FIELDS[1:], 1):
        _assert_curve(pane.gospa_component_curves[field], {stamp: values[index] for stamp, values in expected.items()}, field)
    for stamp in dict.fromkeys(missing[:1] + missing[-1:]):
        _seek(pane, stamp)
        if pane.frame(pane.index).metrics.gospa is not None:
            raise AssertionError("An unmatched publication has GOSPA instead of a gap.")
    pane.gospa_view.setCurrentIndex(0)
    pane.truth_check.setChecked(True)
    stamp = max(expected)
    _seek(pane, stamp)
    frame = pane.frame(pane.index)
    if tuple(getattr(frame.metrics, field) for field in _FIELDS) != expected[stamp]:
        raise AssertionError("The selected publication did not load the same GOSPA values as the chart.")
    if pane.metrics.item(0, 1).text() != f"{expected[stamp][0]:.3f} m":
        raise AssertionError("The selected publication table did not display total GOSPA.")
    return {"selected_time": stamp, "selected_values": dict(zip(_FIELDS, expected[stamp]))}


def _verify_desktop(window, screenshot, *, test_mode, scenario_path):
    scenario = _cartagena(scenario_path)
    scenario.duration = 9.0
    if test_mode:
        # Use a non-default metric so the persisted evaluation proves that it
        # follows the recording's configuration rather than the defaults.
        scenario.metrics = MetricConfig(p=1.5, cutoff=173.0)
    policy = "reference" if test_mode else "available"
    window.spaces.setCurrentIndex(0)
    window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
    window.console_cycle.setValue(2.0)
    window.console_test_mode.setChecked(test_mode)
    window.editor.set_configuration(scenario)
    window.activate_reception()
    receiver = window.receiver
    gui_thread = get_ident()
    evaluated_threads = set()
    compute = GospaEvaluator.compute

    def observe_compute(evaluator, *args, **kwargs):
        evaluated_threads.add(get_ident())
        return compute(evaluator, *args, **kwargs)

    with patch.object(GospaEvaluator, "compute", observe_compute):
        if test_mode:
            window.sim_rate.setCurrentIndex(window.sim_rate.findData(10.))
        window.start_simulator()
        simulator = window.simulator
        try:
            _wait_for(lambda: receiver.latest_snapshot is not None
                      and receiver.latest_snapshot.time >= 8.0
                      and simulator.display_snapshot()["time"] >= 8.0,
                      "Cartagena did not publish the tested interval.")
            if window.truth_check.isChecked() or window.console_map.live_truth:
                raise AssertionError("The simulator reference layer must be hidden during validation.")
            path = receiver.last_recording_path
            if test_mode:
                _wait_for(lambda: not simulator.running, "The short Test run did not end naturally.")
                # Exercise the natural capture-close path. Faster wall pacing
                # for the tail keeps the verification bounded without changing
                # the logical publications or track-expiration rules.
                receiver.set_post_run_rate(100.)
                _wait_for(lambda: receiver.recording_path is None, "The Test prediction tail did not finish.")
            else:
                window.stop_simulator()
                window.stop_reception()
            _wait_for(
                lambda: path not in window.pending_recording_evaluations and _evaluation_count(path) > 0,
                "Closing the recording did not persist GOSPA.",
            )
            if simulator.error or simulator.connection_error:
                raise AssertionError(simulator.error or simulator.connection_error)
        finally:
            if window.simulator and window.simulator.running:
                window.stop_simulator()
            if window.receiver.is_active:
                window.stop_reception()
    if not evaluated_threads or gui_thread in evaluated_threads:
        raise AssertionError("Desktop evaluation did not run exclusively outside the Qt GUI thread.")
    expected, saved, times, params = _metric_rows(path)
    missing = [stamp for stamp in times if stamp not in expected]
    if not expected or saved != expected or 8.0 not in saved or (test_mode and not missing):
        raise AssertionError("The finalized recording does not cover every reference publication and leave tail gaps.")
    if params != {"p": scenario.metrics.p, "cutoff": scenario.metrics.cutoff}:
        raise AssertionError(f"Incorrect evaluation configuration stored in the recording: {params!r}.")
    digest = _sha256(path)
    with patch.object(GospaEvaluator, "compute", side_effect=AssertionError("Saved GOSPA must be read directly")) as call:
        selected = _assert_metrics(window, path, saved, params, missing=missing)
        if call.called:
            raise AssertionError("Analysis recalculated metrics that were already stored.")
    _save(window, screenshot)
    window.analysis.close_recording()
    if _sha256(path) != digest:
        raise AssertionError("Opening saved metrics in Analysis modified the recording.")
    return {
        "clock": receiver.clock_mode, "policy": policy, "parameters": params,
        "publications": len(times), "evaluated": len(saved), "without_reference": len(missing),
        "last_evaluated_time": max(saved), "last_publication": times[-1], "background": True,
        "analysis_recalculations": 0, **selected,
    }


def _evaluation_count(path):
    with _read_sqlite(path) as database:
        return database.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0]


def _verify_without_stored_metrics(window, path, source, screenshot):
    original = _copy_sqlite(source, path)
    expected, stored, times, params = _metric_rows(path)
    if not expected or stored:
        raise AssertionError("The 23:04 recording must contain reference and lack saved GOSPA.")
    members = [member for suffix in ("", "-wal") if (member := path.with_name(path.name + suffix)).exists()]
    before = {member: _sha256(member) for member in members}
    missing = [stamp for stamp in times if stamp not in expected]
    selected = _assert_metrics(window, path, expected, params, missing=missing)
    _save(window, screenshot)
    window.analysis.close_recording()
    if _evaluation_count(path) or any(_sha256(member) != digest for member, digest in before.items()):
        raise AssertionError("Analysis persisted metrics while opening the recording without stored metrics.")
    return {"input": original, "publications": len(times), "calculated_in_memory": len(expected),
            "without_reference": len(missing), "saved_evaluations_after": 0, **selected}


def _assert_variant_curves(pane, path):
    pane.open_variant_comparison()
    pane.variant_comparison.metric.setCurrentIndex(0)
    _wait_for(lambda: pane._comparison_loaded, "Analysis did not load the multivariant comparison.")
    with _read_sqlite(path) as database:
        rows = database.execute("""
            SELECT variant_id,time,metrics FROM variant_evaluations ORDER BY variant_id,time
        """)
        series = {}
        for variant, stamp, metric in rows:
            if metric is not None and (value := json.loads(metric)["gospa"]) is not None:
                series.setdefault(variant, {})[stamp] = value
    if pane.variant_comparison.curves.keys() != series.keys():
        raise AssertionError("Analysis did not show all stored variants in the comparison chart.")
    for variant, curve in pane.variant_comparison.curves.items():
        _assert_curve(curve, series[variant], f"{variant} GOSPA comparison")
    return {variant: len(values) for variant, values in series.items()}


def verify_gospa_finalization(output, *, recent_recording, campaign_recording, scenario_path):
    """Exercise the packaged application without modifying originals or leaving captures."""
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    i18n.set_language("es_ES", persist=False)
    checks = {}
    with TemporaryDirectory(prefix="gospa-finalization-", dir=output) as temporary:
        folder = Path(temporary)
        for test_mode, key in ((False, "normal"), (True, "test")):
            with _isolated_window(folder / key) as window:
                checks[key] = _verify_desktop(window, output / f"Cartagena-{key}.png", test_mode=test_mode,
                                               scenario_path=scenario_path)
        with _isolated_window(folder / "without_stored_metrics") as window:
            checks["without_stored_metrics"] = _verify_without_stored_metrics(
                window, folder / "Cartagena-2304.sqlite", recent_recording, output / "Cartagena-2304.png",
            )
        campaign = folder / "campaign.sqlite"
        origin = _copy_sqlite(campaign_recording, campaign)
        before = _sha256(campaign)
        with _isolated_window(folder / "campaign") as window:
            # Verify Analysis uses the variant's stored metrics on both the
            # single-variant plots and its comparison tab.
            with patch.object(GospaEvaluator, "compute", side_effect=AssertionError("Campaign metrics were stored")) as call:
                reference = _verify_campaign(window, campaign, output / "Multivariante.png")
                series = _assert_variant_curves(window.analysis, campaign)
                if call.called:
                    raise AssertionError("Opening the multivariant recording recalculated GOSPA.")
            checks["campaign"] = {"input": origin, "reference_samples": reference["reference_samples"],
                                  "variants": series, "reference_checks": len(reference["samples"])}
        if _sha256(campaign) != before:
            raise AssertionError("Analysis modified the multivariant SQLite.")
        with _isolated_window(folder / "autonomous") as window:
            autonomous = verify_autonomous(window)
            path = window.receiver.last_recording_path
            _wait_for(lambda: path not in window.pending_recording_evaluations,
                      "Autonomous recording was not released.")
            checks["autonomous"] = {**_assert_missing_reference(window, path), "source": autonomous}
            pane = window.analysis
            _wait_for(lambda: pane._history_ready, "The autonomous recording's history was not loaded.")
            _assert_curve(pane.gospa_curve, {}, "autonomous GOSPA")
            if _evaluation_count(path) or pane.frame(pane.index).metrics.gospa is not None:
                raise AssertionError("Autonomous reception without reference acquired GOSPA values.")
            _save(window, output / "Sin-referencia.png")
    evidence = {"version": __version__, "frozen": getattr(sys, "frozen", False), "launcher": sys.executable,
                "checks": checks, "passed": True}
    (output / "gospa-finalization-verification.json").write_text(
        json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    return evidence
