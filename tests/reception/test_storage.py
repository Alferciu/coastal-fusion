"""Persistence must preserve experimental results, including unknown attributes."""

import csv
import hashlib
import json
import sqlite3

import pytest

from coastal_fusion.domain import MetricPoint, ReportRecord, RunResult, Snapshot, TruthPoint
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_result


def test_round_trip_and_analysis_exports(tmp_path):
    result = RunResult("export-test", ScenarioConfig(seed=42).to_dict(), snapshots=[Snapshot(
        time=0, tracks=(), truth=(TruthPoint("private-reference", 0, (1, 2, 3, 4), "Small boat", "224000001"),),
        metrics=MetricPoint(0, 70.710678, 0, 5000, 0, 1, 0, 0), last_processed_at=None,
    )], reports=[ReportRecord("r1", "source", "radar", 0, 0, 2, values=(0.2, 100), status="in_transit")])
    path = write_result(tmp_path / "session.sqlite", result)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with RecordingReader(path) as reader:
        assert reader.configuration == result.configuration
        assert reader.snapshot(0) == result.snapshots[0]
        assert reader.reports()[0] == result.reports[0]
        folder = reader.export(tmp_path / "exports")
        second = reader.export(tmp_path / "exports")
        assert second != folder
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    for name in ("metrics.csv", "tracks.csv", "reference.csv", "reports.csv", "metadata.json", "configuration.json"):
        assert (folder / name).stat().st_size > 0
    with (folder / "reports.csv").open(encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
        assert row["received_at"] == ""
        assert json.loads(row["values"]) == [0.2, 100]
    with (folder / "metrics.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert float(next(csv.DictReader(handle))["gospa"]) == 70.710678
    with (folder / "reference.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert json.loads(next(csv.DictReader(handle))["state"]) == [1, 2, 3, 4]
    assert not list(folder.glob("*.sqlite"))
    assert not (folder / "run.json").exists()
    with pytest.raises(FileExistsError):
        write_result(path, result)


def test_unknown_format_is_rejected(tmp_path):
    result = RunResult("unknown-format", ScenarioConfig().to_dict())
    path = write_result(tmp_path / "session.sqlite", result)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE metadata SET data='999' WHERE key='schema_version'")
    with pytest.raises(ValueError, match="Unsupported recording format"):
        RecordingReader(path)
