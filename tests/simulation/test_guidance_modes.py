"""Movement commands act on simulated reality, with explicit arrival policy."""
import math
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.simulation import ControlledWorld


def motion_configuration(stop_on_arrival):
    config = ScenarioConfig(duration=60, truth_step=0.2, interactive=True)
    config.vessels[0].initial_state = [0, 5, 0, 0]
    config.control_events = [{"time": 0, "vessel_id": config.vessels[0].truth_id,
        "action": "target", "east": 100, "north": 0, "speed": 5,
        "stop_on_arrival": stop_on_arrival}]
    config.validate()
    return config


def test_destination_without_stop_retains_speed_and_continues_on_attained_course():
    world = ControlledWorld(motion_configuration(False))
    final = world.at(50)[0].state
    assert final[0] == pytest.approx(250, abs=1)
    assert final[1] == pytest.approx(5)
    assert final[2] == pytest.approx(0)


def test_arrival_stop_brakes_under_acceleration_limit_without_teleport():
    world = ControlledWorld(motion_configuration(True))
    previous = world.at(0)[0].state
    for step in range(1, 251):
        current = world.at(step*0.2)[0].state
        assert abs(math.hypot(current[1],current[3])-math.hypot(previous[1],previous[3])) <= 0.4+1e-8
        assert math.hypot(current[0]-previous[0],current[2]-previous[2]) <= 1+1e-8
        previous = current
    assert previous[0] == pytest.approx(100, abs=2)
    assert math.hypot(previous[1],previous[3]) < 1e-8
