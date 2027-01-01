"""Presentation tools preserve time limits and never mutate the estimator."""

from copy import deepcopy
from dataclasses import replace
import math

from PySide6 import QtCore, QtGui
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, RunResult, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.i18n import set_language
from coastal_fusion.map_view import MapWidget, distance_bearing, format_distance, observation_category




def track(time=10, east=1000, north=500, number="TR001", confirmed=True):
    return TrackSnapshot(number, confirmed, "confirmed" if confirmed else "candidate", time,
        (east, 2, north, 1), tuple(tuple(1 if x == y else 0 for x in range(4)) for y in range(4)),
        time, time, 3, ("source",), 0, identity="224000001", classification="Small boat")


def experiment():
    config = ScenarioConfig()
    first = Snapshot(5, (track(5, 900),), (), MetricPoint(5, 1, 1, 0, 0, 1, 1, 0), 5)
    second = Snapshot(10, (track(),), (), MetricPoint(10, 1, 1, 0, 0, 1, 1, 0), 10)
    future = Snapshot(15, (track(15, 1500),), (), MetricPoint(15, 1, 1, 0, 0, 1, 1, 0), 15)
    report = ReportRecord("report-1", config.sensors[0].source_id, "radar", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=10, decision_at=10, status="incorporated",
        association="confirmed_update", track_number="TR001", values=(0.3, 1100))
    result = RunResult("map-test", config.to_dict(), snapshots=[first, second, future], reports=[report])
    return config, result


@pytest.fixture
def map_widget(qtbot):
    widget = MapWidget()
    widget.set_preferences({})
    widget.resize(1000, 700)
    qtbot.addWidget(widget)
    with qtbot.waitExposed(widget):
        widget.show()
    yield widget
    widget.close()


def test_distances_and_nautical_bearings_are_spatial():
    assert distance_bearing((0, 0), (0, 1000)) == pytest.approx((1000, 0))
    assert distance_bearing((0, 0), (1000, 0)) == pytest.approx((1000, 90))
    assert distance_bearing((0, 0), (-1000, 0)) == pytest.approx((1000, 270))
    assert format_distance(1852, "NM") == "1.00 NM"
    assert format_distance(1500, "km") == "1.50 km"


def test_observation_state_is_not_anticipated(map_widget):
    config, result = experiment()
    map_widget.update_scene(replace(result.snapshots[0], time=9), result, config, 0)
    reports = map_widget._visible_reports()
    assert len(reports) == 1
    assert reports[0][2] == "pending"
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert map_widget._visible_reports()[0][2] == "confirmed"
    map_widget.update_scene(result.snapshots[0], result, config, 0)
    assert not map_widget._visible_reports()


def test_filtering_and_reception_based_observation_age(map_widget):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.set_preferences({"observation_history_seconds": 1})
    assert not map_widget._visible_reports()
    map_widget.set_preferences({"observation_history_seconds": 5, "status_filters": ["rejected"]})
    assert not map_widget._visible_reports()
    map_widget.set_preferences({"status_filters": [], "source_filters": []})
    assert len(map_widget._visible_reports()) == 1
    map_widget.set_preferences({"source_filters": ["__none__"]})
    assert not map_widget._visible_reports()


def test_track_history_and_velocity_extrapolation_never_use_future(map_widget):
    config, result = experiment()
    before = deepcopy(result.to_dict())
    map_widget.setRange(xRange=(800, 1400), yRange=(200, 800), padding=0)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    history = map_widget.items_by_layer["history"][0]
    assert list(history.xData) == [900, 1000]
    vector = map_widget.items_by_layer["velocity"][0]
    assert 1000 < vector.xData[0] < vector.xData[-1] == 1120
    assert vector.yData[0] == pytest.approx(500 + (vector.xData[0] - 1000) / 2)
    assert vector.yData[-1] == 560
    map_widget.set_preferences({"vector_seconds": 120, "track_history_count": 1})
    assert map_widget.items_by_layer["velocity"][0].xData[-1] == 1240
    assert list(map_widget.items_by_layer["history"][0].xData) == [1000]
    assert result.to_dict() == before


@pytest.mark.parametrize("clock, expected", [(20., "Prediction"), (30., "LOST")])
def test_slow_vessel_trail_does_not_cross_hollow_marker(map_widget, clock, expected):
    config = ScenarioConfig(vessels=[], sensors=[])
    state = replace(track(clock), predicted=True, state=(1000., .26525, 500., .03167),
                    maintenance={"expected_until": 10., "lost_at": 25., "drop_at": 40.})
    publication = Snapshot(clock, (state,), (), MetricPoint(clock, None, None, None, None, None, 1, None), 10.)
    frames = [replace(publication, time=stamp, tracks=(replace(state, time=stamp, state=(east, .26525, 500., .03167)),))
              for stamp, east in ((clock-3, 980.), (clock-2, 1020.), (clock-1, 998.))]
    result = RunResult("slow-vessel", config.to_dict(), snapshots=[*frames, publication])
    before = result.to_dict()
    map_widget.set_track_status_policy()
    map_widget.update_scene(publication, result, config)
    map_widget.set_selected_track(state.number)
    assert map_widget.display_track_status(state) == expected

    for radius in (55., 130.):
        map_widget.setRange(xRange=(1000-radius, 1000+radius), yRange=(500-radius, 500+radius), padding=0)
        map_widget.refresh()
        history = map_widget.items_by_layer["history"][0]
        vector = map_widget.items_by_layer["velocity"][0]
        pixels_per_metre = 1 / map_widget.getViewBox().viewPixelSize()[0]
        clearance = (map_widget.preferences["symbol_size"] + 7 + 1.7 + 1.1) / 2
        x = [(value-1000)*pixels_per_metre for value in history.xData]
        assert any(math.isnan(value) for value in x)
        for first, last in zip(x, x[1:]):
            if not (math.isnan(first) or math.isnan(last)):
                assert first * last > 0
                assert min(abs(first), abs(last)) >= clearance + 3 - 1e-8
        assert map_widget.items_by_layer["predictions"][0].zValue() > history.zValue()
        assert history.opts["pen"].color().alphaF() < vector.opts["pen"].color().alphaF()
        assert vector.opts["pen"].style() == QtCore.Qt.PenStyle.DashLine
        assert vector.xData[-1] == pytest.approx(1000 + .26525*60.)
        assert vector.yData[-1] == pytest.approx(500 + .03167*60.)
    assert result.to_dict() == before


@pytest.mark.parametrize("velocity", [(0., 0.), (20., -10.)])
def test_velocity_arrow_keeps_the_configured_horizon(map_widget, velocity):
    config = ScenarioConfig(vessels=[], sensors=[])
    ve, vn = velocity
    state = replace(track(), state=(1000., ve, 500., vn))
    publication = Snapshot(10., (state,), (), MetricPoint(10., None, None, None, None, None, 1, None), 10.)
    result = RunResult("vector-length", config.to_dict(), snapshots=[publication])
    map_widget.setRange(xRange=(0., 2500.), yRange=(-1000., 1000.), padding=0)
    map_widget.update_scene(publication, result, config)
    if not any(velocity):
        assert "velocity" not in map_widget.items_by_layer
        assert "velocity_heads" not in map_widget.items_by_layer
    else:
        arrow = map_widget.items_by_layer["velocity"][0]
        assert arrow.xData[-1] == pytest.approx(1000 + ve*map_widget.preferences["vector_seconds"])
        assert arrow.yData[-1] == pytest.approx(500 + vn*map_widget.preferences["vector_seconds"])


def test_track_history_detail_samples_by_time_without_joining_segments(map_widget):
    config, result = experiment()
    stamps = (1., 3.2, 4.3, 5.4, 6.5, 7.4, 7.7, 8.9, 9.7, 11., 12.)
    result.snapshots = [Snapshot(stamp, () if stamp == 6.5 else (track(stamp, 1000+stamp),), (),
        MetricPoint(stamp, 1, 1, 0, 0, 1, 1, 0), stamp) for stamp in stamps]
    before = result.semantic_fingerprint()
    map_widget.set_preferences({"track_history_seconds": 8., "track_history_interval": 1})
    map_widget.update_scene(result.snapshots[-2], result, config)

    def history():
        return [None if math.isnan(value) else value for value in map_widget.items_by_layer["history"][0].xData]

    full = history()
    assert full == [1003.2, 1004.3, 1005.4, None, 1007.4, 1007.7, 1008.9, 1009.7, 1011.]
    map_widget.set_preferences({"track_history_interval": 4})
    assert history() == [1003.2, 1004.3, 1005.4, None, 1007.4, 1008.9, 1011.]
    map_widget.set_preferences({"track_history_interval": 10})
    assert history() == [1003.2, 1005.4, None, 1007.4, 1011.]
    map_widget.set_preferences({"track_history_interval": 1})
    assert history() == full
    assert result.semantic_fingerprint() == before


def test_measurement_tracks_follow_current_snapshot_and_unknown_tracks_stay_unavailable(map_widget):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[0], result, config, 0)
    identifier = map_widget.add_measurement({"kind": "sensor", "id": config.sensors[0].source_id},
                                          {"kind": "track", "id": "TR001"})
    first = map_widget.measurement_values()[0]
    assert first["distance_m"] == pytest.approx((900**2 + 500**2)**0.5)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert map_widget.measurement_values()[0]["distance_m"] > first["distance_m"]
    map_widget.update_scene(replace(result.snapshots[1], tracks=()), result, config, 1)
    assert not map_widget.measurement_values()[0]["available"]
    map_widget.remove_measurement(identifier)
    assert not map_widget.measurements


def test_selection_emits_without_changing_processing_and_preserves_track(map_widget, qtbot):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[0], result, config, 0)
    with qtbot.waitSignal(map_widget.track_selected) as signal:
        map_widget.choose_object("track", "TR001")
    assert signal.args == ["TR001"]
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert map_widget.selected_track == "TR001"
    with qtbot.waitSignal(map_widget.report_selected):
        map_widget.choose_object("report", "report-1")
    assert map_widget.selected_report == "report-1"
    assert map_widget._map_items is map_widget.items_by_layer


def _pixel(widget, east, north):
    scene = widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north))
    return widget.mapFromScene(scene)


def test_mouse_selection_and_overlapping_track_picker(map_widget, qtbot):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    with qtbot.waitSignal(map_widget.track_selected):
        qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
                         pos=_pixel(map_widget, 1000, 500))
    assert map_widget.selected_track == "TR001"
    second = replace(result.snapshots[1], tracks=(track(), track(number="TR002")))
    map_widget.update_scene(second, result, config, 1)
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     pos=_pixel(map_widget, 1000, 500))
    assert map_widget._picker is not None
    actions = map_widget._picker.actions()
    assert any("TR001" in action.text() for action in actions)
    action = next(action for action in actions if "TR002" in action.text())
    action.trigger()
    map_widget._picker.close()
    assert map_widget.selected_track == "TR002"


def test_mouse_measurements_use_received_presentation(map_widget, qtbot):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.set_interaction_mode("measure")
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=_pixel(map_widget, 200, 200))
    assert map_widget._measurement_start is not None
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=_pixel(map_widget, 400, 300))
    assert len(map_widget.measurements) == 1
    assert map_widget.measurement_values()[0]["distance_m"] == pytest.approx((200**2 + 100**2)**0.5, abs=10)


def test_dragging_label_changes_only_its_presentation_offset(map_widget, qtbot):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    label = next(item for item in map_widget.items_by_layer["labels"] if hasattr(item, "number"))
    center = map_widget.mapFromScene(label.mapToScene(label.boundingRect().center()))
    state = result.snapshots[1].tracks[0].state
    qtbot.mousePress(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=center)
    qtbot.mouseMove(map_widget.viewport(), pos=center + QtCore.QPoint(20, 15), delay=50)
    qtbot.mouseMove(map_widget.viewport(), pos=center + QtCore.QPoint(45, 30), delay=50)
    qtbot.mouseRelease(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
                       pos=center + QtCore.QPoint(45, 30))
    assert "TR001" in map_widget.preferences["label_offsets"]
    assert map_widget.preferences["label_offsets"]["TR001"][0] > 30
    assert result.snapshots[1].tracks[0].state == state


def test_editor_draws_original_map_annotations_and_routes(map_widget):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    config.annotations = [{"id": "a1", "kind": "polygon", "label": "Zone", "color": "#ffffff",
                           "points": [[0, 0], [100, 0], [100, 100]]}]
    config.vessels[0].waypoints = [{"east": 1200, "north": 600, "speed": 3}]
    map_widget.set_interaction_mode("editor")
    map_widget.update_scene(None, None, config)
    assert map_widget.items_by_layer["coast"]
    assert map_widget.items_by_layer["annotations"]
    assert map_widget.items_by_layer["routes"]
    assert map_widget.items_by_layer["edit_handles"]


def test_live_truth_control_is_a_separate_layer(map_widget):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert "truth" not in map_widget.items_by_layer
    map_widget.set_live_truth([TruthPoint("vessel-1", 10, (1100, 2, 700, 1), "Small boat", "224000001")])
    assert "truth" not in map_widget.items_by_layer
    map_widget.set_preferences({"evaluation_mode": True})
    assert map_widget.items_by_layer["truth"]
    assert result.snapshots[1].tracks[0].state == (1000, 2, 500, 1)


def test_offline_iberian_view_has_attribution_and_no_tile_worker(map_widget):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert not hasattr(map_widget, "_tile_loader")
    assert map_widget.effective_geographic_provider == "iberia"
    assert map_widget.items_by_layer["coast"]
    assert map_widget._attribution.text()
    assert map_widget._attribution.isVisible()


def test_bilingual_labels_change_without_state_changes(map_widget):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    set_language("en_GB", persist=False)
    map_widget.retranslate()
    assert "East" == map_widget.getAxis("bottom").labelText
    assert "Candidate" in map_widget._legend.text()
    assert "Updated" in map_widget._legend.text()
    set_language("es_ES", persist=False)
    map_widget.retranslate()
    assert "Este" == map_widget.getAxis("bottom").labelText
    assert "Candidata" in map_widget._legend.text()
    assert "Actualizada" in map_widget._legend.text()
    assert "Confirmada" not in map_widget._legend.text()
    assert "Pendiente" not in map_widget._legend.text()


def test_nested_batches_render_one_complete_frame(map_widget, monkeypatch):
    config, result = experiment()
    map_widget.setRange(xRange=(800, 1400), yRange=(200, 800), padding=0)
    rendered = []
    draw_background = map_widget._draw_background

    def observe_frame():
        rendered.append((map_widget.snapshot.time, map_widget.selected_track,
                         map_widget.preferences["vector_seconds"]))
        draw_background()

    monkeypatch.setattr(map_widget, "_draw_background", observe_frame)
    before = deepcopy(result.to_dict())
    with map_widget.batch_update():
        map_widget.set_preferences({"evaluation_mode": True})
        map_widget.set_live_truth([TruthPoint("vessel-1", 10, (1100, 2, 700, 1), "Small boat", "224000001")])
        with map_widget.batch_update():
            map_widget.set_preferences({"vector_seconds": 120})
            map_widget.set_selected_track("TR001")
            map_widget.update_scene(result.snapshots[1], result, config, 1)
        assert rendered == []
    assert rendered == [(10, "TR001", 120)]
    assert map_widget.items_by_layer["truth"]
    assert map_widget.items_by_layer["velocity"][0].xData[-1] == 1240
    assert result.to_dict() == before


def test_equal_presentation_values_do_not_redraw(map_widget, monkeypatch):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.set_selected_track("TR001")
    refreshes = []
    monkeypatch.setattr(map_widget, "refresh", lambda: refreshes.append(True))
    map_widget.set_preferences(deepcopy(map_widget.preferences))
    map_widget.set_selected_track("TR001")
    map_widget.set_selected_report(None)
    map_widget.set_live_truth(())
    assert refreshes == []


def test_batch_defers_render_until_drag_finishes(map_widget, monkeypatch):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    calls = []
    original = map_widget._draw_background
    monkeypatch.setattr(map_widget, "_draw_background", lambda: calls.append(True) or original())
    map_widget._dragging_object = ("label", "TR001")
    with map_widget.batch_update():
        map_widget.set_preferences({"vector_seconds": 120})
        map_widget.set_selected_track("TR001")
    assert calls == [] and map_widget._refresh_pending
    map_widget._dragging_object = None
    map_widget.refresh()
    assert calls == [True] and not map_widget._refresh_pending


def test_repeated_frames_reuse_attached_scene_items_without_clear_or_remove(map_widget, monkeypatch, qtbot):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    original_pool = dict(map_widget._item_pool)
    original_parents = {key: item.parentItem() for key, item in original_pool.items()}

    def forbidden(*args, **kwargs):
        raise AssertionError("A frame update must not detach or clear scene items.")

    monkeypatch.setattr(map_widget, "clear", forbidden)
    monkeypatch.setattr(map_widget, "removeItem", forbidden)
    for index in range(120):
        frame_index = index % len(result.snapshots)
        with map_widget.batch_update():
            map_widget.set_preferences({"layers": {"radar": index % 2 == 0}})
            map_widget.set_selected_track("TR001" if index % 3 else None)
            map_widget.update_scene(result.snapshots[frame_index], result, config, frame_index)
        if index % 20 == 0:
            QtCore.QCoreApplication.processEvents()
    for key, original in original_pool.items():
        assert map_widget._item_pool[key] is original
        assert original.scene() is map_widget.scene()
        assert original.parentItem() is original_parents[key]
    assert len(map_widget._item_pool) < 70
    # The final frame is 15 s; no stale observation from a future reception is
    # created by reusing a marker slot.
    assert map_widget.snapshot.time == 15
    assert result.snapshots[1].tracks[0].state == (1000, 2, 500, 1)




@pytest.mark.parametrize("status,association,category", [
    ("rejected_out_of_sequence", "", "rejected"), ("invalid", "", "invalid"),
    ("duplicate", "", "duplicate"), ("incorporated", "new_candidate", "initiator"),
    ("incorporated", "candidate_update", "candidate"), ("incorporated", "ambiguous", "unassociated"),
])
def test_processing_categories(status, association, category):
    assert observation_category({"status": status, "association": association}) == category






def test_measurement_preview_snaps_at_radius_and_dynamic_eta_rules(map_widget, qtbot):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.set_interaction_mode("measure")
    # Native fractional-DPI axes settle after the first paint. Coordinate-to-
    # pixel gestures must start from the visible view, not its pre-paint layout.
    previous = [None]
    def settled_geometry():
        view = map_widget.getViewBox()
        geometry = (tuple(tuple(values) for values in view.viewRange()), view.sceneBoundingRect())
        stable = geometry == previous[0] and not map_widget._presentation_timer.isActive()
        previous[0] = geometry
        return stable
    qtbot.waitUntil(settled_geometry)
    near_track = _pixel(map_widget, 1000, 500)+QtCore.QPoint(9, 0)
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=near_track)
    assert map_widget._measurement_start == {"kind": "track", "id": "TR001"}
    end = _pixel(map_widget, 2000, 500)
    qtbot.mouseMove(map_widget.viewport(), end)
    qtbot.waitUntil(lambda: bool(map_widget.items_by_layer.get("tool_preview")))
    end = _pixel(map_widget, 2000, 500)
    qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=end)
    measure = map_widget.measurement_values()[0]
    assert measure["bearing_deg"] == pytest.approx(90, abs=1)
    assert measure["reverse_bearing_deg"] == pytest.approx(270, abs=1)
    assert measure["eta_seconds"] == pytest.approx(1000/(5**.5), abs=5)
    assert "ETA" in [item.toPlainText() for item in map_widget.items_by_layer["measurements"] if hasattr(item, "toPlainText")][0]
    map_widget.add_measurement({"kind": "track", "id": "TR001"}, {"kind": "track", "id": "TR001"})
    assert not map_widget.measurement_values()[1]["eta_applicable"]
    stopped = replace(result.snapshots[1], tracks=(replace(track(), state=(1000, 0, 500, 0)),))
    map_widget.update_scene(stopped, result, config, 1)
    assert map_widget.measurement_values()[0]["eta_seconds"] is None
    assert "000°" not in map_widget._track_label(stopped.tracks[0])
    map_widget.update_scene(replace(stopped, tracks=()), result, config, 1)
    assert not map_widget.measurement_values()[0]["available"]


def test_runtime_truth_hiding_keeps_sources_and_control_selection(map_widget):
    config, result = experiment()
    before = result.semantic_fingerprint()
    map_widget.set_editing_enabled(False)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.set_live_truth((TruthPoint("vessel-1", 10, (1100, 2, 700, 1), "Small boat", "224000001"),))
    map_widget.set_preferences({"evaluation_mode": True})
    assert map_widget.items_by_layer["truth"]
    map_widget.set_preferences({"evaluation_mode": False, "layers": {"truth": False}})
    assert not map_widget.items_by_layer.get("truth")
    assert not map_widget.items_by_layer.get("edit_handles")
    assert map_widget.items_by_layer["confirmed"] and map_widget.items_by_layer["radar"]
    map_widget.set_editing_enabled(True)
    assert map_widget.items_by_layer["truth"]
    labels = [item.toPlainText() for item in map_widget.items_by_layer["truth"] if hasattr(item, "toPlainText")]
    assert labels and all("EDIT" not in label for label in labels)
    assert any(config.vessels[0].truth_id in label for label in labels)
    assert result.semantic_fingerprint() == before


def test_live_clock_reveals_received_pending_reports_between_fusion_cycles(map_widget):
    config, result = experiment()
    map_widget.update_scene(result.snapshots[0], result, config, 0)
    map_widget.set_clock_time(8.5)
    assert map_widget._visible_reports()[0][2] == "pending"
    assert map_widget.snapshot.time == 5
    assert map_widget.items_by_layer["confirmed"][0].getData()[0][0] == 900
    map_widget.set_clock_time(10)
    assert map_widget._visible_reports()[0][2] == "confirmed"


def test_report_updates_are_incremental_and_history_queries_do_not_reiterate_result(map_widget):
    class GuardedList(list):
        def __iter__(self):
            raise AssertionError("Do not scan a complete accumulated history during drawing.")
    config, result = experiment()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    result.reports = GuardedList(result.reports)
    result.snapshots = GuardedList(result.snapshots)
    for _ in range(10):
        map_widget.refresh()
    new = replace(map_widget._reports_by_id["report-1"], report_id="report-new", received_at=None)
    result.reports.append(new)
    map_widget.note_report_updates([new])
    map_widget.update_scene(map_widget.snapshot, result, config, 1)
    assert len(map_widget._visible_reports()) == 1
    received = replace(new, received_at=9, incorporated_at=None, decision_at=None, association="", status="pending_fusion")
    result.reports[-1] = received
    map_widget.note_report_updates([received])
    assert len(map_widget._visible_reports()) == 2


def test_offline_geography_stays_visible_through_selection_preferences_and_pan(map_widget, qtbot):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.refresh()
    original = list(map_widget.items_by_layer["coast"])
    assert original and not hasattr(map_widget, "_tile_loader")
    for _ in range(3):
        qtbot.mouseClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=_pixel(map_widget, 1000, 500))
        if map_widget._picker:
            map_widget._picker.close()
        map_widget.set_preferences({"distance_unit": "km"})
        assert set(map_widget.items_by_layer["coast"]) == set(original)
        assert all(item.isVisible() for item in original)
    current = map_widget.getViewBox().viewRange()
    map_widget.setRange(xRange=(current[0][0]+150, current[0][1]+150), yRange=current[1], padding=0)
    map_widget.refresh()
    assert map_widget.items_by_layer["coast"]
    assert all(item.isVisible() for item in map_widget.items_by_layer["coast"])
    assert not hasattr(map_widget, "_tile_loader")
    assert not map_widget.items_by_layer.get("cartography")


def test_geographic_background_provider_is_not_a_synthetic_geography_swap(map_widget):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    before = config.to_dict()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert map_widget._geography_kind() == "iberia"
    assert map_widget.items_by_layer["coast"]
    assert map_widget._attribution.text()
    original = list(map_widget.items_by_layer["coast"])
    for _ in range(5):
        map_widget.refresh()
        assert set(map_widget.items_by_layer["coast"]) == set(original)
    assert map_widget.effective_geographic_provider == "iberia"
    assert not hasattr(map_widget, "_tile_loader")
    assert config.to_dict() == before


def test_compact_attribution_remains_visible_without_a_legend_and_tracks_lisbon_layer(map_widget):
    map_widget.set_preferences({"coordinate_format": "WGS84", "show_legend": False})
    config = ScenarioConfig(origin_latitude=38.71, origin_longitude=-9.15)
    map_widget.update_scene(None, None, config)
    map_widget.setRange(xRange=(-10000, 10000), yRange=(-6000, 6000), padding=0)
    map_widget.refresh()
    footer = map_widget._attribution
    assert footer.isVisible() and map_widget._legend.isHidden()
    assert "IGN/SCNE" in footer.text() and "DGT Portugal" in footer.text()
    assert 'href="https://www.openstreetmap.org/copyright"' in footer.text()
    assert "Natural Earth" not in footer.text()
    assert not footer.wordWrap()
    wide_height = footer.height()
    map_widget.resize(280, 700)
    assert footer.wordWrap()
    assert footer.height() > wide_height
    assert map_widget.rect().contains(footer.geometry())

    map_widget.setRange(xRange=(-250000, 250000), yRange=(-150000, 150000), padding=0)
    map_widget.refresh()
    assert "OpenStreetMap" not in footer.text() and footer.isVisible()
    map_widget.set_preferences({"layers": {"coast": False}})
    assert footer.isHidden()


def test_map_credits_include_providers_and_licence_links_in_both_languages(qtbot):
    from coastal_fusion.map_credits import MapCreditsDialog

    dialog = MapCreditsDialog()
    qtbot.addWidget(dialog)
    for code, title in (("es_ES", "Créditos y licencias"), ("en_GB", "Map credits and licences")):
        set_language(code, persist=False)
        assert dialog.windowTitle() == title
        assert dialog.browser.openExternalLinks()
        html = dialog.browser.toHtml()
        for item in ("IGN/SCNE", "DGT Portugal", "Natural Earth", "OpenStreetMap contributors",
                     "creativecommons.org/licenses/by/4.0/", "opendatacommons.org/licenses/odbl/1-0/"):
            assert item in html


def test_map_context_has_no_parallel_vector_creation(map_widget):
    map_widget._context_menu(map_widget.getViewBox().sceneBoundingRect().center())
    assert len(map_widget._picker.actions()) == 2
    assert not hasattr(map_widget, "vessel_creation_requested")
    map_widget._picker.close()


def test_map_style_changes_colours_without_changing_geography_or_coordinates(map_widget):
    config, result = experiment()
    config.map_settings = {"kind": "iberia"}
    before = config.to_dict()
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    items = tuple(map_widget.items_by_layer["coast"])
    def geometry(item):
        return item.path() if callable(getattr(item, "path", None)) else repr(item.getData())
    def colour(item):
        return item.brush().color().rgba() if callable(getattr(item, "brush", None)) else item.opts["pen"].color().rgba()
    original_geometry = [geometry(item) for item in items]
    original_colours = [colour(item) for item in items]
    map_widget.set_preferences({"map_style": "muted"})
    assert tuple(map_widget.items_by_layer["coast"]) == items
    assert [geometry(item) for item in items] == original_geometry
    assert [colour(item) for item in items] != original_colours
    assert config.to_dict() == before


def test_many_observations_use_bounded_aggregate_items_and_skip_unchanged_setdata(map_widget, monkeypatch):
    config, result = experiment()
    original = result.reports[0]
    result.reports = [replace(original, report_id=f"R{index:04d}", observed_at=9+index/1000,
        received_at=9+index/1000, values=(index/1000, 1000+index)) for index in range(800)]
    map_widget.set_preferences({"observation_history_count": 50})
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert len(map_widget._visible_reports()) == 50
    assert len(map_widget.items_by_layer["radar"]) == 1
    assert len(map_widget.items_by_layer["radar"][0].getData()[0]) == 50
    assert len(map_widget._item_pool) < 25
    def forbidden(*args, **kwargs):
        raise AssertionError("Unchanged point/line batches must reuse existing graphics data.")
    # Instrument exactly the unchanged-render operation. Qt may legitimately
    # change pixel-offset label connectors when the window is later resized or
    # hidden during fixture cleanup; that is outside this cache assertion.
    with monkeypatch.context() as cache_checks:
        for key, item in map_widget._item_pool.items():
            if key[1] in {"scatter_batch", "curve_batch"}:
                cache_checks.setattr(item, "setData", forbidden)
        for _ in range(5):
            map_widget.refresh()


def test_retired_track_numbers_reuse_qt_label_slots_without_losing_current_identity(map_widget):
    config, result = experiment()
    for number in range(80):
        current = replace(result.snapshots[1], tracks=(track(number=f"TR{number+1:03d}"),))
        map_widget.update_scene(current, result, config, 1)
    labels = [(key, item) for key, item in map_widget._item_pool.items() if key[1]=="draggable_text"]
    assert len(labels) == 1 and labels[0][1].number == "TR080"
    assert len(map_widget._item_pool) < 25


def test_custom_sensor_name_is_data_not_an_interface_translation(map_widget):
    from coastal_fusion.i18n import register_translations
    register_translations({"Copy": "Copiar"})
    set_language("es_ES", persist=False)
    config, result = experiment()
    config.sensors[0].name = "Copy"
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    labels = [item.toPlainText() for item in map_widget.items_by_layer["sensors"] if hasattr(item, "toPlainText")]
    assert "Copy" in labels and "Copiar" not in labels
