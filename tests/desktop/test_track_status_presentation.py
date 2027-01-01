"""Optional UI phases and historical DROP marks never extend filter lifetime."""
from copy import deepcopy
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
import pytest
from coastal_fusion.i18n import tr

from tests.maps.test_map_gesture_regressions import scene, widget
from tests.recording_factory import write_current_recording


def fresh_scene():
    config, result, frame = scene()
    track = replace(frame.tracks[0], time=0, last_kinematic_at=0, predicted=False)
    frame = replace(frame, time=0, tracks=(track,))
    result.snapshots = [frame]
    return config, result, frame, track


def test_status_policy_is_opt_in_and_does_not_change_original_snapshots(widget):
    config, result, frame, track = fresh_scene()
    original = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    assert widget.display_track_status(track) == track.status
    widget.set_track_status_policy()
    assert widget.display_track_status(track, 0) == "Updated"
    assert widget.display_track_status(track, 5) == "Prediction"
    assert widget.display_track_status(track, 25) == "LOST"
    assert result.semantic_fingerprint() == original and track.status == frame.tracks[0].status
    assert widget.track_status_policy_description() == tr(
        "Activity uses the age of the last valid position update. Projecting a state to the publication time does not change that age.")
    widget.set_track_status_policy(None)
    assert widget.display_track_status(track, 25) == track.status


def test_timeout_limits_requested_prediction_cycles_and_last_kinematic_origin_controls_age(widget):
    config, result, frame, track = fresh_scene()
    widget.update_scene(frame, result, config)
    widget.set_track_status_policy(prediction_cycles=10, lost_cycles=1, drop_seconds=5)
    # With 5 s cycles and 25 s timeout, ten prediction cycles cannot exist.
    assert widget._track_policy_thresholds() == (5, 25, 25)
    updated_ais_position = replace(track, last_kinematic_at=22, identity_at=22, time=25, predicted=True)
    assert widget.display_track_status(updated_ais_position, 25) == "Updated"
    classification_only = replace(track, classification_at=25, classification="Small boat", time=25)
    assert widget.display_track_status(classification_only, 25) == "LOST"
    identity_only = replace(track, identity_at=25, time=25)
    assert widget.display_track_status(identity_only, 25) == "LOST"


def test_drop_is_bounded_visual_history_at_last_published_position_not_evaluation_input(widget):
    config, result, frame, track = fresh_scene()
    widget.set_track_status_policy(drop_seconds=5)
    widget.update_scene(frame, result, config)
    last = replace(track, time=25, state=(1050, 2, 525, 1), predicted=True)
    older_frame = replace(frame, time=25, tracks=(last,))
    result.snapshots.append(older_frame)
    widget.set_clock_time(25)
    widget.update_scene(older_frame, result, config)
    empty = replace(frame, time=30, tracks=())
    result.snapshots.append(empty)
    widget.set_clock_time(30)
    before = result.semantic_fingerprint()
    widget.update_scene(empty, result, config)
    marks = widget.dropped_track_marks()
    assert len(marks) == 1 and marks[0] == (last, 30, 35)
    assert widget.snapshot.tracks == () and widget.items_by_layer["dropped_tracks"]
    assert all(hit[0] != "track" for _, hit in widget._hits)
    position = QtCore.QPointF(last.state[0], last.state[2])
    view = widget.getViewBox()
    candidates = widget._selection_candidates(view.mapViewToScene(position))
    assert ("drop", last.number) in candidates
    assert widget._endpoint(position, ((0, ("drop", last.number)),))["kind"] == "point"
    widget.choose_object("drop", last.number)
    assert widget.selected_track == last.number
    widget.set_clock_time(33)
    assert widget.dropped_track_marks()[0][0].state == last.state
    assert result.semantic_fingerprint() == before and empty.metrics == widget.snapshot.metrics
    widget.set_clock_time(35)
    assert widget.dropped_track_marks() == () and not widget.items_by_layer.get("dropped_tracks")


def test_visual_drop_cache_is_capped_and_reset_on_rewind_and_new_session(widget):
    config, result, frame, track = fresh_scene()
    frame = replace(frame, tracks=tuple(replace(track, number=f"T{i:03d}") for i in range(450)))
    widget.set_track_status_policy(drop_seconds=10)
    widget.update_scene(frame, result, config)
    assert len(widget._visual_last_tracks) == 200
    widget.set_clock_time(30)
    widget.update_scene(replace(frame, time=30, tracks=()), result, config)
    assert len(widget.dropped_track_marks()) == 200
    widget.set_clock_time(0)
    widget.update_scene(frame, result, config)
    assert widget.dropped_track_marks() == ()
    widget.reset_session()
    assert widget.dropped_track_marks() == () and widget._visual_last_tracks == {}


def test_large_forward_seek_does_not_create_fresh_expired_drop_marks(widget):
    config, result, frame, track = fresh_scene()
    widget.set_track_status_policy(drop_seconds=5)
    widget.update_scene(frame, result, config)
    widget.set_clock_time(100)
    widget.update_scene(replace(frame, time=100, tracks=()), result, config)
    assert widget.dropped_track_marks() == ()


def test_replay_seek_uses_bounded_prior_published_position_without_future_frames(widget):
    config, result, frame, track = fresh_scene()
    last = replace(track, time=25, state=(1050, 2, 525, 1))
    empty = replace(frame, time=30, tracks=())
    future = replace(frame, time=100, tracks=(replace(track, time=100, state=(9000, 2, 9000, 1)),))
    result.snapshots = [frame, replace(frame, time=25, tracks=(last,)), empty, future]
    widget.set_track_status_policy()
    widget.update_scene(frame, result, config, 0)
    widget.set_clock_time(30)
    widget.update_scene(empty, result, config, 2)
    assert widget.dropped_track_marks()[0] == (last, 30, 35)


def test_drop_duration_edit_applies_to_existing_visual_mark_and_invalid_policy_rejected(widget):
    config, result, frame, track = fresh_scene()
    widget.set_track_status_policy(drop_seconds=5)
    widget.update_scene(frame, result, config)
    widget.set_clock_time(30)
    widget.update_scene(replace(frame, time=30, tracks=()), result, config)
    assert widget.dropped_track_marks()
    widget.set_track_status_policy(drop_seconds=0)
    assert widget.dropped_track_marks() == ()
    for values in ({"prediction_cycles": -1}, {"lost_cycles": 0}, {"drop_seconds": float("nan")}):
        with pytest.raises(ValueError):
            widget.set_track_status_policy(**values)


def test_recorded_drop_uses_its_expiry_event_and_freezes_the_last_lost_position(widget):
    config, result, frame, track = fresh_scene()
    earlier = replace(track, time=24, status="lost", predicted=True, state=(1030, 2, 515, 1))
    latest = replace(earlier, time=25, state=(1032, 2, 516, 1))
    frames = [replace(frame, time=24, tracks=(earlier,)), replace(frame, time=25, tracks=(latest,)),
              replace(frame, time=26, tracks=())]
    result.snapshots = frames
    result.control_messages = [dict(kind="track_expired", track_number=track.number,
                                    time=25.125, visual_period_s=2.5, visual_lifetime_s=2.5)]
    widget.set_track_status_policy()
    for index, sample in enumerate(frames):
        widget.set_clock_time(sample.time)
        widget.update_scene(sample, result, config, index)
        if sample.tracks:
            assert not widget.dropped_track_marks()
            assert widget.display_track_status(sample.tracks[0]) == "LOST"
            assert widget._point_batches["predictions"][0][:2] == (sample.tracks[0].state[0], sample.tracks[0].state[2])
    assert widget.dropped_track_marks() == ((latest, 25.125, 27.625),)
    assert widget._point_batches["dropped_tracks"][0][:2] == (1032, 516)
    widget.set_track_status_policy(drop_seconds=0)
    assert widget.dropped_track_marks() == ((latest, 25.125, 27.625),)
    widget.set_clock_time(27.625)
    assert not widget.items_by_layer.get("dropped_tracks")


def test_analysis_reads_exact_drop_lifetimes_and_recovers_marks_when_rewinding(qtbot, tmp_path):
    from coastal_fusion.analysis_panel import AnalysisPane

    config, _, frame, track = fresh_scene()
    config.fusion_period = 1.
    short = replace(track, number="TR001", time=25, predicted=True, state=(1032, 2, 516, 1))
    long = replace(short, number="TR002", state=(2032, 2, 716, 1))
    partial = replace(short, number="TR003", state=(3032, 2, 916, 1))
    frames = [replace(frame, time=float(second), tracks=() if second != 25 else (short, long, partial),
                      truth=(), metrics=replace(frame.metrics, time=float(second), gospa=None))
              for second in range(110)]
    expiry_events = [dict(kind="track_expired", track_number="TR001", time=25.125,
                          visual_lifetime_s=2.5),
                     dict(kind="track_expired", track_number="TR002", time=25.125,
                          visual_lifetime_s=80.),
                     dict(kind="track_expired", track_number="TR003", time=25.125)]
    path = write_current_recording(tmp_path / "drop-recording.sqlite", config, frames, events=expiry_events)
    pane = AnalysisPane({"coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.map.set_track_status_policy()
    try:
        pane.open_recording(path)
        pane.set_frame(26)
        assert {mark[0].number for mark in pane.map.dropped_track_marks()} == {"TR001", "TR002", "TR003"}
        pane.set_frame(28)
        assert set((mark[0].number, *mark[1:]) for mark in pane.map.dropped_track_marks()) == {
            ("TR002", 25.125, 105.125), ("TR003", 25.125, 30.125)}
        pane.set_frame(99)
        assert pane.map.dropped_track_marks() == ((long, 25.125, 105.125),)
        pane.set_frame(106)
        assert pane.map.dropped_track_marks() == ()
        pane.set_frame(99)
        assert pane.map.dropped_track_marks() == ((long, 25.125, 105.125),)
        pane.set_frame(26)
        assert {mark[0].number for mark in pane.map.dropped_track_marks()} == {"TR001", "TR002", "TR003"}
        assert pane.map.snapshot.tracks == ()
    finally:
        pane.close_recording()
