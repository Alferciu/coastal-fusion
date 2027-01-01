"""The implemented SAPIENT v2 subset and its receiver-side source registry.

This is a demonstrator subset, not a claim of complete BSI conformance. The
envelope timestamp preserves observation time for detections. Receiver arrival
and transmission metadata remain outside the SAPIENT measurement payload.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import math
import re
from uuid import NAMESPACE_URL, UUID, uuid5

from google.protobuf.descriptor import FieldDescriptor
from google.protobuf.message import DecodeError, Message

from sapient_msg import proto_options_pb2 as options
from sapient_msg.bsi_flex_335_v2_0 import location_pb2 as loc
from sapient_msg.bsi_flex_335_v2_0 import range_bearing_pb2 as rb
from sapient_msg.bsi_flex_335_v2_0 import velocity_pb2 as vel
from sapient_msg.bsi_flex_335_v2_0.registration_pb2 import Registration
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage
from sapient_msg.bsi_flex_335_v2_0.status_report_pb2 import StatusReport

from .ais_profile import (
    CAPABILITY_CATEGORY, CAPABILITY_TYPE, CAPABILITY_VERSION, encode_ais_profile, decode_ais_profile,
)
from .config import ScenarioConfig, SensorConfig
from .domain import Observation, SensorContext
from .geometry import azimuth_to_bearing, bearing_to_azimuth, enu_to_wgs84, wgs84_to_enu


ICD_VERSION = "BSI_Flex_335_v2.0"
READER_NODE_ID = str(uuid5(NAMESPACE_URL, "coastal-fusion/receiver"))
MODE = "default"
RADAR_OBSERVATION_PERIOD = "coastal-fusion.observation_period"
CLASSES = frozenset({"Large ship", "Small boat"})
_ULID = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}\Z")
_MMSI = re.compile(r"[0-9]{9}\Z")
_BASE32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_NODE_TYPES = {"radar": Registration.NODE_TYPE_RADAR,
               "ais": Registration.NODE_TYPE_PASSIVE_RF,
               "eoir": Registration.NODE_TYPE_CAMERA}


def _finite(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be finite.")
    return float(value)


def _uuid(value, label):
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError(f"{label} must be a UUID.") from error
    if str(parsed) != value.lower():
        raise ValueError(f"{label} must use canonical UUID notation.")


def _validate_tree(message: Message, path="message"):
    """Enforce the schema's custom annotations, which protobuf does not enforce."""
    if message.DESCRIPTOR.full_name == "google.protobuf.Timestamp":
        if not -62135596800 <= message.seconds <= 253402300799 or not 0 <= message.nanos < 10**9:
            raise ValueError(f"{path} is not a valid protobuf timestamp.")
    populated = {field.name for field, _ in message.ListFields()}
    for oneof in message.DESCRIPTOR.oneofs:
        rule = oneof.GetOptions().Extensions[options.oneof_options]
        if rule.is_mandatory and message.WhichOneof(oneof.name) is None:
            raise ValueError(f"{path}.{oneof.name} is mandatory.")
    for field in message.DESCRIPTOR.fields:
        value = getattr(message, field.name)
        rule = field.GetOptions().Extensions[options.field_options]
        repeated = field.is_repeated
        present = bool(len(value)) if repeated else (
            message.HasField(field.name) if field.has_presence else field.name in populated)
        label = f"{path}.{field.name}"
        if rule.is_mandatory and not present:
            raise ValueError(f"{label} is mandatory.")
        if not present:
            continue
        for item in value if repeated else (value,):
            if field.type == FieldDescriptor.TYPE_MESSAGE:
                _validate_tree(item, label)
            elif field.type == FieldDescriptor.TYPE_ENUM:
                if item not in field.enum_type.values_by_number or item == 0:
                    raise ValueError(f"{label} contains an unknown or unspecified enum.")
            elif field.type in (FieldDescriptor.TYPE_DOUBLE, FieldDescriptor.TYPE_FLOAT):
                _finite(item, label)
            elif field.type == FieldDescriptor.TYPE_STRING:
                if rule.is_mandatory and not item.strip():
                    raise ValueError(f"{label} must not be empty.")
                if rule.is_uuid:
                    _uuid(item, label)
                if rule.is_ulid and _ULID.fullmatch(item) is None:
                    raise ValueError(f"{label} must be a canonical ULID.")


def _location_type(destination, kind):
    if kind == "ais":
        destination.location_units = loc.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M
        destination.location_datum = loc.LOCATION_DATUM_WGS84_E
    else:
        destination.range_bearing_units = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
        destination.range_bearing_datum = rb.RANGE_BEARING_DATUM_TRUE


def _validate_location_type(definition, kind):
    if kind == "ais":
        valid = (definition.WhichOneof("coordinates_oneof") == "location_units"
                 and definition.location_units == loc.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M
                 and definition.WhichOneof("datum_oneof") == "location_datum"
                 and definition.location_datum == loc.LOCATION_DATUM_WGS84_E)
    else:
        valid = (definition.WhichOneof("coordinates_oneof") == "range_bearing_units"
                 and definition.range_bearing_units == rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
                 and definition.WhichOneof("datum_oneof") == "range_bearing_datum"
                 and definition.range_bearing_datum == rb.RANGE_BEARING_DATUM_TRUE)
    if not valid:
        raise ValueError("Registration coordinate units and datum do not match the declared sensor geometry.")


def _validate_location(location):
    if (location.coordinate_system != loc.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M
            or location.datum != loc.LOCATION_DATUM_WGS84_E):
        raise ValueError("This subset requires WGS84 ellipsoidal degree/metre locations.")
    if not -180 <= location.x <= 180 or not -90 <= location.y <= 90:
        raise ValueError("Geographic location is outside valid longitude/latitude bounds.")


def _validate_bearing(bearing):
    if (bearing.coordinate_system != rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
            or bearing.datum != rb.RANGE_BEARING_DATUM_TRUE):
        raise ValueError("This subset requires degree/metre bearings relative to true north.")
    if not bearing.HasField("azimuth") or not 0 <= bearing.azimuth < 360:
        raise ValueError("A true-north azimuth in [0, 360) is required.")
    if bearing.HasField("range") and bearing.range < 0:
        raise ValueError("Range must not be negative.")


def _registration_kind(registration):
    kinds = [kind for kind, node_type in _NODE_TYPES.items()
             if any(node.node_type == node_type and kind in node.node_sub_type
                    for node in registration.node_definition)]
    if len(kinds) != 1:
        raise ValueError("Registration must declare exactly one supported sensor kind.")
    return kinds[0]


class SapientCodec:
    def __init__(self, config: ScenarioConfig):
        # Retain only public clock/geographic reference data. In particular, no
        # ScenarioConfig, vessel state, identity or ground-truth reference lives here.
        self.epoch = config.epoch_datetime
        self.origin_latitude = float(config.origin_latitude)
        self.origin_longitude = float(config.origin_longitude)
        self.origin_height = float(config.origin_height)

    def _timestamp(self, time):
        return self.epoch + timedelta(seconds=_finite(time, "Time"))

    def _envelope(self, source_id, time):
        _uuid(source_id, "Source ID")
        message = SapientMessage(node_id=source_id)
        message.timestamp.FromDatetime(self._timestamp(time))
        return message

    def report_id(self, source_id, time, sequence, domain="detection"):
        _uuid(source_id, "Source ID")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
            raise ValueError("A nonnegative integer sequence is required.")
        if not isinstance(domain, str) or not domain:
            raise ValueError("An ID domain is required.")
        date = self._timestamp(time)
        delta = date - datetime(1970, 1, 1, tzinfo=timezone.utc)
        milliseconds = (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000
        if not 0 <= milliseconds < 2**48:
            raise ValueError("Timestamp is outside the ULID interval.")
        key = f"{source_id}\0{domain}\0{sequence}".encode("utf-8")
        value = (milliseconds << 80) | int.from_bytes(hashlib.sha256(key).digest()[:10], "big")
        output = []
        for _ in range(26):
            output.append(_BASE32[value & 31])
            value >>= 5
        return "".join(reversed(output))

    def registration(self, sensor: SensorConfig, time=0, *, ais_velocity=False, ais_profile=False):
        message = self._envelope(sensor.source_id, time)
        registration = message.registration
        registration.icd_version = ICD_VERSION
        registration.name = sensor.name
        node = registration.node_definition.add()
        node.node_type = _NODE_TYPES[sensor.kind]
        node.node_sub_type.append(sensor.kind)
        capability = registration.capabilities.add()
        capability.category = sensor.kind
        capability.type = "Detection"
        capability.value = {"radar": "Azimuth and range", "ais": "WGS84 location; id is MMSI",
                            "eoir": "Azimuth only; Large ship or Small boat"}[sensor.kind]
        definition = registration.status_definition
        definition.status_interval.units = Registration.TIME_UNITS_SECONDS
        definition.status_interval.value = sensor.period
        _location_type(definition.location_definition, "ais")
        _location_type(definition.field_of_view_definition, "radar")
        mode = registration.mode_definition.add()
        mode.mode_name = MODE
        mode.mode_type = Registration.MODE_TYPE_DEFAULT
        mode.settle_time.units = Registration.TIME_UNITS_SECONDS
        mode.settle_time.value = 0.0
        mode.scan_type = (Registration.SCAN_TYPE_SCANNING if sensor.kind == "radar"
                          else Registration.SCAN_TYPE_FIXED)
        mode.tracking_type = Registration.TRACKING_TYPE_NONE
        # No task commands are implemented. The mandatory schema structure is
        # populated while explicitly advertising zero concurrent tasks.
        mode.task.concurrent_tasks = 0
        mode.task.region_definition.region_type.append(Registration.REGION_TYPE_AREA_OF_INTEREST)
        _location_type(mode.task.region_definition.region_area.add(), sensor.kind)
        detection = mode.detection_definition.add()
        _location_type(detection.location_type, sensor.kind)
        if sensor.kind == "radar":
            performance = detection.detection_performance.add()
            performance.type = RADAR_OBSERVATION_PERIOD
            performance.units = "s"
            performance.unit_value = repr(float(sensor.period))
        if sensor.kind == "ais":
            field = detection.detection_report.add()
            field.category = Registration.DETECTION_REPORT_CATEGORY_DETECTION
            field.type = "id"
            field.units = "MMSI"
            if ais_profile:
                profile = registration.capabilities.add()
                profile.category = CAPABILITY_CATEGORY
                profile.type = CAPABILITY_TYPE
                profile.value = CAPABILITY_VERSION
            if ais_velocity:
                velocity = detection.velocity_type
                velocity.enu_velocity_units.east_north_rate_units = vel.SPEED_UNITS_MS
                velocity.location_datum = loc.LOCATION_DATUM_WGS84_E
        if sensor.kind == "eoir":
            classes = detection.detection_class_definition.add()
            classes.confidence_definition = Registration.CONFIDENCE_DEFINITION_SINGLE_CLASS
            for name in sorted(CLASSES):
                definition = classes.class_definition.add()
                definition.type = name
                definition.units = "0-1"
        configuration = registration.config_data.add()
        configuration.manufacturer = "Coastal fusion demonstrator"
        configuration.model = f"Simulated {sensor.kind} node"
        self.validate(message)
        return message

    def _set_location(self, destination, east, north):
        latitude, longitude, height = enu_to_wgs84(
            east, north, self.origin_latitude, self.origin_longitude, self.origin_height)
        destination.x, destination.y, destination.z = longitude, latitude, height
        destination.coordinate_system = loc.LOCATION_COORDINATE_SYSTEM_LAT_LNG_DEG_M
        destination.datum = loc.LOCATION_DATUM_WGS84_E

    def _local_location(self, location):
        # Builders include derived height to make the horizontal-plane transform
        # invertible. Missing height on external reports uses the public origin.
        height = location.z if location.HasField("z") else self.origin_height
        return wgs84_to_enu(location.y, location.x, height, self.origin_latitude,
                            self.origin_longitude, self.origin_height)

    def status(self, sensor: SensorConfig, time=0):
        message = self._envelope(sensor.source_id, time)
        report = message.status_report
        report.report_id = self.report_id(sensor.source_id, time, 0, "status")
        report.system = StatusReport.SYSTEM_OK
        report.info = StatusReport.INFO_NEW
        report.mode = MODE
        self._set_location(report.node_location, sensor.east, sensor.north)
        view = report.field_of_view.range_bearing
        view.azimuth = sensor.heading_deg % 360.0
        view.range = sensor.max_range_m
        view.horizontal_extent = sensor.fov_deg
        view.coordinate_system = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
        view.datum = rb.RANGE_BEARING_DATUM_TRUE
        self.validate(message)
        return message

    def acknowledgement(self, source_id, accepted=True, time=0):
        message = self._envelope(READER_NODE_ID, time)
        message.destination_id = source_id
        message.registration_ack.acceptance = accepted
        self.validate(message)
        return message

    def detection(self, observation: Observation):
        message = self._envelope(observation.source_id, observation.observed_at)
        report = message.detection_report
        report.report_id, report.object_id = observation.report_id, observation.object_id
        expected_length = {"radar": 2, "ais": 2, "eoir": 1}.get(observation.kind)
        if expected_length is None or len(observation.values) != expected_length:
            raise ValueError("Observation shape does not match its sensor kind.")
        for value in observation.values:
            _finite(value, "Observation component")
        if observation.kind == "ais":
            self._set_location(report.location, *observation.values)
            profile = encode_ais_profile(observation)
            if profile is not None:
                message.additional_information = profile
            if observation.identity is not None:
                report.id = observation.identity
            if observation.velocity_enu is not None:
                velocity = report.enu_velocity
                velocity.east_rate, velocity.north_rate = observation.velocity_enu
                if observation.velocity_std_enu is not None:
                    errors = observation.velocity_std_enu
                    if any(_finite(error, "AIS velocity error") < 0 for error in errors):
                        raise ValueError("AIS velocity errors cannot be negative.")
                    velocity.east_rate_error, velocity.north_rate_error = errors
        else:
            bearing = report.range_bearing
            bearing.azimuth = bearing_to_azimuth(observation.values[0])
            bearing.coordinate_system = rb.RANGE_BEARING_COORDINATE_SYSTEM_DEGREES_M
            bearing.datum = rb.RANGE_BEARING_DATUM_TRUE
            if observation.kind == "radar":
                bearing.range = observation.values[1]
        if observation.classification is not None:
            if observation.kind != "eoir":
                raise ValueError("Only EO/IR reports classifications in this subset.")
            classification = report.classification.add()
            classification.type = observation.classification
            if observation.classification_confidence is not None:
                classification.confidence = observation.classification_confidence
        elif observation.classification_confidence is not None:
            raise ValueError("Classification confidence requires a classification.")
        if observation.kind != "ais" and observation.identity is not None:
            raise ValueError("Only AIS reports an MMSI in this subset.")
        if observation.velocity_std_enu is not None and observation.velocity_enu is None:
            raise ValueError("Velocity errors require a velocity measurement.")
        if observation.kind != "ais" and observation.velocity_enu is not None:
            raise ValueError("Only AIS reports velocity in this subset.")
        self.validate(message)
        return message

    def validate(self, message):
        _validate_tree(message)
        content = message.WhichOneof("content")
        if content == "registration":
            registration = message.registration
            if registration.icd_version != ICD_VERSION:
                raise ValueError("Unsupported ICD version.")
            kind = _registration_kind(registration)
            if registration.status_definition.status_interval.value <= 0:
                raise ValueError("Status interval must be positive.")
            _validate_location_type(registration.status_definition.location_definition, "ais")
            _validate_location_type(registration.status_definition.field_of_view_definition, "radar")
            for mode in registration.mode_definition:
                if mode.settle_time.value < 0:
                    raise ValueError("Mode settle time must not be negative.")
                if mode.tracking_type != Registration.TRACKING_TYPE_NONE:
                    raise ValueError("This subset reports independent detections without local tracking.")
                if mode.task.concurrent_tasks != 0 or mode.task.command:
                    raise ValueError("This subset does not advertise task command support.")
                for area in mode.task.region_definition.region_area:
                    _validate_location_type(area, kind)
                if not mode.detection_definition:
                    raise ValueError("Registration must declare its detection geometry.")
                for definition in mode.detection_definition:
                    _validate_location_type(definition.location_type, kind)
                    if kind == "ais" and not any(
                            item.category in (Registration.DETECTION_REPORT_CATEGORY_DETECTION,
                                              Registration.DETECTION_REPORT_CATEGORY_OBJECT)
                            and item.type == "id" and item.units == "MMSI"
                            for item in definition.detection_report):
                        raise ValueError("AIS registration must declare id as MMSI.")
                    if kind == "eoir":
                        declared = {item.type for group in definition.detection_class_definition
                                    for item in group.class_definition}
                        if declared != CLASSES:
                            raise ValueError("EO/IR registration must declare both supported vessel classes.")
        elif content == "registration_ack":
            if not message.HasField("destination_id"):
                raise ValueError("Registration acknowledgement requires a destination.")
        elif content == "status_report":
            report = message.status_report
            if not report.HasField("node_location") or not report.HasField("field_of_view"):
                raise ValueError("Status must carry the public node position and orientation.")
            _validate_location(report.node_location)
            if report.field_of_view.WhichOneof("fov_oneof") != "range_bearing":
                raise ValueError("This subset uses a range/bearing field of view.")
            view = report.field_of_view.range_bearing
            _validate_bearing(view)
            if not view.HasField("horizontal_extent") or not 0 < view.horizontal_extent <= 360:
                raise ValueError("Status field of view needs a valid horizontal extent.")
            if not view.HasField("range") or view.range <= 0:
                raise ValueError("Status field of view needs a positive range.")
        elif content == "detection_report":
            report = message.detection_report
            geometry = report.WhichOneof("location_oneof")
            if geometry == "location":
                _validate_location(report.location)
            else:
                _validate_bearing(report.range_bearing)
                if report.range_bearing.HasField("elevation"):
                    raise ValueError("This subset reports horizontal bearings without an elevation measurement.")
            if report.HasField("id") and (_MMSI.fullmatch(report.id) is None or geometry != "location"):
                raise ValueError("Declared AIS id must be a nine-digit MMSI with a location.")
            if report.HasField("detection_confidence") and not 0 <= report.detection_confidence <= 1:
                raise ValueError("Detection confidence must be in [0, 1].")
            if len(report.classification) > 1:
                raise ValueError("This subset uses a single reported classification.")
            for classification in report.classification:
                if (classification.type not in CLASSES or geometry != "range_bearing"
                        or report.range_bearing.HasField("range") or classification.sub_class):
                    raise ValueError("Classification requires an azimuth-only EO/IR report and a declared class.")
                if classification.HasField("confidence") and not 0 <= classification.confidence <= 1:
                    raise ValueError("Classification confidence must be in [0, 1].")
        else:
            raise ValueError("Message type is outside the implemented SAPIENT subset.")
        return message

    def parse(self, payload: bytes):
        if not isinstance(payload, bytes) or not payload or len(payload) > 4 * 1024 * 1024:
            raise ValueError("A nonempty protobuf payload below 4 MiB is required.")
        try:
            message = SapientMessage.FromString(payload)
        except DecodeError as error:
            raise ValueError("Malformed SAPIENT protobuf payload.") from error
        return self.validate(message)

    def observed_time(self, message):
        return (message.timestamp.ToDatetime(tzinfo=timezone.utc) - self.epoch).total_seconds()

    def _arrival(self, message, sent_at, received_at):
        sent_at = None if sent_at is None else _finite(sent_at, "Sent time")
        received_at = _finite(received_at, "Received time")
        observed_at = self.observed_time(message)
        if (sent_at is None and observed_at > received_at + 1e-6) or (sent_at is not None and
                (observed_at > sent_at + 1e-6 or sent_at > received_at + 1e-6)):
            raise ValueError("Observation, transmission and reception times are out of order.")
        return observed_at, sent_at, received_at

    def decode_observation(self, message, context: SensorContext, sent_at, received_at, *, velocity_declared=False):
        self.validate(message)
        if message.WhichOneof("content") != "detection_report" or message.node_id != context.source_id:
            raise ValueError("Detection source does not match its registered context.")
        observed_at, sent_at, received_at = self._arrival(message, sent_at, received_at)
        report = message.detection_report
        geometry = report.WhichOneof("location_oneof")
        if context.kind == "ais" and geometry == "location":
            values = self._local_location(report.location)
        elif context.kind == "radar" and geometry == "range_bearing" and report.range_bearing.HasField("range"):
            values = (azimuth_to_bearing(report.range_bearing.azimuth), report.range_bearing.range)
        elif context.kind == "eoir" and geometry == "range_bearing" and not report.range_bearing.HasField("range"):
            values = (azimuth_to_bearing(report.range_bearing.azimuth),)
        else:
            raise ValueError("Detection geometry does not match its registered sensor kind.")
        classification = report.classification[0] if report.classification else None
        velocity_enu = errors_enu = None
        if context.kind == "ais" and velocity_declared and report.HasField("enu_velocity"):
            velocity = report.enu_velocity
            velocity_enu = velocity.east_rate, velocity.north_rate
            if (velocity.HasField("east_rate_error") and velocity.HasField("north_rate_error")
                    and min(velocity.east_rate_error, velocity.north_rate_error) >= 0):
                errors_enu = velocity.east_rate_error, velocity.north_rate_error
        return Observation(
            source_id=message.node_id, kind=context.kind, report_id=report.report_id,
            object_id=report.object_id, observed_at=observed_at, values=values,
            sent_at=sent_at, received_at=received_at,
            identity=report.id if report.HasField("id") else None,
            classification=classification.type if classification is not None else None,
            classification_confidence=(classification.confidence if classification is not None
                                       and classification.HasField("confidence") else None),
            velocity_enu=velocity_enu, velocity_std_enu=errors_enu,
        )


def _declares_ais_velocity(definition):
    return (
        definition.WhichOneof("velocity_units_oneof") == "enu_velocity_units"
        and definition.enu_velocity_units.east_north_rate_units == vel.SPEED_UNITS_MS
        and definition.WhichOneof("datum_oneof") == "location_datum"
        and definition.location_datum == loc.LOCATION_DATUM_WGS84_E
    )


def _declared_radar_period(mode):
    measures = [
        item for definition in mode.detection_definition for item in definition.detection_performance
        if item.type == RADAR_OBSERVATION_PERIOD
    ]
    if len(measures) != 1 or measures[0].units != "s":
        return None
    try:
        period = float(measures[0].unit_value)
    except ValueError:
        return None
    return period if math.isfinite(period) and period > 0 else None


class SourceRegistry:
    """Receiver state obtained from registration/status, with nominal error priors."""

    def __init__(self, codec: SapientCodec, expected_sources: dict[str, SensorContext], *, allow_unknown=False):
        self.codec = codec
        self._expected = dict(expected_sources)
        self.allow_unknown = allow_unknown
        self._ais_profile_sources: set[str] = set()
        self.contexts: dict[str, SensorContext] = {}
        self._modes: dict[str, set[str]] = {}
        self._status_received: set[str] = set()
        self._enu_velocity_modes: dict[str, set[str]] = {}
        self._active_modes: dict[str, str] = {}
        self._radar_periods: dict[str, dict[str, float | None]] = {}

    def handle(self, message, sent_at, received_at):
        self.codec.validate(message)
        self.codec._arrival(message, sent_at, received_at)
        source_id = message.node_id
        if source_id not in self._expected:
            if not self.allow_unknown or message.WhichOneof("content") != "registration":
                raise ValueError("Message is from an unknown source.")
            kind = _registration_kind(message.registration)
            self._expected[source_id] = SensorContext(source_id, kind, message.registration.name,
                bearing_std_deg=0.4 if kind == "eoir" else 0.3)
        content = message.WhichOneof("content")
        expected = self._expected[source_id]
        if content == "registration":
            kind = _registration_kind(message.registration)
            if kind != expected.kind:
                raise ValueError("Registered sensor kind differs from the public source configuration.")
            self.contexts[source_id] = replace(
                expected, kind=kind, name=message.registration.name or expected.name,
                east=0.0, north=0.0, heading_deg=0.0, fov_deg=360.0, max_range_m=0.0)
            self._modes[source_id] = {mode.mode_name for mode in message.registration.mode_definition}
            self._status_received.discard(source_id)
            self._active_modes.pop(source_id, None)
            self._ais_profile_sources.discard(source_id)
            profiles = [cap for cap in message.registration.capabilities
                        if cap.category == CAPABILITY_CATEGORY and cap.type == CAPABILITY_TYPE]
            if kind == "ais" and len(profiles) == 1 and profiles[0].value == CAPABILITY_VERSION:
                self._ais_profile_sources.add(source_id)
            self._enu_velocity_modes[source_id] = {
                mode.mode_name for mode in message.registration.mode_definition
                if any(_declares_ais_velocity(item.velocity_type) for item in mode.detection_definition)
            } if kind == "ais" else set()
            self._radar_periods[source_id] = {
                mode.mode_name: _declared_radar_period(mode) for mode in message.registration.mode_definition
            } if kind == "radar" else {}
            return None
        if source_id not in self.contexts:
            raise ValueError("Source must register before sending status or detections.")
        if content == "status_report":
            report = message.status_report
            if report.mode not in self._modes[source_id]:
                raise ValueError("Status mode was not declared in registration.")
            east, north = self.codec._local_location(report.node_location)
            view = report.field_of_view.range_bearing
            self.contexts[source_id] = replace(
                self.contexts[source_id], east=east, north=north, heading_deg=view.azimuth,
                fov_deg=view.horizontal_extent, max_range_m=view.range,
                period=self._radar_periods[source_id].get(report.mode) or expected.period)
            self._status_received.add(source_id)
            self._active_modes[source_id] = report.mode
            return None
        if content == "detection_report":
            if source_id not in self._status_received:
                raise ValueError("Source must send status before detections.")
            velocity_declared = self._active_modes[source_id] in self._enu_velocity_modes[source_id]
            observation = self.codec.decode_observation(
                message, self.contexts[source_id], sent_at, received_at, velocity_declared=velocity_declared,
            )
            if source_id in self._ais_profile_sources:
                profile = decode_ais_profile(message.additional_information)
                if profile is not None:
                    observation = profile.apply(observation)
            return observation
        raise ValueError("The source registry accepts registration, status and detections only.")
