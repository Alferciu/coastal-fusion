"""Current bounded views never omit the independently recorded science."""

from copy import deepcopy

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation import ControlledWorld
from tests.simulation.test_interactive_simulation import local_simulator


def configuration(duration=5):
    value = ScenarioConfig(duration=duration, fusion_period=1, interactive=True)
    value.sensors = [source for source in value.sensors if source.kind == "ais"]
    value.sensors[0].period = .5
    value.sensors[0].offset = 0
    return value


def test_delta_delivery_preserves_all_records_and_frames_without_whole_history_copies(local_simulator):
    simulator, receiver = local_simulator(configuration(), history_limit=3)
    simulator.step_to(0)
    initial = receiver.view_result(snapshot_limit=3, report_limit=3)
    first_record, first_frame = initial.reports[0], initial.snapshots[0]
    original_record, original_frame = deepcopy(first_record), deepcopy(first_frame)
    simulator.step_to(.5)
    second = receiver.view_result(snapshot_limit=3, report_limit=3)
    assert len(second.reports) == 2
    assert second.reports[1].incorporated_at is None
    simulator.step_to(5)
    # No view was requested from .5 to 5: publication/storage continue anyway.
    final_view = receiver.view_result(snapshot_limit=3, report_limit=3)
    assert len(final_view.reports) <= 3 and len(final_view.snapshots) <= 3
    with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
        reports = reader.reports(limit=1000)
        frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
        assert [report.observed_at for report in reports] == [index/2 for index in range(11)]
        assert [frame.time for frame in frames if frame.time <= 5] == list(range(6))
        assert first_record == original_record and first_frame == original_frame
        assert reader.report(first_record.report_id).values == first_record.values
        assert {event["kind"] for event in reader.events() if "kind" in event} >= {"registration", "status_report"}
    initial.configuration["seed"] = 99
    assert simulator.configuration.seed != 99
    assert receiver.view_result().configuration.get("seed") != 99
    assert receiver.latest_snapshot.truth == ()


def test_delta_configuration_is_sent_only_when_an_interactive_control_changes_it(local_simulator):
    config = configuration()
    simulator, receiver = local_simulator(config)
    first = simulator.display_snapshot()["configuration"]
    assert simulator.display_snapshot()["configuration"] == first
    before = receiver.latest_snapshot
    simulator.command("vessel-1", "stop")
    second = simulator.display_snapshot()["configuration"]
    assert second is not first and len(second.control_events) == 1
    assert first.control_events == [] and config.control_events == []
    assert list(simulator.commands) == second.control_events
    detached = simulator.display_snapshot()["configuration"]
    assert detached == second and detached is not second
    second.seed = 99
    assert simulator.display_snapshot()["configuration"].seed == config.seed
    assert receiver.latest_snapshot == before  # A command is not a direct tracker update.


def test_long_recording_bounds_snapshot_references_but_retains_full_lineage(local_simulator):
    config = configuration(300)
    config.sensors[0].period = 1
    simulator, receiver = local_simulator(config, history_limit=4)
    simulator.step_to(300)
    with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
        records = [report for report in reader.reports(limit=1000) if report.track_number == "TR001"]
        frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
        final = next(frame for frame in frames if frame.time == 300).tracks[0]
        assert len(records) == 301
        assert len(final.report_ids) == 256
        assert records[0].report_id not in final.report_ids
        assert frames[0].tracks[0].report_ids == (records[0].report_id,)
        assert all(len(track.report_ids) <= 256 for frame in frames for track in frame.tracks)
    assert len(receiver.view_result(report_limit=4).reports) <= 4


def test_retained_world_queries_reuse_cache_and_do_not_modify_historical_states():
    world = ControlledWorld(configuration())
    first = world.at(1)
    assert world.at(1) is first
    motions = world._at_motions(1)
    assert world._at_motions(1) is motions
    world.at(4)
    assert world.at(1) == first
    assert world._history_times == [frame[0] for frame in world._history]
