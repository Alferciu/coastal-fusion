"""Inspect original decoded SAPIENT fields without replacing them by ENU values."""

from google.protobuf import text_format
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage


def _enum(message, field):
    if not message.HasField(field):
        return None
    value = getattr(message, field)
    descriptor = message.DESCRIPTOR.fields_by_name[field].enum_type
    return descriptor.values_by_number[value].name if value in descriptor.values_by_number else f"UNKNOWN({value})"


def _units(geometry, coordinate_system):
    if not coordinate_system:
        return {}
    if geometry == "range_bearing":
        angular = "deg" if "DEGREES" in coordinate_system else "rad" if "RADIANS" in coordinate_system else None
        distance = "km" if coordinate_system.endswith("_KM") else "m" if coordinate_system.endswith("_M") else None
        return {"azimuth": angular, "elevation": angular, "azimuth_error": angular,
                "elevation_error": angular, "range": distance, "range_error": distance}
    if "LAT_LNG_DEG_M" in coordinate_system:
        return {"x": "deg", "y": "deg", "z": "m"}
    if "LAT_LNG_RAD_M" in coordinate_system:
        return {"x": "rad", "y": "rad", "z": "m"}
    if coordinate_system.endswith("UTM_M"):
        return {"x": "m", "y": "m", "z": "m"}
    return {}


def original_sapient_measurement(record):
    """Return the recorded protobuf's numeric components, units and references.

    ``ReportRecord.values`` is deliberately not a fallback: its bearing is an
    east-origin radian value and AIS positions are already transformed to ENU.
    The raw protobuf text is parsed with the official generated schema. Numeric
    Python values keep decoded precision; the UI may use repr/str, not a fixed
    low-decimal format. Missing components remain absent, including EO/IR range.
    This is inspection, not another protocol validation or geometry conversion.
    """
    raw = record.get("message_text") if isinstance(record, dict) else getattr(record, "message_text", None)
    if not isinstance(raw, str) or not raw.strip():
        return {"available": False, "reason": "Original SAPIENT message is not recorded."}
    message = SapientMessage()
    try:
        text_format.Parse(raw, message)
    except text_format.ParseError:
        return {"available": False, "reason": "Recorded SAPIENT text cannot be decoded."}
    if message.WhichOneof("content") != "detection_report":
        return {"available": False, "reason": "Recorded message is not a DetectionReport."}
    report = message.detection_report
    kind = report.WhichOneof("location_oneof")
    if kind is None:
        return {"available": False, "reason": "DetectionReport contains no original location measure."}
    geometry = getattr(report, kind)
    coordinate_system = _enum(geometry, "coordinate_system")
    units = _units(kind, coordinate_system)
    components = tuple((field.name, value, units.get(field.name)) for field, value in geometry.ListFields()
                       if field.name not in {"coordinate_system", "datum", "utm_zone"})
    classes = tuple({"type": item.type if item.HasField("type") else None,
                     "confidence": item.confidence if item.HasField("confidence") else None}
                    for item in report.classification)
    observed_utc = None
    if message.HasField("timestamp"):
        try:
            observed_utc = message.timestamp.ToJsonString()
        except ValueError:
            # Rejected frames may still carry an inspectable measurement.
            pass
    return {
        "available": True,
        "measurement_type": "RangeBearing" if kind == "range_bearing" else "Location",
        "components": components,
        "coordinate_system": coordinate_system,
        "datum": _enum(geometry, "datum"),
        "utm_zone": geometry.utm_zone if kind == "location" and geometry.HasField("utm_zone") else None,
        "source_id": message.node_id if message.HasField("node_id") else None,
        "report_id": report.report_id if report.HasField("report_id") else None,
        "object_id": report.object_id if report.HasField("object_id") else None,
        "observed_utc": observed_utc,
        "timestamp_seconds": message.timestamp.seconds if message.HasField("timestamp") else None,
        "timestamp_nanos": message.timestamp.nanos if message.HasField("timestamp") else None,
        "identity": report.id if report.HasField("id") else None,
        "classifications": classes,
    }
