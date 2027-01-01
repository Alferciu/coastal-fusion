"""Native bounded combo popup with searchable historical track names."""
from PySide6 import QtCore, QtWidgets
from .i18n import register_translations

register_translations({'Search historical tracks…': 'Buscar trazas históricas…'})


class TrackSelector(QtWidgets.QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self.setMaxVisibleItems(9)
        self.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(18)
        self.setStyleSheet('QComboBox { combobox-popup: 0; }')
        self.view().setMaximumHeight(290)
        self.view().setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.lineEdit().setPlaceholderText('Search historical tracks…')
        completer = self.completer()
        completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(QtCore.Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QtWidgets.QCompleter.CompletionMode.PopupCompletion)
        completer.setMaxVisibleItems(9)
        completer.popup().setMaximumHeight(290)
        self.lineEdit().editingFinished.connect(self._finish_search)
        # Typing filters choices; selecting an existing row changes the track.
        # Free text never creates a fictitious historical identifier.

    def _finish_search(self):
        text = self.currentText().casefold()
        index = next((index for index in range(self.count())
                      if self.itemText(index).casefold() == text), -1)
        if index >= 0:
            self.setCurrentIndex(index)
        else:
            self.setEditText(self.itemText(self.currentIndex()))
