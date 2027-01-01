"""Explicit destination, quota and session controls; no automatic deletion."""
from pathlib import Path
from PySide6 import QtCore, QtGui, QtWidgets

from .i18n import register_translations, signals, tr, translate_widget_tree
from .recording_manager import delete_recordings, list_recordings
from .project_paths import individual_recordings_directory, require_within

register_translations({
    "Session":"Sesión", "Cycles":"Ciclos", "Yes":"Sí", "Close recording":"Cerrar grabación",
    "Recordings and storage…":"Grabaciones y almacenamiento…", "Destination":"Directorio de destino",
    "Choose destination…":"Elegir directorio…", "Session limit (MiB; 0 = unlimited)":"Límite por sesión (MiB; 0 = sin límite)",
    "Wall-time limit (minutes; 0 = unlimited)":"Límite de tiempo real (minutos; 0 = sin límite)",
    "Refresh":"Actualizar", "Open selected":"Abrir seleccionada", "Delete recording…":"Eliminar grabación…",
    "Progressive recording is required for reproducible Analysis. Limits stop reception explicitly; existing sessions are never deleted automatically.":
        "La grabación progresiva conserva el análisis reproducible. Los límites detienen explícitamente la recepción; las sesiones existentes nunca se borran automáticamente.",
    "Individual recordings are stored under Individuales. Open campaign recordings from Analysis.":
        "Las grabaciones individuales se guardan en Individuales. Abre las grabaciones de lotes desde Análisis.",
    "Stop reception before changing the destination or limits.":"Detén la recepción antes de cambiar el directorio o los límites.",
    "No session selected.":"No hay ninguna sesión seleccionada.", "Reference":"Referencia", "Size (MiB)":"Tamaño (MiB)",
    "Choose a session inside the configured recording directory.":"Elige una sesión del directorio de grabación configurado.",
    "Stop reception and close this recording in Analysis before removing it.":"Detén la recepción y cierra esta grabación en Análisis antes de eliminarla.",
    "Select one session to open.":"Selecciona una única sesión para abrirla.",
    "Clear selection":"Quitar selección", "Selected sessions: {count}":"Sesiones seleccionadas: {count}",
    "Permanently delete this recording and its auxiliary files?":"¿Eliminar permanentemente esta grabación y sus archivos auxiliares?",
    "Permanently delete {count} recordings and their auxiliary files?":"¿Eliminar permanentemente {count} grabaciones y sus archivos auxiliares?",
    "Wait for GOSPA evaluation to finish before removing this recording.":"Espera a que termine el cálculo de GOSPA antes de eliminar esta grabación.",
    "ended":"finalizada", "quota_reached":"límite alcanzado", "unknown":"desconocido",
})


class RecordingManagerDialog(QtWidgets.QDialog):
    open_requested = QtCore.Signal(str)
    def __init__(self, owner):
        super().__init__(owner)
        self.owner, self.rows = owner, []
        self._error = ""
        self.setWindowTitle("Recordings and storage…")
        self.resize(1000, 550)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.directory = QtWidgets.QLineEdit(str(owner.recording_directory))
        self.directory.setReadOnly(True)
        self.choose = QtWidgets.QPushButton("Choose destination…")
        self.choose.clicked.connect(self.choose_directory)
        self.limit = QtWidgets.QDoubleSpinBox()
        self.limit.setRange(0, 1048576)
        self.limit.setDecimals(0)
        self.limit.setValue(owner.recording_limit_mb)
        self.minutes = QtWidgets.QSpinBox()
        self.minutes.setRange(0, 525600)
        self.minutes.setValue(owner.recording_limit_minutes)
        form.addRow("Destination", self.directory)
        form.addRow(self.choose)
        form.addRow("Session limit (MiB; 0 = unlimited)", self.limit)
        form.addRow("Wall-time limit (minutes; 0 = unlimited)", self.minutes)
        layout.addLayout(form)
        note = QtWidgets.QLabel("Progressive recording is required for reproducible Analysis. Limits stop reception explicitly; existing sessions are never deleted automatically.")
        note.setWordWrap(True)
        layout.addWidget(note)
        destination_hint = QtWidgets.QLabel(
            "Individual recordings are stored under Individuales. Open campaign recordings from Analysis."
        )
        destination_hint.setWordWrap(True)
        layout.addWidget(destination_hint)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setProperty('header_keys', ["Session", "Status", "Size (MiB)", "Reports", "Cycles", "Reference"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.select_all_shortcut=QtGui.QShortcut(QtGui.QKeySequence('Ctrl+E'),self.table)
        self.select_all_shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
        self.select_all_shortcut.activated.connect(self.table.selectAll)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        buttons = QtWidgets.QHBoxLayout()
        for name, callback in (("Refresh",self.refresh),("Open selected",self.open_selected),("Clear selection",self.table.clearSelection),("Delete recording…",self.remove_selected)):
            button = QtWidgets.QPushButton(name)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.errors = QtWidgets.QLabel()
        self.errors.setProperty('dynamic_text', True)
        self.errors.setWordWrap(True)
        layout.addWidget(self.errors)
        self.selection_label=QtWidgets.QLabel()
        self.selection_label.setProperty('dynamic_text', True)
        layout.addWidget(self.selection_label)
        self.table.itemSelectionChanged.connect(self._show_selection_count)
        editable = getattr(owner.receiver,'session_id',None) is None
        for control in (self.choose,self.limit,self.minutes): control.setEnabled(editable)
        self.limit.valueChanged.connect(self.save_limits)
        self.minutes.valueChanged.connect(self.save_limits)
        self.refresh()
        signals.language_changed.connect(self.retranslate)
        self.retranslate()

    def _show_selection_count(self):
        self.selection_label.setText(tr('Selected sessions: {count}', count=len(self.selected_paths())))

    def _set_error(self, message):
        self._error = message
        self.errors.setText(tr(message))

    def retranslate(self, *_):
        translate_widget_tree(self)
        for row, record in enumerate(self.rows):
            self.table.item(row, 0).setToolTip(f"{record['path'].name}\n{tr('Executions')}: {record['execution_count']}")
            self.table.item(row, 1).setText(tr(record['state']))
            self.table.item(row, 5).setText(tr("Yes" if record["reference"] else "No"))
        self._show_selection_count()
        self._set_error(self._error)

    def refresh(self):
        selected=set(self.selected_paths())
        self.rows, errors = list_recordings(self.directory.text())
        self.table.clearSelection()
        self.table.setRowCount(len(self.rows))
        for row, record in enumerate(self.rows):
            for column, value in enumerate((record['session_name'], tr(record["state"]), f"{record['bytes']/1048576:.2f}",
                                             record["reports"], record["snapshots"], tr("Yes" if record["reference"] else "No"))):
                self.table.setItem(row,column,QtWidgets.QTableWidgetItem(str(value)))
            self.table.item(row,0).setToolTip(f"{record['path'].name}\n{tr('Executions')}: {record['execution_count']}")
            if record['path'] in selected:
                self.table.selectionModel().select(self.table.model().index(row,0),QtCore.QItemSelectionModel.SelectionFlag.Select|QtCore.QItemSelectionModel.SelectionFlag.Rows)
        self._set_error("\n".join(errors[:5]))
        self._show_selection_count()

    def choose_directory(self):
        root = individual_recordings_directory()
        chosen = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Choose destination…"), str(root))
        if chosen:
            try:
                path = require_within(chosen, root)
            except (OSError, ValueError) as error:
                self._set_error(str(error))
                return
            self.owner.recording_directory = path
            self.directory.setText(str(path))
            from . import i18n
            i18n.settings().setValue("recordingDirectory", str(path))
            self.refresh()

    def save_limits(self, *_):
        from . import i18n
        self.owner.recording_limit_mb = self.limit.value()
        self.owner.recording_limit_minutes = self.minutes.value()
        i18n.settings().setValue("recordingLimitMiB",self.limit.value())
        i18n.settings().setValue("recordingLimitMinutes",self.minutes.value())

    def selected(self):
        paths=self.selected_paths()
        if not paths:
            self._set_error("No session selected.")
            return None
        if len(paths)!=1:
            self._set_error('Select one session to open.')
            return None
        return paths[0]

    def selected_paths(self):
        return [self.rows[index.row()]['path'] for index in self.table.selectionModel().selectedRows() if 0<=index.row()<len(self.rows)]

    def open_selected(self):
        path = self.selected()
        if path is not None:
            self.open_requested.emit(str(path))
            self.accept()

    def remove_selected(self):
        paths=self.selected_paths()
        if not paths:
            self._set_error('No session selected.')
            return
        protected = [self.owner.receiver.recording_path if self.owner.receiver.is_active or getattr(self.owner.receiver,'session_id',None) is not None else None,
                     self.owner.analysis.recording_source.path if self.owner.analysis.recording_source is not None else None]
        if set(paths).intersection(getattr(self.owner, "pending_recording_evaluations", ())):
            self._set_error("Wait for GOSPA evaluation to finish before removing this recording.")
            return
        if any(path in [Path(p).resolve() for p in protected if p] for path in paths):
            self._set_error("Stop reception and close this recording in Analysis before removing it.")
            return
        if len(paths) == 1:
            question = tr("Permanently delete this recording and its auxiliary files?")
        else:
            question = tr("Permanently delete {count} recordings and their auxiliary files?", count=len(paths))
        question += '\n\n' + '\n'.join(path.name for path in paths[:6])
        buttons = QtWidgets.QMessageBox.StandardButton
        if QtWidgets.QMessageBox.question(self, tr("Delete recording…"), question,
                buttons.Yes | buttons.Cancel, buttons.Cancel) != buttons.Yes:
            return
        error_message = None
        try:
            protected.extend(getattr(self.owner, "pending_recording_evaluations", ()))
            delete_recordings(paths, self.directory.text(), protected=protected)
        except (OSError,ValueError) as error:
            error_message = str(error)
        self.refresh()
        if error_message is not None:
            self._set_error(error_message)
