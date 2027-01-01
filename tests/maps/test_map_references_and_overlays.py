"""Presentation regressions: shared geometry, simple symbols and isolated overlays."""
from copy import deepcopy
from dataclasses import replace
import math

import pytest
from PySide6 import QtCore, QtGui

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, RunResult, Snapshot, TruthPoint
from coastal_fusion.map_view import TRACK_GREEN, TRACK_PREDICTION, TRACK_LOST, TRACK_DROP, track_appearance
from coastal_fusion.i18n import tr
from tests.maps.test_map_view import map_widget, track, experiment


@pytest.mark.parametrize("kind", ["radar", "eoir"])
def test_moving_sensor_uses_the_same_provisional_centre_for_every_handle(map_widget, kind):
    config = ScenarioConfig()
    sensor = next(item for item in config.sensors if item.kind == kind)
    sensor.heading_deg, sensor.fov_deg = 30., 120.
    map_widget.set_simulator_context(True)
    map_widget.set_editing_enabled(True)
    map_widget.update_scene(None, None, config)
    map_widget._select_editable([("sensor", sensor.source_id)])
    original = deepcopy(config.to_dict())
    first = map_widget._sector_handles(sensor)
    map_widget._editor_gesture = {"kind": "move", "start": (0., 0.), "current": (150., -75.)}
    map_widget.refresh()
    moved = map_widget._sector_handles(sensor)
    assert all(actual == pytest.approx((east+150., north-75.))
               for actual, (east, north) in zip(moved, first))
    assert all(point[:2] == pytest.approx(expected)
               for point, expected in zip(map_widget._point_batches["sector_handles"], moved))
    assert (sensor.east+150., sensor.north-75.) in [point[:2] for point in map_widget._point_batches["sensors"]]
    assert config.to_dict() == original
    map_widget.cancel_active_tool()
    assert map_widget._sector_handles(sensor) == first


@pytest.mark.parametrize("confirmed,predicted", [(False, False), (False, True), (True, False), (True, True)])
def test_circular_tracks_keep_confirmation_independent_of_prediction_style(map_widget, confirmed, predicted):
    config, result = experiment()
    current = replace(track(), confirmed=confirmed, predicted=predicted)
    result.snapshots[1] = replace(result.snapshots[1], tracks=(current,))
    before = deepcopy(result.to_dict())
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    layer = "predictions" if predicted else "confirmed" if confirmed else "candidates"
    point = map_widget._point_batches[layer][0]
    assert point[2] == "o"
    assert point[4] == QtGui.QColor(TRACK_PREDICTION if predicted else TRACK_GREEN).rgba()
    assert point[6] is (confirmed and not predicted)
    assert bool(map_widget.items_by_layer.get("prediction_state")) is predicted
    if confirmed and predicted:
        label = map_widget._track_label(current)
        assert tr("Confirmed") not in label and tr("Prediction") in label
    assert result.to_dict() == before


def test_lost_circle_is_hollow_without_forgetting_confirmation_and_drop_is_grey(map_widget):
    config, result = experiment()
    current = replace(track(), predicted=True, last_kinematic_at=0.)
    result.snapshots[1] = replace(result.snapshots[1], tracks=(current,))
    map_widget.set_track_status_policy(prediction_cycles=0, lost_seconds=5.)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    point = map_widget._point_batches["predictions"][0]
    assert point[2] == "o" and point[4] == QtGui.QColor(TRACK_LOST).rgba() and not point[6]
    assert current.confirmed and tr("Confirmed") not in map_widget._track_label(current)
    assert "LOST" in map_widget._track_label(current)
    assert not map_widget.items_by_layer.get("prediction_state")
    legend_tracks = next(entries for title, entries in map_widget._legend._groups if title == tr("Tracks"))
    assert ("x", TRACK_DROP, False, tr("DROP")) in legend_tracks
    assert track_appearance(True, predicted=True, lost=True) == ("o", TRACK_LOST, False, False)


@pytest.mark.parametrize("kind", ["radar", "ais"])
def test_source_report_glyph_is_uniform_but_original_decisions_remain(map_widget, kind):
    config, result = experiment()
    sensor = next(item for item in config.sensors if item.kind == kind)
    decisions = [("incorporated", "new_candidate"), ("incorporated", "candidate_update"),
                 ("incorporated", "confirmed_update"), ("rejected_out_of_sequence", ""),
                 ("duplicate", ""), ("invalid", "")]
    result.reports = [ReportRecord(f"report-{index}", sensor.source_id, kind, 7., 7., 0.,
        sent_at=7., received_at=8., incorporated_at=10. if status == "incorporated" else None,
        decision_at=10., status=status, association=association, values=(.3+index*.01, 1100.) if kind == "radar" else (1000.+index*10., 500.))
        for index, (status, association) in enumerate(decisions)]
    before = deepcopy(result.to_dict())
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    points = map_widget._point_batches[kind]
    assert len(points) == len(decisions)
    assert {point[2] for point in points} == {"+" if kind == "radar" else "s"}
    assert all(point[6] for point in points)
    assert not map_widget.items_by_layer.get("observation_states")
    assert not map_widget.items_by_layer.get("report_selection")
    assert tr("Report states") not in [title for title, _ in map_widget._legend._groups]
    map_widget.set_selected_report(result.reports[-1].report_id)
    assert map_widget.items_by_layer.get("report_selection")
    assert result.to_dict() == before


def test_estimated_history_breaks_at_absence_and_execution_changes(map_widget):
    config = ScenarioConfig()
    frames = [Snapshot(time, traces, (), MetricPoint(time, None, None, None, None, None, len(traces), 0), time,
                       execution_id=execution)
              for time, traces, execution in [(0., (track(0., 0.),), "A"), (5., (track(5., 5.),), "A"),
                                               (10., (), "A"), (15., (track(15., 15.),), "A"),
                                               (20., (track(20., 200.),), "B")]]
    result = RunResult("segments", config.to_dict(), snapshots=frames)
    map_widget.update_scene(frames[3], result, config, 3)
    data = list(map_widget.items_by_layer["history"][0].xData)
    assert data[:2] == [0., 5.] and math.isnan(data[2]) and data[3] == 15.
    map_widget.update_scene(frames[4], result, config, 4)
    assert list(map_widget.items_by_layer["history"][0].xData) == [200.]
    map_widget.update_scene(frames[2], result, config, 2)
    assert not map_widget.items_by_layer.get("history")


def test_reference_animation_changes_only_its_pooled_layer_and_does_not_advance_clock(map_widget, monkeypatch):
    config, result = experiment()
    reference = TruthPoint("vessel-1", 10., (1000., 2., 500., 1.), "Small boat", "224000001")
    map_widget.set_editing_enabled(False)
    map_widget.set_reference_visibility(True)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    before = deepcopy(result.to_dict())
    camera = deepcopy(map_widget.getViewBox().viewRange())
    tracked_items = list(map_widget.items_by_layer["confirmed"])
    scientific_time = map_widget.presentation_now
    forbidden = lambda: pytest.fail("A reference-only update must not redraw scientific or background layers")
    monkeypatch.setattr(map_widget, "_draw_background", forbidden)
    monkeypatch.setattr(map_widget, "_draw_sensors", forbidden)
    monkeypatch.setattr(map_widget, "_draw_observations", forbidden)
    monkeypatch.setattr(map_widget, "_draw_tracks", forbidden)
    map_widget.set_visual_reference((reference,), presented_at=10.)
    first_scatter = map_widget.items_by_layer["truth"][0]
    moved = replace(reference, time=10.25, state=(1000.5, 2., 500.25, 1.))
    map_widget.set_visual_reference((moved,), presented_at=10.25)
    assert map_widget.items_by_layer["truth"][0] is first_scatter
    assert map_widget._point_batches["truth"][0][:2] == (1000.5, 500.25)
    assert map_widget.reference_presented_at == 10.25
    assert map_widget.presentation_now == scientific_time
    assert map_widget.items_by_layer["confirmed"] == tracked_items
    assert map_widget.getViewBox().viewRange() == camera
    assert result.to_dict() == before
    map_widget.set_visual_reference((), presented_at=None)
    assert not map_widget.items_by_layer.get("truth")
    assert not any(item.isVisible() for (layer, *_), item in map_widget._item_pool.items() if layer == "truth")
    assert not any(hit[1][0] == "vessel" for hit in map_widget._hits)
