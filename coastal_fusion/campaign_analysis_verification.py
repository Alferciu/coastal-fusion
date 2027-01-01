"""Exercise the actual Analysis workspace against existing read-only recordings."""
from dataclasses import asdict
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from PySide6 import QtWidgets

from . import __version__, i18n
from .analysis_comparison import variant_label


def _wait_for(predicate, description, timeout=20.0):
    deadline = monotonic() + timeout
    while not predicate():
        if monotonic() >= deadline:
            raise TimeoutError(description)
        QtWidgets.QApplication.processEvents()
        # Give the Python query worker time to acquire the interpreter while
        # this synchronous verifier pumps the main Qt loop.
        sleep(.02)


def verify_campaign_analysis(recording, output):
    from .analysis_reference_verification import _isolated_window

    source = Path(recording).resolve()
    with source.open('rb') as binary:
        before = file_digest(binary, 'sha256').hexdigest()
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    with TemporaryDirectory(prefix="workspace-", dir=output) as temporary:
        with _isolated_window(Path(temporary) / "isolated") as window:
            i18n.set_language("es_ES", persist=False)
            window._open_managed_recording(source)
            pane = window.analysis
            if not pane.frame_count:
                raise AssertionError("Analysis did not open the recording's publications.")
            pane.set_frame(pane.frame_count // 2)
            frame = pane.frame(pane.index)
            timestamp = frame.time
            if pane.truth_check.isEnabled():
                pane.truth_check.click()
            expected = pane.reader.variants()
            if len(expected) > 1:
                checked, series = _check_variants(window, expected, frame, output)
            else:
                if pane.variant_controls.isVisible():
                    raise AssertionError("A single recording opened with campaign controls visible.")
                checked, series = [_check_view(window, frame)], {}
            pane.close_recording()
            if pane.reader is not None or pane._query_worker is not None or pane.variant_controls.isVisible():
                raise AssertionError("Closing the recording left its reader, query worker or variant controls active.")
    with source.open('rb') as binary:
        if file_digest(binary, 'sha256').hexdigest() != before:
            raise AssertionError("Analysis modified the input recording.")
    report = {"version": __version__, "frozen": getattr(sys, 'frozen', False), "recording": str(source),
              "selected_time": timestamp, "variants": checked, "comparison_series": series,
              "recording_sha256": before, "passed": True}
    (output/'campaign-analysis-verification.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report


def _check_view(window, initial_frame):
    pane = window.analysis
    reader = pane.reader
    frame = pane.frame(pane.index)
    if frame.time != initial_frame.time or frame.truth != initial_frame.truth or pane.map.snapshot != frame:
        raise AssertionError("Analysis did not retain the publication time and reference on the map.")
    reports = [asdict(report) for report in reader.reports()]
    events = reader.events()
    _wait_for(lambda: pane._history_ready and pane.reports._details == reports and pane.events._details == events,
              "Reports, events or metrics did not load for the selected variant.")
    if frame.metrics.gospa is not None and pane.metrics.item(0, 1).text() != f"{frame.metrics.gospa:.3f} m":
        raise AssertionError("The metrics table differs from the selected publication.")
    track = next((track for track in frame.tracks if track.confirmed), None)
    if track is not None:
        window._inspect_from_space(2, window._select_track, track.number)
        if window.properties.token != ("track", track.number) or window._provenance_key[0] != (reader.path, reader.variant):
            raise AssertionError("The Inspector retained data from another variant.")
    return {"variant": reader.variant, "publications": pane.frame_count, "gospa": frame.metrics.gospa,
            "gospa_points": len(pane._gospa_hover_points), "reports_on_first_page": len(reports),
            "events_on_first_page": len(events), "inspected_track": None if track is None else track.number}


def _check_variants(window, expected, frame, output):
    pane = window.analysis
    if not pane.compare_variants_button.isVisible() or pane.variant_selector.count() != len(expected):
        raise AssertionError("The active-variant and comparison controls are unavailable.")
    checked = []
    for variant in expected:
        pane.variant_selector.setCurrentIndex(pane.variant_selector.findData(variant["id"]))
        if pane.reader.variant != variant["id"] or not pane.truth_check.isChecked():
            raise AssertionError("Variant selection did not preserve the reference layer.")
        checked.append(_check_view(window, frame))
    if pane.reader.variant == "immediate" and window.selected_track is not None:
        window._open_track_reports(2, window.selected_track)
        reports = window._track_report_dialogs[-1]
        immediate = next(variant for variant in expected if variant["id"] == "immediate")
        if reports.reader.variant != "immediate" or variant_label(immediate) not in reports.windowTitle():
            raise AssertionError("The associated reports window opened the wrong variant.")
        reports.close()

    pane.compare_variants_button.click()
    dialog = pane._comparison_dialog
    _wait_for(lambda: pane._comparison_loaded, "Campaign comparison did not load.")
    dialog.close()
    if dialog.isVisible():
        raise AssertionError("The comparison window did not close.")
    pane.compare_variants_button.click()
    if pane._comparison_dialog is not dialog or not dialog.isVisible():
        raise AssertionError("The comparison could not be reopened from the same recording.")
    i18n.set_language("en_GB", persist=False)
    if dialog.windowTitle() != "Variant comparison" or pane.compare_variants_button.text() != "Compare variants…":
        raise AssertionError("Campaign controls did not switch to English.")
    i18n.set_language("es_ES", persist=False)
    series = {}
    for index, name in ((0, "gospa"), (1, "localisation"), (4, "radar_position_aoi"), (8, "radar_position_available")):
        pane.variant_comparison.metric.setCurrentIndex(index)
        series[name] = {key: len(plot.getData()[0]) for key, plot in pane.variant_comparison.curves.items()}
        if len(series[name]) != len(expected) or not all(series[name].values()):
            raise AssertionError(f"The comparison plot is missing {name} series.")
    pane.variant_comparison.metric.setCurrentIndex(0)
    QtWidgets.QApplication.processEvents()
    if not dialog.grab().save(str(output / "comparacion-variantes.png")):
        raise OSError("Could not save the variant comparison screenshot.")
    dialog.close()
    QtWidgets.QApplication.processEvents()
    if not window.grab().save(str(output / "variante-activa.png")):
        raise OSError("Could not save the active variant screenshot.")
    return checked, series
