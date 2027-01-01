"""Validate test-only scientific fixtures and reject unusable experiment inputs."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from coastal_fusion.config import ScenarioConfig
from tests.scientific_cases import SCIENTIFIC_FOLDER, scientific_cases


CONFIG_FOLDER = SCIENTIFIC_FOLDER
FILENAMES = (
    "01_radar.json",
    "02_radar_ais.json",
    "03_three_sources.json",
    "04_multiple_vessels.json",
    "05_outage.json",
    "06_losses.json",
    "07_delays.json",
    "08_out_of_sequence.json",
    "09_empty_scene.json",
)


def scenario(filename):
    return ScenarioConfig.load(CONFIG_FOLDER / filename)


@pytest.mark.parametrize("filename", FILENAMES)
def test_example_json_loads_validates_and_round_trips_without_changes(filename):
    path = CONFIG_FOLDER / filename
    raw = json.loads(path.read_text(encoding="utf-8"))
    loaded = ScenarioConfig.load(path)
    loaded.validate()
    assert loaded.to_dict() == raw
    assert ScenarioConfig.from_dict(loaded.to_dict()).to_dict() == raw
    assert loaded.duration == 120
    assert loaded.epoch_datetime == datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_scientific_fixture_catalog_is_separate_from_ordinary_application_presets():
    catalog = scientific_cases()
    expected = [scenario(filename).name for filename in FILENAMES]
    assert list(catalog)[:9] == expected
    assert len(set(expected)) == 9
    assert len(catalog) == 11
    assert {scenario("v4_harbour.json").name, scenario("v4_random.json").name} <= set(catalog)
    assert {config.map_settings.get("kind") for config in catalog.values()} == {"iberia"}


def test_sources_keep_explicit_valid_and_stable_uuids_across_examples():
    known_sources = {}
    for filename in FILENAMES:
        loaded = scenario(filename)
        ids = []
        for sensor in loaded.sensors:
            assert str(UUID(sensor.source_id)) == sensor.source_id
            assert sensor.node_id == sensor.source_id
            assert sensor.source_id == str(uuid5(
                NAMESPACE_URL, f"coastal-fusion/{sensor.kind}/{sensor.name}"
            ))
            key = (sensor.kind, sensor.name)
            assert known_sources.setdefault(key, sensor.source_id) == sensor.source_id
            ids.append(sensor.source_id)
        assert len(ids) == len(set(ids))
    assert {key[1] for key in known_sources} == {
        "Coastal radar", "AIS receiver", "EO/IR station"
    }


def test_comparisons_preserve_seed_truth_and_measurement_noise():
    baseline = scenario("03_three_sources.json")
    baseline_sources = {sensor.kind: sensor for sensor in baseline.sensors}
    noise_fields = (
        "east", "north", "heading_deg", "max_range_m", "fov_deg",
        "bearing_std_deg", "range_std_m", "position_std_m",
        "classification_accuracy", "classification_confidence",
    )
    for filename in FILENAMES:
        loaded = scenario(filename)
        assert loaded.seed == baseline.seed
        assert loaded.epoch == baseline.epoch
        assert (loaded.origin_latitude, loaded.origin_longitude, loaded.origin_height) == (
            baseline.origin_latitude, baseline.origin_longitude, baseline.origin_height
        )
        if filename not in {"04_multiple_vessels.json", "09_empty_scene.json"}:
            assert loaded.vessels == baseline.vessels
        for sensor in loaded.sensors:
            original = baseline_sources[sensor.kind]
            assert all(getattr(sensor, field) == getattr(original, field) for field in noise_fields)


def test_radar_only_and_synchronous_radar_ais_examples():
    assert [sensor.kind for sensor in scenario("01_radar.json").sensors] == ["radar"]
    sensors = scenario("02_radar_ais.json").sensors
    assert [sensor.kind for sensor in sensors] == ["radar", "ais"]
    assert all(sensor.period == 5 and sensor.offset == 0 for sensor in sensors)


def test_three_source_example_preserves_default_physical_source_settings():
    expected = ScenarioConfig()
    actual = scenario("03_three_sources.json")
    for sensor, default in zip(actual.sensors, expected.sensors, strict=True):
        actual_fields = deepcopy(sensor.__dict__)
        expected_fields = deepcopy(default.__dict__)
        actual_fields.pop("node_id")
        expected_fields.pop("node_id")
        actual_fields.pop("name")
        expected_fields.pop("name")
        assert actual_fields == expected_fields


def test_multiple_vessel_example_declares_three_separate_measurement_targets():
    vessels = scenario("04_multiple_vessels.json").vessels
    assert [vessel.initial_state for vessel in vessels] == [
        [1000, 2, 500, 1], [500, 1, 1300, -1], [1700, -1, -600, 2]
    ]
    assert [vessel.identity for vessel in vessels] == ["224000001", "224000002", "224000003"]
    assert [vessel.classification for vessel in vessels] == ["Small boat", "Large ship", "Small boat"]
    assert len({vessel.truth_id for vessel in vessels}) == 3


def test_outage_and_loss_examples_apply_to_each_source():
    outage = scenario("05_outage.json")
    assert outage.tracking.timeout == 20
    assert all(sensor.blackout_windows == [[35, 80]] for sensor in outage.sensors)
    assert all(sensor.loss_probability == 0.25 and sensor.channel_loss_probability == 0.1
               for sensor in scenario("06_losses.json").sensors)


def test_delay_examples_distinguish_base_channel_delay_and_temporary_delay():
    delayed = scenario("07_delays.json")
    assert {sensor.kind: (sensor.delay, sensor.delay_jitter) for sensor in delayed.sensors} == {
        "radar": (2, 1), "ais": (3, 1), "eoir": (1, 0.5)
    }
    assert all(sensor.send_delay == 0 for sensor in delayed.sensors)
    disorder = {sensor.kind: sensor for sensor in scenario("08_out_of_sequence.json").sensors}
    assert disorder["radar"].delay_windows == [{"start": 10, "end": 20, "delay": 25}]
    assert (disorder["ais"].period, disorder["ais"].offset, disorder["ais"].delay) == (5, 0, 0)
    assert (disorder["eoir"].period, disorder["eoir"].offset) == (2, 0)


def test_empty_scene_remains_a_valid_three_source_experiment():
    empty = scenario("09_empty_scene.json")
    assert empty.vessels == []
    assert len(empty.sensors) == 3
    empty.validate()


@pytest.mark.parametrize("path,value", [
    (("name",), " "),
    (("duration",), 0),
    (("duration",), float("nan")),
    (("duration",), float("inf")),
    (("fusion_period",), 0),
    (("fusion_start",), 121),
    (("seed",), True),
    (("seed",), 2**32),
    (("epoch",), "2026-01-01T00:00:00"),
    (("origin_latitude",), 90),
    (("sensors", 0, "kind"), "unknown"),
    (("sensors", 0, "name"), " "),
    (("sensors", 0, "node_id"), "not-a-uuid"),
    (("sensors", 0, "period"), 0),
    (("sensors", 0, "fov_deg"), 361),
    (("sensors", 0, "loss_probability"), 1.01),
    (("sensors", 0, "channel_loss_probability"), -0.1),
    (("sensors", 0, "delay_jitter"), -1),
    (("sensors", 0, "blackout_windows"), [[20, 10]]),
    (("sensors", 0, "blackout_windows"), [[10]]),
    (("sensors", 0, "delay_windows"), [{"start": 20, "end": 10, "delay": 1}]),
    (("sensors", 0, "delay_windows"), [{"start": 10, "end": 20, "delay": -1}]),
    (("vessels", 0, "initial_state"), [0, 0, 0]),
    (("vessels", 0, "identity"), "12345678"),
    (("vessels", 0, "classification"), "Unknown class"),
    (("vessels", 0, "process_noise"), -1),
    (("tracking", "process_noise"), -1),
    (("tracking", "confirmation_hits"), 0),
    (("tracking", "confirmation_hits"), True),
    (("tracking", "timeout"), 0),
    (("metrics", "p"), 0.5),
    (("metrics", "cutoff"), 0),
])
def test_invalid_experiment_data_is_rejected(path, value):
    data = ScenarioConfig().to_dict()
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError):
        ScenarioConfig.from_dict(data)


def test_duplicate_source_uuid_is_rejected_even_when_names_differ():
    data = ScenarioConfig().to_dict()
    identifier = "f90fa030-f123-4fed-b895-a236d069dfb0"
    data["sensors"][0]["node_id"] = identifier
    data["sensors"][1]["node_id"] = identifier
    with pytest.raises(ValueError, match="Source IDs must be unique"):
        ScenarioConfig.from_dict(data)


def test_duplicate_truth_id_and_no_enabled_source_are_rejected():
    data = ScenarioConfig().to_dict()
    data["vessels"].append(deepcopy(data["vessels"][0]))
    with pytest.raises(ValueError, match="Truth IDs must be unique"):
        ScenarioConfig.from_dict(data)
    data = ScenarioConfig().to_dict()
    for sensor in data["sensors"]:
        sensor["enabled"] = False
    draft = ScenarioConfig.from_dict(data)
    with pytest.raises(ValueError, match="At least one source must be enabled"):
        draft.validate(require_sources=True)


def test_empty_sensor_draft_is_editable_but_cannot_run_as_an_experiment():
    data = ScenarioConfig().to_dict()
    data["sensors"] = []
    draft = ScenarioConfig.from_dict(data)
    assert draft.sensors == []
    assert ScenarioConfig.from_dict(draft.to_dict()).sensors == []
    with pytest.raises(ValueError, match="At least one source must be enabled"):
        draft.validate(require_sources=True)


def test_epoch_offsets_are_normalised_and_time_conversion_is_reversible():
    data = ScenarioConfig().to_dict()
    data["epoch"] = "2026-01-01T01:00:00+01:00"
    loaded = ScenarioConfig.from_dict(data)
    assert loaded.epoch_datetime == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert loaded.seconds(loaded.timestamp(12.5)) == 12.5
