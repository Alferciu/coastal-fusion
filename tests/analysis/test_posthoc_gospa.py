"""Independent injection oracles and comparisons with the original evaluator."""

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
from itertools import permutations
import math
import random

import pytest

from coastal_fusion.config import MetricConfig
from coastal_fusion.domain import TrackSnapshot, TruthPoint
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.posthoc_gospa import GospaParameters, alpha_only, evaluate, evaluate_fixed


def _enumerate(references, estimates, c, p, alpha):
    """Direct definition over all injections, including the empty injection."""
    small, large = sorted((list(references.values()), list(estimates.values())), key=len)
    best = min(sum(min(c, math.hypot(x - u, y - v)) ** p
                   for (x, y), (u, v) in zip(small, order))
               for order in permutations(large, len(small)))
    return (best + (len(large) - len(small)) * c ** p / alpha) ** (1 / p)


@pytest.mark.parametrize("p", [1., 1.5, 2., 3.])
@pytest.mark.parametrize("alpha", [.5, 1., 1.5, 2.])
def test_rectangular_assignments_and_alpha_recovery_against_all_injections(p, alpha):
    random_source = random.Random(23)

    def population(prefix, count):
        return {f"{prefix}{i}": (random_source.randrange(15), random_source.randrange(15))
                for i in range(count)}

    c = 7.5
    for m in range(5):
        for n in range(5):
            references, estimates = population("R", m), population("T", n)
            actual = evaluate(references, estimates, GospaParameters(c, p, alpha))
            oracle = _enumerate(references, estimates, c, p, alpha)
            assert actual.total == pytest.approx(oracle, rel=1e-13)
            assert actual.cardinality == pytest.approx(abs(m - n) * c ** p / alpha)
            assert actual.reference_count == m and actual.estimate_count == n
            assert len(actual.injection) == len(actual.matches) + len(actual.saturated) == min(m, n)
            assert len({pair.truth_id for pair in actual.injection}) == min(m, n)
            assert len({pair.track_id for pair in actual.injection}) == min(m, n)
            for pair in actual.injection:
                assert pair.distance == math.dist(references[pair.truth_id], estimates[pair.track_id])
                assert pair.cost == pytest.approx(min(pair.distance, c) ** p)
                assert pair.saturated == (pair.distance >= c)
            if alpha == 2:
                assert actual.total ** p == pytest.approx(actual.localisation + actual.missed + actual.false)
                assert actual.missed == pytest.approx((m - len(actual.matches)) * c ** p / 2)
                assert actual.false == pytest.approx((n - len(actual.matches)) * c ** p / 2)
            else:
                assert actual.localisation is actual.missed is actual.false is None
            original = GospaParameters(c, p)
            base = _enumerate(references, estimates, c, p, 2)
            assert alpha_only(base, m, n, original, alpha) == pytest.approx(oracle, rel=1e-13)
            assert alpha_only(actual.total, m, n, actual.parameters, 2) == pytest.approx(base, rel=1e-13)


@pytest.mark.parametrize("references,estimates", [
    ({}, {}),
    ({"A": (0, 0)}, {}),
    ({}, {"T": (5, 5)}),
    ({"A": (0, 0)}, {"T": (3, 4)}),
    ({"A": (0, 0)}, {"T": (60, 80)}),
    ({"A": (0, 0)}, {"T": (1000, 0)}),
    ({"A": (0, 0), "B": (30, 40), "C": (-200, 0)}, {"T": (32, 41), "U": (3, 4)}),
    ({"A": (0, 0), "B": (50, 0)}, {"T": (1, 0), "U": (990, 50), "V": (-170, 0)}),
])
def test_total_and_three_costs_match_original_evaluator(references, estimates):
    epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
    original = GospaEvaluator(MetricConfig(cutoff=100., p=2.), epoch)
    truth = tuple(TruthPoint(key, 0., (x, 0., y, 0.), "boat", "") for key, (x, y) in references.items())
    tracks = tuple(TrackSnapshot(key, True, "confirmed", 0., (x, 12., y, -20.),
                                 ((1., 0., 0., 0.),) * 4, 0., 0., 3, (), 0.)
                   for key, (x, y) in estimates.items())
    expected = original.compute(tracks, truth, 0.)
    result = evaluate(references, estimates)
    assert (result.total, result.localisation, result.missed, result.false) == pytest.approx(expected, rel=1e-14)


@pytest.mark.parametrize("distance", [0., math.nextafter(100., 0.), 100., math.nextafter(100., 101.), 240.])
def test_strict_cutoff_preserves_raw_distance(distance):
    result = evaluate({"A": (0, 0)}, {"T": (distance, 0)})
    assert result.injection[0].distance == distance
    assert result.cardinality == 0.
    if distance < 100:
        assert result.matches == (("A", "T"),) and not result.saturated
        assert (result.localisation, result.missed, result.false) == (distance ** 2, 0., 0.)
    else:
        assert result.saturated == (("A", "T"),) and not result.matches
        assert (result.localisation, result.missed, result.false) == (0., 5000., 5000.)


def test_order_and_cutoff_can_change_the_optimum():
    references = {"A": (0, 0), "B": (3, 0)}
    estimates = {"T": (0, 0), "U": (-1, 4)}
    assert evaluate(references, estimates, GospaParameters(p=1)).matches == (("A", "T"), ("B", "U"))
    assert evaluate(references, estimates, GospaParameters(p=2)).matches == (("A", "U"), ("B", "T"))
    short = evaluate(references, estimates, GospaParameters(c=4))
    assert short.matches == (("A", "T"),) and short.saturated == (("B", "U"),)


def test_tied_optima_can_have_different_additive_costs_and_match_counts():
    # 0**2 + 5**2 equals 4**2 + 3**2, but the first injection hits the cutoff.
    references = {"A": (0, 0), "B": (3, 0)}
    estimates = {"T": (0, 0), "U": (0, 4)}
    params = GospaParameters(c=5)
    diagonal = evaluate_fixed(references, estimates, (("A", "T"),), params)
    crossed = evaluate_fixed(references, estimates, (("A", "U"), ("B", "T")), params)
    assert diagonal.total == crossed.total == evaluate(references, estimates, params).total == 5.
    assert (diagonal.localisation, diagonal.missed, diagonal.false) == (0., 12.5, 12.5)
    assert (crossed.localisation, crossed.missed, crossed.false) == (25., 0., 0.)


def test_ties_are_stable_but_valid_preserved_pairs_keep_their_ids_and_order(monkeypatch):
    references = {"B": (0, 0), "A": (0, 0), "C": (1000, 0)}
    estimates = {"U": (1, 0), "T": (1, 0), "V": (-1000, 0), "W": (-1100, 0)}
    actual = evaluate(references, estimates)
    assert actual.matches == (("A", "T"), ("B", "U"))
    assert actual == evaluate(dict(reversed(references.items())), dict(reversed(estimates.items())))
    monkeypatch.setattr("coastal_fusion.posthoc_gospa.linear_sum_assignment",
                        lambda *args: pytest.fail("preserved assignments must not be solved again"))
    supplied = (("B", "T"), ("A", "U"))
    fixed = evaluate_fixed(references, estimates, supplied)
    assert fixed.matches == supplied
    assert fixed.saturated == (("C", "V"),)
    assert fixed.total == actual.total
    assert (fixed.localisation, fixed.missed, fixed.false) == (2., 5000., 10000.)
    assert alpha_only(actual.total, 3, 4, actual.parameters, 1) == pytest.approx(math.sqrt(20002))
    with pytest.raises(FrozenInstanceError):
        fixed.total = 0.
    with pytest.raises(FrozenInstanceError):
        fixed.injection[0].distance = 0.
    with pytest.raises(FrozenInstanceError):
        fixed.parameters.c = 1.


@pytest.mark.parametrize("matches", [
    None, (), ("AT",), (("A",),), (("A", []),), (("X", "T"),), (("A", "X"),),
    (("A", "T"), ("A", "U")), (("A", "T"), ("B", "T")), (("A", "V"),),
])
def test_fixed_rejects_malformed_unknown_repeated_and_inconsistent_pairs(matches):
    with pytest.raises(ValueError):
        evaluate_fixed({"A": (0, 0), "B": (1, 0)}, {"T": (0, 0), "U": (1, 0), "V": (100, 0)}, matches)


def test_fixed_requires_alpha_two_and_distinguishes_empty_from_missing():
    with pytest.raises(ValueError):
        evaluate_fixed({}, {}, (), GospaParameters(alpha=1))
    assert evaluate_fixed({}, {}, ()) == evaluate({}, {})
    assert evaluate_fixed({}, {"T": (0, 0)}, ()).false == 5000.


@pytest.mark.parametrize("field,value", [
    ("c", 0), ("c", -1), ("c", True), ("c", math.nan), ("c", math.inf), ("c", "100"),
    ("p", .9999), ("p", math.inf), ("p", 1000), ("p", 10 ** 400),
    ("alpha", 0), ("alpha", -1), ("alpha", 2.00001), ("alpha", math.nan), ("c", 1e-200),
])
def test_non_physical_and_non_representable_parameters(field, value):
    with pytest.raises(ValueError):
        GospaParameters(**{field: value})


@pytest.mark.parametrize("positions", [
    None, [], {"": (0, 0)}, {1: (0, 0)}, {" ": (0, 0)}, {"A": (1,)}, {"A": (1, 2, 3)},
    {"A": (False, 1)}, {"A": (None, 1)}, {"A": (math.nan, 0)}, {"A": (0, math.inf)},
])
def test_even_the_unmatched_population_requires_valid_ids_and_finite_positions(positions):
    with pytest.raises(ValueError):
        evaluate(positions, {})
    with pytest.raises(ValueError):
        evaluate_fixed({}, positions, ())


@pytest.mark.parametrize("total,m,n,alpha", [
    (math.nan, 1, 1, 1), (-1, 1, 1, 1), (10, True, 1, 1), (0, -1, 1, 1), (0, 1, 1., 1),
    (0, 1, 1, 3), (10, 0, 0, 1), (0, 1, 0, 2), (101, 1, 1, 1), (100, 1, 0, 1),
])
def test_alpha_only_rejects_inconsistent_inputs_even_when_no_correction_needed(total, m, n, alpha):
    with pytest.raises(ValueError):
        alpha_only(total, m, n, GospaParameters(), alpha)


def test_alpha_only_preserves_equal_cardinalities_exactly():
    total = math.nextafter(10., 11.)
    assert alpha_only(total, 3, 3, GospaParameters(), .25) == total
    assert alpha_only(total, 3, 3, GospaParameters(), 2.) == total


def test_alpha_only_does_not_invent_an_injection_after_rounding_at_extreme_alpha():
    original = GospaParameters(alpha=1.3e-80)
    total = evaluate({"A": (0, 0)}, {}, original).total
    assert alpha_only(total, 1, 0, original, 2.) == math.sqrt(5000.)
    # One additional pair could have any cost in [0, 10000] at this precision.
    with pytest.raises(ValueError, match="precision"):
        alpha_only(total, 2, 1, original, 2.)


def test_extreme_scales_succeed_or_report_non_representable_costs():
    large = GospaParameters(c=1e154)
    assert evaluate({"A": (0, 0)}, {"T": (1e155, 0)}, large).total == pytest.approx(1e154)
    assert evaluate({"A": (0, 0)}, {"T": (2e-161, 0)}, large).localisation == (2e-161) ** 2
    with pytest.raises(ValueError):
        GospaParameters(c=1.5e-323, p=1.)
    with pytest.raises(ValueError):
        evaluate({"A": (0, 0), "B": (0, 0)}, {"T": (1e155, 0), "U": (1e155, 0)}, large)
    with pytest.raises(ValueError):
        evaluate({"A": (0, 0)}, {"T": (1e-220, 0)})
    with pytest.raises(ValueError):
        evaluate({"A": (1e308, 0)}, {"T": (-1e308, 0)})
    with pytest.raises(ValueError):
        alpha_only(100., 2, 0, GospaParameters(), 1e-320)


def test_large_rectangular_population_has_no_fixed_limit():
    estimates = {f"T{i}": (i, 0) for i in range(1501)}
    result = evaluate({"A": (1500, 0)}, estimates)
    assert result.matches == (("A", "T1500"),)
    assert result.false == result.cardinality == 1500 * 5000.
