"""Regressions for reported destination, route and session-isolation failures."""

from copy import deepcopy
from dataclasses import asdict
import math

import pytest

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.simulation import ControlledWorld
from tests.simulation.test_interactive_simulation import local_simulator, recording_matches_batch


@pytest.mark.parametrize("initial,target", [
    ([0, 10, 0, 0], (100, 0)),
    ([0, 10, 0, 0], (0, 10)),
    ([0, 10, 0, 0], (-30, 0)),
    ([0, 2, 0, 1], (100, 50)),
])
def test_destination_arrival_stops_without_orbiting_and_preserves_motion_limits(initial, target):
    config = ScenarioConfig(duration=240, truth_step=1)
    config.vessels[0].initial_state = initial
    config.live_limits = {"max_speed": 10, "max_acceleration": 2, "max_turn_rate_deg": 15}
    config.control_events = [dict(time=0, vessel_id="vessel-1", action="target",
                                 east=target[0], north=target[1], speed=10)]
    world = ControlledWorld(config)
    states = [world.at(time)[0].state for time in range(241)]
    for previous, current in zip(states, states[1:]):
        previous_speed = math.hypot(previous[1], previous[3])
        current_speed = math.hypot(current[1], current[3])
        assert abs(current_speed - previous_speed) <= 2 + 1e-9
        assert current_speed <= 10 + 1e-9
        assert math.hypot(current[0] - previous[0], current[2] - previous[2]) <= (previous_speed + current_speed) / 2 + 1e-9
        if min(previous_speed, current_speed) > 1e-8:
            difference = math.atan2(current[3], current[1]) - math.atan2(previous[3], previous[1])
            difference = (difference + math.pi) % (2 * math.pi) - math.pi
            assert abs(difference) <= math.radians(15) + 1e-9
    assert math.hypot(states[-1][0] - target[0], states[-1][2] - target[1]) <= 1 + 1e-8
    assert math.hypot(states[-1][1], states[-1][3]) == 0
    assert states[-60:] == [states[-1]] * 60


def test_destination_at_current_position_decelerates_without_snapping_or_orbiting():
    config = ScenarioConfig(duration=60)
    config.vessels[0].initial_state = [0, 10, 0, 0]
    config.control_events = [dict(time=0, vessel_id="vessel-1", action="target", east=0, north=0, speed=10)]
    world = ControlledWorld(config)
    assert world.at(0)[0].state == (0, 10, 0, 0)
    assert world.at(1)[0].state == (9, 8, 0, 0)
    # A moving vessel cannot stop instantly at an already reached point. It
    # brakes over v²/(2a), preserving the existing physical acceleration bound.
    assert world.at(5)[0].state == (25, 0, 0, 0)
    assert world.at(60)[0].state == world.at(5)[0].state


def test_each_vessel_keeps_its_own_route_when_another_is_added_and_world_restarts():
    config = ScenarioConfig(duration=30)
    config.vessels[0].initial_state = [0, 0, 0, 0]
    config.vessels[0].waypoints = [dict(east=20, north=0, speed=2), dict(east=20, north=20, speed=2)]
    original_route = deepcopy(config.vessels[0].waypoints)
    config.vessels.append(VesselConfig(truth_id="second", initial_state=[100, 0, 100, 0], identity="224000002",
                                     waypoints=[dict(east=100, north=120, speed=4)]))
    before = config.to_dict()
    world = ControlledWorld(config)
    first = {point.truth_id: point.state for point in world.at(5)}
    assert first["vessel-1"] == (10, 2, 0, 0)
    assert first["second"] == (100, 0, 120, 0)
    world.at(30)
    assert config.vessels[0].waypoints == original_route
    assert config.to_dict() == before
    assert {point.truth_id: point.state for point in ControlledWorld(config).at(5)} == first


def test_controls_and_created_vessels_remain_in_their_recording_not_the_next_session(local_simulator):
    config = ScenarioConfig(duration=120, fusion_period=5, interactive=True)
    config.sensors = [sensor for sensor in config.sensors if sensor.kind == "ais"]
    config.vessels[0].initial_state = [1000, 10, 500, 0]
    base = config.to_dict()
    simulator, receiver = local_simulator(config)
    simulator.step_to(5)
    simulator.command("vessel-1", "target", east=1100, north=500, speed=10)
    simulator.command("created", "create", vessel=asdict(VesselConfig(
        truth_id="created", initial_state=[1500, 1, 700, 0], identity="224000002")))
    for time in range(6, 121):
        simulator.step_to(time)
        simulator.display_snapshot()  # Presentation queries cannot change recorded input.
    _, previous, _, _ = recording_matches_batch(receiver)
    assert config.to_dict() == base
    assert {point.truth_id for point in next(frame for frame in previous if frame.time == 120).truth} == {"vessel-1", "created"}
    fresh, _ = local_simulator(config)
    fresh.step_to(5)
    assert [point.truth_id for point in fresh.display_snapshot()["truth"]] == ["vessel-1"]
    assert fresh.display_snapshot()["truth"][0].state == (1050, 10, 500, 0)
    assert fresh.commands == ()
    assert fresh.configuration.control_events == []
    assert config.to_dict() == base


def test_ais_keeps_tracking_after_radar_coverage_ends_but_eoir_does_not_prevent_expiry():
    config = ScenarioConfig(duration=90, fusion_period=5)
    config.vessels[0].initial_state = [1000, 5, 0, 0]
    for source in config.sensors:
        source.period, source.offset = 5, 0
        source.max_range_m = {"radar": 1100, "ais": 1250, "eoir": 5000}[source.kind]
    result = run_experiment(config)
    radar = [report for report in result.reports if report.kind == "radar"]
    assert max(report.observed_at for report in radar) == 20
    assert max(report.observed_at for report in result.reports if report.kind == "ais") == 50
    frames = {frame.time: frame for frame in result.snapshots}
    middle = frames[40].tracks
    assert len(middle) == 1 and middle[0].confirmed
    assert middle[0].last_kinematic_at == 40 and middle[0].position_aoi == 0
    # Fixed AIS reports every 5 s. The last origin at 50 s enters LOST
    # at the third opportunity (65 s), then allows one interval of grace.
    for time, status in ((55, "confirmed"), (60, "coasting"), (65, "lost"), (70, "lost")):
        track = frames[time].tracks[0]
        assert track.number == "TR001" and track.last_kinematic_at == 50
        assert track.status == status
        assert track.maintenance == {"expected_until": 55, "lost_at": 65, "drop_at": 70}
        assert track.position_aoi == time - 50 and track.identity_aoi == time - 50
        assert track.classification_at == time and track.classification_aoi == 0
    assert frames[75].tracks == ()
    assert [(event["track_number"], event["time"]) for event in result.control_messages
            if event["kind"] == "track_expired"] == [("TR001", 70.1)]


def test_compatible_report_after_short_outage_updates_existing_track():
    config = ScenarioConfig(duration=40, fusion_period=5)
    config.sensors = [sensor for sensor in config.sensors if sensor.kind == "radar"]
    config.sensors[0].period, config.sensors[0].offset = 5, 0
    config.sensors[0].blackout_windows = [[20, 25]]
    result = run_experiment(config)
    returned = next(report for report in result.reports if report.observed_at == 30)
    assert returned.association == "confirmed_update" and returned.track_number == "TR001"
    assert {report.track_number for report in result.reports if report.track_number} == {"TR001"}


def test_tracking_diagnostics_observe_without_changing_the_recorded_experiment():
    from scripts.diagnose_tracking import configuration, diagnose

    config = configuration("straight", True)
    config.duration = 30
    expected = run_experiment(config)
    summary, details = diagnose(config)
    assert summary["fingerprint"] == expected.semantic_fingerprint()
    assert details and summary["confirmation_times"] == {"TR001": 10}
    assert summary["updates_outside_gate"] == []
    assert summary["initiated_with_compatible_track"] == []
    assert summary["covariance_or_distance_issues"] == []
    assert summary["internal_clock_order_issues"] == []
