from dataclasses import fields, replace
import math

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.domain import Observation, SensorContext
from coastal_fusion.geometry import wrap_angle
from coastal_fusion.protocol import READER_NODE_ID, SapientCodec, SourceRegistry
from sapient_msg.bsi_flex_335_v2_0 import range_bearing_pb2 as rb
from sapient_msg.bsi_flex_335_v2_0.registration_pb2 import Registration
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage


@pytest.fixture
def codec():
    return SapientCodec(ScenarioConfig())


def observation(codec, sensor, values, **metadata):
    return Observation(
        source_id=sensor.source_id, kind=sensor.kind,
        report_id=codec.report_id(sensor.source_id, 3.25, 7),
        object_id=codec.report_id(sensor.source_id, 3.25, 7, "object"),
        observed_at=3.25, values=values, **metadata)


@pytest.mark.parametrize("kind", ["radar", "ais", "eoir"])
def test_control_messages_and_required_presence(codec, kind):
    sensor = SensorConfig(kind=kind, east=1200, north=-300, heading_deg=31, fov_deg=85)
    for message in (codec.registration(sensor), codec.status(sensor),
                    codec.acknowledgement(sensor.source_id, accepted=False)):
        assert codec.parse(message.SerializeToString()) == message
    registration = codec.registration(sensor).registration
    assert registration.mode_definition[0].settle_time.HasField("value")
    assert registration.mode_definition[0].settle_time.value == 0
    assert registration.mode_definition[0].task.concurrent_tasks == 0
    ack = codec.acknowledgement(sensor.source_id, accepted=False)
    assert ack.node_id == READER_NODE_ID
    assert ack.destination_id == sensor.source_id
    assert ack.registration_ack.HasField("acceptance")
    assert not ack.registration_ack.acceptance


@pytest.mark.parametrize("east_bearing, azimuth", [(0, 90), (math.pi / 2, 0),
                                                  (-math.pi / 2, 180), (math.pi, 270)])
def test_radar_true_north_units_and_observation_clock(codec, east_bearing, azimuth):
    sensor = SensorConfig(kind="radar")
    original = observation(codec, sensor, (east_bearing, 500.0))
    message = codec.detection(original)
    bearing = message.detection_report.range_bearing
    assert bearing.azimuth == pytest.approx(azimuth)
    assert bearing.coordinate_system == rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
    assert bearing.datum == rb.RANGE_BEARING_DATUM_TRUE
    assert message.timestamp.ToJsonString() == "2026-01-01T00:00:03.250Z"
    decoded = codec.decode_observation(codec.parse(message.SerializeToString()),
                                       sensor.context(), sent_at=5, received_at=9)
    assert wrap_angle(decoded.values[0] - east_bearing) == pytest.approx(0, abs=1e-12)
    assert decoded.values[1] == 500
    assert (decoded.observed_at, decoded.sent_at, decoded.received_at) == (3.25, 5, 9)


def test_ais_position_and_declared_mmsi_roundtrip(codec):
    sensor = SensorConfig(kind="ais", name="Independent AIS")
    original = observation(codec, sensor, (22000.25, -11000.75), identity="224123456")
    message = codec.detection(original)
    report = message.detection_report
    assert report.WhichOneof("location_oneof") == "location"
    assert report.location.HasField("z")  # derived horizontal-plane transform, not altimetry
    assert report.location.x < 0 and report.location.y > 0  # x=longitude, y=latitude
    assert report.id == "224123456" and report.object_id != report.id
    declared = codec.registration(sensor).registration.mode_definition[0].detection_definition[0]
    assert any(item.category == Registration.DETECTION_REPORT_CATEGORY_DETECTION
               and item.type == "id" and item.units == "MMSI" for item in declared.detection_report)
    decoded = codec.decode_observation(codec.parse(message.SerializeToString()), sensor.context(), 4, 5)
    assert decoded.values == pytest.approx(original.values, abs=1e-6)
    assert decoded.identity == original.identity


def test_eoir_never_fabricates_range_or_position(codec):
    sensor = SensorConfig(kind="eoir")
    original = observation(codec, sensor, (0.44,), classification="Large ship",
                           classification_confidence=0.85)
    message = codec.detection(original)
    report = message.detection_report
    assert report.WhichOneof("location_oneof") == "range_bearing"
    assert not report.range_bearing.HasField("range")
    assert not report.range_bearing.HasField("elevation")
    declared = codec.registration(sensor).registration.mode_definition[0].detection_definition[0]
    assert {item.type for item in declared.detection_class_definition[0].class_definition} == {
        "Large ship", "Small boat"}
    decoded = codec.decode_observation(codec.parse(message.SerializeToString()), sensor.context(), 4, 7)
    assert decoded.values == pytest.approx(original.values)
    assert decoded.classification == "Large ship"
    assert decoded.classification_confidence == pytest.approx(0.85)
    assert decoded.identity is None


def test_recursive_annotations_and_semantic_failures(codec):
    sensor = SensorConfig()
    invalid = []
    message = codec.registration(sensor)
    message.registration.mode_definition[0].task.region_definition.ClearField("region_area")
    invalid.append(message)
    message = codec.registration(sensor)
    message.registration.config_data[0].manufacturer = ""
    invalid.append(message)
    message = codec.registration(sensor)
    message.registration.mode_definition[0].detection_definition[0].location_type.location_datum = 1
    invalid.append(message)  # valid individual enums but mismatched coordinate/datum oneofs
    message = codec.registration(SensorConfig(kind="ais"))
    message.registration.mode_definition[0].detection_definition[0].ClearField("detection_report")
    invalid.append(message)
    message = codec.status(sensor)
    message.status_report.system = 999
    invalid.append(message)
    message = codec.acknowledgement(sensor.source_id)
    message.registration_ack.ClearField("acceptance")
    invalid.append(message)
    original = observation(codec, sensor, (0.1, 200))
    message = codec.detection(original)
    message.detection_report.object_id = "not-a-ULID"
    invalid.append(message)
    message = codec.detection(original)
    message.detection_report.range_bearing.datum = rb.RANGE_BEARING_DATUM_PLATFORM
    invalid.append(message)
    message = codec.detection(original)
    message.detection_report.range_bearing.range = -1
    invalid.append(message)
    message = codec.detection(original)
    message.timestamp.nanos = -1
    invalid.append(message)
    for message in invalid:
        with pytest.raises(ValueError):
            codec.parse(message.SerializeToString())
    for payload in (b"", b"\xff", SapientMessage().SerializeToString()):
        with pytest.raises(ValueError):
            codec.parse(payload)


@pytest.mark.parametrize("change", [
    {"identity": "123"}, {"identity": "224000001", "classification": "Large ship"},
])
def test_invalid_ais_metadata_rejected(codec, change):
    sensor = SensorConfig(kind="ais")
    with pytest.raises(ValueError):
        codec.detection(observation(codec, sensor, (3, 4), **change))


def test_invalid_classification_confidence_and_geometry(codec):
    sensor = SensorConfig(kind="eoir")
    for classification, confidence in (("unknown", 0.9), ("Small boat", 1.1), (None, 0.4)):
        with pytest.raises(ValueError):
            codec.detection(observation(codec, sensor, (0.2,), classification=classification,
                                        classification_confidence=confidence))
    message = codec.detection(observation(codec, sensor, (0.2,), classification="Small boat"))
    message.detection_report.range_bearing.range = 300
    with pytest.raises(ValueError):
        codec.parse(message.SerializeToString())
    message.detection_report.range_bearing.ClearField("range")
    message.detection_report.range_bearing.elevation = 0
    with pytest.raises(ValueError):
        codec.parse(message.SerializeToString())


def test_registry_requires_actual_registration_and_status(codec):
    sensor = SensorConfig(east=600, north=1200, heading_deg=125, fov_deg=90)
    expected = replace(sensor.context(), east=-9999, north=-8888, heading_deg=2,
                       range_std_m=77, bearing_std_deg=0.55)
    registry = SourceRegistry(codec, {sensor.source_id: expected})
    message = codec.detection(observation(codec, sensor, (0.6, 1000)))
    with pytest.raises(ValueError, match="register"):
        registry.handle(message, 4, 5)
    registry.handle(codec.registration(sensor), 0, 0)
    with pytest.raises(ValueError, match="status"):
        registry.handle(message, 4, 5)
    registry.handle(codec.status(sensor), 0, 0)
    actual = registry.contexts[sensor.source_id]
    assert (actual.east, actual.north) == pytest.approx((600, 1200), abs=1e-6)
    assert actual.heading_deg == 125 and actual.fov_deg == 90
    assert actual.range_std_m == 77 and actual.bearing_std_deg == 0.55
    assert registry.handle(message, 4, 5).source_id == sensor.source_id
    registry.handle(codec.registration(sensor), 6, 6)
    with pytest.raises(ValueError, match="status"):
        registry.handle(message, 6, 7)
    unknown = SensorConfig(name="Unconfigured")
    with pytest.raises(ValueError, match="unknown"):
        registry.handle(codec.registration(unknown), 0, 0)


def test_future_observation_and_context_mismatch_rejected(codec):
    sensor = SensorConfig()
    message = codec.detection(observation(codec, sensor, (0.4, 20)))
    with pytest.raises(ValueError, match="order"):
        codec.decode_observation(message, sensor.context(), 2, 3)
    with pytest.raises(ValueError, match="order"):
        codec.decode_observation(message, sensor.context(), 5, 4)
    wrong = SensorConfig(kind="ais").context()
    with pytest.raises(ValueError):
        codec.decode_observation(message, wrong, 4, 5)


def test_ids_and_payload_have_no_ground_truth_provenance(codec):
    config = ScenarioConfig(vessels=[VesselConfig(truth_id="secret-reality",
                              identity="999999999", initial_state=[123456, 77, -654321, 88])])
    other = SapientCodec(config)
    assert set(vars(other)) == {"epoch", "origin_latitude", "origin_longitude", "origin_height"}
    assert not {"truth_id", "state", "vessel"} & {field.name for field in fields(Observation)}
    sensor = SensorConfig(kind="ais")
    original = observation(codec, sensor, (15, 25), identity="224123456")
    payload = other.detection(original).SerializeToString()
    assert payload == codec.detection(original).SerializeToString()
    assert b"secret-reality" not in payload and b"999999999" not in payload
    first = codec.report_id(sensor.source_id, 3.25, 7)
    assert first == other.report_id(sensor.source_id, 3.25, 7)
    assert len(first) == 26
    assert first != codec.report_id(sensor.source_id, 3.25, 7, "object")
    assert first != codec.report_id(sensor.source_id, 3.25, 8)
    assert first < codec.report_id(sensor.source_id, 4.25, 0)
