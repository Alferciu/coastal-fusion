"""Batch reporting in Analysis shares the exporter and leaves playback alone."""

from threading import Event, get_ident

from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion import __version__, batch_plot_browser, batch_statistics, i18n
from coastal_fusion import analysis_panel, batch_results_dialog
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot
from coastal_fusion.recording import RecordingStore
from tests.batch_statistics_factory import write_example_batch


def _recording(path):
    store = RecordingStore(path, ScenarioConfig().to_dict(), "test")
    try:
        for stamp in range(2):
            point = MetricPoint(stamp, None, None, None, None, None, 0, 0)
            store.write_snapshot(Snapshot(stamp, (), (), point, last_processed_at=None))
    finally:
        store.close()


def _cell(table, row, column):
    return table.model().index(row, column).data()


def test_analysis_batch_action_filters_and_exports_with_shared_backend(qtbot, tmp_path, monkeypatch):
    lots = tmp_path / "Lotes"
    monkeypatch.setattr(analysis_panel, "batch_directory", lambda: lots)
    batch = tmp_path / "external" / "batch"
    batch.mkdir(parents=True)
    series = batch / "series.csv"
    summary = batch / "campaign-summary.json"
    series.touch()
    summary.touch()
    def select_folder(parent, title, initial):
        assert title == "Abrir resultados de lote…"
        assert initial == str(lots)
        return str(batch)

    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", select_folder)
    conditions = tuple({"scenario": "Cartagena", "condition": case, "parameters": {}}
                       for case in ("baseline", "radar-noise"))
    row = {"scenario": "Cartagena", "variant": "cycles-2", "metric": "gospa", "unit": "m",
           "ci95_low": None, "ci95_high": None}
    means = tuple({**row, "condition": case["condition"], "n_seeds": 2 if deviation is not None else 1,
                   "mean": mean, "sample_std": deviation}
                  for case, mean, deviation in zip(conditions, (2.5, 5.0), (1.5, None)))
    pairs = tuple({**row, "condition": case["condition"], "n_pairs": 2 if baseline == "available-0.52" else 1,
                   "mean_difference": delta, "baseline": baseline,
                   "sample_std": .25 if baseline == "available-0.52" else None}
                  for case, delta in zip(conditions, (-1.0, 2.0))
                  for baseline in ("available-0.52", "immediate"))
    seeds = tuple({**row, "condition": case["condition"], "seed": seed, "samples": 5,
                   "value": value, "metric": metric}
                  for case in conditions
                  for seed, value, metric in ((6201, 11., "gospa"), (6200, 9.5, "gospa"),
                                               (6200, 15., "aoi_position_s")))
    seed_pairs = tuple({**row, "seed": seed, "difference": delta, "samples": 4,
                        "baseline": "immediate", "condition": "baseline"}
                       for seed, delta in ((6201, -3.0), (6200, 1.5)))
    analysis = batch_statistics.BatchAnalysis(
        seeds, means, seed_pairs, pairs, conditions, {"p": 2, "c_m": 100, "alpha": 2}, __version__,
    )
    threads = []

    def analyze(csv_path, json_path, *, control):
        assert (csv_path, json_path) == (series, summary)
        threads.append(get_ident())
        return analysis

    def export(payload, destination, *, control, language):
        assert language == "en"
        assert payload is analysis
        threads.append(get_ident())
        destination.mkdir()
        names = ("by-variant.csv", "paired-summary.csv", "Boxplot.pdf", "Boxplot.png")
        for name in names:
            (destination / name).touch()
        for name in ("by-variant.csv", "paired-summary.csv"):
            (destination / name).write_text("metric,sample_std\n", encoding="utf-8")
        return tuple(destination / name for name in names)

    monkeypatch.setattr(batch_statistics, "analyze_batch", analyze)
    monkeypatch.setattr(batch_statistics, "export_batch", export)
    figure_loads = []
    image = QtGui.QImage(480, 320, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    data = QtCore.QBuffer()
    data.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(data, "PNG")
    png = bytes(data.data())
    data.close()

    def load_figures(payload, *, control, language):
        assert language == "en"
        assert payload is analysis
        figure_loads.append(get_ident())
        return {"gospa-distribucion": png}

    monkeypatch.setattr(batch_plot_browser, "load_batch_figures", load_figures)
    recording = tmp_path / "recording.sqlite"
    _recording(recording)
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    pane.show()
    prior_language = i18n.language()
    try:
        i18n.set_language("es_ES", persist=False)
        pane.open_recording(recording)
        pane.set_frame(1)
        assert pane.open_batch_button.text() == "Abrir resultados de lote…"
        pane.open_batch_button.click()
        dialog = pane._batch_results
        qtbot.waitUntil(lambda: dialog.export_button.isEnabled() and dialog.means.model().rowCount() == 1)
        assert _cell(dialog.means, 0, 4) == "2,5"
        assert _cell(dialog.means, 0, 5) == "—"
        assert _cell(dialog.means, 0, 6) == "1,5"
        assert _cell(dialog.pairs, 0, 4) == "2"
        assert _cell(dialog.pairs, 0, 5) == "-1"
        assert _cell(dialog.pairs, 0, 7) == "0,25"
        assert _cell(dialog.pairs, 1, 7) == "—"
        assert dialog.means.model().headerData(6, QtCore.Qt.Orientation.Horizontal) == "Desviación típica"
        assert dialog.pairs.model().headerData(2, QtCore.Qt.Orientation.Horizontal) == "Variante de referencia"
        assert _cell(dialog.pairs, 0, 2) == "Por grupos disponibles · 0,52 s"
        assert _cell(dialog.pairs, 1, 2) == "Inmediato"
        assert "100 m" in dialog.method.text()
        assert dialog.tabs.count() == 4 and dialog.seed_filter.isHidden()
        dialog.tabs.setCurrentWidget(dialog.seeds)
        assert dialog.seed_filter.isVisible() and dialog.seeds.model().rowCount() == 3
        dialog.metric_filter.setCurrentIndex(dialog.metric_filter.findData("gospa"))
        assert dialog.seeds.model().rowCount() == 2
        dialog.seeds.sortByColumn(5, QtCore.Qt.SortOrder.AscendingOrder)
        assert [_cell(dialog.seeds, index, 5) for index in range(2)] == ["9,5", "11"]
        dialog.seed_filter.setCurrentIndex(dialog.seed_filter.findData(6200))
        assert dialog.seeds.model().rowCount() == 1 and _cell(dialog.seeds, 0, 0) == "6200"
        dialog.tabs.setCurrentWidget(dialog.seed_pairs)
        assert dialog.seed_pairs.model().rowCount() == 1 and _cell(dialog.seed_pairs, 0, 3) == "Inmediato"
        dialog.tabs.setCurrentWidget(dialog.pairs)
        assert dialog.seed_filter.isHidden() and dialog.pairs.model().rowCount() == 2
        dialog.condition.setCurrentIndex(1)
        assert _cell(dialog.means, 0, 4) == "5"
        assert _cell(dialog.means, 0, 6) == "—"
        assert _cell(dialog.pairs, 0, 5) == "2"
        i18n.set_language("en_GB", persist=False)
        assert pane.open_batch_button.text() == "Open batch results…"
        assert dialog.tabs.tabText(2) == "Paired summary"
        assert _cell(dialog.pairs, 1, 2) == "Immediate"
        assert dialog.pairs.model().headerData(7, QtCore.Qt.Orientation.Horizontal) == "Sample standard deviation"
        assert dialog.condition.currentText() == "Cartagena · radar-noise"
        destination = batch / "tablas-y-figuras"
        opened = []

        def open_folder(url):
            opened.append(url.toLocalFile())
            return True

        monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", open_folder)
        dialog.figures_button.click()
        qtbot.waitUntil(lambda: dialog.figure_browser is not None and dialog.figure_browser.isVisible())
        assert figure_loads[0] != get_ident()
        assert not destination.exists() and not opened
        figure_browser = dialog.figure_browser
        dialog.tables_button.click()
        assert not figure_browser.isVisible()
        dialog.figures_button.click()
        assert dialog.figure_browser is figure_browser and figure_browser.isVisible()
        assert len(figure_loads) == 1
        dialog.open_folder_button.click()
        assert opened == [batch.as_posix()]
        assert dialog.export_button.text() == "Export results…"
        def select_default_export(parent, title, initial):
            assert initial == str(destination)
            return initial, ""
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", select_default_export)
        dialog.export_button.click()
        qtbot.waitUntil(lambda: not dialog.busy)
        assert len(threads) == 2 and get_ident() not in threads
        assert {file.suffix for file in destination.iterdir()} == {".csv", ".pdf", ".png"}
        assert dialog.status.text().startswith("Exported 4 files")

        edited = destination / "by-variant.csv"
        historical = "metric,mean\ngospa,1.2\n"
        edited.write_text(historical, encoding="utf-8")
        updated = batch / "tablas-y-figuras-actualizadas"
        choices = iter(("", str(updated)))

        def select_new_export(parent, title, initial):
            assert title == "Name for the new export folder"
            assert initial == str(updated)
            return next(choices), ""

        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", select_new_export)
        dialog.export_button.click()
        assert opened == [batch.as_posix()]
        assert edited.read_text(encoding="utf-8") == historical
        assert len(threads) == 2 and not dialog.busy
        assert not updated.exists()
        dialog.open_folder_button.click()
        assert opened == [batch.as_posix(), destination.as_posix()]
        dialog.export_button.click()
        qtbot.waitUntil(lambda: not dialog.busy)
        assert len(threads) == 3 and edited.read_text(encoding="utf-8") == historical
        assert (updated / "by-variant.csv").read_text(encoding="utf-8") == "metric,sample_std\n"
        dialog.open_folder_button.click()
        assert opened == [batch.as_posix(), destination.as_posix(), updated.as_posix()]
        assert pane.reader.path == recording and pane.index == 1
    finally:
        i18n.set_language(prior_language, persist=False)
        pane.close_batch_results()
        pane.close_recording()
        pane.dock_workspace.shutdown()


def test_cache_progress_is_translated_while_batch_is_still_loading(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR", str(tmp_path / "cache"))
    batch = tmp_path / "batch"
    write_example_batch(batch)
    release = Event()
    finish = batch_statistics.BatchIndex.finish

    def pause_before_write(*args, **kwargs):
        # Keep the real cache checkpoint pending until the UI has consumed it.
        assert release.wait(10)
        return finish(*args, **kwargs)

    monkeypatch.setattr(batch_statistics.BatchIndex, "finish", pause_before_write)
    dialog = batch_results_dialog.BatchResultsDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        dialog.load(batch)
        qtbot.waitUntil(lambda: dialog.status.text() == "Procesando la caché del lote…")
        assert dialog.busy and dialog.cancel_button.isEnabled()
        assert dialog.progress.minimum() == dialog.progress.maximum() == 0
        i18n.set_language("en_GB", persist=False)
        assert dialog.status.text() == "Processing batch cache…"
        release.set()
        qtbot.waitUntil(lambda: not dialog.busy)
        assert dialog._batch_folder == batch and dialog._analysis is not None
    finally:
        release.set()
        dialog.shutdown()


def test_bad_reload_and_cancel_after_read_keep_committed_batch(qtbot, tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    write_example_batch(first)
    series, _ = write_example_batch(second)
    dialog = batch_results_dialog.BatchResultsDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    release = Event()
    try:
        dialog.load(first)
        qtbot.waitUntil(lambda: not dialog.busy)
        previous = dialog._analysis
        assert previous is not None
        dialog.tabs.setCurrentWidget(dialog.seeds)
        dialog.condition.setCurrentIndex(1)
        dialog.metric_filter.setCurrentIndex(dialog.metric_filter.findData("gospa"))
        dialog.seed_filter.setCurrentIndex(dialog.seed_filter.findData(6019))
        dialog._last_export_directory = first / "previous-export"
        preview = batch_plot_browser.BatchFigureBrowser({}, dialog)
        dialog.figure_browser = preview

        def verify_previous():
            assert dialog._analysis is previous and dialog._batch_folder == first
            assert dialog.source.text() == str(first)
            assert dialog.condition.currentIndex() == 1
            assert dialog.metric_filter.currentData() == "gospa"
            assert dialog.seed_filter.currentData() == 6019
            assert dialog._last_export_directory == first / "previous-export"
            assert dialog.figure_browser is preview
            assert dialog.export_button.isEnabled() and dialog.cancel_button.isHidden()

        series.write_bytes(series.read_bytes() + b"\n")
        dialog.load(second)
        qtbot.waitUntil(lambda: not dialog.busy)
        assert "huella" in dialog.status.text()
        verify_previous()

        def late_read(*args, control):
            control.checkpoint(3_000_000_000, 6_000_000_000, "read")
            assert release.wait(5)
            # Cancellation between the final worker check and UI delivery.
            return previous

        monkeypatch.setattr(batch_statistics, "analyze_batch", late_read)
        dialog.load(second)
        qtbot.waitUntil(lambda: dialog.progress.value() == 500)
        assert "publicaciones" in dialog.status.text()
        assert dialog.cancel_button.isVisible() and not dialog.export_button.isEnabled()
        dialog.cancel_button.click()
        release.set()
        qtbot.waitUntil(lambda: not dialog.busy)
        assert dialog.status.text() == "Operación cancelada."
        verify_previous()
    finally:
        release.set()
        dialog.shutdown()


def test_superseded_load_and_close_interrupt_workers(qtbot, tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    write_example_batch(first)
    write_example_batch(second)
    analyze = batch_statistics.analyze_batch
    active = Event()
    releases = []

    def analyze_until_cancelled(csv_path, json_path, *, control):
        if csv_path.parent == second:
            return analyze(csv_path, json_path, control=control)
        active.set()
        for _ in range(500):
            if control.cancelled:
                releases.append(csv_path)
                control.checkpoint()
            QtCore.QThread.msleep(10)
        raise AssertionError("Cancellation was never delivered.")

    monkeypatch.setattr(batch_statistics, "analyze_batch", analyze_until_cancelled)
    dialog = batch_results_dialog.BatchResultsDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    try:
        dialog.load(first)
        qtbot.waitUntil(active.is_set)
        dialog.load(second)
        qtbot.waitUntil(lambda: not dialog.busy)
        assert len(releases) == 1 and dialog._batch_folder == second
        active.clear()
        dialog.load(first)
        qtbot.waitUntil(active.is_set)
        dialog.close()
        qtbot.waitUntil(lambda: not dialog.busy)
        assert len(releases) == 2 and dialog._batch_folder == second
    finally:
        dialog.shutdown()
