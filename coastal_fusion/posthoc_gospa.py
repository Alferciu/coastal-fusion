"""GOSPA for two known sets of positions at one instant, independent of tracking.

Totals and Euclidean distances are in m. All costs are in m**p. The rectangular
injection minimises clipped distances raised to p, independently of alpha.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import math
from numbers import Real
import sys

import numpy as np
from scipy.optimize import linear_sum_assignment


Positions = Mapping[str, tuple[float, float]]
Matches = tuple[tuple[str, str], ...]


def _number(value, name):
    if not isinstance(value, Real) or isinstance(value, bool):
        raise ValueError(f"{name} must be a real number.")
    try:
        value = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} is not representable.") from error
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite.")
    return value


def _power(value, p):
    try:
        cost = value ** p
    except OverflowError as error:
        raise ValueError("GOSPA power overflow.") from error
    if not math.isfinite(cost) or (value > 0 and cost == 0):
        raise ValueError("GOSPA power is not representable.")
    return cost


@dataclass(frozen=True, slots=True)
class GospaParameters:
    c: float = 100.
    p: float = 2.
    alpha: float = 2.

    def __post_init__(self):
        for field in ("c", "p", "alpha"):
            object.__setattr__(self, field, _number(getattr(self, field), field))
        if self.c <= 0 or self.p < 1 or not 0 < self.alpha <= 2:
            raise ValueError("GOSPA requires c > 0, p >= 1 and 0 < alpha <= 2.")
        cutoff = self.cutoff_cost
        # A saturated pair must still equal one missed and one false cost at
        # alpha = 2, even near the lower limit of floating-point arithmetic.
        if not math.isfinite(cutoff / self.alpha):
            raise ValueError("GOSPA cardinality cost overflow.")
        if cutoff / self.alpha == 0 or (self.alpha == 2 and (cutoff / 2) * 2 != cutoff):
            raise ValueError("GOSPA cardinality cost underflow.")

    @property
    def cutoff_cost(self) -> float:
        return _power(self.c, self.p)


@dataclass(frozen=True, slots=True)
class GospaPair:
    """Unclipped distance, clipped cost and whether the distance reached c."""

    truth_id: str
    track_id: str
    distance: float
    cost: float
    saturated: bool


@dataclass(frozen=True, slots=True)
class GospaResult:
    """The injection includes saturated pairs. Cardinality costs only the size gap.

    Only alpha = 2 has the additive localisation/missed/false decomposition.
    """

    parameters: GospaParameters
    reference_count: int
    estimate_count: int
    injection: tuple[GospaPair, ...]
    cardinality: float
    total: float
    localisation: float | None
    missed: float | None
    false: float | None

    @property
    def matches(self) -> Matches:
        return tuple((pair.truth_id, pair.track_id) for pair in self.injection if not pair.saturated)

    @property
    def saturated(self) -> Matches:
        return tuple((pair.truth_id, pair.track_id) for pair in self.injection if pair.saturated)


def _positions(points):
    if not isinstance(points, Mapping):
        raise ValueError("Expected a mapping from IDs to positions.")
    result = {}
    for key, point in points.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Invalid position identifier.")
        if not isinstance(point, (tuple, list)) or len(point) != 2:
            raise ValueError("Expected a two-dimensional position.")
        result[key] = (_number(point[0], "east"), _number(point[1], "north"))
    return result


def _cardinality(parameters, difference):
    if not isinstance(parameters, GospaParameters):
        raise ValueError("GOSPA parameters are required.")
    if not difference:
        return 0.
    try:
        cost = (parameters.cutoff_cost / parameters.alpha) * difference
    except OverflowError as error:
        raise ValueError("GOSPA cardinality cost overflow.") from error
    if not math.isfinite(cost):
        raise ValueError("GOSPA cardinality cost overflow.")
    return cost


def _pair(truth_id, track_id, references, estimates, parameters):
    distance = math.dist(references[truth_id], estimates[track_id])
    if not math.isfinite(distance):
        raise ValueError("GOSPA distance is not representable.")
    cost = _power(min(parameters.c, distance), parameters.p)
    return GospaPair(truth_id, track_id, distance, cost, distance >= parameters.c)


def _result(parameters, m, n, injection, cardinality):
    try:
        power = math.fsum(pair.cost for pair in injection) + cardinality
    except OverflowError as error:
        raise ValueError("GOSPA cost overflow.") from error
    if not math.isfinite(power):
        raise ValueError("GOSPA cost overflow.")
    localisation = missed = false = None
    if parameters.alpha == 2:
        matched = sum(not pair.saturated for pair in injection)
        localisation = math.fsum(pair.cost for pair in injection if not pair.saturated)
        missed = (parameters.cutoff_cost / 2) * (m - matched)
        false = (parameters.cutoff_cost / 2) * (n - matched)
    return GospaResult(parameters, m, n, injection, cardinality, power ** (1 / parameters.p),
                       localisation, missed, false)


def evaluate(references: Positions, estimates: Positions,
             parameters: GospaParameters = GospaParameters()) -> GospaResult:
    """Solve in lexical ID order (truth rows, track columns).

    Ties use SciPy's deterministic assignment on this canonical matrix, with no
    perturbation. Only pairs strictly below c count as spatial matches.
    """
    references, estimates = _positions(references), _positions(estimates)
    m, n = len(references), len(estimates)
    cardinality = _cardinality(parameters, abs(m - n))
    if not m or not n:
        return _result(parameters, m, n, (), cardinality)
    rows, columns = sorted(references), sorted(estimates)
    c, p = parameters.c, parameters.p
    costs = np.fromiter(
        (_power(min(c, math.dist(references[i], estimates[j])), p) for i in rows for j in columns),
        dtype=float, count=m * n,
    ).reshape(m, n)
    # Leave headroom for the solver's sums at extreme magnitudes. Scaling by
    # a power of two preserves ties and avoids dividing small distances by c.
    scale = 2 ** (min(m, n).bit_length() + 1)
    limit = sys.float_info.max / scale
    if parameters.cutoff_cost > limit and costs.max() > limit:
        with np.errstate(under="raise"):
            try:
                costs /= scale
            except FloatingPointError as error:
                raise ValueError("GOSPA assignment range is not representable.") from error
    row_indices, column_indices = linear_sum_assignment(costs)
    injection = tuple(_pair(rows[i], columns[j], references, estimates, parameters)
                      for i, j in zip(row_indices, column_indices))
    return _result(parameters, m, n, injection, cardinality)


def evaluate_fixed(references: Positions, estimates: Positions, matches: Matches,
                   parameters: GospaParameters = GospaParameters()) -> GospaResult:
    """Score preserved alpha=2 matches in their supplied order, without solving.

    Complete the injection with sorted residual IDs for accounting only. These
    pairs must be saturated. The caller checks global optimality independently.
    """
    references, estimates = _positions(references), _positions(estimates)
    m, n = len(references), len(estimates)
    cardinality = _cardinality(parameters, abs(m - n))
    if parameters.alpha != 2:
        raise ValueError("Preserved matches require alpha = 2.")
    if not isinstance(matches, tuple):
        raise ValueError("Expected a tuple of preserved matches.")
    remaining_truth, remaining_tracks = set(references), set(estimates)
    injection = []
    for match in matches:
        if not isinstance(match, tuple) or len(match) != 2 or not all(isinstance(k, str) for k in match):
            raise ValueError("Invalid preserved match.")
        truth_id, track_id = match
        if truth_id not in remaining_truth or track_id not in remaining_tracks:
            raise ValueError("Unknown or repeated ID in preserved assignment.")
        remaining_truth.remove(truth_id)
        remaining_tracks.remove(track_id)
        pair = _pair(truth_id, track_id, references, estimates, parameters)
        if pair.saturated:
            raise ValueError("Preserved match at or beyond the cutoff.")
        injection.append(pair)
    for truth_id, track_id in zip(sorted(remaining_truth), sorted(remaining_tracks)):
        pair = _pair(truth_id, track_id, references, estimates, parameters)
        if not pair.saturated:
            raise ValueError("Preserved assignment omits a valid residual pair.")
        injection.append(pair)
    return _result(parameters, m, n, tuple(injection), cardinality)


def alpha_only(total: float, reference_count: int, estimate_count: int,
               original: GospaParameters, alpha: float) -> float:
    """Change only the cardinality term of a stored total on the same population.

    A total cannot encode the injection at all if one floating-point step of
    the old cardinality term exceeds the entire possible injection cost.
    """
    total = _number(total, "GOSPA total")
    if total < 0 or any(type(count) is not int or count < 0 for count in (reference_count, estimate_count)):
        raise ValueError("Expected a non-negative total and non-negative integer counts.")
    difference = abs(reference_count - estimate_count)
    old_cost = _cardinality(original, difference)
    new_cost = _cardinality(GospaParameters(original.c, original.p, alpha), difference)
    power = _power(total, original.p)
    try:
        injection_limit = min(reference_count, estimate_count) * original.cutoff_cost
        upper = old_cost + injection_limit
    except OverflowError as error:
        raise ValueError("GOSPA counts are not representable.") from error
    # Allow roundoff from the stored root and its inverse only at the bounds.
    if ((power < old_cost and not math.isclose(power, old_cost, rel_tol=1e-12))
            or (power > upper and not math.isclose(power, upper, rel_tol=1e-12))):
        raise ValueError("Stored GOSPA total is incompatible with the population sizes.")
    if old_cost == new_cost:
        return total
    if (injection_limit and math.ulp(old_cost) >= injection_limit
            and not math.isclose(new_cost, new_cost + injection_limit, rel_tol=1e-12)):
        raise ValueError("Stored GOSPA has insufficient precision to recover the injection cost.")
    injection = min(injection_limit, max(0., power - old_cost))
    adjusted = injection + new_cost
    if not math.isfinite(adjusted):
        raise ValueError("Adjusted GOSPA cost overflow.")
    return adjusted ** (1 / original.p)
