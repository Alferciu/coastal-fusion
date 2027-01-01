"""Second stabilization: actual TCP lifecycle, causal time and recovery contracts."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.recording import RecordingReader
from coastal_fusion.reception import ReceptionService
from coastal_fusion.session_protocol import SessionClient
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.simulation_evaluation import SimulationEvaluator
from tests.reception.test_reception_service import Source, configuration, wait_for
from tests.scientific_cases import SCIENTIFIC_FOLDER


def _detect(source, origin, *, identity=None, classification=None, **position):
    if source.sensor.kind == "ais":
        position["identity"] = identity
    if source.sensor.kind == "eoir":
        position["classification"] = classification
    return source.detection(origin, **position)


def _receiver(tmp_path, config=None):
    result = ReceptionService(config, recording_path=tmp_path / "sessions", test_mode=True)
    result.activate(port=0)
    return result


def test_stopping_receiver_clears_only_live_situation_and_freezes_counters(tmp_path):
    receiver = _receiver(tmp_path)
    config = configuration()
    sources = []
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            sources = [Source(receiver, config, sensor) for sensor in config.sensors]
            for source in sources:
                _detect(source, 0, identity="224000001")
            control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
            assert len(receiver.sources()) == 3 and receiver.latest_snapshot.tracks
            saved_path = receiver.recording_path
            receiver.stop()
        stopped = receiver.statistics()
        time.sleep(.08)
        assert receiver.statistics() == stopped
        assert receiver.sources() == []
        assert receiver.latest_snapshot is None
        assert receiver.view_result().state == "stopped"
        assert receiver.view_result().reports == receiver.view_result().snapshots == []
        assert stopped["connections"] == stopped["sources"] == stopped["snapshot_cache"] == stopped["report_cache"] == 0
        with RecordingReader(saved_path) as reader:
            assert reader.report_count == 3 and reader.snapshot_count == 1
            assert reader.snapshot(0).tracks
            assert len([event for event in reader.events() if event.get("kind") == "source_disconnected"]) == 3
        receiver.activate(port=0)
        assert receiver.sources() == [] and receiver.latest_snapshot is None
        assert receiver.statistics()["frames_received"] == 0
        assert receiver.recording_path != saved_path
    finally:
        for source in sources:
            source.close()
        receiver.stop()


@pytest.mark.parametrize("policy", ("reference", "available"))
def test_stopping_simulator_emits_no_more_products_and_receiver_coasts_to_expiry(tmp_path, monkeypatch, policy):
    import select
    from coastal_fusion import simulator as simulator_module

    config = configuration()
    config.temporal_mode = policy
    config.fusion_period = .1
    config.tracking.confirmation_hits = 2
    config.tracking.timeout = .35
    for sensor in config.sensors:
        sensor.period, sensor.offset = .1, 0
    receiver = _receiver(tmp_path)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, continuous=True, rate=10)
    drain = threading.Event()
    disconnected = receiver._disconnected

    def delay_eof(*args):
        # Hold the source handlers until the simulator waits for the TCP
        # closes. This forces the event order that used to lose records.
        if drain.wait(timeout=5):
            disconnected(*args)

    def wait_for_closes(readers, writers, failed, timeout):
        if timeout > 0 and any(isinstance(reader, socket.socket) for reader in readers):
            drain.set()
        return select.select(readers, writers, failed, timeout)

    monkeypatch.setattr(receiver, "_disconnected", delay_eof)
    monkeypatch.setattr(simulator_module, "select", SimpleNamespace(select=wait_for_closes))
    try:
        simulator.start()
        wait_for(lambda: receiver.latest_snapshot is not None and any(track.confirmed for track in receiver.latest_snapshot.tracks))
        simulator.stop()
        assert drain.is_set() and all(not source["connected"] for source in receiver.sources())
        stopped_wall = time.time()
        delivered = len(simulator.recent_reports)
        logical_time = simulator.current_time
        wait_for(lambda: len(receiver.sources()) == 3 and not any(source["connected"] for source in receiver.sources()))
        assert receiver.is_active and receiver.statistics()["effective_clock_mode"] == "waiting"
        assert receiver.latest_snapshot.tracks == ()
        assert len(simulator.recent_reports) == delivered and simulator.current_time == logical_time
        with RecordingReader(receiver.last_recording_path) as reader:
            tail = [reader.snapshot(index) for index in range(reader.snapshot_count) if reader.snapshot(index).time > logical_time]
            assert any(frame.tracks and all(track.predicted for track in frame.tracks) for frame in tail)
            assert tail[-1].tracks == ()
            assert all(not frame.truth and frame.metrics.gospa is None for frame in tail)
            later = reader.connection.execute("SELECT content FROM frames WHERE direction='source_to_receiver' AND wall_received>?", (stopped_wall,)).fetchall()
            assert not any(row[0] == "detection_report" for row in later)
            events = reader.events()
            assert len([event for event in events if event.get("kind") == "source_disconnected"]) == 3
            assert any(event.get("kind") == "track_expired" for event in events)
            wire = dict(reader.connection.execute("SELECT content,COUNT(*) FROM frames WHERE direction='source_to_receiver' GROUP BY content").fetchall())
            evidence = dict(stop_returned_wall=stopped_wall, simulator_stopped_time=logical_time,
                receiver_still_active=receiver.is_active, post_stop_source_frames=[row[0] for row in later],
                post_stop_detection_reports=sum(row[0] == "detection_report" for row in later),
                wire_source_frames=wire, sources=receiver.sources(), events=events,
                receiver_recording=str(receiver.last_recording_path), final_snapshot_time=receiver.latest_snapshot.time,
                final_tracks=len(receiver.latest_snapshot.tracks))
            (tmp_path / "tcp-stop-evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    finally:
        drain.set()
        simulator.stop()
        receiver.stop()


def test_concurrent_radar_ais_eoir_equal_origins_and_unordered_arrival_are_deterministic(tmp_path):
    outputs = []
    for attempt in range(2):
        receiver = _receiver(tmp_path / str(attempt))
        config = configuration()
        config.tracking.confirmation_hits = 2
        sources = []
        try:
            with SessionClient(receiver.control_endpoint) as control:
                control.begin(config)
                control.begin_step(2)
                sources = [Source(receiver, config, sensor) for sensor in config.sensors]
                barrier = threading.Barrier(3)
                def send(source):
                    barrier.wait(timeout=2)
                    # Each TCP stream is ordered; observations across streams and
                    # within this cycle deliberately arrive with decreasing origins.
                    for origin in (2, 0, 1):
                        _detect(source, origin, identity="224000001", classification="Small boat")
                with ThreadPoolExecutor(max_workers=3) as workers:
                    list(workers.map(send, reversed(sources) if attempt else sources))
                control.commit_step(2, {source.sensor.source_id: 5 for source in sources})
                control.begin_step(3)
                control.commit_step(3)
                assert receiver.current_time == 3 and receiver.statistics()["error"] == ""
                rows = receiver.view_result().reports
                assert len(rows) == 9 and all(row.status == "incorporated" for row in rows)
                outputs.append((replace(receiver.latest_snapshot, execution_id=None, local_time=None), sorted((row.report_id, row.track_number, row.association) for row in rows)))
        finally:
            for source in sources:
                source.close()
            receiver.stop()
    assert outputs[0] == outputs[1]


def test_compatible_observations_recover_lost_without_using_mmsi_or_object_identity(tmp_path):
    receiver = _receiver(tmp_path)
    config = configuration()
    config.tracking.confirmation_hits = 2
    config.sensors[0].period = 3.
    sources = []
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            sources = [Source(receiver, config, sensor) for sensor in config.sensors[:2]]
            for source in sources:
                _detect(source, 0, identity="224000001")
            control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
            control.begin_step(1)
            for source in sources:
                _detect(source, 1, east=1002, north=501, identity="224000001")
            control.commit_step(1, {source.sensor.source_id: 1 for source in sources})
            number = receiver.latest_snapshot.tracks[0].number
            assert receiver.latest_snapshot.tracks[0].confirmed
            control.begin_step(21)
            control.commit_step(21)
            assert receiver.latest_snapshot.tracks[0].status == "lost"
            control.begin_step(22)
            for source in sources:
                _detect(source, 22, east=1044, north=522, identity="225999999")
            control.commit_step(22, {source.sensor.source_id: 1 for source in sources})
            tracks = receiver.latest_snapshot.tracks
            assert len(tracks) == 1 and tracks[0].number == number and not tracks[0].predicted
            assert tracks[0].identity == "225999999"
            assert all(row.association == "confirmed_update" for row in receiver.view_result().reports[-2:])
            # A large innovation cannot be overridden by the identical new MMSI.
            control.begin_step(23)
            sources[1].detection(23, east=50000, north=50000, identity="225999999")
            control.commit_step(23, {sources[1].sensor.source_id: 1})
            assert receiver.view_result().reports[-1].association == "new_candidate"
            assert receiver.view_result().reports[-1].track_number != number
            control.begin_step(54)
            control.commit_step(54)
            assert receiver.latest_snapshot.tracks == ()
            control.begin_step(55)
            sources[1].detection(55, east=1110, north=555, identity="225999999")
            control.commit_step(55, {sources[1].sensor.source_id: 1})
            assert receiver.latest_snapshot.tracks[0].number not in {number, "TR002"}
    finally:
        for source in sources:
            source.close()
        receiver.stop()


def test_only_clock_owner_can_reset_step_pause_or_end_automatic_simulated_session(tmp_path):
    receiver = _receiver(tmp_path)
    try:
        with SessionClient(receiver.control_endpoint) as owner, SessionClient(receiver.control_endpoint) as stranger:
            owner.begin(configuration())
            session = receiver.session_id
            with pytest.raises(RuntimeError, match="clock owner"):
                stranger.begin(configuration())
            stranger.session_id = session
            for call in (lambda: stranger.begin_step(1), lambda: stranger.pause(), lambda: stranger.end()):
                with pytest.raises(RuntimeError, match="clock owner"):
                    call()
            owner.begin_step(0)
            owner.commit_step(0)
            assert receiver.session_id == session and receiver.current_time == 0
    finally:
        receiver.stop()


def test_late_and_out_of_sequence_reports_keep_their_four_distinct_times(tmp_path):
    receiver = _receiver(tmp_path)
    config = configuration()
    source = None
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            source = Source(receiver, config, config.sensors[1])
            control.commit_step(0, {source.sensor.source_id: 2})
            delayed = source.observation(2, identity="224000001")
            control.begin_step(4, {source.sensor.source_id: {delayed.report_id: 3}})
            source.send(source.codec.detection(delayed))
            control.commit_step(4, {source.sensor.source_id: 1})
            control.begin_step(5)
            old_report = source.detection(1, identity="224000001")
            control.commit_step(5, {source.sensor.source_id: 1})
            with RecordingReader(receiver.recording_path) as reader:
                admitted, rejected = reader.report(delayed.report_id), reader.report(old_report)
            assert (admitted.observed_at, admitted.sent_at, admitted.received_at, admitted.incorporated_at) == (2, 3, 4, 4)
            assert rejected.status == "rejected_out_of_sequence" and rejected.incorporated_at is None
            assert receiver.latest_snapshot.tracks[0].position_aoi == 3
            assert receiver.current_time == 5 and receiver.statistics()["error"] == ""
    finally:
        if source is not None:
            source.close()
        receiver.stop()


def test_false_track_cost_includes_prediction_and_lost_and_history_survives_drop(tmp_path):
    config = configuration()
    config.vessels = []
    config.tracking.confirmation_hits, config.tracking.timeout = 2, 3
    receiver = _receiver(tmp_path)
    evaluator = SimulationEvaluator(config)
    source = None
    history = []
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            evaluator.bind_session(control)
            for second in (0, 1, 2, 8, 12, 31, 32):
                control.begin_step(second)
                expected = {}
                if second == 0:
                    source = Source(receiver, config, config.sensors[1])
                if second <= 1:
                    source.detection(second)
                    expected[source.sensor.source_id] = 3 if second == 0 else 1
                reply = control.commit_step(second, expected)
                for frame in reply["snapshots"]:
                    history.append(evaluator(frame, ()))
            assert history[0].metrics.candidate_count == 1 and history[0].metrics.false == 0
            assert [frame.time for frame in history] == list(range(33))
            for frame in history[1:32]:
                assert frame.metrics.confirmed_count == 1 and frame.metrics.false == 5000
                assert frame.metrics.gospa == pytest.approx(5000**.5)
            assert history[8].tracks[0].status == "coasting"
            assert history[20].tracks[0].status == "coasting"
            assert history[21].tracks[0].status == "lost"
            assert history[31].tracks[0].position_aoi == 30
            assert history[32].tracks == () and history[32].metrics.false == history[32].metrics.gospa == 0
            with RecordingReader(receiver.recording_path) as reader:
                recorded = [reader.snapshot(index) for index in range(reader.snapshot_count)]
                assert [frame.metrics.false for frame in recorded] == [0] + [5000]*31 + [0]
                assert recorded[1].metrics.false == history[1].metrics.false
    finally:
        evaluator.finish(config, receiver.current_time)
        if source is not None:
            source.close()
        receiver.stop()


def test_external_utc_source_with_future_epoch_is_rejected_without_reanchoring_clock(tmp_path):
    public = {"epoch": (datetime.now(timezone.utc)-timedelta(seconds=.15)).isoformat(), "fusion_period": .1}
    receiver = ReceptionService(public, recording_path=tmp_path/"normal")
    receiver.activate(port=0)
    source = None
    try:
        config = configuration()
        # A sensor ten days ahead is not silently aligned with local receipt UTC.
        config.epoch = (datetime.now(timezone.utc)+timedelta(days=10)).isoformat()
        source = Source.__new__(Source)
        source.sensor, source.codec = config.sensors[0], SapientCodec(config)
        import socket
        from coastal_fusion.transport import receive_payload
        source.socket = socket.create_connection(receiver.endpoint, timeout=3)
        source.send(source.codec.registration(source.sensor, 0))
        acknowledgement = source.codec.parse(receive_payload(source.socket))
        assert not acknowledgement.registration_ack.acceptance
        before = receiver.current_time
        time.sleep(.12)
        assert receiver.current_time == before and receiver.latest_snapshot is None
        assert receiver.statistics()["messages_rejected"] == 1
        # Invalid traffic does not start scientific time. A valid source starts
        # reception with the same UTC/monotonic calibration, not the future one.
        source.close()
        source = Source(receiver, configuration())
        wait_for(lambda: receiver.current_time > before)
        assert receiver.current_time < 10 and receiver.statistics()["effective_clock_mode"] == "realtime"
        assert receiver.statistics()["messages_rejected"] == 1 and receiver.statistics()["error"] == ""
    finally:
        if source is not None:
            source.close()
        receiver.stop()


@pytest.mark.parametrize("scenario", [None, SCIENTIFIC_FOLDER / "v4_harbour.json"])
def test_seed_changes_measurements_but_keeps_fixed_layout_and_deterministic_truth(scenario):
    config = ScenarioConfig.load(scenario) if scenario else ScenarioConfig()
    config.duration = 12
    config.recorded_until = None
    before = deepcopy(config.to_dict())
    first = run_experiment(config)
    repeated = run_experiment(deepcopy(config))
    assert first.semantic_fingerprint() == repeated.semantic_fingerprint()
    changed = deepcopy(config)
    changed.seed += 1
    other = run_experiment(changed)
    assert [row.values for row in first.reports] != [row.values for row in other.reports]
    assert [frame.truth for frame in first.snapshots] == [frame.truth for frame in other.snapshots]
    assert config.to_dict() == before
    assert changed.to_dict()["vessels"] == before["vessels"] and changed.to_dict()["sensors"] == before["sensors"]


def test_seed_has_no_visible_effect_when_no_random_product_or_motion_is_exercised():
    config = ScenarioConfig(duration=6)
    for vessel in config.vessels:
        vessel.radar_enabled = vessel.ais_enabled = vessel.eoir_enabled = False
    first = run_experiment(config)
    config.seed += 1
    second = run_experiment(config)
    assert first.reports == second.reports == []
    assert first.snapshots == second.snapshots

