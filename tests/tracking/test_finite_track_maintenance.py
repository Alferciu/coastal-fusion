"""Shared finite maintenance and causality across radar and AIS."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
import math

import pytest

from coastal_fusion.config import MetricConfig, ScenarioConfig, TrackingConfig
from coastal_fusion.domain import MetricPoint, Observation, RunResult, SensorContext, Snapshot, TruthPoint, snapshot_to_dict
from coastal_fusion.engine import run_experiment
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.maintenance import ais_support, maintenance_deadlines, maintenance_phase, revise_ais_support
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.session_protocol import public_configuration
from coastal_fusion.tracking import FusionTracker


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def position(report, origin, *, kind="ais", east=None, received=None, interval=None):
    east = 1000.+2*origin if east is None else east
    north = 500.+origin
    values = (east, north) if kind == "ais" else (math.atan2(north, east), math.hypot(east, north))
    return Observation(kind, kind, report, "public", origin, values,
        received_at=origin if received is None else received,
        identity="224000001" if kind == "ais" else None,
        ais_mode="nominal" if interval is not None else None,
        ais_class="B_CS" if interval is not None else None,
        velocity_enu=(2., 1.) if interval == 30 else (0., 1.) if interval == 180 else None,
        velocity_std_enu=(.005, .005) if interval is not None else None)


def tracker(**settings):
    contexts = {
        "ais": SensorContext("ais", "ais", "AIS", period=180),
        "radar": SensorContext("radar", "radar", "Radar", period=5),
        "eoir": SensorContext("eoir", "eoir", "EO/IR", period=4),
    }
    return FusionTracker(TrackingConfig(**settings), contexts, EPOCH)


def test_optional_source_bound_is_readable_but_never_propagates_or_changes_emission_period():
    partial = ScenarioConfig().to_dict()
    partial["sensors"][1].update(max_update_interval=180, period=30)
    scene = ScenarioConfig.from_dict(partial)
    assert scene.sensors[1].period == 30
    assert not hasattr(scene.sensors[1], "max_update_interval")
    assert "max_update_interval" not in scene.to_dict()["sensors"][1]
    public = public_configuration(scene)
    assert public["sensors"][1]["period"] == 30
    assert "max_update_interval" not in public["sensors"][1]
    assert not {"vessels", "seed", "truth_step", "control_events"} & public.keys()


def test_scenario_ignores_saved_reception_margin_and_keeps_lost_window(tmp_path):
    scenario = ScenarioConfig().to_scenario_dict()
    scenario["tracking"].update(ais_receive_margin_seconds=.75, ais_receive_delay_budget=9.,
                                ais_lost_max_seconds=4.)
    path = tmp_path / "existing-scenario.json"
    path.write_text(json.dumps(scenario), encoding="utf-8")
    config = ScenarioConfig.load_scenario(path)
    assert not hasattr(config.tracking, "ais_receive_margin_seconds")
    assert config.tracking.ais_lost_max_seconds == 4.
    config.save_scenario(path)
    updated = ScenarioConfig.load_scenario(path)
    for settings in (public_configuration(updated)["tracking"], updated.to_scenario_dict()["tracking"]):
        assert settings["ais_lost_max_seconds"] == 4.
        assert not {"ais_receive_margin_seconds", "ais_receive_delay_budget"} & settings.keys()


@pytest.mark.parametrize(("period", "deadline"), [(2., 8.), (5., 19.), (30., 94.)])
def test_configured_ais_lost_window_is_also_bounded_by_the_cadence(period, deadline):
    support = ais_support(0., period, lost_max_seconds=4.)
    assert support.lost_at == 3 * period
    assert support.drop_at == deadline


@pytest.mark.parametrize("period,origin", [(2.5, .13), (4., 13.48), (5., 4.27)])
def test_radar_sweep_deadlines_use_the_actual_origin(period, origin):
    fusion = tracker(confirmation_hits=1)
    fusion.contexts["radar"] = replace(fusion.contexts["radar"], period=period)
    item = position("p", origin, kind="radar", received=origin+.84)
    assert fusion.process_group([item], origin+1.)["p"][1] == "TR001"
    expected = dict(expected_until=origin + 3*period, lost_at=origin + 4*period, drop_at=origin + 5*period)
    point = fusion.snapshot(origin + 3*period)[0]
    assert point.predicted and point.status == "confirmed" and point.maintenance == expected
    assert point.position_aoi == pytest.approx(3*period) and point.kinematic_source_origins == (("radar", origin),)
    assert fusion.snapshot(origin + 3*period + .001)[0].status == "coasting"
    assert fusion.snapshot(origin + 4*period)[0].status == "lost"
    assert fusion.expire(origin + 5*period) == []
    removed = fusion.expire_with_timing(origin + 5*period + .001)
    assert list(removed) == ["TR001"] and removed["TR001"].visual_lifetime_s == 5.


@pytest.mark.parametrize("radar_period", [None, 1e308])
def test_unusable_periods_keep_finite_fallback_without_borrowing_publication_period(radar_period):
    radar, ais = tracker(confirmation_hits=1), tracker(confirmation_hits=1)
    radar.contexts["radar"] = replace(radar.contexts["radar"], period=radar_period)
    for fusion, kind in [(radar, "radar"), (ais, "ais")]:
        fusion.process_group([position("p", 13.48, kind=kind)], 15.)
    assert radar.snapshot(15.)[0].maintenance == maintenance_deadlines(13.48, 25.)
    assert ais.snapshot(15.)[0].maintenance == pytest.approx(
        {"expected_until": 19.48, "lost_at": 33.48, "drop_at": 43.48}
    )


def test_two_radars_with_different_periods_keep_independent_origins_and_fixed_drop_marker():
    fusion = tracker(confirmation_hits=1, radar_prediction_sweeps=2, radar_lost_sweeps=4,
                     radar_drop_sweeps=7, drop_display_seconds=8)
    fusion.contexts["radar_b"] = SensorContext("radar_b", "radar", "Radar B", period=2.5)
    first = position("a", 1.21, kind="radar")
    second = replace(position("b", 22.33, kind="radar"), source_id="radar_b")
    fusion.process_group([first], 1.21)
    assert fusion.snapshot(22.)[0].status == "lost"
    assert fusion.process_group([second], 23.)["b"][:2] == ("confirmed_update", "TR001")
    trace = fusion.snapshot(24.)[0]
    assert trace.status == "confirmed"
    assert dict(trace.kinematic_source_origins) == {"radar": 1.21, "radar_b": 22.33}
    assert trace.maintenance == pytest.approx({"expected_until": 27.33, "lost_at": 32.33, "drop_at": 39.83})
    assert fusion.expire(36.22) == []  # Radar A's own support has ended.
    assert fusion.expire(39.83) == []
    terminal = fusion.expire_with_timing(39.831)["TR001"]
    assert terminal.visual_period_s == 2.5 and terminal.visual_lifetime_s == 8.0
    assert fusion.snapshot(39.831) == () and not fusion.native.tracks


def test_lost_still_projects_motion_is_scored_and_recovers_without_identifier_change():
    fusion = tracker()
    origins = (.41, 5.41, 10.41)
    for origin in origins:
        item = position(f"r{origin}", origin, kind="radar")
        fusion.process_group([item], origin)
    native = next(iter(fusion.native.tracks))
    state_count = len(native)
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    first_time, second_time = 31.43, 33.76
    first, second = (fusion.snapshot(time)[0] for time in (first_time, second_time))
    assert first.status == second.status == "lost" and first.confirmed and second.confirmed
    assert first.predicted and second.predicted
    assert first.number == second.number == "TR001"
    assert first.last_kinematic_at == second.last_kinematic_at == origins[-1]
    assert first.position_aoi == pytest.approx(first_time-origins[-1])
    assert second.position_aoi == pytest.approx(second_time-origins[-1])
    assert second.state[0] > first.state[0] and second.state[2] > first.state[2]
    for trace, time in ((first, first_time), (second, second_time)):
        forecast = fusion.predictor.predict(native, timestamp=fusion._timestamp(time))
        assert trace.state == pytest.approx(forecast.state_vector[:, 0])
        truth = TruthPoint("independent", time, (1000.+2*time, 2., 500.+time, 1.), "boat", "external")
        error = math.hypot(trace.state[0]-truth.state[0], trace.state[2]-truth.state[2])
        assert evaluator.compute((trace,), (truth,), time) == pytest.approx((error, error**2, 0., 0.))
    assert len(native) == state_count and native.timestamp == fusion._timestamp(origins[-1])
    recovery = position("return", 34.23, kind="radar", received=34.56)
    assert fusion.process_group([recovery], 35.)["return"][:2] == ("confirmed_update", "TR001")
    recovered = fusion.snapshot(35.)[0]
    assert recovered.status == "confirmed" and recovered.report_ids[-1] == "return"
    assert recovered.position_aoi == pytest.approx(35.-34.23)
    assert fusion.expire(59.231) == ["TR001"]
    assert fusion.snapshot(59.231) == ()


@pytest.mark.parametrize("timeout", [.2, 5.0, 25.0])
def test_short_lifetimes_preserve_the_order_of_all_activity_intervals(timeout):
    deadlines = maintenance_deadlines(0., timeout)
    expected, lost, drop = (deadlines[key] for key in ("expected_until", "lost_at", "drop_at"))
    assert 0 < expected < lost < drop == timeout
    assert maintenance_phase(deadlines, expected) == "updated"
    assert maintenance_phase(deadlines, (expected+lost)/2) == "prediction"
    assert maintenance_phase(deadlines, lost) == "lost"
    assert maintenance_phase(deadlines, drop, confirmed=False) == "candidate"


def test_confirmed_lost_recovers_same_track_with_either_source_before_drop():
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("r0", 0., kind="radar")], 0.)
    point = fusion.snapshot(20.)[0]
    assert point.confirmed and point.predicted and point.status == "lost"
    assert fusion.expire(20.) == []
    assert fusion.process_group([position("a21", 21., received=22.)], 22.)["a21"][:2] == ("confirmed_update", "TR001")
    point = fusion.snapshot(22.)[0]
    assert point.status == "confirmed" and point.position_aoi == point.identity_aoi == 1
    assert point.report_ids == ("r0", "a21")
    assert dict(point.kinematic_source_origins) == {"radar": 0., "ais": 21.}
    assert fusion.expire(51.001) == ["TR001"]
    assert fusion.process_group([position("a52", 52.)], 52.)["a52"][1] == "TR002"


@pytest.mark.parametrize("interval", [30., 180.])
@pytest.mark.parametrize("lost_reports", [1, 2])
def test_nominal_ais_confirms_the_same_candidate_after_missing_reports(interval, lost_reports):
    fusion = tracker(confirmation_hits=3)
    first = 2.71
    for index, origin in enumerate((first, first+(lost_reports+1)*interval, first+(lost_reports+2)*interval)):
        assert fusion.expire(origin) == []
        report = position(f"a{index}", origin, interval=interval, east=1000. if interval == 180 else None)
        assert fusion.process_group([report], origin)[report.report_id][1] == "TR001"
        assert fusion.snapshot(origin)[0].confirmed == (index == 2)


@pytest.mark.parametrize("interval,expected,lost,drop", [
    (30., 43., 103., 113.),
    (180., 193., 553., 563.),
])
def test_nominal_ais_activity_phases_and_cap(interval, expected, lost, drop):
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("a", 13., interval=interval)], 15.)
    point = fusion.snapshot(expected)[0]
    assert point.status == "confirmed"
    assert point.maintenance == pytest.approx(dict(expected_until=expected, lost_at=lost, drop_at=drop))
    assert fusion.snapshot((expected+lost)/2)[0].status == "coasting"
    assert fusion.snapshot(lost)[0].status == "lost"
    assert fusion.expire(drop) == []
    assert fusion.expire(drop + .001) == ["TR001"]


@pytest.mark.parametrize("advertised,planned", [(None, 180.), (21.5, 21.5), (240., 180.)])
def test_autonomous_fixed_lab_flow_uses_public_period_and_bounded_lifetime(advertised, planned):
    fusion = tracker(confirmation_hits=1)
    item = replace(position("lab", 17.27), ais_mode="fixed", ais_fixed_period=advertised)
    fusion.process_group([item], 18.)
    deadline = 17.27+3*planned+10.
    assert fusion.snapshot(18.)[0].maintenance["drop_at"] == pytest.approx(deadline)
    assert fusion.pending_drop_upper_bound(item) == pytest.approx(deadline)
    assert fusion.expire(deadline) == []
    dropped = fusion.expire_with_timing(deadline+.01)["TR001"]
    assert dropped.visual_period_s is None and dropped.visual_lifetime_s == 5.


@pytest.mark.parametrize("origin,receipt,retained", [
    (102., 112.9, True), (103., 113., True), (103., 113.001, False),
    (103., 113.48, False), (102.13, 113., True), (103., 113.73, False),
])
def test_pending_and_native_assignment_enforce_the_same_receipt_boundary(origin, receipt, retained):
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("early", 13., interval=30.)], 14.)
    late_cycle = 114.31
    item = position("return", origin, interval=30., received=receipt)
    assert fusion.compatible_pending_tracks([item]) == ({"TR001"} if retained else set())
    decision = fusion.process_group([item], late_cycle)[item.report_id]
    assert decision[:2] == (("confirmed_update", "TR001") if retained else ("new_candidate", "TR002"))
    assert fusion.expire(late_cycle) == ([] if retained else ["TR001"])
    assert fusion.snapshot(late_cycle)[0].position_aoi == pytest.approx(late_cycle - origin)


def test_radar_support_does_not_reset_the_older_ais_information_origin():
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("a", 13., interval=30.)], 14.)
    fusion.process_group([position("r", 18.37, kind="radar")], 19.)
    trace = fusion.snapshot(20.)[0]
    assert trace.maintenance["drop_at"] == 113.
    assert trace.position_aoi == pytest.approx(20.-18.37)
    assert trace.identity_aoi == 7.
    assert dict(trace.kinematic_source_origins) == {"ais": 13., "radar": 18.37}


def test_revision_is_prospective_capped_and_not_repeated_for_one_ais_origin():
    initial = ais_support(13., 180.)
    assert revise_ais_support(initial, 30., 100.) is initial
    revised = revise_ais_support(initial, 30., 73.)
    assert revised.observed_at == initial.observed_at == 13.
    assert revised.revised_at == 73.
    assert (revised.expected_until, revised.lost_at, revised.drop_at) == (43., 103., 113.)
    assert revise_ais_support(revised, 180., 74.) is revised
    fast = ais_support(13., 30.)
    assert revise_ais_support(fast, 180., 50.).drop_at == 563.
    assert revise_ais_support(fast, 180., 113.01) is fast


def test_speed_used_to_infer_cadence_does_not_enter_the_native_filter():
    one, two = tracker(confirmation_hits=1), tracker(confirmation_hits=1)
    first = position("a", 13., interval=30.)
    second = replace(first, velocity_enu=(0., 0.))
    one.process_group([first], 14.)
    two.process_group([second], 14.)
    fast, slow = one.snapshot(20.)[0], two.snapshot(20.)[0]
    assert fast.maintenance["drop_at"] == 113. and slow.maintenance["drop_at"] == 563.
    assert fast.state == slow.state and fast.covariance == slow.covariance


def precise_radar_tracker():
    fusion = tracker(confirmation_hits=1)
    fusion.contexts["radar"] = replace(fusion.contexts["radar"], period=2.5,
                                       bearing_std_deg=.01, range_std_m=.2)
    return fusion


def test_first_nominal_ais_can_use_existing_radar_velocity_without_its_own_speed():
    fusion = precise_radar_tracker()
    for origin in (0., 2.5, 5., 7.5):
        fusion.process_group([position(f"r{origin}", origin, kind="radar", east=1000.+3*origin)], origin)
    report = replace(position("first_ais", 8.19, interval=30., east=1024.57),
                     velocity_enu=None, velocity_std_enu=None)
    assert fusion.process_group([report], 8.35)[report.report_id][:2] == ("confirmed_update", "TR001")
    trace = fusion.snapshot(10.)[0]
    assert trace.maintenance["drop_at"] == pytest.approx(108.19)
    assert trace.identity_aoi == pytest.approx(1.81)


@pytest.mark.parametrize("old_period,radar_speed,new_period", [(180., 3., 30.), (30., 0., 180.)])
def test_radar_votes_may_revise_supported_b_cs_regime_without_refreshing_ais(old_period, radar_speed, new_period):
    fusion = precise_radar_tracker()
    own_ais_speed = (0., 0.) if old_period == 180. else (3., 0.)
    first = replace(position("a", 0., interval=old_period), velocity_enu=own_ais_speed)
    fusion.process_group([first], 0.)
    original = fusion._tracks["TR001"].supports["ais"]
    for origin in (2.5, 5., 7.5, 10., 12.5, 15.):
        east = 1000. + radar_speed*origin
        report = Observation("radar", "radar", f"r{origin}", "public", origin,
                             (math.atan2(500., east), math.hypot(east, 500.)), received_at=origin)
        fusion.process_group([report], origin)
    revised = fusion._tracks["TR001"].supports["ais"]
    assert revised.period == new_period and revised.drop_at == 3*new_period+10.
    assert revised.observed_at == original.observed_at == 0.
    assert revised.revised_at == 7.5
    trace = fusion.snapshot(20.)[0]
    assert trace.identity_aoi == 20. and trace.position_aoi == 5.


def test_eoir_attributes_and_publication_do_not_renew_kinematic_deadlines():
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("a0", 0.)], 0.)
    initial = fusion.snapshot(0.)[0]
    report = Observation("eoir", "eoir", "e8", "direction-only", 8.,
        (math.atan2(500., 1000.),), received_at=9., classification="Small boat")
    assert fusion.process_group([report], 9.)["e8"][0] == "attribute_update"
    point = fusion.snapshot(9.)[0]
    assert point.maintenance == initial.maintenance
    assert point.last_kinematic_at == 0 and point.classification_at == 8
    assert point.position_aoi == 9 and point.classification_aoi == 1
    assert point.kinematic_source_origins == (("ais", 0.),)
    state_count = len(next(iter(fusion.native.tracks)))
    for time in range(10, 31):
        fusion.snapshot(time)
    assert len(next(iter(fusion.native.tracks))) == state_count
    assert fusion.snapshot(30.)[0].maintenance == initial.maintenance


@pytest.mark.parametrize("receipt,association", [(25., "attribute_update"), (25.01, "unassociated")])
def test_eoir_neither_revives_an_expired_track_nor_protects_it_pending(receipt, association):
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("r0", 0., kind="radar")], 0.)
    bearing = Observation("eoir", "eoir", "bearing", "direction-only", 24.9,
        (math.atan2(500., 1000.),), received_at=receipt, classification="Small boat")
    assert fusion.compatible_pending_tracks([bearing]) == set()
    assert fusion.process_group([bearing], 25.1)[bearing.report_id][0] == association
    assert fusion.expire(25.1) == ["TR001"]


def test_pending_compatibility_protects_only_compatible_tracks_without_rejuvenation():
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("a0", 0., east=1000.), position("b0", 0., east=10000.)], 0.)
    before = tuple(asdict(point) for point in fusion.snapshot(4.))
    protected = fusion.compatible_pending_tracks([position("pending", 4., east=1008.)])
    assert protected == {"TR001"}
    assert tuple(asdict(point) for point in fusion.snapshot(4.)) == before
    assert fusion.expire(30.1, protected_numbers=protected) == ["TR002"]
    assert fusion.expire(30.1) == ["TR001"]


@pytest.mark.parametrize("policy", ["reference", "available"])
def test_bootstrap_observation_expires_on_same_logical_heartbeat_under_different_publications(policy):
    config = ScenarioConfig(duration=30., temporal_mode=policy, fusion_period=1.)
    config.sensors = config.sensors[:1]
    config.tracking.confirmation_hits = 1
    # Ignore all opportunities after the bootstrap without changing the radar's period.
    config.sensors[0].period = 5.
    config.sensors[0].blackout_windows = [(1., 30.)]
    fast = run_experiment(config)
    slow = run_experiment(replace(config, fusion_period=5.))
    drops = lambda result: [(row["track_number"], row["time"]) for row in result.control_messages
                            if row["kind"] == "track_expired"]
    assert drops(fast) == drops(slow) == [("TR001", 25.1)]
    assert fast.snapshots[25].tracks and not fast.snapshots[26].tracks
    assert [frame.tracks for frame in fast.snapshots[::5]] == [frame.tracks for frame in slow.snapshots]


def test_metadata_round_trip_and_partial_snapshot_defaults(tmp_path):
    fusion = tracker(confirmation_hits=1)
    fusion.process_group([position("a0", 0.)], 0.)
    point = fusion.snapshot(1.)[0]
    metric = MetricPoint(1., None, None, None, None, None, 1, 0)
    frame = Snapshot(1., (point,), (), metric, 0.)
    assert RunResult("test", {}, snapshots=[frame]).to_dict()["snapshots"][0]["tracks"][0]["maintenance"] == point.maintenance
    path = tmp_path/"recording.sqlite"
    store = RecordingStore(path, {}, "session")
    store.write_snapshot(frame)
    store.close()
    with RecordingReader(path) as reader:
        assert asdict(reader.snapshot(0)) == asdict(frame)
    partial = replace(frame, tracks=(replace(point, maintenance=None, kinematic_source_origins=()),))
    assert "maintenance" not in snapshot_to_dict(partial)["tracks"][0]
    assert "kinematic_source_origins" not in RunResult("r", {}, [partial]).to_dict()["snapshots"][0]["tracks"][0]
