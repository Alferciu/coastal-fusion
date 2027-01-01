"""Regression checks for the native tracking composition boundary."""
from datetime import datetime, timezone
import math

import pytest
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.update import Update

from coastal_fusion.config import TrackingConfig
from coastal_fusion.domain import Observation, SensorContext
from coastal_fusion.tracking import FusionTracker


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def contexts():
    return {
        "ais": SensorContext("ais", "ais", "AIS", position_std_m=8),
        "radar": SensorContext("radar", "radar", "Radar", range_std_m=10, bearing_std_deg=.3),
        "eoir": SensorContext("eoir", "eoir", "EO/IR", bearing_std_deg=.4),
    }


def ais(report, origin, east=1000., north=500.):
    return Observation("ais", "ais", report, "public-object", origin, (east, north),
                       received_at=origin, identity="224000001")


def test_native_public_api_is_the_only_track_owner(monkeypatch):
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), contexts(), EPOCH)
    assert isinstance(tracker.native, MultiTargetTracker)
    assert tracker.native.detector is None
    calls = []
    original = tracker.native.update_tracker

    def observe(timestamp, detections):
        calls.append((timestamp, tuple(detections)))
        return original(timestamp, detections)

    monkeypatch.setattr(tracker.native, "update_tracker", observe)
    tracker.process_group([ais("a0", 0.)], 0.)
    tracker.process_group([ais("a5", 5., 1010., 505.)], 5.)
    assert len(calls) == 2
    assert tracker.native.detector_iter is None
    assert {data.track for data in tracker._tracks.values()} == tracker.native.tracks
    track = next(iter(tracker.native.tracks))
    assert tracker._tracks[track.id].track is track
    before = (len(track), track.timestamp)
    tracker.snapshot(20.)
    assert (len(track), track.timestamp) == before
    assert tracker.expire(35.) == []
    assert tracker.expire(35.001) == ["TR001"]
    assert tracker.native.tracks == set() and tracker._tracks == {}


def test_expiry_waits_for_other_sources_in_the_same_batch():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1, timeout=25), contexts(), EPOCH)
    tracker.process_group([ais("a10", 10., 1020., 510.)], 10.)
    unrelated = Observation("radar", "radar", "b35", "another-public-object", 35.,
        (math.atan2(-4000., 8000.), math.hypot(8000., -4000.)), received_at=35.)
    tracker.process_group([unrelated], 40.)
    assert {track.id for track in tracker.native.tracks} == {"TR001", "TR002"}
    decision = tracker.process_group([ais("a35", 35., 1070., 535.)], 40.)["a35"]
    assert decision[:2] == ("confirmed_update", "TR001")
    assert tracker.expire(40.) == []
    trace = next(item for item in tracker.snapshot(40.) if item.number == "TR001")
    assert trace.distinct_hits == 2
    assert trace.report_ids == ("a10", "a35")
    assert trace.state[1] == pytest.approx(2., abs=.02)
    assert trace.state[3] == pytest.approx(1., abs=.02)


def test_bounded_native_history_keeps_the_last_real_update():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1, timeout=25), contexts(),
                            EPOCH, retention_limit=8)
    tracker.process_group([ais("a0", 0.)], 0.)
    for index in range(1, 321):
        origin = index / 20.
        report = Observation("eoir", "eoir", f"e{index}", "direction-only", origin,
                             (math.atan2(500., 1000.),))
        assert tracker.process_group([report], origin)[report.report_id][0] == "associated"
    data = tracker._tracks["TR001"]
    assert data.track is next(iter(tracker.native.tracks))
    assert len(data.track.states) == len(data.track.metadatas) <= 8
    assert any(isinstance(state, Update) and state.hypothesis for state in data.track.states)
    assert len(data.report_ids) <= 8 and data.distinct_hit_count == 1
    trace = tracker.snapshot(20.)[0]
    assert trace.last_kinematic_at == 0. and trace.position_aoi == 20.
    assert trace.classification is None
    assert tracker.expire(30.) == []
    assert tracker.expire(30.001) == ["TR001"]
