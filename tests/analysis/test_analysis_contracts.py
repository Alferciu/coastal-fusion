from concurrent.futures import CancelledError
from dataclasses import replace
from hashlib import sha256
from statistics import fmean

import pytest

from coastal_fusion.analysis_contracts import (
    Capability, Entity, Method, Publication, Query, Scope, SourceInfo, WorkControl, file_sha256,
)


def test_same_local_id_in_different_runs_is_distinct():
    scope = Scope("a", "case", "base", 10, "v", "available", "one")
    identifiers = {Entity(replace(scope, seed=seed), "track", "TR001") for seed in range(1500)}
    assert len(identifiers) == 1500
    for changes in (dict(source="b"), dict(variant="x"), dict(condition="b"), dict(execution="two")):
        assert Entity(replace(scope, **changes), "track", "TR001") not in identifiers
    assert Entity(scope, "object", "TR001") not in identifiers
    assert Query(start=0, end=0).accepts(scope, 0)
    assert not Query(frozenset()).accepts(scope, 0)
    with pytest.raises(ValueError):
        Query(start=2, end=1)
    with pytest.raises(ValueError):
        Query(start=float("nan"))


def test_absences_and_empty_populations_are_not_interchangeable():
    row = Publication(Scope("one"), 0, True, 0, (), (), (("gospa", 0.),), reference=())
    no_reference = replace(row, truth_ids=None, matches=None, values=(("gospa", None),), reference=None)
    no_publication = replace(no_reference, published=False, confirmed=None)
    assert len({row, no_reference, no_publication}) == 3
    with pytest.raises(ValueError):
        replace(row, published=False)
    with pytest.raises(ValueError):
        replace(no_reference, matches=())
    with pytest.raises(ValueError):
        replace(row, values=(("gospa", float("inf")),))


def test_weighting_fixture_distinguishes_three_populations():
    # A and B have values at t0. Only A contributes at t1.
    a, b = [1., 3.], [9., None]
    assert fmean([*a, b[0]]) == pytest.approx(13/3)
    assert fmean([fmean(a), b[0]]) == 5.5
    assert fmean([fmean([a[0], b[0]]), a[1]]) == 4.
    method = Method("aoi", "1", "confirmed", "track", "exclude missing",
                    "mean of means", "one per track", ("condition", "variant"))
    with pytest.raises(ValueError):
        replace(method, weighting="")
    info = SourceInfo("derived", "b", "1", (), frozenset({Capability.STATISTICS}),
                      (("aoi", "s"),), ("a",), method)
    with pytest.raises(ValueError):
        replace(info, parents=())
    with pytest.raises(ValueError, match="track_states"):
        info.require(Capability.TRACK_STATES)


def test_file_hash_can_be_cancelled_mid_read(tmp_path):
    path = tmp_path / "input"
    path.write_bytes(b"fixture" * 300000)
    assert file_sha256(path) == sha256(path.read_bytes()).hexdigest()
    control = WorkControl(lambda n, total, stage: control.cancel() if 0 < n < total else None)
    with pytest.raises(CancelledError):
        file_sha256(path, control)
