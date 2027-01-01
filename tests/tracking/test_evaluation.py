from datetime import datetime, timezone
from dataclasses import replace
import math

import pytest
from stonesoup.metricgenerator.ospametric import GOSPAMetric

from coastal_fusion.config import MetricConfig
from coastal_fusion.domain import TrackSnapshot, TruthPoint
from coastal_fusion.evaluation import GospaEvaluator


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def track(east, north, confirmed=True, velocity=0):
    return TrackSnapshot(
        number="T001", confirmed=confirmed,
        status="confirmed" if confirmed else "candidate", time=0,
        state=(east, velocity, north, velocity),
        covariance=((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)),
        internal_time=0, last_kinematic_at=0, distinct_hits=3,
        source_ids=("radar",), position_aoi=0,
    )


def truth(east, north, number="truth-1"):
    return TruthPoint(number, 0, (east, 0, north, 0), "Small boat", "111111111")


def test_uses_stonesoup_gospa_with_alpha_two_and_configured_p():
    evaluator = GospaEvaluator(MetricConfig(p=3, cutoff=50), EPOCH)
    assert isinstance(evaluator.metric, GOSPAMetric)
    assert evaluator.metric.alpha == 2
    assert evaluator.metric.p == 3
    assert evaluator.metric.c == 50


def test_both_empty_collections_are_zero():
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    assert evaluator.compute((), (), 5) == (0, 0, 0, 0)


def test_one_missed_truth_has_analytical_penalty():
    evaluator = GospaEvaluator(MetricConfig(p=2, cutoff=100), EPOCH)
    assert evaluator.compute((), (truth(0, 0),), 0) == pytest.approx(
        (math.sqrt(5000), 0, 5000, 0)
    )


def test_one_false_track_has_analytical_penalty():
    evaluator = GospaEvaluator(MetricConfig(p=2, cutoff=100), EPOCH)
    assert evaluator.compute((track(0, 0),), (), 0) == pytest.approx(
        (math.sqrt(5000), 0, 0, 5000)
    )


@pytest.mark.parametrize("p, localisation", [(1, 5), (2, 25), (3, 125)])
def test_localisation_only_uses_position_and_respects_metric_order(p, localisation):
    evaluator = GospaEvaluator(MetricConfig(p=p, cutoff=100), EPOCH)
    assert evaluator.compute((track(3, 4, velocity=900),), (truth(0, 0),), 0) == pytest.approx(
        (5, localisation, 0, 0)
    )


@pytest.mark.parametrize("distance", [100, 200])
def test_at_or_beyond_cutoff_becomes_missed_and_false(distance):
    evaluator = GospaEvaluator(MetricConfig(p=2, cutoff=100), EPOCH)
    assert evaluator.compute((track(distance, 0),), (truth(0, 0),), 0) == pytest.approx(
        (100, 0, 5000, 5000)
    )


def test_candidates_are_excluded_from_evaluation():
    evaluator = GospaEvaluator(MetricConfig(p=2, cutoff=100), EPOCH)
    candidate = track(0, 0, confirmed=False)
    assert evaluator.compute((candidate,), (), 0) == (0, 0, 0, 0)
    assert evaluator.compute((candidate,), (truth(0, 0),), 0) == pytest.approx(
        (math.sqrt(5000), 0, 5000, 0)
    )


def test_assignment_localisation_and_cardinality_components_combine_analytically():
    evaluator = GospaEvaluator(MetricConfig(p=3, cutoff=100), EPOCH)
    result = evaluator.compute(
        (replace(track(3, 4), time=5),),
        (replace(truth(0, 0), time=5), replace(truth(1000, 0, "truth-2"), time=5)), 5
    )
    assert result == pytest.approx(((125 + 500000)**(1 / 3), 125, 500000, 0))
