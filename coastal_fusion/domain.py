"""Plain data contracts shared by the engine, exports and desktop interface.

Observation deliberately has no ground-truth identity or state reference.
TruthPoint is only used by simulation, evaluation and the evaluation display.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from typing import Any


@dataclass(frozen=True)
class SensorContext:
    source_id: str
    kind: str
    name: str
    east: float = 0.0
    north: float = 0.0
    heading_deg: float = 0.0
    bearing_std_deg: float = 1.0
    range_std_m: float = 10.0
    position_std_m: float = 8.0
    fov_deg: float = 360.0
    max_range_m: float = 10000.0
    period: float | None = None


@dataclass(frozen=True)
class Observation:
    source_id: str
    kind: str
    report_id: str
    object_id: str
    observed_at: float
    values: tuple[float, ...]
    sent_at: float | None = 0.0
    received_at: float = 0.0
    identity: str | None = None
    classification: str | None = None
    classification_confidence: float | None = None
    ais_mode: str | None = None
    ais_class: str | None = None
    navigation_status: str | None = None
    velocity_enu: tuple[float, float] | None = None
    velocity_std_enu: tuple[float, float] | None = None
    ais_fixed_period: float | None = None
    ingress_order: int | None = None

    @property
    def processing_order(self):
        """Use recorded ingestion order, falling back to the report ID when absent."""
        if self.ingress_order is None:
            return True, self.report_id
        return False, self.ingress_order


@dataclass
class ReportRecord:
    report_id: str
    source_id: str
    kind: str
    observed_at: float
    scheduled_send_at: float | None
    requested_delay: float | None
    sent_at: float | None = None
    received_at: float | None = None
    incorporated_at: float | None = None
    decision_at: float | None = None
    effective_delay: float | None = None
    status: str = "generated"
    association: str = ""
    reason: str = ""
    track_number: str | None = None
    values: tuple[float, ...] = ()
    identity: str | None = None
    classification: str | None = None
    payload_bytes: int = 0
    message_text: str = ""
    execution_id: str | None = None
    observed_local_at: float | None = None
    observed_utc: str | None = None
    received_wall_at: float | None = None
    ais_mode: str | None = None
    ais_class: str | None = None
    navigation_status: str | None = None
    velocity_enu: tuple[float, float] | None = None
    velocity_std_enu: tuple[float, float] | None = None
    ais_fixed_period: float | None = None


@dataclass(frozen=True)
class TruthPoint:
    truth_id: str
    time: float
    state: tuple[float, float, float, float]
    classification: str
    identity: str
    execution_id: str | None = None


@dataclass(frozen=True)
class TrackSnapshot:
    number: str
    confirmed: bool
    status: str
    time: float
    state: tuple[float, float, float, float]
    covariance: tuple[tuple[float, ...], ...]
    internal_time: float
    last_kinematic_at: float
    distinct_hits: int
    source_ids: tuple[str, ...]
    position_aoi: float
    identity: str | None = None
    identity_source: str | None = None
    identity_at: float | None = None
    identity_aoi: float | None = None
    classification: str | None = None
    classification_source: str | None = None
    classification_at: float | None = None
    classification_aoi: float | None = None
    classification_confidence: float | None = None
    predicted: bool = False
    report_ids: tuple[str, ...] = ()
    maintenance: dict[str, float] | None = None
    kinematic_source_origins: tuple[tuple[str, float], ...] = ()
    kinematic_supports: dict[str, dict[str, str | float | None]] = field(default_factory=dict)


def snapshot_to_dict(snapshot):
    """Omit absent additive metadata in serialized snapshots."""
    content = asdict(snapshot)
    for track in content["tracks"]:
        if track.get("maintenance") is None:
            track.pop("maintenance", None)
        for key in ("kinematic_source_origins", "kinematic_supports"):
            if not track.get(key):
                track.pop(key, None)
    return content


@dataclass(frozen=True)
class MetricPoint:
    time: float
    gospa: float | None
    localisation: float | None
    missed: float | None
    false: float | None
    truth_count: int | None
    confirmed_count: int
    candidate_count: int
    received_count: int = 0
    admitted_count: int = 0
    rejected_count: int = 0
    dropped_count: int = 0


@dataclass(frozen=True)
class Snapshot:
    time: float
    tracks: tuple[TrackSnapshot, ...]
    truth: tuple[TruthPoint, ...]
    metrics: MetricPoint
    last_processed_at: float | None
    execution_id: str | None = None
    local_time: float | None = None


@dataclass
class RunResult:
    run_id: str
    configuration: dict[str, Any]
    snapshots: list[Snapshot] = field(default_factory=list)
    reports: list[ReportRecord] = field(default_factory=list)
    control_messages: list[dict[str, Any]] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    wall_duration: float = 0.0
    state: str = "completed"
    interactive_events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        content = asdict(self)
        content["snapshots"] = [snapshot_to_dict(snapshot) for snapshot in self.snapshots]
        if not content["interactive_events"]:
            content.pop("interactive_events")
        return content

    def semantic_fingerprint(self) -> str:
        """Ignore execution identity and wall time, preserving experimental data."""
        content = self.to_dict()
        for key in ("run_id", "wall_duration", "versions"):
            content.pop(key, None)
        # Ephemeral operating-system ports are intentionally not recorded.
        encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
