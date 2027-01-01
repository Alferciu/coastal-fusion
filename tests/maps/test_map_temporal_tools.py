"""Third stabilization: temporal graphics, explicit reference visibility and tools."""
from dataclasses import replace
from copy import deepcopy
import math

from PySide6 import QtCore
import pytest

from coastal_fusion.domain import ReportRecord, TruthPoint
from coastal_fusion.i18n import tr
from tests.maps.test_map_view import experiment
from tests.maps.test_map_gesture_regressions import widget, pixel, settle


def ray_endpoint(widget):
    return next(line[-1] for (layer, *_), lines in widget._line_batches.items()
                if layer == "eoir" for line in lines)


def test_historical_eoir_ray_reaches_published_track_area_without_rotating(widget):
    config, result = experiment()
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    result.reports = [ReportRecord("angular", source.source_id, "eoir", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=10, decision_at=10,
        status="incorporated", association="attribute_update", track_number="TR001", values=(.3,))]
    result.snapshots[1] = replace(result.snapshots[1], truth=(TruthPoint('different-reference', 10,
        (5000, 0, 5000, 0), 'Small boat', '224000001'),))
    before = result.semantic_fingerprint()
    widget.set_editing_enabled(False)
    widget.set_clock_time(10)
    widget.update_scene(result.snapshots[1], result, config)
    first = ray_endpoint(widget)
    widget.set_reference_visibility(True)
    assert ray_endpoint(widget) == pytest.approx(first)
    widget.set_clock_time(15)
    widget.update_scene(result.snapshots[2], result, config)
    assert ray_endpoint(widget) == pytest.approx(first)
    angle = math.atan2(first[1]-source.north, first[0]-source.east)
    assert angle == pytest.approx(.3)
    east, _, north, _ = result.snapshots[1].tracks[0].state
    projected = (east-source.east)*math.cos(.3)+(north-source.north)*math.sin(.3)
    assert math.dist(first, (source.east, source.north)) == pytest.approx(projected)
    assert result.semantic_fingerprint() == before


def test_eoir_uses_previous_publication_at_fractional_incorporation(widget):
    config, result = experiment()
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    result.reports = [ReportRecord("missing-anchor", source.source_id, "eoir", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=9.4, decision_at=9.4,
        status="incorporated", association="attribute_update", track_number="TR001", values=(.3,))]
    widget.set_editing_enabled(False)
    widget.set_clock_time(15)
    widget.update_scene(result.snapshots[2], result, config)
    east, vx, north, vy = result.snapshots[0].tracks[0].state
    elapsed = 9.4-result.snapshots[0].time
    projected = (east+elapsed*vx-source.east)*math.cos(.3)+(north+elapsed*vy-source.north)*math.sin(.3)
    assert math.dist(ray_endpoint(widget), (source.east, source.north)) == pytest.approx(projected)


def test_eoir_first_associated_publication_requires_a_visible_estimate(widget):
    config, result = experiment()
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    result.snapshots[0] = replace(result.snapshots[0], tracks=())
    report = ReportRecord("not-yet-published", source.source_id, "eoir", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=9.4, decision_at=9.4,
        status="incorporated", association="attribute_update", track_number="TR001", values=(.3,))
    result.reports = [report]
    widget.set_editing_enabled(False)
    widget.update_scene(result.snapshots[0], result, config)
    widget.set_clock_time(9.7)
    assert tr('Direction marker. EO/IR measures azimuth only.') in widget._ray_tooltips[report.report_id]
    widget.update_scene(result.snapshots[1], result, config)
    widget.set_clock_time(10)
    assert tr('The ray is shortened to the estimated track area. EO/IR measures azimuth only.') in widget._ray_tooltips[report.report_id]


def test_explicit_reference_off_overrides_a_stale_truth_layer_and_hides_every_artifact(widget):
    config, result = experiment()
    result.snapshots = [replace(frame, truth=(TruthPoint("vessel-1", frame.time,
        (1000+frame.time, 2, 500, 1), "Small boat", "224000001"),)) for frame in result.snapshots]
    before = result.semantic_fingerprint()
    widget.set_editing_enabled(False)
    widget.set_preferences({"layers": {"truth": True}, "evaluation_mode": True})
    widget.update_scene(result.snapshots[2], result, config)
    widget.set_reference_visibility(False)
    assert not widget.items_by_layer.get("truth")
    assert not widget.items_by_layer.get("truth_history")
    assert not any(hit[1][0] == "vessel" for hit in widget._hits)
    widget.set_reference_visibility(True)
    assert widget.items_by_layer["truth"] and not widget.items_by_layer.get("truth_history")
    widget.set_reference_visibility(False)
    assert not any(item.isVisible() for (layer, *_), item in widget._item_pool.items()
                   if layer in {"truth", "truth_history"})
    assert result.semantic_fingerprint() == before


def test_custom_simulated_vessel_name_is_the_primary_label(widget):
    config, _ = experiment()
    config.vessels[0].display_name = "Aurora"
    widget.set_display_aliases(True)
    widget.set_simulator_context(True)
    widget.set_editing_enabled(True)
    widget.update_scene(None, None, config)
    labels = [item.toPlainText() for item in widget.items_by_layer["truth"] if hasattr(item, "toPlainText")]
    assert labels == ["Aurora"]
    config.vessels[0].display_name = ""
    widget.refresh()
    labels = [item.toPlainText() for item in widget.items_by_layer["truth"] if hasattr(item, "toPlainText")]
    assert labels == ["SV001"]


@pytest.mark.parametrize("kind", ["line", "polygon"])
def test_short_right_click_finishes_an_annotation_without_panning(widget, qtbot, kind):
    widget.set_editing_enabled(True)
    widget.set_interaction_mode("annotation_"+kind)
    widget.set_annotation_preview(kind, [(100, 100), (500, 100), (500, 500)])
    settle(widget, qtbot)
    previous = widget.getViewBox().viewRange()
    with qtbot.waitSignal(widget.annotation_finish_requested, timeout=300):
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=pixel(widget, 300, 300))
    assert widget._picker is None and widget.getViewBox().viewRange() == previous


def test_preview_does_not_follow_the_pointer_outside_the_plot(widget):
    widget.set_interaction_mode("annotation_polygon")
    widget.set_annotation_preview("polygon", [(100, 100)], (300, 300))
    moved = []
    widget.annotation_cursor_moved.connect(lambda *point: moved.append(point))
    area = widget.getViewBox().sceneBoundingRect()
    widget._mouse_moved(QtCore.QPointF(area.right()+500, area.bottom()+500))
    assert moved == []


def test_operational_sensor_selection_has_a_distinct_inspector_signal(widget, qtbot):
    config, result = experiment()
    widget.set_editing_enabled(False)
    widget.update_scene(result.snapshots[1], result, config)
    selected = []
    widget.sensor_selected.connect(selected.append)
    widget.choose_object("sensor", config.sensors[0].source_id)
    assert selected == [config.sensors[0].source_id]
    assert widget.selected_track is None and widget.selected_report is None


def test_two_camera_historical_rays_remain_fixed_through_zoom_and_replay(widget):
    config, result = experiment()
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    second = deepcopy(source)
    second.node_id, second.east, second.north = "3d537c4b-59a1-4db9-9281-4ea44fc5a399", 600, 300
    config.sensors.append(second)
    result.reports = [ReportRecord("angular-"+str(index), sensor.source_id, "eoir", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=10, decision_at=10,
        status="incorporated", association="attribute_update", track_number="TR001", values=(angle,))
        for index, (sensor, angle) in enumerate(((source, .3), (second, .5)))]
    widget.set_editing_enabled(False)
    widget.set_clock_time(10)
    widget.update_scene(result.snapshots[1], result, config)

    def geometry():
        return {hit[1]: (start, end) for start, end, hit in widget._segment_hits if hit[0] == "report"}

    first = geometry()
    widget.set_clock_time(15)
    widget.update_scene(result.snapshots[2], result, config)
    assert geometry() == first
    widget.setRange(xRange=(-200, 2000), yRange=(-100, 1500), padding=0)
    widget.refresh()
    assert geometry() == first
    widget.set_clock_time(10)
    widget.update_scene(result.snapshots[1], result, config)
    assert geometry() == first


def test_reference_markers_and_drop_marks_stay_in_the_current_execution(widget):
    config, result = experiment()
    first, second, third = result.snapshots
    result.snapshots = [
        replace(first, execution_id="first", truth=(TruthPoint("vessel-1", 5, (100, 2, 100, 1), "Small boat", "224000001", "first"),)),
        replace(second, execution_id="first", truth=(TruthPoint("vessel-1", 10, (200, 2, 100, 1), "Small boat", "224000001", "first"),)),
        replace(third, tracks=(), execution_id="second", truth=(TruthPoint("vessel-1", 15, (1000, 2, 1000, 1), "Small boat", "224000001", "second"),)),
    ]
    widget.set_editing_enabled(False)
    widget.set_reference_visibility(True)
    widget.set_track_status_policy()
    widget.set_clock_time(10)
    widget.update_scene(result.snapshots[1], result, config, 1)
    assert [point[:2] for point in widget._point_batches["truth"]] == [(200, 100)]
    assert not widget.items_by_layer.get("truth_history")
    widget.set_clock_time(15)
    widget.update_scene(result.snapshots[2], result, config, 2)
    assert [point[:2] for point in widget._point_batches["truth"]] == [(1000, 1000)]
    assert not widget.items_by_layer.get("truth_history")
    assert not widget.dropped_track_marks()


def test_automatic_track_labels_fit_a_compact_map_after_resize_and_pan(widget, qtbot):
    config, result = experiment()
    widget.set_editing_enabled(False)
    widget.resize(1000, 295)
    widget.setRange(xRange=(0, 2500), yRange=(0, 600), padding=0)
    settle(widget, qtbot)
    for width, height, shift in ((1000, 295, 0), (720, 295, 500), (1100, 400, -300)):
        widget.resize(width, height)
        widget.setRange(xRange=(shift, 2500+shift), yRange=(0, 600), padding=0)
        settle(widget, qtbot)
        view = widget.getViewBox()
        area = view.sceneBoundingRect()
        for scene_point in (QtCore.QPointF(area.right()-8, area.top()+8),
                            QtCore.QPointF(area.left()+8, area.bottom()-8)):
            point = view.mapSceneToView(scene_point)
            old = result.snapshots[1]
            track = replace(old.tracks[0], number="TR001", state=(point.x(), 2, point.y(), 1))
            frame = replace(old, tracks=(track,))
            widget.update_scene(frame, result, config, 1)
            settle(widget, qtbot)
            labels = [item for item in widget.items_by_layer["labels"] if hasattr(item, "number")]
            assert len(labels) == 1
            assert view.sceneBoundingRect().contains(labels[0].sceneBoundingRect())


def test_a_manual_label_offset_is_not_clamped_by_automatic_viewport_placement(widget, qtbot):
    config, result = experiment()
    widget.resize(1000, 295)
    widget.setRange(xRange=(0, 2500), yRange=(0, 600), padding=0)
    settle(widget, qtbot)
    view = widget.getViewBox()
    area = view.sceneBoundingRect()
    point = view.mapSceneToView(QtCore.QPointF(area.right()-8, area.top()+8))
    old = result.snapshots[1]
    frame = replace(old, tracks=(replace(old.tracks[0], number="TR001", state=(point.x(), 2, point.y(), 1)),))
    manual = [16, -40]
    widget.set_preferences({"label_offsets": {"TR001": manual}})
    widget.update_scene(frame, result, config, 1)
    settle(widget, qtbot)
    label = next(item for item in widget.items_by_layer["labels"] if hasattr(item, "number"))
    scene_anchor = view.mapViewToScene(point)
    scene_label = view.mapViewToScene(label.pos())
    assert (scene_label.x()-scene_anchor.x(), scene_label.y()-scene_anchor.y()) == pytest.approx(manual)
    assert widget.preferences["label_offsets"]["TR001"] == manual
