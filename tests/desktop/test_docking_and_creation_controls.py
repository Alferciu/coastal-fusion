"""Desktop shell behavior: native Qt widgets and real source connections."""
import math
import time

import pytest
from PySide6 import QtCore, QtTest, QtWidgets

from coastal_fusion.i18n import tr
from coastal_fusion.presentation_units import speed_from_mps
from tests.reception.test_reception_service import Source
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


def test_navigation_remains_above_all_docks_and_restored_layout(window, qtbot):
    nav = window.navigation_toolbar
    assert not nav.isMovable() and not nav.isFloatable()
    assert window.spaces.tabBar().isHidden()
    assert len(window.navigation_actions) == 3
    for index, action in enumerate(window.navigation_actions):
        action.trigger()
        assert window.spaces.currentIndex() == index
        assert nav.isVisible()
    window.navigation_actions[0].trigger()
    window.addDockWidget(QtCore.Qt.DockWidgetArea.TopDockWidgetArea, window.sources_dock)
    window.addDockWidget(QtCore.Qt.DockWidgetArea.TopDockWidgetArea, window.properties_dock)
    qtbot.wait(30)
    assert nav.geometry().bottom() < window.sources_dock.geometry().top()
    assert nav.geometry().bottom() < window.properties_dock.geometry().top()
    # Emulate incompatible stored toolbar placement without changing services.
    window.addToolBar(QtCore.Qt.ToolBarArea.BottomToolBarArea, nav)
    nav.hide()
    state = window.saveState()
    window.restoreState(state)
    assert nav.isVisible()
    assert window.toolBarArea(nav) == QtCore.Qt.ToolBarArea.TopToolBarArea
    assert window.pause_experiment_action in window.experiment_toolbar.actions()
    assert window.spaces.tabBar().isHidden()


@pytest.mark.parametrize('width,height', [(950, 700), (1500, 950)])
def test_docks_can_grow_tabify_and_split_without_losing_navigation(window, qtbot, width, height):
    window.resize(width, height)
    source, inspector = window.sources_dock, window.properties_dock
    assert source.maximumHeight() > 10000
    window.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, source)
    qtbot.wait(30)
    window.resizeDocks([source], [350], QtCore.Qt.Orientation.Vertical)
    qtbot.wait(50)
    assert source.height() > 240
    window.navigation_actions[2].trigger()
    window.navigation_actions[0].trigger()
    qtbot.wait(30)
    window.resizeDocks([source], [350], QtCore.Qt.Orientation.Vertical)
    qtbot.wait(30)
    assert source.height() > 240
    window.tabifyDockWidget(source, inspector)
    qtbot.wait(30)
    assert inspector in window.tabifiedDockWidgets(source)
    assert source.widget() is window.sources_table
    assert inspector.widget() is window.properties
    window.splitDockWidget(source, inspector, QtCore.Qt.Orientation.Horizontal)
    window.resizeDocks([source, inspector], [width//2, width//2], QtCore.Qt.Orientation.Horizontal)
    qtbot.wait(30)
    assert min(source.width(), inspector.width()) >= 140
    assert window.navigation_toolbar.isVisible()
    assert all(window.navigation_toolbar.widgetForAction(a).isVisible() for a in window.navigation_actions)


def test_disconnection_retention_60_wall_seconds_is_not_observation_silence(window, qtbot):
    config = small_configuration()
    set_scenario(window, config)
    window.activate_reception()
    source = Source(window.receiver, config)
    try:
        qtbot.waitUntil(lambda: window.receiver.sources() and window.receiver.sources()[0].get('registered'))
        window.refresh()
        assert window.sources_table.item(0, 2).text() == tr('Connected')
        assert window.sources_table.item(0, 4).text() == tr('No data')
        assert window.receiver.statistics()['snapshot_cache'] == 0
    finally:
        source.close()
    qtbot.waitUntil(lambda: window.receiver.statistics()['connections'] == 0)
    window.source_history_action.trigger()
    state = window.receiver._states[source.sensor.source_id]
    with window.receiver.lock:
        state['disconnected_wall'] = time.time()-59
    window.refresh()
    assert window.sources_table.rowCount() == 1
    assert window._source_history_dialog.sources_table.rowCount() == 0
    before = window.receiver.statistics()['snapshot_cache']
    with window.receiver.lock:
        state['disconnected_wall'] = time.time()-61
    window.refresh()
    assert window.sources_table.rowCount() == 0
    assert window._source_history_dialog.sources_table.rowCount() == 1
    assert window.receiver.statistics()['snapshot_cache'] == before
    disconnected = state['disconnected_wall']
    window.stop_reception()
    assert state['disconnected_wall'] == disconnected
    assert window.sources_table.rowCount() == 0
    assert window._source_history_dialog.sources_table.rowCount() == 1
    assert window.receiver.statistics()['snapshot_cache'] == before


def test_vector_tool_reuses_form_factory_and_does_not_create_on_left_click(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    before = len(window.editor.configuration.vessels)
    window.create_vessel_form()
    form = window._vessel_dialog
    form.display_name.setText('Vector vessel')
    identity = form.identity.text()
    draft = form.vessel_configuration()
    window._arm_form_vector(draft)
    window._map_clicked(600, 700)
    assert len(window.editor.configuration.vessels) == before
    window._submit_vessel_vector(600, 700, 8, 270)
    vessels = window.editor.configuration.vessels
    assert len(vessels) == before+1
    vessel = vessels[-1]
    assert vessel.display_name == 'Vector vessel' and vessel.identity == identity
    assert vessel.initial_state == pytest.approx([600, -8, 700, 0], abs=1e-12)
    window._submit_vessel_vector(600, 700, 8, 270)
    assert len(window.editor.configuration.vessels) == before+1


@pytest.mark.parametrize("speed", [-1., float("nan")])
def test_invalid_vector_keeps_original_form_and_entered_speed(window, speed):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    before = len(window.editor.configuration.vessels)
    window.create_vessel_form()
    form = window._vessel_dialog
    form.speed.setValue(15.)
    original_speed = form.speed.value()
    window._arm_form_vector(form.vessel_configuration())
    with pytest.raises(ValueError, match='Invalid vessel position or velocity'):
        window._submit_vessel_vector(600, 700, speed, 90)
    assert len(window.editor.configuration.vessels) == before
    assert form.isVisible()
    assert form.speed.value() == original_speed
    window.cancel_tool()
    assert window._vessel_dialog is None and window._placement_kind is None


def test_zero_display_horizon_does_not_hide_or_wedge_creation_form(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    window.create_vessel_form()
    form = window._vessel_dialog
    window.sim_map.set_preferences({**window.preferences, 'vector_seconds': 0})
    with pytest.raises(ValueError):
        window._arm_form_vector(form.vessel_configuration())
    assert form.isVisible() and not form.awaiting_position
    assert window._placement_kind is None


@pytest.mark.parametrize('mode', ['point', 'vector'])
def test_map_escape_closes_both_prepared_vessel_creation_modes(window, mode):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    before = len(window.editor.configuration.vessels)
    window.create_vessel_form()
    draft = window._vessel_dialog.vessel_configuration()
    if mode == 'point':
        window._arm_form_placement(draft)
    else:
        window._arm_form_vector(draft)
    QtTest.QTest.keyClick(window.sim_map, QtCore.Qt.Key.Key_Escape)
    assert window._vessel_dialog is None and window._placement_kind is None
    assert window.sim_map.interaction_mode == 'select'
    assert len(window.editor.configuration.vessels) == before
    assert window.statusBar().currentMessage() == ''
