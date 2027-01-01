"""Map interaction and fresh rendering do not mutate scientific results."""
from copy import deepcopy
from dataclasses import replace
import math

from PySide6 import QtCore
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord, RunResult, TruthPoint
from coastal_fusion.i18n import tr
from coastal_fusion.map_view import MapWidget


@pytest.fixture
def view(qtbot):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.resize(1000, 700)
    widget.show()
    widget.update_scene(None, None, ScenarioConfig())
    widget.set_editing_enabled(True)
    qtbot.wait(30)
    yield widget
    widget.close()


def pixel(view, east, north):
    return view.mapFromScene(view.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def test_received_observation_is_visible_before_first_fusion_output(view):
    config = view.configuration
    report = ReportRecord("incoming", config.sensors[0].source_id, "radar", 0, 0, 0,
        received_at=0, sent_at=0, status="pending_fusion", values=(.3, 1000))
    result = RunResult("waiting-for-cycle", config.to_dict(), reports=[report])
    before = deepcopy(report)
    view.update_scene(None, result, config)
    view.set_clock_time(.5)
    assert len(view._visible_reports()) == 1
    assert "radar" in view.items_by_layer
    assert report == before and result.snapshots == []


def test_mouse_release_flushes_a_deferred_edit_preview_without_tab_change(view, qtbot):
    view._dragging_object = ("sensor", view.configuration.sensors[0].source_id)
    view.set_route_preview([(0, 0), (500, 300)])
    assert view._refresh_pending
    qtbot.mouseRelease(view.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(view, 500, 300))
    qtbot.wait(50)
    assert not view._refresh_pending and view._dragging_object is None
    assert "route_preview" in view.items_by_layer


def test_right_click_during_annotation_never_opens_context_menu(view, qtbot):
    view.set_interaction_mode("annotation_polygon")
    view.set_annotation_preview("polygon", [(0, 0)], (100, 100))
    qtbot.mouseClick(view.viewport(), QtCore.Qt.MouseButton.RightButton, pos=pixel(view, 100, 100))
    qtbot.wait(30)
    assert view._picker is None
    assert view._annotation_preview is not None


def test_simulator_labels_have_one_alias_without_edit_or_sim_prefix(view):
    view.set_display_aliases(True)
    view.set_simulator_context(True)
    view.refresh()
    labels = [getattr(item, "_display_text", "") for item in view.items_by_layer["truth"]]
    assert "SV001" in labels
    assert not any(text.startswith(("EDIT ", "SIM ")) for text in labels)




def test_route_preview_shows_numbered_points_and_cursor_immediately(view):
    view.set_route_preview([(0, 0), (100, 200)], cursor=(500, 600))
    assert "route_preview" in view.items_by_layer
    labels = [getattr(item, "_display_text", "") for item in view.items_by_layer["route_preview"]]
    assert "1" in labels and "2" in labels
    assert any(lines[-1][-1] == (500, 600) for (layer, *_), lines in view._line_batches.items() if layer == "route_preview")


def test_individual_route_visibility_all_overrides_without_forgetting_choices(view):
    view.set_route_visibility_selection({"mode": "custom", "selected": "vessel-1", "visible_ids": ["vessel-2"]})
    assert not view._route_visible("vessel-1") and view._route_visible("vessel-2")
    view.set_route_visibility_selection({"mode": "all", "selected": "vessel-1", "visible_ids": ["vessel-2"]})
    assert view._route_visible("vessel-1") and view._route_visible("vessel-2")
    assert view._route_visible_ids == {"vessel-2"}


def test_eoir_rays_have_one_global_recent_limit_and_keep_complete_records(view):
    config = view.configuration
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    reports = [ReportRecord(f"bearing-{i}", source.source_id, "eoir", i, i, 0,
        received_at=i, sent_at=i, status="pending_fusion", values=(.3,)) for i in range(20)]
    result = RunResult("rays", config.to_dict(), reports=reports)
    view.update_scene(None, result, config)
    view.set_clock_time(20)
    assert len(view._visible_reports()) == 5
    assert len([hit for hit in view._segment_hits if hit[2][0] == "report"]) == 5
    view.set_selected_report("bearing-0")
    assert len([hit for hit in view._segment_hits if hit[2][0] == "report"]) == 5
    assert len(result.reports) == 20 and result.snapshots == []
    view.set_preferences({"eoir_history_count": 2})
    assert len(view._visible_reports()) == 2


def test_eoir_association_ray_keeps_bearing_and_uses_the_published_estimate(view):
    from tests.maps.test_map_view import experiment
    config, result = experiment()
    source = next(sensor for sensor in config.sensors if sensor.kind == "eoir")
    result.reports = [ReportRecord("bearing", source.source_id, "eoir", 7, 7, 0,
        sent_at=7, received_at=8, incorporated_at=10, decision_at=10, status="incorporated",
        association="attribute_update", track_number="TR001", values=(.3,))]
    before = result.semantic_fingerprint()
    view.set_clock_time(10)
    view.update_scene(result.snapshots[1], result, config)
    endpoints = [line[-1] for (layer, *_), lines in view._line_batches.items() if layer == "eoir" for line in lines]
    east, north = endpoints[0]
    assert math.atan2(north-source.north, east-source.east) == pytest.approx(.3)
    x, _, y, _ = result.snapshots[1].tracks[0].state
    expected = (x-source.east)*math.cos(.3) + (y-source.north)*math.sin(.3)
    assert math.hypot(east-source.east, north-source.north) == pytest.approx(expected)
    assert tr("The ray is shortened to the estimated track area. EO/IR measures azimuth only.") in view._ray_tooltips["bearing"]
    assert result.semantic_fingerprint() == before


def test_lost_duration_is_a_display_window_without_extending_filter_lifetime(view):
    from tests.maps.test_map_view import experiment
    config, result = experiment()
    track = replace(result.snapshots[1].tracks[0], last_kinematic_at=0)
    view.update_scene(result.snapshots[1], result, config)
    timeout = config.tracking.timeout
    view.set_track_status_policy(lost_seconds=10)
    assert view.display_track_status(track, 19) == "Prediction"
    assert view.display_track_status(track, 20) == "LOST"
    view.set_track_status_policy(lost_seconds=0)
    assert view.display_track_status(track, 24) == "Prediction"
    assert config.tracking.timeout == timeout


def test_fixed_iberian_background_and_navigation_retain_scenario_origin(view):
    config = view.configuration
    config.map_settings = {"kind": "iberia"}
    original = config.to_dict()
    view.update_scene(None, None, config)
    for style, limits in (("dark", (-1000, 3000)), ("muted", (-50000, 50000))):
        view.set_preferences({"map_style": style})
        view.setRange(xRange=limits, yRange=limits, padding=0)
        view.refresh()
        assert view.effective_geographic_provider == "iberia"
        assert "IGN" in view._attribution.text()
        assert config.to_dict() == original
    assert config.to_dict() == original


def test_direct_sensor_drag_uses_one_move_and_no_spurious_measurement_line(view, qtbot):
    from tests.editor.test_plot_editing_tools import drag
    view.set_simulator_context(True)
    sensor = next(sensor for sensor in view.configuration.sensors if sensor.kind == "eoir")
    before = view.configuration.to_dict()
    requests = []
    view.editable_move_requested.connect(lambda *args: requests.append(args))
    drag(view, qtbot, [(sensor.east, sensor.north), (sensor.east+50, sensor.north+50),
                      (sensor.east+150, sensor.north+100)])
    assert len(requests) == 1
    assert requests[0][0] == [("sensor", sensor.source_id)]
    assert requests[0][1:] == pytest.approx((150, 100), abs=10)
    assert not view.measurements
    assert view.configuration.to_dict() == before


def test_reference_uses_only_current_truth_marker_without_changing_results(view):
    from tests.maps.test_map_view import experiment
    config, result = experiment()
    for index, frame in enumerate(result.snapshots):
        point = TruthPoint("real-one", frame.time, (700+index*100, 2, 300, 1), "Small boat", "224000001")
        result.snapshots[index] = replace(frame, truth=(point,))
    before = result.semantic_fingerprint()
    view.set_simulator_context(False)
    view.set_editing_enabled(False)
    view.set_clock_time(10)
    view.update_scene(result.snapshots[1], result, config, 1)
    view.set_preferences({"evaluation_mode": True})
    assert not view.items_by_layer.get("truth_history")
    assert [point[:2] for point in view._point_batches["truth"]] == [(800, 300)]
    view.set_preferences({"evaluation_mode": False})
    assert not view.items_by_layer.get("truth")
    assert result.semantic_fingerprint() == before


def test_preferences_offer_current_units_and_layers_without_unused_controls(qtbot):
    from coastal_fusion.desktop_controls import PresentationDialog, default_presentation
    dialog = PresentationDialog(default_presentation())
    qtbot.addWidget(dialog)
    for name in ("geographic_background", "eoir_history", "prediction_cycles", "lost_seconds"):
        assert not hasattr(dialog, name)
    assert dialog.preferences["geographic_background"] == "iberia"
    assert dialog.preferences["eoir_history_count"] == 5
    dialog.units.setCurrentIndex(dialog.units.findData("km"))
    assert dialog.preferences["distance_unit"] == dialog.preferences["measurement_units"] == "km"
    assert dialog.preferences["speed_unit"] == "kt"
    dialog.layer_checks["observations"].setChecked(False)
    assert not dialog.preferences["layers"]["observations"]
    assert dialog.preferences["layers"]["tracks"]
    dialog.close()
