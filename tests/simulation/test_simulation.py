from copy import deepcopy
from dataclasses import fields
import math
import threading

import numpy as np
import pytest
from stonesoup.models.measurement.linear import LinearGaussian
from stonesoup.models.measurement.nonlinear import Cartesian2DToBearing, CartesianToBearingRange
from stonesoup.types.groundtruth import GroundTruthState

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Observation
from coastal_fusion.simulation import ControlledWorld, ReferenceWorld, SourceSimulator


def simulator(config):
    return SourceSimulator(config, ReferenceWorld(config))


def test_sources_use_stonesoup_measurement_models_and_public_observations():
    config = ScenarioConfig(duration=5)
    source = simulator(config)
    expected = {"radar": CartesianToBearingRange, "ais": LinearGaussian,
                "eoir": Cartesian2DToBearing}
    names = {field.name for field in fields(Observation)}
    assert not names & {"truth", "truth_id", "groundtruth", "groundtruth_path", "state"}
    for sensor in config.sensors:
        assert isinstance(source.models[sensor.source_id], expected[sensor.kind])
        report = source.generate(sensor, 0)[0].observation
        assert isinstance(report, Observation)
        assert report.report_id == report.object_id == ""
        assert report.identity == (config.vessels[0].identity if sensor.kind == "ais" else None)
        assert report.classification is None or sensor.kind == "eoir"


def test_truth_grid_is_independent_of_sensor_and_fusion_cadence():
    first = ScenarioConfig(duration=12, fusion_period=5)
    first.vessels[0].process_noise = 0.3
    first.vessels[0].manoeuvres = [{"time": 4.5, "east_velocity": -2, "north_velocity": 3}]
    second = deepcopy(first)
    second.fusion_period = 0.7
    for sensor in second.sensors:
        sensor.period = 0.3
        sensor.offset = 0.1
    world_first, world_second = ReferenceWorld(first), ReferenceWorld(second)
    assert isinstance(world_first._paths[0][3][0], GroundTruthState)
    assert world_first._paths[0][2] == world_second._paths[0][2]
    for time in (0, 0.3, 1, 4.5, 4.7, 7.1, 12):
        assert world_first.at(time) == world_second.at(time)


def test_truth_queries_do_not_consume_motion_randomness():
    config = ScenarioConfig(duration=10)
    config.vessels[0].process_noise = 0.5
    world = ReferenceWorld(config)
    before = world.at(7.4)
    world.at(2.3)
    world.at(9.2)
    assert world.at(7.4) == before


def test_manoeuvre_applies_at_its_origin_and_precedes_future_motion():
    config = ScenarioConfig(duration=10)
    config.vessels[0].initial_state = [0, 1, 0, 2]
    config.vessels[0].manoeuvres = [{"time": 2.5, "east_velocity": 3, "north_velocity": -1}]
    world = ReferenceWorld(config)
    assert world.at(2.5)[0].state == pytest.approx((2.5, 3, 5, -1))
    assert world.at(3.5)[0].state == pytest.approx((5.5, 3, 4, -1))


@pytest.mark.parametrize("noise", [0, 0.4])
def test_zero_time_manoeuvre_applies_before_initial_observation_in_both_worlds(noise):
    config = ScenarioConfig(duration=5)
    config.vessels[0].initial_state = [0, 1, 0, 2]
    config.vessels[0].process_noise = noise
    config.vessels[0].manoeuvres = [{"time": 0, "east_velocity": 3, "north_velocity": -1}]
    for world in (ReferenceWorld(config), ControlledWorld(config)):
        assert world.at(0)[0].state == pytest.approx((0, 3, 0, -1))


def test_noise_free_timed_manoeuvres_have_identical_truth_in_both_worlds():
    config = ScenarioConfig(duration=7)
    config.vessels[0].initial_state = [0, 1, 0, 2]
    config.vessels[0].manoeuvres = [
        {"time": 0, "east_velocity": 3, "north_velocity": -1},
        {"time": 2.5, "east_velocity": -2, "north_velocity": 4},
    ]
    reference, controlled = ReferenceWorld(config), ControlledWorld(config)
    for time in (0, 0.5, 1, 2.5, 3, 7):
        assert controlled.at(time) == reference.at(time)


def test_measurement_noise_is_independent_of_loss_delay_and_other_sources():
    first = ScenarioConfig(duration=10)
    second = deepcopy(first)
    second.sensors = [second.sensors[0]]
    second.sensors[0].loss_probability = 0.9
    second.sensors[0].channel_loss_probability = 0.8
    second.sensors[0].delay = 20
    second.sensors[0].delay_jitter = 5
    second.sensors[0].blackout_windows = [[0, 10]]
    left, right = simulator(first), simulator(second)
    for origin in (0, 5, 10):
        assert left.generate(first.sensors[0], origin)[0].observation == (
            right.generate(second.sensors[0], origin)[0].observation
        )
        assert right.generate(second.sensors[0], origin)[0].generation_loss


def test_source_loss_and_channel_loss_are_separate_independent_decisions():
    config = ScenarioConfig(duration=5)
    sensor = config.sensors[0]
    source = simulator(config)
    sensor.loss_probability, sensor.channel_loss_probability = 1, 0
    report = source.generate(sensor, 0)[0]
    assert report.generation_loss and not report.channel_loss
    sensor.loss_probability, sensor.channel_loss_probability = 0, 1
    report = source.generate(sensor, 0)[0]
    assert not report.generation_loss and report.channel_loss


def test_blackout_and_delay_window_endpoints_are_inclusive():
    config = ScenarioConfig(duration=30)
    sensor = config.sensors[0]
    sensor.blackout_windows = [[10, 20]]
    sensor.delay = 2
    sensor.delay_windows = [{"start": 10, "end": 20, "delay": 25}]
    source = simulator(config)
    for origin, blocked, delay in ((9, False, 2), (10, True, 25),
                                   (20, True, 25), (21, False, 2)):
        assert source.generate(sensor, origin)[0].generation_loss is blocked
        assert source.requested_delay(sensor, origin) == delay


def test_heading_is_true_north_azimuth_and_bearing_remains_absolute():
    config = ScenarioConfig(duration=1)
    config.vessels[0].initial_state = [0, 0, 1000, 0]
    sensor = config.sensors[0]
    sensor.heading_deg, sensor.fov_deg = 0, 20
    sensor.bearing_std_deg = 1e-7
    source = simulator(config)
    assert source.generate(sensor, 0)[0].observation.values[0] == pytest.approx(math.pi / 2, abs=1e-7)
    sensor.heading_deg = 180
    assert source.generate(sensor, 0) == []


def test_empty_world_and_pre_cancelled_world_are_safe():
    config = ScenarioConfig(duration=5)
    config.vessels = []
    world = ReferenceWorld(config)
    assert world.at(5) == ()
    assert simulator(config).generate(config.sensors[0], 0) == []
    config = ScenarioConfig(duration=5)
    cancellation = threading.Event()
    cancellation.set()
    world = ReferenceWorld(config, cancellation)
    assert len(world._paths[0][3]) == 1


def test_exact_source_position_has_no_angular_measurement_but_ais_remains_valid():
    config = ScenarioConfig(duration=1)
    config.vessels[0].initial_state = [0, 0, 0, 0]
    for sensor in config.sensors:
        sensor.east = sensor.north = 0
        sensor.heading_deg, sensor.fov_deg = 180, 1
    source = simulator(config)
    for sensor in config.sensors:
        reports = source.generate(sensor, 0)
        assert len(reports) == (1 if sensor.kind == "ais" else 0)
