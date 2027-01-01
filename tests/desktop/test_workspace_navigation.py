"""Context-specific commands and the movable Analysis map."""

from PySide6 import QtCore, QtWidgets

from coastal_fusion.i18n import tr
from coastal_fusion.product_window import ProductWindow
from tests.desktop.test_product_workflow import window


def _menu(bar, title):
    return next(action.menu() for action in bar.actions() if action.text() == tr(title))


def _visible_entries(bar, title):
    return {action.text() for action in _menu(bar, title).actions() if action.isVisible()}


def _activate(widget):
    widget.activateWindow()
    QtWidgets.QApplication.setActiveWindow(widget)


def test_commands_reflect_selected_or_detached_workspace(window, qtbot):
    bar = window.menuBar()
    advanced = tr('Advanced Console settings…')
    folders = {tr('Profiles folder…'), tr('Scenarios folder…')}
    parameters = tr('Scenario parameters…')
    reset = tr('Reset analysis panels')
    assert advanced in _visible_entries(bar, 'Settings')
    assert not folders & _visible_entries(bar, 'Settings')
    assert not _menu(bar, 'Edit').menuAction().isVisible()
    assert parameters not in _visible_entries(bar, 'File')

    window.spaces.setCurrentIndex(1)
    assert folders <= _visible_entries(bar, 'Settings')
    assert advanced not in _visible_entries(bar, 'Settings')
    assert parameters in _visible_entries(bar, 'File')
    assert _menu(bar, 'Edit').menuAction().isVisible()
    assert not window.undo_action.isEnabled() and not window.paste_action.isEnabled()
    window.editor.add_sensor('radar')
    assert window.undo_action.isEnabled()
    assert reset not in _visible_entries(bar, 'View')
    window.workspace_actions[1].trigger()
    simulator = window.workspace_windows.windows[1]
    _activate(simulator)
    qtbot.waitUntil(lambda: window._active_space() == 1)
    assert folders <= _visible_entries(simulator.menuBar(), 'Settings')
    assert _menu(simulator.menuBar(), 'Edit').menuAction().isVisible()
    assert window.workspace_actions[1].text() == tr('Dock simulator')

    _activate(window)
    window.spaces.setCurrentIndex(2)
    assert not _menu(bar, 'Edit').menuAction().isVisible()
    assert reset not in _visible_entries(bar, 'View')
    windows = _menu(_menu(bar, 'View'), 'Workspace windows')
    assert {action.text() for action in windows.actions()} == {tr('Dock simulator'), tr('Detach analysis')}
    assert not window.export_results_action.isEnabled()
    assert not folders & _visible_entries(bar, 'Settings') and advanced not in _visible_entries(bar, 'Settings')
    window.workspace_actions[2].trigger()
    analysis = window.workspace_windows.windows[2]
    _activate(analysis)
    assert {action.text() for action in windows.actions()} == {tr('Dock simulator'), tr('Dock analysis')}
    assert reset not in _visible_entries(analysis.menuBar(), 'View')
    assert _menu(analysis.menuBar(), 'Tools').actions().count(window.pause_experiment_action) == 1
    assert window.pause_experiment_action.shortcut().toString() == 'F6'
    assert 'F6' in window.pause_experiment_action.toolTip()
    assert not window.pause_experiment_action.isEnabled()
    window.workspace_actions[1].trigger()
    window.workspace_actions[2].trigger()
    assert not window.workspace_windows.windows
    assert window.spaces.widget(1) is window.simulation_page and window.spaces.widget(2) is window.analysis


def test_analysis_retains_its_study_and_transport_across_workspaces(window, qtbot, tmp_path):
    from tests.analysis.test_sources import _snapshots
    from tests.recording_factory import write_current_recording
    from coastal_fusion.config import ScenarioConfig
    path = write_current_recording(tmp_path / "source.sqlite", ScenarioConfig(), _snapshots())
    window.spaces.setCurrentIndex(2)
    pane = window.analysis
    assert pane.stack.currentWidget() is pane.welcome
    assert not pane.tables.isVisible() and window.properties_dock.isHidden()
    pane.open_recording(path)
    ctx = pane.recording
    qtbot.waitUntil(lambda: ctx.ready and not ctx.jobs.pending, timeout=15000)
    pane.table_button.click()
    pane.next_button.click()
    for space in (0, 1, 2):
        window.spaces.setCurrentIndex(space)
    assert pane.stack.currentWidget() is ctx.page and pane.index == 1
    assert pane.tables.isVisible() and window.properties_dock.isHidden()
    pane.close_button.click()
    assert pane.stack.currentWidget() is pane.welcome and not pane.tables.isVisible()


def test_each_panel_can_be_closed_recovered_and_docked_from_its_title(window, qtbot):
    window.spaces.setCurrentIndex(0)
    owner = window
    for panel in (window.sources_dock, window.properties_dock):
        area = owner.dockWidgetArea(panel)
        content = panel.widget()
        title = panel.titleBarWidget()
        qtbot.mouseClick(title.dock_button, QtCore.Qt.MouseButton.LeftButton)
        assert panel.isFloating()
        assert title.dock_button.text() == tr("Dock panel")
        assert panel.allowedAreas() == QtCore.Qt.DockWidgetArea.AllDockWidgetAreas
        qtbot.mouseClick(title.close_button, QtCore.Qt.MouseButton.LeftButton)
        assert panel.isHidden() and panel.isFloating() and panel.widget() is content
        action = panel.toggleViewAction()
        assert not action.isChecked()
        action.trigger()
        assert action.isChecked() and panel.isVisible() and panel.widget() is content
        qtbot.mouseClick(title.dock_button, QtCore.Qt.MouseButton.LeftButton)
        assert not panel.isFloating() and owner.dockWidgetArea(panel) == area


def test_custom_console_dock_layout_is_restored(window, qtbot, tmp_path):
    areas = QtCore.Qt.DockWidgetArea
    window.addDockWidget(areas.LeftDockWidgetArea, window.properties_dock)
    window.properties_dock.close()
    window.spaces.setCurrentIndex(2)
    assert window.properties_dock.isHidden()
    window.close()

    reopened = ProductWindow(recording_directory=tmp_path/'reopened', reception_port=0)
    qtbot.addWidget(reopened)
    reopened.timer.stop()
    reopened.show()
    assert reopened.dockWidgetArea(reopened.properties_dock) == areas.LeftDockWidgetArea
    assert reopened.properties_dock.isHidden()
    assert reopened.sources_dock.isVisible()
    reopened.spaces.setCurrentIndex(2)
    assert reopened.properties_dock.isHidden() and reopened.analysis.tables.isHidden()
