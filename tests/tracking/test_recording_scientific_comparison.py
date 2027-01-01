"""Exact comparisons expose changes in scientific data and configuration."""

from copy import deepcopy

import pytest

from scripts.compare_recording_science import compare_capture, scientific_result, validate_capture


def capture():
    return dict(executions=[{"configuration": {"seed": 42, "map_settings": {"kind": "iberia"},
                                               "vessels": [{"route_end": "stop"}]}}],
        snapshots=[dict(time=1., local_time=1., execution_id="generated-one", last_processed_at=.75,
            tracks=[dict(number="TR001", state=[1000., 2., 500., 1.], covariance=[[1.]],
                         position_aoi=.25)], truth=[dict(time=1., execution_id="generated-one")],
            metrics={"gospa": 1.25, "false": 5000.})],
        reports=[dict(report_id="wire-original", source_id="source-A", track_number="TR001",
                      observed_at=.75, observed_local_at=.75, observed_utc="2026-01-01T00:00:00.750000+00:00",
                      sent_at=.8, received_at=.9, incorporated_at=1., decision_at=1.,
                      values=[.2, 1000.], status="incorporated", association="confirmed_update",
                      message_text="azimuth: 78.54084409738354\n", execution_id="generated-one", received_wall_at=100.)],
        frames=[dict(source_id="source-A", content="detection_report", received_at=.9,
                     direction="source_to_receiver", payload_hex="00112233", execution_id="generated-one")],
        events=[dict(kind="track_expired", time=26., track_number="TR001", execution_id="generated-one")])


@pytest.mark.parametrize("change", ["state", "covariance", "aoi", "gospa", "origin", "received",
                                    "incorporated", "local_time", "observed_utc", "association",
                                    "trace_id", "configuration", "raw_bytes", "original_text", "lifecycle"])
def test_comparison_exposes_every_scientific_change(change):
    base, current = capture(), capture()
    if change == "state":
        current["snapshots"][0]["tracks"][0]["state"][0] += 1e-10
    elif change == "covariance":
        current["snapshots"][0]["tracks"][0]["covariance"][0][0] += 1e-10
    elif change == "aoi":
        current["snapshots"][0]["tracks"][0]["position_aoi"] += 1e-10
    elif change == "gospa":
        current["snapshots"][0]["metrics"]["gospa"] += 1e-10
    elif change == "origin":
        current["reports"][0]["observed_at"] += 1e-10
    elif change == "received":
        current["reports"][0]["received_at"] += 1e-10
    elif change == "incorporated":
        current["reports"][0]["incorporated_at"] += 1e-10
    elif change == "local_time":
        current["snapshots"][0]["local_time"] += 1e-10
    elif change == "observed_utc":
        current["reports"][0]["observed_utc"] = "2026-01-01T00:00:00.750001+00:00"
    elif change == "association":
        current["reports"][0]["association"] = "unassociated"
    elif change == "trace_id":
        current["snapshots"][0]["tracks"][0]["number"] = "T001"
    elif change == "configuration":
        current["executions"][0]["configuration"]["vessels"][0].pop("route_end")
    elif change == "raw_bytes":
        current["frames"][0]["payload_hex"] = "00112234"
    elif change == "original_text":
        current["reports"][0]["message_text"] += " "
    else:
        current["events"][0]["time"] += 1e-10
    result = compare_capture(base, current)
    assert result["passed"] is False
    assert result["differences"]
    assert any(result["differences"].values())


def test_only_execution_identity_and_real_receipt_metadata_are_ignored():
    base, current = capture(), capture()
    current["snapshots"][0]["execution_id"] = "generated-two"
    current["snapshots"][0]["truth"][0]["execution_id"] = "generated-two"
    current["reports"][0].update(execution_id="generated-two", received_wall_at=999.)
    current["frames"][0]["execution_id"] = "generated-two"
    current["events"][0]["execution_id"] = "generated-two"
    assert compare_capture(base, current)["passed"]
    assert base == capture()  # Inputs are not rewritten by comparison.


def test_cross_source_interleaving_is_distinct_from_per_source_fifo():
    base = capture()
    second = dict(base["frames"][0], source_id="source-B", payload_hex="aa")
    later = dict(base["frames"][0], received_at=1., payload_hex="bb")
    base["frames"].extend((second, later))
    independent = deepcopy(base)
    independent["frames"] = [second, base["frames"][0], later]
    assert compare_capture(base, independent)["passed"]
    reordered = deepcopy(base)
    reordered["frames"] = [later, second, base["frames"][0]]
    result = compare_capture(base, reordered)
    assert result["checks"]["complete_raw_frame_multiset_exact"]
    assert not result["checks"]["per_source_tcp_fifo_exact"]


def test_technical_rows_are_reported_as_different_not_forced_equal():
    base, current = capture(), capture()
    base["events"].append(dict(kind="source_connected", time=0., wall_time=100., connection_id="one"))
    current["events"].append(dict(kind="source_connected", time=0., wall_time=200., connection_id="two"))
    result = compare_capture(base, current)
    assert result["passed"]
    assert result["technical_events"]["exact_raw_rows_equal"] is False
    assert result["technical_events"]["reference_inventory"] == result["technical_events"]["current_inventory"] == {"source_connected": 1}


def test_offline_comparison_preserves_configuration_versions_and_original_utc():
    original = dict(run_id="one", wall_duration=2., versions={"application": "reference"},
                    configuration={"route_end": "stop"}, snapshots=capture()["snapshots"], reports=capture()["reports"])
    changed = deepcopy(original)
    changed.update(run_id="two", wall_duration=99.)
    assert scientific_result(original) == scientific_result(changed)
    changed["configuration"].pop("route_end")
    assert scientific_result(original) != scientific_result(changed)
    changed = deepcopy(original)
    changed["versions"]["application"] = "different"
    assert scientific_result(original) != scientific_result(changed)


def test_nonzero_execution_mapping_is_rejected_instead_of_normalized():
    value = capture()
    value["executions"] = [dict(session_offset=.001, number=1, local_end=1.)]
    with pytest.raises(ValueError, match="zero-offset"):
        validate_capture(value, 1.)
