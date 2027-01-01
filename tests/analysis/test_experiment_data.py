"""Public API with no tracker, campaign execution or experimental inputs."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from math import sqrt
from statistics import mean, stdev
from types import SimpleNamespace

import pytest

from coastal_fusion.analysis_contracts import Capability, SourceInfo, WorkControl
from coastal_fusion.batch_statistics import analyze_batch, open_batch_source
from coastal_fusion.experiment_cache import cache_directory, cache_size, clear_cache
from coastal_fusion.experiment_data import ExperimentSpec, Interval, compute, describe, inventory
from coastal_fusion.experiment_statistics import statistics
from tests.analysis.test_posthoc import publication
from tests.analysis.test_posthoc_aoi import _row, _track
from tests.batch_statistics_factory import write_example_batch


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("COASTAL_FUSION_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def batch(tmp_path):
    return open_batch_source(*write_example_batch(tmp_path / "input", include_immediate=True))


def fake(*rows):
    scope = rows[0].scope
    return SimpleNamespace(
        info=SourceInfo("snapshot", scope.source, "test", (scope,), frozenset(Capability), ()),
        metadata=lambda _: {}, sensor_kinds={}, check_revision=lambda: None,
        gospa_parameters=lambda _: dict(c=100, p=2, alpha=2),
        publications=lambda query, control: (row for row in rows if query.accepts(row.scope, row.time)))


def scopes(batch, *variants):
    return tuple(s for s in batch.info.scopes if s.condition == "baseline" and s.variant in variants)


def test_select_scopes_interval_roundtrip_and_denominators(batch):
    assert inventory((batch,)).objects == ("boat",)
    assert inventory((batch,)).tracks == ()
    spec = ExperimentSpec(scopes(batch, "cycles-1"), intervals=(
        Interval("a",0,2), Interval("b",1,3), Interval("c",4,9), Interval("d",8,8)))
    assert ExperimentSpec.from_dict(json.loads(json.dumps(spec.to_dict()))) == spec
    result = compute((batch,), spec)
    assert [r["n"] for r in result.rows] == [3,3,0,0]
    assert [r["eligible"] for r in result.rows] == [9,9,3,0]
    assert [r["samples"] for r in result.rows] == [9,9,0,0]
    assert result.rows[2]["potential"] == 3 and result.rows[2]["mean"] is None
    joined = compute((batch,), replace(spec, union=True))
    row, = joined.rows
    assert (row["mean"],row["samples"],row["n"]) == (28,12,3)
    assert [s["potential"] for s in joined.samples] == [5,5,5]
    assert result.warnings and describe(result.warnings[0], "es") != describe(result.warnings[0], "en")


def test_temporal_and_observations_have_distinct_weights(batch):
    scope = scopes(batch,"cycles-2")
    signals = compute((batch,), ExperimentSpec(scope, weighting="seed_series"))
    assert [r["n"] for r in signals.rows] == [3,3,3,2,0]
    assert all(r["potential"] == 3 for r in signals.rows)
    seeds, = compute((batch,), ExperimentSpec(scope)).rows
    pubs, = compute((batch,), ExperimentSpec(scope, weighting="publication")).rows
    assert seeds["n"] == 3 and pubs["n"] == 11 and pubs["ci_low"] is None
    assert seeds["mean"] != pubs["mean"]
    assert pubs["missing"] == 4


def test_arbitrary_baseline_and_common_valid_times_only(batch):
    q = ExperimentSpec(scopes(batch,"cycles-1","available-0.52"), baseline="cycles-1",
                       metrics=("gospa","aoi_position_s"), confidence=.9)
    result = compute((batch,), q)
    gospa, age = result.rows
    assert gospa["mean"] == -2 and gospa["std"] == 1.5
    assert gospa["ci_high"] == pytest.approx(-2+2.919985580355516*1.5/sqrt(3))
    assert age["samples"] == 3 and age["mean"] == -2
    assert [x["samples"] for x in result.samples if x["metric"]=="aoi_position_s"] == [1,1,1]
    assert all(r["baseline_source"] == batch.info.fingerprint for r in result.samples)
    assert all(r["support_sha256"] is not None for r in result.samples)
    rel = compute((batch,),replace(q,relative=True))
    assert rel.rows[1]["unit"]=="fraction"
    assert rel.rows[1]["mean"] == pytest.approx(mean([-2/4,-2/5,-2/6]))


def test_incomplete_pairs_and_zero_reference(batch):
    selected = tuple(k for k in scopes(batch,"cycles-1","cycles-2")
                     if not (k.seed==6019 and k.variant=="cycles-1"))
    q = ExperimentSpec(selected,baseline="cycles-1")
    pair = compute((batch,),q)
    assert pair.rows[0]["n_seeds"] == 2 and pair.excluded[0]["seed"] == 6019
    zero = compute((batch,),replace(q,metrics=("missed",)))
    assert zero.rows[0]["mean"] == 0 and zero.rows[0]["ci_low"] == 0
    relative = compute((batch,),replace(q,metrics=("missed",),relative=True))
    assert relative.rows[0]["mean"] is None and relative.rows[0]["n"] == 0
    assert any("undefined" in warning for warning in relative.warnings)


def test_cross_batch_seed_is_not_an_acquisition(tmp_path,batch):
    other = open_batch_source(*write_example_batch(tmp_path / "other"))
    selected = scopes(batch,"immediate") + scopes(other,"cycles-1")
    with pytest.raises(ValueError,match="compatible pair"):
        compute((batch,other), ExperimentSpec(selected,baseline="immediate"))


def test_quartiles_outliers_sample_singleton_and_empty():
    q=ExperimentSpec(percentiles=(0.,12.5,50.,100.))
    values=[1.,2.,3.,4.,100.]
    r=statistics(values,q,True)
    assert (r["q1"],r["q3"],r["median"],r["iqr"])==(2.,4.,3.,2.)
    assert (r["whisker_low"],r["whisker_high"],r["outliers"])==(1,4,1)
    assert r["percentiles"] == (1.,1.5,3.,100.)
    assert r["std"]==stdev(values)
    assert r["se"]==stdev(values)/sqrt(5)
    assert r["variance"]==pytest.approx(stdev(values)**2)
    for singleton in ([],[0.]):
        info=statistics(singleton,q,True)
        assert info["ci_low"] is info["ci_high"] is info["std"] is info["se"] is None
        assert info["n"] == len(singleton)


@pytest.mark.parametrize("weighting,expected,n",[
    ("observation",13/3,3),("life",5.5,2),("publication",4.,2),("execution",4.,1),("seed",4.,1)])
def test_age_granularity(weighting,expected,n):
    source=fake(_row(10.,_track("A",10.,1.),_track("B",10.,9.)),_row(11.,_track("A",11.,3.)))
    q=ExperimentSpec(metrics=("aoi_position_s",),population="track",weighting=weighting)
    row,=compute((source,),q).rows
    assert (row["mean"],row["n"])==(expected,n)


def test_object_cost_share_and_fixed_subset():
    source=fake(publication(10.),publication(11.))
    a=ExperimentSpec(mode="attribution",entities=("A",),metrics=(
        "eligible","matched","unmatched","cost","missed","false","cost_share","coverage"))
    results={r["metric"]:r["mean"] for r in compute((source,),a).rows}
    assert results == dict(eligible=2,matched=0,unmatched=2,cost=5000,missed=5000,false=5000,
                           cost_share=.5,coverage=0)
    q=ExperimentSpec(mode="subset",entities=("A",),exclude=False,cutoffs=(100.,150.))
    assert [r["mean"] for r in compute((source,),q).rows]==[100.,101.]
    q=replace(q, mode="sensitivity", entities=(), orders=(1.,2.), alphas=(1.,2.))
    rows=compute((source,),q).rows
    assert len(rows)==8 and all(r["unit"]=="m" for r in rows)


def test_object_groups_availability_and_global_residual():
    source=fake(publication())
    q=ExperimentSpec(population="object",group_by=("object",),metrics=("aoi_position_s","availability_position"))
    data={(r["object"],r["metric"]):r["mean"] for r in compute((source,),q).rows}
    assert data == {("A","aoi_position_s"):None,("B","aoi_position_s"):2,
                    ("A","availability_position"):0,("B","availability_position"):1}
    with pytest.raises(ValueError,match="residual"):
        compute((source,),replace(q,mode="attribution",metrics=("false",)))


@pytest.mark.parametrize("kwargs,message",[
    ({"mode":"sensitivity","cutoffs":(50.,75.)},"positions"),
    ({"mode":"subset","entities":("boat",)},"positions"),
    ({"mode":"attribution","metrics":("localisation",)},"positions"),
    ({"population":"object","metrics":("aoi_position_s",)},"Individual ages"),
    ({"baseline":"missing"},"reference"),
    ({"scopes":()},"existing runs"),
    ({"mode":"sensitivity","alphas":(1.,),"metrics":("false",)},"alpha"),
    ({"group_by":("condition",)},"Each seed"),
    ({"weighting":"observation"},"individual"),
])
def test_unavailable_never_silently_approximates(batch,kwargs,message):
    with pytest.raises(ValueError,match=message) as error:
        compute((batch,),ExperimentSpec(**kwargs))
    assert describe(error.value) != str(error.value)


def test_index_recovery_cached_selection_integrity_and_cleaning(tmp_path):
    files=write_example_batch(tmp_path/"original")
    before=[p.read_bytes() for p in files]
    first=analyze_batch(*files)
    cache_file,=cache_directory().glob("batch-*.cfi")
    assert cache_size()==cache_file.stat().st_size
    cache_file.write_bytes(cache_file.read_bytes()[:-20])
    assert analyze_batch(*files)==first
    source=open_batch_source(*files)
    q=ExperimentSpec(scopes(source,"cycles-2"),weighting="seed_series")
    result=compute((source,),q)
    cached=compute((source,),ExperimentSpec.from_dict(q.to_dict()))
    assert cached.rows==result.rows and tuple(cached.samples)==tuple(result.samples)
    derived,=cache_directory().glob("derived-*.cfi")
    data=bytearray(derived.read_bytes())
    data[len(data)//2]^=1
    derived.write_bytes(data)
    assert compute((source,),q).rows==result.rows
    for changed in [replace(q,confidence=.8),replace(q,weighting="publication"),
                    replace(q,intervals=(Interval("partial",1.,2.),))]:
        compute((source,),changed)
    assert len(list(cache_directory().glob("derived-*.cfi")))==4
    other=cache_directory()/("derived-"+"a"*64+".cfi")
    other.write_bytes(b"not an index")
    assert clear_cache()>0
    assert other.read_bytes()==b"not an index"
    assert [p.read_bytes() for p in files]==before
    assert compute((source,),q).rows==result.rows


def test_cancel_before_completing_does_not_leave_partial_cache(batch):
    control=WorkControl(lambda *a: control.cancel() if a[-1]=="statistics" else None)
    with pytest.raises(CancelledError):
        compute((batch,),ExperimentSpec(),control)
    assert not list(cache_directory().glob("derived-*"))
    assert not list(cache_directory().glob("*.part"))


def test_modified_original_blocks_cached_answer(batch):
    q=ExperimentSpec()
    compute((batch,),q)
    series,_=batch._paths
    series.write_bytes(series.read_bytes()+b"\n")
    with pytest.raises(ValueError,match="changed"):
        compute((batch,),q)
    with pytest.raises(ValueError,match="hash"):
        open_batch_source(*batch._paths)


def test_missing_one_of_many_contrasts(batch):
    selected = tuple(k for k in scopes(batch,"cycles-1","cycles-2","immediate")
                     if not (k.seed==6019 and k.variant=="cycles-1"))
    result = compute((batch,), ExperimentSpec(selected, baseline="immediate"))
    assert {row["variant"]:row["n"] for row in result.rows} == {"cycles-1":2, "cycles-2":3}
    absent, = result.excluded
    assert absent["seed"]==6019 and absent["variant"]=="cycles-1" and absent["execution"] is None


@pytest.mark.parametrize("kind",["publication","seed_series"])
def test_packed_time_and_pair_columns_roundtrip(batch,kind):
    selected = scopes(batch,"cycles-1","cycles-2")
    spec = ExperimentSpec(selected, weighting=kind, baseline="cycles-1" if kind=="seed_series" else None)
    original = compute((batch,),spec)
    restored = compute((batch,),spec)
    assert tuple(original.samples)==tuple(restored.samples)
    assert {s["support_start"] for s in restored.samples}==set(range(5))
    for item in restored.samples:
        assert item["support_start"]==item["support_end"]
        if kind=="seed_series" and item["value"] is not None:
            assert item["variant_value"] - item["baseline_value"] == item["value"]


def test_absent_object_is_not_a_zero_cost_share():
    source = fake(publication(10.,values=(("gospa",100.),("localisation",0.),("missed",5000.),("false",5000.))))
    spec = ExperimentSpec(mode="attribution",entities=("never present",),metrics=("cost_share","missed_share"))
    assert all(r["n"]==0 and r["mean"] is None for r in compute((source,),spec).rows)
