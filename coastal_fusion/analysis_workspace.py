"""Rearrange recorded presentation panels without touching recorded results."""
from PySide6 import QtCore, QtWidgets
from . import i18n
from .dock_panel import DockPanel
from .i18n import register_translations, tr

register_translations({'Analysis map':'Mapa de análisis','Analysis tables':'Tablas de análisis',
    'Restore analysis layout':'Restaurar disposición de análisis'})


class AnalysisWorkspace(QtWidgets.QMainWindow):
    def __init__(self, map_widget, gospa_panel, aoi_panel, tables, parent=None):
        super().__init__(parent)
        # QMainWindow adds a top-level Window flag even with a parent. This
        # workspace is embedded; only individual floating docks are windows.
        self.setWindowFlags(QtCore.Qt.WindowType.Widget)
        self.setObjectName('analysisWorkspace')
        self.setDockOptions(QtWidgets.QMainWindow.DockOption.AllowNestedDocks |
                            QtWidgets.QMainWindow.DockOption.AllowTabbedDocks)
        self.panels = []
        self._suspended_floating = []
        self._workspace_active = True
        self._map_geometry = None
        for title, name, widget in (('Analysis map','analysisMapPanel',map_widget),
                ('GOSPA','analysisGospaPanel',gospa_panel),('AoI','analysisAoiPanel',aoi_panel),
                ('Analysis tables','analysisTablesPanel',tables)):
            dock = DockPanel(tr(title), self)
            dock.setObjectName(name)
            dock.setProperty('title_key', title)
            dock.setProperty('translation_title', title)
            dock.setWidget(widget)
            self.panels.append(dock)
        self.map_dock = self.panels[0]
        self.restore_default()
        settings = i18n.settings()
        state = settings.value('analysisWorkspaceState')
        if isinstance(state, QtCore.QByteArray):
            self.restoreState(state, 1)
        self._map_geometry = settings.value('analysisMapGeometry')
        if self.map_dock.isFloating():
            self._restore_map_geometry()
        self.map_dock.restoreFloatingGeometry.connect(self._restore_map_geometry)
        self.map_dock.rememberFloatingGeometry.connect(self._remember_map_geometry)
        suspended = settings.value('analysisWorkspaceSuspended') or []
        if isinstance(suspended, str):
            suspended = [suspended]
        for panel in self.panels:
            if panel.objectName() in suspended and panel.isFloating():
                panel.show()
            if panel.isFloating() and not any(screen.availableGeometry().intersects(panel.frameGeometry()) for screen in QtWidgets.QApplication.screens()):
                panel.move(QtWidgets.QApplication.primaryScreen().availableGeometry().topLeft()+QtCore.QPoint(20,20))

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        # Qt checks the proposed dock layout against the current viewport
        # before it accepts a drop. Reserve room in the scrollable workspace
        # for the incoming chart and its tabs while the chart is floating.
        panels = getattr(self, "panels", ())
        if len(panels) == 4:
            charts = panels[1:3]
            for incoming, target in (charts, charts[::-1]):
                if (incoming.isFloating() and not incoming.isHidden() and
                        not target.isFloating() and not target.isHidden()):
                    # Measure the actual styled tab bar, including QSS padding.
                    tabs = panels[3].widget().tabBar().sizeHint().height()
                    frame = self.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_DockWidgetFrameWidth)
                    extra = incoming.minimumSizeHint().height() - target.minimumSizeHint().height()
                    size.setHeight(size.height() + max(0, extra) + tabs + 2 * frame)
        return size

    def _restore_map_geometry(self):
        if isinstance(self._map_geometry, QtCore.QByteArray) and self.map_dock.restoreGeometry(self._map_geometry):
            return
        available = self.screen().availableGeometry()
        self.map_dock.resize(min(900, available.width() * 4 // 5),
                             min(560, available.height() * 4 // 5))
        self.map_dock.move(available.center() - self.map_dock.rect().center())

    def _remember_map_geometry(self):
        self._map_geometry = self.map_dock.saveGeometry()

    def restore_default(self):
        self._map_geometry = None
        self._suspended_floating.clear()
        for panel in self.panels:
            panel.setFloating(False)
            self.removeDockWidget(panel)
        map_panel, gospa, aoi, tables = self.panels
        self.addDockWidget(QtCore.Qt.DockWidgetArea.TopDockWidgetArea, map_panel)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, gospa)
        self.splitDockWidget(gospa, aoi, QtCore.Qt.Orientation.Horizontal)
        self.splitDockWidget(gospa, tables, QtCore.Qt.Orientation.Vertical)
        for panel in self.panels:
            panel.show()
        self.resizeDocks([map_panel, gospa, tables], [450,240,150], QtCore.Qt.Orientation.Vertical)

    def retranslate(self):
        for panel in self.panels:
            panel.setWindowTitle(tr(panel.property('title_key')))

    def set_workspace_active(self, active):
        if active == self._workspace_active:
            return
        self._workspace_active = active
        if active:
            for panel in self._suspended_floating:
                panel.show()
            self._suspended_floating.clear()
        else:
            self._suspended_floating = [panel for panel in self.panels if panel.isFloating() and panel.isVisible()]
            for panel in self._suspended_floating:
                panel.hide()

    def shutdown(self):
        settings = i18n.settings()
        settings.setValue('analysisWorkspaceState', self.saveState(1))
        settings.setValue('analysisWorkspaceSuspended', [panel.objectName() for panel in self._suspended_floating])
        if self.map_dock.isFloating():
            self._remember_map_geometry()
        if self._map_geometry is None:
            settings.remove('analysisMapGeometry')
        else:
            settings.setValue('analysisMapGeometry', self._map_geometry)
        for panel in self.panels:
            panel.close()
