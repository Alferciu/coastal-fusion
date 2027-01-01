"""Campaign storage keeps the input shared and the replayed variants independent."""

from contextlib import closing
import json
import sqlite3

import pytest

from coastal_fusion.campaign_capture import capture_campaign, capture_summary
from coastal_fusion.campaign_store import campaign_variants, process_variant, variant_by_id
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.recording import RecordingReader


@pytest.fixture(scope="module")
def capture(tmp_path_factory):
    scenario = ScenarioConfig(duration=4)
    scenario.sensors = [SensorConfig(name="Campaign radar", period=.5, offset=.25)]
    scenario.tracking.confirmation_hits = 1
    directory = tmp_path_factory.mktemp("campaign")
    path = directory/"input.sqlite"
    summary = capture_campaign(scenario, path, rate=0)
    assert summary["state"] == "completed" and summary["reference_samples"] == 5
    return path, summary


def test_campaign_variants_reuse_the_tape_and_preserve_missing_values(capture):
    path, summary = capture
    # A test-only deformation distinguishes the three valid cases: no
    # publication, no reference, and a valid reference with no vessels.
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("UPDATE campaign_reference SET truth='[]' WHERE time=0")
        database.execute("DELETE FROM campaign_reference WHERE time=1")
        database.execute("INSERT INTO campaign_reference VALUES(5,'[]')")
    groups, cycles, immediate = campaign_variants(group_wait=.25, cycles=[2, 2])
    for variant in (groups, cycles, immediate):
        assert process_variant(path, variant)["status"] == "completed"
    with RecordingReader(path, variant=cycles.id) as reader:
        assert reader.variant == cycles.id and reader.snapshot_count == 5
        assert reader.configuration["cycle_interval"] == 2
        assert tuple(entry["id"] for entry in reader.variants()) == (groups.id, cycles.id, immediate.id)
        assert all(entry["gospa"] == {"p": 2, "c": 100, "alpha": 2} for entry in reader.variants())
        assert reader.snapshot(0).tracks == ()
        assert reader.snapshot(0).metrics.gospa == 0
        assert reader.snapshot(0).metrics.truth_count == 0
        assert reader.snapshot(1).metrics.truth_count is None
        rows = {stamp: (gospa, aoi, availability)
                for variant, stamp, gospa, _, _, _, aoi, availability in reader.iter_variant_metrics()
                if variant == cycles.id}
        assert rows[0][0] == 0 and rows[0][2]["publication"] and rows[0][2]["reference"]
        assert rows[1][0] is None and rows[1][2]["publication"] and not rows[1][2]["reference"]
        assert rows[2][1]["radar_position_aoi"] == pytest.approx(.25)
        assert rows[5][0] is None and not rows[5][2]["publication"] and rows[5][2]["reference"]
    with RecordingReader(path, variant=groups.id) as reader:
        assert reader.configuration["data_group_wait"] == .25
        assert reader.snapshot(1).tracks
        assert reader.snapshot(1).metrics.gospa is None
    with RecordingReader(path, variant=immediate.id) as reader:
        assert reader.configuration["temporal_mode"] == "immediate"
        assert reader.configuration["data_group_wait"] is reader.configuration["cycle_interval"] is None
        assert reader.snapshot_count == 5 and reader.snapshot(1).tracks
        assert reader.snapshot(1).metrics.gospa is None
        incorporated = [json.loads(data) for data, in reader.connection.execute(
            "SELECT data FROM reports WHERE status='incorporated' ORDER BY id")]
        assert incorporated and all(row["received_at"] == row["incorporated_at"] for row in incorporated)
    assert capture_summary(path)["frame_digest"] == summary["frame_digest"]


def test_failed_variant_can_be_reprocessed_without_another_capture(capture, monkeypatch):
    path, summary = capture
    variant = campaign_variants(cycles=[3])[1]
    with monkeypatch.context() as patch:
        def fail(*args):
            raise RuntimeError("Test failure during evaluation")
        patch.setattr(GospaEvaluator, "compute", fail)
        result = process_variant(path, variant)
    assert result["status"] == "failed"
    assert variant_by_id(path, variant.id) == variant
    with pytest.raises(ValueError, match="not complete"):
        RecordingReader(path, variant=variant.id)
    assert process_variant(path, variant)["status"] == "completed"
    assert capture_summary(path)["frame_digest"] == summary["frame_digest"]


def test_campaign_metrics_stop_at_the_effective_capture_end(tmp_path):
    scenario = ScenarioConfig(duration=6, recorded_until=2.5)
    scenario.sensors = [SensorConfig(name="Campaign radar", period=.5)]
    path = tmp_path/"truncated.sqlite"
    capture = capture_campaign(scenario, path, rate=0)
    assert capture["duration"] == 6 and capture["effective_stop"] == 2.5

    variant = campaign_variants(cycles=[2])[1]
    outcome = process_variant(path, variant)
    assert outcome["status"] == "completed"
    assert outcome["absent_publications"] == outcome["absent_reference"] == 0
    with RecordingReader(path, variant=variant.id) as reader:
        assert [row[1] for row in reader.iter_variant_metrics()] == [0, 1, 2]
