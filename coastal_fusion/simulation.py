"""Private reference trajectories and processed observations from simulated sensors."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, replace
from copy import deepcopy
import hashlib
import math
import threading

import numpy as np
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import Cartesian2DToBearing, CartesianToBearingRange
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.types.groundtruth import GroundTruthState

from .ais_cadence import AIS_CLASSES, reported_ground_velocity
from .ais_schedule import AisCadence
from .config import ScenarioConfig, SensorConfig, VesselConfig
from .domain import Observation, TruthPoint


def random_stream(seed: int, *parts) -> np.random.RandomState:
    """Separate deterministic streams for motion, noise, losses and classification."""
    material = "|".join(map(str, (seed, *parts))).encode("utf-8")
    number = int.from_bytes(hashlib.blake2s(material, digest_size=4).digest(), "big")
    return np.random.RandomState(number)


def _finite_truth_state(values):
    """Fail clearly on numeric overflow without imposing a physical speed cap."""
    if not np.all(np.isfinite(values)):
        raise ValueError("Simulated motion exceeded finite numeric representation; reduce the numeric magnitudes.")


class ReferenceWorld:
    """Truth integration uses a fixed grid independent of sensor/fusion cadence."""

    def __init__(self, config: ScenarioConfig, cancel_event: threading.Event | None = None):
        self.config = config
        self._paths = []
        for vessel in config.vessels:
            model = CombinedLinearGaussianTransitionModel([
                ConstantVelocity(vessel.process_noise), ConstantVelocity(vessel.process_noise)
            ])
            rng = random_stream(config.seed, "truth", vessel.truth_id)
            count = int(math.floor(config.duration / config.truth_step))
            grid = {round(index * config.truth_step, 6) for index in range(count + 1)}
            grid.add(config.duration)
            changes = {round(item["time"], 6): item for item in vessel.manoeuvres if item["time"] <= config.duration}
            grid.update(changes)
            times = sorted(grid)
            vector = np.asarray(vessel.initial_state, dtype=float).reshape(4, 1)
            if 0.0 in changes:
                vector[1, 0] = changes[0.0]["east_velocity"]
                vector[3, 0] = changes[0.0]["north_velocity"]
            states = [GroundTruthState(vector, timestamp=config.timestamp(0))]
            for time in times[1:]:
                if cancel_event is not None and cancel_event.is_set():
                    break
                previous = states[-1]
                values = model.function(
                    previous, noise=vessel.process_noise > 0,
                    time_interval=config.timestamp(time) - previous.timestamp,
                    random_state=rng,
                )
                if time in changes:
                    values[1, 0] = changes[time]["east_velocity"]
                    values[3, 0] = changes[time]["north_velocity"]
                _finite_truth_state(values)
                states.append(GroundTruthState(values, timestamp=config.timestamp(time)))
            times = times[:len(states)]
            self._paths.append((vessel, model, times, states))

    def at(self, time: float) -> tuple[TruthPoint, ...]:
        output = []
        for vessel, model, times, states in self._paths:
            index = max(0, bisect_right(times, time + 1e-9) - 1)
            previous = states[index]
            values = model.function(
                previous, noise=False,
                time_interval=self.config.timestamp(time) - previous.timestamp,
            )
            _finite_truth_state(values)
            output.append(TruthPoint(
                truth_id=vessel.truth_id, time=time,
                state=tuple(float(value) for value in values.ravel()),
                classification=vessel.classification, identity=vessel.identity,
            ))
        return tuple(output)


@dataclass(frozen=True)
class GeneratedReport:
    observation: Observation
    generation_loss: bool
    channel_loss: bool


class SourceSimulator:
    """Only this component consumes reference positions and source truth labels."""

    def __init__(self, config: ScenarioConfig, world: ReferenceWorld):
        self.config = config
        self.world = world
        self._vessels = {vessel.truth_id: vessel for vessel in config.vessels}
        self._ais_cadence = AisCadence()
        self._ais_last = {}
        self._shared_ais = sum(sensor.enabled and sensor.kind == "ais" for sensor in config.sensors) > 1
        self.models = {}
        for sensor in config.sensors:
            if sensor.kind == "ais":
                model = LinearGaussian(4, (0, 2), np.diag([sensor.position_std_m**2] * 2))
            else:
                parameters = dict(ndim_state=4, mapping=(0, 2),
                                  translation_offset=np.array([[sensor.east], [sensor.north]]))
                if sensor.kind == "radar":
                    model = CartesianToBearingRange(
                        **parameters, noise_covar=np.diag([math.radians(sensor.bearing_std_deg)**2,
                                                         sensor.range_std_m**2]))
                else:
                    model = Cartesian2DToBearing(
                        **parameters, noise_covar=np.array([[math.radians(sensor.bearing_std_deg)**2]]))
            self.models[sensor.source_id] = model

    def vessels(self):
        if isinstance(self.world, ControlledWorld):
            return {key: motion.vessel for key, motion in self.world._motions.items()}
        return self._vessels

    def nominal_ais_possible(self):
        return (any(vessel.ais_class in AIS_CLASSES for vessel in self.vessels().values())
                or any(event["action"] == "create" for event in self.config.control_events))

    def fixed_ais_vessels(self, current):
        self.world.at(current)
        return {key for key, vessel in self.vessels().items() if vessel.ais_class == "fixed"}

    def nominal_ais_due(self, current):
        """Use the same transmitter scheduler in batch and interactive runs."""
        due = set()
        next_due = current + min(1.0, self.config.truth_step)
        points = self.world.at(current)
        vessels = self.vessels()
        for truth in points:
            key = truth.truth_id
            vessel = vessels[key]
            if vessel.ais_class not in AIS_CLASSES:
                continue
            interval = self._ais_cadence.interval(vessel, current, truth.state)
            last = self._ais_last.get(key)
            if last is None or current >= last + interval - 1e-6:
                due.add(key)
                self._ais_last[key] = current
                next_due = min(next_due, current + interval)
            elif last + interval > current + 1e-6:
                next_due = min(next_due, last + interval)
        return due, next_due

    def _ais_profile(self, truth, sensor):
        vessel = (self.world._motions[truth.truth_id].vessel if isinstance(self.world, ControlledWorld)
                  else self._vessels.get(truth.truth_id))
        if vessel is None:
            return {}
        if vessel.ais_class == "fixed":
            return {"ais_mode": "fixed", "ais_fixed_period": sensor.period}
        if vessel.ais_class not in AIS_CLASSES:
            return {}
        velocity, uncertainty = reported_ground_velocity(truth.state[1], truth.state[3])
        return dict(
            ais_mode="nominal", ais_class=vessel.ais_class,
            navigation_status=vessel.navigation_status if vessel.ais_class == "A" else None,
            velocity_enu=velocity, velocity_std_enu=uncertainty,
        )

    def generate(self, sensor: SensorConfig, time: float, *, vessel_ids=None, ais_shared_std_m=None,
                 available_override=None, send_ais_profile=False) -> list[GeneratedReport]:
        reports = []
        available = sensor.enabled if available_override is None else available_override
        if available_override is None:
            for event in sorted(self.config.control_events, key=lambda item: item["time"]):
                if event["action"] == "source_availability" and event["source_id"] == sensor.source_id and event["time"] <= time + 1e-9:
                    available = event["available"]
        if not available:
            return reports
        blackout = any(start <= time <= end for start, end in sensor.blackout_windows)
        for truth in self.world.at(time):
            if vessel_ids is not None and truth.truth_id not in vessel_ids:
                continue
            if hasattr(self.world, "is_observable") and not self.world.is_observable(truth.truth_id, time):
                continue
            if hasattr(self.world, "is_source_observable"):
                if not self.world.is_source_observable(truth.truth_id, sensor.kind, sensor.source_id, time):
                    continue
            else:
                vessel = next((item for item in self.config.vessels if item.truth_id == truth.truth_id), None)
                if vessel is not None and (not getattr(vessel, sensor.kind + "_enabled") or (sensor.kind == "ais" and vessel.ais_class == "none")):
                    continue
            east, _, north, _ = truth.state
            distance = math.hypot(east - sensor.east, north - sensor.north)
            if sensor.kind != "ais" and distance <= 1e-9:
                # Bearing is undefined at the angular sensor's own position.
                continue
            azimuth = (90 - math.degrees(math.atan2(north - sensor.north, east - sensor.east))) % 360
            relative = (azimuth - sensor.heading_deg + 180) % 360 - 180
            if distance > sensor.max_range_m or (distance > 1e-9 and abs(relative) > sensor.fov_deg / 2):
                continue
            # Private truth IDs select independent random streams; they never enter Observation.
            key = (sensor.source_id, format(time, ".6f"), truth.truth_id)
            noise_key = key
            if sensor.kind == "ais" and (self._shared_ais or ais_shared_std_m is not None):
                # A received AIS broadcast contains the transmitter's GNSS
                # product. Two receivers do not create independent positions.
                standard_deviation = sensor.position_std_m if ais_shared_std_m is None else ais_shared_std_m
                noise_key = ("ais-broadcast", float(standard_deviation), format(time, ".6f"), truth.truth_id)
            state = GroundTruthState(truth.state, timestamp=self.config.timestamp(time))
            model = self.models[sensor.source_id]
            if sensor.kind == "ais" and ais_shared_std_m is not None:
                model = LinearGaussian(4, (0, 2), np.diag([ais_shared_std_m**2] * 2))
            measurement = model.function(
                state, noise=True, random_state=random_stream(self.config.seed, "measurement", *noise_key))
            identity = truth.identity if sensor.kind == "ais" else None
            classification = None
            confidence = None
            if sensor.kind == "eoir":
                classification = truth.classification
                if random_stream(self.config.seed, "classification", *key).uniform() > sensor.classification_accuracy:
                    classification = "Large ship" if classification == "Small boat" else "Small boat"
                confidence = sensor.classification_confidence
            observation = Observation(
                source_id=sensor.source_id, kind=sensor.kind, report_id="", object_id="",
                observed_at=time, values=tuple(float(value) for value in measurement.ravel()),
                identity=identity, classification=classification,
                classification_confidence=confidence,
                **(self._ais_profile(truth, sensor) if sensor.kind == "ais" and send_ais_profile else {}),
            )
            generation_loss = blackout or (
                random_stream(self.config.seed, "generation-loss", *key).uniform() < sensor.loss_probability)
            channel_loss = (
                random_stream(self.config.seed, "channel-loss", *key).uniform() < sensor.channel_loss_probability)
            reports.append(GeneratedReport(observation, generation_loss, channel_loss))
        # Detection ordering is based on sensor products, not a reference identity.
        return sorted(reports, key=lambda item: item.observation.values)

    def requested_delay(self, sensor: SensorConfig, time: float) -> float:
        delay = sensor.delay
        for window in sensor.delay_windows:
            if window["start"] <= time <= window["end"]:
                delay = window["delay"]
        jitter = random_stream(self.config.seed, "delivery-delay", sensor.source_id, format(time, ".6f"))
        return max(0.0, delay + jitter.uniform(-sensor.delay_jitter, sensor.delay_jitter))


@dataclass
class _Motion:
    vessel: VesselConfig
    state: np.ndarray
    waypoint_index: int = 0
    manual: bool = False
    desired_speed: float = 0.0
    desired_heading: float = 0.0
    target: tuple[float, float] | None = None
    stop_on_arrival: bool = True
    visible: bool = True
    source_availability: dict = None


class ControlledWorld:
    """Lazy fixed-grid reality for routes and recorded interactive controls.

    Display queries do not integrate extra steps. Only the fixed truth grid,
    controls and explicit manoeuvres commit states, so GUI refresh frequency
    cannot change sensor inputs or replay results.
    """

    def __init__(self, config: ScenarioConfig, cancel_event=None, *, history_limit=None):
        self.config = config
        self.time = 0.0
        self.history_limit = history_limit
        if history_limit is not None and (not isinstance(history_limit, int) or history_limit < 2):
            raise ValueError("World history limit must be at least two states.")
        self._motions = {vessel.truth_id: _Motion(deepcopy(vessel), np.asarray(vessel.initial_state, dtype=float))
                         for vessel in config.vessels}
        for motion in self._motions.values():
            # Zero-time manoeuvres precede the initial published state, just
            # as later manoeuvres precede observations at their own origin.
            for manoeuvre in motion.vessel.manoeuvres:
                if manoeuvre["time"] == 0:
                    motion.state[[1, 3]] = [manoeuvre["east_velocity"], manoeuvre["north_velocity"]]
            self._prepare_route(motion)
        self._history = []
        self._history_times = [0.0]
        self._query_key = None
        self._query_motions = None
        self._query_truth = None
        self._models = {}
        self._control_count = 0
        self._applied: set[int] = set()
        self._controls = []
        # A recorded experimental actuator limit is opt-in. It does not limit
        # ordinary initial states or waypoint programmes.
        self.max_speed = config.live_limits.get("max_speed", math.inf)
        self.acceleration = config.live_limits.get("max_acceleration", 2.0)
        self.turn_rate = math.radians(config.live_limits.get("max_turn_rate_deg", 15.0))
        self._refresh_controls()
        self._apply_at(0.0)
        self._history.append((0.0, self._clone_motions(self._motions)))

    @staticmethod
    def _clone_motions(motions):
        # VesselConfig is a private, immutable scenario description here. Only
        # runtime state and the small motion-control fields change over time.
        return {identifier: replace(motion, state=motion.state.copy(), source_availability=dict(motion.source_availability or {})) for identifier, motion in motions.items()}

    def _refresh_controls(self):
        if len(self.config.control_events) != self._control_count:
            self._controls = sorted(enumerate(self.config.control_events), key=lambda pair: (pair[1]["time"], pair[0]))
            self._control_count = len(self.config.control_events)
            self._query_key = None

    @staticmethod
    def _prepare_route(motion):
        if not motion.vessel.waypoints:
            return
        for index, point in enumerate(motion.vessel.waypoints):
            delta = np.array([point["east"] - motion.state[0], point["north"] - motion.state[2]])
            distance = float(np.linalg.norm(delta))
            if distance > 1e-9:
                motion.waypoint_index = index
                motion.state[[1, 3]] = delta / distance * point["speed"]
                return
        motion.state[1] = motion.state[3] = 0.0
        motion.waypoint_index = len(motion.vessel.waypoints)

    def _apply_at(self, time):
        for index, event in self._controls:
            if index in self._applied or event["time"] > time + 1e-9:
                continue
            self._applied.add(index)
            action, identifier = event["action"], event["vessel_id"]
            if action == "source_availability":
                continue
            if action == "create":
                if identifier in self._motions:
                    raise ValueError("A created vessel ID already exists.")
                vessel = VesselConfig(**event["vessel"])
                vessel.birth_time = event["time"]
                self._motions[identifier] = _Motion(vessel, np.asarray(vessel.initial_state, dtype=float))
                self._prepare_route(self._motions[identifier])
                continue
            if identifier not in self._motions:
                raise ValueError("An interactive control references an unknown vessel.")
            motion = self._motions[identifier]
            if action == "availability":
                if motion.source_availability is None:
                    motion.source_availability = {}
                motion.source_availability[event.get("source_id") or event["kind"]] = (event["time"], event["available"])
                continue
            if action == "visibility":
                motion.visible = event["visible"]
                continue
            speed = math.hypot(motion.state[1], motion.state[3])
            motion.manual = True
            if action == "target":
                motion.target = (event["east"], event["north"])
                motion.stop_on_arrival = event.get("stop_on_arrival", True)
                motion.desired_speed = min(event.get("speed", max(speed, 5.0)), self.max_speed)
            elif action == "course":
                motion.target = None
                motion.desired_heading = math.radians(90.0 - event["heading_deg"])
                motion.desired_speed = min(event.get("speed", speed), self.max_speed)
            elif action == "stop":
                motion.target = None
                motion.desired_heading = math.atan2(motion.state[3], motion.state[1])
                motion.desired_speed = 0.0

    def _advance_motion(self, motion, duration, origin, noise):
        if duration <= 0 or origin < motion.vessel.birth_time - 1e-9:
            return
        state = motion.state
        if motion.vessel.waypoints and not motion.manual:
            remaining = duration
            points = motion.vessel.waypoints
            skipped = 0
            # Degenerate loops stop instead of spinning over coincident points.
            for _ in range(100000):
                if remaining <= 1e-12:
                    break
                if motion.waypoint_index >= len(points):
                    if motion.vessel.route_end == "repeat":
                        motion.waypoint_index = 0
                    elif motion.vessel.route_end == "continue":
                        state[[0, 2]] += state[[1, 3]] * remaining
                        break
                    else:
                        state[1] = state[3] = 0.0
                        break
                point = points[motion.waypoint_index]
                delta = np.array([point["east"] - state[0], point["north"] - state[2]])
                distance = float(np.linalg.norm(delta))
                if distance < 1e-9:
                    motion.waypoint_index += 1
                    skipped += 1
                    if skipped >= len(points):
                        state[1] = state[3] = 0.0
                        return
                    continue
                skipped = 0
                velocity = delta / distance * point["speed"]
                travel_time = min(remaining, distance / point["speed"])
                state[[0, 2]] += velocity * travel_time
                state[[1, 3]] = velocity
                remaining -= travel_time
                if travel_time >= distance / point["speed"] - 1e-12:
                    state[0], state[2] = point["east"], point["north"]
                    motion.waypoint_index += 1
            else:
                raise ValueError("Route has too many segment crossings within one truth step.")
            if motion.vessel.route_end == "stop" and motion.waypoint_index >= len(points):
                state[1] = state[3] = 0.0
            elif (motion.vessel.route_end == "repeat") and motion.waypoint_index >= len(points):
                motion.waypoint_index = 0
            if motion.waypoint_index < len(points):
                point = points[motion.waypoint_index]
                delta = np.array([point["east"] - state[0], point["north"] - state[2]])
                distance = float(np.linalg.norm(delta))
                if distance > 1e-9:
                    state[[1, 3]] = delta / distance * point["speed"]
            return
        if motion.manual:
            speed = math.hypot(state[1], state[3])
            heading = math.atan2(state[3], state[1]) if speed > 1e-9 else motion.desired_heading
            desired_heading, desired_speed = motion.desired_heading, motion.desired_speed
            target = motion.target
            if motion.target is not None:
                delta_east, delta_north = motion.target[0] - state[0], motion.target[1] - state[2]
                distance = math.hypot(delta_east, delta_north)
                if distance <= 1.0 + 1e-9:
                    # Arrival is latched. Any remaining speed is removed under
                    # the normal acceleration limit, without snapping position.
                    motion.target = None
                    if motion.stop_on_arrival:
                        motion.desired_speed = desired_speed = 0.0
                    motion.desired_heading = desired_heading = heading
                else:
                    desired_heading = math.atan2(delta_north, delta_east)
                    if speed <= 1e-9:
                        heading = desired_heading
                    error = (desired_heading - heading + math.pi) % (2 * math.pi) - math.pi
                    # Reserve the next integration step as well as subsequent
                    # braking distance. The continuous sqrt(2*a*d) bound alone
                    # starts braking too late for a discrete position update.
                    step_acceleration = self.acceleration * duration
                    discriminant = (step_acceleration**2 - 4 * step_acceleration * speed
                                    + 8 * self.acceleration * (distance - 1.0))
                    arrival_speed = max(0.0, (math.sqrt(max(0.0, discriminant)) - step_acceleration) / 2)
                    # Do not keep full forward speed while the destination is
                    # beside/behind the vessel and the turn rate is bounded.
                    if motion.stop_on_arrival:
                        desired_speed = min(desired_speed, arrival_speed) * max(0.0, math.cos(error))
            difference = (desired_heading - heading + math.pi) % (2 * math.pi) - math.pi
            heading += max(-self.turn_rate * duration, min(self.turn_rate * duration, difference))
            new_speed = speed + max(-self.acceleration * duration, min(self.acceleration * duration, desired_speed - speed))
            new_speed = min(self.max_speed, max(0.0, new_speed))
            new_velocity = np.array([math.cos(heading), math.sin(heading)]) * new_speed
            previous_position = state[[0, 2]].copy()
            state[[0, 2]] += (state[[1, 3]] + new_velocity) * (duration / 2)
            state[[1, 3]] = new_velocity
            if target is not None and motion.target is not None:
                displacement = state[[0, 2]] - previous_position
                length_squared = float(displacement @ displacement)
                fraction = (float((np.asarray(target) - previous_position) @ displacement) / length_squared
                            if length_squared > 1e-18 else 0.0)
                closest = previous_position + max(0.0, min(1.0, fraction)) * displacement
                if float(np.linalg.norm(np.asarray(target) - closest)) <= 1.0 + 1e-9:
                    # A step may cross the arrival region without its endpoint
                    # remaining inside it. Keep decelerating on the attained
                    # course instead of commanding another turn around it.
                    motion.target = None
                    if motion.stop_on_arrival:
                        motion.desired_speed = 0.0
                    motion.desired_heading = heading
        else:
            identifier = motion.vessel.truth_id
            if identifier not in self._models:
                self._models[identifier] = CombinedLinearGaussianTransitionModel([
                    ConstantVelocity(motion.vessel.process_noise), ConstantVelocity(motion.vessel.process_noise)
                ])
            model = self._models[identifier]
            previous = GroundTruthState(state, timestamp=self.config.timestamp(origin))
            state[:] = np.asarray(model.function(
                previous, noise=noise and motion.vessel.process_noise > 0,
                time_interval=self.config.timestamp(origin + duration) - previous.timestamp,
                random_state=random_stream(self.config.seed, "controlled-truth", motion.vessel.truth_id, origin),
            )).ravel()

    def _ensure(self, time):
        self._refresh_controls()
        while self.time < time - 1e-9:
            grid = round((math.floor((self.time + 1e-8) / self.config.truth_step) + 1) * self.config.truth_step, 6)
            boundaries = [grid]
            boundaries.extend(event["time"] for index, event in self._controls
                              if index not in self._applied and event["time"] > self.time + 1e-9
                              and event["action"] not in {"availability", "source_availability"})
            for motion in self._motions.values():
                if motion.vessel.birth_time > self.time + 1e-9:
                    boundaries.append(motion.vessel.birth_time)
                boundaries.extend(item["time"] for item in motion.vessel.manoeuvres
                                  if item["time"] > self.time + 1e-9)
            next_time = min(boundaries)
            if next_time > time + 1e-9:
                break
            for motion in self._motions.values():
                self._advance_motion(motion, next_time - self.time, self.time, True)
                _finite_truth_state(motion.state)
                for manoeuvre in motion.vessel.manoeuvres:
                    if abs(manoeuvre["time"] - next_time) <= 1e-9:
                        motion.state[[1, 3]] = [manoeuvre["east_velocity"], manoeuvre["north_velocity"]]
            self.time = next_time
            self._apply_at(self.time)
            self._history.append((self.time, self._clone_motions(self._motions)))
            self._history_times.append(self.time)
            if self.history_limit is not None and len(self._history) > self.history_limit:
                excess = len(self._history) - self.history_limit
                del self._history[:excess]
                del self._history_times[:excess]
            self._query_key = None

    def _at_motions(self, time):
        self._ensure(time)
        if time < self._history_times[0] - 1e-9:
            raise ValueError("The requested truth time is outside the retained history.")
        key = (time, self._control_count)
        if self._query_key == key:
            return self._query_motions
        index = bisect_right(self._history_times, time + 1e-9) - 1
        origin, motions = self._history[max(0, index)]
        motions = self._clone_motions(motions)
        for motion in motions.values():
            self._advance_motion(motion, time - origin, origin, False)
            _finite_truth_state(motion.state)
        self._query_key, self._query_motions, self._query_truth = key, motions, None
        return motions

    def at(self, time: float) -> tuple[TruthPoint, ...]:
        motions = self._at_motions(time)
        if self._query_truth is None:
            self._query_truth = tuple(TruthPoint(identifier, time, tuple(float(value) for value in motion.state),
                                    motion.vessel.classification, motion.vessel.identity)
                         for identifier, motion in sorted(motions.items())
                         if motion.vessel.birth_time <= time + 1e-9)
        return self._query_truth

    def is_observable(self, identifier, time):
        return self._at_motions(time)[identifier].visible

    def is_source_observable(self, identifier, kind, source_id, time):
        motion = self._at_motions(time)[identifier]
        if kind == "ais" and motion.vessel.ais_class == "none":
            return False
        available = getattr(motion.vessel, kind + "_enabled")
        updates = [(origin, value) for key, (origin, value) in (motion.source_availability or {}).items()
                   if key in {kind, source_id}]
        updates.extend((event["time"], event["available"]) for event in self.config.control_events
                       if event["action"] == "availability" and event["vessel_id"] == identifier
                       and event["kind"] == kind and event.get("source_id", source_id) == source_id
                       and event["time"] <= time + 1e-9)
        if updates:
            available = max(enumerate(updates), key=lambda pair: (pair[1][0], pair[0]))[1][1]
        return available

    def compact_controls(self):
        """Discard applied commands only for an explicitly bounded live world.

        The simulator's progressive log retains the complete command history;
        retained motion snapshots already contain the effects of old commands.
        Finite v3 worlds never call this opt-in method.
        """
        if self.history_limit is None or len(self._applied) < self.history_limit:
            return
        keep = [(event, index in self._applied) for index, event in self._controls
                if index not in self._applied or event["time"] >= self._history_times[0]]
        self.config.control_events[:] = [event for event, _ in keep]
        self._controls = list(enumerate(self.config.control_events))
        self._control_count = len(keep)
        self._applied = {index for index, (_, applied) in enumerate(keep) if applied}
        self._query_key = None
