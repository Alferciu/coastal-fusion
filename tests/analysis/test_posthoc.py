"""Cross-layer oracles. All tracks and references here are controlled input data."""

from concurrent.futures import CancelledError
from dataclasses import asdict, replace
import json
from math import sqrt
from types import SimpleNamespace

import pytest

from coastal_fusion.analysis_alignment import AlignedSource, capture_signature
from coastal_fusion.analysis_contracts import Capability, Entity, Publication, Query, Scope, SourceInfo, WorkControl
from coastal_fusion.aoi_history import AoIIncorporation
from coastal_fusion.batch_statistics import analyze_batch
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.posthoc import (
    ObjectSelection, attribute, cohort_at, cohorts, parameter_grid, recorded_parameters, sensitivity,
)
from coastal_fusion.posthoc_gospa import GospaParameters
from coastal_fusion.posthoc_history import correspondence_events, track_evolution
from coastal_fusion.posthoc_series import age_at, observations, original_observations
from coastal_fusion.posthoc_statistics import summarize
from coastal_fusion.recording_source import RecordingSource
from tests.batch_statistics_factory import write_example_batch
from tests.recording_factory import write_current_recording

SCOPE = Scope("recording", "case", "standard", 1, "v", "available", "execution")
DEFAULT = GospaParameters()
MATCHES = (("B", "TR002"),)
OBJECT_A = Entity(SCOPE, "object", "A")


def publication(stamp=10., *, refs=((0, 0), (300, 0)), tracks=((101, 0), (300, 0)),
                matches=MATCHES, values=()):
    truth = tuple(TruthPoint(chr(65+i), stamp, (x, 99., y, -10.), "unknown", "", SCOPE.execution)
                  for i, (x, y) in enumerate(refs))
    snapshots = tuple(TrackSnapshot(f"TR{i:03}", True, "lost" if i == 1 else "confirmed", stamp,
                                    (x, 0., y, 0.), ((1., 0., 0., 0.),)*4, stamp, stamp-i, 3, (), float(i),
                                    predicted=i == 1) for i, (x,y) in enumerate(tracks, 1))
    metrics = MetricPoint(stamp, None, None, None, None, len(refs), len(tracks), 0)
    snapshot = Snapshot(stamp, snapshots, truth, metrics, None, SCOPE.execution)
    return Publication(SCOPE, stamp, True, len(tracks), tuple(p.truth_id for p in truth), matches,
                       values, snapshot, truth)


def test_reassign_only_retained_population_and_preserve_ages():
    row = publication(values=(("gospa", 100.), ("missed", 5000.), ("false", 5000.), ("localisation", 0.)))
    item = cohort_at(row)
    selection = ObjectSelection({OBJECT_A})
    costs = attribute(item, selection)
    assert costs.objects[0].cost == costs.objects[0].missed == costs.false == 5000
    assert costs.residual_ids == ("TR001",)
    original, changed = sensitivity(item, parameter_grid(cutoffs=(100, 150)), selection=selection)
    assert original.original_references == original.original_estimates == 2
    assert original.references == ("A",) and original.estimates == original.residual_ids == ("TR001",)
    assert original.total == 100 and original.changes == ()
    assert original.omitted_ids == ("A",) and original.false_ids == ("TR001",)
    assert changed.total == 101 and changed.changes == (("A", None, "TR001"),)
    assert changed.matched_fraction == 1 and changed.result.missed == changed.result.false == 0
    assert changed.method != costs.method
    assert changed.original_total == 100 and dict(changed.method.parameters)["cohort_c"] == "100.0"
    assert row.matches == item.row.matches == MATCHES
    age = age_at(item, kind="object")
    assert age.mean == 2 and age.unmatched == 1 and age.eligible == 2 and age.coverage == .5
    assert dict(age.method.parameters)["origin"] == "stored"
    assert json.dumps(asdict(changed), allow_nan=False)


def test_stored_tie_is_authoritative_even_when_reoptimisation_changes_components():
    row = publication(refs=((0, 0), (3, 0)), tracks=((0, 0), (0, 4)),
                      matches=(("B","TR001"), ("A","TR002")),
                      values=(("gospa", 5.), ("localisation", 25.), ("missed", 0.), ("false", 0.)))
    item = cohort_at(row, GospaParameters(5))
    assert item.row is row and item.full.matches == row.matches
    assert [cost.cost for cost in attribute(item).objects] == [16,9]
    assert [v.track.identifier for v in age_at(item, kind="object").members] == ["TR002","TR001"]
    result, = sensitivity(item, (item.parameters,))
    assert result.total == 5
    assert result.changes == tuple((k, dict(row.matches)[k], dict(result.result.matches).get(k))
                                   for k in row.truth_ids if dict(row.matches)[k]!=dict(result.result.matches).get(k))
    recomputed = cohort_at(replace(row, matches=None), item.parameters)
    assert recomputed.origin == "reconstructed" and recomputed.full.total == 5


def test_empty_at_t_is_different_from_no_request_and_from_missing_reference():
    item = cohort_at(publication())
    all_ids = {OBJECT_A, Entity(SCOPE, "object", "B")}
    for selection in (ObjectSelection(all_ids, exclude=True),
                      ObjectSelection({Entity(SCOPE,"object","absent")})):
        result, = sensitivity(item, (DEFAULT,), selection=selection)
        assert result.references == () and result.total == sqrt(5000) and result.matched_fraction is None
        assert result.false_ids == ("TR001",) and not result.omitted_ids
    full, = sensitivity(item, (DEFAULT,), selection=ObjectSelection(all_ids))
    assert full.total == item.full.total
    with pytest.raises(ValueError):
        ObjectSelection(set())
    with pytest.raises(ValueError):
        attribute(item, ObjectSelection({replace(OBJECT_A, scope=replace(SCOPE, seed=2))}))
    with pytest.raises(ValueError):
        ObjectSelection({Entity(SCOPE,"track","TR001")})
    empty = cohort_at(publication(refs=(), tracks=(), matches=()))
    assert empty.full.total == 0 and attribute(empty).false == 0
    for gap, reason in [(Publication(SCOPE,0.,False,None,(),None,()), "no_publication"),
                        (Publication(SCOPE,1.,True,0,None,None,()), "no_reference")]:
        missing = cohort_at(gap)
        point, = sensitivity(missing, (DEFAULT,))
        assert attribute(missing).false is None and point.total is None and point.reason == reason


def test_csv_omissions_and_alpha_only_no_fabricated_positions_or_ids():
    row = Publication(SCOPE, 1., True, 1, ("A","B"), MATCHES, (("gospa", sqrt(5025)),))
    item = cohort_at(row)
    costs = attribute(item)
    assert costs.objects[0].cost == 5000 and costs.objects[1].cost is None
    assert costs.residual_ids is None and costs.residual_count == 0 and costs.false == 0
    values = tuple(sensitivity(item,parameter_grid(alphas=(2,1.5,1))))
    assert values[0].total == sqrt(5025) and values[2].total == pytest.approx(sqrt(10025))
    assert values[2].cardinality == 10000 and values[2].result is None
    assert age_at(item,kind="object").coverage == .5 and age_at(item,kind="object").available is None
    no_pairs = cohort_at(replace(row,matches=None))
    assert attribute(no_pairs).reason == "no_assignment"
    assert next(sensitivity(no_pairs, (GospaParameters(alpha=1),))).total == values[2].total
    for cfg in [GospaParameters(50), GospaParameters(p=1.5)]:
        with pytest.raises(ValueError,match="positions"):
            list(sensitivity(item,(DEFAULT,cfg)))
    with pytest.raises(ValueError, match="positions"):
        list(sensitivity(item,(DEFAULT,),selection=ObjectSelection({OBJECT_A})))


def test_nonoptimal_incompatible_or_incomplete_data_are_rejected():
    with pytest.raises(ValueError, match="assignment"):
        cohort_at(publication(refs=((0,0),(2,0)),tracks=((0,0),(2,0)),
                              matches=(("A","TR002"),("B","TR001"))))
    with pytest.raises(ValueError, match="total"):
        cohort_at(publication(values=(("gospa",99.),)))
    with pytest.raises(ValueError, match="missed"):
        cohort_at(publication(values=(("missed",1.),)))
    with pytest.raises(ValueError):
        cohort_at(replace(publication(),confirmed=3))
    with pytest.raises(ValueError):
        cohort_at(publication(), GospaParameters(alpha=1))
    with pytest.raises(ValueError):
        recorded_parameters({"c_m":100, "p":2, "alpha":3})
    for grid in [(), (DEFAULT,DEFAULT), (1,)]:
        with pytest.raises(ValueError):
            tuple(sensitivity(cohort_at(publication()),grid))


def test_grid_and_projections_keep_populations_units_p_order_and_missing_values_separate():
    item = cohort_at(publication())
    grid = parameter_grid(cutoffs=(75,125),orders=(1,2.5),alphas=(2,1))
    points = tuple(sensitivity(item,grid))
    assert len(points)==8
    totals = summarize(observations(points,"total"))
    assert len(totals)==8 and all(s.unit=="m" and s.n==1 for s in totals)
    assert points[1].matched_fraction is None and points[1].omitted_ids is None
    assert points[1].changes is None and points[1].false_ids is None
    with pytest.raises(ValueError):
        list(observations(points, "localisation"))
    assert [r.unit for r in observations(points[::2],"missed")] == ["m","m^2.5"]*2
    costs = attribute(item)
    assert len(summarize(observations([costs], "cost"), by_entity=True))==2
    assert next(observations([costs],"residual_count")).unit == "count"
    assert next(observations([costs],"false")).value == 5000
    point = age_at(item,kind="object")
    assert next(observations([point],"availability")).value == .5
    assert next(observations([point],"unmatched")).value == 1
    summary, = summarize(observations([point],"age"),weighting="instant")
    assert (summary.mean,summary.n,summary.potential)==(2,1,2)
    assert next(observations([point],"mean")).value == summary.mean
    control = WorkControl()
    control.cancel()
    with pytest.raises(CancelledError):
        tuple(sensitivity(item,grid,control=control))
    with pytest.raises(CancelledError):
        tuple(observations(points,"total",control=control))


def test_sqlite_only_reconstructs_pairs_and_never_uses_candidates(tmp_path):
    row = publication(matches=None)
    candidate = replace(row.snapshot.tracks[0],number="TR003",confirmed=False,status="candidate",state=(0.,)*4)
    metrics = MetricPoint(row.time,100.,0.,5000.,5000.,2,2,1)
    frame = replace(row.snapshot,metrics=metrics,tracks=(*row.snapshot.tracks,candidate))
    db = write_current_recording(tmp_path / "recording.sqlite",ScenarioConfig(),(frame,))
    original = db.read_bytes()
    with RecordingSource(db) as source:
        item, = cohorts(source)
        assert item.row.matches == MATCHES and item.origin == "reconstructed"
        assert item.full.estimate_count==2 and item.parameters == DEFAULT
        assert age_at(item).eligible == 2
        assert next(source.publications()).matches is None
        assert list(cohorts(source,Query(frozenset()))) == []
    assert db.read_bytes() == original


def test_strict_acquisition_alignment_and_stable_grid_methods(tmp_path):
    series, summary = write_example_batch(tmp_path)
    data = json.loads(summary.read_text(encoding="utf-8"))
    run = data["runs"][0]
    run.update(capture={k:"a"*64 for k in ("frame_digest","clock_digest","reference_digest")},
               configuration={"origin":1})
    variant = run["variants"][0]
    variant["configuration"]={"fusion_period":1}
    summary.write_text(json.dumps(data),encoding="utf-8")
    batch = analyze_batch(series,summary).source
    key = batch.info.scopes[0]
    assert batch.capture_signature(key) == capture_signature(run["capture"], {"origin":1.0}, variant)
    stamp = replace(key, source="sqlite", condition=None, execution=SCOPE.execution)
    info = SourceInfo("sqlite",stamp.source,"version",(stamp,),
                      frozenset({Capability.TRACK_STATES,Capability.REFERENCE_STATES}), ())
    meta = dict(campaign_capture=run["capture"],campaign_variant=variant,campaign_configuration=run["configuration"])
    row = publication()
    saved = replace(row, scope=key, snapshot=None, reference=None)
    gap = Publication(key,11.,False,None,(),None,())
    sqlite_rows = [replace(row,scope=stamp,matches=None),replace(gap,scope=stamp)]
    csv_rows = [gap,saved]
    batch.publications = lambda *a,**kw:iter(csv_rows)
    recording = SimpleNamespace(reader=SimpleNamespace(metadata=meta),info=info,
                                publications=lambda *a,**kw: iter(sqlite_rows))
    source = AlignedSource(recording,batch,key)
    assert source.info.parents == ("sqlite",key.source)
    assert source.scope.condition==key.condition and source.scope.execution==SCOPE.execution
    items = list(cohorts(source))
    assert items[0].origin=="stored" and items[0].row.matches==MATCHES
    points = [next(sensitivity(x,(DEFAULT,))) for x in items]
    summary, = summarize(observations(points,"total"))
    assert (summary.n,summary.potential,summary.mean)==(1,2,100)
    for wrong in [[], [saved], [saved,saved], [replace(saved,values=(("gospa",1.),)),gap],
                  [replace(saved,matches=(("A","TR999"),)),gap]]:
        csv_rows[:] = wrong
        with pytest.raises(ValueError):
            list(source.publications())
    meta["campaign_capture"]["clock_digest"]="b"*64
    with pytest.raises(ValueError,match="acquisition"):
        AlignedSource(recording,batch,key)
    with pytest.raises(ValueError):
        AlignedSource(recording,batch,replace(key,condition="unknown"))


def test_sparse_publications_and_contradictory_csv_aggregates():
    row = Publication(SCOPE, 1., True, 1, ("A",), (), (("gospa",0.),("missed",5000.),("false",5000.)))
    with pytest.raises(ValueError,match="total"):
        cohort_at(row)
    with pytest.raises(ValueError,match="localisation"):
        cohort_at(replace(row,values=(("localisation",1.),)))
    sparse = cohort_at(replace(row,confirmed=None,values=()))
    assert attribute(sparse).objects[0].cost == 5000 and attribute(sparse).false is None
    assert next(sensitivity(sparse,(DEFAULT,))).reason == "no_cardinality"
    no_pairs = cohort_at(replace(row,matches=None,values=(("gospa",0.),)),capabilities={Capability.ASSIGNMENTS})
    assert attribute(no_pairs).reason == "no_assignment"
    assert next(sensitivity(no_pairs,(DEFAULT,))).total == 0
    work = WorkControl(lambda n, total, stage: work.cancel() if n == total else None)
    with pytest.raises(CancelledError):
        list(sensitivity(cohort_at(publication()),(DEFAULT,),control=work))


def test_recorded_columns_and_portable_rows_preserve_missing_reasons_and_contributors(tmp_path):
    source = analyze_batch(*write_example_batch(tmp_path)).source
    fields = ("gospa", "aoi_position_s", "availability_position")
    selected = Query(frozenset({source.info.scopes[0]}))
    rows = list(original_observations(source, fields, selected))
    assert len(rows) == 15 and rows[-3].missing_reason == "no_reference"
    assert [r.value for r in rows] == [dict(row.values)[k] for row in source.publications(selected) for k in fields]
    with pytest.raises(ValueError):
        list(original_observations(source, ["unknown"], selected))
    point = age_at(cohort_at(publication()),kind="object")
    first, second = observations([point],"age")
    assert first.reference_ids is second.reference_ids and first.missing_reason == "unmatched"
    assert second.contributors[0].identifier == "TR002" and not second.missing_reason
    assert json.loads(json.dumps(second.record(),allow_nan=False))["reference_ids"] == ["A","B"]


def test_discrete_transitions_never_infer_identity_across_a_gap():
    items = []
    for t, number in enumerate(("T","T",None,None,"T","V",None,"W",None,"W")):
        pairs = (("A",number),) if number else ()
        row = Publication(SCOPE,t,True,int(bool(number)),("A",),pairs,())
        if t==8:
            row = Publication(SCOPE,t,False,None,("A",),None,())
        items.append(cohort_at(row))
    actual = [(e.time,e.event,e.previous_track,e.track) for e in correspondence_events(items,period=1)]
    assert actual == [(0,"start",None,"T"), (2,"omitted","T",None), (4,"return","T","T"),
                      (5,"change","T","V"), (6,"omitted","V",None), (7,"return_changed","V","W"),
                      (9,"start",None,"W")]
    assert [v.event for v in correspondence_events([items[0],items[5]],period=1)] == ["start","start"]
    with pytest.raises(ValueError):
        list(correspondence_events(reversed(items),period=1))


def test_track_evolution_filters_once_and_keeps_real_vertical_jumps_and_removals():
    track = Entity(SCOPE,"track","TR001")
    ledger = [AoIIncorporation(9.5,"TR001",(("last_kinematic_at",9.),),True),
              AoIIncorporation(10.2,"TR002",(("last_kinematic_at",9.9),),True),
              AoIIncorporation(10.5,"TR001",(("last_kinematic_at",10.25),),True)]
    args = dict(incorporations=ledger,boundaries=[(11.,"TR001")],end_time=12.,entities=(track,))
    result = track_evolution(SCOPE,[publication()],**args)
    position, = [v for v in result.curves if v.attribute=="position"]
    assert (10.5,1.5) in position.knots and (10.5,.25) in position.knots
    assert 10.2 not in position.incorporations and (11.,None) in position.knots
    assert all(age is None for stamp, age in position.knots if stamp > 11)
    assert json.dumps(asdict(result),allow_nan=False)
    with pytest.raises(ValueError):
        track_evolution(SCOPE,[publication()],**dict(args,entities=[OBJECT_A]))
    with pytest.raises(ValueError):
        track_evolution(SCOPE,[publication()],**dict(args,incorporations=[]))
    with pytest.raises(ValueError):
        track_evolution(SCOPE,[publication()],**dict(args,entities=None,include_candidate=True))
