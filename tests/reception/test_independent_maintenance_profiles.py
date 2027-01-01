"""Native SAPIENT sources exercise maintained tracks without session control."""

from datetime import datetime, timezone
import math
import socket
import time

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import Observation
from coastal_fusion.protocol import RADAR_OBSERVATION_PERIOD, SapientCodec, SourceRegistry
from coastal_fusion import reception
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.transport import receive_payload, send_payload
from sapient_msg.bsi_flex_335_v2_0.registration_pb2 import Registration
from tests.reception.test_reception_service import wait_for


@pytest.mark.parametrize(("shape", "inventory", "expected"), [
    ("valid", None, 2.5), ("valid", 4., 2.5),
    ("absent", None, None), ("absent", 4., 4.),
    ("non_finite", None, None), ("wrong_units", 4., 4.), ("ambiguous", 4., 4.),
])
def test_radar_per_mode_observation_interval_is_distinct_from_status_interval(shape, inventory, expected):
    codec = SapientCodec(ScenarioConfig())
    sensor = SensorConfig(kind="radar", period=2.5, name="Independent radar")
    registration = codec.registration(sensor)
    definition = registration.registration.mode_definition[0].detection_definition[0]
    performance = definition.detection_performance[0]
    assert (performance.type, performance.units, performance.unit_value) == (RADAR_OBSERVATION_PERIOD, "s", "2.5")
    registration.registration.status_definition.status_interval.value = 17.
    if shape == "absent":
        definition.ClearField("detection_performance")
    elif shape == "non_finite":
        performance.unit_value = "NaN"
    elif shape == "wrong_units":
        performance.units = "ms"
    elif shape == "ambiguous":
        definition.detection_performance.add().CopyFrom(performance)
    registry = SourceRegistry(codec, {sensor.source_id: SensorConfig(
        kind="radar", node_id=sensor.source_id, period=inventory,
    ).context()})
    registry.handle(codec.parse(registration.SerializeToString()), None, 0.)
    registry.handle(codec.status(sensor), None, 0.)
    assert registry.contexts[sensor.source_id].period == expected


def clock_report(codec):
    # The source stamps the observed event against the shared UTC epoch.
    return round(max(0.0, (datetime.now(timezone.utc) - codec.epoch).total_seconds() - .01), 6)


def make_independent_tcp_sensor(receiver, sensor, registration):
    connection = socket.create_connection(receiver.endpoint, timeout=3)
    connection.settimeout(3)
    send_payload(connection, registration.SerializeToString())
    codec = SapientCodec(receiver.settings)
    assert codec.parse(receive_payload(connection)).registration_ack.acceptance
    send_payload(connection, codec.status(sensor).SerializeToString())
    return connection


@pytest.mark.parametrize(("advertised", "profile_mode", "expected_horizon"), [
    (True, "nominal", 24.), (False, "nominal", 55.),
    (True, "fixed", 550.),
])
@pytest.mark.parametrize("mmsi_category", [
    Registration.DETECTION_REPORT_CATEGORY_DETECTION, Registration.DETECTION_REPORT_CATEGORY_OBJECT,
], ids=["native-detection-field", "object-category"])
def test_independent_ais_reports_annotate_cadence_without_simulator(
        tmp_path, monkeypatch, advertised, profile_mode, expected_horizon, mmsi_category):
    versions = reception._versions

    def slow_initialization():
        # Terminal setup can take time after the clocks have been sampled.
        time.sleep(.12)
        return versions()

    monkeypatch.setattr(reception, "_versions", slow_initialization)
    receiver = ReceptionService({"fusion_period": .1, "tracking": {"confirmation_hits": 1}},
                                recording_path=tmp_path/"independent.sqlite")
    receiver.activate(port=0)
    sensor = SensorConfig(kind="ais", name="Independent AIS")
    codec = SapientCodec(receiver.settings)
    is_fixed = profile_mode == "fixed"
    registration = codec.registration(sensor, ais_velocity=not is_fixed, ais_profile=advertised)
    declaration, = registration.registration.mode_definition[0].detection_definition[0].detection_report
    declaration.category = mmsi_category
    try:
        with make_independent_tcp_sensor(receiver, sensor, registration) as connection:
            origin = clock_report(codec)
            report_id = codec.report_id(sensor.source_id, origin, 1)
            observation = Observation(
                sensor.source_id, "ais", report_id, report_id, origin, (1000., 500.),
                identity="224000009", ais_mode=profile_mode,
                ais_class=None if is_fixed else "A", navigation_status=None if is_fixed else "under_way",
                velocity_enu=None if is_fixed else (8.5, 0.), velocity_std_enu=None if is_fixed else (.05, .05),
                ais_fixed_period=210. if is_fixed else None,
            )
            wire = codec.detection(observation)
            send_payload(connection, wire.SerializeToString())
            wait_for(lambda: receiver.latest_snapshot is not None and bool(receiver.latest_snapshot.tracks))
            track = receiver.latest_snapshot.tracks[0]
            assert track.maintenance["drop_at"] == pytest.approx(origin + expected_horizon)
            assert track.last_kinematic_at == origin
            assert track.state[1] == pytest.approx(0.)  # Reported AIS speed is not an EKF measure.
            assert receiver.statistics()["execution_count"] == 0
            assert receiver.statistics()["effective_clock_mode"] == "realtime"
            with RecordingReader(receiver.recording_path) as reader:
                decoded = reader.report(report_id)
                assert decoded.ais_mode == (profile_mode if advertised else None)
                assert decoded.ais_class == ("A" if advertised and not is_fixed else None)
                assert decoded.navigation_status == ("under_way" if advertised and not is_fixed else None)
                assert decoded.ais_fixed_period == (210. if is_fixed else None)
                assert decoded.observed_at == origin and decoded.sent_at is None
                arrival_utc = decoded.received_wall_at - codec.epoch.timestamp()
                assert decoded.received_at == pytest.approx(arrival_utc, abs=.01)
                assert decoded.received_at >= origin
                assert decoded.velocity_enu == observation.velocity_enu
                assert "additional_information" in decoded.message_text
    finally:
        receiver.stop()


def test_independent_radar_declared_period_drives_deadlines_without_simulator(tmp_path):
    receiver = ReceptionService({"fusion_period": .1, "tracking": {"confirmation_hits": 1}},
                                recording_path=tmp_path/"independent-radar.sqlite")
    receiver.activate(port=0)
    sensor = SensorConfig(kind="radar", period=4., name="Independent radar")
    codec = SapientCodec(receiver.settings)
    registration = codec.registration(sensor)
    registration.registration.status_definition.status_interval.value = 77.
    try:
        with make_independent_tcp_sensor(receiver, sensor, registration) as connection:
            origin = clock_report(codec)
            report_id = codec.report_id(sensor.source_id, origin, 1)
            wire = codec.detection(Observation(sensor.source_id, "radar", report_id, report_id, origin,
                                               (math.atan2(500., 1000.), math.hypot(500., 1000.))))
            send_payload(connection, wire.SerializeToString())
            wait_for(lambda: receiver.latest_snapshot is not None and bool(receiver.latest_snapshot.tracks))
            track = receiver.latest_snapshot.tracks[0]
            settings = receiver.settings.tracking
            assert track.maintenance["expected_until"] == pytest.approx(origin + sensor.period * settings.radar_prediction_sweeps)
            assert track.maintenance["lost_at"] == pytest.approx(origin + sensor.period * settings.radar_lost_sweeps)
            assert track.maintenance["drop_at"] == pytest.approx(origin + sensor.period * settings.radar_drop_sweeps)
            assert receiver.sources()[0]["observation_period"] == sensor.period
            assert receiver.statistics()["execution_count"] == 0
    finally:
        receiver.stop()
