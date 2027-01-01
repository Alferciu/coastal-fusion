"""Second stabilization: complete native Qt press/move/release gestures."""
from dataclasses import replace
import math

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord, RunResult
from tests.maps.test_map_gesture_regressions import scene, widget, pixel, settle
from tests.desktop.test_workspace_tools import product


def mouse_drag(view, qtbot, button, start, end, modifiers=QtCore.Qt.KeyboardModifier.NoModifier):
    """Send actual viewport events, retaining the held button on every move."""
    qtbot.mousePress(view.viewport(), button, stateKey=modifiers, pos=start)
    for fraction in (.15, .5, 1):
        position = start + (end-start)*fraction
        local = QtCore.QPointF(position)
        event = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, local,
            QtCore.QPointF(view.viewport().mapToGlobal(position)),
            QtCore.Qt.MouseButton.NoButton, button, modifiers)
        QtWidgets.QApplication.sendEvent(view.viewport(), event)
        QtWidgets.QApplication.processEvents()
    qtbot.mouseRelease(view.viewport(), button, stateKey=modifiers, pos=end)


def editable_scene(widget, qtbot):
    config = ScenarioConfig()
    config.sensors[0].east, config.sensors[0].north = 0, 0
    config.sensors[1].east, config.sensors[1].north = 300, 200
    config.sensors[2].east, config.sensors[2].north = 600, 400
    config.vessels[0].initial_state = [900, 0, 600, 0]
    config.annotations = [{"id": "point", "kind": "point", "points": [[1200, 800]], "label": "Point"}]
    widget.set_simulator_context(True)
    widget.update_scene(None, None, config)
    widget.set_editing_enabled(True)
    widget.setRange(xRange=(-800, 2200), yRange=(-600, 1600), padding=0)
    settle(widget, qtbot)
    return config


def test_first_rectangle_selects_all_editable_objects_then_ctrl_click_toggles(widget, qtbot):
    config = editable_scene(widget, qtbot)
    # No preparatory click or mouse move: the very first gesture is a rectangle.
    mouse_drag(widget, qtbot, QtCore.Qt.MouseButton.LeftButton,
               pixel(widget, -150, -150), pixel(widget, 1350, 950))
    expected = {("sensor", sensor.source_id) for sensor in config.sensors}
    expected |= {("vessel", config.vessels[0].truth_id), ("annotation", "point")}
    assert expected <= set(widget._editable_selection)
    first = config.sensors[0]
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.ControlModifier, pos=pixel(widget, first.east, first.north))
    assert ("sensor", first.source_id) not in widget._editable_selection
    assert expected-{("sensor", first.source_id)} <= set(widget._editable_selection)


def test_integrated_first_rectangle_survives_inspector_selection_feedback(product, qtbot):
    """The real editor's row-change feedback must not collapse group selection."""
    config = ScenarioConfig()
    for sensor, position in zip(config.sensors, ((0, 0), (300, 200), (600, 400))):
        sensor.east, sensor.north = position
    config.vessels[0].initial_state = [900, 0, 600, 0]
    config.annotations = [{"id": "native-point", "kind": "point", "points": [[1200, 800]], "label": "Point"}]
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.spaces.setCurrentIndex(1)
    product.refresh()
    view = product.sim_map
    view.setRange(xRange=(-800, 2200), yRange=(-600, 1600), padding=0)
    settle(view, qtbot)
    requested, published = [], []
    product.editor.selection_requested.connect(lambda *args: requested.append(args))
    view.editable_selection_changed.connect(lambda values: published.append(list(values)))
    mouse_drag(view, qtbot, QtCore.Qt.MouseButton.LeftButton,
               pixel(view, -150, -150), pixel(view, 1350, 950))
    expected = {("sensor", sensor.source_id) for sensor in config.sensors}
    expected |= {("vessel", config.vessels[0].truth_id), ("annotation", "native-point")}
    # The map has selected the full rectangle before inspector callbacks run.
    assert expected <= set(published[0])
    assert expected <= set(view._editable_selection), {"map": view._editable_selection, "inspector_signals": requested}
    assert expected <= set(product.editor._editable_selection)
    first = config.sensors[0]
    qtbot.mouseClick(view.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.ControlModifier, pos=pixel(view, first.east, first.north))
    assert set(view._editable_selection) == expected-{("sensor", first.source_id)}
    # A deliberate selection from an editor list must still replace the group.
    other = config.sensors[1]
    product.editor.select_object("sensor", other.source_id)
    assert view._editable_selection == [("sensor", other.source_id)]


def test_alt_click_orients_one_selected_eoir_from_north_and_is_edit_only(widget, qtbot):
    config = editable_scene(widget, qtbot)
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    widget.set_editable_selection([("sensor", sensor.source_id)])
    requested = []
    widget.sensor_orientation_requested.connect(lambda *args: requested.append(args))
    before = config.to_dict()
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.AltModifier,
        pos=pixel(widget, sensor.east+500, sensor.north))
    assert len(requested) == 1 and requested[0][0] == sensor.source_id
    assert requested[0][1] == pytest.approx(90, abs=.6)
    assert config.to_dict() == before
    assert widget.items_by_layer.get("sensor_orientation")
    # Alt on an editable symbol does not repurpose that click as orientation.
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.AltModifier, pos=pixel(widget, sensor.east, sensor.north))
    assert len(requested) == 1
    widget.set_editing_enabled(False)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.AltModifier,
        pos=pixel(widget, sensor.east+500, sensor.north))
    assert len(requested) == 1


def test_right_drag_pans_without_zoom_or_runtime_orders(widget, qtbot):
    config, result, frame = scene()
    widget.set_simulator_context(True)
    widget.set_editing_enabled(False)
    widget.update_scene(frame, result, config)
    widget.set_live_truth(frame.truth)
    widget.set_interaction_mode("select")
    settle(widget, qtbot)
    before = widget.getViewBox().viewRange()
    start = pixel(widget, 1700, 900)
    mouse_drag(widget, qtbot, QtCore.Qt.MouseButton.RightButton, start, start+QtCore.QPoint(90, 55))
    after = widget.getViewBox().viewRange()
    assert [axis[1]-axis[0] for axis in after] == pytest.approx([axis[1]-axis[0] for axis in before])
    assert after != before and widget._picker is None
    assert not hasattr(widget, "live_target_requested")
    assert not widget.items_by_layer.get("edit_handles")


def test_hidden_source_hides_selected_report_and_all_related_graphics(widget, qtbot):
    config = editable_scene(widget, qtbot)
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    report = ReportRecord("selected-ray", sensor.source_id, "eoir", 0, 0, 0,
        sent_at=0, received_at=0, status="pending_fusion", values=(.2,))
    result = RunResult("layers", config.to_dict(), reports=[report])
    widget.update_scene(None, result, config)
    widget.set_clock_time(1)
    widget.set_selected_report(report.report_id)
    widget.set_editable_selection([("sensor", sensor.source_id)])
    widget.set_preferences({"layers": {"coverage": True}})
    old = set(widget.items_by_layer["eoir"]+widget.items_by_layer["selected_report"])
    for _ in range(5):
        widget.set_preferences({"layers": {"eoir": False}})
        assert not widget.items_by_layer.get("eoir")
        assert not widget.items_by_layer.get("selected_report")
        assert not widget.items_by_layer.get("sensor_orientation")
        assert all(not item.isVisible() for item in old)
        sensor_points = widget.items_by_layer["sensors"][0].points()
        assert all(point.symbol() != "t1" for point in sensor_points)
        widget.set_preferences({"layers": {"eoir": True}})
        assert widget.items_by_layer.get("eoir")
    widget.set_preferences({"layers": {"sensors": False, "coverage": True}})
    assert not widget.items_by_layer.get("sensors")
    assert not widget.items_by_layer.get("coverage")
    assert not widget.items_by_layer.get("sensor_orientation")


def test_unassociated_rays_are_selectable_direction_markers_without_changing_reports(widget):
    config, result, frame = scene()
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    sensor.max_range_m = 250000
    result.reports = [ReportRecord(f"ray-{i}", sensor.source_id, "eoir", i, i, 0,
        sent_at=i, received_at=i, status="pending_fusion", values=(.3+i/100,)) for i in range(10)]
    before = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    lines = [line for (layer, *_), lines in widget._line_batches.items() if layer == "eoir" for line in lines]
    assert len(lines) == 5
    angles = []
    view = widget.getViewBox()
    for start, end in lines:
        assert start == (sensor.east, sensor.north)
        a, b = (view.mapViewToScene(QtCore.QPointF(*point)) for point in (start, end))
        assert math.hypot(b.x()-a.x(), b.y()-a.y()) == pytest.approx(38.0)
        angles.append(round(math.atan2(end[1]-start[1], end[0]-start[0]), 8))
    assert len(set(angles)) == len(lines)
    assert set(angles) <= {round(report.values[0], 8) for report in result.reports}
    assert result.semantic_fingerprint() == before and len(result.reports) == 10


def test_track_label_selects_exact_owner_even_when_tracks_overlap_and_slot_is_reused(widget, qtbot):
    config, result, frame = scene()
    second = replace(frame.tracks[0], number="T002")
    frame = replace(frame, tracks=(frame.tracks[0], second))
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    labels = [item for item in widget.items_by_layer["labels"] if hasattr(item, "number")]
    chosen = next(item for item in labels if item.number == "T002")
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        pos=widget.mapFromScene(chosen.sceneBoundingRect().center()))
    assert widget.selected_track == "T002" and widget._picker is None
    frame = replace(frame, tracks=(replace(frame.tracks[0], number="T099"),))
    widget.update_scene(frame, result, config)
    label = next(item for item in widget.items_by_layer["labels"] if hasattr(item, "number"))
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        pos=widget.mapFromScene(label.sceneBoundingRect().center()))
    assert widget.selected_track == "T099" and widget._picker is None


def test_grid_visibility_is_direct_and_independent_of_axes(widget, qtbot):
    config = editable_scene(widget, qtbot)
    widget.set_preferences({'coordinate_format': 'ENU'})
    for enabled in (False, True, False, True):
        widget.set_preferences({"layers": {"grid": enabled}})
        assert bool(widget.getAxis("bottom").grid) == enabled
        assert bool(widget.getAxis("left").grid) == enabled
        assert widget.getAxis("bottom").isVisible() and widget.getAxis("left").isVisible()
        widget.update_scene(None, None, config)
        assert bool(widget.getAxis("bottom").grid) == enabled


def test_orientation_gesture_and_numeric_form_persist_fov_and_range(widget, qtbot):
    from coastal_fusion.scenario_editor import ScenarioEditor
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    config = editable_scene(widget, qtbot)
    editor.set_configuration(config)
    source = next(sensor for sensor in editor.configuration.sensors if sensor.kind == "eoir")
    index = editor.configuration.sensors.index(source)
    editor.sensor_list.setCurrentRow(index)
    fov, maximum = source.fov_deg, source.max_range_m
    widget.update_scene(None, None, editor.configuration)
    widget.set_editable_selection([("sensor", source.source_id)])
    widget.sensor_orientation_requested.connect(editor.set_sensor_orientation)
    editor.config_changed.connect(lambda updated: widget.update_scene(None, None, updated))
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
        stateKey=QtCore.Qt.KeyboardModifier.AltModifier, pos=pixel(widget, source.east-500, source.north))
    assert editor.configuration.sensors[index].heading_deg == pytest.approx(270, abs=.6)
    editor.sensor_fields["heading_deg"].setValue(274.25)
    assert editor.configuration.sensors[index].heading_deg == pytest.approx(274.25)
    restored = ScenarioConfig.from_dict(editor.configuration.to_dict())
    saved = next(sensor for sensor in restored.sensors if sensor.source_id == source.source_id)
    assert (saved.heading_deg, saved.fov_deg, saved.max_range_m) == (274.25, fov, maximum)
    assert widget.items_by_layer.get("sensor_orientation")
    editor.close()


def test_cached_report_tooltip_follows_received_decision_source_name_and_language(widget):
    from coastal_fusion.i18n import set_language, tr
    config, result, frame = scene()
    report = result.reports[-1]
    radar = config.sensors[0]
    bearing, distance = report.values
    position = QtCore.QPointF(radar.east + distance * math.cos(bearing),
                              radar.north + distance * math.sin(bearing))

    def tooltip_at_report():
        return next(point.data() for point in widget.items_by_layer["radar"][0].points() if point.pos() == position)

    widget.update_scene(frame, result, config)
    before = result.semantic_fingerprint()
    initial = tooltip_at_report()
    assert tr("Confirmed") in initial
    assert f"{tr('Observation')} 8 s · {tr('Reception')} 9 s" in initial
    assert f"{tr('Incorporation')} 10 s" in initial
    widget.set_clock_time(10.1)
    report = replace(report, status="invalid", association="", reason="Malformed measurement",
                     decision_at=10, incorporated_at=None)
    widget.note_report_updates([report])
    radar.name = "Renamed source"
    set_language("en_GB", persist=False)
    widget.refresh()
    current = tooltip_at_report()
    assert current.splitlines() == ["Renamed source · Invalid", "Observation 8 s · Reception 9 s",
                                    "Malformed measurement"]
    assert report.report_id not in current
    assert result.semantic_fingerprint() == before
    widget.reset_session()
    assert widget._report_tooltip_cache == {}


def test_recorded_reference_remains_visible_at_exact_estimated_position(widget):
    config, result, frame = scene()
    coincident = replace(frame.truth[0], state=frame.tracks[0].state)
    frame = replace(frame, truth=(coincident,))
    result.snapshots = [frame]
    before = result.semantic_fingerprint()
    widget.set_editing_enabled(False)
    widget.update_scene(frame, result, config)
    widget.set_preferences({"evaluation_mode": True})
    reference = next(item for item in widget.items_by_layer["truth"] if hasattr(item, "points"))
    estimate = widget.items_by_layer["confirmed"][0]
    marker = reference.points()[0]
    assert reference.zValue() > estimate.zValue()
    assert marker.brush().color().alpha() == 0
    assert marker.size() > estimate.points()[0].size()
    assert marker.pos() == estimate.points()[0].pos()
    labels = [item.toPlainText() for item in widget.items_by_layer["truth"] if hasattr(item, "toPlainText")]
    assert labels == [widget.display_vessel_identifier(coincident.truth_id)]
    assert not any(label.startswith(("SIM ", "EDIT ")) for label in labels)
    assert result.semantic_fingerprint() == before


def test_auto_track_labels_avoid_translucent_map_legend_and_keep_opaque_text(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    panel = widget.mapToScene(widget._legend.geometry()).boundingRect()
    # This is an intentional worst case: anchor several tracks under the legend.
    position = widget.getViewBox().mapSceneToView(panel.center())
    tracks = tuple(replace(frame.tracks[0], number=f"TR{index+1:03d}",
        state=(position.x()+index*5, 2, position.y(), 1)) for index in range(6))
    frame = replace(frame, tracks=tracks)
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    panel = widget.mapToScene(widget._legend.geometry()).boundingRect()
    labels = [item for item in widget.items_by_layer["labels"] if hasattr(item, "number")]
    assert len(labels) == 6
    assert all(not panel.intersects(label.sceneBoundingRect()) for label in labels)
    assert all(label.textItem.defaultTextColor().alpha() == 255 for label in labels)
    assert all(label.textItem.defaultTextColor() == QtGui.QColor("#63dfbd") for label in labels)
    # A wide map must not give a compact legend an empty 680-pixel dark panel.
    assert widget._legend.width() <= 430
    assert widget._legend.height() == widget._legend.sizeHint().height()

