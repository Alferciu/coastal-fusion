"""TCP comparisons preserve measurements, identifiers, configuration and timing."""
from copy import deepcopy
import json

import pytest

from coastal_fusion.config import ScenarioConfig
from scripts import compare_recording_science, compare_tcp_science
from scripts.compare_tcp_science import normalize_report, normalize_snapshot, validate_first_execution_metadata


def snapshot():
    return dict(time=5, last_processed_at=5, tracks=[dict(number="TR001",
                state=[1000, 2, 500, 1], covariance=[[1.0]], confirmed=True,
                distinct_hits=3, position_aoi=0.0)], truth=[dict(truth_id="vessel-1", time=5,
                state=[1000, 2, 500, 1])], metrics={"gospa": 1.25, "missed": 0})


def report():
    return dict(report_id="TR001", track_number="TR001", values=[.2, 1000],
                association="confirmed_update", message_text='object_id: "TR001"')


def test_only_empty_execution_fields_are_removed_from_offline_rows():
    frame = dict(snapshot(), execution_id=None, local_time=None)
    frame["truth"][0]["execution_id"] = None
    row = dict(report(), execution_id=None, observed_local_at=None, observed_utc=None, received_wall_at=None)
    assert normalize_snapshot(frame) == snapshot()
    assert normalize_report(row) == report()
    assert "execution_id" in row and "execution_id" in frame["truth"][0]


@pytest.mark.parametrize("change", ["state", "covariance", "metrics", "association", "trace", "values", "time"])
def test_normalization_does_not_hide_scientific_changes(change):
    frame, row = snapshot(), report()
    if change == "state":
        frame["tracks"][0]["state"][0] += 1e-10
    elif change == "covariance":
        frame["tracks"][0]["covariance"][0][0] += 1e-10
    elif change == "metrics":
        frame["metrics"]["gospa"] += 1e-10
    elif change == "association":
        row["association"] = "unassociated"
    elif change == "trace":
        row["track_number"] = "TR002"
    elif change == "values":
        row["values"][0] += 1e-10
    else:
        frame["time"] += 1e-10
    assert (normalize_snapshot(frame), normalize_report(row)) != (snapshot(), report())


def test_nonempty_execution_metadata_requires_separate_validation():
    frame = dict(snapshot(), execution_id="run-one")
    with pytest.raises(ValueError, match="Unexpected nonempty standalone"):
        normalize_snapshot(frame)
    assert normalize_snapshot(frame, allow_execution_metadata=True) == snapshot()


@pytest.mark.parametrize("change", ["origin", "route_end", "map", "event", "seed"])
def test_offline_results_preserve_full_configuration_and_created_vessels(change):
    original = dict(configuration=dict(origin_latitude=37.6, map_settings={"kind": "iberia"}, seed=42,
                    vessels=[dict(initial_state=[1, 2, 3, 4], route_end="repeat")]),
                    interactive_events=[dict(action="create", time=2.125, vessel=dict(initial_state=[1, 2, 3, 4]))],
                    snapshots=[snapshot()], reports=[report()])
    current = deepcopy(original)
    config = current["configuration"]
    if change == "origin":
        config["origin_latitude"] += 1e-10
    elif change == "route_end":
        config["vessels"][0]["route_end"] = "stop"
    elif change == "map":
        config["map_settings"]["unknown_scale"] = 1.0
    elif change == "event":
        current["interactive_events"][0]["vessel"]["initial_state"][1] += 1e-10
    else:
        config["seed"] += 1
    assert compare_recording_science.scientific_result(original) != compare_recording_science.scientific_result(current)


def test_tcp_reference_replays_from_a_new_directory_and_detects_changed_input(tmp_path):
    scenario = tmp_path / "input.json"
    ScenarioConfig(duration=6.0).save(scenario)
    reference = tmp_path / "reference"
    assert compare_tcp_science.main([str(scenario), "--output", str(reference), "--skip-seeds"]) == 0
    output = tmp_path / "result"
    args = ["--reference", str(reference), "--output", str(output)]
    assert compare_recording_science.main(args) == 0
    assert not output.exists()
    assert compare_recording_science.main([*args, "--run"]) == 0
    result = json.loads((output / "verification.json").read_text(encoding="utf-8"))
    assert result["inputs_unchanged"] and result["references"][0]["checks"]["offline_scientific_result_exact"]
    (reference / "case-0001-result.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="differs from its manifest"):
        compare_recording_science.main(args)


def test_offline_output_is_not_accepted_as_tcp_evidence(tmp_path):
    scenario = tmp_path / "input.json"
    ScenarioConfig(duration=6.0).save(scenario)
    reference = tmp_path / "reference"
    compare_tcp_science.main([str(scenario), "--output", str(reference), "--offline-only", "--skip-seeds"])
    with pytest.raises(ValueError, match="verified TCP recording"):
        compare_recording_science.plan(reference)


def test_comparison_input_paths_must_stay_inside_reference_folder(tmp_path):
    folder = tmp_path / "input"
    folder.mkdir()
    (tmp_path / "elsewhere.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="inside the reference directory"):
        compare_recording_science.input_path(folder, "../elsewhere.json")


def test_metadata_accepts_session_only_coasting_after_the_execution_end():
    from types import SimpleNamespace
    marker = dict(id="execution", number=1, session_offset=0, session_end=7.91008)
    frames = [SimpleNamespace(time=7, local_time=7, execution_id="execution", truth=(),
        metrics=SimpleNamespace(gospa=None)),
        SimpleNamespace(time=8, local_time=None, execution_id="execution", truth=(),
        metrics=SimpleNamespace(gospa=None))]
    assert validate_first_execution_metadata(frames, [], marker, None)


def test_metadata_rejects_a_missing_local_clock_inside_the_execution():
    from types import SimpleNamespace
    marker = dict(id="execution", number=1, session_offset=0, session_end=7.91008)
    frame = SimpleNamespace(time=7, local_time=None, execution_id="execution", truth=(),
        metrics=SimpleNamespace(gospa=None))
    with pytest.raises(ValueError, match="local/session clock"):
        validate_first_execution_metadata([frame], [], marker, None)


@pytest.mark.parametrize("local,gospa", [(8, None), (None, 0)])
def test_metadata_rejects_local_or_evaluated_data_after_the_execution(local, gospa):
    from types import SimpleNamespace
    marker = dict(id="execution", number=1, session_offset=0, session_end=7.91008)
    frame = SimpleNamespace(time=8, local_time=local, execution_id="execution", truth=(),
        metrics=SimpleNamespace(gospa=gospa))
    with pytest.raises(ValueError, match="Post-run coasting"):
        validate_first_execution_metadata([frame], [], marker, None)
