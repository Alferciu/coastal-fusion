"""Scientific panel oracles. No Qt, simulation, replay or campaign execution."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from math import sqrt

import pytest

from coastal_fusion.analysis_contracts import Capability, Entity, Publication, Query, Scope, SourceInfo, WorkControl
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, ReportRecord, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.recording_source import RecordingSource
from coastal_fusion.study_data import compute, inventory, localize
from coastal_fusion.study_models import StudySpec, scope_choices, scope_label
from coastal_fusion.study_names import dimension_label, scope_labels, variant_labels
from tests.batch_statistics_factory import write_example_batch
from tests.recording_factory import write_current_recording


_RUN = Scope("archive", "scenario", "calm", 100, "next", "cycles", "execution")
_CAPS = frozenset({Capability.PUBLICATIONS, Capability.GOSPA, Capability.REFERENCE_IDS,
                   Capability.REFERENCE_STATES, Capability.TRACK_STATES, Capability.TRACK_AGES})


class Archive:
    """A read-only source with exact local identifiers and an explicit publication clock."""
    period = 1.

    def __init__(self, rows, caps=_CAPS, params=None):
        self.rows = tuple(rows)
        scopes = tuple(dict.fromkeys(row.scope for row in self.rows))
        self.info = SourceInfo("test", scopes[0].source, "1", scopes, caps, (("gospa", "m"),))
        self.params = params or {}
        self.reads = []

    def publications(self, query=Query(), *, control):
        self.reads.append(query)
        for row in self.rows:
            if query.accepts(row.scope, row.time):
                yield row

    def gospa_parameters(self, scope):
        return dict(c=100, p=self.params.get(scope, 2), alpha=2)


def _track(stamp, no, pos, age):
    return TrackSnapshot(f"TR{no:03}", True, "confirmed", stamp, (pos, 0., 0., 0.), ((1., 0., 0., 0.),)*4,
                         stamp, stamp - no, 3, ("radar",), float(no), classification_aoi=age,
                         kinematic_source_origins=(("radar", stamp-no),),
                         kinematic_supports={"radar": {"kind": "radar", "name": "West"}})


def _row(stamp=0., *, ages=(1., 9.), scope=_RUN, gospa=None, positions=(101., 300.)):
    tracks = tuple(_track(stamp, i, pos, age) for i, (age, pos) in enumerate(zip(ages, positions), 1))
    truth = tuple(TruthPoint(key, stamp, (x, 0., 0., 0.), "ship", "", scope.execution)
                  for key, x in (("A", 0.), ("B", 300.)))
    metrics = MetricPoint(stamp, gospa, 0., 5000., 5000., 2, len(tracks), 0)
    snapshot = Snapshot(stamp, tracks, truth, metrics, None, scope.execution)
    values = tuple((name, getattr(metrics, name)) for name in ("gospa", "localisation", "missed", "false"))
    return Publication(scope, stamp, True, len(tracks), ("A", "B"), None, values, snapshot, truth)


def _compute(source, metric="aoi", *, language="en", **settings):
    return compute((source,), StudySpec(metric, **settings), language, WorkControl())


def _stat(data, kind="mean"):
    match, = (line for line in data.series if line.kind == kind)
    return match


def _entity(key, kind="object", scope=_RUN):
    return frozenset({Entity(scope, kind, key)})


def test_inventory_keys_are_scoped_across_homonymous_runs_and_selection_is_explicit():
    other = replace(_RUN, execution="execution-2")
    source = Archive([_row(), _row(scope=other)])
    both = inventory((source,), None, WorkControl())
    tracks = both["tracks"]
    same = [c for c in tracks if c.key.identifier == "TR001"]
    assert len(tracks) == len(both["objects"]) == 4
    assert len(both["sensors"]) == 2 and {c.label for c in both["sensors"]} == {"West"}
    assert len(same) == 2 and same[0].group != same[1].group
    one = inventory((source,), frozenset({other}), WorkControl())
    assert {c.key.scope for c in one["tracks"]} == {other}
    lines = _compute(source, mode="individual").series
    assert len({line.key for line in lines}) == len({line.label for line in lines}) == 4
    data = _compute(source, tracks=_entity("TR001", "track", other))
    assert _stat(data).details == ("n=1/1",)
    assert source.reads[-1].scopes == {other}
    reads = len(source.reads)
    for settings in (dict(tracks=frozenset()), dict(scopes=frozenset()),
                     dict(scopes=frozenset({_RUN}), tracks=_entity("TR001", "track", other))):
        empty = _compute(source, **settings)
        assert not empty.series and "Empty selection" in empty.note
    assert len(source.reads) == reads
    assert not _compute(source, start=10.).series


def test_aoi_oracles_missing_zero_disappearance_and_all_weighting_denominators():
    source = Archive([_row(), _row(1, ages=(3., None))])
    settings = dict(attributes=("eoir_classification",))
    data = _compute(source, statistics=("mean", "median", "band", "percentile"),
                    percentiles=(0., 50., 100.), **settings)
    assert len(source.reads) == 1
    assert _stat(data).y == _stat(data, "median").y == (5, 3)
    assert _stat(data).details == ("n=2/2", "n=1/2")
    band = _stat(data, "band")
    assert band.low == (1, 3) and band.high == (9, 3)
    assert [s.y for s in data.series if s.kind == "percentile"] == [(1, 3), (5, 3), (9, 3)]
    for mode, value, support in (("observation", 13/3, "n=3/4"), ("life", 5.5, "n=2/2"),
                                 ("publication", 4, "n=2/2")):
        mean = _stat(_compute(source, weighting=mode, **settings))
        assert mean.x == (0, 1) and mean.y == (value, value)
        assert mean.details[0] == support and "Interval" in mean.label and mean.interval
    subgroup = _compute(source, weighting="life", by_entity=True, mode="aggregate", statistics=("mean",),
                        **settings)
    assert [s.y[0] for s in subgroup.series] == [2, 9]
    n = _compute(source, statistics=("count",), **settings)
    assert n.unit == "count" and len(n.series) == 1 and _stat(n, "count").y == (2, 1)
    source = Archive([_row(0, ages=(0.,)), _row(1, ages=()), _row(2, ages=(2.,))])
    assert _compute(source, "contributors", **settings).series[0].y == (1., 0., 1.)
    assert _compute(source, "availability", **settings).series[0].y == (1., None, 1.)
    assert _compute(source, tracks=_entity("TR001", "track"), **settings).series[0].y == (0., None, 2.)
    assert _stat(_compute(source, weighting="publication", **settings)).details[0] == "n=2/3"
    missing = Publication(_RUN, 3., False, None, None, None, ())
    counts = _compute(Archive((*source.rows, missing)), statistics=("count",), **settings)
    assert _stat(counts, "count").y == (1., 0., 1., None)


def test_ages_by_source_and_reference_never_assign_a_missing_member_to_zero():
    source = Archive([_row(10)])
    tracks = _compute(source, attributes=("position", "radar_position", "ais_position"), mode="individual")
    assert [s.y for s in tracks.series] == [(1,), (2,), (1,), (2,), (None,), (None,)]
    objects = _compute(source, population="object")
    assert "Reconstructed" in objects.description
    assert [s.y for s in objects.series[:2]] == [(None,), (2,)]
    assert objects.series[0].details == ("Unmatched",)
    assert "TR002" in objects.series[1].details[0]
    assert not any(s.connect for s in objects.series)
    assert _stat(objects).details == ("n=1/2",)
    for metric, expected in (("contributors", 1), ("availability", .5), ("coverage", .5)):
        assert _compute(source, metric, population="object").series[0].y == (expected,)
    assert _compute(source, "availability", population="object", objects=_entity("A")).series[0].y == (0.,)
    assert _compute(source, "aoi", population="object", objects=_entity("A")).series[0].y == (None,)
    assert _compute(source, "aoi", population="original").note.startswith("No archived means")


def test_missing_member_detail_explains_its_own_gap_not_the_population_count():
    gap = Publication(_RUN, 2., False, None, (), None, ())
    source = Archive([_row(0., ages=(1., None)), _row(1., ages=(2.,)), gap])
    selected = _entity("TR001", "track") | _entity("TR002", "track")
    for language, expected in (("en", ("Missing attribute", "Absent", "No publication")),
                               ("es", ("Sin atributo", "Ausente", "Sin publicación"))):
        data = _compute(source, tracks=selected, attributes=("eoir_classification",), language=language)
        assert data.series[1].label == "TR002" and data.series[1].details == expected
        assert _stat(data).details == ("n=1/2", "n=1/1", "n=—")


def test_gospa_stored_components_attribution_residual_and_fixed_subset_reassignment():
    source = Archive([_row(gospa=100.)])
    total = _compute(source, "gospa")
    assert total.series[0].y == (100.,) and total.unit == "m"
    assert "Original" in total.description
    costs = _compute(source, "components")
    assert [s.y for s in costs.series] == [(0.,), (5000.,), (5000.,)] and costs.unit == "m²"
    for metric, value in (("attribution", 5000.), ("attribution_missed", 5000.), ("attribution_localisation", 0.),
                          ("omitted_count", 1.), ("false_count", 1.), ("residual", 5000.)):
        result = _compute(source, metric, objects=_entity("A"))
        assert result.series[0].y == (value,)
        assert result.unit == ("count" if metric.endswith("_count") else "m²")
    original, changed = _compute(source, "subset", objects=_entity("A"), cutoffs=(100., 150.)).series
    assert original.y == (100.,) and changed.y == (101.,)
    assert "2→1" in original.details[0] and "TR001" in original.details[0]
    assert "A —→TR001" in changed.details[0]
    without = _compute(source, "subset", objects=_entity("B"), exclude=True)
    assert without.series[0].y == original.y
    support, = without.populations_at(0)
    assert support.excluded_ids == ("B",) and support.present == 1 and support.contributors is None
    assert support.eligible is None and not support.contributor_ids
    assert _compute(source, "subset", objects=_entity("absent")).series[0].y == (sqrt(5000.),)
    assert not _compute(source, "subset", objects=frozenset()).series
    grid = _compute(source, "sensitivity", objects=_entity("B"), cutoffs=(50., 100., 150.), alphas=(2., 1.))
    assert len(grid.series) == 6 and all(item.unit == "m" for item in grid.series)
    assert [s.y[0] for s in grid.series] == [50., 50., 100., 100., 101., 101.]
    assert len({s.key for s in grid.series}) == 6


def test_cost_units_and_original_parameters_are_not_pooled_across_executions():
    other = replace(_RUN, execution="other")
    source = Archive([_row(gospa=100.), _row(gospa=100., scope=other)], params={other: 3})
    result = _compute(source, "components")
    assert not result.series and "Incompatible units" in result.note
    single = _compute(source, "components", scopes=frozenset({other}))
    assert single.unit == "m^3.0"
    assert len(_compute(source, "gospa", weighting="publication", mode="aggregate",
                        statistics=("mean",)).series) == 2


def test_gaps_explicit_missing_and_clock_discontinuity_never_enter_statistics():
    first = _row(gospa=100.)
    gap = Publication(_RUN, 1., False, None, (), None, (("gospa", None),))
    source = Archive([first, gap, _row(2., gospa=100.), _row(5., gospa=100.)])
    data = _compute(source, "gospa", weighting="publication")
    assert data.series[0].x == (0., 1., 2., 5., 5.)
    assert data.series[0].y == (100., None, 100., None, 100.)
    assert _stat(data).details == ("n=3/4", "n=3/4")


def test_empty_and_absent_publications_have_distinct_age_support_even_without_a_member_filter():
    gap = Publication(_RUN, 2., False, None, None, None, ())
    source = Archive([_row(), _row(1, ages=()), gap, _row(3.), _row(4, ages=())])
    panel = _compute(source)
    assert all(c.x == (0., 1., 2., 3., 4.) for c in panel.series)
    assert _stat(panel).y == (1.5, None, None, 1.5, None)
    assert _stat(panel).details == ("n=2/2", "n=0/0", "n=—", "n=2/2", "n=0/0")
    assert _stat(_compute(source, weighting="publication")).details[0] == "n=2/5"
    local = _compute(source, weighting="publication", by_entity=True, mode="aggregate", statistics=("mean",))
    assert all(s.details[0] == "n=2/5" and s.x == (0., 4.) for s in local.series)


@pytest.mark.parametrize("selection", [None, _entity("A")])
def test_attribution_support_retains_absent_publications_and_entirely_absent_seeds(selection):
    gap = Publication(_RUN, 1., False, None, None, None, ())
    source = Archive([_row(), gap, _row(2.)])
    result = _compute(source, "attribution_missed", objects=selection, weighting="publication")
    assert _stat(result).details[0] == "n=2/3"
    assert _stat(result).y[0] == (5000. if selection else 2500.)
    assert result.series[0].x == (0., 1., 2.) and result.series[0].y == (5000., None, 5000.)
    other = replace(_RUN, seed=101)
    source = Archive([*source.rows, replace(gap, scope=other)])
    if selection:
        selection |= _entity("A", scope=other)
    seed = _compute(source, "attribution_missed", objects=selection, weighting="seed")
    assert _stat(seed).details[0] == "n=1/2"
    assert _stat(seed).y == _stat(result).y


def test_sparse_csv_identity_events_keep_previous_omissions_and_start_a_new_clock_segment():
    rows = []
    for stamp, track in ((0, "A"), (1, None), (2, "B"), (3, "C"), (5, "A")):
        pairs = (("obj", track),) if track else ()
        rows.append(Publication(_RUN, stamp, True, len(pairs), ("obj",), pairs, ()))
    caps = {Capability.ASSIGNMENTS, Capability.PUBLICATIONS, Capability.REFERENCE_IDS}
    source = Archive(reversed(rows), caps)
    changes, = _compute(source, "identity_changes", start=2, objects=_entity("obj")).series
    assert changes.x == (2, 3, 5) and changes.y == (1, 1, 0)
    assert changes.kind == "count" and not changes.connect
    assert "A→B" in changes.details[0] and "B→C" in changes.details[1]
    assert "return with change" in changes.details[0]
    assert source.reads[-1].start is None
    assert "Individual positions missing" in _compute(source, "subset", objects=_entity("obj")).note
    assert "No individual ages" in _compute(source, "aoi").note
    unsupported = _compute(source, "sensitivity", cutoffs=(125.,))
    assert "only α" in unsupported.note
    assert not unsupported.series and dict(unsupported.originals)[_RUN].c == 100.
    assert _compute(source, "coverage", population="object").series[0].y[:3] == (1., 0., 1.)
    omitted = _compute(source, "attribution_missed", objects=_entity("obj"))
    assert omitted.series[0].y[:3] == (0, 5000, 0) and "Stored assignments" in omitted.description


def test_seed_ci_and_pair_support_match_batch_without_merging_conditions_or_units(tmp_path):
    analysis = analyze_batch(*write_example_batch(tmp_path))
    source = analysis.source
    stats = ("mean", "ci", "band")
    selection = frozenset(s for s in source.info.scopes if s.condition == "baseline" and s.variant == "cycles-2")
    seed = _compute(source, "gospa", scopes=selection, weighting="seed_series",
                    mode="aggregate", statistics=stats)
    assert "2 s cycle · Baseline" in seed.description
    assert [s.label for s in seed.series] == ["Mean", "95% CI · Student", "P10–P90 · Spread"]
    assert _stat(seed).details == ("n=3/3", "n=3/3", "n=3/3", "n=2/3", "n=0/3")
    assert _stat(seed, "ci").low != _stat(seed, "band").low
    assert _stat(seed, "ci").low[-1] is None
    single = _compute(source, "gospa", scopes=frozenset({next(iter(selection))}), weighting="seed_series",
                      mode="aggregate", statistics=stats)
    assert "two or more" in single.note and all(s.kind != "ci" for s in single.series)
    for weighting, expected_rows in (("seed", analysis.variant_rows), ("paired", analysis.paired_rows)):
        results = _compute(source, "gospa", weighting=weighting, baseline="available-0.52",
                           mode="aggregate", statistics=stats)
        means = [s for s in results.series if s.kind == "mean"]
        assert len(means) == len([e for e in expected_rows if e["metric"] == "gospa"])
        for s in means:
            expected, = [e for e in expected_rows if e["metric"] == "gospa" and
                         f"{e['condition']} · {e['variant']}" == s.group]
            assert s.y[0] == expected["mean" if weighting == "seed" else "mean_difference"]
            ci, = (c for c in results.series if c.group == s.group and c.kind == "ci")
            assert (ci.low[0], ci.high[0]) == (expected["ci95_low"], expected["ci95_high"])
    flags = _compute(source, "availability", population="original", mode="individual", scopes=selection)
    assert flags.series[0].y == (0., 1., 0., 1., 0.)
    assert not _compute(source, "contributors", population="original", attributes=("ais_identity",)).series


def test_original_batch_does_not_require_csv_variants_or_times_to_be_sorted():
    second = replace(_RUN, variant="alternative")
    rows = [_row(t, gospa=t+offset, scope=scope)
            for t in (2, 1, 0) for scope, offset in ((_RUN, 10), (second, 20))]
    source = Archive(rows)
    data = _compute(source, "gospa", weighting="publication", statistics=("mean",))
    assert len(source.reads) == 1
    assert [line.y for line in data.series[:2]] == [(10, 11, 12), (20, 21, 22)]
    assert [line.y for line in data.series[2:]] == [(11, 11), (21, 21)]


def test_real_schema_three_reader_uses_ledger_and_keeps_source_bytes(tmp_path):
    frames = []
    for t, origin in ((10., 9.), (11., 10.25)):
        row = _row(t, ages=(1.,))
        track = replace(row.snapshot.tracks[0], last_kinematic_at=origin, position_aoi=t-origin)
        frame = replace(row.snapshot, tracks=(track,))
        frames.append(frame)
    reports = [ReportRecord(f"R{i}", "radar", "radar", origin, None, None, incorporated_at=stamp,
                            status="incorporated", association="confirmed_update", track_number="TR001",
                            execution_id=_RUN.execution)
               for i, (stamp, origin) in enumerate(((9.5, 9.), (10.5, 10.25)))]
    path = write_current_recording(tmp_path / "source.sqlite", ScenarioConfig(fusion_period=1.), frames, reports)
    original = path.read_bytes()
    with RecordingSource(path) as source:
        catalog = inventory((source,), None, WorkControl())
        assert len(catalog["tracks"]) == 1
        panel = _compute(source, start=10., end=11., evolution=True)
        assert "reconstructed" in panel.description
        curve, = (s for s in panel.series if "Reconstructed" in s.label)
        assert curve.x == (10., 10.5, 10.5, 11.) and curve.y == (1., 1.5, .25, .75)
        assert _stat(panel).x == (10., 11.) and _stat(panel).y == (1., .75)
        assert not panel.series[0].connect
    assert path.read_bytes() == original


def test_history_does_not_span_a_clock_gap_without_an_explicit_missing_row(tmp_path):
    frames = [_row(t, ages=(1.,)).snapshot for t in (10., 13.)]
    report = ReportRecord("R", "radar", "radar", 9., None, None, incorporated_at=9.5, status="incorporated",
                          association="confirmed_update", track_number="TR001", execution_id=_RUN.execution)
    path = write_current_recording(tmp_path / "gap.sqlite", ScenarioConfig(fusion_period=1.), frames, [report])
    with RecordingSource(path) as source:
        panel = _compute(source, evolution=True)
        assert "Missing publications" in panel.note
        assert not any("Reconstructed" in s.label for s in panel.series)
        assert _stat(panel).y == (1., None, 1.)
        assert panel.series[0].y == (1., None, 1.)
        assert "Missing publications" in _compute(source, evolution=True, end=12.).note


def test_paired_residuals_must_have_a_common_full_reference():
    second = replace(_RUN, variant="alternative")
    rows = [Publication(scope, 0., True, 0, (key,), (), ()) for scope, key in ((_RUN, "A"), (second, "B"))]
    source = Archive(rows, frozenset({Capability.PUBLICATIONS, Capability.ASSIGNMENTS}))
    panel = _compute(source, "false_count", weighting="paired", baseline=_RUN.variant)
    assert not panel.series and "same reference" in panel.note


def test_parameter_labels_keep_close_but_distinct_cuts():
    result = _compute(Archive([_row()]), "sensitivity", cutoffs=(100.00001, 100.00002))
    assert "100.00001" in result.series[0].label and "100.00002" in result.series[1].label


def test_language_switch_preserves_numeric_arrays_identifiers_and_full_percentile_precision():
    first = replace(_RUN, condition="Media", variant="Posición", execution="Intervalo")
    second = replace(first, seed=101)
    assert scope_label(first) == "Posición · Semilla 100 · Media"
    assert scope_label(first, "en") == "Posición · Seed 100 · Media"
    source = Archive([_row(scope=first), _row(scope=second)])
    data = _compute(source, language="es", attributes=("position", "eoir_classification"),
                    weighting="publication", statistics=("mean", "median", "band", "percentile"),
                    percentiles=(10.000001, 10.000002))
    changed = localize(data, "en-GB")
    assert data.description.startswith("Trazas") and changed.description.startswith("Confirmed tracks")
    assert any("Position · Seed 100" in s.label and s.label.endswith("Interval · Mean")
               for s in changed.series)
    assert any(s.label.endswith("P10,000001–P10,000002 · Dispersión") for s in data.series)
    assert any(s.label.endswith("P10.000001–P10.000002 · Spread") for s in changed.series)
    assert "Sin atributo" in data.series[0].details[0] and "No attribute" in changed.series[0].details[0]
    assert {s.label.split(" · ")[-1] for s in changed.series if s.kind == "percentile"} == {
        "P10.000001", "P10.000002"}
    for before, after in zip(data.series, changed.series, strict=True):
        assert before.key == after.key and before.group == after.group and before.style_key == after.style_key
        assert before.x is after.x and before.y is after.y and before.low is after.low and before.high is after.high
    assert localize(changed, "es-ES") == data and len(source.reads) == 1
    member = _compute(source, population="object", language="es", objects=_entity("A", scope=first))
    assert member.series[0].details == ("Sin pareja",)
    assert localize(member, "en").series[0].details == ("Unmatched",)
    issue = _compute(source, language="en", tracks=frozenset())
    assert localize(issue, "es").note.startswith("Selección vacía")


def test_instant_population_is_independent_of_visible_series_and_of_other_attributes():
    selection = frozenset(Entity(_RUN, "track", f"TR{i:03}") for i in range(1, 5))
    first = _row(30, ages=(0., None, 1.), positions=(0., 1., 2.))
    snapshot = first.snapshot
    candidate = replace(snapshot.tracks[2], confirmed=False, status="candidate")
    first = replace(first, confirmed=2, snapshot=replace(snapshot, tracks=(*snapshot.tracks[:2], candidate)))
    source = Archive([first, _row(31, ages=(8.5,)), Publication(_RUN, 32, False, None, None, None, ())])
    requested = dict(tracks=selection, attributes=("eoir_classification", "position"), statistics=("mean",))
    panel = _compute(source, mode="aggregate", **requested)
    single = _compute(Archive(source.rows), mode="aggregate", **dict(requested, attributes=("position",)))
    assert single.series[0].label == "Mean" and "Position" in single.description
    assert len(panel.series) == 2 and panel.series[0].details == ("n=1/2", "n=1/1", "n=—")
    assert [s.attribute for s in panel.series] == ["eoir_classification", "position"]
    assert all(s.scope == _RUN and s.entity is None for s in panel.series)
    first, second = panel.populations_at(30.)
    assert first.explicit and first.kind == "track" and first.attribute == "eoir_classification"
    assert (first.selected, first.present, first.eligible, first.contributors) == (4, 3, 2, 1)
    assert first.contributor_ids == ("TR001",) and panel.series[0].y[0] == 0.
    assert first.missing_ids == ("TR002",) and first.missing == 1
    assert first.excluded_ids == ("TR003",) and first.excluded == 1
    assert first.absent_ids == ("TR004",) and first.absent == 1
    assert second.contributors == 2 and second.missing == 0
    assert panel.populations_at(31)[0].absent == 3
    gap = panel.populations_at(32)[0]
    assert gap.selected == 4 and gap.present is gap.eligible is gap.contributors is gap.absent is None
    assert gap.reason == "missing_publication" and not panel.populations_at(31.001)
    assert localize(panel, "es").populations is panel.populations and len(source.reads) == 1
    for mode in ("individual", "both"):
        assert _compute(source, mode=mode, **requested).populations == panel.populations


def test_object_support_is_not_the_count_of_available_attributes_or_omitted_objects():
    source = Archive([_row()])
    selection = _entity("A") | _entity("B") | _entity("unknown")
    age = _compute(source, population="object", objects=selection).populations_at(0)[0]
    assert (age.selected, age.present, age.eligible, age.contributors) == (3, 2, 2, 1)
    assert age.unmatched_ids == ("A",) and age.absent_ids == ("unknown",) and age.missing == 0
    for metric in ("attribution", "omitted_count"):
        item = _compute(source, metric, objects=selection).populations_at(0)[0]
        assert item.contributors == 2 and item.contributor_ids == ("A", "B")
        assert item.unmatched_ids == ("A",) and item.missing is None and item.absent_ids == ("unknown",)
    coverage = _compute(source, "coverage", population="object", objects=selection).populations_at(0)[0]
    assert coverage.contributor_ids == ("B",) and coverage.unmatched_ids == ("A",)
    assert coverage.missing is None and coverage.eligible == 2
    assert _compute(source, "gospa").populations_at(0) == ()


def test_reference_belongs_to_the_actual_grid_tuple_and_is_never_an_attributed_or_subset_total():
    class OtherCut(Archive):
        def gospa_parameters(self, scope):
            return dict(c=75.25, p=2, alpha=2)

    source = OtherCut([_row()])
    grid = dict(cutoffs=(50., 75.25, 100.), language="es")
    panel = _compute(source, "sensitivity", **grid)
    assert [s.label for s in panel.series] == ["c=50 m", "c=75,25 m · Corte original", "c=100 m"]
    assert "p=2 · α=2" in panel.description and [s.reference for s in panel.series] == [False, True, False]
    assert panel.originals == ((_RUN, panel.series[1].parameters),)
    assert localize(panel, "en").series[1].label == "c=75.25 m · Original cutoff"
    changed = _compute(source, "sensitivity", alphas=(2., 1.), **grid)
    assert sum(s.reference for s in changed.series) == 1
    assert "α=" not in changed.description and all("α=" in s.label for s in changed.series)
    no_match = _compute(source, "sensitivity", cutoffs=(100.,))
    assert "Original cutoff c=75.25 m" in no_match.description and not no_match.series[0].reference
    subset = _compute(source, "subset", objects=_entity("B"), **grid)
    assert all(not s.reference for s in subset.series)
    assert "Reevaluación" in subset.description and "Recalculado" in panel.description


def test_real_variant_fields_override_key_hints_and_scoped_selectors_keep_full_identity():
    run = replace(_RUN, condition="baseline", variant="available-0.52", policy="available")
    same = replace(run, execution="execution-2")
    cycle = replace(run, variant="long-cycle", policy="reference")
    scopes = (run, same, cycle)
    meta = {s: dict(policy=s.policy, group_wait=.34567, cycle_period=7.5) for s in scopes}
    names = variant_labels(scopes, metadata=meta)
    assert names == {"available-0.52": "Grupos disponibles · 0,34567 s", "long-cycle": "Ciclo de 7,5 s"}
    assert dimension_label("condition", "radar-noise-x1.5") == "Ruido radar ×1,5"
    assert dimension_label("condition", "mixed-North") == "mixed-North"
    assert dimension_label("variant", "cycles-1") == "Ciclo de 1 s"
    assert dimension_label("variant", "immediate") == "Inmediato"
    assert scope_label(run) == "Grupos disponibles · 0,52 s · Semilla 100 · Condición base"
    short = scope_labels(scopes, compact=True, metadata=meta)
    assert len(set(short.values())) == 3 and short[cycle] == "Ciclo de 7,5 s"
    choices = scope_choices(scopes, metadata=meta)
    assert [choice.key for choice in choices] == list(scopes)
    assert choices[0].identifier == run.execution and choices[1].label != choices[0].label
    assert choices[0].localized("en-GB").label.startswith("Available groups · 0.34567 s · Seed 100")
    assert choices[0].localized("en").localized("es") == choices[0]


def test_batch_object_names_are_local_to_validated_run_and_never_change_membership(tmp_path):
    series, summary = write_example_batch(tmp_path)
    payload = json.loads(summary.read_text(encoding="utf-8"))
    for run in payload["runs"]:
        vessels = [dict(truth_id="boat", display_name=f"Bote {run['seed']}"),
                   dict(truth_id="never-seen", display_name="No publicado")]
        run["configuration"] = dict(vessels=vessels)
    summary.write_text(json.dumps(payload), encoding="utf-8")
    source = analyze_batch(series, summary).source
    selected = frozenset(s for s in source.info.scopes if s.condition == "baseline" and s.variant == "cycles-2")
    objects = inventory((source,), selected, WorkControl())["objects"]
    assert len(objects) == 3 and {item.label for item in objects} == {"Bote 6017", "Bote 6018", "Bote 6019"}
    assert all(item.identifier == "boat" and item.key.identifier == "boat" for item in objects)
    assert all("2 s cycle" in item.localized("en").group for item in objects)
    coverage = _compute(source, "coverage", population="object", scopes=selected, start=0, end=0)
    for pop in coverage.populations_at(0):
        assert pop.contributors == 1 and pop.missing is None and pop.unmatched == 0
        assert coverage.member_label(pop.scope, "object", "boat") == f"Bote {pop.scope.seed}"
    summary.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        inventory((source,), selected, WorkControl())


def test_large_selection_single_scan_no_reduction_prior_to_stats_and_cancel_before_commit():
    size = 1501
    source = Archive([_row(0, ages=range(size), positions=range(size))])
    data = _compute(source, attributes=("eoir_classification",))
    assert len(source.reads) == 1 and len(data.series) == size + 2
    assert _stat(data).y == (750.,) and _stat(data).details == ("n=1501/1501",)
    assert len(inventory((source,), None, WorkControl())["tracks"]) == size
    control = WorkControl(lambda n, total, stage: control.cancel() if n >= 512 else None)
    with pytest.raises(CancelledError):
        compute((source,), StudySpec("aoi"), "en", control)
    with pytest.raises(CancelledError):
        inventory((source,), None, control)


def test_late_revision_failure_and_localised_empty_selection_do_not_return_partial_data():
    class Changed(Archive):
        def publications(self, query=Query(), *, control):
            yield from super().publications(query, control=control)
            raise ValueError("revision changed")

    for read in (lambda source: _compute(source), lambda source: inventory((source,), None, WorkControl())):
        with pytest.raises(ValueError, match="revision"):
            read(Changed([_row()]))
    missing = _compute(Archive([_row()]), tracks=frozenset(), language="es")
    assert "Selección vacía" in missing.note
