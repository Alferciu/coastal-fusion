"""Write GOSPA only for closed publications with exact recorded reference."""

from contextlib import closing
from dataclasses import asdict
from math import sqrt
import json
import sqlite3

import pytest

from coastal_fusion.config import MetricConfig, ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.recording_evaluation import evaluate_saved_reference


def _record(path, *, state="completed", corrupt_reference=False):
    config = ScenarioConfig(metrics=MetricConfig(p=2, cutoff=24))
    store = RecordingStore(path, config.to_dict(), "test")
    try:
        for stamp in range(4):
            candidate = TrackSnapshot("TR001", False, "candidate", stamp, (0., 0., 0., 0.),
                                      ((1., 0., 0., 0.), (0., 1., 0., 0.),
                                       (0., 0., 1., 0.), (0., 0., 0., 1.)),
                                      stamp, stamp, 1, (), 0.)
            metrics = MetricPoint(stamp, None, None, None, None, None, 0, 1)
            store.write_snapshot(Snapshot(stamp, (candidate,), (), metrics, last_processed_at=stamp))
    finally:
        store.close(state)

    point = TruthPoint("boat", 2 if corrupt_reference else 3, (0., 0., 0., 0.), "", "")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE live_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        db.executemany("INSERT INTO live_reference VALUES(?,?)",
                       [(0, "[]"), (1.1, "[]"), (3, json.dumps([asdict(point)]))])


def test_saved_gospa_keeps_gaps_empty_reference_and_recorded_parameters(tmp_path):
    path = tmp_path / "live.sqlite"
    _record(path, state="interrupted")
    assert evaluate_saved_reference(path) == 0
    assert evaluate_saved_reference(path, allow_partial=True) == 2
    assert evaluate_saved_reference(path, allow_partial=True) == 0

    with RecordingReader(path) as reader:
        frames = [reader.snapshot(i) for i in range(4)]
        assert [row["metrics"]["gospa"] for row in reader.iter_publications()] == [None] * 4
        assert [frame.metrics.truth_count for frame in frames] == [0, None, None, 1]
        assert [frame.metrics.gospa for frame in frames] == pytest.approx([0., None, None, 24 / sqrt(2)])
        assert frames[-1].metrics.missed == 24 ** 2 / 2
        assert frames[-1].metrics.localisation == frames[-1].metrics.false == 0
        assert frames[-1].metrics.candidate_count == 1


def test_saved_gospa_rolls_back_if_an_evaluation_fails(tmp_path):
    path = tmp_path / "bad-reference.sqlite"
    _record(path, corrupt_reference=True)
    with pytest.raises(ValueError, match="match the evaluation time"):
        evaluate_saved_reference(path)
    with RecordingReader(path) as reader:
        assert reader.connection.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0] == 0
        assert "evaluation_origin" not in reader.metadata
