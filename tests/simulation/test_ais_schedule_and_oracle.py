"""AIS scheduling, unchanged physical bounds and the AIS demonstration."""
from tests.paths import PROJECT_ROOT
from tests.scientific_cases import SCIENTIFIC_FOLDER
from dataclasses import asdict
from hashlib import sha256
import json
import math

import pytest
from google.protobuf import text_format

from coastal_fusion.ais_schedule import AisCadence, KNOT_MPS, nominal_interval
from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.protocol import SapientMessage
from coastal_fusion.simulation import ControlledWorld, SourceSimulator
from scripts.compare_recording_science import without_capture_identity, without_report_wall_metadata
from tests.simulation.test_fixed_cadence_demonstration import _service_run


FIXTURES = SCIENTIFIC_FOLDER
EXAMPLE = PROJECT_ROOT / "scenarios" / "Examples" / "cartagena_demonstration.json"
REFERENCE = FIXTURES / "cartagena_ais_reference.json"
EQUIPMENT = {"entering": "A", "leaving": "A", "crossing-east": "B_SO",
             "crossing-north": "B_CS", "turning": "none", "recovery": "B_SO"}
# Reference digests cover report inputs and trajectories before the outage.
REFERENCE_PRE_OUTAGE_DIVERGENCE = "eb00e54e6084663c1654b9aa6d7e4455f57377c0ab56f1efc589280976278160"
REFERENCE_REPORT_INPUTS = "cac97820cc18bbe73488d58535bf37f2565a1658a0b5da8e4213a2b99e673e5a"
REFERENCE_REPORT_FIELDS = ("report_id", "source_id", "kind", "observed_at", "scheduled_send_at",
                    "requested_delay", "sent_at", "received_at", "incorporated_at", "decision_at",
                    "effective_delay", "status", "values", "identity", "classification", "payload_bytes",
                    "message_text", "observed_local_at", "observed_utc")


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def scientific_payload(frames, reports):
    """Compare the current public snapshot contract without capture identity or wall time."""
    from coastal_fusion.domain import snapshot_to_dict
    return {"snapshots": [without_capture_identity(snapshot_to_dict(frame)) for frame in frames],
            "reports": [without_report_wall_metadata(asdict(row)) for row in sorted(
                reports, key=lambda row: (row.observed_at, row.source_id, row.report_id))]}


def reference_snapshot_contract(frames, reports):
    """Project the snapshots onto the reference fields.

    The reference excludes maintenance metadata and labels projected tracks
    as coasting. Compare trajectories through second 90.
    """
    payload = scientific_payload(frames, reports)
    for frame in payload["snapshots"]:
        for track in frame["tracks"]:
            track.pop("maintenance", None)
            track.pop("kinematic_source_origins", None)
            track.pop("kinematic_supports", None)
            track["status"] = (("coasting" if track["predicted"] else "confirmed")
                               if track["confirmed"] else "candidate")
    return payload


def reference_report_inputs(reports):
    """Project reports onto the reference wire inputs and admission timings."""
    inputs = []
    for report in reports:
        fields = {key: report[key] for key in REFERENCE_REPORT_FIELDS}
        if fields["kind"] == "ais":
            message = text_format.Parse(fields["message_text"], SapientMessage())
            message.detection_report.ClearField("enu_velocity")
            message.ClearField("additional_information")
            message.ClearField("additional_information")
            fields["message_text"] = str(message)
            fields["payload_bytes"] = message.ByteSize()
        inputs.append(fields)
    return inputs


@pytest.mark.parametrize("kind,knots,status,turning,seconds", [
    ("A", 0, "under_way", False, 10), ("A", 3, "at_anchor", False, 180),
    ("A", 3.001, "at_anchor", False, 10), ("A", 14, "under_way", False, 10),
    ("A", 14, "under_way", True, 10/3), ("A", 14.001, "under_way", False, 6),
    ("A", 23, "under_way", False, 6), ("A", 23, "under_way", True, 2),
    ("A", 23.001, "under_way", False, 2), ("A", 0, "moored", False, 180),
    ("B_SO", 2, "under_way", False, 180), ("B_SO", 2.001, "under_way", False, 30),
    ("B_SO", 14, "under_way", True, 30), ("B_SO", 14.001, "under_way", False, 15),
    ("B_SO", 23, "under_way", True, 5), ("B_SO", 23.001, "under_way", False, 5),
    ("B_CS", 2, "under_way", False, 180), ("B_CS", 2.001, "under_way", False, 30),
    ("B_CS", 14, "under_way", False, 30), ("B_CS", 14.001, "under_way", False, 15),
    ("B_CS", 25, "under_way", True, 15), ("B_CS", 10, "moored", False, 30),
    ("none", 10, "under_way", False, None),
])
def test_itu_nominal_boundaries_and_cs_annex6_override(kind, knots, status, turning, seconds):
    # M.1371-6 Annex 1 Tables 1/2 and Annex 6 A6-3.5.2. In particular,
    # CS above 14 kt is 15 s; the 30-second nominal table row has note 4.
    actual = nominal_interval(kind, knots*KNOT_MPS, status, turning)
    assert actual is None if seconds is None else actual == pytest.approx(seconds)


def _state(knots, heading=0):
    angle = math.radians(heading)
    return [0., knots*KNOT_MPS*math.sin(angle), 0., knots*KNOT_MPS*math.cos(angle)]


@pytest.mark.parametrize("kind,fast,slow", [("A", 6., 10.), ("B_SO", 15., 30.)])
def test_speed_decrease_retains_faster_reporting_for_three_minutes(kind, fast, slow):
    vessel = VesselConfig(ais_class=kind)
    schedule = AisCadence()
    assert schedule.interval(vessel, 0, _state(20)) == fast
    assert schedule.interval(vessel, 1, _state(10)) == fast
    assert schedule.interval(vessel, 180, _state(10)) == fast
    assert schedule.interval(vessel, 181, _state(10)) == slow


def test_cs_speed_change_does_not_inherit_class_a_so_hysteresis():
    vessel, schedule = VesselConfig(ais_class="B_CS"), AisCadence()
    assert schedule.interval(vessel, 0, _state(20)) == 15
    assert schedule.interval(vessel, 1, _state(10)) == 30


@pytest.mark.parametrize("kind,steady,turning", [("A", 6., 2.), ("B_SO", 15., 5.)])
def test_course_history_has_entry_and_exit_hysteresis(kind, steady, turning):
    vessel, schedule = VesselConfig(ais_class=kind), AisCadence()
    assert schedule.interval(vessel, 0, _state(20)) == steady
    assert schedule.interval(vessel, 1, _state(20, 20)) == turning
    values = [schedule.interval(vessel, second, _state(20, 20)) for second in range(2, 25)]
    assert values[0] == turning
    assert values[-1] == steady


def test_declared_status_can_change_schedule_without_moving_the_vessel():
    vessel, schedule = VesselConfig(ais_class="A"), AisCadence()
    motion = _state(2)
    assert schedule.interval(vessel, 0, motion) == 10
    vessel.navigation_status = "moored"
    assert schedule.interval(vessel, 1, motion) == 180
    assert motion == _state(2)


@pytest.mark.parametrize("speed", [0., 1., 10., 25., 30.])
def test_initial_zero_low_medium_and_high_speeds_within_scenario_bound(speed):
    configuration = ScenarioConfig(interactive=True)
    configuration.vessels[0].initial_state = [1000., speed, 500., 0.]
    configuration.validate()
    world = ControlledWorld(configuration)
    state = world.at(2)[0].state
    assert state == pytest.approx((1000.+2*speed, speed, 500., 0.))


def test_configured_motion_limit_stays_explicit_and_has_no_live_message():
    configuration = ScenarioConfig(interactive=True)
    configuration.vessels[0].initial_state[1] = 40.
    configuration.vessels[0].initial_state[3] = 0.
    configuration.validate()
    assert math.isinf(ControlledWorld(configuration).max_speed)
    configuration.live_limits = {"max_speed": 40., "max_acceleration": 2., "max_turn_rate_deg": 15.}
    configuration.validate()
    world = ControlledWorld(configuration)
    assert (world.max_speed, world.acceleration, world.turn_rate) == (40., 2., math.radians(15.))


def test_old_fixed_configuration_and_physical_example_are_preserved():
    old = ScenarioConfig.load(FIXTURES/"cartagena_fixed_cadence.json")
    current = ScenarioConfig.load(EXAMPLE)
    assert all(vessel.ais_class == "fixed" for vessel in old.vessels)
    assert all("ais_class" not in vessel for vessel in old.to_dict()["vessels"])
    assert {vessel.truth_id: vessel.ais_class for vessel in current.vessels} == EQUIPMENT
    assert [(sensor.kind, sensor.source_id, sensor.east, sensor.north, sensor.period)
            for sensor in old.sensors] == [(sensor.kind, sensor.source_id, sensor.east, sensor.north, sensor.period)
            for sensor in current.sensors]
    assert current.sensors[0].name == "Radar Cartagena"
    assert old.control_events == current.control_events
    # Only the declared equipment and visible radar name change. Preserve all
    # motion, geometry, seed, timing, error and filtering parameters exactly.
    before, after = old.to_dict(), current.to_dict()
    for vessel in after["vessels"]:
        vessel.pop("ais_class")
    after["sensors"][0]["name"] = before["sensors"][0]["name"]
    assert after == before
    old_world, current_world = ControlledWorld(old), ControlledWorld(current)
    for second in (0., 60., 95., 130., 180.):
        assert old_world.at(second) == current_world.at(second)
        for before, after in zip(old.sensors, current.sensors):
            if before.kind == "ais":
                continue
            old_reports = SourceSimulator(old, old_world).generate(before, second)
            current_reports = SourceSimulator(current, current_world).generate(after, second)
            assert old_reports == current_reports


def test_current_cartagena_real_tcp_new_reference_and_rate_independence(tmp_path):
    configuration = ScenarioConfig.load(EXAMPLE)
    first, reports, metadata = _service_run(configuration, tmp_path/"rate1", 1)
    second, repeated, repeated_metadata = _service_run(configuration, tmp_path/"rate10", 10)
    assert metadata["simulation_options"]["rate"] == 1
    assert repeated_metadata["simulation_options"]["rate"] == 10
    assert len(reports) == 480  # 208 radar + 214 EO/IR + 58 nominal AIS products.
    assert sum(row.kind == "ais" for row in reports) == 58
    expected_ais = {vessel.identity for vessel in configuration.vessels if vessel.ais_class != "none"}
    assert {row.identity for row in reports if row.kind == "ais"} == expected_ais
    assert scientific_payload(first, reports) == scientific_payload(second, repeated)
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    scenario_data = configuration.to_dict()
    assert _digest(scenario_data) == reference["configuration_sha256"]
    reference_view = reference_snapshot_contract(first, reports)
    assert _digest(reference_report_inputs(reference_view["reports"])) == REFERENCE_REPORT_INPUTS
    assert _digest([frame for frame in reference_view["snapshots"] if frame["time"] <= 90]) == REFERENCE_PRE_OUTAGE_DIVERGENCE
    assert [frame.time for frame in first] == list(range(0, 181, 5))
    assert all(frame.metrics.gospa is not None for frame in first)

    by_time = {frame.time: frame for frame in first}
    survivor = {time: next(track for track in by_time[time].tracks if track.identity == "224000006")
                for time in (65, 95, 105, 110, 120)}
    assert {track.number for track in survivor.values()} == {"TR002"}
    assert all(track.confirmed for track in survivor.values())
    assert survivor[95].status == survivor[105].status == "coasting"
    assert survivor[105].maintenance == {"expected_until": 90., "lost_at": 150., "drop_at": 160.}
    assert (survivor[105].position_aoi, survivor[105].identity_aoi) == (40., 45.)
    assert survivor[110].status == "confirmed"
    assert (survivor[110].position_aoi, survivor[110].identity_aoi) == (0., 50.)
    assert survivor[120].identity_aoi == 0.
    metric = by_time[95].metrics
    assert (metric.confirmed_count, metric.missed, metric.false) == (6, 0., 0.)
    assert metric.localisation == pytest.approx(1370.8412465324182)
    assert metric.gospa == pytest.approx(math.sqrt(metric.localisation))
