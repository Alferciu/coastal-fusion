"""Original SAPIENT fields remain distinct from internal/geometrical values."""

from dataclasses import replace
import math

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import Observation, ReportRecord
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.sapient_measurement import original_sapient_measurement
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage


def message_record(kind, values, **kwargs):
    sensor = SensorConfig(kind=kind)
    codec = SapientCodec(ScenarioConfig())
    observed = 8.250123
    observation = Observation(sensor.source_id, kind, codec.report_id(sensor.source_id, observed, 1),
                              codec.report_id(sensor.source_id, observed, 1), observed, values, **kwargs)
    encoded = codec.detection(observation)
    decoded_message = codec.parse(encoded.SerializeToString())
    decoded = codec.decode_observation(decoded_message, sensor.context(), sent_at=8.4, received_at=8.7)
    record = ReportRecord(observation.report_id, sensor.source_id, kind, observed, 8.4, .3,
                          sent_at=8.4, received_at=8.7, values=decoded.values, message_text=str(decoded_message))
    return record, decoded_message


def test_original_radar_keeps_true_north_degrees_range_and_full_decoded_precision():
    record, message = message_record("radar", (.12345678901234567, 1234.5678901234567))
    original = original_sapient_measurement(record)
    components = {name: (value, unit) for name, value, unit in original["components"]}
    assert original["measurement_type"] == "RangeBearing"
    assert components["azimuth"] == (message.detection_report.range_bearing.azimuth, "deg")
    assert components["range"] == (1234.5678901234567, "m")
    assert components["azimuth"][0] != record.values[0]  # Degree north vs radian east.
    assert original["datum"] == "RANGE_BEARING_DATUM_TRUE"
    assert original["timestamp_seconds"] == message.timestamp.seconds
    assert original["timestamp_nanos"] == 250123000
    assert original["observed_utc"].endswith("08.250123Z")


def test_original_ais_keeps_received_lon_lat_height_instead_of_enu():
    record, message = message_record("ais", (1250.1234567, -543.9876543), identity="224000001")
    original = original_sapient_measurement(record)
    components = {name: (value, unit) for name, value, unit in original["components"]}
    assert original["measurement_type"] == "Location"
    location = message.detection_report.location
    assert components == {"x": (location.x, "deg"), "y": (location.y, "deg"), "z": (location.z, "m")}
    assert components["x"][0] != record.values[0]
    assert original["coordinate_system"] == "LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M"
    assert original["datum"] == "LOCATION_DATUM_WGS84_E"
    assert original["identity"] == "224000001"


def test_original_eoir_has_only_reported_azimuth_and_classification_confidence():
    record, message = message_record("eoir", (.37,), classification="Small boat", classification_confidence=.9)
    original = original_sapient_measurement(record)
    assert [name for name, _, _ in original["components"]] == ["azimuth"]
    assert original["classifications"] == ({"type": "Small boat", "confidence": message.detection_report.classification[0].confidence},)
    assert original["classifications"][0]["confidence"] != .9  # Float32 decoded value remains exact.


def test_zero_azimuth_is_present_but_omitted_range_is_not_fabricated():
    record, message = message_record("eoir", (math.pi/2,))
    assert message.detection_report.range_bearing.HasField("azimuth")
    assert original_sapient_measurement(record)["components"] == (("azimuth", 0., "deg"),)


@pytest.mark.parametrize("raw", ["", None, "not a protobuf message"])
def test_missing_or_invalid_raw_message_is_explicit_and_never_uses_internal_values(raw):
    record, _ = message_record("ais", (1000., 500.))
    report = replace(record, message_text=raw)
    result = original_sapient_measurement(report)
    assert result["available"] is False and "components" not in result
    assert result["reason"]


def test_non_detection_message_is_not_presented_as_an_original_observation():
    codec = SapientCodec(ScenarioConfig())
    record, _ = message_record("radar", (0., 1000.))
    report = replace(record, message_text=str(codec.status(SensorConfig(kind="radar"))))
    assert not original_sapient_measurement(report)["available"]


def test_rejected_timestamp_keeps_the_received_measurement_inspectable():
    record, message = message_record("radar", (.4, 1200.))
    message.timestamp.nanos = -1
    result = original_sapient_measurement(replace(record, message_text=str(message)))
    assert result["available"]
    assert result["observed_utc"] is None
    assert result["timestamp_nanos"] == -1
    assert ("range", 1200., "m") in result["components"]


def test_inspection_does_not_mutate_the_record_or_the_original_bytes():
    record, message = message_record("radar", (.4, 1200.))
    before = (record.message_text, record.values, message.SerializeToString())
    original_sapient_measurement(record)
    assert (record.message_text, record.values, message.SerializeToString()) == before
