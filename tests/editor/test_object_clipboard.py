"""Prepared object copy/paste reuses editor creation and the scenario undo stack."""
from copy import deepcopy

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from tests.editor.test_scenario_history import editor
from tests.editor.test_editor_gesture_history import prepared_map
from tests.desktop.test_product_workflow import window


def select_vessel(editor):
    vessel = editor.configuration.vessels[0]
    editor.set_editable_selection([("vessel", vessel.truth_id)])
    return vessel


def test_copy_group_is_snapshot_and_paste_is_one_complete_undo_command(editor):
    original = editor.configuration
    vessel, sensor = original.vessels[0], original.sensors[0]
    editor.set_editable_selection([("vessel", vessel.truth_id), ("sensor", sensor.source_id),
                                  ("annotation", "kept-annotation"), ("waypoint", f"{vessel.truth_id}:0")])
    assert editor.can_copy_selection and not editor.can_paste_selection
    assert editor.copy_editable_selection()
    assert editor.configuration == original and editor.undo_stack.count() == 0
    created = editor.paste_editable_selection()
    after = editor.configuration
    assert len(created) == 3 and editor.undo_stack.count() == 1
    assert len(after.vessels) == 2 and len(after.sensors) == 2 and len(after.annotations) == 2
    assert len(after.vessels[-1].waypoints) == len(vessel.waypoints)
    assert after.vessels[-1].truth_id != vessel.truth_id
    assert after.vessels[-1].identity != vessel.identity
    assert after.sensors[-1].source_id != sensor.source_id
    assert after.annotations[-1]["id"] != original.annotations[0]["id"]
    after.validate()
    assert editor.undo() and editor.configuration == original
    assert editor.redo() and editor.configuration == after
    assert set(editor._editable_selection) == set(created)


def test_repeat_paste_allocates_unique_ids_and_redo_preserves_them(editor):
    select_vessel(editor)
    assert editor.copy_editable_selection()
    first = editor.paste_editable_selection()
    second = editor.paste_editable_selection()
    after = editor.configuration
    assert first != second and editor.undo_stack.count() == 2
    assert len({v.truth_id for v in after.vessels}) == 3
    assert len({v.identity for v in after.vessels}) == 3
    assert editor.undo() and len(editor.configuration.vessels) == 2
    assert editor.redo() and editor.configuration == after


def test_copy_keeps_original_data_after_source_changes_or_is_removed(editor):
    source = select_vessel(editor)
    assert editor.copy_editable_selection()
    editor.handle_map_drag("vessel", source.truth_id, 8000., 9000.)
    editor.delete_editable_selection(confirm=False)
    assert not editor.configuration.vessels
    created = editor.paste_editable_selection()
    assert created and editor.configuration.vessels[0].initial_state == source.initial_state
    assert editor.configuration.vessels[0].waypoints == source.waypoints


@pytest.mark.parametrize("state", ["running", "paused"])
def test_copy_paste_are_blocked_during_execution_including_pause(editor, state):
    select_vessel(editor)
    editor.copy_editable_selection()
    before = editor.configuration
    editor.set_execution_state(state)
    assert not editor.can_copy_selection and not editor.can_paste_selection
    assert not editor.copy_editable_selection()
    assert not editor.paste_editable_selection()
    assert editor.configuration == before and editor.undo_stack.count() == 0
    editor.set_execution_state("prepared")
    assert editor.can_paste_selection


def test_new_or_open_configuration_clears_internal_clipboard(editor):
    select_vessel(editor)
    editor.copy_editable_selection()
    editor.set_configuration(editor.configuration)
    assert not editor.can_paste_selection


def test_object_clipboard_does_not_overwrite_system_text_clipboard(editor):
    clipboard = QtWidgets.QApplication.clipboard()
    clipboard.setText("Ordinary text")
    select_vessel(editor)
    editor.copy_editable_selection()
    editor.paste_editable_selection()
    assert clipboard.text() == "Ordinary text"


def test_waypoint_paste_preserves_its_data_and_is_reversible(editor):
    original = editor.configuration
    vessel = original.vessels[0]
    point = deepcopy(vessel.waypoints[0])
    editor.set_editable_selection([("waypoint", f"{vessel.truth_id}:0")])
    editor.copy_editable_selection()
    created = editor.paste_editable_selection()
    after = editor.configuration
    assert created == [("waypoint", f"{vessel.truth_id}:2")]
    assert after.vessels[0].waypoints == [*vessel.waypoints, point]
    assert editor.undo_stack.count() == 1
    assert editor.undo() and editor.configuration == original
    assert editor.redo() and editor.configuration == after


def test_waypoint_clipboard_cannot_add_to_a_removed_owner(editor):
    vessel = editor.configuration.vessels[0]
    editor.set_editable_selection([("waypoint", f"{vessel.truth_id}:0")])
    editor.copy_editable_selection()
    editor.set_editable_selection([("vessel", vessel.truth_id)])
    editor.delete_editable_selection(confirm=False)
    before = editor.configuration
    count = editor.undo_stack.count()
    assert not editor.can_paste_selection
    assert not editor.paste_editable_selection()
    assert editor.configuration == before and editor.undo_stack.count() == count


def test_vessel_paste_preserves_recoverable_timed_programme(editor):
    vessel = select_vessel(editor)
    programme = [{"time": 10., "velocity": [2., 3.]}]
    editor._saved_timed_programmes[vessel.truth_id] = deepcopy(programme)
    editor.copy_editable_selection()
    created = editor.paste_editable_selection()[0][1]
    assert editor._saved_timed_programmes[created] == programme
    assert editor.undo() and created not in editor._saved_timed_programmes
    assert editor.redo() and editor._saved_timed_programmes[created] == programme


def test_map_copy_and_paste_shortcuts_create_one_undoable_object(window, qtbot):
    widget = prepared_map(window, qtbot)
    vessel = window.editor.configuration.vessels[0]
    window._editable_selection([("vessel", vessel.truth_id)])
    widget.setFocus()
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert window.editor.can_paste_selection
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_V, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert len(window.editor.configuration.vessels) == 2
    assert window.editor.undo_stack.count() == 1
    window.undo_action.trigger()
    assert len(window.editor.configuration.vessels) == 1
    window.redo_action.trigger()
    assert len(window.editor.configuration.vessels) == 2


@pytest.mark.parametrize("widget_type", [QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit])
def test_native_text_copy_paste_never_pastes_scenario_objects(window, qtbot, widget_type):
    prepared_map(window, qtbot)
    select_vessel(window.editor)
    window.editor.copy_editable_selection()
    before = window.editor.configuration
    index = window.editor.undo_stack.index()
    field = widget_type(window)
    if isinstance(field, QtWidgets.QLineEdit):
        field.setText("Native text")
        text = field.text
    else:
        field.setPlainText("Native text")
        text = field.toPlainText
    field.show()
    field.setFocus()
    field.selectAll()
    qtbot.keyClick(field, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert QtWidgets.QApplication.clipboard().text() == "Native text"
    if isinstance(field, QtWidgets.QLineEdit):
        field.setCursorPosition(len(text()))
    else:
        field.moveCursor(QtGui.QTextCursor.MoveOperation.End)
    qtbot.keyClick(field, QtCore.Qt.Key.Key_V, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert text() == "Native textNative text"
    assert window.editor.configuration == before
    assert window.editor.undo_stack.index() == index


@pytest.mark.parametrize("widget_type", [QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit])
def test_readonly_text_copy_and_paste_do_not_fall_through_to_objects(window, qtbot, widget_type):
    prepared_map(window, qtbot)
    select_vessel(window.editor)
    window.editor.copy_editable_selection()
    before = window.editor.configuration
    field = widget_type(window)
    if isinstance(field, QtWidgets.QLineEdit):
        field.setText("Read only text")
        text = field.text
    else:
        field.setPlainText("Read only text")
        text = field.toPlainText
    field.setReadOnly(True)
    field.show()
    field.setFocus()
    field.selectAll()
    qtbot.keyClick(field, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert QtWidgets.QApplication.clipboard().text() == "Read only text"
    qtbot.keyClick(field, QtCore.Qt.Key.Key_V, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert text() == "Read only text"
    assert window.editor.configuration == before


@pytest.mark.parametrize("widget_type", [QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox])
def test_numeric_field_copy_paste_remains_native(window, qtbot, widget_type):
    prepared_map(window, qtbot)
    select_vessel(window.editor)
    window.editor.copy_editable_selection()
    before = window.editor.configuration
    field = widget_type(window)
    field.setRange(0, 999)
    field.setValue(123)
    field.show()
    field.setFocus()
    field.selectAll()
    expected = field.text()
    qtbot.keyClick(field, QtCore.Qt.Key.Key_C, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert QtWidgets.QApplication.clipboard().text() == expected
    qtbot.keyClick(field, QtCore.Qt.Key.Key_V, QtCore.Qt.KeyboardModifier.ControlModifier)
    assert field.text() == expected
    assert window.editor.configuration == before
