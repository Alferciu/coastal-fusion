"""Batch series carry the saved metrics and continuity at the same instant."""

import csv
from hashlib import sha256
import json
import sqlite3

import pytest

from coastal_fusion.batch_export import AOI_COLUMNS, BatchSeries, GOSPA_FIELDS


def _recording(path, variant):
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE campaign_reference(time REAL PRIMARY KEY, truth TEXT);
            CREATE TABLE variant_evaluations(
                variant_id TEXT, time REAL, publication INTEGER, reference_present INTEGER,
                metrics TEXT, aoi TEXT, availability TEXT
            );
        """)
        db.executemany("INSERT INTO campaign_reference VALUES(?, ?)",
                       [(0, "[]"), (1, '[{"truth_id":"vessel"}]')])
        for time, publication, reference in [(0, 1, 1), (1, 0, 1), (2, 1, 0)]:
            ages = dict.fromkeys(AOI_COLUMNS.values())
            ages["position_aoi"] = 0.0 if publication else None
            flags = {field: value is not None if publication else None for field, value in ages.items()}
            flags["confirmed_tracks"] = publication if publication else None
            metrics = {field: 0.0 for field in GOSPA_FIELDS} if publication and reference else None
            db.execute("INSERT INTO variant_evaluations VALUES(?,?,?,?,?,?,?)",
                       (variant, time, publication, reference,
                        None if metrics is None else json.dumps(metrics), json.dumps(ages), json.dumps(flags)))


@pytest.mark.parametrize("policy,variant,wait", (("available", "available-0.52", .52),
                                                 ("immediate", "immediate", None)))
def test_batch_export_preserves_absence_valid_zero_and_no_targets(tmp_path, policy, variant, wait):
    source = tmp_path / "run.sqlite"
    _recording(source, variant)
    series = BatchSeries(tmp_path / "series.csv")
    run = {"scenario": "Cartagena, evaluación", "condition": "baseline", "seed": 6017,
           "capture": {"effective_stop": 2}, "variants": [{"id": variant, "policy": policy,
           "configuration": {"fusion_start": 0.0}, "cycle_period": None, "group_wait": wait}]}
    original = sha256(source.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="missing matching continuity"):
        series.append(source, run, {variant: {}})
    assert series.summary()["rows"] == 0

    assert series.append(source, run, {variant: {0.0: {}}})["rows"] == 3
    series.verify()
    with series.path.open(encoding="utf-8", newline="") as stream:
        zero, missing_publication, missing_reference = csv.DictReader(stream)
    assert zero["policy"] == policy
    assert zero["phase_s"] == zero["cycle_s"] == ""
    assert zero["group_wait_s"] == (str(wait) if wait is not None else "")
    assert zero["truth_ids"] == "[]" and zero["track_matches"] == "{}" and float(zero["gospa"]) == 0.0
    assert float(zero["aoi_position_s"]) == 0.0 and zero["availability_position"] == "1"
    assert zero["aoi_radar_position_s"] == "" and zero["availability_radar_position"] == "0"
    assert missing_publication["publication"] == "0" and missing_publication["reference"] == "1"
    assert missing_publication["truth_ids"] == '["vessel"]'
    assert all(missing_publication[field] == "" for field in ("gospa", "confirmed_tracks", "track_matches", "availability_position"))
    assert missing_reference["reference"] == "0" and missing_reference["publication"] == "1"
    assert all(missing_reference[field] == "" for field in ("truth_ids", "track_matches", *GOSPA_FIELDS))
    assert sha256(source.read_bytes()).hexdigest() == original
