"""Causal cadence inference and the demonstrator's declared AIS profile."""

from dataclasses import replace
import math

import pytest

from coastal_fusion.ais_cadence import (
    CourseHistory, RadarEvidence, VelocityEvidence, cadence_vote, confirmed_cadence_change,
    estimate_ais_cadence, reported_ground_velocity,
)
from coastal_fusion.ais_profile import AisReportProfile, ais_report_profile
from coastal_fusion.ais_schedule import KNOT_MPS
from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.domain import Observation
from coastal_fusion.protocol import SapientCodec, SourceRegistry
from coastal_fusion.session_protocol import public_configuration, validate_ais_profiles
from coastal_fusion.simulation import ReferenceWorld, SourceSimulator
from sapient_msg.bsi_flex_335_v2_0 import location_pb2, velocity_pb2


def velocity(knots, course=90., error=.001):
    speed, course = knots * KNOT_MPS, math.radians(course)
    return VelocityEvidence(speed * math.sin(course), speed * math.cos(course), error, error)


def radar(origin, knots, *, error=.02, distinct=3):
    return RadarEvidence(origin, 5., distinct, (0., knots * KNOT_MPS, 0., 0.),
                         ((0., 0., 0., 0.), (0., error**2, 0., 0.),
                          (0., 0., 0., 0.), (0., 0., 0., error**2)))


def estimate(equipment, speed, status="under_way", turning=None):
    return estimate_ais_cadence(observation_origin=0., ais_class=equipment,
                                navigation_status=status, changing_course=turning,
                                ais_velocity=velocity(speed))


@pytest.mark.parametrize(("equipment", "speed", "status", "turning", "expected"), [
    ("A", 0., "at_anchor", None, (180.,)),
    ("A", 3.2, "moored", True, (10.,)),
    ("A", 12., "under_way", None, (10/3, 10.)),
    ("A", 12., "under_way", True, (10/3,)),
    ("A", 16., "under_way", False, (6.,)),
    ("A", 16., "under_way", True, (2.,)),
    ("A", 25., "under_way", False, (2.,)),
    ("B_SO", 1.8, None, None, (180.,)),
    ("B_SO", 8., None, True, (30.,)),
    ("B_SO", 18., None, None, (5., 15.)),
    ("B_SO", 18., None, False, (15.,)),
    ("B_SO", 25., None, False, (5.,)),
    ("B_CS", 1.8, None, True, (180.,)),
    ("B_CS", 2., None, False, (30., 180.)),
    ("B_CS", 10., None, True, (30.,)),
    ("B_CS", 17., None, False, (15.,)),
])
def test_shared_nominal_regimes(equipment, speed, status, turning, expected):
    result = estimate(equipment, speed, status, turning)
    assert result.basis == "ais_observed"
    assert result.intervals == expected and result.interval == max(expected)


def test_first_ais_can_use_fresh_radar_without_an_ais_speed():
    inputs = dict(observation_origin=13.42, ais_class="B_CS")
    result = estimate_ais_cadence(**inputs, radar_velocity=radar(11., 6.))
    assert result.interval == 30. and result.basis == "radar_estimate"
    for insufficient in (radar(11., 6., distinct=1), radar(3., 6.), radar(14., 6.),
                         radar(11., 0., error=15.)):
        assert estimate_ais_cadence(**inputs, radar_velocity=insufficient).interval is None
    undeclared = VelocityEvidence(6., 0.)
    assert estimate_ais_cadence(**inputs, ais_velocity=undeclared).interval is None


def test_reliable_radar_change_does_not_confirm_a_regime_still_in_band():
    ambiguous = estimate_ais_cadence(observation_origin=12., ais_class="B_CS",
                                     radar_velocity=radar(12., 1.7, error=.3))
    assert ambiguous.intervals == (30., 180.)
    assert cadence_vote(30., ambiguous) is None
    assert confirmed_cadence_change(30., 180., ambiguous, ais_class="B_CS") is None
    for equipment, original, speed, expected, status in (
        ("B_CS", 180., 12., 30., None), ("B_CS", 30., 1., 180., None),
        ("B_SO", 180., 12., 30., None), ("B_SO", 30., 1., 180., None),
        ("A", 6., 8., 10., "under_way"),
    ):
        candidate = estimate_ais_cadence(
            observation_origin=12., ais_class=equipment, radar_velocity=radar(12., speed),
            navigation_status=status, changing_course=False,
        )
        assert candidate.interval == expected
        if original < expected and equipment != "B_CS":
            assert confirmed_cadence_change(
                original, expected, candidate, ais_class=equipment, evidence_duration=179.99,
            ) is None
        assert confirmed_cadence_change(
            original, expected, candidate, ais_class=equipment, evidence_duration=180.,
        ) == expected
        assert confirmed_cadence_change(
            original, expected + 1, candidate, ais_class=equipment, evidence_duration=180.,
        ) is None


def test_course_history_resolves_wrapping_turns_and_returns_to_steady():
    history = CourseHistory()
    for origin in range(0, 25, 2):
        changing = history.update(float(origin), velocity(18., 359 if origin % 4 else 0), maximum_gap=3)
    assert changing is False
    assert history.update(26., velocity(18., 40.), maximum_gap=3) is True
    assert history.update(26., velocity(18., 0.), maximum_gap=3) is None
    for origin in range(28, 90, 2):
        changing = history.update(float(origin), velocity(18., 40.), maximum_gap=3)
    assert changing is False
    assert history.update(200., velocity(18., 40.), maximum_gap=3) is None
    assert history.update(202., velocity(1.9, 40.), maximum_gap=3) is None


def test_declared_velocity_and_ais_profile_in_envelope_with_optional_side_fields():
    config = ScenarioConfig()
    sensor = SensorConfig(kind="ais")
    codec = SapientCodec(config)
    report_id = codec.report_id(sensor.source_id, 13.42, 1)
    observation = Observation(
        sensor.source_id, "ais", report_id, report_id, 13.42, (150., 80.),
        identity="224000001", ais_mode="nominal", ais_class="A", navigation_status="at_anchor",
        velocity_enu=(0., 0.), velocity_std_enu=(.05, .05),
    )
    schema = codec.registration(sensor, ais_velocity=True, ais_profile=True)
    detection_definition = schema.registration.mode_definition[0].detection_definition[0]
    assert detection_definition.velocity_type.enu_velocity_units.east_north_rate_units == velocity_pb2.SPEED_UNITS_MS
    assert detection_definition.velocity_type.location_datum == location_pb2.LOCATION_DATUM_WGS84_E
    wire = codec.parse(codec.detection(observation).SerializeToString())
    assert wire.detection_report.enu_velocity.HasField("east_rate")
    assert not wire.detection_report.object_info
    assert not wire.detection_report.track_info
    assert wire.HasField("additional_information")
    registry = SourceRegistry(codec, {sensor.source_id: sensor.context()})
    registry.handle(schema, 0., 0.)
    registry.handle(codec.status(sensor), 0., 0.)
    decoded = registry.handle(wire, 13.52, 13.67)
    assert decoded.values == pytest.approx((150., 80.), abs=1e-6)
    assert decoded.velocity_enu == (0., 0.) and decoded.velocity_std_enu == (.05, .05)
    assert (decoded.ais_mode, decoded.ais_class, decoded.navigation_status) == ("nominal", "A", "at_anchor")
    assert (decoded.observed_at, decoded.sent_at, decoded.received_at) == (13.42, 13.52, 13.67)
    malformed = type(wire)()
    malformed.CopyFrom(wire)
    prefix = wire.additional_information.split(" ", 1)[0]
    for invalid in (
        f'{prefix} {{"mode":"nominal","equipment_class":"B_CS","navigation_status":"at_anchor"}}',
        f'{prefix} {{"mode":"fixed","period_seconds":0}}',
        f'{prefix} {{"mode":"fixed","next_transmission":48}}',
        f'{prefix} ' + "x" * 512,
    ):
        malformed.additional_information = invalid
        positional = registry.handle(malformed, 13.52, 13.67)
        assert positional.ais_mode is None
        assert positional.values == decoded.values and positional.velocity_enu == decoded.velocity_enu
    profile = ais_report_profile(observation)
    assert profile == {"mode": "nominal", "equipment_class": "A", "navigation_status": "at_anchor"}
    raw = {sensor.source_id: {report_id: profile}}
    sent = {sensor.source_id: {report_id: 13.52}}
    assert validate_ais_profiles(raw, sent, 1) == {
        (sensor.source_id, report_id): AisReportProfile("nominal", "A", "at_anchor"),
    }
    for bad in ({"mode": "fixed", "equipment_class": "A"}, {**profile, "equipment_class": "B_CS"},
                {**profile, "next_transmission": 193.42}):
        with pytest.raises(ValueError, match="Invalid AIS report profile"):
            validate_ais_profiles({sensor.source_id: {report_id: bad}}, sent, 1)
    with pytest.raises(ValueError, match="capacity"):
        validate_ais_profiles(raw, sent, 0)
    with pytest.raises(ValueError, match="declared report"):
        validate_ais_profiles(raw, {sensor.source_id: {}}, 1)
    registry.handle(codec.registration(sensor), 14., 14.)
    registry.handle(codec.status(sensor), 14., 14.)
    undeclared = registry.handle(wire, 14., 14.)
    assert undeclared.velocity_enu is undeclared.ais_mode is undeclared.ais_class is undeclared.navigation_status is None
    fixed = replace(observation, ais_mode="fixed", ais_class=None, navigation_status=None,
                    velocity_enu=None, velocity_std_enu=None)
    assert ais_report_profile(fixed) == {"mode": "fixed"}
    fixed_wire = codec.detection(fixed)
    previous = codec.detection(replace(fixed, ais_mode=None))
    assert fixed_wire.HasField("additional_information")
    assert fixed_wire.detection_report == previous.detection_report
    fixed_wire.ClearField("additional_information")
    assert fixed_wire.SerializeToString() == previous.SerializeToString()


@pytest.mark.parametrize("kind", ["A", "B_SO", "B_CS", "fixed"])
def test_source_profile_adds_no_private_data_or_changes_to_position_products(kind):
    sensor = SensorConfig(kind="ais", max_range_m=10000.)
    vessel = VesselConfig(truth_id="private-vessel", ais_class=kind, navigation_status="moored",
                          initial_state=[1000., 4.1234, 500., 2.1234])
    config = ScenarioConfig(sensors=[sensor], vessels=[vessel])
    producer = SourceSimulator(config, ReferenceWorld(config))
    old = producer.generate(sensor, 0.)[0].observation
    new = producer.generate(sensor, 0., send_ais_profile=True)[0].observation
    assert new.values == old.values and new.identity == old.identity and new.observed_at == old.observed_at
    assert not hasattr(new, "truth_id")
    public = public_configuration(config)
    assert "vessels" not in public and "next_transmission" not in str(public)
    if kind == "fixed":
        assert new.velocity_enu is None
        assert ais_report_profile(new) == {"mode": "fixed", "period_seconds": sensor.period}
    else:
        expected = reported_ground_velocity(4.1234, 2.1234)
        assert (new.velocity_enu, new.velocity_std_enu) == expected
        assert new.velocity_enu != (4.1234, 2.1234)
        assert new.navigation_status == ("moored" if kind == "A" else None)


def test_missing_or_saturated_speed_is_not_stationary():
    assert reported_ground_velocity(102.2 * KNOT_MPS, 0.) == (None, None)
    assert reported_ground_velocity(0., 0.)[0] == (0., 0.)


@pytest.mark.parametrize("policy", ["reference", "available"])
def test_nominal_and_fixed_transmitter_profiles_equal_in_offline_and_live_tcp(tmp_path, policy):
    from coastal_fusion.engine import run_experiment
    from tests.simulation.test_fixed_cadence_demonstration import _service_run

    sensor = SensorConfig(kind="ais", period=7., offset=.25, position_std_m=2.)
    setup = [
        ("A", "at_anchor", 0., [0., 180.]),
        ("A", "under_way", 16., [0., 6., 12.]),
        ("B_SO", "moored", 10., [0., 30., 60.]),
        ("B_CS", "under_way", 18., [0., 15., 30.]),
        ("fixed", "under_way", 4., [.25, 7.25, 14.25]),
    ]
    vessels = [VesselConfig(
        truth_id=f"private-{index}", identity=f"22400000{index}", ais_class=kind, navigation_status=nav,
        initial_state=[1000., speed * KNOT_MPS, index * 400., 0.],
    ) for index, (kind, nav, speed, _) in enumerate(setup, start=1)]
    config = ScenarioConfig(duration=182., temporal_mode=policy, sensors=[sensor], vessels=vessels)
    batch = run_experiment(config)
    _, live, _ = _service_run(config, tmp_path, 10)
    report_key = lambda record: (record.observed_at, record.source_id, record.report_id)
    left = sorted(batch.reports, key=report_key)
    right = sorted(live, key=report_key)
    assert [report_key(row) for row in left] == [report_key(row) for row in right]
    for first, second in zip(left, right):
        attrs = ("identity", "values", "observed_at", "sent_at", "received_at", "payload_bytes",
                 "ais_mode", "ais_class", "navigation_status", "velocity_enu", "velocity_std_enu", "ais_fixed_period")
        assert [getattr(first, key) for key in attrs] == [getattr(second, key) for key in attrs]
    for index, (kind, nav, _, expected) in enumerate(setup, start=1):
        rows = [row for row in right if row.identity == f"22400000{index}"]
        assert [row.observed_at for row in rows][:len(expected)] == expected
        assert all(row.navigation_status == (nav if kind == "A" else None) for row in rows)
        assert all((row.velocity_enu is None) == (kind == "fixed") for row in rows)
