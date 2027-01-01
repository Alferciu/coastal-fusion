"""Batch statistics and exports using the same backend as the command line."""

from collections import deque
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from . import batch_statistics
from .analysis_contracts import WorkControl
from .batch_results_table import batch_table, metric_label
from .desktop_views import _button
from .i18n import language, register_translations, signals, tr, translate_widget_tree
from .project_paths import BATCH_EXPORT_DIRECTORY, require_within


register_translations({
    "Scientific analysis…": "Análisis científico…",
    "Open configurable charts and statistics in a separate window. The saved batch summary stays here.":
        "Abre gráficas y estadísticas configurables en otra ventana. El resumen del lote guardado sigue aquí.",
    "Open batch results…": "Abrir resultados de lote…",
    "Batch results": "Resultados de lote",
    "Select a batch folder.": "Selecciona la carpeta del lote.",
    "The batch folder must contain campaign-summary.json and series.csv.":
        "La carpeta del lote debe contener campaign-summary.json y series.csv.",
    "Scenario and condition": "Escenario y condición",
    "Means by variant": "Medias por variante",
    "By seed": "Por semilla",
    "Paired summary": "Resumen pareado",
    "Paired by seed": "Pareados por semilla",
    "Metric": "Métrica",
    "Seed": "Semilla",
    "All metrics": "Todas las métricas",
    "All seeds": "Todas las semillas",
    "Valid instants": "Instantes válidos",
    "Shared instants": "Instantes comunes",
    "Difference": "Diferencia",
    "Count": "Recuento",
    "Proportion": "Proporción",
    "Baseline condition": "Base",
    "Radar noise ×2": "Ruido radar ×2",
    "Delivery delay +2 s": "Retardo de entrega +2 s",
    "Delay variation ×2": "Variación del retardo ×2",
    "Channel loss ×4": "Pérdidas de canal ×4",
    "Total GOSPA": "GOSPA total",
    "Unit": "Unidad",
    "Valid seeds": "Semillas válidas",
    "Valid pairs": "Pares válidos",
    "Reference variant": "Variante de referencia",
    "Mean": "Media",
    "Mean difference": "Diferencia media",
    "Sample standard deviation": "Desviación típica",
    "Dispersion across valid seeds or paired differences, in the same units as the metric.":
        "Dispersión entre semillas o diferencias pareadas válidas, en las mismas unidades que la métrica.",
    "95% CI": "IC del 95 %",
    "GOSPA p={order:g}, c={cutoff:g} m, α={alpha:g}. 95% confidence intervals use seeds. "
    "Paired differences subtract the reference variant from the listed variant.":
        "GOSPA p={order:g}, c={cutoff:g} m, α={alpha:g}. IC del 95 % por semilla. "
        "Cada diferencia pareada resta la variante de referencia a la variante evaluada.",
    "Open a batch folder to consult its recorded statistics.":
        "Abre la carpeta de un lote para consultar sus estadísticas.",
    "Loading batch results…": "Cargando los resultados del lote…",
    "Reading batch metadata…": "Leyendo los metadatos del lote…",
    "Checking file integrity…": "Comprobando la integridad del archivo…",
    "Processing batch cache…": "Procesando la caché del lote…",
    "Reading recorded publications…": "Leyendo las publicaciones registradas…",
    "Summarising results across seeds…": "Resumiendo resultados entre semillas…",
    "Summarising paired differences…": "Resumiendo las diferencias pareadas…",
    "Writing statistical table…": "Escribiendo la tabla estadística…",
    "Rendering scenario figures…": "Generando las figuras del escenario…",
    "Saving export…": "Guardando la exportación…",
    "Cancelling operation…": "Cancelando la operación…",
    "Operation cancelled.": "Operación cancelada.",
    "The series CSV differs from the recorded hash.": "El CSV de series no coincide con la huella registrada.",
    "The batch changed during analysis. Reload the files.":
        "El lote cambió durante el análisis. Vuelve a abrir los archivos.",
    "Could not read the batch. {error}": "No se pudo leer el lote. {error}",
    "View tables": "Ver tablas",
    "View figures": "Ver gráficas",
    "Open results folder": "Abrir carpeta de resultados",
    "Export the tables as CSV and the figures as PDF and PNG in the batch folder.":
        "Exporta las tablas en CSV y las figuras en PDF y PNG en la carpeta del lote.",
    "Open the saved export, or the batch folder if it has no export.":
        "Abre la exportación guardada o la carpeta del lote si aún no se ha exportado.",
    "Loading batch figures…": "Cargando las gráficas del lote…",
    "Could not load batch figures. {error}": "No se pudieron cargar las gráficas del lote. {error}",
    "Name for the new export folder": "Nombre de la nueva carpeta de exportación",
    "Exporting CSV tables and figures in PDF and PNG…": "Exportando tablas en CSV y figuras en PDF y PNG…",
    "Could not export the batch. {error}": "No se pudo exportar el lote. {error}",
    "Exported {count} files to {directory}": "Se exportaron {count} archivos a {directory}",
    "Could not open the folder {directory}": "No se pudo abrir la carpeta {directory}",
    "Position available": "Disponibilidad de posición",
    "Matched reference fraction": "Proporción de referencias asociadas",
    "Matched reference samples": "Muestras de referencia asociadas",
    "Reference samples": "Muestras de referencia",
    "Unmatched confirmed samples": "Muestras confirmadas sin referencia asociada",
    "Matched segments": "Tramos asociados",
    "Track identifier changes": "Cambios de identificador",
    "Consecutive identifier changes": "Cambios consecutivos de identificador",
    "Returns with the same identifier": "Recuperaciones con el mismo identificador",
})

_STAGES = {
    "metadata": "Reading batch metadata…",
    "hash": "Checking file integrity…",
    "cache": "Processing batch cache…",
    "read": "Reading recorded publications…",
    "statistics": "Summarising results across seeds…",
    "paired": "Summarising paired differences…",
    "table": "Writing statistical table…",
    "figures": "Rendering scenario figures…",
    "publish": "Saving export…",
}


@dataclass(frozen=True)
class _Task:
    action: str
    future: Future
    control: WorkControl
    updates: deque
    folder: Path | None

    def cancel(self):
        self.control.cancel()
        self.future.cancel()

_CONDITION_LABELS = {
    "baseline": "Baseline condition",
    "radar-noise-x2": "Radar noise ×2",
    "delivery-delay-plus-2s": "Delivery delay +2 s",
    "delivery-jitter-x2": "Delay variation ×2",
    "channel-loss-x4": "Channel loss ×4",
}

_METRIC = ("metric", "Metric")
_VARIANT = ("variant", "Variant")
_REFERENCE = ("baseline", "Reference variant")
_SEED = ("seed", "Seed")
_UNIT = ("unit", "Unit")
_INTERVAL = ("interval", "95% CI")
_DISPERSION = ("sample_std", "Sample standard deviation")
_VIEWS = (
    ("means", "variant_rows", "Means by variant",
     (_METRIC, _VARIANT, _UNIT, ("n_seeds", "Valid seeds"), ("mean", "Mean"), _INTERVAL, _DISPERSION)),
    ("seeds", "seed_rows", "By seed",
     (_SEED, _METRIC, _VARIANT, _UNIT, ("samples", "Valid instants"), ("value", "Value"))),
    ("pairs", "paired_rows", "Paired summary",
     (_METRIC, _VARIANT, _REFERENCE, _UNIT, ("n_pairs", "Valid pairs"),
      ("mean_difference", "Mean difference"), _INTERVAL, _DISPERSION)),
    ("seed_pairs", "paired_seed_rows", "Paired by seed",
     (_SEED, _METRIC, _VARIANT, _REFERENCE, _UNIT, ("samples", "Shared instants"), ("difference", "Difference"))),
)


def _batch_files(path):
    source = Path(path).resolve()
    if source.is_dir():
        folder = source
    elif source.name in ("campaign-summary.json", "series.csv"):
        folder = source.parent
    else:
        raise ValueError(tr("Select a batch folder."))
    files = tuple(require_within(name, folder) for name in ("series.csv", "campaign-summary.json"))
    if not all(path.is_file() for path in files):
        raise ValueError("The batch folder must contain campaign-summary.json and series.csv.")
    return files


class BatchResultsDialog(QtWidgets.QDialog):
    """Keep recorded playback open while reporting a separate batch."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Batch results")
        bounds = self.screen().availableGeometry()
        self.resize(min(880, bounds.width() * 9 // 10), min(535, bounds.height() * 9 // 10))
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="batch-results")
        self._task = None
        self._analysis = None
        self._batch_folder = None
        self._last_export_directory = None
        self._case_rows = {}
        self._message = None
        self.figure_browser = None
        self._figure_language = language()[:2]
        self.study = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._finish_task)

        layout = QtWidgets.QVBoxLayout(self)
        self.source = QtWidgets.QLabel()
        self.source.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.source.setProperty("dynamic_text", True)
        self.source.setWordWrap(True)
        self.source.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.source)
        views = QtWidgets.QHBoxLayout()
        self.tables_button = _button("View tables", self.show_tables)
        self.figures_button = _button("View figures", self.show_figures)
        self.study_button = _button("Scientific analysis…", self.open_study)
        self.study_button.setToolTip("Open configurable charts and statistics in a separate window. The saved batch summary stays here.")
        views.addWidget(self.study_button)
        views.addWidget(self.tables_button)
        views.addWidget(self.figures_button)
        views.addStretch(1)
        layout.addLayout(views)
        filters = QtWidgets.QHBoxLayout()
        filters.addWidget(QtWidgets.QLabel("Scenario and condition"))
        self.condition = self._filter_combo()
        self.condition.currentIndexChanged.connect(self._set_case)
        filters.addWidget(self.condition, 1)
        layout.addLayout(filters)
        table_filters = QtWidgets.QHBoxLayout()
        table_filters.addWidget(QtWidgets.QLabel("Metric"))
        self.metric_filter = self._filter_combo()
        self.metric_filter.currentIndexChanged.connect(self._fill_tables)
        table_filters.addWidget(self.metric_filter, 1)
        self.seed_label = QtWidgets.QLabel("Seed")
        self.seed_filter = self._filter_combo()
        self.seed_filter.currentIndexChanged.connect(self._fill_tables)
        table_filters.addWidget(self.seed_label)
        table_filters.addWidget(self.seed_filter)
        layout.addLayout(table_filters)
        self.method = QtWidgets.QLabel()
        self.method.setProperty("dynamic_text", True)
        self.method.setWordWrap(True)
        layout.addWidget(self.method)
        self.tabs = QtWidgets.QTabWidget()
        self._models = {}
        for handle, rows, heading, columns in _VIEWS:
            table, model = batch_table(columns, self.tabs)
            self._models[rows] = model
            setattr(self, handle, table)
            self.tabs.addTab(table, heading)
        self.tabs.currentChanged.connect(self._update_seed_visibility)
        self._update_seed_visibility()
        layout.addWidget(self.tabs)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setProperty("dynamic_text", True)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        progress_row = QtWidgets.QHBoxLayout()
        self.progress = QtWidgets.QProgressBar()
        self.cancel_button = _button("Cancel", self.cancel_task)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.cancel_button)
        layout.addLayout(progress_row)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch()
        self.export_button = _button("Export results…", self._export_dialog)
        self.export_button.setToolTip("Export the tables as CSV and the figures as PDF and PNG in the batch folder.")
        buttons.addWidget(self.export_button)
        self.open_folder_button = _button("Open results folder", self.open_folder)
        self.open_folder_button.setToolTip("Open the saved export, or the batch folder if it has no export.")
        buttons.addWidget(self.open_folder_button)
        buttons.addWidget(_button("Close", self.close))
        layout.addLayout(buttons)
        self._set_actions()
        signals.language_changed.connect(self.retranslate)
        self.retranslate()

    def _filter_combo(self):
        combo = QtWidgets.QComboBox()
        combo.setProperty("literal_combo_items", True)
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        return combo

    @property
    def busy(self):
        return self._task is not None

    def load(self, path):
        series, summary = _batch_files(path)
        if self.busy:
            if self._task.action != "load":
                return
            self._task.cancel()
        # Retain the current tables, filters, previews and export path until
        # the replacement's metadata, integrity, rows and reductions succeed.
        self._start_task("load", batch_statistics.analyze_batch, series, summary, folder=series.parent)

    def open_study(self):
        if self._analysis is None or self.busy:
            return
        from .study_window import StudyWindow
        if self.study is None or self.study.is_closed:
            self.study = StudyWindow(self)
            self.study.open_batch(self._analysis.source)
        self.study.present()
        return self.study

    def _close_study(self):
        if self.study is not None and not self.study.is_closed:
            if not self.study.close():
                return False
        self.study = None
        return True

    def show_tables(self):
        if self.figure_browser is not None:
            self.figure_browser.hide()
        self.show()
        self.raise_()
        self.tabs.currentWidget().setFocus()

    def show_figures(self):
        if self._analysis is None or self.busy:
            return
        if self.figure_browser is not None:
            self.figure_browser.show()
            self.figure_browser.raise_()
            return
        from .batch_plot_browser import load_batch_figures
        self._start_task("figures", load_batch_figures, self._analysis)

    def _close_figures(self):
        if self.figure_browser is not None:
            self.figure_browser.close()
            self.figure_browser.deleteLater()
            self.figure_browser = None

    def open_folder(self):
        if self._batch_folder is None:
            return
        path = self._batch_folder
        try:
            exported = (require_within(BATCH_EXPORT_DIRECTORY, path) if self._last_export_directory is None
                        else self._last_export_directory)
            directory = exported if exported.is_dir() else path
            if QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(directory))):
                return
        except (OSError, ValueError):
            directory = path
        self._set_message("Could not open the folder {directory}", directory=directory)

    def export(self, directory):
        """Create the batch export if it does not already exist."""
        if self._analysis is None or self.busy:
            raise RuntimeError("Batch results are not ready to export.")
        destination = Path(directory).resolve()
        self._start_task("export", batch_statistics.export_batch, self._analysis, destination)

    def _export_dialog(self):
        try:
            directory = require_within(BATCH_EXPORT_DIRECTORY, self._batch_folder)
            if directory.exists():
                directory = directory.with_name("tablas-y-figuras-actualizadas")
            requested, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, tr("Name for the new export folder"), str(directory))
            if requested:
                self.export(requested)
        except (OSError, ValueError, RuntimeError) as error:
            self._set_message("Could not export the batch. {error}", error=tr(str(error)))

    def _start_task(self, action, function, *arguments, folder=None):
        # Coalesce worker updates. No Qt references cross into the worker,
        # and a superseded request cannot update the new task's progress.
        updates = deque(maxlen=1)
        control = WorkControl(lambda *progress: updates.append(progress))
        options = {"language": self._figure_language} if action in ("figures", "export") else {}
        future = self._executor.submit(function, *arguments, control=control, **options)
        self._task = _Task(action, future, control, updates, folder)
        self.progress.setRange(0, 0)
        self.progress.setToolTip(str(folder) if folder else "")
        self.cancel_button.setEnabled(True)
        self._set_actions()
        self._set_message({
            "load": "Loading batch results…",
            "export": "Exporting CSV tables and figures in PDF and PNG…",
            "figures": "Loading batch figures…",
        }[action])
        self._timer.start()

    def cancel_task(self):
        if self.busy:
            self._task.cancel()
            self.cancel_button.setEnabled(False)
            self._set_message("Cancelling operation…")

    def _finish_task(self):
        task = self._task
        if task is None:
            return
        if not task.future.done():
            if task.updates and not task.control.cancelled:
                done, total, stage = task.updates.pop()
                self._set_message(_STAGES[stage])
                if total:
                    # Bytes and rows can exceed Qt's 32-bit progress range.
                    self.progress.setRange(0, 1000)
                    self.progress.setValue(min(1000, done * 1000 // total))
                else:
                    self.progress.setRange(0, 0)
            return
        self._timer.stop()
        self._task = None
        action = task.action
        try:
            # A completed export has already crossed the atomic rename.
            if task.control.cancelled and action != "export":
                raise CancelledError()
            result = task.future.result()
        except CancelledError:
            self._set_message("Operation cancelled.")
        except Exception as error:
            message = {
                "load": "Could not read the batch. {error}",
                "export": "Could not export the batch. {error}",
                "figures": "Could not load batch figures. {error}",
            }[action]
            self._set_message(message, error=tr(str(error)))
        else:
            if action == "load":
                if not self._close_study():
                    self._set_message("Operation cancelled.")
                    self._set_actions()
                    return
                self._close_figures()
                self._batch_folder = task.folder
                self.source.setText(str(self._batch_folder))
                self._last_export_directory = None
                self._analysis = result
                self._set_analysis()
                self._set_message()
            elif action == "figures":
                from .batch_plot_browser import BatchFigureBrowser
                self.figure_browser = BatchFigureBrowser(result, self)
                if self.isVisible():
                    self.figure_browser.show()
                self._set_message()
            else:
                self._last_export_directory = result[0].parent
                self._set_message("Exported {count} files to {directory}", count=len(result),
                                  directory=self._last_export_directory)
        self._set_actions()

    def _set_actions(self):
        ready = self._analysis is not None
        self.progress.setVisible(self.busy)
        self.cancel_button.setVisible(self.busy)
        self.tables_button.setEnabled(ready)
        self.study_button.setEnabled(ready and not self.busy)
        self.figures_button.setEnabled(ready and not self.busy)
        self.export_button.setEnabled(ready and not self.busy)
        self.open_folder_button.setEnabled(self._batch_folder is not None)

    def _set_message(self, message="", **values):
        self._message = (message, values) if message else None
        self.status.setText(tr(message, **values))

    def _set_analysis(self):
        conditions = () if self._analysis is None else self._analysis.conditions
        entries = []
        for case in conditions:
            scenario, condition = case["scenario"], case["condition"]
            label = tr(_CONDITION_LABELS.get(condition, condition))
            entries.append((f"{scenario} · {label}", (scenario, condition)))
        self._set_options(self.condition, entries)
        self._set_case()
        self._set_method()

    def _set_options(self, combo, entries):
        previous = combo.currentData()
        selected = 0
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            for index, (title, key) in enumerate(entries):
                combo.addItem(title, key)
                combo.setItemData(index, title, QtCore.Qt.ItemDataRole.ToolTipRole)
                if key == previous:
                    selected = index
            combo.setCurrentIndex(selected)

    def _set_case(self, *_):
        case = self.condition.currentData()
        self._case_rows = {
            name: tuple(row for row in getattr(self._analysis, name, ())
                        if (row["scenario"], row["condition"]) == case)
            for name in self._models
        }
        metrics = {row["metric"] for rows in self._case_rows.values() for row in rows}
        seeds = {row["seed"] for row in self._case_rows["seed_rows"]}
        self._set_options(self.metric_filter, [(tr("All metrics"), None),
                                               *((metric_label(key), key) for key in
                                                 sorted(metrics, key=lambda key: metric_label(key).casefold()))])
        self._set_options(self.seed_filter, [(tr("All seeds"), None),
                                             *((str(seed), seed) for seed in sorted(seeds))])
        self._update_seed_visibility()
        self._fill_tables()

    def _update_seed_visibility(self, *_):
        is_seed_table = self.tabs.currentWidget() in (self.seeds, self.seed_pairs)
        self.seed_label.setVisible(is_seed_table)
        self.seed_filter.setVisible(is_seed_table)

    def _set_method(self):
        if self._analysis is None:
            self.method.clear()
            return
        settings = self._analysis.gospa
        self.method.setText(tr(
            "GOSPA p={order:g}, c={cutoff:g} m, α={alpha:g}. 95% confidence intervals use seeds. "
            "Paired differences subtract the reference variant from the listed variant.",
            order=settings["p"], cutoff=settings["c_m"], alpha=settings["alpha"],
        ))

    def _fill_tables(self, *_):
        metric, seed = self.metric_filter.currentData(), self.seed_filter.currentData()
        for name, model in self._models.items():
            model.set_rows(row for row in self._case_rows.get(name, ())
                           if (metric is None or row["metric"] == metric)
                           and (seed is None or row.get("seed", seed) == seed))

    def retranslate(self, *_):
        if self._figure_language != language()[:2]:
            # A bitmap contains labels in its original language. Drop stale
            # previews only. An export in progress keeps its requested language.
            self._figure_language = language()[:2]
            if self._task is not None and self._task.action == "figures":
                self._task.cancel()
            self._close_figures()
        translate_widget_tree(self)
        self._set_analysis()
        if self._message is not None:
            message, values = self._message
            self._set_message(message, **values)

    def shutdown(self):
        if not self._close_study():
            return False
        self._timer.stop()
        if self.busy:
            self._task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._task = None
        self._close_figures()
        self.close()
        return True

    def reject(self):
        # Both the window close button and Esc reach QDialog.reject.
        self.cancel_task()
        if self.figure_browser is not None:
            self.figure_browser.hide()
        super().reject()
