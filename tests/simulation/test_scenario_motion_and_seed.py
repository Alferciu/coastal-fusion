"""Test motion and random seeds in synthetic ENU scenarios.

The numerical cases are test fixtures, not geographic application presets.
They do not claim that their abstract ENU positions are actual water or land.
"""

from copy import deepcopy
import math

import pytest

from coastal_fusion.engine import run_experiment
from coastal_fusion.simulation import ControlledWorld
from tests.scientific_cases import load_case


def test_randomized_fixture_repeats_and_ais_equipment_is_independent_of_vessel_size():
    one, two = load_case("v4_random.json"), load_case("v4_random.json")
    assert one.to_dict() == two.to_dict()
    assert len({vessel.identity for vessel in one.vessels}) == len(one.vessels)
    assert len({vessel.truth_id for vessel in one.vessels}) == len(one.vessels)
    assert len({sensor.source_id for sensor in one.sensors}) == len(one.sensors)
    assert len({vessel.ais_class for vessel in one.vessels}) >= 3
    assert any(vessel.classification == "Small boat" and vessel.ais_class == "A" for vessel in one.vessels)


@pytest.mark.parametrize("filename", ["v4_harbour.json", "v4_random.json"])
def test_seed_changes_observed_products_without_changing_fixture_truth_or_layout(filename):
    config = load_case(filename)
    config.duration = 12
    config.recorded_until = None
    before = deepcopy(config.to_dict())
    first, repeated = run_experiment(config), run_experiment(deepcopy(config))
    assert first.semantic_fingerprint() == repeated.semantic_fingerprint()
    changed = deepcopy(config)
    changed.seed += 1
    other = run_experiment(changed)
    assert [row.values for row in first.reports] != [row.values for row in other.reports]
    assert [frame.truth for frame in first.snapshots] == [frame.truth for frame in other.snapshots]
    assert config.to_dict() == before
    assert changed.to_dict()["vessels"] == before["vessels"]
    assert changed.to_dict()["sensors"] == before["sensors"]


def test_timed_departure_and_return_keep_their_actual_motion_contract():
    config = load_case("v4_harbour.json")
    world = ControlledWorld(config)
    initial = world.at(0)
    assert all(point.state[1] == point.state[3] == 0 for point in initial)
    assert all(point.state[1] == point.state[3] == 0 for point in world.at(10))
    assert any(math.hypot(point.state[1], point.state[3]) > 0 for point in world.at(120))
    final = {point.truth_id: point for point in world.at(config.duration)}
    for point in initial:
        assert final[point.truth_id].state == pytest.approx(point.state)
    assert all(point.state[1] == point.state[3] == 0 for point in world.at(config.duration+60))


def test_interactive_fixtures_use_the_single_current_map_without_geography_controls(tmp_path):
    for name in ("v4_harbour.json", "v4_random.json"):
        config = load_case(name)
        assert config.map_settings == {"kind": "iberia"}
        path = tmp_path/name
        config.save(path)
        assert type(config).load(path).to_dict() == config.to_dict()
