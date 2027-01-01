"""The endurance fixture must not become an empty-input speed measurement."""
import math

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.simulation import ControlledWorld
from scripts.profile_sustained import raw_configuration


def test_sustained_workload_keeps_six_vessels_inside_every_source_range():
    config = ScenarioConfig.from_dict(raw_configuration())
    assert len(config.vessels) == len(config.sensors) == 6
    assert [source.kind for source in config.sensors] == ["radar", "ais", "eoir"]*2
    assert len({source.source_id for source in config.sensors}) == 6
    assert all(source.fov_deg == 360 and source.period == 2 for source in config.sensors)
    assert all(vessel.route_end == "repeat" and len(vessel.waypoints) == 4 for vessel in config.vessels)
    world = ControlledWorld(config, history_limit=20)
    # Covers the whole requested five-minute 10x run and a later repeated loop.
    for timestamp in (0, 20, 500, 1000, 2000, 3000, 3500):
        points = world.at(timestamp)
        assert len(points) == 6
        for point in points:
            for source in config.sensors:
                assert math.hypot(point.state[0]-source.east, point.state[2]-source.north) < source.max_range_m


def test_endurance_workload_has_no_configured_source_or_channel_losses():
    config = raw_configuration()
    assert config["seed"] == 42
    assert all(source["loss_probability"] == source["channel_loss_probability"] == 0 for source in config["sensors"])
    assert all(source["blackout_windows"] == source["delay_windows"] == [] for source in config["sensors"])
