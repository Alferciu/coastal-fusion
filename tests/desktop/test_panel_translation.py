"""Qt dock titles and their shared toggle actions retain one source label."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion import i18n










def test_new_dock_and_qt_context_actions_use_the_same_canonical_title(qtbot):
    window = QtWidgets.QMainWindow()
    qtbot.addWidget(window)
    dock = QtWidgets.QDockWidget("Scenario editor", window)
    dock.setObjectName("lateDock")
    dock.setWidget(QtWidgets.QLabel("Scenario"))
    window.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    toolbar = window.addToolBar("Experiment")
    for code in ("es_ES", "en_GB", "es_ES"):
        i18n.set_language(code, persist=False)
        i18n.translate_widget_tree(window)
        expected = i18n.translate_for("Scenario editor", code)
        assert dock.windowTitle() == dock.toggleViewAction().text() == expected
        toolbar_expected = i18n.translate_for("Experiment", code)
        assert toolbar.windowTitle() == toolbar.toggleViewAction().text() == toolbar_expected
        popup = window.createPopupMenu()
        assert dock.toggleViewAction() in popup.actions()
        assert toolbar.toggleViewAction() in popup.actions()
        assert expected in [action.text() for action in popup.actions()]
        popup.deleteLater()
