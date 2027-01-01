"""Availability presentation queries reflect applied controls without commands."""

from copy import deepcopy

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.simulation import ControlledWorld
from coastal_fusion.simulator import SimulatorService


def test_availability_query_reads_kind_node_visibility_and_mixed_state():
    config = ScenarioConfig(interactive=True)
    config.control_events = [
        {"time": 1, "vessel_id": "vessel-1", "action": "availability", "kind": "ais", "available": False},
        {"time": 3, "vessel_id": "vessel-1", "action": "visibility", "visible": False},
    ]
    service = SimulatorService(config, ("127.0.0.1", 50001), ("127.0.0.1", 50002), evaluation_sink=False)
    service._world = ControlledWorld(service._config)
    service._source_enabled = {source.source_id: source.enabled for source in config.sensors}
    assert service.availability_state("vessel-1") is True
    service._time = 2
    service._truth = service._world.at(2)
    before = deepcopy(service._config.to_dict())
    model_time = service._world.time
    assert service.availability_state("vessel-1", "radar") is True
    assert service.availability_state("vessel-1", "ais") is False
    assert service.availability_state("vessel-1", config.sensors[1].source_id) is False
    assert service.availability_state("vessel-1") is None
    assert not service.commands and service._time == 2 and service._world.time == model_time
    assert service._config.to_dict() == before
    service._source_enabled[config.sensors[0].source_id] = False
    assert service.availability_state("vessel-1", "radar") is False
    service._time = 4
    service._truth = service._world.at(4)
    assert service.availability_state("vessel-1") is False
    assert service.availability_state("unknown") is None
