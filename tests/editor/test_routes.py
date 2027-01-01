"""Waypoint navigation and presentation fields preserve physical motion."""

from copy import deepcopy

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.simulation import ControlledWorld


def route_config():
    config = ScenarioConfig(duration=10)
    config.vessels[0].initial_state = [0, 0, 0, 0]
    config.vessels[0].waypoints = [{"east": 10, "north": 0, "speed": 5},
                                 {"east": 10, "north": 10, "speed": 10}]
    return config


def test_waypoint_position_speed_and_final_stop_are_consistent():
    world = ControlledWorld(route_config())
    assert world.at(0)[0].state == pytest.approx((0, 5, 0, 0))
    assert world.at(1)[0].state == pytest.approx((5, 5, 0, 0))
    assert world.at(2)[0].state == pytest.approx((10, 0, 0, 10))
    assert world.at(2.5)[0].state == pytest.approx((10, 0, 5, 10))
    assert world.at(3)[0].state == pytest.approx((10, 0, 10, 0))
    assert world.at(8)[0].state == pytest.approx((10, 0, 10, 0))
    assert world.at(1)[0].state == pytest.approx((5, 5, 0, 0))


def test_many_waypoint_segments_can_be_crossed_in_one_truth_step():
    config = route_config()
    config.truth_step = 5
    assert ControlledWorld(config).at(5)[0].state == pytest.approx((10, 0, 10, 0))


def test_route_loop_and_coincident_points_do_not_hang():
    config = route_config()
    vessel = config.vessels[0]
    vessel.route_end = "repeat"
    vessel.waypoints = [{"east": 10, "north": 0, "speed": 10},
                        {"east": 0, "north": 0, "speed": 10}]
    assert ControlledWorld(config).at(3)[0].state[0] == pytest.approx(10)
    vessel.waypoints = [{"east": 0, "north": 0, "speed": 10}] * 3
    assert ControlledWorld(config).at(5)[0].state == pytest.approx((0, 0, 0, 0))


def test_presentation_fields_never_change_reference_motion():
    config = route_config()
    before = ControlledWorld(config).at(4)
    config.map_settings = {"kind": "iberia"}
    config.annotations = [{"kind": "polygon", "points": [[0, 0], [100, 0], [100, 100]], "label": "Visual only"}]
    assert ControlledWorld(config).at(4) == before
    assert ScenarioConfig.from_dict(config.to_dict()).to_dict() == config.to_dict()


@pytest.mark.parametrize("field,value", [("speed", 0), ("east", float("nan"))])
def test_invalid_route_geometry_or_speed_is_rejected(field, value):
    config = route_config()
    config.vessels[0].waypoints[0][field] = value
    with pytest.raises(ValueError):
        config.validate()
