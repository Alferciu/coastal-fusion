"""Regression sequences for reported map/session defects, with native Qt gestures."""

from copy import deepcopy
from dataclasses import replace
import math

from PySide6 import QtCore, QtGui
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, RunResult, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.i18n import tr
from coastal_fusion.map_view import MapWidget




def scene():
    config = ScenarioConfig()
    truth = TruthPoint("vessel-1", 10, (1200, 2, 700, 1), "Small boat", "224000001")
    covariance = tuple(tuple(float(i == j) for j in range(4)) for i in range(4))
    track = TrackSnapshot("TR001", True, "confirmed", 10, (1100, 2, 600, 1), covariance,
                          9, 10, 3, (config.sensors[0].source_id,), 0)
    frame = Snapshot(10, (track,), (truth,), MetricPoint(10, 0, 0, 0, 0, 0, 1, 0), 10)
    radar = ReportRecord("radar-old", config.sensors[0].source_id, "radar", 2, 2, 0,
        sent_at=2, received_at=3, incorporated_at=5, decision_at=5, status="incorporated",
        association="confirmed_update", track_number="TR001", values=(0.3, 1000))
    recent = replace(radar, report_id="radar-new", observed_at=8, received_at=9,
                     incorporated_at=10, decision_at=10, values=(0.6, 1200))
    result = RunResult("stabilization-map", config.to_dict(), snapshots=[frame], reports=[radar, recent])
    return config, result, frame


@pytest.fixture
def widget(qtbot):
    current = MapWidget()
    current.set_preferences({})
    current.resize(1040, 740)
    qtbot.addWidget(current)
    with qtbot.waitExposed(current):
        current.show()
    yield current
    current.close()


def pixel(widget, east, north):
    return widget.mapFromScene(widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def settle(widget, qtbot):
    previous = [None]

    def stable():
        view = widget.getViewBox()
        geometry = (tuple(tuple(values) for values in view.viewRange()), view.sceneBoundingRect())
        done = geometry == previous[0] and not widget._presentation_timer.isActive()
        previous[0] = geometry
        return done

    qtbot.waitUntil(stable)


def test_guide_and_selection_modes_do_not_hide_recorded_truth(widget):
    config, result, frame = scene()
    before = result.semantic_fingerprint()
    widget.set_preferences({"evaluation_mode": True})
    widget.update_scene(frame, result, config)
    for mode in ("select", "annotation_line", "measure", "select") * 4:
        widget.set_interaction_mode(mode)
        widget.set_selected_track("TR001")
        assert widget.items_by_layer["truth"]
        assert any(hit == ("vessel", "vessel-1") for _, hit in widget._hits)
    assert result.semantic_fingerprint() == before


def test_truth_feed_presence_is_independent_of_tool_mode_and_empty_feed_is_real(widget):
    config, result, frame = scene()
    widget.set_preferences({"layers": {"truth": True}})
    widget.update_scene(frame, result, config)
    live = replace(frame.truth[0], state=(1600, 2, 900, 1))
    widget.set_live_truth((live,))
    for mode in ("select", "annotation_line", "measure", "select"):
        widget.set_interaction_mode(mode)
        assert ((1600, 900), ("vessel", "vessel-1")) in widget._hits
    widget.set_live_truth(())
    assert not widget.items_by_layer.get("truth")
    widget.set_live_truth(None)
    assert ((1200, 700), ("vessel", "vessel-1")) in widget._hits


def test_truth_visibility_does_not_change_sensor_data_or_object_existence(widget):
    config, result, frame = scene()
    before = deepcopy(result.to_dict())
    widget.update_scene(frame, result, config)
    widget.set_live_truth(frame.truth)
    for _ in range(4):
        widget.set_preferences({"evaluation_mode": True})
        assert widget.items_by_layer["truth"] and not widget.items_by_layer.get("edit_handles")
        widget.set_preferences({"evaluation_mode": False, "layers": {"truth": False}})
        assert not widget.items_by_layer.get("truth")
        assert not widget.items_by_layer.get("edit_handles")
        assert widget.items_by_layer["radar"] and widget.items_by_layer["confirmed"]
        assert widget.live_truth == frame.truth
    assert result.to_dict() == before


def test_eoir_is_selectable_ray_without_a_fictitious_range_point(widget, qtbot):
    config, result, frame = scene()
    sensor = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    sensor.east, sensor.north, sensor.max_range_m = 0, 0, 1600
    report = replace(result.reports[0], report_id="eoir-ray", source_id=sensor.source_id,
                     kind="eoir", values=(math.pi / 4,), classification="Small boat", track_number=None)
    result.reports = [report]
    before = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    assert widget.items_by_layer["eoir"]
    assert all(not hasattr(item, "points") for item in widget.items_by_layer["eoir"])
    assert not any(hit == ("report", "eoir-ray") for _, hit in widget._hits)
    assert widget._segment_hits[0][2] == ("report", "eoir-ray")
    # Without association the glyph indicates direction in screen space.
    start, end, _ = widget._segment_hits[0]
    assert start == (0, 0)
    view = widget.getViewBox()
    a, b = [view.mapViewToScene(QtCore.QPointF(*point)) for point in (start, end)]
    assert math.hypot(b.x()-a.x(), b.y()-a.y()) == pytest.approx(38., abs=1.)
    assert math.atan2(end[1]-start[1], end[0]-start[0]) == pytest.approx(math.pi/4)
    target = ((start[0]+end[0])/2, (start[1]+end[1])/2)
    with qtbot.waitSignal(widget.report_selected) as selected:
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, *target))
    assert selected.args == ["eoir-ray"]
    assert widget.selected_report == "eoir-ray"
    assert result.semantic_fingerprint() == before


def test_selected_historical_report_is_inspection_not_current_or_future_data(widget):
    config, result, frame = scene()
    before = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    widget.set_preferences({"observation_history_seconds": 1, "source_filters": ["__none__"],
                            "layers": {"observations": False}})
    assert not widget._visible_reports()
    widget.set_selected_report("radar-old")
    assert widget.selected_report == "radar-old"
    assert not widget.items_by_layer.get("radar")
    assert not widget.items_by_layer.get("selected_report")
    # Selection can inspect an old report outside the history/filter window,
    # but a hidden category is now an unconditional graphical hide operation.
    widget.set_preferences({"layers": {"observations": True}})
    assert len(widget.items_by_layer["radar"][0].points()) == 1
    label = next(item.toPlainText() for item in widget.items_by_layer["selected_report"])
    heading, observation = tr("Selected report"), tr("Observation")
    assert label == f"{heading}\n{observation} 2 s"
    assert widget._selectable_report_ids == {"radar-old"}
    widget.refresh()
    assert widget.selected_report == "radar-old"
    widget.set_selected_report("radar-new")
    labels = [item.toPlainText() for item in widget.items_by_layer["selected_report"]]
    assert labels == [f"{heading}\n{observation} 8 s"]
    assert widget.selected_report == "radar-new"
    assert widget._selectable_report_ids == {"radar-new"}
    widget.set_clock_time(2)
    assert not widget.items_by_layer.get("selected_report")
    assert not widget.items_by_layer.get("radar")
    widget.set_selected_report(None)
    widget.set_clock_time(10)
    assert not widget.items_by_layer.get("selected_report")
    assert result.semantic_fingerprint() == before


def test_blank_click_does_not_emit_selection_when_nothing_was_selected(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    settle(widget, qtbot)
    tracks, reports = [], []
    widget.track_selected.connect(tracks.append)
    widget.report_selected.connect(reports.append)
    for _ in range(4):
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 200, 1600))
    assert tracks == reports == []
    widget.set_selected_track("TR001")
    widget.set_selected_report("radar-old")
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(widget, 200, 1600))
    assert tracks == reports == [""]
    assert widget.selected_track is widget.selected_report is None


def test_reset_clears_session_state_but_preserves_annotations_background_and_preferences(widget):
    config, result, frame = scene()
    config.map_settings = {"kind": "iberia"}
    config.annotations = [{"id": "zone", "kind": "line", "points": [[0, 0], [100, 300]], "label": "Permanent"}]
    widget.set_preferences({"layers": {"truth": True}, "distance_unit": "km"})
    widget.update_scene(frame, result, config)
    widget.set_live_truth(frame.truth)
    coast = tuple(widget.items_by_layer["coast"])
    widget.set_selected_report("radar-old")
    widget.set_selected_track("TR001")
    widget.add_measurement({"kind": "point", "point": [0, 0]}, {"kind": "point", "point": [1, 1]})
    widget.set_interaction_mode("place_vessel_form")
    widget._dragging_object = ("label", "TR001")
    widget.reset_session()
    assert not widget._dragging_object and not widget._measurement_start
    assert widget.interaction_mode == "select"
    assert widget.selected_track is widget.selected_report is widget.selected_measurement is None
    assert not widget.measurements and not widget._reports_by_id
    assert not widget.live_truth and not widget._live_truth_available
    assert widget.preferences["distance_unit"] == "km"
    assert tuple(widget.items_by_layer["coast"]) == coast
    assert widget.items_by_layer["annotations"]
    assert not widget.items_by_layer.get("radar") and not widget.items_by_layer.get("tool_preview")
    assert config.annotations[0]["label"] == "Permanent"


def test_target_handles_are_rebound_without_accumulating_retired_session_objects(widget):
    config, result, frame = scene()
    widget.set_preferences({"layers": {"truth": True}})
    emitted = []
    widget.object_dragged.connect(lambda *args: emitted.append(args))
    widget.set_editing_enabled(True)
    widget.update_scene(frame, result, config)
    original = next(item for key, item in widget._item_pool.items() if key[:2] == ("edit_handles", "target") and key[2][0] == "vessel")
    maximum = len(widget._item_pool)
    for index in range(12):
        widget.reset_session()
        config.vessels[0].truth_id = f"session-{index}"
        widget.set_editing_enabled(True)
        widget.update_scene(None, None, config)
        handle = widget._item_pool[("edit_handles", "target", ("vessel", f"session-{index}"))]
        assert handle is original
        handle.setPos(300+index, 500)
        handle.sigPositionChangeFinished.emit(handle)
        assert emitted[-1][:2] == ("vessel", f"session-{index}")
        assert len(widget._item_pool) <= maximum + 1


def test_measurement_gestures_work_after_repeated_session_resets(widget, qtbot):
    config, result, frame = scene()
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(-500, 2500), yRange=(-500, 2000), padding=0)
    for iteration in range(10):
        widget.reset_session()
        widget.update_scene(frame, result, config)
        widget.set_interaction_mode("measure")
        settle(widget, qtbot)
        start, end = pixel(widget, 200, 200), pixel(widget, 800, 500)
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=start)
        qtbot.mouseMove(widget.viewport(), end, delay=15)
        qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=end)
        assert len(widget.measurements) == 1
        assert widget.measurement_values()[0]["distance_m"] == pytest.approx(math.hypot(600, 300), abs=15)
        qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
        assert widget._measurement_start is None


def test_offline_geography_survives_reset_tools_style_and_selection(widget, qtbot):
    config, result, frame = scene()
    config.map_settings = {"kind": "iberia"}
    widget.update_scene(frame, result, config)
    widget.refresh()
    coast = tuple(widget.items_by_layer["coast"])
    assert coast and not hasattr(widget, "_tile_loader")
    for _ in range(6):
        widget.set_interaction_mode("measure")
        widget.set_selected_track("TR001")
        widget.set_preferences({"map_style": "muted"})
        widget.reset_session()
        widget.update_scene(frame, result, config)
        widget.set_preferences({"map_style": "dark"})
        assert set(widget.items_by_layer["coast"]) == set(coast)
        assert all(item.isVisible() for item in coast)
        assert not hasattr(widget, "_tile_loader")
        assert widget.effective_geographic_provider == "iberia"
