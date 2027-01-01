"""Scientific sensor semantics, deterministic samples and the real TCP path."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import math

import numpy as np
import pytest

from coastal_fusion import engine
from coastal_fusion.ais_schedule import KNOT_MPS
from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation import ControlledWorld, ReferenceWorld, SourceSimulator
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.transport import LocalTcpNetwork


def stationary_configuration(duration=20):
    config = ScenarioConfig(duration=duration, fusion_period=5)
    config.vessels = [VesselConfig(initial_state=[1000, 0, 400, 0], classification="Large ship")]
    config.tracking.confirmation_hits = 1
    for sensor in config.sensors:
        sensor.period, sensor.offset = 5, 0
        sensor.bearing_std_deg = 0.01
        sensor.range_std_m = sensor.position_std_m = 0.1
        sensor.classification_accuracy = 1
    return config


def optical_samples(config, count):
    sensor = next(item for item in config.sensors if item.kind == "eoir")
    generator = SourceSimulator(config, ReferenceWorld(config))
    return [generator.generate(sensor, float(index))[0] for index in range(count)]


def test_motion_noise_is_per_vessel_truth_diffusion_not_tracking_uncertainty():
    config = stationary_configuration(10)
    config.vessels.append(VesselConfig(truth_id="quiet", initial_state=[2000, 2, 500, 1]))
    config.vessels[0].process_noise = 0.3
    world = ReferenceWorld(config)
    model = world._paths[0][1]
    # Stone Soup 1.9.1 implements q * [[dt^3/3, dt^2/2], [dt^2/2, dt]].
    expected_axis = 0.3 * np.array([[8 / 3, 2], [2, 2]])
    expected = np.zeros((4, 4))
    expected[:2, :2] = expected_axis
    expected[2:, 2:] = expected_axis
    np.testing.assert_allclose(model.covar(time_interval=timedelta(seconds=2)), expected)
    first = world.at(10)
    assert first[1].state == (2020, 2, 510, 1)
    assert first[0].state != (1000, 0, 400, 0)
    assert ReferenceWorld(config).at(10) == first
    altered_tracking = deepcopy(config)
    altered_tracking.tracking.process_noise = 10
    assert ReferenceWorld(altered_tracking).at(10) == first
    altered_seed = deepcopy(config)
    altered_seed.seed += 1
    assert ReferenceWorld(altered_seed).at(10)[0].state != first[0].state
    assert ReferenceWorld(altered_seed).at(10)[1].state == first[1].state


def test_waypoint_motion_does_not_apply_free_motion_diffusion():
    config = stationary_configuration(5)
    config.interactive = True
    config.vessels[0].waypoints = [{"east": 1200, "north": 400, "speed": 3}]
    clean = ControlledWorld(config).at(5)
    config.vessels[0].process_noise = 9
    config.seed += 1
    assert ControlledWorld(config).at(5) == clean


def test_eoir_gaussian_angular_error_scales_without_inventing_range():
    config = stationary_configuration(1023)
    optical = config.sensors[2]
    optical.bearing_std_deg = 0.2
    smaller = optical_samples(config, 1024)
    optical.bearing_std_deg = 2.0
    larger = optical_samples(config, 1024)
    true_bearing = math.atan2(400 - optical.north, 1000 - optical.east)
    error_small = np.array([float(item.observation.values[0]) - true_bearing for item in smaller])
    error_large = np.array([float(item.observation.values[0]) - true_bearing for item in larger])
    np.testing.assert_allclose(error_large, error_small * 10, atol=1e-14)
    normalized = error_large / math.radians(2.0)
    assert abs(normalized.mean()) < 0.12
    assert 0.9 < normalized.std(ddof=1) < 1.1
    assert all(len(item.observation.values) == 1 for item in smaller + larger)
    codec = SapientCodec(config)
    sample = larger[0].observation
    identifier = codec.report_id(sample.source_id, sample.observed_at, 1)
    message = codec.detection(replace(sample, report_id=identifier, object_id=identifier))
    assert message.detection_report.WhichOneof("location_oneof") == "range_bearing"
    assert not message.detection_report.range_bearing.HasField("range")
    assert not message.detection_report.range_bearing.HasField("elevation")


@pytest.mark.parametrize("truth_class", ["Large ship", "Small boat"])
def test_classifier_accuracy_one_is_exact_in_executed_tcp_configuration(truth_class):
    config = stationary_configuration(20)
    config.vessels[0].classification = truth_class
    config.sensors[2].period = 1
    result = engine.run_experiment(config)
    reports = [report for report in result.reports if report.kind == "eoir"]
    assert result.configuration["sensors"][2]["classification_accuracy"] == 1
    assert len(reports) == 21
    assert {report.classification for report in reports} == {truth_class}
    assert all(report.payload_bytes > 0 for report in reports)
    assert any(report.association == "attribute_update" for report in reports)
    assert result.snapshots[-1].tracks[0].classification == truth_class


def test_classifier_probability_and_confidence_are_independent_reproducible_parameters():
    config = stationary_configuration(1023)
    optical = config.sensors[2]
    optical.classification_accuracy = 0.65
    optical.classification_confidence = 0.9
    first = optical_samples(config, 1024)
    assert optical_samples(config, 1024) == first
    correct = sum(item.observation.classification == "Large ship" for item in first)
    # Six binomial standard deviations: a deterministic distribution check,
    # not an assertion that every finite sample must attain the configured rate.
    assert abs(correct - 1024 * 0.65) < 6 * math.sqrt(1024 * 0.65 * 0.35)
    assert 0 < correct < 1024
    assert {item.observation.classification_confidence for item in first} == {0.9}
    optical.loss_probability = 0.97
    lost = optical_samples(config, 1024)
    survivors = [item for item in lost if not item.generation_loss]
    assert 10 < len(survivors) < 55
    assert {item.observation.classification_confidence for item in survivors} == {0.9}
    assert [item.observation for item in lost] == [item.observation for item in first]
    config.seed += 1
    assert optical_samples(config, 1024) != lost


def test_reported_confidence_round_trips_and_is_kept_without_weighting_kinematics():
    config = stationary_configuration()
    config.sensors[2].classification_confidence = 0.2
    lower = engine.run_experiment(config)
    config.sensors[2].classification_confidence = 0.9
    higher = engine.run_experiment(config)
    for first, second in zip(lower.snapshots, higher.snapshots):
        assert first.tracks[0].state == second.tracks[0].state
        assert first.tracks[0].covariance == second.tracks[0].covariance
        assert first.tracks[0].classification_confidence == pytest.approx(0.2)
        assert second.tracks[0].classification_confidence == pytest.approx(0.9)
    assert lower.snapshots[-1].metrics.gospa == higher.snapshots[-1].metrics.gospa


def test_source_loss_channel_loss_and_delayed_bytes_have_distinct_timestamps(monkeypatch):
    transferred = []

    class CountedTcp(LocalTcpNetwork):
        def transfer(self, source_id, payload):
            received = super().transfer(source_id, payload)
            assert received == payload
            transferred.append((source_id, payload))
            return received

    monkeypatch.setattr(engine, "LocalTcpNetwork", CountedTcp)
    config = stationary_configuration(15)
    config.sensors[0].loss_probability = 1
    config.sensors[1].channel_loss_probability = 1
    optical = config.sensors[2]
    optical.offset, optical.period = 1, 100
    optical.send_delay, optical.delay = 2, 3
    result = engine.run_experiment(config)
    radar = [row for row in result.reports if row.kind == "radar"]
    ais = [row for row in result.reports if row.kind == "ais"]
    report = next(row for row in result.reports if row.kind == "eoir")
    assert all(row.status == "dropped_generation" and row.sent_at is None for row in radar)
    assert all(row.status == "dropped_channel" and row.sent_at == row.observed_at for row in ais)
    assert all(row.received_at is None and row.payload_bytes == 0 for row in radar + ais)
    assert (report.observed_at, report.sent_at, report.received_at, report.incorporated_at) == (1, 3, 6, 10)
    assert report.requested_delay == report.effective_delay == 3
    # Six real registration/status transfers and the one surviving detection.
    assert len(transferred) == 7


def test_delivery_jitter_is_seeded_bounded_and_does_not_move_observation_origin():
    config = stationary_configuration(20)
    optical = config.sensors[2]
    optical.delay, optical.delay_jitter = 6, 2
    generator = SourceSimulator(config, ReferenceWorld(config))
    delays = [generator.requested_delay(optical, float(index)) for index in range(128)]
    assert min(delays) >= 4 and max(delays) <= 8
    assert len(set(delays)) == len(delays)
    assert delays == [generator.requested_delay(optical, float(index)) for index in range(128)]
    config.seed += 1
    changed = SourceSimulator(config, ReferenceWorld(config))
    assert delays != [changed.requested_delay(optical, float(index)) for index in range(128)]


def test_six_second_eoir_delay_is_accepted_when_origin_is_still_causal():
    config = stationary_configuration(15)
    config.sensors = [config.sensors[0], config.sensors[2]]
    radar, optical = config.sensors
    radar.period = optical.period = 100
    optical.offset, optical.delay = 1, 6
    result = engine.run_experiment(config)
    report = next(row for row in result.reports if row.kind == "eoir")
    assert (report.observed_at, report.received_at, report.incorporated_at) == (1, 7, 10)
    assert report.association == "attribute_update"
    snapshot = next(frame for frame in result.snapshots if frame.time == 10)
    track = snapshot.tracks[0]
    assert (track.last_kinematic_at, track.position_aoi) == (0, 10)
    assert (track.classification_at, track.classification_aoi) == (1, 9)
    assert snapshot.last_processed_at == track.internal_time == 1
    assert result.snapshots[1].tracks[0].classification is None


def test_six_second_eoir_delay_is_oos_after_newer_source_not_a_loss_or_gate():
    config = stationary_configuration(20)
    config.sensors[2].delay = 6
    result = engine.run_experiment(config)
    optical = [row for row in result.reports if row.kind == "eoir" and row.received_at is not None]
    assert optical
    assert {row.status for row in optical} == {"rejected_out_of_sequence"}
    assert all("precedes processed origin" in row.reason for row in optical)
    assert all(row.association == "" and row.track_number is None and row.incorporated_at is None for row in optical)
    assert all(row.received_at - row.observed_at == 6 for row in optical)
    assert result.snapshots[-1].tracks[0].classification is None
    assert result.snapshots[-1].metrics.dropped_count == 0
    assert result.snapshots[-1].metrics.rejected_count == len(optical)


def test_ambiguous_optical_bearing_is_recorded_without_truth_association():
    config = stationary_configuration(5)
    config.sensors = [config.sensors[0], config.sensors[2]]
    config.sensors[1].east = config.sensors[1].north = 0
    config.vessels = [VesselConfig(truth_id="near", initial_state=[1000, 0, 400, 0]),
                      VesselConfig(truth_id="far", initial_state=[2000, 0, 800, 0])]
    result = engine.run_experiment(config)
    optical = [row for row in result.reports if row.kind == "eoir"]
    assert optical and {row.association for row in optical} == {"ambiguous"}
    assert all("Several confirmed tracks" in row.reason and row.track_number is None for row in optical)
    assert len(result.snapshots[-1].tracks) == 2
    assert all(track.classification is None for track in result.snapshots[-1].tracks)


def test_all_five_ais_equipment_modes_follow_their_schedule_over_service_tcp(tmp_path):
    config = stationary_configuration(31)
    config.sensors = [SensorConfig(kind="ais", name="AIS schedule check", period=7)]
    equipment = ("fixed", "A", "B_SO", "B_CS", "none")
    config.vessels = [VesselConfig(
        truth_id=f"vessel-{index}", identity=f"22400000{index + 1}",
        initial_state=[1000 + index * 800, 10 * KNOT_MPS, 400, 0], ais_class=mode,
        classification="Large ship" if index % 2 else "Small boat",
    ) for index, mode in enumerate(equipment)]
    receiver = ReceptionService(recording_path=tmp_path / "recordings", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(31)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            rows = reader.reports(limit=1000)
            origins = {mode: [row.observed_at for row in rows if row.identity == vessel.identity]
                       for mode, vessel in zip(equipment, config.vessels)}
            assert origins == {"fixed": [0, 7, 14, 21, 28], "A": [0, 10, 20, 30],
                               "B_SO": [0, 30], "B_CS": [0, 30], "none": []}
            assert reader.metadata["simulation_configuration"]["sensors"][0]["period"] == 7
            assert all(row.payload_bytes > 0 and row.received_at is not None for row in rows)
    finally:
        simulator.stop()
        receiver.stop()


def test_classifier_one_and_declared_confidence_survive_service_tcp_and_sqlite(tmp_path):
    config = stationary_configuration(10)
    config.sensors[2].classification_confidence = 0.9
    receiver = ReceptionService(recording_path=tmp_path / "recordings", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(10)
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            executed = reader.metadata["simulation_configuration"]["sensors"][2]
            assert executed["classification_accuracy"] == 1
            assert executed["classification_confidence"] == 0.9
            reports = [row for row in reader.reports(limit=1000) if row.kind == "eoir"]
            assert reports and {row.classification for row in reports} == {"Large ship"}
            frame = next(reader.snapshot(index) for index in range(reader.snapshot_count)
                         if reader.snapshot(index).time == 10)
            assert frame.tracks[0].classification == "Large ship"
            assert frame.tracks[0].classification_confidence == pytest.approx(0.9)
            assert frame.tracks[0].classification_at == 10
    finally:
        simulator.stop()
        receiver.stop()

