"""Native campaign launcher backed by the same CLI in source and packaged installations."""
import codecs
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile

from PySide6 import QtCore, QtWidgets as W
from .i18n import language, register_translations, signals, tr, translate_widget_tree
from .project_paths import batch_directory, scenario_directory
from .temporal import DEFAULT_DATA_GROUP_WAIT

register_translations({
    "Experimental campaign…": "Campaña experimental…",
    "Experimental campaign": "Campaña experimental",
    "New batch": "Nuevo lote",
    "Resume saved batch": "Reanudar lote guardado",
    "Scenario JSON": "Escenario JSON",
    "Batch folder": "Carpeta del lote",
    "Workers": "Procesos",
    "Automatic": "Automático",
    "Use a new folder for a new batch. To resume, choose the original batch folder.":
        "Elige una carpeta nueva para crear un lote o la carpeta original para reanudarlo.",
    "Scenario seed or a list of seeds and ranges, e.g. 41:50 65":
        "Semilla del escenario o lista de semillas e intervalos, por ejemplo 41:50 65",
    "Seed selection": "Selección de semillas",
    "Input conditions": "Condiciones de entrada",
    "Add condition": "Añadir condición",
    "Radar noise ×": "Ruido radar ×",
    "Delivery delay + s": "Retardo de entrega + s",
    "Delivery jitter ×": "Variación del retardo ×",
    "Delivery delay ×": "Retardo de entrega ×",
    "Channel loss ×": "Pérdida de canal ×",
    "Cycle periods (s)": "Periodos de ciclo (s)",
    "Group wait (s)": "Espera de grupos (s)",
    "Capture rate ×": "Velocidad de captura ×",
    "Summary windows (s)": "Ventanas de resumen (s)",
    "Optional, e.g. 0:10 20:30": "Opcional, por ejemplo 0:10 20:30",
    "Retention profile": "Perfil de conservación",
    "Full SQLite": "SQLite completo",
    "Series and summaries": "Series y resúmenes",
    "Compact publication states": "Estados compactos por publicación",
    "Full exceptions": "Excepciones por condición",
    "Full seeds (all conditions)": "Semillas completas (todas las condiciones)",
    "Optional, e.g. 41 45:47": "Opcional, por ejemplo 41 45:47",
    "Optional SEED:CONDITION, e.g. 41:baseline 42:baseline":
        "SEMILLA:CONDICIÓN opcional, por ejemplo 41:baseline 42:baseline",
    "All profiles save the series. Full SQLite also keeps the reports and event history.":
        "Todos los perfiles guardan las series. El SQLite completo conserva además los informes y eventos.",
    "Selected exceptions retain the full recording. Other captures keep only the batch results.":
        "Las excepciones conservan la grabación. Del resto se guardan solo los resultados del lote.",
    "Selected exceptions retain the full recording. Other captures keep states, pairs and ages, without raw reports.":
        "Las excepciones conservan la grabación. Del resto se guardan estados, parejas y edades, sin informes originales.",
    "Check plan": "Comprobar plan",
    "Start batch": "Ejecutar lote",
    "Pause after active captures": "Pausar tras las capturas activas",
    "Waiting for active captures to finish.": "Esperando a que terminen las capturas activas.",
    "Batch paused. Resume it from its original folder.": "Lote en pausa. Reanúdalo desde su carpeta original.",
    "Wait for completion or pause the campaign before closing.":
        "Espera a que termine el lote o páusalo antes de cerrar.",
    "Select the scenario and the destination folder.": "Selecciona el escenario y la carpeta de destino.",
    "Select the batch folder.": "Selecciona la carpeta del lote.",
    "Batch completed.": "Lote completado.",
    "The batch did not complete. Check the log.": "El lote no se ha completado. Revisa el registro.",
    "Checking the plan. No captures will be made.": "Comprobando el plan. No se generarán capturas.",
    "The campaign launcher is missing.": "No se encuentra el ejecutor de campañas.",
    "Review the plan": "Revisar el plan",
    "All captures include series and summaries.": "Todas las capturas incluyen series y resúmenes.",
    "Compact files · {n}   |   Series only · {m}": "Archivos compactos · {n}   |   Solo series · {m}",
    "Full recordings for all conditions · {seeds}": "Grabaciones completas para todas las condiciones · {seeds}",
    "Full recordings by condition · {items}": "Grabaciones completas por condición · {items}",
    "All seeds": "Todas las semillas",
    "Scenario · {name}   |   Seeds · {seeds}": "Escenario · {name}   |   Semillas · {seeds}",
    "The plan could not be read.": "No se ha podido leer el plan.",
    "Select a new folder for the batch.": "Elige una carpeta nueva para el lote.",
    "Plan · {n} captures · {m} variants per capture · {p} full recordings":
        "Plan · {n} capturas · {m} variantes por captura · {p} grabaciones completas",
    "Condition IDs · {names}": "Identificadores de condición · {names}",
    "Variant IDs · {names}": "Identificadores de variante · {names}",
    "Duration · {seconds} s   |   Capture × {rate}   |   Workers · {workers}":
        "Duración · {seconds} s   |   Captura × {rate}   |   Procesos · {workers}",
    "Use spaces to separate values. Write decimals with a dot.": "Separa los valores con espacios. Puedes usar coma o punto decimal.",
    "No pending batch was found.": "No se ha encontrado un lote pendiente.",
    "Run the batch in {folder}?": "¿Ejecutar el lote en {folder}?",
    "Resume the saved plan in {folder}?": "¿Reanudar el plan guardado en {folder}?",
})


def _button(text, callback):
    button = W.QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(lambda: callback())
    return button


def _row(*items):
    layout = W.QHBoxLayout()
    for item in items:
        layout.addWidget(item, 1 if isinstance(item, W.QLineEdit) else 0)
    return layout


def _ranges(numbers):
    """Condense consecutive seed numbers for the review, keeping the complete selection."""
    groups = []
    for seed in sorted(numbers):
        if groups and groups[-1][1] == seed - 1:
            groups[-1][1] = seed
        else:
            groups.append([seed, seed])
    return " ".join(str(a) if a == b else f"{a}–{b}" for a,b in groups)


def plan_summary(data):
    ids = [c["id"] for c in data["conditions"]]
    profile = data["retention"]
    seeds = data["requested_seeds"]
    n = len(ids) * len(seeds)
    full = n if profile == "full" else len(data["keep_sqlite"])
    def number(x):
        value = f"{x:g}"
        return value.replace(".", ",") if language().startswith("es") else value
    variants = [v if isinstance(v, str) else v["id"] for v in data["variants"]]
    lines = [
        tr("Plan · {n} captures · {m} variants per capture · {p} full recordings",
           n=n, m=len(data["variants"]), p=full),
        tr("Compact files · {n}   |   Series only · {m}",
           n=n-full if profile == "compact" else 0, m=n-full if profile == "series" else 0),
        tr("Scenario · {name}   |   Seeds · {seeds}", name=data["scenario_name"], seeds=_ranges(seeds)),
        tr("Condition IDs · {names}", names=", ".join(ids)),
        tr("Variant IDs · {names}", names=", ".join(variants)),
        tr("Duration · {seconds} s   |   Capture × {rate}   |   Workers · {workers}",
           seconds=number(data["duration_s"]), rate=number(data["capture_rate"]),
           workers=data["workers"] or tr("Automatic")),
        tr("All captures include series and summaries."),
    ]
    by_seed = {}
    for seed,condition in data["keep_sqlite"]:
        by_seed.setdefault(seed, set()).add(condition)
    complete = _ranges(s for s,conditions in by_seed.items() if len(conditions)==len(ids))
    partial = [f"{seed}:{name}" for seed,conditions in sorted(by_seed.items())
               if len(conditions)<len(ids) for name in sorted(conditions)]
    if profile == "full" or complete:
        lines.append(tr("Full recordings for all conditions · {seeds}", seeds=complete or tr("All seeds")))
    if partial:
        lines.append(tr("Full recordings by condition · {items}", items=", ".join(partial)))
    return "\n".join(lines)


class CampaignDialog(W.QDialog):
    """No shell interpolation, no console window and no campaign work on the Qt thread."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Experimental campaign")
        self.setWindowFlag(QtCore.Qt.WindowType.WindowMaximizeButtonHint)
        size = self.screen().availableSize()
        self.resize(min(900,round(size.width()*.94)), min(800,round(size.height()*.93)))
        self.frozen = bool(getattr(sys, "frozen", False))
        self.root = Path(sys.executable).resolve().parent if self.frozen else Path(__file__).resolve().parents[1]
        self.runner = self.root / "evaluation" / "evaluate.py"
        self.process = QtCore.QProcess(self)
        self.process.setWorkingDirectory(str(self.root))
        self.process.readyReadStandardError.connect(self._progress)
        self.process.readyReadStandardOutput.connect(self._output)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._error)
        self._stop = None
        self._preview = False
        self._confirm = False
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._progress)

        root = W.QVBoxLayout(self)
        self.area = W.QScrollArea()
        self.area.setWidgetResizable(True)
        body = W.QWidget()
        self.area.setWidget(body)
        layout = W.QVBoxLayout(body)
        root.addWidget(self.area, 3)
        common = W.QFormLayout()
        common.setRowWrapPolicy(W.QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(common)
        self.mode = W.QComboBox()
        self.mode.addItems(["New batch", "Resume saved batch"])
        self.workers = W.QLineEdit()
        self.workers.setPlaceholderText("Automatic")
        common.addRow(self.mode, _row(W.QLabel("Workers"), self.workers))
        self.destination = W.QLineEdit(str(batch_directory() / self._name()))
        common.addRow("Batch folder", _row(self.destination, _button("…", self._browse_folder)))
        note = W.QLabel("Use a new folder for a new batch. To resume, choose the original batch folder.")
        note.setWordWrap(True)
        common.addRow(note)
        self.settings = W.QWidget()
        layout.addWidget(self.settings)
        form = W.QFormLayout(self.settings)
        form.setRowWrapPolicy(W.QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setContentsMargins(0, 5, 0, 0)
        self.scenario = W.QLineEdit()
        form.addRow("Scenario JSON", _row(self.scenario, _button("…", self._browse_scenario)))
        self.seeds = W.QLineEdit()
        self.seeds.setPlaceholderText("Scenario seed or a list of seeds and ranges, e.g. 41:50 65")
        form.addRow("Seed selection", self.seeds)
        self.conditions = W.QLineEdit("baseline")
        form.addRow("Input conditions", self.conditions)
        self.control = W.QComboBox()
        for caption, code in (("Radar noise ×", "radar-noise-scale"), ("Delivery delay + s", "delivery-delay-offset"),
                              ("Channel loss ×", "channel-loss-scale"), ("Delivery jitter ×", "delivery-jitter-scale"),
                              ("Delivery delay ×", "delivery-delay-scale")):
            self.control.addItem(caption, code)
        self.factor = W.QLineEdit("2")
        form.addRow("", _row(self.control, self.factor, _button("Add condition", self._condition)))
        self.cycles = W.QLineEdit("1 2 5 10")
        self.wait = W.QLineEdit(f"{DEFAULT_DATA_GROUP_WAIT:g}")
        self.rate = W.QLineEdit("10")
        form.addRow("Cycle periods (s)", self.cycles)
        form.addRow("Group wait (s)", _row(self.wait, W.QLabel("Capture rate ×"), self.rate))
        self.windows = W.QLineEdit()
        self.windows.setPlaceholderText("Optional, e.g. 0:10 20:30")
        form.addRow("Summary windows (s)", self.windows)
        self.profile = W.QComboBox()
        for text, value in (("Full SQLite", "full"), ("Compact publication states", "compact"),
                            ("Series and summaries", "series")):
            self.profile.addItem(text, value)
        self.profile.setCurrentIndex(self.profile.findData("compact"))
        form.addRow("Retention profile", self.profile)
        self.keep_seeds = W.QLineEdit()
        self.keep_seeds.setPlaceholderText("Optional, e.g. 41 45:47")
        form.addRow("Full seeds (all conditions)", self.keep_seeds)
        self.keep = W.QLineEdit()
        self.keep.setPlaceholderText("Optional SEED:CONDITION, e.g. 41:baseline 42:baseline")
        form.addRow("Full exceptions", self.keep)
        self.hint = W.QLabel()
        self.hint.setProperty("dynamic_text", True)
        self.hint.setWordWrap(True)
        form.addRow(self.hint)
        form.addRow(W.QLabel("Use spaces to separate values. Write decimals with a dot."))
        layout.addStretch()

        self.log = W.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setMinimumHeight(72)
        root.addWidget(self.log, 1)
        self.check = _button("Check plan", lambda: self.start(True))
        self.run = _button("Start batch", lambda: self.start(False))
        self.pause = _button("Pause after active captures", self._pause)
        self.pause.setEnabled(False)
        buttons = _row(self.check, self.run, self.pause)
        buttons.addStretch()
        buttons.addWidget(_button("Close", self.reject))
        root.addLayout(buttons)
        self.mode.currentIndexChanged.connect(self._mode)
        self.profile.currentIndexChanged.connect(self._describe)
        signals.language_changed.connect(self._retranslate)
        self._retranslate()

    def _retranslate(self):
        translate_widget_tree(self)
        for field in (self.wait, self.rate, self.factor, self.windows, self.cycles):
            text = field.text().replace(",", ".")
            field.setText(text.replace(".", ",") if language().startswith("es") else text)
        self._describe()

    @staticmethod
    def _name():
        return datetime.now().strftime("campaign-%Y%m%d-%H%M%S")

    @property
    def running(self):
        return self.process.state() != QtCore.QProcess.ProcessState.NotRunning

    def _mode(self):
        resume = bool(self.mode.currentIndex())
        self.settings.setVisible(not resume)
        self.destination.setText("" if resume else str(batch_directory() / self._name()))

    def _describe(self):
        self.keep.setEnabled(self.profile.currentData() != "full")
        self.keep_seeds.setEnabled(self.profile.currentData() != "full")
        self.hint.setText(tr({
            "full": "All profiles save the series. Full SQLite also keeps the reports and event history.",
            "series": "Selected exceptions retain the full recording. Other captures keep only the batch results.",
            "compact": "Selected exceptions retain the full recording. Other captures keep states, pairs and ages, without raw reports.",
        }[self.profile.currentData()]))

    def _browse_folder(self):
        path = W.QFileDialog.getExistingDirectory(self, tr("Batch folder"), str(batch_directory()))
        if path:
            self.destination.setText(path if self.mode.currentIndex() else str(Path(path) / self._name()))

    def _browse_scenario(self):
        path, _ = W.QFileDialog.getOpenFileName(self, tr("Scenario JSON"), str(scenario_directory()), "JSON (*.json)")
        if path:
            self.scenario.setText(path)

    def _condition(self):
        entry = self.control.currentData() + "=" + self._number(self.factor.text().strip())
        self.conditions.setText((self.conditions.text() + " " + entry).strip())

    @staticmethod
    def _number(value):
        return value.replace(",", ".") if language().startswith("es") else value

    def arguments(self, preview):
        args = ["--language", language()[:2]]
        if self.workers.text().strip():
            args.extend(["--workers", self.workers.text().strip()])
        destination = self.destination.text().strip()
        if not destination:
            raise ValueError(tr("Select the batch folder."))
        if self.mode.currentIndex():
            if not (self.root / destination / ".campaign-work" / "plan.json").is_file():
                raise ValueError(tr("No pending batch was found."))
            return [*args, "--resume-batch", destination] + (["--describe-condition"] if preview else [])
        if not self.scenario.text().strip():
            raise ValueError(tr("Select the scenario and the destination folder."))
        if (self.root / destination).exists():
            raise ValueError(tr("Select a new folder for the batch."))
        args.extend([self.scenario.text().strip(), "--output", destination,
                     "--retention", self.profile.currentData(), "--capture-rate", self._number(self.rate.text().strip()),
                     "--group-wait", self._number(self.wait.text().strip()), "--cycles",
                     *self._number(self.cycles.text()).split()])
        if self.seeds.text().strip():
            args.extend(["--seeds", *self.seeds.text().split()])
        for option, field in (("--condition", self.conditions), ("--keep-sqlite", self.keep),
                              ("--keep-sqlite-seed", self.keep_seeds),
                              ("--window", self.windows)):
            if field.isEnabled():
                for value in self._number(field.text()).split():
                    args.extend([option, value])
        if preview:
            args.append("--describe-condition")
        return args

    def start(self, preview):
        if self._stop is not None:
            return
        self.log.clear()
        if not self.frozen and not self.runner.is_file():
            self.log.appendPlainText(tr("The campaign launcher is missing."))
            return
        try:
            self._args = self.arguments(False)
            self._stop = tempfile.TemporaryDirectory(prefix="coastal-pause-")
        except (ValueError, OSError) as exc:
            self.log.appendPlainText(str(exc))
            return
        self._confirm = not preview
        self.log.appendPlainText(tr("Checking the plan. No captures will be made."))
        self._launch(True)

    def _launch(self, preview):
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        folder = Path(self._stop.name)
        env.insert("COASTAL_FUSION_PAUSE_FILE", str(folder / "pause"))
        self._preview = preview
        self._plan_path = folder / "preview.json"
        self._progress_path = folder / ("preview.log" if preview else "batch.log")
        self._position = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        args = ["campaign"] if self.frozen else ["-B", str(self.runner)]
        args.extend(self._args)
        if preview:
            args.extend(["--describe-condition", "--plan-file", str(self._plan_path)])
        if self.frozen:
            # A windowed Windows bundle has no guaranteed stderr pipe.
            env.insert("COASTAL_FUSION_CAMPAIGN_LOG", str(self._progress_path))
            self._timer.start()
        self.process.setProcessEnvironment(env)
        self.area.setEnabled(False)
        self.check.setEnabled(False)
        self.run.setEnabled(False)
        self.pause.setEnabled(not preview)
        self.process.start(sys.executable, args)

    def _pause(self):
        try:
            (Path(self._stop.name) / "pause").touch()
        except OSError as exc:
            self.log.appendPlainText(str(exc))
            return
        self.pause.setEnabled(False)
        self.log.appendPlainText(tr("Waiting for active captures to finish."))

    def _progress(self):
        data = bytes(self.process.readAllStandardError())
        if self.frozen:
            try:
                with self._progress_path.open("rb") as stream:
                    stream.seek(self._position)
                    data += stream.read()
                    self._position = stream.tell()
            except FileNotFoundError:
                pass
            except OSError as error:
                self._timer.stop()
                self.log.appendPlainText(str(error))
        text = self._decoder.decode(data)
        if text:
            self.log.appendPlainText(text.rstrip())

    def _output(self):
        # The plan is read from the job's private file only after a normal exit.
        self.process.readAllStandardOutput()

    def _error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            self.log.appendPlainText(self.process.errorString())
            self._finished(1)

    def _review(self, summary):
        question = "Resume the saved plan in {folder}?" if self.mode.currentIndex() else "Run the batch in {folder}?"
        review = W.QDialog(self)
        review.setWindowTitle(tr("Review the plan"))
        review.resize(self.width(), min(self.height(), 390))
        layout = W.QVBoxLayout(review)
        text = W.QPlainTextEdit(summary + "\n\n" + tr(question, folder=self.destination.text()))
        text.setReadOnly(True)
        layout.addWidget(text)
        buttons = W.QDialogButtonBox()
        buttons.addButton(tr("Start batch"), W.QDialogButtonBox.AcceptRole)
        cancel = buttons.addButton(tr("Cancel"), W.QDialogButtonBox.RejectRole)
        cancel.setDefault(True)
        buttons.accepted.connect(review.accept)
        buttons.rejected.connect(review.reject)
        layout.addWidget(buttons)
        approved = review.exec() == W.QDialog.Accepted
        review.deleteLater()
        return approved

    def _finished(self, code, status=None):
        self._timer.stop()
        self._output()
        self._progress()
        self.pause.setEnabled(False)
        if code == 130:
            self.log.appendPlainText(tr("Batch paused. Resume it from its original folder."))
        elif code or status == QtCore.QProcess.ExitStatus.CrashExit:
            self.log.appendPlainText(tr("The batch did not complete. Check the log."))
        elif self._preview:
            try:
                summary = plan_summary(json.loads(self._plan_path.read_text(encoding="utf-8")))
                self.log.setPlainText(summary)
                if self._confirm and self._review(summary):
                    self._launch(False)
                    return
            except (OSError, ValueError, KeyError, TypeError):
                self.log.appendPlainText(tr("The plan could not be read."))
        else:
            self.log.appendPlainText(tr("Batch completed."))
        self._stop.cleanup()
        self._stop = None
        self.area.setEnabled(True)
        self.check.setEnabled(True)
        self.run.setEnabled(True)

    def can_close(self):
        if self._stop is None:
            return True
        self.showNormal()
        self.raise_()
        self.log.appendPlainText(tr("Wait for completion or pause the campaign before closing."))
        return False

    def reject(self):
        if self.can_close():
            super().reject()
