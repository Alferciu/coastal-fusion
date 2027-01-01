"""The single ordinary demonstration exercises the full sensor/recording path."""

from tests.scientific_cases import SCIENTIFIC_FOLDER
from collections import Counter
import math

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.geometry import enu_to_wgs84
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation import ControlledWorld, SourceSimulator
from coastal_fusion.simulation_evaluation import SimulationEvaluator
from coastal_fusion.simulator import SimulatorService


# Test fixed cadence independently of the AIS equipment in the demonstration.
EXAMPLE = SCIENTIFIC_FOLDER / "cartagena_fixed_cadence.json"


def test_cartagena_example_has_six_real_routes_and_fixed_shore_sites():
    config = ScenarioConfig.load(EXAMPLE)
    config.validate(require_sources=True)
    assert len(config.vessels) == 6
    assert {source.kind for source in config.sensors} == {"radar", "ais", "eoir"}
    assert config.duration == 180 and config.seed == 42
    shore_sites = {"radar": (37.5888, -0.962), "ais": (37.604, -0.9815), "eoir": (37.5915, -0.995)}
    for sensor in config.sensors:
        lat, lon, _ = enu_to_wgs84(sensor.east, sensor.north, config.origin_latitude, config.origin_longitude)
        assert (lat, lon) == pytest.approx(shore_sites[sensor.kind], abs=2e-8)
    assert all(vessel.waypoints and vessel.process_noise == 0 for vessel in config.vessels)
    assert all(3 <= point["speed"] <= 8 for vessel in config.vessels for point in vessel.waypoints)
    world = ControlledWorld(config)
    initial = {truth.truth_id: truth for truth in world.at(0)}
    final = {truth.truth_id: truth for truth in world.at(180)}
    assert final["entering"].state[2] > initial["entering"].state[2]
    assert final["leaving"].state[2] < initial["leaving"].state[2]
    # The bend changes an initially westbound route to northbound.
    assert initial["turning"].state[1] < -4.9
    assert final["turning"].state[3] > 4.9
    separations = []
    for time in range(70, 111):
        truth = {item.truth_id: item for item in world.at(time)}
        first, second = truth["crossing-east"].state, truth["crossing-north"].state
        separations.append(math.hypot(first[0] - second[0], first[2] - second[2]))
    assert min(separations) < 40


def test_cartagena_all_vessels_are_in_coverage_with_explicit_source_outages():
    config = ScenarioConfig.load(EXAMPLE)
    generator = SourceSimulator(config, ControlledWorld(config))
    counts = {}
    for time in range(0, 181, 5):
        counts[time] = {source.kind: len(generator.generate(source, time)) for source in config.sensors}
    assert counts[0] == {"radar": 6, "ais": 6, "eoir": 6}
    assert counts[45] == {"radar": 5, "ais": 6, "eoir": 6}
    assert counts[70] == {"radar": 4, "ais": 5, "eoir": 5}
    assert counts[75] == {"radar": 5, "ais": 5, "eoir": 5}
    assert counts[110] == counts[180] == counts[0]
    assert all(row["ais"] >= 5 and row["eoir"] >= 5 for row in counts.values())


def _service_run(config, root, rate):
    receiver = ReceptionService(recording_path=root / "recordings", test_mode=True)
    receiver.activate(port=0)
    evaluator = SimulationEvaluator(config)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                 rate=rate, clock_step=1, evaluation_sink=evaluator)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        assert simulator.state == "completed" and simulator.error == ""
        path = receiver.recording_path or receiver.last_recording_path
        with RecordingReader(path) as reader:
            frames = [reader.snapshot(index) for index in range(reader.snapshot_count)
                      if reader.snapshot(index).time <= config.duration]
            reports = reader.reports(limit=5000)
            metadata = reader.metadata
        return frames, reports, metadata
    finally:
        simulator.stop()
        receiver.stop()


def test_cartagena_tcp_recordings_contributions_and_rate_independent_science(tmp_path):
    config = ScenarioConfig.load(EXAMPLE)
    first, reports, metadata = _service_run(config, tmp_path / "rate1", rate=1)
    second, repeated, repeated_metadata = _service_run(config, tmp_path / "rate10", rate=10)
    # Manual logical stepping checks scientific equivalence of the two rate
    # settings. It does not claim a measured wall-clock multiplier or UI fluency.
    assert metadata["simulation_options"]["rate"] == 1
    assert repeated_metadata["simulation_options"]["rate"] == 10
    assert metadata["simulation_configuration"] == repeated_metadata["simulation_configuration"] == config.to_dict()
    assert [frame.time for frame in first] == list(range(0, 181, 5))
    assert [frame.tracks for frame in first] == [frame.tracks for frame in second]
    assert [frame.metrics for frame in first] == [frame.metrics for frame in second]
    record_fields = ("source_id", "report_id", "observed_at", "sent_at", "received_at", "incorporated_at",
                     "status", "association", "track_number", "reason", "values", "identity", "classification", "payload_bytes")
    assert sorted(tuple(getattr(row, name) for name in record_fields) for row in reports) == sorted(
        tuple(getattr(row, name) for name in record_fields) for row in repeated)
    assert len(reports) == 636 and all(row.payload_bytes > 0 for row in reports)
    assert {row.kind for row in reports if row.association == "confirmed_update"} == {"radar", "ais"}
    optical = Counter(row.association for row in reports if row.kind == "eoir")
    assert optical["attribute_update"] > 50
    assert optical["ambiguous"] > 0
    by_time = {frame.time: frame for frame in first}
    assert sum(track.confirmed for track in by_time[10].tracks) == 6
    assert len(by_time[95].tracks) == 5
    assert sum(track.confirmed for track in by_time[130].tracks) == 6
    assert len(by_time[180].tracks) == 6
    before = next(track for track in by_time[65].tracks if track.identity == "224000006")
    after = next(track for track in by_time[130].tracks if track.identity == "224000006")
    assert before.number != after.number
    # Identity is inspected only for evaluation of the recorded result, never
    # supplied as a gate or a privileged track-association instruction.
    for vessel in config.vessels:
        assert any(track.identity == vessel.identity and track.classification is not None
                   for frame in first for track in frame.tracks)
    assert all(frame.metrics.gospa is not None and math.isfinite(frame.metrics.gospa) for frame in first)
    assert by_time[95].metrics.gospa > by_time[65].metrics.gospa
    assert by_time[180].metrics.gospa < by_time[95].metrics.gospa
    assert all(track.position_aoi is not None for frame in first for track in frame.tracks)

