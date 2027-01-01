"""Numerical oracles for the read-side weighting and grouping contract."""

from concurrent.futures import CancelledError
from dataclasses import replace
from math import sqrt

import pytest

from coastal_fusion.analysis_contracts import Entity, Method, Scope, WorkControl
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.posthoc_statistics import Observation, summarize
from tests.batch_statistics_factory import write_example_batch


_RUN = Scope("source", "case", "base", 10, "new", "new-policy", "run")
_AGE = Method("age", "1", "selected confirmed tracks", "track", "unavailable if no origin",
              "age at publication", "one per track", parameters=(("attribute", "position"),))
_SCALAR = Method("recorded", "1", "full population", "publication", "preserve valid support",
                 "recorded value", "one per publication")


def _member(name, stamp, value, *, scope=_RUN, eligible=True):
    return Observation(scope, stamp, value, "age", "s", _AGE, Entity(scope, "track", name), eligible)


def _scalar(stamp, value, scope=_RUN, **kwargs):
    return Observation(scope, stamp, value, "gospa", "m", _SCALAR, **kwargs)


def test_different_denominators_on_the_same_selection():
    rows = (_member("A", 0, 1), _member("A", 8, 3), _member("B", 0, 9), _member("B", 8, None))
    for mode, expected, n, potential in (("observation", 13/3, 3, 4), ("life", 5.5, 2, 2),
                                         ("publication", 4, 2, 2)):
        result, = summarize(iter(rows), weighting=mode)
        assert (result.mean, result.n, result.potential) == (expected, n, potential)
        assert result.unit == "s" and result.input_method == _AGE
        assert result.method.population == _AGE.population
        assert result.method.name == f"mean.{mode}"
        assert dict(result.method.parameters)["input.attribute"] == "position"
        assert result.sample_std is result.ci95_low is result.ci95_high is None
    first, last = summarize(rows, weighting="instant", percentiles=(0, 50, 100))
    assert (first.time, first.mean, first.n, first.potential) == (0, 5, 2, 2)
    assert first.percentiles == ((0, 1), (50, 5), (100, 9))
    assert (last.time, last.mean, last.n, last.potential) == (8, 3, 1, 2)
    a, b = summarize(rows, by_entity=True)
    assert (a.entity.identifier, a.mean, a.n) == ("A", 2, 2)
    assert (b.entity.identifier, b.mean, b.n) == ("B", 9, 1)
    assert {"track", "source", "seed", "execution", "policy", "variant"} <= set(a.method.group_by)


def test_empty_ineligible_missing_and_measured_zero():
    assert summarize([]) == ()
    rows = (_member("A", 0, 0), _member("B", 0, None, eligible=False),
            _member("A", 1, None), _member("B", 1, None, eligible=None),
            _member("A", 2, None, eligible=False))
    instants = summarize(rows, weighting="instant", percentiles=(90,))
    assert [(r.time, r.mean, r.n, r.potential) for r in instants] == [
        (0, 0, 1, 1), (1, None, 0, 1), (2, None, 0, 0)]
    assert instants[1].percentiles == ((90, None),)
    for mode, potential in (("publication", 3), ("observation", 2), ("life", 1)):
        result, = summarize(rows, weighting=mode)
        assert (result.mean, result.n, result.potential) == (0, 1, potential)
    with pytest.raises(ValueError, match="eligible"):
        _member("A", 2, 0, eligible=None)


def test_original_boolean_availability_has_a_numeric_distribution_excluding_absent_publications():
    rows = (Observation(_RUN, t, flag, "available", "fraction", _SCALAR)
            for t, flag in enumerate((False, None, True)))
    result, = summarize(rows, percentiles=(0, 25, 50, 100))
    assert (result.mean, result.n, result.potential) == (.5, 2, 3)
    assert result.percentiles == ((0, 0), (25, .25), (50, .5), (100, 1))


def test_local_grouping_keeps_homonyms_and_attributes_separate():
    scopes = (_RUN, replace(_RUN, execution="two"), replace(_RUN, policy="alt"),
              replace(_RUN, variant="alt"), replace(_RUN, condition="rain"), replace(_RUN, source="other"))
    rows = [_member("A", 2, i, scope=scope) for i, scope in enumerate(scopes)]
    rows.append(replace(rows[-1], metric="speed", unit="m/s", method=replace(_AGE, name="speed")))
    result = summarize(rows, by_entity=True)
    assert len(result) == len(scopes) + 1
    assert all(r.scope == r.entity.scope and r.n == 1 for r in result)
    assert {r.scope: r.mean for r in result if r.metric == "age"} == dict(zip(scopes, range(6)))
    assert result[-1].metric == "speed" and result[-1].unit == "m/s"


def test_seed_means_before_inference_and_percentiles_are_not_confidence_limits():
    rows = [_member("A", 0, 1), _member("B", 0, 9), _member("A", 3, 3),
            _member("A", 0, 6, scope=replace(_RUN, seed=11)),
            _member("A", 0, 8, scope=replace(_RUN, seed=12)),
            _member("A", 0, None, scope=replace(_RUN, seed=13))]
    result, = summarize(rows, weighting="seed", percentiles=(25, 50, 75))
    assert result.seed_samples == ((10, 2), (11, 1), (12, 1), (13, 0))
    assert (result.n, result.potential, result.mean, result.sample_std) == (3, 4, 6, 2)
    assert result.percentiles == ((25, 5), (50, 6), (75, 7))
    margin = 4.302652729696142 * 2 / sqrt(3)
    assert (result.ci95_low, result.ci95_high) == pytest.approx((6 - margin, 6 + margin))
    assert result.scope == replace(_RUN, seed=None, execution=None)
    assert "distribution_percentiles" in dict(result.method.parameters)
    assert "Student" in dict(result.method.parameters)["inference"]
    one, = summarize(rows[:3], weighting="seed")
    assert (one.mean, one.n) == (4, 1)
    assert one.sample_std is one.ci95_low is one.ci95_high is None


def test_seed_series_has_pointwise_support_on_the_union_of_exact_times():
    rows = [_member("A", 0, 2), _member("B", 0, 8), _member("A", 1, None),
            _member("A", 3, 7), _member("A", 0, 9, scope=replace(_RUN, seed=11)),
            _member("A", 3.0000001, 5, scope=replace(_RUN, seed=11))]
    series = summarize(rows, weighting="seed_series")
    assert [(s.time, s.mean, s.n, s.potential) for s in series] == [
        (0, 7, 2, 2), (1, None, 0, 2), (3, 7, 1, 2), (3.0000001, 5, 1, 2)]
    assert series[0].ci95_low < 7 < series[0].ci95_high
    assert all(s.ci95_low is None for s in series[1:])
    assert "pointwise" in dict(series[0].method.parameters)["inference"]


def test_paired_uses_only_common_valid_instants_and_one_difference_per_seed():
    base = replace(_RUN, variant="ref", policy="base-policy")
    rows = [_scalar(1, 4), _scalar(0, 2), _scalar(2, 1000), _scalar(4, 9999),
            _scalar(0, 1, base), _scalar(1, 1, base), _scalar(2, None, base), _scalar(3, 100, base),
            _scalar(0, 8, replace(_RUN, seed=11)), _scalar(0, 2, replace(base, seed=11)),
            _scalar(0, 20, replace(_RUN, seed=12)), _scalar(1, 90, replace(base, seed=12)),
            _scalar(0, 99, replace(_RUN, seed=13))]
    result, = summarize(rows, weighting="paired", baseline="ref")
    assert (result.n, result.potential, result.mean) == (2, 4, 4)
    assert result.seed_samples == ((10, 2), (11, 1), (12, 0), (13, 0))
    assert result.sample_std == pytest.approx(sqrt(8))
    assert result.scope.variant == "new" and result.scope.baseline == "ref"
    assert result.scope.direction == "variant - baseline"
    assert "baseline" in result.method.group_by


def test_paired_rejects_unrelated_or_conflicting_references():
    base = replace(_RUN, variant="ref")
    sample = _scalar(0, 1, reference_ids=("a", "b"))
    for scope in (replace(base, source="other"), replace(base, condition="rain"), replace(base, scenario="other")):
        with pytest.raises(ValueError, match="baseline"):
            summarize([sample, _scalar(0, 0, scope)], weighting="paired", baseline="ref")
    with pytest.raises(ValueError, match="same reference"):
        summarize([sample, _scalar(0, 0, base, reference_ids=("b",))], weighting="paired", baseline="ref")
    result, = summarize([sample, _scalar(0, 0, base, reference_ids=("b", "a"))],
                        weighting="paired", baseline="ref")
    assert (result.mean, result.n) == (1, 1)


def test_multiple_recordings_require_explicit_cohort_and_keep_provenance():
    other = replace(_RUN, seed=11, execution="two", source="other")
    rows = [_scalar(1, 1), _scalar(1, 7, other)]
    assert len(summarize(rows, weighting="seed")) == 2
    with pytest.raises(ValueError, match="undeclared"):
        summarize(rows, weighting="seed", cohort={_RUN: "joint"})
    result, = summarize(rows, weighting="seed", cohort={_RUN: "joint", other: "joint"})
    assert result.scope.source == "joint"
    assert result.scopes == (_RUN, other)
    assert (result.mean, result.n) == (4, 2)
    duplicate = replace(other, seed=10)
    with pytest.raises(ValueError, match="executions"):
        summarize([rows[0], _scalar(1, 7, duplicate)], weighting="seed",
                  cohort={_RUN: "joint", duplicate: "joint"})


@pytest.mark.parametrize("changes", [{"unit": "ms"}, {"method": replace(_AGE, population="all")},
                                     {"method": replace(_AGE, parameters=(("attribute", "radar"),))},
                                     {"entity": Entity(_RUN, "object", "B")}, {"entity": None}])
def test_no_pooling_incompatible_observations(changes):
    member = _member("A", 0, 1)
    with pytest.raises(ValueError, match="Incompatible"):
        summarize([member, replace(member, time=1, **changes)])


def test_invalid_observations_and_ambiguous_reductions_fail_closed():
    for changes in (dict(value=float("nan")), dict(time=float("inf")), dict(metric=""),
                    dict(entity=Entity(replace(_RUN, seed=11), "track", "A"))):
        with pytest.raises(ValueError):
            replace(_scalar(0, 1), **changes)
    for options in (dict(weighting="duration"), dict(weighting="paired"), dict(baseline="ref"),
                    dict(weighting="life"), dict(weighting="seed", by_entity=True),
                    dict(percentiles=(101,)), dict(percentiles=(10, 10))):
        with pytest.raises(ValueError):
            summarize([_scalar(0, 1)], **options)
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([_member("A", 0, 1), _member("A", 0, None)])
    for scope in (replace(_RUN, seed=None), replace(_RUN, scenario=None), replace(_RUN, condition=None),
                  replace(_RUN, variant=None), replace(_RUN, seed=11, policy="other")):
        with pytest.raises(ValueError):
            summarize([_scalar(0, 1), _scalar(0, 1, scope)], weighting="seed")
    with pytest.raises(ValueError, match="contiguous"):
        summarize([_scalar(0, 1), _scalar(0, 2, replace(_RUN, seed=11)), _scalar(1, 3)], weighting="seed")


def test_no_selection_limit_and_cancellation_does_not_return_partial_statistics():
    def rows():
        return (_member(str(number), 1, number) for number in range(1501))
    result, = summarize(rows(), weighting="instant")
    assert (result.n, result.mean) == (1501, 750)
    work = WorkControl(lambda n, total, stage: work.cancel() if n > 0 else None)
    with pytest.raises(CancelledError):
        summarize(rows(), weighting="life", control=work)


@pytest.mark.parametrize("weighting", ["seed", "paired"])
def test_scalar_reductions_equal_original_batch_statistics_on_synthetic_grid(tmp_path, weighting):
    analysis = analyze_batch(*write_example_batch(tmp_path))
    metrics = {"gospa", "aoi_position_s", "availability_position"}
    units = dict(analysis.source.info.units)
    rows = (Observation(row.scope, row.time, value, metric, units[metric], _SCALAR, reference_ids=row.truth_ids)
            for row in analysis.source.publications() for metric, value in row.values if metric in metrics)
    paired = weighting == "paired"
    results = summarize(rows, weighting=weighting, baseline="available-0.52" if paired else None)
    original = analysis.paired_rows if paired else analysis.variant_rows
    expected = {(r["condition"], r["variant"], r["metric"]): r for r in original if r["metric"] in metrics}
    for result in results:
        row = expected.pop((result.scope.condition, result.scope.variant, result.metric))
        assert result.n == row["n_pairs" if paired else "n_seeds"]
        assert result.mean == row["mean_difference" if paired else "mean"]
        assert result.sample_std == row["sample_std"]
        assert (result.ci95_low, result.ci95_high) == (row["ci95_low"], row["ci95_high"])
    assert not expected
