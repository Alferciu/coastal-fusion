"""Second-pass regressions: tool popups, cancellation, real symbols and maps."""
from dataclasses import replace
import json
import math

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.i18n import tr
from tests.maps.test_map_gesture_regressions import scene, widget, pixel, settle


@pytest.mark.parametrize("mode", ["place_vessel_form", "measure", "annotation_line", "editor", "move_sensor"])
def test_tools_clear_old_hover_text_and_disable_automatic_scatter_tips(widget, mode):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.getViewBox().setToolTip("An old observation popup")
    widget.set_interaction_mode(mode)
    assert widget.getViewBox().toolTip() == ""
    assert not widget.automatic_tooltips_enabled
    scatters = [item for key, item in widget._item_pool.items() if key[1] == "scatter_batch" and item.isVisible()]
    assert scatters and all(not item.opts["hoverable"] for item in scatters)
    widget.set_interaction_mode("select")
    assert widget.automatic_tooltips_enabled
    assert all(item.opts["hoverable"] for item in scatters if item.isVisible())


@pytest.mark.parametrize("mode", ["place_vessel_form", "measure", "annotation_line", "move_sensor"])
def test_cancel_ends_all_graphical_tool_modes_and_clears_previews(widget, mode):
    widget.set_interaction_mode(mode)
    widget._measurement_start = {"kind": "point", "point": [100, 200]}
    widget._dragging_object = ("vessel", "previous-session")
    widget.cancel_active_tool()
    assert widget.interaction_mode == "select"
    assert widget.cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    assert widget._measurement_start is widget._dragging_object is None


def test_eoir_explicit_popup_and_qt_help_paths_are_suppressed_during_tools(widget, monkeypatch):
    config, result, frame = scene()
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    sensor.east, sensor.north, sensor.max_range_m = 0, 0, 2000
    result.reports = [replace(result.reports[0], report_id="angular", kind="eoir", source_id=sensor.source_id,
                              values=(math.pi/4,), track_number=None)]
    widget.update_scene(frame, result, config)
    shown = []
    monkeypatch.setattr(QtWidgets.QToolTip, "showText", lambda *args: shown.append(args))
    # A short unassociated ray must still trigger report help in selection mode.
    start, end, hit = next(row for row in widget._segment_hits if row[2] == ("report", "angular"))
    assert math.dist(start, end) > 0
    position = widget.getViewBox().mapViewToScene(QtCore.QPointF((start[0]+end[0])/2, (start[1]+end[1])/2))
    widget._mouse_moved(position)
    assert shown
    for mode in ("measure", "annotation_line", "place_vessel_form"):
        shown.clear()
        widget.set_interaction_mode(mode)
        widget._mouse_moved(position)
        event = QtGui.QHelpEvent(QtCore.QEvent.Type.ToolTip, QtCore.QPoint(10, 10), QtCore.QPoint(10, 10))
        assert widget.eventFilter(widget.viewport(), event)
        assert widget.eventFilter(widget.scene(), QtCore.QEvent(QtCore.QEvent.Type.GraphicsSceneHelp))
        assert shown == []
    widget.cancel_active_tool()
    widget._mouse_moved(position)
    assert shown


def test_uniform_radar_glyph_keeps_rejection_reason_and_exact_report_selection(widget, qtbot):
    config, result, frame = scene()
    for status, label, reason in (("invalid", "Invalid", "Malformed measurement"),
                                  ("invalid_source", "Invalid", "Source does not match registered context"),
                                  ("rejected_out_of_sequence", "Rejected", "Observation older than filter state")):
        report = replace(result.reports[0], report_id=status, status=status, association="", reason=reason,
                          decision_at=5, incorporated_at=None)
        current = replace(result, reports=[report])
        widget.update_scene(frame, current, config)
        assert not widget.items_by_layer.get("observation_states")
        assert widget.items_by_layer["radar"][0].points()[0].symbol() == "+"
        tooltip = widget.items_by_layer["radar"][0].points()[0].data()
        assert tooltip.splitlines() == [f"{config.sensors[0].name} · {tr(label)}",
                                       f"{tr('Observation')} 2 s · {tr('Reception')} 3 s", tr(reason)]
        settle(widget, qtbot)
        east, north = math.cos(report.values[0])*report.values[1], math.sin(report.values[0])*report.values[1]
        with qtbot.waitSignal(widget.report_selected) as selected:
            qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, east, north))
        assert selected.args == [status]
        widget.reset_session()
        assert not widget.items_by_layer.get("observation_states")
    widget.update_scene(frame, result, config)
    assert not widget.items_by_layer.get("observation_states")
    assert all(point.symbol() == "+" for point in widget.items_by_layer["radar"][0].points())


def test_eoir_triangles_are_sensor_or_creation_symbols_never_fictional_measurement_range(widget):
    config, result, frame = scene()
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    report = replace(result.reports[0], report_id="angular", kind="eoir", source_id=sensor.source_id, values=(0.4,))
    widget.update_scene(frame, replace(result, reports=[report]), config)
    assert widget.items_by_layer["eoir"]
    assert not any(hasattr(item, "points") for item in widget.items_by_layer["eoir"])
    sensor_points = widget.items_by_layer["sensors"][0].points()
    assert any(point.symbol() == "t1" and point.pos().x() == sensor.east and point.pos().y() == sensor.north
               for point in sensor_points)


def test_packaged_atlas_keeps_scenario_geometry_unchanged(widget):
    config, result, frame = scene()
    before = config.to_dict()
    widget.update_scene(frame, result, config)
    assert widget.effective_geographic_provider == "iberia"
    assert widget.items_by_layer["coast"]
    assert not hasattr(widget, "_tile_loader")
    widget.set_preferences({"map_style": "muted"})
    assert config.to_dict() == before


def test_repeated_measurement_and_qt_help_events_never_open_tooltip(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(-500, 2500), yRange=(-500, 2000), padding=0)
    for iteration in range(6):
        widget.reset_session()
        widget.update_scene(frame, result, config)
        widget.set_interaction_mode("measure")
        settle(widget, qtbot)
        start, end = pixel(widget, 200, 200), pixel(widget, 800, 500)
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=start)
        qtbot.mouseMove(widget.viewport(), end, delay=15)
        for target in (widget.viewport(), widget._legend, widget._attribution):
            event = QtGui.QHelpEvent(QtCore.QEvent.Type.ToolTip, QtCore.QPoint(10, 10), QtCore.QPoint(10, 10))
            QtCore.QCoreApplication.sendEvent(target, event)
            assert event.isAccepted() and not QtWidgets.QToolTip.isVisible()
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=end)
        assert len(widget.measurements) == 1
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
        assert widget.interaction_mode == "select" and widget.automatic_tooltips_enabled


