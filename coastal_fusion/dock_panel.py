"""Shared title controls for movable, recoverable application panels."""

from PySide6 import QtCore, QtWidgets

from .i18n import register_translations, signals, tr


register_translations({
    "Dock panel": "Acoplar",
    "Float panel": "Desacoplar panel",
    "Close panel": "Cerrar panel",
})


class _PanelTitle(QtWidgets.QWidget):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.setObjectName("panelTitle")
        self.setStyleSheet("""
            #panelTitle { background: #182b3c; }
            #panelTitle QLabel, #panelTitle QToolButton { background: transparent; }
            #panelTitle QToolButton { border: 0; padding: 2px 4px; }
            #panelTitle QToolButton:hover { background: #294455; }
        """)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(10, 2, 5, 2)
        layout.setSpacing(3)
        self.label = QtWidgets.QLabel(panel.windowTitle(), self)
        self.label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                                 QtWidgets.QSizePolicy.Policy.Preferred)
        layout.addWidget(self.label, 1)
        self.dock_button = QtWidgets.QToolButton(self)
        self.dock_button.setObjectName("dockPanelDockButton")
        self.dock_button.setAutoRaise(True)
        self.dock_button.setIconSize(QtCore.QSize(13, 13))
        self.dock_button.clicked.connect(panel.toggle_floating)
        layout.addWidget(self.dock_button)
        self.close_button = QtWidgets.QToolButton(self)
        self.close_button.setObjectName("dockPanelCloseButton")
        self.close_button.setAutoRaise(True)
        self.close_button.setIconSize(QtCore.QSize(13, 13))
        self.close_button.clicked.connect(panel.close)
        layout.addWidget(self.close_button)
        panel.windowTitleChanged.connect(self.label.setText)
        panel.topLevelChanged.connect(self.sync)
        panel.featuresChanged.connect(self.sync)
        signals.language_changed.connect(self.sync)
        self.sync()

    def sync(self, *_):
        floating = self.panel.isFloating()
        style = self.style()
        icons = QtWidgets.QStyle.StandardPixmap
        features = self.panel.features()
        dock_features = QtWidgets.QDockWidget.DockWidgetFeature
        self.dock_button.setVisible(bool(features & dock_features.DockWidgetFloatable))
        self.close_button.setVisible(bool(features & dock_features.DockWidgetClosable))
        self.dock_button.setIcon(style.standardIcon(icons.SP_TitleBarNormalButton))
        self.dock_button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly if floating
                                           else QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
        dock_label = tr("Dock panel" if floating else "Float panel")
        self.dock_button.setText(dock_label)
        self.dock_button.setToolTip(dock_label)
        self.dock_button.setAccessibleName(dock_label)
        self.close_button.setIcon(style.standardIcon(icons.SP_TitleBarCloseButton))
        self.close_button.setToolTip(tr("Close panel"))
        self.close_button.setAccessibleName(tr("Close panel"))

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.panel.isFloating():
            self.panel.rememberFloatingGeometry.emit()
        # Qt owns title drags, docking targets, and double clicks.
        event.ignore()

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)


class DockPanel(QtWidgets.QDockWidget):
    """Use Qt's dock layout and resize behavior with an explicit return action."""

    rememberFloatingGeometry = QtCore.Signal()
    restoreFloatingGeometry = QtCore.Signal()

    def __init__(self, title, parent):
        super().__init__(title, parent)
        self.setTitleBarWidget(_PanelTitle(self))

    def toggle_floating(self):
        if not self.features() & QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetFloatable:
            return
        if self.isFloating():
            self.rememberFloatingGeometry.emit()
            self.setFloating(False)
        else:
            self.setFloating(True)
            self.restoreFloatingGeometry.emit()
        self.show()

    def closeEvent(self, event):
        if self.isFloating():
            self.rememberFloatingGeometry.emit()
        super().closeEvent(event)
