"""Causal display summaries of historical source contributions.

This module does not associate observations, change track attributes or query
simulation truth. ``recent_seconds`` is a presentation threshold supplied by the
caller; it is not a tracking lifetime or a claim of continuous observability.
"""

from __future__ import annotations

import math

from .ais_cadence import AIS_NAVIGATION_STATUSES
from .domain import ReportRecord, TrackSnapshot


_EPSILON = 1e-8


def _value(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _available(timestamp, publication_time):
    return (timestamp is not None and isinstance(timestamp, (int, float))
            and math.isfinite(timestamp) and timestamp <= publication_time + _EPSILON)


def source_provenance(track: TrackSnapshot, reports: list[ReportRecord], sensors,
                      publication_time: float, recent_seconds: float) -> list[dict]:
    """Describe each historically contributing source using available evidence.

    Only reports marked ``incorporated`` for this track and already observed,
    received, decided (when present), sent (when present) and incorporated at the
    publication instant qualify. ``track.source_ids`` preserves contributors
    whose detailed reports are absent from the caller's supplied history.

    ``latest_received_at``, ``latest_observed_at`` and
    ``latest_incorporated_at`` are independent maxima and need not belong to the
    same report. ``age`` is publication time minus the most recent incorporated
    observation origin. A delayed arrival does not rejuvenate its observation.
    To make out-of-order arrivals explicit, ``latest_received_report_id``,
    ``latest_received_report_observed_at`` and ``latest_received_report_age``
    describe the single most recently received eligible report. In contrast,
    ``latest_report_id`` identifies the most recently incorporated report.
    ``latest_classification`` and its observation time describe the most recent
    incorporated EO/IR report from this source that supplied a classification.
    The AIS navigation status comes from the newest observation from that source
    that declared it for the track's current MMSI.

    Equal-time choices use receive/incorporation/observation time and raw report
    ID as deterministic tie-breaks, independently of input order. A source with
    missing detailed history has unknown times/age and is never called recent.
    ``current_observability`` remains ``unknown``: discrete contributions and a
    display recency threshold cannot establish that a sensor currently sees a
    target. Track number is used only for filtering, never as a source identity.
    """
    publication_time = float(publication_time)
    recent_seconds = float(recent_seconds)
    if not math.isfinite(publication_time):
        raise ValueError("Publication time must be finite.")
    if not math.isfinite(recent_seconds) or recent_seconds < 0:
        raise ValueError("Display recency interval must be finite and nonnegative.")

    sensor_values = sensors.values() if isinstance(sensors, dict) else sensors
    context = {}
    for sensor in sensor_values:
        identifier = _value(sensor, "source_id") or _value(sensor, "node_id")
        if identifier:
            context[identifier] = sensor

    grouped = {identifier: [] for identifier in track.source_ids}
    for report in reports:
        if report.status != "incorporated" or report.track_number != track.number:
            continue
        required = (report.observed_at, report.received_at, report.incorporated_at)
        optional = (report.sent_at, report.decision_at)
        if not all(_available(timestamp, publication_time) for timestamp in required):
            continue
        if not all(timestamp is None or _available(timestamp, publication_time) for timestamp in optional):
            continue
        grouped.setdefault(report.source_id, []).append(report)

    summaries = []
    for identifier, history in sorted(grouped.items()):
        sensor = context.get(identifier)
        latest = max(history, key=lambda item: (item.incorporated_at, item.received_at,
                     item.observed_at, item.report_id)) if history else None
        classified = max((item for item in history if item.kind == 'eoir' and item.classification),
                         key=lambda item: (item.incorporated_at, item.received_at,
                                           item.observed_at, item.report_id), default=None)
        navigation = max((item for item in history if item.kind == 'ais' and item.ais_class == 'A'
                          and track.identity and item.identity == track.identity
                          and item.navigation_status in AIS_NAVIGATION_STATUSES),
                         key=lambda item: (item.observed_at, item.incorporated_at,
                                           item.received_at, item.report_id), default=None)
        received = max(history, key=lambda item: (item.received_at, item.incorporated_at,
                       item.observed_at, item.report_id)) if history else None
        observed_at = max(item.observed_at for item in history) if history else None
        age = max(0.0, publication_time - observed_at) if observed_at is not None else None
        received_age = max(0.0, publication_time - received.observed_at) if received is not None else None
        summaries.append({
            "source_id": identifier,
            "name": _value(sensor, "name", identifier) if sensor is not None else identifier,
            "kind": _value(sensor, "kind", latest.kind if latest else None) if sensor is not None else latest.kind if latest else None,
            "latest_report_id": latest.report_id if latest else None,
            "latest_classification": classified.classification if classified else None,
            "classification_observed_at": classified.observed_at if classified else None,
            "navigation_status": navigation.navigation_status if navigation else None,
            "navigation_observed_at": navigation.observed_at if navigation else None,
            "latest_received_at": received.received_at if received else None,
            "latest_observed_at": observed_at,
            "latest_incorporated_at": latest.incorporated_at if latest else None,
            "age": age,
            "recent": age is not None and age <= recent_seconds + _EPSILON,
            "latest_received_report_id": received.report_id if received else None,
            "latest_received_report_observed_at": received.observed_at if received else None,
            "latest_received_report_age": received_age,
            "current_observability": "unknown",
        })
    return summaries
