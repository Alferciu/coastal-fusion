"""End-to-end prepared editing paths using Qt input, never physical mouse claims."""
from copy import deepcopy

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.config import VesselConfig
from tests.editor.test_scenario_history import editor
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


def test_remove_waypoint_undo_and_redo_restore_all_leg_data(editor):
    before = editor.configuration
    editor.route_table.setCurrentCell(1, 0)
    editor.remove_waypoint()
    after = editor.configuration
    assert len(after.vessels[0].waypoints) == len(before.vessels[0].waypoints)-1
    assert editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == before
    assert editor.redo() and editor.configuration == after


def test_freehand_route_application_is_one_reversible_edit(editor):
    before = editor.configuration
    assert editor.request_freehand_route()
    editor.handle_freehand_route([(2500., 900.), (3000., 1200.), (3600., 800.)])
    assert editor.undo_stack.count() == 0
    assert editor.apply_drawn_route()
    after = editor.configuration
    assert after != before and editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == before
    assert editor.redo() and editor.configuration == after


@pytest.mark.parametrize('selected', [False, True], ids=['all-legs', 'selected-leg'])
def test_bulk_route_speed_change_is_one_complete_reversible_edit(editor, selected):
    before = editor.configuration
    editor.route_table.clearSelection()
    editor.route_table.setRangeSelected(QtWidgets.QTableWidgetSelectionRange(1, 0, 1, 3), True)
    editor.route_speed.setValue(17.)
    assert editor.apply_route_speed(selected=selected)
    after = editor.configuration
    assert [point['speed'] for point in after.vessels[0].waypoints] == ([5., 17.] if selected else [17., 17.])
    assert editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == before
    assert editor.redo() and editor.configuration == after


def prepared_map(window, qtbot):
    config = small_configuration()
    config.sensors = [config.sensors[0]]
    config.sensors[0].heading_deg, config.sensors[0].fov_deg = 30., 120.
    set_scenario(window, config)
    window.spaces.setCurrentIndex(1)
    widget = window.sim_map
    widget.set_preferences({'show_legend': False})
    widget.setRange(xRange=(-1000., 2500.), yRange=(-1000., 1800.), padding=0)
    qtbot.wait(30)
    return widget


def pixel(widget, point):
    scene = widget.getViewBox().mapViewToScene(QtCore.QPointF(*point))
    return widget.mapFromScene(scene)


def drag_until_release(qtbot, widget, start, end, editor, *, button=QtCore.Qt.MouseButton.LeftButton):
    first, last = pixel(widget, start), pixel(widget, end)
    middle = QtCore.QPoint(round((first.x()+last.x())/2), round((first.y()+last.y())/2))
    qtbot.mousePress(widget.viewport(), button, pos=first)
    qtbot.mouseMove(widget.viewport(), middle)
    qtbot.mouseMove(widget.viewport(), last)
    assert editor.undo_stack.count() == 0
    qtbot.mouseRelease(widget.viewport(), button, pos=last)
    qtbot.wait(20)


@pytest.mark.parametrize('kind', ['sensor', 'vessel'])
def test_map_drag_release_records_one_command_with_complete_undo_redo(window, qtbot, kind):
    widget = prepared_map(window, qtbot)
    before = window.editor.configuration
    item = before.sensors[0] if kind == 'sensor' else before.vessels[0]
    identifier = item.source_id if kind == 'sensor' else item.truth_id
    start = (item.east, item.north) if kind == 'sensor' else (item.initial_state[0], item.initial_state[2])
    window.editor.select_object(kind, identifier)
    drag_until_release(qtbot, widget, start, (start[0]+300., start[1]+180.), window.editor)
    after = window.editor.configuration
    assert after != before and window.editor.undo_stack.count() == 1
    window.undo_action.trigger()
    assert window.editor.configuration == before
    window.redo_action.trigger()
    assert window.editor.configuration == after


def test_aperture_handle_drag_release_and_undo_use_one_scenario_command(window, qtbot):
    widget = prepared_map(window, qtbot)
    before = window.editor.configuration
    source = before.sensors[0]
    window.editor.show_page('Sensors')
    qtbot.wait(20)
    item = window.editor.sensor_list.item(0)
    qtbot.mouseClick(window.editor.sensor_list.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     pos=window.editor.sensor_list.visualItemRect(item).center())
    assert widget._sector_sensor().source_id == source.source_id
    handle = widget._sector_handles(widget.configuration.sensors[0])[0]
    drag_until_release(qtbot, widget, handle, (150., 300.), window.editor)
    after = window.editor.configuration
    assert after.sensors[0].fov_deg != before.sensors[0].fov_deg
    assert window.editor.undo_stack.count() == 1
    window.undo_action.trigger()
    assert window.editor.configuration == before
    window.redo_action.trigger()
    assert window.editor.configuration == after


def test_existing_velocity_vector_native_gesture_confirm_undo_redo_preserves_other_fields(window, qtbot):
    widget = prepared_map(window, qtbot)
    before = window.editor.configuration
    vessel = before.vessels[0]
    window._edit_velocity_vector(vessel.truth_id)
    start = (vessel.initial_state[0], vessel.initial_state[2])
    end = (start[0]+500., start[1]+250.)
    drag_until_release(qtbot, widget, start, end, window.editor, button=QtCore.Qt.MouseButton.MiddleButton)
    assert window.editor.configuration == before
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=pixel(widget, end))
    after = window.editor.configuration
    assert after != before and window.editor.undo_stack.count() == 1
    expected = deepcopy(before)
    expected.vessels[0].initial_state[1::2] = after.vessels[0].initial_state[1::2]
    assert after == expected
    window.undo_action.trigger()
    assert window.editor.configuration == before
    window.redo_action.trigger()
    assert window.editor.configuration == after


@pytest.mark.parametrize('redo_key,redo_modifiers', [
    (QtCore.Qt.Key.Key_Y, QtCore.Qt.KeyboardModifier.ControlModifier),
    (QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier | QtCore.Qt.KeyboardModifier.ShiftModifier),
], ids=['ctrl-y', 'ctrl-shift-z'])
def test_scenario_keyboard_redo_shortcuts_after_keyboard_undo(window, qtbot, redo_key, redo_modifiers):
    widget = prepared_map(window, qtbot)
    before = window.editor.configuration
    vessel = before.vessels[0]
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1800., 900.)
    after = window.editor.configuration
    widget.setFocus()
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert window.editor.configuration == before
    qtbot.keyClick(widget, redo_key, redo_modifiers)
    assert window.editor.configuration == after


@pytest.mark.parametrize('widget_type', [QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit])
def test_native_text_redo_does_not_also_redo_scenario(window, qtbot, widget_type):
    prepared_map(window, qtbot)
    vessel = window.editor.configuration.vessels[0]
    window.editor.handle_map_drag('vessel', vessel.truth_id, 1800., 900.)
    window.undo_action.trigger()
    before = window.editor.configuration
    index = window.editor.undo_stack.index()
    field = widget_type(window)
    if isinstance(field, QtWidgets.QLineEdit):
        field.setText('Keep')
        field.setCursorPosition(4)
        text = field.text
    else:
        field.setPlainText('Keep')
        field.moveCursor(QtGui.QTextCursor.MoveOperation.End)
        text = field.toPlainText
    field.show()
    field.setFocus()
    qtbot.keyClicks(field, ' added')
    assert text() == 'Keep added'
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Z, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert text() == 'Keep'
    qtbot.keyClick(field, QtCore.Qt.Key.Key_Y, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert text() == 'Keep added'
    assert window.editor.undo_stack.index() == index
    assert window.editor.configuration == before


def test_redo_form_creation_restores_the_created_vessel_form_selection(window, qtbot):
    prepared_map(window, qtbot)
    before = window.editor.configuration
    created = VesselConfig(truth_id='selected-new-form', identity='224123456', initial_state=[1600., 2., 800., 3.])
    window._submit_vessel(created)
    assert window.editor._selected_vessel().truth_id == created.truth_id
    displayed_identifier = window.editor.vessel_id.text()
    window.undo_action.trigger()
    assert window.editor.configuration == before
    window.redo_action.trigger()
    assert window.editor.configuration.vessels[-1] == created
    assert window.editor._selected_vessel().truth_id == created.truth_id
    assert window.editor.vessel_id.text() == displayed_identifier
    assert window.sim_map._editable_selection == [('vessel', created.truth_id)]
