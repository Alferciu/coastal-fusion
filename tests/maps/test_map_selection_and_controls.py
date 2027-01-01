"""Local map UI revision: selection, effective cursors and graphical tools."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
import pytest

from tests.maps.test_map_gesture_regressions import scene, widget, pixel, settle


def test_escape_recovers_effective_viewport_and_viewbox_cursor(widget, qtbot):
    for _ in range(6):
        widget.set_interaction_mode("place_vessel_form")
        widget.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor)
        widget.getViewBox().setCursor(QtCore.Qt.CursorShape.CrossCursor)
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
        assert widget.cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
        assert widget.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
        assert widget.getViewBox().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor


def test_click_current_track_ignores_hundreds_of_historical_reports(widget, qtbot):
    config, result, frame = scene()
    report = result.reports[0]
    result.reports = [replace(report, report_id=f"old-{index}", observed_at=8+index/10000,
        received_at=8+index/10000, values=(0.5, 1250)) for index in range(1200)]
    frame = replace(frame, tracks=(replace(frame.tracks[0], state=(1096.9782, 2, 599.2819, 1)),))
    widget.set_preferences({"observation_history_count": 2000})
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 1096.9782, 599.2819))
    assert widget.selected_track == "TR001" and widget._picker is None


def test_measurement_line_select_delete_does_not_remove_other_objects(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    identifier = widget.add_measurement({"kind": "point", "point": [100, 100]},
                                        {"kind": "point", "point": [1200, 100]})
    settle(widget, qtbot)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 350, 100))
    assert widget.selected_measurement == identifier
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Delete)
    assert not widget.measurements
    assert frame.tracks and config.sensors and config.vessels


def test_fixed_atlas_has_no_network_tile_runtime(widget):
    config, result, frame = scene()
    config.map_settings = {"kind": "iberia"}
    widget.update_scene(frame, result, config)
    assert not hasattr(widget, "_tile_loader")
    assert widget.effective_geographic_provider == "iberia"
    assert widget.items_by_layer["coast"] and not widget.items_by_layer.get("cartography")


def test_effective_graphics_cursor_and_normal_drag_cursor_are_restored(widget):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    label = next(item for item in widget.items_by_layer["labels"] if hasattr(item, "number"))
    assert label.cursor().shape() == QtCore.Qt.CursorShape.SizeAllCursor
    widget.set_interaction_mode("annotation_line")
    assert label.cursor().shape() == QtCore.Qt.CursorShape.CrossCursor
    widget.cancel_active_tool()
    assert label.cursor().shape() == QtCore.Qt.CursorShape.SizeAllCursor
    widget.getViewBox().setCursor(QtCore.Qt.CursorShape.CrossCursor)
    widget.set_interaction_mode("select")
    assert widget.getViewBox().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor


def test_exact_current_observation_beats_track_six_pixels_away(widget, qtbot):
    config, result, frame = scene()
    result.reports = [replace(result.reports[-1], report_id="current-observation", values=(0, 1000))]
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    view = widget.getViewBox()
    offset = view.mapSceneToView(view.mapViewToScene(QtCore.QPointF(1000, 0))+QtCore.QPointF(6, 0))
    frame = replace(frame, tracks=(replace(frame.tracks[0], state=(offset.x(), 2, offset.y(), 1)),))
    widget.update_scene(frame, result, config)
    with qtbot.waitSignal(widget.report_selected) as selected:
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 1000, 0))
    assert selected.args == ["current-observation"] and widget._picker is None


def test_overlapping_current_track_picker_is_bounded(widget, qtbot):
    config, result, frame = scene()
    frame = replace(frame, tracks=tuple(replace(frame.tracks[0], number=f"T{index:03d}") for index in range(30)))
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 1100, 600))
    assert widget._picker is not None
    assert len(widget._picker.actions()) <= 9
    assert sum(action.isEnabled() for action in widget._picker.actions()) == 8
    widget._picker.close()


def test_measurement_label_and_context_delete_are_specific_to_the_measurement(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    identifier = widget.add_measurement({"kind": "point", "point": [100, 100]},
                                        {"kind": "point", "point": [1200, 100]})
    label = next(item for item in widget.items_by_layer["measurements"] if hasattr(item, "toPlainText"))
    settle(widget, qtbot)
    center = widget.mapFromScene(label.sceneBoundingRect().center())
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=center)
    assert widget.selected_measurement == identifier
    point = widget.getViewBox().mapViewToScene(QtCore.QPointF(350, 100))
    widget._context_menu(point)
    action = next(action for action in widget._picker.actions() if action.text().endswith(identifier))
    action.trigger()
    widget._picker.close()
    assert not widget.measurements and config.sensors and config.vessels and frame.tracks


def test_annotation_previews_line_polygon_circle_and_keyboard_controls(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    before = config.to_dict()
    widget.set_interaction_mode("annotation_line")
    widget.set_annotation_preview("line", [[100, 100]], [400, 300])
    assert widget.items_by_layer["annotation_preview"]
    line = next(item for item in widget.items_by_layer["annotation_preview"] if hasattr(item, "xData"))
    assert list(line.xData) == [100, 400]
    widget.set_annotation_preview("polygon", [[100, 100], [500, 100]], [350, 400])
    assert any(hasattr(item, "path") for item in widget.items_by_layer["annotation_preview"])
    widget.set_preferences({"distance_unit": "m"})
    widget.set_annotation_preview("circle", [[300, 300]], [600, 700], 500)
    labels = [item.toPlainText() for item in widget.items_by_layer["annotation_preview"] if hasattr(item, "toPlainText")]
    assert any("500" in label and "m" in label for label in labels)
    with qtbot.waitSignal(widget.annotation_finish_requested):
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Return)
    with qtbot.waitSignal(widget.annotation_cancel_requested):
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
    assert widget._annotation_preview is None and widget.interaction_mode == "select"
    assert not widget.items_by_layer.get("annotation_preview")
    assert config.to_dict() == before


def test_circle_annotation_select_delete_is_guarded_by_editor_mode(widget, qtbot):
    config, result, frame = scene()
    config.annotations = [{"id": "circle-1", "kind": "circle", "points": [[1700, 1200]],
                           "radius_m": 300, "label": "Area", "color": "#cccccc"}]
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 1800, 1200))
    assert widget.selected_annotation == "circle-1"
    deleted = []
    widget.annotation_delete_requested.connect(deleted.append)
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Delete)
    assert deleted == []
    widget.set_editing_enabled(True)
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Delete)
    assert deleted == ["circle-1"]
    # The controller owns the configuration transaction; the map emits a request.
    assert config.annotations[0]["radius_m"] == 300


def test_camera_state_restores_user_view_after_session_reset(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(-1300, 700), yRange=(400, 1800), padding=0)
    settle(widget, qtbot)
    saved = widget.camera_state()
    widget.reset_session()
    widget.update_scene(frame, result, config)
    widget.auto_fit()
    widget.restore_camera(saved)
    for actual, expected in zip(widget.getViewBox().viewRange(), saved["range"]):
        assert actual == pytest.approx(expected)


def test_completed_tools_restore_neutral_cursor_and_cancel_signal_is_not_duplicated(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.set_interaction_mode("measure")
    settle(widget, qtbot)
    point = pixel(widget, 400, 300)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=point)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=point)
    qtbot.wait(1)
    assert widget.interaction_mode == "select"
    assert widget.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    widget.set_interaction_mode("annotation_circle")
    widget.set_annotation_preview("circle", [[400, 300]], [700, 300], 300)
    canceled = []
    widget.annotation_cancel_requested.connect(lambda: canceled.append(True))
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
    assert canceled == [True]
    widget.set_interaction_mode("editor")
    assert widget.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor


def test_camera_preserves_center_and_scale_after_changed_viewport_geometry(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(-1300, 700), yRange=(400, 1800), padding=0)
    settle(widget, qtbot)
    saved = widget.camera_state()
    widget.resize(680, 520)
    settle(widget, qtbot)
    widget.restore_camera(saved)
    qtbot.waitUntil(lambda: widget._pending_camera is None)
    current = widget.camera_state()
    assert current["center"] == pytest.approx(saved["center"])
    assert current["meters_per_pixel"] == pytest.approx(saved["meters_per_pixel"])
    assert current["range"] != saved["range"]
    assert not widget._camera_restore_timer.isActive()
    # An explicit camera command wins over deferred layout settling.
    widget.restore_camera(saved)
    widget.auto_fit()
    assert widget._pending_camera is None
    widget.restore_camera(saved)
    widget.getViewBox().sigRangeChangedManually.emit([True, True])
    assert widget._pending_camera is None and not widget._camera_restore_timer.isActive()
    widget.restore_camera(saved)
    widget.reset_session()
    assert widget._pending_camera is None and not widget._camera_restore_timer.isActive()
    widget.restore_camera(saved)
    widget.close()
    assert not widget._camera_restore_timer.isActive()
