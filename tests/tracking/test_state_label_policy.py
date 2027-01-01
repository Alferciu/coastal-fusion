"""Exercise display boundaries without changing causal tracking decisions."""

from dataclasses import replace
from datetime import datetime, timezone
import math

import pytest

from coastal_fusion.config import MetricConfig, TrackingConfig
from coastal_fusion.domain import Observation, SensorContext, TruthPoint
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.maintenance import ais_support, revise_ais_support
from coastal_fusion.recording import RecordingReader
from coastal_fusion.tracking import FusionTracker
from tests.reception.test_adaptive_deadline_boundaries import advance, send_at
from tests.reception.test_available_tcp_processing import commit_initial, public_input_configuration, tcp_session


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def radar_position(origin, source="radar", *, static=False):
    east, north = (1000., 500.) if static else (1000. + 2 * origin, 500. + origin)
    return Observation(source, "radar", f"{source}-{origin}", "receiver-report", origin,
                       (math.atan2(north, east), math.hypot(east, north)), received_at=origin)


def ais_position(origin, **profile):
    return Observation("ais", "ais", f"ais-{origin}", "receiver-report", origin,
                       (1000., 500.), received_at=origin, identity="224000001", **profile)


def incorporate(fusion, observation, time=None):
    return fusion.process_group([observation], observation.received_at if time is None else time)[observation.report_id]


@pytest.mark.parametrize("period", [2.5, 4., 5.])
@pytest.mark.parametrize("missed", [1, 2, 3])
def test_radar_one_or_two_misses_do_not_change_label_but_three_start_coasting(period, missed):
    radar = SensorContext("radar", "radar", "Radar", period=period)
    fusion = FusionTracker(TrackingConfig(), {radar.source_id: radar}, EPOCH)
    for index in range(3):
        origin = .125 + index * period
        assert incorporate(fusion, radar_position(origin))[1] == "TR001"
    last = origin
    updated = fusion.snapshot(last + missed * period)[0]
    assert updated.confirmed and updated.status == "confirmed" and updated.predicted
    assert updated.position_aoi == pytest.approx(missed * period)
    assert updated.maintenance == pytest.approx({"expected_until": last + 3 * period,
                                                 "lost_at": last + 4 * period, "drop_at": last + 5 * period})
    during_gap = fusion.snapshot(last + missed * period + .001)[0]
    assert during_gap.status == ("coasting" if missed == 3 else "confirmed")
    assert during_gap.last_kinematic_at == last
    returned_at = last + (missed + 1) * period
    assert fusion.snapshot(returned_at)[0].status == ("lost" if missed == 3 else "confirmed")
    assert incorporate(fusion, radar_position(returned_at))[:2] == ("confirmed_update", "TR001")
    returned = fusion.snapshot(returned_at)[0]
    assert returned.status == "confirmed" and returned.position_aoi == 0.


@pytest.mark.parametrize(("elapsed", "phase"), [(17.5, "coasting"), (22.5, "lost")])
def test_compatible_radar_return_inside_prediction_or_lost_keeps_confirmation(elapsed, phase):
    radar = SensorContext("radar", "radar", "Radar", period=5.)
    fusion = FusionTracker(TrackingConfig(), {radar.source_id: radar}, EPOCH)
    for origin in (.125, 5.125, 10.125):
        assert incorporate(fusion, radar_position(origin))[1] == "TR001"
    returned_at = origin + elapsed
    held, = fusion.snapshot(returned_at)
    assert held.status == phase and held.confirmed and held.predicted
    assert held.position_aoi == elapsed and held.last_kinematic_at == origin

    assert incorporate(fusion, radar_position(returned_at))[:2] == ("confirmed_update", held.number)
    recovered, = fusion.snapshot(returned_at)
    assert recovered.status == "confirmed" and recovered.confirmed and not recovered.predicted
    assert recovered.position_aoi == 0. and recovered.last_kinematic_at == returned_at


@pytest.mark.parametrize(("ais_class", "speed", "profile", "period", "expected", "lost", "drop"), [
    ("A", 15., "nominal", 2., 2., 6., 8.),
    ("A", 3., "nominal", 10., 10., 30., 40.),
    ("B_CS", 3., "nominal", 30., 30., 90., 100.),
    ("B_CS", 0., "nominal", 180., 180., 540., 550.),
    (None, None, "fixed", 5., 5., 15., 20.),
    (None, None, "fixed", 4.5, 4.5, 13.5, 18.),
    (None, None, "fixed", 240., 180., 540., 550.),
    (None, None, None, None, 6., 20., 30.),
])
def test_ais_phase_window_preserves_prediction_and_inclusive_drop(ais_class, speed, profile, period,
                                                                 expected, lost, drop):
    ais = SensorContext("ais", "ais", "Coastal receiver")
    fusion = FusionTracker(TrackingConfig(confirmation_hits=1), {ais.source_id: ais}, EPOCH)
    origin = 13.125
    observed = ais_position(origin, ais_mode=profile, ais_class=ais_class,
                            ais_fixed_period=period if profile == "fixed" else None,
                            navigation_status="under_way" if ais_class == "A" else None,
                            velocity_enu=(speed, 0.) if speed is not None else None,
                            velocity_std_enu=(.01, .01) if speed is not None else None)
    assert incorporate(fusion, observed)[1] == "TR001"
    expected, lost, drop = origin + expected, origin + lost, origin + drop
    forecast = fusion.snapshot(expected)[0]
    assert forecast.status == "confirmed" and forecast.predicted
    assert forecast.maintenance == {"expected_until": expected, "lost_at": lost, "drop_at": drop}
    assert fusion.snapshot(expected + .001)[0].status == "coasting"
    assert fusion.snapshot(lost - .001)[0].status == "coasting"
    terminal = fusion.snapshot(lost)[0]
    assert terminal.status == "lost" and terminal.predicted
    assert terminal.position_aoi == terminal.identity_aoi == lost - origin
    assert fusion.expire(drop) == []
    assert fusion.expire_with_timing(drop + .001)["TR001"].visual_lifetime_s == 5.
    assert fusion.snapshot(drop + .001) == ()


def test_ais_revision_guard_uses_remaining_opportunity_not_the_lost_label():
    initial = ais_support(13., 180.)
    # At u+2J one opportunity remains for J=30. LOST starts at u+90.
    revised = revise_ais_support(initial, 30., 73.)
    assert (revised.drop_at, revised.lost_at, revised.revised_at) == (113., 103., 73.)
    assert revise_ais_support(initial, 30., 73.001) is initial
    assert revise_ais_support(initial, 30., 92.) is initial


def test_mixed_phases_and_terminal_marker_preserve_independent_sensor_support():
    settings = TrackingConfig(confirmation_hits=1, drop_display_seconds=3.5)
    sources = {"ais": SensorContext("ais", "ais", "AIS receiver"),
               "radar": SensorContext("radar", "radar", "Short period radar", period=2.5),
               "long": SensorContext("long", "radar", "Long period radar", period=4.)}
    fusion = FusionTracker(settings, sources, EPOCH)
    for report in (ais_position(0., ais_mode="fixed", ais_fixed_period=180.),
                   radar_position(523.75, "long", static=True), radar_position(528.5, static=True)):
        assert incorporate(fusion, report)[1] == "TR001"
    updated = fusion.snapshot(536.)[0]
    assert updated.maintenance == {"expected_until": 536., "lost_at": 540., "drop_at": 550.}
    assert updated.status == "confirmed" and updated.predicted
    assert updated.identity_aoi == 536. and updated.position_aoi == 7.5
    assert updated.kinematic_supports["ais"] == {"name": "AIS receiver", "kind": "ais",
                                                "period": 180., "observed_at": 0.,
                                                "expected_until": 180., "lost_at": 540., "drop_at": 550.}
    assert updated.kinematic_supports["radar"]["expected_until"] == 536.
    assert updated.kinematic_supports["long"]["drop_at"] == 543.75
    assert fusion.snapshot(536.001)[0].status == "coasting"
    assert fusion.snapshot(539.75)[0].status == "coasting"
    assert fusion.snapshot(540.)[0].status == "lost"
    assert fusion.snapshot(544.)[0].number == "TR001"
    assert fusion.expire(550.) == []
    marker = fusion.expire_with_timing(550.001)["TR001"]
    assert marker.visual_lifetime_s == 3.5 and marker.visual_period_s is None


def test_radar_phase_changes_leave_prediction_covariance_and_gospa_identical():
    radar = SensorContext("radar", "radar", "Radar", period=5.)
    new = FusionTracker(TrackingConfig(), {radar.source_id: radar}, EPOCH)
    old = FusionTracker(TrackingConfig(radar_prediction_sweeps=1, radar_lost_sweeps=3),
                        {radar.source_id: radar}, EPOCH)
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    for origin in (.125, 5.125, 10.125):
        observation = radar_position(origin)
        assert incorporate(new, observation) == incorporate(old, observation)
    for time in (17., 26., 31., 35.125):
        (before,), (after,) = old.snapshot(time), new.snapshot(time)
        assert after == replace(before, status=after.status, maintenance=after.maintenance,
                                kinematic_supports=after.kinematic_supports)
        assert after.predicted and after.position_aoi == time - 10.125
        truth = TruthPoint("independent", time, (1000.+2*time, 2., 500.+time, 1.), "boat", "external")
        assert evaluator.compute((before,), (truth,), time) == evaluator.compute((after,), (truth,), time)
    assert old.snapshot(17.)[0].status == "coasting" and new.snapshot(17.)[0].status == "confirmed"
    assert old.snapshot(26.)[0].status == "lost" and new.snapshot(26.)[0].status == "coasting"
    assert old.snapshot(31.)[0].status == new.snapshot(31.)[0].status == "lost"
    assert old.expire(35.126) == new.expire(35.126) == ["TR001"]


def test_candidate_at_deadline_keeps_identifier_until_third_accepted_hit():
    ais = SensorContext("ais", "ais", "AIS receiver")
    fusion = FusionTracker(TrackingConfig(), {ais.source_id: ais}, EPOCH)
    initial = ais_position(.125, ais_mode="fixed", ais_fixed_period=2.)
    assert incorporate(fusion, initial)[:2] == ("new_candidate", "TR001")
    assert fusion.snapshot(5.5)[0].status == "candidate"
    deadline = 8.125
    second = replace(ais_position(6., ais_mode="fixed", ais_fixed_period=2.), received_at=deadline)
    protect = fusion.compatible_pending_tracks([second])
    assert protect == {"TR001"}
    assert fusion.expire(9., protected_numbers=protect) == []
    pending = fusion.snapshot(9.)[0]
    assert pending.status == "candidate" and pending.position_aoi == 8.875
    assert incorporate(fusion, second, 9.)[:2] == ("candidate_update", "TR001")
    third = ais_position(10., ais_mode="fixed", ais_fixed_period=2.)
    assert incorporate(fusion, third)[1] == "TR001"
    confirmed = fusion.snapshot(10.)[0]
    assert confirmed.status == "confirmed" and confirmed.distinct_hits == 3


@pytest.mark.parametrize("policy", ["reference", "available"])
@pytest.mark.parametrize(("receipt", "expected_id"), [(22.5, "TR001"), (22.501, "TR002")])
def test_tcp_batch_updates_before_publishing_and_preserves_receipt_boundary(tmp_path, policy, receipt, expected_id):
    config = public_input_configuration(period=1., kinds=("radar",))
    config.sensors[0].period = 2.5
    config.temporal_mode = policy
    config.cycle_interval = 2.5 if policy == "reference" else None
    with tcp_session(tmp_path, config, history_limit=40) as (receiver, control, (radar,)):
        commit_initial(control, (radar,), detections=False)
        first = radar.observation(2.5, sequence=1)
        send_at(control, radar, first, sent=2.5, received=2.5)
        advance(control, 9.)
        assert receiver.latest_snapshot.tracks[0].status == "confirmed"
        assert receiver.latest_snapshot.tracks[0].position_aoi == 6.5

        # At u+3P the new report is already available in the step that publishes t=10.
        second = radar.observation(10., sequence=2)
        send_at(control, radar, second, sent=10., received=10.)
        advance(control, 22.)
        third = radar.observation(22.5, sequence=3)
        send_at(control, radar, third, sent=22.5, received=receipt)
        advance(control, 26.)
        with RecordingReader(receiver.recording_path) as reader:
            track, = reader.snapshot(10).tracks
            origin_at_publication = 10. if policy == "reference" else 2.5
            assert track.number == "TR001" and track.last_kinematic_at == origin_at_publication
            assert track.position_aoi == 10. - origin_at_publication
            assert track.status == "confirmed"
            assert reader.snapshot(11).tracks[0].last_kinematic_at == 10.
            assert reader.snapshot(18).tracks[0].status == "coasting"
            assert reader.snapshot(20).tracks[0].status == "lost"
            assert reader.report(third.report_id).track_number == expected_id
            removals = [event for event in reader.events() if event.get("kind") == "track_expired"]
            if expected_id == "TR001":
                assert removals == []
            else:
                assert len(removals) == 1 and removals[0]["track_number"] == "TR001"
                assert removals[0]["visual_lifetime_s"] == 5.
