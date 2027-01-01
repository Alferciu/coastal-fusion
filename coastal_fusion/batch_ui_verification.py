"""Verify native batch browsing without changing the saved results."""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from shutil import copyfile
from statistics import stdev
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from . import __version__, i18n
from .analysis_reference_verification import _isolated_window, _sha256
from .batch_results_dialog import _batch_files
from .campaign_analysis_verification import _wait_for
from .project_paths import BATCH_EXPORT_DIRECTORY, configuration_directory


_TABLES = {
    "by-seed.csv": "seeds",
    "by-variant.csv": "means",
    "paired-by-seed.csv": "seed_pairs",
    "paired-summary.csv": "pairs",
}
_SAMPLE_STD = {
    "by-variant.csv": ("by-seed.csv", "value", "n_seeds", ()),
    "paired-summary.csv": ("paired-by-seed.csv", "difference", "n_pairs", ("baseline", "direction")),
}
_CASE_FIELDS = ("scenario", "condition")
_METRIC_KEY = (*_CASE_FIELDS, "variant", "metric")


def _inventory(folder):
    return {item.relative_to(folder).as_posix(): _sha256(item) if item.is_file() else None
            for item in folder.rglob("*")}


def _show_batch(window, folder):
    window.spaces.setCurrentIndex(2)
    pane = window.analysis
    with patch.object(QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(folder)):
        pane.open_batch_button.click()
    dialog = pane._batch_results
    if dialog is None:
        raise AssertionError("The Analysis batch-results action did not open its dialog.")
    _wait_for(lambda: not dialog.busy, "Analysis did not finish loading the batch.", timeout=45)
    if not all(button.isEnabled() for button in (dialog.tables_button, dialog.figures_button,
                                                  dialog.export_button, dialog.open_folder_button)):
        raise AssertionError(f"Batch consultation and export actions are not enabled. {dialog.status.text()}")
    return pane, dialog


def _capture(widget, filename):
    QtWidgets.QApplication.processEvents()
    if not widget.grab().save(str(filename)):
        raise OSError(f"Could not save Analysis screenshot at {filename}.")


def _table_expectations(folder):
    tables = {}
    for filename in _TABLES:
        with (folder / filename).open(encoding="utf-8-sig", newline="") as stream:
            tables[filename] = list(csv.DictReader(stream))
    return tables


def _sample_deviations(exported, filename):
    detail, field, count, extra = _SAMPLE_STD[filename]
    group_fields = (*_METRIC_KEY, *extra)
    by_seed = defaultdict(dict)
    for row in exported[detail]:
        group = by_seed[tuple(row[name] for name in group_fields)]
        seed = row["seed"]
        if seed in group:
            raise AssertionError(f"More than one {detail} value for seed {seed} in a statistical group.")
        group[seed] = None if row[field] == "" else float(row[field])
    result = []
    for row in exported[filename]:
        seeds = by_seed[tuple(row[name] for name in group_fields)]
        values = [value for value in seeds.values() if value is not None]
        if len(values) != int(row[count]):
            raise AssertionError(f"The valid seed count differs from the underlying {detail} rows.")
        result.append((row, stdev(values) if len(values) > 1 else None))
    return result


def _check_tab_deviations(dialog, exported, case, *, language):
    locale_name, expected_header = {"es": ("es_ES", "Desviación típica"),
                                    "en": ("en_GB", "Sample standard deviation")}[language]
    locale = QtCore.QLocale(locale_name)
    checked = {}
    for filename in _SAMPLE_STD:
        table = getattr(dialog, _TABLES[filename])
        model = table.model()
        headers = [model.headerData(index, QtCore.Qt.Orientation.Horizontal)
                   for index in range(model.columnCount())]
        if expected_header not in headers:
            raise AssertionError(f"The {language} sample deviation column is missing from {filename}.")
        column = headers.index(expected_header)
        expected = Counter((sample_std, "—" if sample_std is None else locale.toString(sample_std, "g", 6))
                           for row, sample_std in _sample_deviations(exported, filename)
                           if tuple(row[key] for key in _CASE_FIELDS) == case)
        displayed = Counter((model.index(index, column).data(QtCore.Qt.ItemDataRole.UserRole),
                             model.index(index, column).data()) for index in range(model.rowCount()))
        if displayed != expected:
            raise AssertionError(f"The {language} sample deviations in {filename} differ from the per-seed values.")
        checked[filename] = {"values": sum(expected.values()) - expected[None, "—"],
                             "unavailable": expected[None, "—"]}
    return checked


def _check_tables(dialog, export, screenshots=None):
    dialog.tables_button.click()
    if not dialog.tabs.isVisible() or dialog.tabs.count() != len(_TABLES):
        raise AssertionError("The four statistical tables were not available inside Analysis.")
    exported = _table_expectations(export)
    expected = {name: Counter((row["scenario"], row["condition"]) for row in rows)
                for name, rows in exported.items()}
    variants = {row["variant"] for row in exported["by-variant.csv"]}
    exposed = set()
    cases = {}
    for index in range(dialog.condition.count()):
        dialog.condition.setCurrentIndex(index)
        case = tuple(dialog.condition.currentData())
        exposed.add(case)
        counts = {filename: getattr(dialog, name).model().rowCount() for filename, name in _TABLES.items()}
        if not counts["by-variant.csv"] or counts != {name: rows[case] for name, rows in expected.items()}:
            raise AssertionError(f"The condition filter displayed unexpected statistical rows for {case}: {counts}.")
        cases[dialog.condition.currentText()] = counts
    if exposed != set(expected["by-variant.csv"]):
        raise AssertionError("The condition selector does not cover the recorded conditions.")
    dialog.condition.setCurrentIndex(0)
    first_case = tuple(dialog.condition.currentData())
    dialog.metric_filter.setCurrentIndex(dialog.metric_filter.findData("gospa"))
    metric_counts = {filename: getattr(dialog, name).model().rowCount() for filename, name in _TABLES.items()}
    if metric_counts != {name: sum(row["metric"] == "gospa" and (row["scenario"], row["condition"]) == first_case
                                   for row in rows) for name, rows in exported.items()}:
        raise AssertionError("The GOSPA filter did not select the same rows as the export.")
    dialog.tabs.setCurrentWidget(dialog.seeds)
    if dialog.seed_filter.count() < 2:
        raise AssertionError("Recorded seeds were not made available to the detailed table.")
    dialog.seed_filter.setCurrentIndex(1)
    seed = str(dialog.seed_filter.currentData())
    seed_count = sum(row["seed"] == seed and row["metric"] == "gospa" and
                     (row["scenario"], row["condition"]) == first_case for row in exported["by-seed.csv"])
    if not seed_count or dialog.seeds.model().rowCount() != seed_count:
        raise AssertionError("The seed filter did not display the selected seed's GOSPA values.")
    dialog.metric_filter.setCurrentIndex(0)
    dialog.seed_filter.setCurrentIndex(0)
    dialog.tabs.setCurrentWidget(dialog.means)
    dialog.resize(1160, 710)
    sample_deviations = {"es": _check_tab_deviations(dialog, exported, first_case, language="es")}
    if screenshots:
        _capture(dialog, screenshots[0])
        dialog.resize(1240, 670)
        dialog.tabs.setCurrentWidget(dialog.pairs)
        dialog.metric_filter.setCurrentIndex(dialog.metric_filter.findData("gospa"))
        _capture(dialog, screenshots[1])
        dialog.metric_filter.setCurrentIndex(0)
        dialog.tabs.setCurrentWidget(dialog.means)
    spanish = [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())]
    i18n.set_language("en_GB", persist=False)
    try:
        english = [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())]
        if any(before == after for before, after in zip(spanish, english)):
            raise AssertionError("One or more statistics tabs did not change language.")
        if tuple(dialog.condition.currentData()) != first_case or not all(
                getattr(dialog, name).model().rowCount() == expected[filename][first_case]
                for filename, name in _TABLES.items()):
            raise AssertionError("Changing language affected the selected table data.")
        sample_deviations["en"] = _check_tab_deviations(dialog, exported, first_case, language="en")
    finally:
        i18n.set_language("es_ES", persist=False)
    return {"cases": cases, "variants": sorted(variants), "gospa_filter": metric_counts,
            "example_seed": {"value": seed, "gospa_rows": seed_count},
            "sample_deviations_displayed": sample_deviations,
            "translated_tabs": {"es": spanish, "en": english}}


def _figures(dialog, *, screenshot=None):
    dialog.figures_button.click()
    _wait_for(lambda: not dialog.busy, "The batch figure browser did not complete rendering.", timeout=60)
    browser = dialog.figure_browser
    if browser is None or not browser.isVisible():
        raise AssertionError(f"The batch figure browser did not open. {dialog.status.text()}")
    selector = browser.figure_selector
    names = [selector.itemData(index) for index in range(selector.count())]
    if len(names) < 6 or len(set(names)) != len(names):
        raise AssertionError(f"The figure browser did not list the available figures: {names!r}.")
    for index, name in enumerate(names):
        selector.setCurrentIndex(index)
        if selector.currentData() != name or not browser.view.isVisible() or browser.scene.sceneRect().isEmpty():
            raise AssertionError(f"Could not display the selected figure {name!r}.")
    selector.setCurrentIndex(0)
    browser.resize(1190, 800)
    QtWidgets.QApplication.processEvents()
    browser.fit_button.click()
    fit = browser.zoom_factor
    browser.zoom_in_button.click()
    zoomed = browser.zoom_factor
    if not zoomed > fit > 0:
        raise AssertionError("The figure zoom control did not enlarge the plot.")
    browser.zoom_out_button.click()
    if not browser.zoom_factor < zoomed:
        raise AssertionError("The figure zoom-out control did not reduce the plot.")
    browser.fit_button.click()
    if screenshot is not None:
        _capture(browser, screenshot)
    spanish = browser.windowTitle(), selector.currentText()
    i18n.set_language("en_GB", persist=False)
    try:
        english = browser.windowTitle(), selector.currentText()
        if spanish == english or selector.currentData() != names[0]:
            raise AssertionError("Changing language did not retain and translate the selected figure.")
    finally:
        i18n.set_language("es_ES", persist=False)
    browser.close()
    if browser.isVisible():
        raise AssertionError("Closing the native figure browser did not hide it.")
    return {"files_displayed": names, "fit_scale": fit, "enlarged_scale": zoomed,
            "translated_figure": {"es": spanish, "en": english}}


def _has_sample_column(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return "sample_std" in next(csv.reader(stream), ())


def _assert_csv_projection(current, historical):
    with current.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    if not rows or rows[0].count("sample_std") != 1:
        raise AssertionError(f"{current.name} does not contain exactly one sample deviation column.")
    column = rows[0].index("sample_std")
    projected = [row[:column] + row[column + 1:] for row in rows]
    with historical.open(encoding="utf-8-sig", newline="") as stream:
        if projected != list(csv.reader(stream)):
            raise AssertionError(f"Existing columns and row order changed in {current.name}.")


def _check_export_deviations(destination):
    exported = _table_expectations(destination)
    checked = {}
    for filename, (detail, _, _, _) in _SAMPLE_STD.items():
        if not _has_sample_column(destination / filename) or _has_sample_column(destination / detail):
            raise AssertionError("Sample deviation must be exported once, in the statistical summary only.")
        values = unavailable = 0
        for row, expected in _sample_deviations(exported, filename):
            written = row["sample_std"]
            if expected is None:
                unavailable += 1
                if written != "":
                    raise AssertionError(f"Sample deviation is defined for fewer than two seeds in {filename}.")
            elif written == "" or float(written) != expected:
                raise AssertionError(f"Sample deviation in {filename} differs from the per-seed values.")
            else:
                values += 1
        checked[filename] = {"values": values, "unavailable": unavailable}
    return checked


def _check_export(destination, reference=None):
    tables = {item.name for item in destination.glob("*.csv")}
    pdfs = {item.stem for item in destination.glob("*.pdf")}
    pngs = {item.stem for item in destination.glob("*.png")}
    if tables != set(_TABLES) or not pdfs or pdfs != pngs or not (destination / "method.json").is_file():
        raise AssertionError("Analysis did not export four tables and matching PDF and PNG pairs.")
    names = tables | {stem + suffix for stem in pdfs for suffix in (".pdf", ".png")} | {"method.json"}
    hashes = {name: _sha256(destination / name) for name in sorted(names)}
    historical_method_text = []
    historical_csv_projections = []
    sample_deviations = _check_export_deviations(destination)
    method = json.loads((destination / "method.json").read_text(encoding="utf-8"))
    if not method["method"].get("sample_standard_deviation"):
        raise AssertionError("The method notes do not document sample deviation.")
    if reference is not None:
        for name, digest in hashes.items():
            if not (reference / name).is_file():
                raise AssertionError(f"Reference export is missing {name}.")
            if digest == _sha256(reference / name):
                continue
            if name in _SAMPLE_STD and not _has_sample_column(reference / name):
                _assert_csv_projection(destination / name, reference / name)
                historical_csv_projections.append(name)
                continue
            if name != "method.json":
                raise AssertionError(f"Analysis and the reference export differ in {name}.")
            # The historical five-variant export describes only its original contrast.
            # Preserve strict equality for both the numeric files and every other metadata field.
            old = json.loads((reference / name).read_text(encoding="utf-8"))
            variants = {row["variant"] for row in _table_expectations(reference)["by-variant.csv"]}
            if "immediate" not in variants:
                for field in ("paired_descriptives", "paired_variants"):
                    if old["method"][field] != method["method"][field]:
                        old["method"][field] = method["method"][field]
                        historical_method_text.append(field)
            if "sample_standard_deviation" not in old["method"]:
                old["method"]["sample_standard_deviation"] = method["method"]["sample_standard_deviation"]
                historical_method_text.append("sample_standard_deviation")
            if old != method:
                raise AssertionError("Analysis and the reference export differ in their method metadata.")
    return {"tables": sorted(tables), "pdf_png_pairs": len(pdfs), "compared_with_cli": reference is not None,
            "historical_method_text_updated": historical_method_text,
            "historical_csv_projections_equal": historical_csv_projections,
            "sample_deviations": sample_deviations, "hashes": hashes}


def _check_batch(window, path, destination, *, screenshots=None, cli_reference=None, render_without_exports=False):
    source_files = _batch_files(path)
    folder = source_files[0].parent
    canonical = folder / BATCH_EXPORT_DIRECTORY
    baseline = (Path(cli_reference).resolve() if cli_reference is not None else
                canonical if canonical.is_dir() else None)
    before = _inventory(folder)
    pane, dialog = _show_batch(window, folder)
    table_screenshots = (screenshots[0], screenshots[2]) if screenshots else None
    upgraded_via_picker = False
    try:
        opened = []

        def open_folder(url):
            opened.append(Path(url.toLocalFile()).resolve())
            return True

        with patch.object(QtGui.QDesktopServices, "openUrl", side_effect=open_folder):
            figures = _figures(dialog, screenshot=screenshots[1] if screenshots else None)
            tables = _check_tables(dialog, baseline, screenshots=table_screenshots) if baseline else None
            if opened or _inventory(folder) != before:
                raise AssertionError("Consulting tables or figures started Explorer or changed the source batch.")
            dialog.open_folder_button.click()
            expected_folder = canonical if canonical.is_dir() else folder
            if opened != [expected_folder]:
                raise AssertionError(f"The folder action did not open {expected_folder}.")
            default = canonical.with_name("tablas-y-figuras-actualizadas") if canonical.exists() else canonical
            if render_without_exports:
                destination = canonical
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=("", "")) as cancelled:
                dialog.export_button.click()
            if not cancelled.called or opened != [expected_folder] or _inventory(folder) != before:
                raise AssertionError("Cancelling the export picker changed the source batch.")
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName",
                              return_value=(str(destination), "")) as chosen:
                dialog.export_button.click()
            if not chosen.called or chosen.call_args.args[2] != str(default):
                raise AssertionError("Batch export did not suggest a new folder within the batch.")
            upgraded_via_picker = canonical.is_dir() and any(
                not (canonical / name).is_file() or not _has_sample_column(canonical / name) for name in _SAMPLE_STD)
            _wait_for(lambda: not dialog.busy, "Analysis did not finish exporting the batch.", timeout=60)
            if opened != [expected_folder]:
                raise AssertionError("The export action unexpectedly opened Explorer.")
            dialog.open_folder_button.click()
            if opened != [expected_folder, destination]:
                raise AssertionError("Opening results did not select the newest export folder.")
        exports = _check_export(destination, baseline)
        if tables is None:
            tables = _check_tables(dialog, destination, screenshots=table_screenshots)
        after = _inventory(folder)
        if render_without_exports:
            after = {name: digest for name, digest in after.items()
                     if name != BATCH_EXPORT_DIRECTORY and not name.startswith(BATCH_EXPORT_DIRECTORY + "/")}
        if before != after:
            raise AssertionError("Analysis changed the source batch files.")
    finally:
        pane.close_batch_results()
        QtWidgets.QApplication.processEvents()
    if pane._batch_results is not None:
        raise AssertionError("The batch dialog was not released after closing.")
    return {"input": str(folder), "tables_viewed": tables, "figures_viewed": figures,
            "export": exports, "folder_action": str(expected_folder), "source_unchanged": True,
            "consultation_wrote_files": False, "rendered_without_initial_exports": render_without_exports,
            "historical_export_upgraded_via_picker": upgraded_via_picker}


def verify_batch_ui(batch_path, output, *, cli_reference=None, synthetic_batch=None):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    settings_path = configuration_directory() / "preferences.ini"
    settings_before = _sha256(settings_path) if settings_path.is_file() else None
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    prior_language = i18n.language()
    screenshots = (output / "Resultados-de-lote.png", output / "Graficas-del-lote.png",
                   output / "Resumen-pareado.png")
    checks = {}
    try:
        i18n.set_language("es_ES", persist=False)
        with TemporaryDirectory(prefix="batch-ui-", dir=output) as temporary:
            folder = Path(temporary)
            with _isolated_window(folder / "workspace") as window:
                checks["batch"] = _check_batch(window, batch_path, folder / "chapter-6",
                                                screenshots=screenshots, cli_reference=cli_reference)
                if synthetic_batch is not None:
                    checks["synthetic"] = _check_batch(window, synthetic_batch, folder / "second-batch")
                    # Check the render-on-demand path and the explicit export button on a private,
                    # two-file projection of the additional batch. No scientific data is recomputed.
                    unexported = folder / "unexported"
                    unexported.mkdir()
                    for item in _batch_files(synthetic_batch):
                        copyfile(item, unexported / item.name)
                    original_exports = _batch_files(synthetic_batch)[0].parent / BATCH_EXPORT_DIRECTORY
                    checks["unexported"] = _check_batch(window, unexported, None,
                                                        cli_reference=original_exports if original_exports.is_dir() else None,
                                                        render_without_exports=True)
    finally:
        i18n.set_language(prior_language, persist=False)
    settings_after = _sha256(settings_path) if settings_path.is_file() else None
    if settings_before != settings_after:
        raise AssertionError("Batch verification changed the installed application's preferences.")
    report = {"version": __version__, "frozen": getattr(sys, "frozen", False), "launcher": sys.executable,
              "checks": checks, "screenshots": [item.name for item in screenshots],
              "preferences_unchanged": True, "passed": True}
    (output / "batch-ui-verification.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8")
    return report
