"""Available-group coordination over TCP."""
from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Observation, ReportRecord
from coastal_fusion.recording import RecordingReader
from coastal_fusion.reception import ReceptionService
from coastal_fusion.simulator import SimulatorService
from coastal_fusion.temporal import PublicGroupGate
import coastal_fusion.reception as reception_module
from tests.reception.test_available_tcp_processing import (
    available_configuration, commit_initial, public_input_configuration, tcp_session,
)
from tests.reception.test_reception_service import Source, wait_for


def gate_pair(origin, *, received=None, kind="radar", report="one"):
    received = origin if received is None else received
    observation = Observation("source", kind, report, report, origin,
        (0., 1000.) if kind == "radar" else (1000., 500.), received_at=received)
    record = ReportRecord(report, "source", kind, origin, None, None,
        received_at=received, status="pending_fusion")
    return observation, record


def test_gate_rejects_late_input_without_reopening_or_interrupting_clock():
    gate = PublicGroupGate(.25)
    first, record = gate_pair(10)
    gate.receive(first, record, now=10)
    assert gate.advance(10).pairs == ()
    assert gate.advance(10.25).pairs == ((first, record),)
    gate.retire_frontier(10)
    late, late_record = gate_pair(9, received=10.3, report="late")
    decision = gate.receive(late, late_record, now=10.3).rejections[0]
    assert decision.status == "rejected_out_of_sequence"
    assert decision.decision_at == 10.3
    assert gate.pending_group_count == gate.pending_report_count == 0
    assert gate.advance(11).pairs == ()
    assert gate._clock == 11


def test_invalid_input_validation_does_not_advance_gate_clock_or_allocate():
    gate = PublicGroupGate(.25)
    gate.advance(1)
    with pytest.raises(ValueError, match="received after its observation"):
        gate.receive(*gate_pair(3, received=2), now=2)
    assert gate._clock == 1
    assert gate.pending_group_count == 0
    gate.advance(1.5)
    assert gate._clock == 1.5


def test_receipt_window_accepts_boundary_and_rejects_late_member():
    gate = PublicGroupGate(.52)
    first = gate_pair(1, received=1.1)
    on_boundary = gate_pair(1, received=1.62, report="boundary")
    gate.receive(*first, now=1.1)
    assert gate.advance(1.619999).pairs == ()
    gate.receive(*on_boundary, now=1.62)
    assert gate.advance(1.62).pairs == (on_boundary, first)
    gate.retire_frontier(1)
    late = gate_pair(1, received=1.620001, report="later")
    assert gate.receive(*late, now=1.620001).rejections[0].status == "rejected_group_closed"
    assert gate.pending_group_count == gate.pending_report_count == 0


def test_capacity_rejection_does_not_create_a_group():
    gate = PublicGroupGate(.52, max_reports=1)
    first = gate_pair(0)
    gate.receive(*first, now=0)
    full = gate_pair(.2, report="full")
    assert gate.receive(*full, now=.2).rejections[0].status == "rejected_capacity"
    assert gate.pending_group_count == gate.pending_report_count == 1
    assert gate.advance(.52).pairs == (first,)
    assert gate.next_deadline is None


def initialize_two(control, radar):
    points = [radar.observation(1, sequence=index, east=east)
              for index, east in enumerate((1000, 10000), 1)]
    control.begin_step(1)
    for point in points:
        radar.send(radar.codec.detection(point))
    control.commit_step(1, {radar.sensor.source_id: 2})
    control.begin_step(2)
    control.commit_step(2)


def track_number_near(receiver, east):
    frame = receiver.latest_snapshot
    return min(frame.tracks, key=lambda track: abs(track.state[0]-east)).number


def test_earlier_bearing_group_does_not_expire_a_track_with_blocked_valid_position(tmp_path):
    config = available_configuration(period=1, group_wait=.25, kinds=("radar", "ais", "eoir"))
    config.tracking.timeout = 5
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, sources):
        radar, ais, eoir = sources
        commit_initial(control, sources, detections=False)
        initialize_two(control, radar)
        number_a, number_b = track_number_near(receiver, 1000), track_number_near(receiver, 10000)
        point = ais.observation(5.8, sequence=1, east=10000, identity="224000002")
        control.begin_step(5.85)
        ais.send(ais.codec.detection(point))
        control.commit_step(5.85, {ais.sensor.source_id: 1})
        bearing = eoir.observation(5.7, sequence=1, east=10000)
        control.begin_step(5.9)
        eoir.send(eoir.codec.detection(bearing))
        control.commit_step(5.9, {eoir.sensor.source_id: 1})
        control.begin_step(6.11)
        control.commit_step(6.11)
        ledger = receiver._coordinator.tracker._tracks
        assert number_b in ledger and ledger[number_b].last_kinematic_at == 1
        assert number_a not in ledger
        with RecordingReader(receiver.recording_path) as reader:
            pending = reader.report(point.report_id)
            assert pending.status == "pending_fusion" and pending.incorporated_at is None
        control.begin_step(7)
        control.commit_step(7)
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(point.report_id)
            assert row.track_number == number_b and row.association == "confirmed_update"
            assert row.observed_at == 5.8 and row.received_at == 5.85
            assert row.incorporated_at == pytest.approx(6.15)
            assert not any(event["kind"] == "track_expired" and event["track_number"] == number_b
                           for event in reader.events())
        track = next(track for track in receiver.latest_snapshot.tracks if track.number == number_b)
        assert track.last_kinematic_at == 5.8 and track.position_aoi == pytest.approx(1.2)


@pytest.mark.parametrize("disconnect", [False, True])
def test_partial_group_protects_only_compatible_tracks_without_global_retention(tmp_path, disconnect):
    config = available_configuration(period=1, group_wait=.25, kinds=("radar", "ais"))
    config.tracking.timeout = 5
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, sources):
        radar, _ais = sources
        commit_initial(control, sources, detections=False)
        initialize_two(control, radar)
        number_a, number_b = track_number_near(receiver, 1000), track_number_near(receiver, 10000)
        point = radar.observation(5.9, sequence=1, east=1000)
        control.begin_step(5.9)
        radar.send(radar.codec.detection(point))
        control.commit_step(5.9, {radar.sensor.source_id: 1})
        if disconnect:
            radar.close()
            wait_for(lambda: not next(row for row in receiver.sources()
                if row["source_id"] == radar.sensor.source_id)["connected"])
        control.begin_step(6.1)
        control.commit_step(6.1)
        assert number_a in receiver._coordinator.tracker._tracks
        assert number_b not in receiver._coordinator.tracker._tracks
        assert receiver._coordinator.tracker._tracks[number_a].last_kinematic_at == 1
        control.begin_step(7)
        control.commit_step(7)
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(point.report_id)
            assert row.track_number == number_a and row.incorporated_at == pytest.approx(6.15)
            expirations = [event for event in reader.events() if event["kind"] == "track_expired"]
            assert [(event["track_number"], event["time"]) for event in expirations] == [(number_b, 6.1)]


def test_late_report_over_tcp_rejects_normally_then_receives_new_valid_group(tmp_path):
    config = available_configuration(period=1, group_wait=.25, kinds=("radar", "ais"))
    config.tracking.timeout = 25
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, sources):
        radar, ais = sources
        commit_initial(control, sources, detections=False)
        initialize_two(control, radar)
        point = radar.observation(10, sequence=1, east=1000)
        control.begin_step(10)
        radar.send(radar.codec.detection(point))
        control.commit_step(10, {radar.sensor.source_id: 1})
        late = ais.observation(9, sequence=1, east=10000, identity="224000002")
        control.begin_step(10.3)
        ais.send(ais.codec.detection(late))
        control.commit_step(10.3, {ais.sensor.source_id: 1})
        assert receiver.current_time == 10.3
        assert not receiver.statistics()["error"]
        fresh = ais.observation(11, sequence=2, east=10000, identity="224000002")
        control.begin_step(11)
        ais.send(ais.codec.detection(fresh))
        control.commit_step(11, {ais.sensor.source_id: 1})
        control.begin_step(11.25)
        control.commit_step(11.25)
        with RecordingReader(receiver.recording_path) as reader:
            rejected = reader.report(late.report_id)
            assert rejected.status == "rejected_out_of_sequence"
            assert rejected.decision_at == 10.3 and rejected.incorporated_at is None
            assert reader.report(fresh.report_id).status == "incorporated"
            assert not any(row.status == "pending_fusion" for row in reader.reports(limit=100))
        assert receiver.statistics()["pending_observations"] == 0


def test_processing_revision_changes_after_decision_without_new_frame_or_publication(tmp_path):
    config = available_configuration(period=5, group_wait=.25, kinds=("radar",))
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        radar = sources[0]
        commit_initial(control, sources, detections=False)
        point = radar.observation(.5)
        control.begin_step(.5)
        radar.send(radar.codec.detection(point))
        control.commit_step(.5, {radar.sensor.source_id: 1})
        wait_for(lambda: receiver.statistics()["frames_received"] == 3)
        before = receiver.statistics()
        assert before["processing_revision"] == 0
        assert receiver.view_result().reports[-1].status == "pending_fusion"
        assert receiver.latest_snapshot.time == 0
        control.begin_step(.75)
        control.commit_step(.75)
        after = receiver.statistics()
        assert after["frames_received"] == before["frames_received"]
        assert after["processing_revision"] == before["processing_revision"]+1
        assert receiver.latest_snapshot.time == 0
        assert receiver.view_result().reports[-1].incorporated_at == .75
        control.begin_step(.8)
        radar.send(radar.codec.detection(point))
        control.commit_step(.8, {radar.sensor.source_id: 1})
        control.begin_step(5)
        control.commit_step(5)
        assert receiver.statistics()["processing_revision"] == after["processing_revision"]
        assert receiver.latest_snapshot.tracks[0].last_kinematic_at == .5
        assert receiver.latest_snapshot.tracks[0].distinct_hits == 1


def test_pending_semantic_ais_duplicate_cannot_postpone_drop(tmp_path):
    received, deadline, expired_tick = 24, 34, 33
    config = available_configuration(period=1, group_wait=10, kinds=("ais",))
    config.tracking.timeout = 25
    config.sensors.append(replace(config.sensors[0], name="Second AIS receiver",
        node_id=str(uuid5(NAMESPACE_URL, "dev14-test/second-AIS-receiver"))))
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, sources):
        first, second = sources
        commit_initial(control, sources, detections=False)
        original = first.observation(2, identity="224000001")
        control.begin_step(2)
        first.send(first.codec.detection(original))
        control.commit_step(2, {first.sensor.source_id: 1})
        control.begin_step(12)
        control.commit_step(12)
        number = receiver.latest_snapshot.tracks[0].number
        duplicate = second.observation(2, identity="224000001")
        control.begin_step(received)
        second.send(second.codec.detection(duplicate))
        control.commit_step(received, {second.sensor.source_id: 1})
        track = receiver._coordinator.tracker._tracks[number]
        assert track.last_kinematic_at == 2 and track.distinct_hit_count == 1
        control.begin_step(expired_tick)
        control.commit_step(expired_tick)
        assert receiver.latest_snapshot.tracks == ()
        assert receiver.statistics()["pending_observations"] == 1
        control.begin_step(deadline)
        control.commit_step(deadline)
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(duplicate.report_id)
            assert row.status == row.association == "duplicate"
            assert row.track_number == number
            assert row.observed_at == 2 and row.received_at == received
            assert row.incorporated_at is None and row.decision_at == deadline
            expirations = [event for event in reader.events() if event["kind"] == "track_expired"]
            assert [(event["track_number"], event["time"]) for event in expirations] == [(number, expired_tick)]
        assert receiver.latest_snapshot.tracks == ()
        assert receiver.statistics()["pending_observations"] == 0


@pytest.mark.parametrize("rate", [1, 10])
def test_delayed_ordinary_simulator_keeps_transport_and_finalizes_reports(tmp_path, rate):
    config = ScenarioConfig(name="Audit delayed AIS with faster radar", duration=3, fusion_period=1,
                            temporal_mode="available", data_group_wait=.25)
    config.sensors = [sensor for sensor in config.sensors if sensor.kind in {"radar", "ais"}]
    for sensor in config.sensors:
        sensor.period = 1
        sensor.offset = 0
        # Cross the radar's 0.25 s wait and the next processed origin.
        sensor.delay = 1.3 if sensor.kind == "ais" else 0
        sensor.delay_jitter = sensor.loss_probability = sensor.channel_loss_probability = 0
    config.tracking.confirmation_hits = 1
    receiver = ReceptionService(config, recording_path=tmp_path/"recordings", test_mode=True, causal_input=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                 rate=rate, clock_step=.1, log_path=tmp_path/"simulator.jsonl", causal_input=True)
    try:
        simulator.start(background=True)
        wait_for(lambda: simulator.state == "completed", timeout=10)
        wait_for(lambda: receiver.statistics()["pending_observations"] == 0)
        assert simulator.error == simulator.connection_error == ""
        path = receiver.recording_path or receiver.last_recording_path
        with RecordingReader(path) as reader:
            records = reader.reports(limit=100)
            assert len(records) == 6
            assert not any(row.status == "pending_fusion" for row in records)
            assert any(row.status == "rejected_out_of_sequence" for row in records)
            assert all(row.decision_at is not None and row.decision_at >= row.received_at
                       for row in records)
        assert receiver.current_time >= config.duration
    finally:
        simulator.stop()
        receiver.stop()


def test_available_test_tail_applies_unknown_ais_drop_from_original_observation(tmp_path):
    config = available_configuration(period=1, group_wait=.25, kinds=("ais",))
    with tcp_session(tmp_path, config, history_limit=64) as (receiver, control, sources):
        ais = sources[0]
        commit_initial(control, sources, detections=False)
        point = ais.observation(0, identity="224000001")
        control.begin_step(0)
        ais.send(ais.codec.detection(point))
        control.commit_step(0, {ais.sensor.source_id: 1})
        control.begin_step(1)
        control.commit_step(1)
        first = receiver.latest_snapshot.tracks[0]
        assert first.last_kinematic_at == 0 and first.maintenance["drop_at"] == 30
        path = receiver.recording_path
        response = control.end(time=1)
        assert response["time"] == 31
        assert receiver.latest_snapshot.tracks == ()
        assert receiver.statistics()["pending_observations"] == 0
        with RecordingReader(path) as reader:
            report = reader.report(point.report_id)
            assert report.observed_at == 0 and report.incorporated_at == .25
            expired = [event for event in reader.events() if event["kind"] == "track_expired"]
            assert [(event["track_number"], event["time"]) for event in expired] == [(first.number, 31)]
            assert reader.snapshot(reader.snapshot_count-1).truth == ()
            assert reader.snapshot(reader.snapshot_count-1).metrics.gospa is None
            assert reader.metadata["state"] == "completed"


def test_available_test_tail_resolves_finite_pending_group_before_capture_close(tmp_path):
    config = available_configuration(period=1, group_wait=19, kinds=("radar",))
    config.tracking.timeout = 5
    with tcp_session(tmp_path, config, history_limit=64) as (receiver, control, sources):
        radar = sources[0]
        commit_initial(control, sources, detections=False)
        point = radar.observation(1)
        control.begin_step(1)
        radar.send(radar.codec.detection(point))
        control.commit_step(1, {radar.sensor.source_id: 1})
        path = receiver.recording_path
        response = control.end(time=1)
        # The final publication can coincide with the finite group closure.
        assert response["time"] == 20
        assert receiver.statistics()["pending_observations"] == 0
        with RecordingReader(path) as reader:
            report = reader.report(point.report_id)
            assert report.status == "incorporated"
            assert report.observed_at == report.received_at == 1 and report.incorporated_at == 20
            assert reader.report_count == 1
            assert any(event["kind"] == "source_group_closed" and event["time"] == 20
                       for event in reader.events())
            # Old information can be processed at closure but cannot acquire
            # a fresh lifetime merely because incorporation happened later.
            assert reader.snapshot(reader.snapshot_count-1).tracks == ()
            assert reader.metadata["state"] == "completed"


def test_available_tail_budget_records_interruption_without_inventing_drop(tmp_path):
    config = available_configuration(period=.001, group_wait=.25, kinds=("ais",))
    with tcp_session(tmp_path, config, history_limit=64) as (receiver, control, sources):
        ais = sources[0]
        commit_initial(control, sources, detections=False)
        point = ais.observation(0, identity="224000001")
        control.begin_step(0)
        ais.send(ais.codec.detection(point))
        control.commit_step(0, {ais.sensor.source_id: 1})
        path = receiver.recording_path
        control.end(time=0)
        assert "finite cycle budget" in receiver.statistics()["error"]
        with RecordingReader(path) as reader:
            assert reader.metadata["state"] == "interrupted"
            assert any(event["kind"] == "prediction_tail_budget" for event in reader.events())
            assert not any(event["kind"] == "track_expired" for event in reader.events())


def test_socket_object_id_reuse_cannot_disconnect_a_different_source(tmp_path, monkeypatch):
    # Before monotonic connection tokens, this legitimate object-id reuse
    # closed the new radar when the AIS receiver registered again.
    reused = iter((1, 2, 2, 3))
    monkeypatch.setattr(reception_module, "id", lambda request: next(reused), raising=False)
    config = public_input_configuration(period=1, kinds=("radar", "ais"))
    reopened = []
    try:
        with tcp_session(tmp_path, config) as (receiver, control, sources):
            commit_initial(control, sources, detections=False)
            for source in sources:
                source.close()
            wait_for(lambda: receiver.statistics()["connections"] == 0)
            control.begin_step(1)
            reopened.append(Source(receiver, config, config.sensors[0], now=1))
            wait_for(lambda: receiver.statistics()["frames_received"] == 6)
            reopened.append(Source(receiver, config, config.sensors[1], now=1))
            wait_for(lambda: receiver.statistics()["frames_received"] == 8)
            control.commit_step(1)
            states = receiver.sources()
            assert len(states) == 2 and all(row["connected"] for row in states)
            assert sorted(receiver._connections) == [3, 4]
            with RecordingReader(receiver.recording_path) as reader:
                closed = [event for event in reader.events() if event["kind"] == "source_disconnected"]
                assert not any(event["reason"] == "source_reconnected" for event in closed)
    finally:
        for source in reopened:
            source.close()
