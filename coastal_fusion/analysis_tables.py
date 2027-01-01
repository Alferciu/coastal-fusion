"""Compact paged table controls and a full-value viewer, shared by Analysis tabs."""
import json

from PySide6 import QtCore, QtGui, QtWidgets

from .i18n import register_translations, tr


register_translations({
    "Page": "Página", "Previous": "Anterior", "Next": "Siguiente",
    "Page {page} of {pages} · {shown} shown / {total} records": "Página {page} de {pages} · {shown} visibles / {total} registros",
    "Loading…": "Cargando…", "Full recorded details": "Detalle completo grabado",
    "Copy complete value": "Copiar valor completo", "Copy details": "Copiar detalle", "Close": "Cerrar",
    "Double-click for complete recorded details; Ctrl+C copies selected values.": "Doble clic para ver el detalle completo grabado; Ctrl+C copia los valores seleccionados.",
})


class PageBar(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.previous = QtWidgets.QPushButton("Previous")
        self.next = QtWidgets.QPushButton("Next")
        self.page_label = QtWidgets.QLabel("Page")
        self.page = QtWidgets.QSpinBox()
        self.page.setRange(1, 1)
        self.label = QtWidgets.QLabel()
        self.label.setWordWrap(True)
        self.label.setProperty("dynamic_text", True)
        for widget in (self.previous, self.page_label, self.page, self.next, self.label):
            layout.addWidget(widget)
        layout.addStretch()
        self.previous.clicked.connect(lambda: self.page.setValue(self.page.value()-1))
        self.next.clicked.connect(lambda: self.page.setValue(self.page.value()+1))
        self.page.valueChanged.connect(self.changed)
        self.update_page(1, 1, 0, 0)

    def update_page(self, page, pages, total, shown):
        self._page_numbers = dict(page=page, pages=pages, shown=shown, total=total)
        self._loading = False
        with QtCore.QSignalBlocker(self.page):
            self.page.setRange(1, max(1, pages))
            self.page.setValue(page)
        self.previous.setEnabled(page > 1)
        self.next.setEnabled(page < pages)
        self.retranslate()

    def set_loading(self):
        self._loading = True
        self.label.setText(tr('Loading…'))

    def retranslate(self):
        for widget, text in ((self.previous, 'Previous'), (self.next, 'Next'), (self.page_label, 'Page')):
            widget.setProperty('translation_text', text)
            widget.setText(tr(text))
        self.label.setText(tr('Loading…') if self._loading else tr(
            "Page {page} of {pages} · {shown} shown / {total} records", **self._page_numbers))


class DetailTable(QtWidgets.QTableWidget):
    """Elided display text with exact underlying cell values and complete row JSON."""

    _TRANSLATED_CELL = int(QtCore.Qt.ItemDataRole.UserRole)+42
    _EXACT_CELL = int(QtCore.Qt.ItemDataRole.UserRole)+43

    def __init__(self, headers, parent=None):
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels([tr(name) for name in headers])
        self.setProperty("header_keys", headers)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setTextElideMode(QtCore.Qt.TextElideMode.ElideRight)
        self.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setDefaultSectionSize(145)
        self.horizontalHeader().setStretchLastSection(True)
        self.verticalHeader().setDefaultSectionSize(25)
        tooltip = "Double-click for complete recorded details; Ctrl+C copies selected values."
        self.setProperty('translation_tooltip', tooltip)
        self.setToolTip(tr(tooltip))
        self.cellDoubleClicked.connect(self.open_details)
        self.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.context_menu)
        self.copy_shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Copy, self)
        self.copy_shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.copy_shortcut.activated.connect(self.copy_values)
        self._details = []

    def fill(self, rows, details, *, translated_columns=(), exact_fields=None):
        exact_fields = exact_fields or {}
        self.setUpdatesEnabled(False)
        try:
            self.clearContents()
            self.setRowCount(len(rows))
            self._details = list(details)
            for row, values in enumerate(rows):
                for column, value in enumerate(values):
                    text = "—" if value is None else str(value)
                    # The exact value remains in UserRole; no JSON is pretty-printed
                    # merely to populate an ordinary page.
                    item = QtWidgets.QTableWidgetItem(text if len(text) <= 180 else text[:177]+"…")
                    exact = getattr(value, 'exact', text)
                    field = exact_fields.get(column)
                    if field and self._details[row].get(field):
                        exact = self._details[row][field]
                        item.setData(self._EXACT_CELL, exact)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, exact)
                    item.setToolTip(exact if len(exact) <= 4096 else exact[:4096]+"\n… "+tr("Full recorded details"))
                    if column in translated_columns and value is not None:
                        self.set_translation(item, str(value))
                    self.setItem(row, column, item)
        finally:
            self.setUpdatesEnabled(True)

    def set_translation(self, item, key):
        text = tr(key)
        exact = item.data(self._EXACT_CELL)
        item.setData(self._TRANSLATED_CELL, key)
        item.setText(text if len(text) <= 180 else text[:177]+'…')
        item.setData(QtCore.Qt.ItemDataRole.UserRole, exact if exact is not None else text)
        item.setToolTip(tr(exact) if exact is not None else text)

    def retranslate(self):
        self.setHorizontalHeaderLabels([tr(key) for key in self.property('header_keys')])
        for row in range(self.rowCount()):
            for column in range(self.columnCount()):
                item = self.item(row, column)
                key = item.data(self._TRANSLATED_CELL) if item is not None else None
                if key:
                    self.set_translation(item, key)

    def open_details(self, row, column=0):
        if not 0 <= row < len(self._details):
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(tr("Full recorded details"))
        dialog.setProperty('translation_title', 'Full recorded details')
        dialog.resize(760, 520)
        layout = QtWidgets.QVBoxLayout(dialog)
        view = QtWidgets.QPlainTextEdit()
        view.setReadOnly(True)
        content = json.dumps(self._details[row], ensure_ascii=False, indent=2, allow_nan=False)
        view.setPlainText(content)
        layout.addWidget(view)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Close).setText(tr("Close"))
        copy = buttons.addButton(tr("Copy details"), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(content))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def copy_values(self):
        selected = sorted(self.selectedIndexes(), key=lambda index: (index.row(), index.column()))
        rows = {}
        for index in selected:
            item = self.item(index.row(), index.column())
            rows.setdefault(index.row(), []).append(item.data(QtCore.Qt.ItemDataRole.UserRole) if item else "")
        QtWidgets.QApplication.clipboard().setText("\n".join("\t".join(values) for values in rows.values()))

    def context_menu(self, position):
        index = self.indexAt(position)
        if not index.isValid():
            return
        menu = QtWidgets.QMenu(self)
        item = self.item(index.row(), index.column())
        copy = menu.addAction(tr("Copy complete value"))
        copy.triggered.connect(lambda: QtWidgets.QApplication.clipboard().setText(item.data(QtCore.Qt.ItemDataRole.UserRole)))
        detail = menu.addAction(tr("Full recorded details"))
        detail.triggered.connect(lambda: self.open_details(index.row(), index.column()))
        menu.exec(self.viewport().mapToGlobal(position))
