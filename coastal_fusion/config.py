"""Validated JSON configuration for simulation, processing and evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from .domain import SensorContext
from .maintenance import DEFAULT_AIS_LOST_MAX_SECONDS, DEFAULT_DROP_DISPLAY_SECONDS


@dataclass
class VesselConfig:
    truth_id: str = "vessel-1"
    initial_state: list[float] = field(default_factory=lambda: [1000.0, 2.0, 500.0, 1.0])
    identity: str = "224000001"
    classification: str = "Small boat"
    process_noise: float = 0.0
    manoeuvres: list[dict] = field(default_factory=list)
    waypoints: list[dict] = field(default_factory=list)
    birth_time: float = 0.0
    display_name: str = ""
    radar_enabled: bool = True
    ais_enabled: bool = True
    eoir_enabled: bool = True
    ais_class: str = "fixed"
    navigation_status: str = "under_way"
    route_end: str = "stop"


@dataclass
class SensorConfig:
    kind: str = "radar"
    name: str = "Radar"
    enabled: bool = True
    node_id: str = ""
    east: float = 0.0
    north: float = 0.0
    heading_deg: float = 0.0
    period: float = 5.0
    offset: float = 0.0
    max_range_m: float = 10000.0
    fov_deg: float = 360.0
    bearing_std_deg: float = 0.3
    range_std_m: float = 10.0
    position_std_m: float = 8.0
    loss_probability: float = 0.0
    channel_loss_probability: float = 0.0
    send_delay: float = 0.0
    delay: float = 0.0
    delay_jitter: float = 0.0
    blackout_windows: list[list[float]] = field(default_factory=list)
    delay_windows: list[dict] = field(default_factory=list)
    classification_accuracy: float = 0.9
    classification_confidence: float = 0.9
    profile_id: str = ""

    def __post_init__(self):
        # Pin a deterministic node identity once; later display-name edits do not change it.
        if not self.node_id:
            self.node_id = str(uuid5(NAMESPACE_URL, f"coastal-fusion/{self.kind}/{self.name}"))

    @classmethod
    def from_dict(cls, data: dict) -> SensorConfig:
        content = dict(data)
        # Older scenario files and public recording metadata may supply this bound.
        content.pop("max_update_interval", None)
        return cls(**content)

    @property
    def source_id(self) -> str:
        return self.node_id

    def context(self) -> SensorContext:
        return SensorContext(
            source_id=self.source_id, kind=self.kind, name=self.name,
            east=self.east, north=self.north, heading_deg=self.heading_deg,
            bearing_std_deg=self.bearing_std_deg, range_std_m=self.range_std_m,
            position_std_m=self.position_std_m, fov_deg=self.fov_deg,
            max_range_m=self.max_range_m,
            period=self.period,
        )


@dataclass
class TrackingConfig:
    process_noise: float = 0.08
    gate: float = 5.0
    confirmation_hits: int = 3
    timeout: float = 25.0
    initial_velocity_std: float = 8.0
    eoir_gate: float = 3.0
    radar_prediction_sweeps: int = 3
    radar_lost_sweeps: int = 4
    radar_drop_sweeps: int = 5
    ais_lost_max_seconds: float = DEFAULT_AIS_LOST_MAX_SECONDS
    drop_display_seconds: float = DEFAULT_DROP_DISPLAY_SECONDS

    @classmethod
    def from_dict(cls, data):
        values = dict(data)
        # Older snapshots and events keep their recorded deadlines and lifetimes.
        values.pop("ais_receive_delay_budget", None)
        values.pop("ais_receive_margin_seconds", None)
        values.pop("radar_drop_display_sweeps", None)
        return cls(**values)

    def validate_maintenance(self):
        prediction, lost, drop = self.radar_prediction_sweeps, self.radar_lost_sweeps, self.radar_drop_sweeps
        if (any(type(value) is not int for value in (prediction, lost, drop))
                or not 1 <= prediction < lost < drop <= 999):
            raise ValueError("Radar thresholds require increasing integer sweep counts from 1 to 999.")
        lost_seconds = self.ais_lost_max_seconds
        if (isinstance(lost_seconds, bool) or not isinstance(lost_seconds, (int, float))
                or not 0.1 <= lost_seconds <= 10.0):
            raise ValueError("The AIS LOST window must be between 0.1 and 10 seconds.")
        marker_seconds = self.drop_display_seconds
        if (isinstance(marker_seconds, bool) or not isinstance(marker_seconds, (int, float))
                or not 1.0 <= marker_seconds <= 10.0):
            raise ValueError("The DROP marker duration must be between 1 and 10 seconds.")


@dataclass
class MetricConfig:
    p: float = 2.0
    cutoff: float = 100.0


CONSOLE_PUBLICATION_PERIOD = 1.0
TEMPORAL_MODES = ("reference", "available", "immediate")
DEFAULT_REFERENCE_CYCLE_INTERVAL = 5.0
MIN_REFERENCE_CYCLE_INTERVAL = 0.1
MAX_REFERENCE_CYCLE_INTERVAL = 60.0


def validate_cycle_interval(value) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or not MIN_REFERENCE_CYCLE_INTERVAL <= value <= MAX_REFERENCE_CYCLE_INTERVAL
            or round(value, 6) != value):
        raise ValueError("Cycle interval must be between 0.1 and 60 seconds, with at most six decimals.")
    return float(value)


@dataclass
class ScenarioConfig:
    name: str = "Coastal baseline"
    duration: float = 120.0
    fusion_period: float = 5.0
    fusion_start: float = 0.0
    truth_step: float = 1.0
    seed: int = 42
    epoch: str = "2026-01-01T00:00:00+00:00"
    origin_latitude: float = 36.5
    origin_longitude: float = -6.25
    origin_height: float = 0.0
    vessels: list[VesselConfig] = field(default_factory=lambda: [VesselConfig()])
    sensors: list[SensorConfig] = field(default_factory=lambda: [
        SensorConfig(),
        SensorConfig(kind="ais", name="AIS", period=8.0, offset=1.0),
        SensorConfig(kind="eoir", name="EOIR", east=-300.0,
                     north=100.0, period=4.0, offset=2.0, bearing_std_deg=0.4),
    ])
    tracking: TrackingConfig = field(default_factory=TrackingConfig)
    metrics: MetricConfig = field(default_factory=MetricConfig)
    map_settings: dict = field(default_factory=dict)
    annotations: list[dict] = field(default_factory=list)
    interactive: bool = False
    control_events: list[dict] = field(default_factory=list)
    live_limits: dict = field(default_factory=dict)
    recorded_until: float | None = None
    temporal_mode: str = "reference"
    data_group_wait: float | None = None
    cycle_interval: float | None = None

    @property
    def processing_cycle_interval(self) -> float | None:
        if self.temporal_mode != "reference":
            return None
        return self.fusion_period if self.cycle_interval is None else self.cycle_interval

    @property
    def epoch_datetime(self) -> datetime:
        value = datetime.fromisoformat(self.epoch.replace("Z", "+00:00"))
        if value.tzinfo is None:
            raise ValueError("The simulation epoch must include a UTC offset.")
        return value.astimezone(timezone.utc)

    def timestamp(self, seconds: float) -> datetime:
        return self.epoch_datetime + timedelta(seconds=float(seconds))

    def seconds(self, timestamp: datetime) -> float:
        return (timestamp - self.epoch_datetime).total_seconds()

    def to_dict(self) -> dict:
        content = asdict(self)
        # Omit optional defaults in the single current JSON representation.
        for key in ("map_settings", "annotations", "interactive", "control_events", "live_limits"):
            if not content[key]:
                content.pop(key)
        if content["recorded_until"] is None:
            content.pop("recorded_until")
        for key in ("radar_prediction_sweeps", "radar_lost_sweeps", "radar_drop_sweeps",
                    "ais_lost_max_seconds", "drop_display_seconds"):
            if content["tracking"][key] == getattr(TrackingConfig, key):
                content["tracking"].pop(key)
        for key, default in (("temporal_mode", "reference"), ("data_group_wait", None),
                             ("cycle_interval", None)):
            if content[key] == default:
                content.pop(key)
        for vessel in content["vessels"]:
            for key in ("waypoints", "birth_time"):
                if not vessel[key]:
                    vessel.pop(key)
            for key, default in (("display_name", ""), ("radar_enabled", True), ("ais_enabled", True),
                                 ("eoir_enabled", True), ("ais_class", "fixed"),
                                 ("navigation_status", "under_way"), ("route_end", "stop")):
                if vessel[key] == default:
                    vessel.pop(key)
        for sensor in content["sensors"]:
            if not sensor["profile_id"]:
                sensor.pop("profile_id")
        return content

    @classmethod
    def from_dict(cls, data: dict) -> ScenarioConfig:
        content = dict(data)
        content.pop("group_timeout", None)  # Ignore runtime policy fields outside the scenario model.
        if "vessels" in content:
            content["vessels"] = [VesselConfig(**item) for item in content["vessels"]]
        if "sensors" in content:
            content["sensors"] = [SensorConfig.from_dict(item) for item in content["sensors"]]
        if "tracking" in content:
            content["tracking"] = TrackingConfig.from_dict(content["tracking"])
        if "metrics" in content:
            content["metrics"] = MetricConfig(**content["metrics"])
        result = cls(**content)
        result.validate()
        return result

    @classmethod
    def load(cls, path: str | Path) -> ScenarioConfig:
        path = Path(path)
        result = cls.from_dict(json.loads(path.read_text(encoding="utf-8-sig")))
        return result

    @staticmethod
    def scenario_fields(data: dict) -> dict:
        """Keep portable scenario data separate from Console execution options."""
        scenario = {key: value for key, value in data.items()
                    if key not in {"temporal_mode", "fusion_period", "data_group_wait", "group_timeout", "cycle_interval"}}
        if isinstance(scenario.get("tracking"), dict):
            scenario["tracking"] = {key: value for key, value in scenario["tracking"].items()
                                    if key not in {"ais_receive_delay_budget", "radar_drop_display_sweeps"}}
        return scenario

    @classmethod
    def load_scenario(cls, path: str | Path) -> ScenarioConfig:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Configuration JSON must be an object.")
        return cls.from_dict(cls.scenario_fields(data))

    def to_scenario_dict(self) -> dict:
        return self.scenario_fields(self.to_dict())

    def save_scenario(self, path: str | Path) -> None:
        self.validate()
        Path(path).write_text(json.dumps(self.to_scenario_dict(), indent=2) + "\n", encoding="utf-8")

    def save(self, path: str | Path) -> None:
        self.validate()
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    def validate(self, *, require_sources=False) -> None:
        def finite(label, value, minimum=None, maximum=None, positive=False):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{label} must be a finite number.")
            if positive and value <= 0:
                raise ValueError(f"{label} must be greater than zero.")
            if minimum is not None and value < minimum:
                raise ValueError(f"{label} must be at least {minimum}.")
            if maximum is not None and value > maximum:
                raise ValueError(f"{label} must be at most {maximum}.")

        if not self.name.strip():
            raise ValueError("A scenario name is required.")
        finite("Duration", self.duration, positive=True, maximum=86400)
        finite("Fusion period", self.fusion_period, positive=True)
        finite("Fusion start", self.fusion_start, minimum=0, maximum=self.duration)
        if self.temporal_mode not in TEMPORAL_MODES:
            raise ValueError("Temporal mode must be reference, available or immediate.")
        if self.temporal_mode == "immediate" and (self.cycle_interval is not None or self.data_group_wait is not None):
            raise ValueError("Immediate processing does not use a cycle interval or a group wait.")
        if self.cycle_interval is not None:
            validate_cycle_interval(self.cycle_interval)
        if self.data_group_wait is not None:
            finite("Data group wait", self.data_group_wait, positive=True)
        finite("Truth integration step", self.truth_step, positive=True)
        if self.recorded_until is not None:
            finite("Recorded interval end", self.recorded_until, minimum=0, maximum=self.duration)
        event_budget = self.duration / self.fusion_period + self.duration / self.truth_step + self.duration / 0.1
        if self.temporal_mode == "reference" and self.cycle_interval is not None:
            event_budget += self.duration / self.cycle_interval
        event_budget += sum(self.duration / sensor.period for sensor in self.sensors if sensor.period > 0)
        if event_budget > 500000:
            raise ValueError("The configuration exceeds 500000 time steps; shorten the run or increase the periods.")
        if not isinstance(self.seed, int) or isinstance(self.seed, bool) or not 0 <= self.seed < 2**32:
            raise ValueError("Seed must be an integer in [0, 2**32).")
        self.epoch_datetime
        finite("Origin latitude", self.origin_latitude, minimum=-89, maximum=89)
        finite("Origin longitude", self.origin_longitude, minimum=-180, maximum=180)
        finite("Origin height", self.origin_height)
        if not isinstance(self.interactive, bool):
            raise ValueError("Interactive mode must be a boolean.")
        if not isinstance(self.map_settings, dict) or not isinstance(self.annotations, list):
            raise ValueError("Map settings and annotations have invalid types.")
        if self.map_settings.get("kind", "iberia") != "iberia" or set(self.map_settings)-{"kind"}:
            raise ValueError("Scenario maps use the packaged Iberian atlas.")
        for annotation in self.annotations:
            if not isinstance(annotation, dict) or annotation.get("kind") not in {"point", "line", "polygon", "circle"}:
                raise ValueError("An annotation requires a supported kind.")
            points = annotation.get("points", [])
            required = {"point": 1, "line": 2, "polygon": 3, "circle": 1}[annotation["kind"]]
            if len(points) < required:
                raise ValueError("An annotation has too few points.")
            if annotation["kind"] == "circle":
                if len(points) != 1:
                    raise ValueError("A circle requires one centre point.")
                finite("Circle radius", annotation.get("radius_m"), positive=True)
            for point in points:
                if len(point) != 2:
                    raise ValueError("Annotation points require east and north coordinates.")
                for coordinate in point:
                    finite("Annotation coordinate", coordinate)
        if not isinstance(self.live_limits, dict):
            raise ValueError("Scenario motion limits must be an object.")
        for key, value in self.live_limits.items():
            if key not in {"max_speed", "max_acceleration", "max_turn_rate_deg"}:
                raise ValueError(f"Unsupported scenario motion limit: {key}")
            finite(f"Motion {key}", value, positive=True)
        if not isinstance(self.control_events, list):
            raise ValueError("Interactive controls must be a list.")
        for event in self.control_events:
            if not isinstance(event, dict) or event.get("action") not in {"target", "course", "stop", "visibility", "create", "availability", "source_availability"}:
                raise ValueError("Unsupported interactive control action.")
            finite("Control time", event.get("time"), minimum=0)
            if not isinstance(event.get("vessel_id"), str) or not event["vessel_id"]:
                raise ValueError("A control requires a vessel ID.")
            action = event["action"]
            if action == "target":
                finite("Target east", event.get("east"))
                finite("Target north", event.get("north"))
                if not isinstance(event.get("stop_on_arrival", True), bool):
                    raise ValueError("Arrival-stop control requires a boolean.")
            if action == "course":
                finite("Course", event.get("heading_deg"))
            if "speed" in event:
                finite("Control speed", event["speed"], minimum=0)
            if action == "visibility" and not isinstance(event.get("visible"), bool):
                raise ValueError("Visibility control requires a boolean.")
            if action == "availability":
                if event.get("kind") not in {"radar", "ais", "eoir"} or not isinstance(event.get("available"), bool):
                    raise ValueError("Availability requires a source kind and a boolean.")
                if "source_id" in event:
                    UUID(event["source_id"])
            if action == "source_availability":
                UUID(event.get("source_id", ""))
                if not isinstance(event.get("available"), bool):
                    raise ValueError("Source availability requires a boolean.")
            if action == "create":
                if not isinstance(event.get("vessel"), dict):
                    raise ValueError("Create control requires a vessel configuration.")
                vessel = VesselConfig(**event["vessel"])
                if vessel.truth_id != event["vessel_id"]:
                    raise ValueError("Created vessel and control identifiers differ.")
                replace(self, vessels=[vessel], control_events=[]).validate()
        if require_sources and (not self.sensors or not any(sensor.enabled for sensor in self.sensors)):
            raise ValueError("At least one source must be enabled.")
        source_ids = []
        for sensor in self.sensors:
            if not isinstance(sensor.profile_id, str):
                raise ValueError("Sensor profile identifier must be text.")
            if sensor.kind not in {"radar", "ais", "eoir"} or not sensor.name.strip():
                raise ValueError("Each sensor needs a name and a supported kind.")
            UUID(sensor.source_id)
            source_ids.append(sensor.source_id)
            for key in ("east", "north", "heading_deg"):
                finite(f"{sensor.name}: {key}", getattr(sensor, key))
            for key in ("period", "max_range_m", "fov_deg", "bearing_std_deg", "range_std_m", "position_std_m"):
                finite(f"{sensor.name}: {key}", getattr(sensor, key), positive=True)
            finite("Field of view", sensor.fov_deg, maximum=360)
            for key in ("offset", "send_delay", "delay", "delay_jitter"):
                finite(f"{sensor.name}: {key}", getattr(sensor, key), minimum=0)
            for key in ("loss_probability", "channel_loss_probability", "classification_accuracy", "classification_confidence"):
                finite(f"{sensor.name}: {key}", getattr(sensor, key), minimum=0, maximum=1)
            for window in sensor.blackout_windows:
                if len(window) != 2:
                    raise ValueError("Blackout windows require start and end.")
                finite("Blackout start", window[0], minimum=0)
                finite("Blackout end", window[1], minimum=window[0])
            for window in sensor.delay_windows:
                for key in ("start", "end", "delay"):
                    finite(f"Delay window {key}", window[key], minimum=0)
                if window["end"] < window["start"]:
                    raise ValueError("Delay window end precedes its start.")
        if len(set(source_ids)) != len(source_ids):
            raise ValueError("Source IDs must be unique.")
        truth_ids = []
        for vessel in self.vessels:
            truth_ids.append(vessel.truth_id)
            if not vessel.truth_id or len(vessel.initial_state) != 4:
                raise ValueError("Each vessel requires an ID and four initial state components.")
            for value in vessel.initial_state:
                finite("Vessel state", value)
            finite("Initial vessel speed", math.hypot(vessel.initial_state[1], vessel.initial_state[3]))
            if not (isinstance(vessel.identity, str) and vessel.identity.isascii() and vessel.identity.isdigit() and len(vessel.identity) == 9):
                raise ValueError("A declared MMSI must contain nine digits.")
            if vessel.classification not in {"Large ship", "Small boat"}:
                raise ValueError("Unsupported vessel classification.")
            finite("Truth process noise", vessel.process_noise, minimum=0)
            finite("Vessel birth time", vessel.birth_time, minimum=0)
            if not isinstance(vessel.display_name, str):
                raise ValueError("Vessel display name must be text.")
            if any(not isinstance(getattr(vessel, key), bool) for key in ("radar_enabled", "ais_enabled", "eoir_enabled")):
                raise ValueError("Per-source vessel availability must be boolean.")
            if vessel.ais_class not in {"fixed", "A", "B_SO", "B_CS", "none"}:
                raise ValueError("Unsupported simulated AIS class.")
            if vessel.navigation_status not in {"under_way", "at_anchor", "moored", "not_under_command", "restricted_manoeuvrability", "constrained_draught", "aground", "fishing", "sailing"}:
                raise ValueError("Unsupported AIS navigation status.")
            if vessel.route_end not in {"stop", "continue", "repeat"}:
                raise ValueError("Unsupported route end behaviour.")
            for waypoint in vessel.waypoints:
                if not isinstance(waypoint, dict):
                    raise ValueError("Each waypoint must be an object.")
                finite("Waypoint east", waypoint.get("east"))
                finite("Waypoint north", waypoint.get("north"))
                finite("Waypoint speed", waypoint.get("speed"), positive=True)
            if vessel.waypoints and vessel.manoeuvres:
                raise ValueError("Choose waypoints or timed manoeuvres for a vessel, not both.")
            for manoeuvre in vessel.manoeuvres:
                finite("Manoeuvre time", manoeuvre["time"], minimum=0)
                finite("East velocity", manoeuvre["east_velocity"])
                finite("North velocity", manoeuvre["north_velocity"])
        if len(set(truth_ids)) != len(truth_ids):
            raise ValueError("Truth IDs must be unique.")
        finite("Tracking process noise", self.tracking.process_noise, minimum=0)
        self.tracking.validate_maintenance()
        for key in ("gate", "timeout", "initial_velocity_std", "eoir_gate"):
            finite(f"Tracking {key}", getattr(self.tracking, key), positive=True)
        if not isinstance(self.tracking.confirmation_hits, int) or isinstance(self.tracking.confirmation_hits, bool) or self.tracking.confirmation_hits < 1:
            raise ValueError("Confirmation requires at least one distinct observation instant.")
        finite("GOSPA order", self.metrics.p, minimum=1)
        finite("GOSPA cutoff", self.metrics.cutoff, positive=True)
