"""Receiver-side AIS cadence inference based on admitted public evidence.

The inputs are received metadata and the tracker state before applying an AIS
position. The caller owns report admission, deadlines and information ages.
"""

from collections import deque
from dataclasses import dataclass
import math
from numbers import Real
from typing import Sequence

from .ais_schedule import KNOT_MPS, nominal_interval


AIS_CLASSES = ("A", "B_SO", "B_CS")
AIS_NAVIGATION_STATUSES = {
    "under_way", "at_anchor", "moored", "not_under_command",
    "restricted_manoeuvrability", "constrained_draught", "aground", "fishing", "sailing",
}
_SPEED_BOUNDARIES = tuple(value * KNOT_MPS for value in (2, 3, 14, 23))
_CHI_SQUARE_95_DF2 = 5.991464547107979
_TIME_EPSILON = 1e-9
_RANGE_EPSILON = 1e-12


@dataclass(frozen=True)
class VelocityEvidence:
    """ENU velocity at the AIS report origin, with axis standard deviations.

    All values are in m/s. A missing error stays unknown. The local profile
    supplies the explicitly documented measurement-model standard deviations.
    """

    east: float
    north: float
    east_error: float | None = None
    north_error: float | None = None


@dataclass(frozen=True)
class RadarEvidence:
    """Radar-backed state/covariance already projected to the report origin.

    The origin is the latest real radar observation, not the timestamp of the
    prediction. State order is (east, velocity east, north, velocity north).
    """

    origin: float
    period: float
    distinct_origins: int
    state: Sequence[float]
    covariance: Sequence[Sequence[float]]


@dataclass(frozen=True)
class CadenceEstimate:
    """The slowest supported nominal interval and the evidence behind it."""

    interval: float | None
    intervals: tuple[float, ...]
    basis: str
    speed_band_mps: tuple[float, float] | None = None


def _finite(value):
    return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)


def _velocity_band(east, north, variance_east, variance_north, cross_covariance):
    components = (east, north, variance_east, variance_north, cross_covariance)
    if not all(_finite(value) for value in components):
        return None
    if variance_east < 0 or variance_north < 0:
        return None
    spread = math.hypot(variance_east - variance_north, 2 * cross_covariance)
    trace = variance_east + variance_north
    if not math.isfinite(spread + trace) or spread > trace + _RANGE_EPSILON:
        return None
    eigenvalue = (trace + spread) / 2
    speed = math.hypot(east, north)
    if not math.isfinite(speed):
        return None
    if not speed:
        directional_variance = eigenvalue
    else:
        unit_east, unit_north = east / speed, north / speed
        directional_variance = (
            unit_east ** 2 * variance_east
            + unit_north ** 2 * variance_north
            + 2 * unit_east * unit_north * cross_covariance
        )
    minus = math.sqrt(_CHI_SQUARE_95_DF2 * max(0.0, directional_variance))
    plus = math.sqrt(_CHI_SQUARE_95_DF2 * eigenvalue)
    band = max(0.0, speed - minus), speed + plus
    return band if math.isfinite(band[1]) else None


def _ais_band(evidence):
    if evidence is None:
        return None
    errors = evidence.east_error, evidence.north_error
    if not all(_finite(error) and error >= 0 for error in errors):
        return None
    return _velocity_band(
        evidence.east, evidence.north, errors[0] * errors[0], errors[1] * errors[1], 0.0,
    )


def _radar_band(evidence, observation_origin):
    if evidence is None or evidence.distinct_origins < 2:
        return None
    if not all(_finite(value) for value in (evidence.period, evidence.origin)):
        return None
    age = observation_origin - evidence.origin
    if evidence.period <= 0 or age < -_TIME_EPSILON or age > 2 * evidence.period + _TIME_EPSILON:
        return None
    return _radar_velocity_band(evidence)


def _radar_velocity_band(evidence):
    covariance = evidence.covariance
    east_north = covariance[1][3]
    north_east = covariance[3][1]
    if not math.isclose(east_north, north_east, abs_tol=_RANGE_EPSILON):
        return None
    return _velocity_band(
        evidence.state[1], evidence.state[3], covariance[1][1], covariance[3][3],
        (east_north + north_east) / 2,
    )


def _possible_intervals(band, ais_class, navigation_status, changing_course):
    classes = (ais_class,) if ais_class in AIS_CLASSES else AIS_CLASSES
    if navigation_status in AIS_NAVIGATION_STATUSES:
        statuses = (navigation_status,)
    else:
        statuses = ("under_way", "at_anchor")
    changes = (changing_course,) if isinstance(changing_course, bool) else (False, True)
    low, high = band
    boundaries = [low, *(value for value in _SPEED_BOUNDARIES if low < value < high), high]
    # Evaluate each boundary and one point inside each bin.  The shared nominal
    # schedule assigns exact thresholds to the slower bin when applicable.
    samples = (*boundaries, *((a / 2 + b / 2) for a, b in zip(boundaries, boundaries[1:])))
    return tuple(sorted({
        nominal_interval(kind, speed, status, turning and speed > _SPEED_BOUNDARIES[0])
        for kind in classes
        for status in statuses
        for speed in samples
        for turning in changes
    }))


def estimate_ais_cadence(
    *,
    observation_origin: float,
    fixed_period: float | None = None,
    ais_velocity: VelocityEvidence | None = None,
    radar_velocity: RadarEvidence | None = None,
    ais_class: str | None = None,
    navigation_status: str | None = None,
    changing_course: bool | None = None,
) -> CadenceEstimate:
    """Infer a cadence from public evidence and reuse the transmitter's nominal table.

    A genuinely fixed flow takes priority. A measured AIS speed takes priority
    over a compatible radar estimate. Disjoint AIS and radar bands keep both
    hypotheses. A zero-inclusive band that rules out no regime leaves cadence
    undetermined. Neither arrival times nor identity refresh any evidence.
    """
    if not _finite(observation_origin):
        raise ValueError("The AIS observation origin must be finite.")
    if _finite(fixed_period) and fixed_period > 0:
        return CadenceEstimate(fixed_period, (fixed_period,), "fixed_public")
    permitted = _possible_intervals(
        (0.0, 24 * KNOT_MPS), ais_class, navigation_status, changing_course,
    )
    ais = _ais_band(ais_velocity)
    radar = _radar_band(radar_velocity, observation_origin)
    if ais is None and radar is None:
        return CadenceEstimate(None, permitted, "undetermined")
    if ais is None:
        band = radar
        basis = "radar_estimate"
        possible = _possible_intervals(band, ais_class, navigation_status, changing_course)
    elif radar is None or max(ais[0], radar[0]) <= min(ais[1], radar[1]):
        band = ais
        basis = "ais_observed"
        possible = _possible_intervals(band, ais_class, navigation_status, changing_course)
    else:
        # Keep each supported regime under conflicting evidence. The hull is
        # for display only and never adds intermediate cadence hypotheses.
        band = (min(ais[0], radar[0]), max(ais[1], radar[1]))
        basis = "ais_radar_conflict"
        possible = tuple(sorted(set(_possible_intervals(ais, ais_class, navigation_status, changing_course))
                                .union(_possible_intervals(radar, ais_class, navigation_status, changing_course))))
    if (basis != "ais_radar_conflict" and band[0] == 0
            and possible == permitted and len(permitted) > 1):
        return CadenceEstimate(None, possible, "undetermined", band)
    return CadenceEstimate(possible[-1], possible, basis, band)


def confirmed_cadence_change(
    current_interval: float | None,
    previous_candidate_interval: float | None,
    candidate: CadenceEstimate,
    *,
    ais_class: str | None = None,
    evidence_duration: float = 0.0,
) -> float | None:
    """Accept two agreeing, informative radar votes for a prospective change.

    The caller checks distinct consecutive radar origins, their freshness, and
    the one-change limit for the current AIS origin. A band that still supports
    the current cadence cannot establish a change. A conservative upper bound
    may resolve an unknown fast cadence, but a change to 180 s requires a band
    that excludes every faster alternative. A and B SO may retain a faster
    regime for 180 s, so unknown class takes the same cautious branch.
    """
    new = cadence_vote(current_interval, candidate)
    if new is None or not _finite(previous_candidate_interval) or not math.isclose(
            new, previous_candidate_interval, rel_tol=0.0, abs_tol=_TIME_EPSILON):
        return None
    slowing = (new == 180.0 if current_interval is None else new > current_interval)
    if slowing and ais_class != "B_CS" and (
        not _finite(evidence_duration) or evidence_duration < 180.0
    ):
        return None
    return new


def cadence_vote(current_interval: float | None, candidate: CadenceEstimate) -> float | None:
    """Return a single radar vote only when it excludes the current regime."""
    new = candidate.interval
    if candidate.basis != "radar_estimate" or not _finite(new) or new <= 0:
        return None
    if current_interval is not None and (
        not _finite(current_interval) or current_interval <= 0
        or any(math.isclose(period, current_interval, rel_tol=0.0, abs_tol=_TIME_EPSILON)
               for period in candidate.intervals)
    ):
        return None
    if new == 180.0 and candidate.intervals != (180.0,):
        return None
    return new


class CourseHistory:
    """Qualify the shared nominal turning rule from observed courses only.

    The simulator can sample the full trajectory. Reception uses a bounded
    history of distinct evidence origins and leaves manoeuvring undetermined
    when speed, uncertainty or sampling do not support either conclusion.
    """

    def __init__(self):
        self._samples = deque()
        self._steady_since = None
        self._turning = False
        self._last_origin = None

    def update(self, origin: float, evidence: VelocityEvidence, *, maximum_gap: float) -> bool | None:
        band = _ais_band(evidence)
        if band is None:
            return self._add(origin, None, maximum_gap)
        speed = math.hypot(evidence.east, evidence.north)
        radius = band[1] - speed
        sample = self._course(evidence.east, evidence.north, band[0], radius)
        return self._add(origin, sample, maximum_gap)

    def update_radar(self, evidence: RadarEvidence) -> bool | None:
        band = _radar_band(evidence, evidence.origin)
        if band is None:
            return self._add(evidence.origin, None, 2 * evidence.period)
        east, north = evidence.state[1], evidence.state[3]
        sample = self._course(east, north, band[0], band[1] - math.hypot(east, north))
        return self._add(evidence.origin, sample, 2 * evidence.period)

    @staticmethod
    def _course(east, north, lower_speed, radius):
        if lower_speed <= 2 * KNOT_MPS:
            return None
        speed = math.hypot(east, north)
        if radius >= speed:
            return None
        return math.atan2(east, north), math.asin(radius / speed)

    def _add(self, origin, sample, maximum_gap):
        if not _finite(origin) or not _finite(maximum_gap) or maximum_gap <= 0:
            return None
        previous = self._last_origin
        if previous is not None and origin <= previous + _TIME_EPSILON:
            return None
        self._last_origin = origin
        if sample is None or (previous is not None and origin - previous > min(maximum_gap, 10.0) + _TIME_EPSILON):
            self._samples.clear()
            self._steady_since = None
            self._turning = False
        if sample is None:
            return None
        course, error = sample
        while self._samples and self._samples[0][0] < origin - 30.0:
            self._samples.popleft()
        if not self._samples:
            self._samples.append((origin, course, error))
            return None
        # The mean includes the current course, as in the transmitter. A
        # bound on the error of the vector sum accounts for each sample.
        self._samples.append((origin, course, error))
        east = sum(math.sin(heading) for _, heading, _ in self._samples)
        north = sum(math.cos(heading) for _, heading, _ in self._samples)
        radius = sum(2 * math.sin(bound / 2) for _, _, bound in self._samples)
        magnitude = math.hypot(east, north)
        if radius >= magnitude:
            self._steady_since = None
            return None
        mean = math.atan2(east, north)
        deviation = abs((course - mean + math.pi) % (2 * math.pi) - math.pi)
        uncertainty = error + math.asin(radius / magnitude)
        if deviation - uncertainty > math.radians(5):
            self._turning, self._steady_since = True, None
            return True
        if deviation + uncertainty > math.radians(5):
            self._steady_since = None
            return None
        if self._steady_since is None:
            self._steady_since = self._samples[0][0] if not self._turning and len(self._samples) == 2 else origin
        if origin - self._steady_since > 20.0:
            self._turning = False
            return False
        return True if self._turning else None


def reported_ground_velocity(east: float, north: float):
    """Simulated AIS SOG/COG at 0.1 kt and 0.1 degree resolution.

    Saturated/unavailable speed produces no optional velocity field. The
    reported components are the reconstructed ENU product, not exact truth.
    """
    speed_knots = math.hypot(east, north) / KNOT_MPS
    # 1022 is the on-air saturation code, not an exact measurement.
    if not math.isfinite(speed_knots) or speed_knots >= 102.15:
        return None, None
    speed = round(speed_knots, 1) * KNOT_MPS
    course = math.radians(round(math.degrees(math.atan2(east, north)) % 360, 1))
    # Documented per-axis uncertainty for the synthetic product, accounting
    # for the pilot's speed and course quantisation across its speed range.
    axis_error = 0.05
    return (speed * math.sin(course), speed * math.cos(course)), (axis_error, axis_error)
