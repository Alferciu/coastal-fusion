"""Measurement-only, multisource tracking backed by Stone Soup.

The internal filtering clock follows observation origins. Display predictions
are computed separately, so publishing a snapshot never advances that clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
import math

import numpy as np
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import SimpleMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import (
    Cartesian2DToBearing,
    CartesianToBearingRange,
)
from stonesoup.models.transition.linear import (
    CombinedLinearGaussianTransitionModel,
    ConstantVelocity,
)
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.tracker.simple import MultiTargetTracker
from stonesoup.types.detection import Detection
from stonesoup.types.state import GaussianState
from stonesoup.types.track import Track
from stonesoup.types.update import Update
from stonesoup.updater.kalman import ExtendedKalmanUpdater

from .config import TrackingConfig
from .domain import Observation, SensorContext, TrackSnapshot
from .track_identity import TrackNumberAllocator
from .tracking_components import ExternallyScheduledDeleter, NumberedInitiator, StableGNN
from .ais_cadence import (CourseHistory, RadarEvidence, VelocityEvidence, cadence_vote,
                          confirmed_cadence_change, estimate_ais_cadence)
from .maintenance import (AIS_MAX_NOMINAL_INTERVAL_SECONDS, EPSILON, KinematicSupport, ais_support,
                          combined_deadlines, maintenance_phase, radar_support, revise_ais_support)


@dataclass
class _AisCadenceState:
    identity: str | None
    equipment_class: str | None = None
    navigation_status: str | None = None
    vote: tuple[float, float, float] | None = None
    course: CourseHistory = field(default_factory=CourseHistory)


@dataclass
class _TrackData:
    track: Track
    hit_times: set[float]
    last_kinematic_at: float
    confirmed: bool = False
    source_ids: set[str] = field(default_factory=set)
    report_ids: list[str] = field(default_factory=list)
    identity: str | None = None
    identity_source: str | None = None
    identity_at: float | None = None
    classification: str | None = None
    classification_source: str | None = None
    classification_at: float | None = None
    classification_confidence: float | None = None
    snapshot_report_ids: tuple[str, ...] = ()
    snapshot_report_count: int = -1
    distinct_hit_count: int = 1
    kinematic_origins: dict[str, float] = field(default_factory=dict)
    supports: dict[str, KinematicSupport] = field(default_factory=dict)
    ais_cadence: dict[str, _AisCadenceState] = field(default_factory=dict)
    radar_source: str | None = None
    radar_origins: tuple[float, ...] = ()
    radar_course: CourseHistory = field(default_factory=CourseHistory)
    radar_turning: bool | None = None


class FusionTracker:
    """Adapt source/origin groups and metadata to a native MultiTargetTracker.

    The native tracker owns the active Track objects and performs kinematic
    association, filtering and initiation. The ledger only references those
    same objects to retain confirmation, attributes and information origins.
    """

    def __init__(
        self,
        settings: TrackingConfig,
        contexts: dict[str, SensorContext],
        epoch: datetime,
        *,
        retention_limit: int | None = None,
        number_allocator: TrackNumberAllocator | None = None,
    ):
        self.settings = settings
        self.contexts = dict(contexts)
        self.epoch = epoch
        if retention_limit is not None and retention_limit < 2:
            raise ValueError("Tracking retention must keep at least two states.")
        self.retention_limit = retention_limit
        self.transition_model = CombinedLinearGaussianTransitionModel(
            model_list=[
                ConstantVelocity(noise_diff_coeff=settings.process_noise),
                ConstantVelocity(noise_diff_coeff=settings.process_noise),
            ]
        )
        self.predictor = ExtendedKalmanPredictor(transition_model=self.transition_model)
        self.updater = ExtendedKalmanUpdater(
            measurement_model=None,
            force_symmetric_covariance=True,
            use_joseph_cov=True,
        )
        self.measure = Mahalanobis()
        self.hypothesiser = DistanceHypothesiser(
            predictor=self.predictor,
            updater=self.updater,
            measure=self.measure,
            missed_distance=settings.gate,
            include_all=False,
        )
        self.associator = StableGNN(hypothesiser=self.hypothesiser)
        self.initiator = SimpleMeasurementInitiator(
            prior_state=GaussianState(
                state_vector=[0.0, 0.0, 0.0, 0.0],
                covar=np.diag([1.0, settings.initial_velocity_std**2,
                               1.0, settings.initial_velocity_std**2]),
                timestamp=epoch,
            ),
            measurement_model=None,
            diag_load=1e-9,
        )
        self._tracks: dict[str, _TrackData] = {}
        self.number_allocator = number_allocator or TrackNumberAllocator()
        self._numbered_initiator = NumberedInitiator(
            delegate=self.initiator, allocator=self.number_allocator
        )
        self.native = MultiTargetTracker(
            detector=None,
            data_associator=self.associator,
            updater=self.updater,
            initiator=self._numbered_initiator,
            deleter=ExternallyScheduledDeleter(),
        )

    def _timestamp(self, seconds: float) -> datetime:
        return self.epoch + timedelta(seconds=float(seconds))

    def _seconds(self, timestamp: datetime) -> float:
        return (timestamp - self.epoch).total_seconds()

    def _measurement_model(self, context: SensorContext):
        offset = np.array([[context.east], [context.north]], dtype=float)
        if context.kind == "radar":
            return CartesianToBearingRange(
                ndim_state=4,
                mapping=(0, 2),
                noise_covar=np.diag([
                    math.radians(context.bearing_std_deg)**2,
                    context.range_std_m**2,
                ]),
                translation_offset=offset,
            )
        if context.kind == "ais":
            return LinearGaussian(
                ndim_state=4,
                mapping=(0, 2),
                noise_covar=np.eye(2) * context.position_std_m**2,
            )
        if context.kind == "eoir":
            return Cartesian2DToBearing(
                ndim_state=4,
                mapping=(0, 2),
                noise_covar=np.array([[math.radians(context.bearing_std_deg)**2]]),
                translation_offset=offset,
            )
        raise ValueError(f"Unsupported sensor kind: {context.kind}")

    def _native_step(self, origin: float, detections: set[Detection]) -> set[Track]:
        """Use the public push API; publication never enters this method."""
        timestamp = self._timestamp(origin)
        for track in self.native.tracks:
            if timestamp < track.timestamp:
                raise ValueError("Observation origin precedes the internal tracking clock.")
        _, tracks = self.native.update_tracker(timestamp, detections)
        return tracks

    @staticmethod
    def _attributes(data: _TrackData, observation: Observation) -> None:
        data.source_ids.add(observation.source_id)
        data.report_ids.append(observation.report_id)
        if observation.kind in {"radar", "ais"}:
            data.kinematic_origins[observation.source_id] = max(
                observation.observed_at,
                data.kinematic_origins.get(observation.source_id, observation.observed_at),
            )
        if observation.kind == "ais" and observation.identity is not None:
            data.identity = observation.identity
            data.identity_source = observation.source_id
            data.identity_at = observation.observed_at

    def latest_drop_at(self) -> float | None:
        return max((support.drop_at for data in self._tracks.values()
                    for support in data.supports.values()), default=None)

    def pending_drop_upper_bound(self, observation: Observation) -> float:
        """Bound support a currently pending position may create on incorporation."""
        origin = observation.observed_at
        if observation.kind == "radar":
            return self._radar_support(origin, self.contexts[observation.source_id].period).drop_at
        period = (self._fixed_ais_period(observation) if observation.ais_mode == "fixed"
                  else AIS_MAX_NOMINAL_INTERVAL_SECONDS)
        return self._ais_support(origin, period).drop_at

    def _radar_support(self, origin: float, period: float | None) -> KinematicSupport:
        return radar_support(origin, period, fallback_timeout=self.settings.timeout,
                             sweeps=(self.settings.radar_prediction_sweeps, self.settings.radar_lost_sweeps,
                                     self.settings.radar_drop_sweeps))

    def _ais_support(self, origin: float, period: float | None) -> KinematicSupport:
        return ais_support(origin, period, lost_max_seconds=self.settings.ais_lost_max_seconds)

    def _fixed_ais_period(self, observation: Observation) -> float | None:
        declared = observation.ais_fixed_period
        return self.contexts[observation.source_id].period if declared is None else declared

    @staticmethod
    def _received_before_drop(data: _TrackData, received_at: float) -> bool:
        return any(received_at <= support.drop_at + EPSILON for support in data.supports.values())

    def _radar_evidence(self, data: _TrackData, state) -> RadarEvidence | None:
        if data.radar_source is None or state is None:
            return None
        period = self.contexts[data.radar_source].period
        if period is None:
            return None
        origins = data.radar_origins
        recent_count = sum(origin >= origins[-1] - 2*period - EPSILON for origin in origins)
        return RadarEvidence(origins[-1], period, recent_count,
                             state.state_vector[:, 0], state.covar)

    def _update_support(self, data: _TrackData, observation: Observation, incorporated_at: float) -> None:
        source = observation.source_id
        origin = observation.observed_at
        previous = data.supports.get(source)
        if previous is not None and origin <= previous.observed_at + EPSILON:
            return
        if observation.kind == "radar":
            data.supports[source] = self._radar_support(origin, self.contexts[source].period)
            data.radar_source = source
            if not data.radar_origins or origin > data.radar_origins[-1] + EPSILON:
                data.radar_origins = (*data.radar_origins[-1:], origin)
                self._revise_ais_supports(data, origin, incorporated_at)
            return
        if observation.ais_mode == "fixed":
            data.supports[source] = self._ais_support(origin, self._fixed_ais_period(observation))
            data.ais_cadence.pop(source, None)
            return

        context = data.ais_cadence.get(source)
        if context is None or context.identity != observation.identity:
            context = _AisCadenceState(observation.identity)
            data.ais_cadence[source] = context
        if observation.ais_class is not None:
            context.equipment_class = observation.ais_class
        context.navigation_status = observation.navigation_status
        context.vote = None
        velocity = observation.velocity_enu
        uncertainty = observation.velocity_std_enu or (None, None)
        ais_velocity = None if velocity is None else VelocityEvidence(*velocity, *uncertainty)
        prediction = data.track.state.hypothesis.prediction
        radar = self._radar_evidence(data, prediction)
        gap = 10.0 if previous is None or previous.period is None else 2 * previous.period
        turning = context.course.update(origin, ais_velocity, maximum_gap=gap) if ais_velocity is not None else None
        if turning is None and radar is not None and origin - radar.origin <= 2 * radar.period + EPSILON:
            turning = data.radar_turning
        cadence = estimate_ais_cadence(observation_origin=origin, ais_velocity=ais_velocity,
                                       radar_velocity=radar,
                                       ais_class=context.equipment_class,
                                       navigation_status=context.navigation_status,
                                       changing_course=turning)
        data.supports[source] = self._ais_support(origin, cadence.interval)

    def _revise_ais_supports(self, data: _TrackData, radar_origin: float, incorporated_at: float) -> None:
        radar = self._radar_evidence(data, data.track.state)
        if radar is None:
            return
        data.radar_turning = data.radar_course.update_radar(radar)
        for source, context in data.ais_cadence.items():
            support = data.supports[source]
            if support.revised_at is not None or incorporated_at > support.drop_at + EPSILON:
                continue
            candidate = estimate_ais_cadence(observation_origin=radar_origin, radar_velocity=radar,
                                              ais_class=context.equipment_class,
                                              navigation_status=context.navigation_status,
                                              changing_course=data.radar_turning)
            vote = cadence_vote(support.period, candidate)
            if vote is None:
                context.vote = None
                continue
            previous = context.vote
            if previous is not None and radar_origin <= previous[2] + EPSILON:
                continue
            continuous = (previous is not None and previous[0] == vote
                          and radar_origin - previous[2] <= 2*radar.period + EPSILON)
            first = previous[1] if continuous else radar_origin
            context.vote = (vote, first, radar_origin)
            period = confirmed_cadence_change(support.period, previous[0] if continuous else None,
                                              candidate, ais_class=context.equipment_class,
                                              evidence_duration=radar_origin - first)
            if period is not None:
                data.supports[source] = revise_ais_support(support, period, incorporated_at,
                                                           lost_max_seconds=self.settings.ais_lost_max_seconds)

    def _retain(self):
        if self.retention_limit is None:
            return
        for data in self._tracks.values():
            states = data.track.states
            if len(states) > self.retention_limit:
                update_index = next((index for index in range(len(states)-1, -1, -1)
                                     if isinstance(states[index], Update) and states[index].hypothesis), None)
                indices = list(range(len(states)-(self.retention_limit-1), len(states)))
                if update_index is not None and update_index not in indices:
                    indices.insert(0, update_index)
                # Track maintains parallel metadata for every state. Retain
                # the matching entries rather than leaving an unlimited log.
                metadata = data.track.metadatas
                kept_states = [states[index] for index in indices]
                kept_metadata = [metadata[index] for index in indices]
                states[:] = kept_states
                metadata[:] = kept_metadata
            if len(data.hit_times) > self.retention_limit:
                data.hit_times = set(sorted(data.hit_times)[-self.retention_limit:])
            if len(data.report_ids) > self.retention_limit:
                del data.report_ids[:-self.retention_limit]
                data.snapshot_report_count = -1

    def process_group(
        self, observations: list[Observation], cycle_time: float
    ) -> dict[str, tuple[str, str | None, str]]:
        """Incorporate a homogeneous group; expiry belongs to the batch caller.

        ``cycle_time`` records the receiving cycle only. Filter updates and AoI
        use observation origins, even when reports arrive in a later cycle.
        """
        if not observations:
            return {}
        ordered = sorted(observations, key=lambda observation: observation.processing_order)
        first = ordered[0]
        if any((item.source_id, item.kind, item.observed_at)
               != (first.source_id, first.kind, first.observed_at) for item in ordered):
            raise ValueError("A tracking group must share source, kind and observation origin.")
        context = self.contexts[first.source_id]
        if context.kind != first.kind:
            raise ValueError("Observation kind does not match its source context.")
        if first.observed_at > cycle_time:
            raise ValueError("Observation origin is later than its receiving cycle.")
        if first.kind == "eoir":
            # This empty native step predicts existing tracks to the direction's
            # origin. Classification remains an attribute, not a position update.
            self._native_step(first.observed_at, set())
            return self._process_eoir(ordered, context)

        model = self._measurement_model(context)
        detections = [Detection(
            state_vector=item.values,
            timestamp=self._timestamp(item.observed_at),
            measurement_model=model,
            metadata={"report_id": item.report_id, "processing_order": item.processing_order},
        ) for item in ordered]
        by_report = {item.report_id: item for item in ordered}
        prior = set(self._tracks)
        eligible = {}
        for number, data in self._tracks.items():
            reports = {item.report_id for item in ordered if self._received_before_drop(data, item.received_at)}
            if len(reports) < len(ordered):
                eligible[number] = reports
        self.associator.eligible_reports = eligible or None
        try:
            tracks = self._native_step(first.observed_at, set(detections))
        finally:
            self.associator.eligible_reports = None
        decisions: dict[str, tuple[str, str | None, str]] = {}
        for track in sorted(tracks, key=lambda item: item.id):
            state = track.state
            if not isinstance(state, Update) or not state.hypothesis:
                continue
            report_id = state.hypothesis.measurement.metadata.get("report_id")
            if report_id not in by_report:
                continue
            observation = by_report[report_id]
            if track.id not in prior:
                data = _TrackData(
                    track=track,
                    hit_times={observation.observed_at},
                    last_kinematic_at=observation.observed_at,
                    confirmed=self.settings.confirmation_hits <= 1,
                )
                self._tracks[track.id] = data
                action = "new_candidate"
                reason = "Unassigned kinematic report initiated a track."
            else:
                data = self._tracks[track.id]
                was_confirmed = data.confirmed
                if observation.observed_at not in data.hit_times:
                    data.distinct_hit_count += 1
                data.hit_times.add(observation.observed_at)
                data.last_kinematic_at = observation.observed_at
                data.confirmed = (
                    data.distinct_hit_count if self.retention_limit is not None else len(data.hit_times)
                ) >= self.settings.confirmation_hits
                action = "confirmed_update" if was_confirmed else "candidate_update"
                reason = "Kinematic association by global Mahalanobis assignment."
            self._attributes(data, observation)
            self._update_support(data, observation, cycle_time)
            decisions[report_id] = (action, track.id, reason)

        for report_id in self._numbered_initiator.exhausted_report_ids:
            decisions[report_id] = (
                "initiation_exhausted", None,
                "Session track numbers TR001–TR999 are exhausted; existing tracks continue.",
            )
        if set(decisions) != set(by_report):
            raise RuntimeError("Native tracking did not expose every report decision.")
        self._retain()
        return decisions

    def _process_eoir(
        self, observations: list[Observation], context: SensorContext
    ) -> dict[str, tuple[str, str | None, str]]:
        model = self._measurement_model(context)
        decisions: dict[str, tuple[str, str | None, str]] = {}
        for observation in observations:
            detection = Detection(
                state_vector=observation.values,
                timestamp=self._timestamp(observation.observed_at),
                measurement_model=model,
            )
            compatible: list[_TrackData] = []
            for number in sorted(self._tracks):
                data = self._tracks[number]
                if not data.confirmed or not self._received_before_drop(data, observation.received_at):
                    continue
                east = float(data.track.state_vector[0, 0]) - context.east
                north = float(data.track.state_vector[2, 0]) - context.north
                distance = math.hypot(east, north)
                if distance <= 1e-9 or distance > context.max_range_m:
                    continue
                bearing = math.atan2(north, east)
                # Bearings use east-origin, counterclockwise radians; public
                # sensor headings use clockwise degrees from true north.
                relative = (90.0 - math.degrees(bearing) - context.heading_deg + 180.0) % 360.0 - 180.0
                if abs(relative) > context.fov_deg / 2:
                    continue
                prediction = self.updater.predict_measurement(
                    data.track.state, measurement_model=model
                )
                if self.measure(prediction, detection) < self.settings.eoir_gate:
                    compatible.append(data)
            if len(compatible) > 1:
                decisions[observation.report_id] = (
                    "ambiguous", None, "Several confirmed tracks are compatible with the bearing."
                )
            elif not compatible:
                decisions[observation.report_id] = (
                    "unassociated", None, "No confirmed track is compatible with the bearing."
                )
            else:
                data = compatible[0]
                data.source_ids.add(observation.source_id)
                data.report_ids.append(observation.report_id)
                if observation.classification is None:
                    decisions[observation.report_id] = (
                        "associated", data.track.id,
                        "Unique compatible confirmed track; no classification was reported.",
                    )
                    continue
                data.classification = observation.classification
                data.classification_source = observation.source_id
                data.classification_at = observation.observed_at
                data.classification_confidence = observation.classification_confidence
                decisions[observation.report_id] = (
                    "attribute_update", data.track.id,
                    "Unique compatible confirmed track; classification attribute incorporated.",
                )
        self._retain()
        return decisions

    def compatible_pending_tracks(self, observations) -> set[str]:
        """Identify bounded maintenance protection, without an early update.

        The normal measurement model and gate are evaluated against each
        received kinematic observation. This is deliberately conservative:
        every compatible existing track may wait for the group's finite
        closure, but no assignment, hit, attribute or information origin is
        changed here. Headers and EO/IR classifications cannot protect life.
        """
        protected = set()
        for observation in observations:
            if observation.kind not in {"radar", "ais"}:
                continue
            context = self.contexts.get(observation.source_id)
            if context is None or context.kind != observation.kind:
                continue
            model = self._measurement_model(context)
            detection = Detection(
                state_vector=observation.values,
                timestamp=self._timestamp(observation.observed_at),
                measurement_model=model,
            )
            for number, data in self._tracks.items():
                if (not self._received_before_drop(data, observation.received_at)
                        or observation.observed_at < self._seconds(data.track.timestamp)-EPSILON):
                    continue
                prediction = self.predictor.predict(
                    data.track, timestamp=detection.timestamp
                )
                measurement = self.updater.predict_measurement(
                    prediction, measurement_model=model
                )
                if self.measure(measurement, detection) < self.settings.gate:
                    protected.add(number)
        return protected

    def expire(self, cycle_time: float, *, protected_numbers=()) -> list[str]:
        """Delete after the batch using the origin of real kinematic updates."""
        return list(self.expire_with_timing(cycle_time, protected_numbers=protected_numbers))

    def expire_with_timing(self, cycle_time: float, *, protected_numbers=()) -> dict[str, KinematicSupport]:
        """Delete expired tracks and retain only their controlling support for presentation."""
        protected = frozenset(protected_numbers)
        numbers = sorted(number for number, data in self._tracks.items()
                         if number not in protected and not self._received_before_drop(data, cycle_time))
        expired = {}
        for number in numbers:
            data = self._tracks.pop(number)
            self.native.tracks.remove(data.track)
            controlling = max(data.supports.values(), key=lambda support: (
                support.drop_at, support.visual_period_s is not None, -(support.visual_period_s or 0.0),
            ))
            expired[number] = replace(controlling, visual_lifetime_s=float(self.settings.drop_display_seconds))
        return expired

    def snapshot(self, cycle_time: float) -> tuple[TrackSnapshot, ...]:
        """Project to publication time without appending or changing attributes."""
        snapshots = []
        timestamp = self._timestamp(cycle_time)
        for number in sorted(self._tracks):
            data = self._tracks[number]
            if data.snapshot_report_count != len(data.report_ids):
                # Full provenance remains in ReportRecord.track_number. A
                # published state only needs a bounded recent-reference list.
                data.snapshot_report_ids = tuple(data.report_ids[-256:])
                data.snapshot_report_count = len(data.report_ids)
            if timestamp < data.track.timestamp:
                raise ValueError("Snapshot time precedes the internal tracking clock.")
            state = self.predictor.predict(data.track, timestamp=timestamp)
            predicted = cycle_time > data.last_kinematic_at
            maintenance = combined_deadlines(data.supports.values())
            phase = maintenance_phase(maintenance, cycle_time, data.confirmed)
            status = {"updated": "confirmed", "prediction": "coasting"}.get(phase, phase)
            snapshots.append(TrackSnapshot(
                number=number,
                confirmed=data.confirmed,
                status=status,
                time=float(cycle_time),
                state=tuple(float(value) for value in state.state_vector[:, 0]),
                covariance=tuple(tuple(float(value) for value in row) for row in state.covar),
                internal_time=self._seconds(data.track.timestamp),
                last_kinematic_at=data.last_kinematic_at,
                distinct_hits=data.distinct_hit_count if self.retention_limit is not None else len(data.hit_times),
                source_ids=tuple(sorted(data.source_ids)),
                position_aoi=max(0.0, cycle_time - data.last_kinematic_at),
                identity=data.identity,
                identity_source=data.identity_source,
                identity_at=data.identity_at,
                identity_aoi=None if data.identity_at is None else max(0.0, cycle_time-data.identity_at),
                classification=data.classification,
                classification_source=data.classification_source,
                classification_at=data.classification_at,
                classification_aoi=None if data.classification_at is None else max(0.0, cycle_time-data.classification_at),
                classification_confidence=data.classification_confidence,
                predicted=predicted,
                report_ids=data.snapshot_report_ids,
                maintenance=maintenance,
                kinematic_source_origins=tuple(sorted(data.kinematic_origins.items())),
                kinematic_supports={
                    source: dict(name=self.contexts[source].name, kind=self.contexts[source].kind,
                                 observed_at=support.observed_at, period=support.period,
                                 expected_until=support.expected_until, lost_at=support.lost_at,
                                 drop_at=support.drop_at)
                    for source, support in sorted(data.supports.items())
                },
            ))
        return tuple(snapshots)
