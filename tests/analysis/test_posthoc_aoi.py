"""Independent discrete population and denominator oracles."""

from concurrent.futures import CancelledError
from dataclasses import FrozenInstanceError, replace
import math

import pytest

from coastal_fusion.analysis_contracts import Entity, Publication, Query, Scope, WorkControl
from coastal_fusion.aoi_history import AoIIncorporation, reconstruct_aoi
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.domain import MetricPoint, Snapshot, TrackSnapshot
from coastal_fusion.posthoc_aoi import TRACK_STATES, aoi_at, availability_summary
from tests.batch_statistics_factory import write_example_batch


SCOPE = Scope("input", "scenario", "base", 17, "v1", "available", "one")


def _track(number, time, age, status="confirmed", **fields):
    return TrackSnapshot(number, status != "candidate", status, time, (0., 0., 0., 0.),
                         ((1., 0., 0., 0.),) * 4, time, time - age, 3, (), age,
                         predicted=age > 0, **fields)


def _row(time, *tracks, ids=(), matches=(), values=()):
    confirmed = sum(t.confirmed for t in tracks)
    metrics = MetricPoint(time, None, None, None, None, None, confirmed, len(tracks) - confirmed)
    frame = Snapshot(time, tracks, (), metrics, time, execution_id=SCOPE.execution)
    return Publication(SCOPE, time, True, confirmed, ids, matches, values, frame)


def test_missing_attribute_and_prediction_states_keep_their_own_denominators():
    row = _row(10., _track("A", 10., 0., identity_aoi=0.),
               _track("B", 10., 2., "coasting", identity_aoi=6.),
               _track("C", 10., 9., "lost"), _track("D", 10., 1., "candidate"))
    point = aoi_at(row, "ais_identity")
    assert point.mean == 3. and point.availability == 2/3
    assert (point.eligible, point.available, point.missing_attribute) == (3, 2, 1)
    assert point.matched is point.unmatched is point.coverage is None
    assert [member.reason for member in point.members] == [None, None, "missing_attribute", "excluded_state"]
    assert [member.predicted for member in point.members] == [False, True, True, True]
    assert [key.identifier for key in point.contributors] == ["A", "B"]
    assert aoi_at(row).mean == 11/3
    candidate = Entity(SCOPE, "track", "D")
    individual = aoi_at(row, entities=[candidate], states=TRACK_STATES)
    assert individual.mean == 1. and individual.members[0].state == "candidate"
    assert aoi_at(row, entities=[candidate]).eligible == 0
    assert aoi_at(row, states={"lost"}).mean == 9.
    assert aoi_at(row, states={"candidate", "coasting"}).mean == 1.5
    with pytest.raises(FrozenInstanceError):
        individual.members[0].age = 42.


def test_falling_mean_can_coexist_with_an_aging_survivor():
    first = _row(100., _track("A", 100., 90.), _track("B", 100., 10.), _track("C", 100., 32.))
    next_row = _row(101., _track("B", 101., 11.))
    selected = {Entity(SCOPE, "track", key) for key in "ABC"}
    before, after = [aoi_at(row, entities=selected) for row in (first, next_row)]
    assert (before.mean, after.mean, before.available, after.available) == (44., 11., 3, 1)
    assert before.members[1].age < after.members[1].age
    assert [m.reason for m in after.members] == ["absent", None, "absent"]
    assert after.availability == 1. and after.eligible == 1
    assert after.method == before.method and set(before.contributors) == selected


def test_large_selection_includes_every_present_member_and_retains_absences():
    selected = [Entity(SCOPE, "track", f"T{i}") for i in range(1500)]
    row = _row(2000., *(_track(e.identifier, 2000., i) for i, e in enumerate(selected[:-1])))
    point = aoi_at(row, entities=reversed(selected))
    assert len(point.members) == 1500 and point.available == point.eligible == 1499
    assert point.mean == 749. and point.availability == 1.
    assert set(point.contributors) == set(selected[:-1])
    assert aoi_at(row, entities=selected).method == point.method


def test_original_attrs_and_latest_incorporated_sources_match_history_with_async_changes():
    origins = (("r1", 1.), ("r2", 4.), ("a1", 3.))
    kinds = {"r1": "radar", "r2": "radar", "a1": "ais"}
    track = _track("T", 10., 6., identity_at=3., identity_aoi=7., classification_at=8.,
                   classification_aoi=2., kinematic_source_origins=origins,
                   kinematic_supports={key: {"kind": kind} for key, kind in kinds.items()})
    row = _row(10., track)
    events = [AoIIncorporation(1.25, "T", (("last_radar_position_at", 1.),), True),
              AoIIncorporation(3.2, "T", (("last_ais_position_at", 3.), ("identity_at", 3.))),
              AoIIncorporation(5.5, "T", (("last_radar_position_at", 4.), ("last_kinematic_at", 4.))),
              AoIIncorporation(9.7, "T", (("classification_at", 8.),))]
    history = reconstruct_aoi([row.snapshot], incorporated_updates=events,
                              boundaries=[(10.2, "T")], end_time=11.)
    for attribute, field, expected in (("position", "position_aoi", 6.),
                                       ("ais_identity", "identity_aoi", 7.),
                                       ("eoir_classification", "classification_aoi", 2.),
                                       ("radar_position", "radar_position_aoi", 6.),
                                       ("ais_position", "ais_position_aoi", 7.)):
        point = aoi_at(row, attribute)
        assert history.publication[field] == ([point.time], [point.mean])
        assert point.members[0].age == expected
        assert math.isnan(history.evolution[field][1][-1])
    assert history.availability["radar_position_aoi"] == (1.25, 5.5)
    assert history.availability["classification_aoi"] == (9.7,)
    # Stored fields win even if older origins had different precision.
    assert aoi_at(_row(10., replace(track, position_aoi=6.00001))).mean == 6.00001
    partial = _row(10., replace(track, kinematic_supports={}))
    assert aoi_at(partial, "ais_position").reason == "missing_sensor_kind"
    assert aoi_at(partial, "ais_position", sensor_kinds=kinds).mean == 7.
    unknown = aoi_at(_row(10., track, _track("U", 10., 3.)), "radar_position")
    assert unknown.reason == "missing_origins" and unknown.available is unknown.mean is None
    missing = aoi_at(_row(10., replace(track, kinematic_source_origins=origins[:2])), "ais_position")
    assert missing.missing_attribute == 1 and missing.availability == 0 and missing.mean is None


def test_object_support_is_present_references_with_original_pairs_only():
    # All states tie. The selected ID and its recorded pair alone determine the age.
    row = _row(10., _track("A", 10., 3.), _track("B", 10., 5., "lost", identity_aoi=0.),
               _track("C", 10., 2., identity_aoi=2.), ids=("x", "y", "z"),
               matches=(("x", "B"), ("z", "A")))
    group = aoi_at(row, "ais_identity", kind="object")
    assert (group.eligible, group.matched, group.available, group.unmatched, group.missing_attribute) == (
        3, 2, 1, 1, 1)
    assert group.coverage == 2/3 and group.availability == 1/3 and group.mean == 0.
    assert [m.reason for m in group.members] == [None, "unmatched", "missing_attribute"]
    assert group.members[0].track == Entity(SCOPE, "track", "B")
    x = Entity(SCOPE, "object", "x")
    assert group.contributors == (x,)
    assert aoi_at(row, kind="object", entities=[x, x]).mean == 5.
    gap = _row(11., ids=("x",))
    later = _row(12., _track("D", 12., 1.), ids=("x",), matches=(("x", "D"),))
    points = [aoi_at(r, kind="object", entities=[x]) for r in (row, gap, later)]
    assert [p.mean for p in points] == [5., None, 1.]
    assert [p.members[0].track for p in points] == [Entity(SCOPE, "track", "B"), None,
                                                   Entity(SCOPE, "track", "D")]
    assert points[1].reason == "unmatched" and points[1].availability == 0.
    assert availability_summary(points).coverage.pooled_ratio == 2/3


def test_missing_contexts_and_evaluable_empty_populations_are_distinct():
    row = _row(1., ids=("x",))
    x = Entity(SCOPE, "object", "x")

    def point(sample):
        return aoi_at(sample, kind="object", entities=[x])

    unpublished = point(replace(row, snapshot=None, published=False, matches=None, confirmed=None))
    assert unpublished.reference_present and unpublished.reason == "missing_publication"
    missing = point(replace(row, truth_ids=None, matches=None))
    assert missing.published and missing.reason == "missing_reference"
    unknown = point(replace(row, matches=None))
    assert unknown.reason == "missing_assignment" and unknown.eligible == 1 and unknown.matched is None
    for absent in (unpublished, missing, unknown):
        assert absent.availability is absent.coverage is absent.mean is absent.available is None
    empty = point(replace(row, truth_ids=()))
    assert empty.eligible == empty.available == empty.matched == 0
    assert empty.mean is empty.availability is empty.coverage is None
    assert empty.reason == "no_eligible" and empty.members[0].reason == "absent"
    unmatched = point(row)
    assert unmatched.unmatched == 1 and unmatched.missing_attribute == 0
    assert unmatched.availability == unmatched.coverage == 0 and unmatched.mean is None


def test_csv_retains_original_values_and_object_coverage_without_backfilling_ages(tmp_path):
    source = analyze_batch(*write_example_batch(tmp_path)).source
    scope = next(s for s in source.info.scopes if s.variant == "available-0.52" and s.seed == 6017)
    rows = list(source.publications(Query(frozenset({scope}))))
    original = [aoi_at(row, "ais_position", kind="original") for row in rows]
    assert [p.mean for p in original] == [None, 2., 9., None, None]
    assert [p.original_available for p in original] == [False, True, True, False, False]
    assert all(p.available is p.availability is p.contributors is None for p in original)
    stats = availability_summary(original)
    assert stats.original_publications == 5 and stats.original_fraction == 2/5
    assert aoi_at(rows[2], kind="original").available == 1
    assert aoi_at(rows[2]).reason == "missing_snapshot"
    objects = [aoi_at(row, kind="object") for row in rows]
    assert [p.coverage for p in objects] == [1., 0., 1., 1., None]
    assert all(p.mean is p.availability is None for p in objects)
    assert objects[2].members[0].track == Entity(scope, "track", "TR001")
    summary = availability_summary(objects)
    assert summary.rows == 5 and summary.coverage.publications == 4
    assert summary.coverage.pooled_ratio == 3/4 and summary.availability.mean_ratio is None


def test_availability_distinguishes_equiprobable_publications_from_member_counts():
    rows = (_row(1., _track("A", 1., 0.), ids=("x",), matches=(("x", "A"),)),
            _row(5., ids=("x", "y", "z")), _row(6.))
    summary = availability_summary(aoi_at(row, kind="object") for row in rows)
    assert summary.scope == SCOPE and summary.rows == 3 and summary.original_fraction is None
    for support in (summary.coverage, summary.availability):
        assert (support.publications, support.numerator, support.denominator) == (2, 1, 4)
        assert support.mean_ratio == .5 and support.pooled_ratio == .25
    assert dict(summary.method.parameters)["unit"] == "fraction"
    assert availability_summary([aoi_at(rows[-1])]).availability.pooled_ratio is None


@pytest.mark.parametrize("pairs", [
    (("x", "A"), ("y", "A")), (("x", "A"), ("x", "B")),
    (("z", "A"),), (("x", "C"),), (("x", "unknown"),),
])
def test_invalid_pairs_never_reach_object_ages(pairs):
    row = _row(4., _track("A", 4., 1.), _track("B", 4., 3.), _track("C", 4., 2., "candidate"),
               ids=("x", "y"), matches=pairs)
    with pytest.raises(ValueError, match="assignments"):
        aoi_at(row, kind="object")


def test_incompatible_selections_and_corrupt_evidence():
    row = _row(10., _track("A", 10., 1., kinematic_source_origins=(("s", 11.),)))
    for parameters in (dict(entities=[]), dict(entities=["A"]),
                       dict(entities=[Entity(replace(SCOPE, execution="two"), "track", "A")]),
                       dict(entities=[Entity(SCOPE, "object", "A")]), dict(kind="object", states={"lost"}),
                       dict(states={"drop"}), dict(kind="other"), dict(attribute="unrecorded")):
        with pytest.raises(ValueError):
            aoi_at(row, **parameters)
    with pytest.raises(ValueError, match="origin"):
        aoi_at(row, "radar_position", sensor_kinds={"s": "radar"})
    with pytest.raises(ValueError, match="sensor kind"):
        aoi_at(_row(10., replace(row.snapshot.tracks[0], kinematic_supports={"s": {"kind": "ais"}})),
               "radar_position", sensor_kinds={"s": "radar"})
    with pytest.raises(ValueError, match="confirmed count"):
        aoi_at(replace(row, confirmed=0))
    with pytest.raises(ValueError, match="times"):
        aoi_at(_row(10., _track("A", 9., 0.)))
    with pytest.raises(ValueError, match="availability"):
        aoi_at(replace(row, values=(("aoi_position_s", 4.), ("availability_position", 0))), kind="original")
    for value in (float("nan"), -1., float("inf")):
        with pytest.raises(ValueError, match="age"):
            aoi_at(_row(10., _track("A", 10., value)))


def test_time_rollup_rejects_mixed_scopes_methods_duplicate_times_and_cancellation():
    first = aoi_at(_row(10.))
    other = _row(11.)
    for incompatible in (first, replace(first, time=11., scope=replace(SCOPE, seed=18)),
                         aoi_at(other, states={"lost"}), aoi_at(other, "ais_identity"),
                         aoi_at(other, entities=[Entity(SCOPE, "track", "A")])):
        with pytest.raises(ValueError):
            availability_summary([first, incompatible])
    with pytest.raises(ValueError):
        availability_summary([])
    control = WorkControl(lambda *_: control.cancel())
    with pytest.raises(CancelledError):
        availability_summary([first], control=control)
