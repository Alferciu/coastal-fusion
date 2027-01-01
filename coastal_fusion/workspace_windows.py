"""Move the same workspace widgets between tabs and secondary windows."""
from PySide6 import QtCore, QtWidgets
from . import i18n
from .i18n import register_translations, tr, translate_widget_tree

register_translations({
    'Open workspace window':'Abrir ventana del espacio',
    'This workspace is open in a separate window.':'Este espacio está abierto en una ventana independiente.',
})


class _WorkspaceWindow(QtWidgets.QMainWindow):
    def __init__(self, owner, index, widget):
        super().__init__(owner.window)
        self.owner, self.index = owner, index
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1300, 850)
        self.setCentralWidget(widget)
        if index == 1 and hasattr(owner.window, 'pause_experiment_action'):
            toolbar = self.addToolBar('Experiment')
            toolbar.setObjectName('detachedExperimentControls')
            toolbar.setMovable(False)
            toolbar.addAction(owner.window.pause_experiment_action)

    def closeEvent(self, event):
        self.owner.restore(self.index)
        event.accept()


class WorkspaceWindows:
    """Presentation ownership only: engines, state and timers are not copied."""
    TITLES = ('Surveillance console', 'Simulator', 'Analysis')

    def __init__(self, window, pages):
        self.window, self.pages = window, pages
        self.windows = {}

    def toggle(self, index):
        if index not in self.windows:
            self.detach(index)
            return
        self.windows[index].close()
        self.window.spaces.setCurrentIndex(index)
        self.window.raise_()
        self.window.activateWindow()

    def detach(self, index):
        if index not in (1, 2):
            raise ValueError('Only Simulator and Analysis can be detached.')
        if index in self.windows:
            self.windows[index].show()
            self.windows[index].raise_()
            self.windows[index].activateWindow()
            return
        tabs = self.window.spaces
        with QtCore.QSignalBlocker(tabs):
            tabs.removeTab(index)
            placeholder = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(placeholder)
            layout.addWidget(QtWidgets.QLabel('This workspace is open in a separate window.'))
            button = QtWidgets.QPushButton('Open workspace window')
            button.clicked.connect(lambda: self.detach(index))
            layout.addWidget(button)
            layout.addStretch()
            tabs.insertTab(index, placeholder, tr(self.TITLES[index]))
        host = _WorkspaceWindow(self, index, self.pages[index])
        self.windows[index] = host
        self.window._build_detached_menu_bar(host)
        geometry = i18n.settings().value(f'workspace/{index}/geometry')
        if isinstance(geometry, QtCore.QByteArray):
            host.restoreGeometry(geometry)
        self.retranslate()
        host.show()
        # removeTab explicitly hides its page; reparenting does not clear that.
        self.pages[index].show()
        tabs.setCurrentIndex(0)
        self.window._space_changed(0)

    def restore(self, index):
        host = self.windows.pop(index, None)
        if host is None:
            return
        i18n.settings().setValue(f'workspace/{index}/geometry', host.saveGeometry())
        widget = host.takeCentralWidget()
        tabs = self.window.spaces
        with QtCore.QSignalBlocker(tabs):
            placeholder = tabs.widget(index)
            tabs.removeTab(index)
            tabs.insertTab(index, widget, tr(self.TITLES[index]))
            placeholder.deleteLater()
        host.hide()
        if not self.window._closed:
            self.window._space_changed(tabs.currentIndex())

    def restore_all(self):
        for index in tuple(self.windows):
            host = self.windows[index]
            self.restore(index)
            host.deleteLater()

    def active_space(self):
        active = QtWidgets.QApplication.activeWindow()
        for index, host in self.windows.items():
            if active is host or active is not None and host.isAncestorOf(active):
                return index
        return self.window.spaces.currentIndex()

    def is_visible(self, index):
        return (index in self.windows and self.windows[index].isVisible()
                or self.window.spaces.currentIndex() == index)

    def retranslate(self):
        for index, host in self.windows.items():
            host.setWindowTitle('Coastal Fusion · ' + tr(self.TITLES[index]))
            translate_widget_tree(self.window.spaces.widget(index))
            translate_widget_tree(host)
