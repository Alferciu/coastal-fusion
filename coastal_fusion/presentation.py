"""Time-limited presentation of recorded data, independent of the UI."""

from __future__ import annotations

from typing import Any

from .domain import ReportRecord

EPSILON = 1e-8

def _has_happened(value, now):
    return value is not None and value <= now + EPSILON

def report_at_time(report: ReportRecord, now: float) -> dict[str, Any]:
    """Project a mutable final record into information available during replay.

    In particular the final association is not evidence of an earlier association.
    Decoded measurements and raw messages are only exposed after reception.
    """
    received = _has_happened(report.received_at, now)
    decision_at = getattr(report, "decision_at", None)
    decided = _has_happened(decision_at, now)
    incorporated = received and _has_happened(report.incorporated_at, now) and (decision_at is None or decided)
    sent = _has_happened(report.sent_at, now)
    generation_loss = report.status == "dropped_generation" and report.observed_at <= now + EPSILON
    channel_loss = report.status == "dropped_channel" and sent
    source_invalid = report.status == "invalid_source" and decided
    reason_known = False
    if incorporated:
        status = report.status
        reason_known = True
    elif generation_loss or channel_loss or source_invalid:
        status = report.status
        reason_known = True
    elif received:
        # A final rejection can happen at a later fusion cycle than reception.
        # For invalid reports without decision_at, use the time of reception.
        rejection_known = decided or (decision_at is None and report.status == "invalid")
        status = report.status if rejection_known else "pending_fusion"
        reason_known = rejection_known
    elif sent:
        status = "pending_outside_interval" if report.status == "pending_outside_interval" else "in_transit"
        reason_known = status == "pending_outside_interval"
    elif report.status == "pending_outside_interval" and report.sent_at is None and report.observed_at <= now + EPSILON:
        status = report.status
        reason_known = True
    elif _has_happened(report.scheduled_send_at, now) and report.received_at is None:
        status = report.status if report.status in {"dropped", "lost", "sensor_lost", "channel_lost"} else "queued"
        reason_known = status != "queued"
    else:
        status = "generated"
    return {
        "report_id": report.report_id, "source_id": report.source_id, "kind": report.kind,
        "observed_at": report.observed_at, "scheduled_send_at": report.scheduled_send_at,
        "sent_at": report.sent_at if sent else None,
        "received_at": report.received_at if received else None,
        "incorporated_at": report.incorporated_at if incorporated else None,
        "decision_at": decision_at if decided else None,
        "status": status, "association": report.association if incorporated else "",
        "track_number": report.track_number if incorporated else None,
        "reason": report.reason if reason_known else "",
        "values": list(report.values) if received else [],
        "identity": report.identity if received else None,
        "classification": report.classification if received else None,
        "effective_delay": report.effective_delay if received else None,
        "payload_bytes": report.payload_bytes if received else None,
        "message_text": report.message_text if received else "Message has not been received at this replay time.",
    }

