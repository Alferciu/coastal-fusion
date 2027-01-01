"""Read-only geometry and duplicate-reception details for the Inspector.

These helpers consume public source geometry, published estimates and existing
report decisions. They never measure EO/IR range, associate observations, update
attributes or read simulation truth.
"""
from __future__ import annotations

import json
import math

from .recording import report_from_dict


_EPSILON = 1e-8


def _value(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _available(value, timestamp):
    return _finite(value) and value <= timestamp + _EPSILON


def calculated_track_geometry(sensor, track, publication_time):
    """Geometry from a known fixed source to an estimate at this publication.

    The caller supplies source and track coordinates in the same local ENU
    reference. Only source east/north and the published track east/north are
    read. In particular, sensor range limits and private vessel states cannot
    supply the distance. This is display geometry, not an EO/IR measurement.
    A mismatched publication instant or absent/nonfinite position yields None.
    """
    if sensor is None or track is None or not _finite(publication_time):
        return None
    track_time = _value(track, "time")
    if not _finite(track_time) or abs(track_time - publication_time) > _EPSILON:
        return None
    east, north = _value(sensor, "east"), _value(sensor, "north")
    state = _value(track, "state")
    if not isinstance(state, (list, tuple)) or len(state) < 3:
        return None
    if not all(_finite(value) for value in (east, north, state[0], state[2])):
        return None
    delta_east, delta_north = state[0] - east, state[2] - north
    distance = math.hypot(delta_east, delta_north)
    if not math.isfinite(distance):
        return None
    return {"distance_m": distance,
            "bearing_deg": (math.degrees(math.atan2(delta_east, delta_north)) % 360
                            if distance else None),
            "reference_time": publication_time}


def _causal(report, timestamp, execution_id, *, incorporated=False):
    if execution_id is not None and report.execution_id != execution_id:
        return False
    required = (report.observed_at, report.received_at, report.decision_at)
    if incorporated:
        required += (report.incorporated_at,)
    return (all(_available(value, timestamp) for value in required)
            and (report.sent_at is None or _available(report.sent_at, timestamp)))


def _key(report):
    # This identifies an already classified copy of a product. It never
    # substitutes for the recorded association or deduplication decision.
    return (report.execution_id, report.observed_at, report.identity, tuple(report.values))


def _report_availability(report):
    return max(value for value in (report.observed_at, report.sent_at, report.received_at,
               report.incorporated_at, report.decision_at) if value is not None)


def duplicate_report_entries_at(reader, track, publication_time, execution_id=None, *, reports=None, since=None):
    """Return each recorded AIS copy with the first instant its provenance is visible.

    An explicit recorded track number is respected. A duplicate that retained
    no track number is linked only to an already incorporated AIS product for
    this track, with identical execution, observation origin, identity AND
    complete values. This recovers display provenance; it does not run a new
    association or deduplication policy. MMSI alone never links a reception.

    All required arrival and decision times must already be available. The
    database query reads only reports and never retrieves private reference data.
    """
    if not _finite(publication_time):
        raise ValueError("Publication time must be finite.")
    if reader is None:
        rows = list(reports or ())
        canonical = {}
        for report in rows:
            if (report.kind == "ais" and report.status == "incorporated" and report.track_number == track.number
                    and _causal(report, publication_time, execution_id, incorporated=True)):
                key, stamp = _key(report), _report_availability(report)
                canonical[key] = min(stamp, canonical.get(key, stamp))
        entries = []
        for index, report in enumerate(rows):
            if (report.kind == "ais" and report.status == "duplicate" and report.association == "duplicate"
                    and _causal(report, publication_time, execution_id)):
                stamp = _report_availability(report)
                if report.track_number != track.number:
                    if report.track_number is not None or _key(report) not in canonical:
                        continue
                    stamp = max(stamp, canonical[_key(report)])
                if since is None or stamp >= since - _EPSILON:
                    entries.append((stamp, index, report))
        return entries
    else:
        # Equal numeric JSON values compare numerically (1 and 1.0 are equal),
        # preserving complete-value equality rather than matching only MMSI.
        causal = """json_extract({alias}.data,'$.observed_at')<=:time
            AND {alias}.received_at<=:time
            AND json_extract({alias}.data,'$.decision_at')<=:time
            AND (json_extract({alias}.data,'$.sent_at') IS NULL
                 OR json_extract({alias}.data,'$.sent_at')<=:time)
            AND (:execution IS NULL OR {alias}.execution_id=:execution)"""
        available = """MAX({alias}.received_at,json_extract({alias}.data,'$.observed_at'),
            json_extract({alias}.data,'$.decision_at'),
            COALESCE(json_extract({alias}.data,'$.sent_at'),{alias}.received_at))"""
        query = """WITH matched AS (
            SELECT d.id,d.data, """ + available.format(alias="d") + """ AS reception,
            CASE WHEN d.track_number=:track THEN """ + available.format(alias="d") + """
              ELSE (SELECT MIN(MAX(json_extract(c.data,'$.incorporated_at'), """ + available.format(alias="c") + """))
                FROM reports c WHERE c.track_number=:track
                  AND c.status='incorporated' AND json_extract(c.data,'$.kind')='ais'
                  AND c.execution_id IS d.execution_id
                  AND """ + causal.format(alias="c") + """
                  AND json_extract(c.data,'$.incorporated_at')<=:time
                  AND json_extract(c.data,'$.observed_at')=json_extract(d.data,'$.observed_at')
                  AND json_extract(c.data,'$.identity') IS json_extract(d.data,'$.identity')
                  AND json_array_length(c.data,'$.values')=json_array_length(d.data,'$.values')
                  AND NOT EXISTS (
                    SELECT 1 FROM json_each(c.data,'$.values') cv
                    JOIN json_each(d.data,'$.values') dv ON cv.key=dv.key
                    WHERE cv.value IS NOT dv.value))
              END AS linked_at
            FROM reports d
            WHERE d.status='duplicate'
              AND json_extract(d.data,'$.kind')='ais'
              AND json_extract(d.data,'$.association')='duplicate'
              AND """ + causal.format(alias="d") + """
              AND (d.track_number=:track OR d.track_number IS NULL)
        )
        SELECT MAX(reception,linked_at),id,data FROM matched
        WHERE linked_at IS NOT NULL AND (:since IS NULL OR MAX(reception,linked_at)>=:since)"""
        parameters = {"track": track.number, "time": publication_time + _EPSILON,
                      "execution": execution_id, "since": None if since is None else since - _EPSILON}
        return [(stamp, identifier, report_from_dict(json.loads(data)))
                for stamp, identifier, data in reader.connection.execute(query, parameters)]


def duplicate_sources_at(reader, track, publication_time, sensors, execution_id=None, *, reports=None):
    """Summarize the last recorded copy and count of each secondary receiver."""
    grouped = {}
    for _, identifier, report in duplicate_report_entries_at(
            reader, track, publication_time, execution_id, reports=reports):
        grouped.setdefault(report.source_id, []).append((identifier, report))
    histories = [(max(history, key=lambda item: (item[1].received_at, item[1].decision_at,
        item[1].observed_at, item[1].report_id, item[0]))[1], len(history)) for history in grouped.values()]
    sensor_values = sensors.values() if isinstance(sensors, dict) else sensors
    names = {(_value(sensor, "source_id") or _value(sensor, "node_id")):
             _value(sensor, "name") for sensor in sensor_values}
    return [{"source_id": report.source_id,
             "name": names.get(report.source_id) or report.source_id,
             "kind": report.kind, "role": "duplicate_reception",
             "latest_report_id": report.report_id, "latest_report": report,
             "latest_observed_at": report.observed_at,
             "latest_received_at": report.received_at,
             "latest_decided_at": report.decision_at,
             "duplicate_count": count,
             "age": max(0.0, publication_time - report.observed_at)}
            for report, count in sorted(histories, key=lambda item: item[0].source_id)]
