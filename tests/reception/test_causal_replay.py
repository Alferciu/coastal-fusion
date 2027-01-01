"""Differential contracts for the same live and recorded SAPIENT input."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import ExitStack
from dataclasses import replace
import json
import struct

import pytest
from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage

from coastal_fusion.causal_replay import compare_capture
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.session_protocol import SessionClient
from tests.reception.test_reception_service import Source, wait_for


def _configuration(policy):
    settings = ScenarioConfig(duration=10, fusion_period=1, temporal_mode=policy,
                              cycle_interval=None if policy == "immediate" else 1,
                              data_group_wait=None if policy == "immediate" else .5)
    settings.sensors = [SensorConfig(name=name, period=.5) for name in ("West radar", "East radar")]
    settings.sensors.sort(key=lambda sensor: sensor.source_id)
    settings.tracking.confirmation_hits = 1
    return settings


def _fragmented_report(control, source, time):
    observation = source.observation(time)
    payload = source.codec.detection(observation).SerializeToString()
    wire = struct.pack("<I", len(payload)) + payload
    source.socket.sendall(wire[:7])
    expected = {source.sensor.source_id: 3}
    with ThreadPoolExecutor(max_workers=1) as worker:
        commit = worker.submit(control.commit_step, time, expected)
        try:
            with pytest.raises(TimeoutError):
                commit.result(timeout=.05)
        finally:
            source.socket.sendall(wire[7:])
        commit.result(timeout=3)
    return observation.report_id


def _simulated_capture(path, policy, *, deliver_future=True):
    settings = _configuration(policy)
    receiver = ReceptionService(settings, recording_path=path, test_mode=True, causal_input=True)
    receiver.activate(port=0)
    cutoff = .5 if policy == "available" else 1.0
    with ExitStack() as stack:
        stack.callback(receiver.stop)
        control = stack.enter_context(SessionClient(receiver.control_endpoint))
        control.begin(settings)
        assert control.causal_input
        control.begin_step(0)
        early = Source(receiver, settings, settings.sensors[0])
        stack.callback(early.close)
        initial = _fragmented_report(control, early, 0)

        control.begin_step(cutoff)
        later = Source(receiver, settings, settings.sensors[1], now=cutoff)
        stack.callback(later.close)
        # The higher UUID is sent first across sockets. Its own registration,
        # status and detection must still remain in FIFO order.
        other = later.detection(cutoff, east=1010)
        exact = early.detection(0 if policy != "reference" else cutoff, sequence=1)
        control.commit_step(cutoff, {early.sensor.source_id: 1, later.sensor.source_id: 3})

        after = cutoff + .01
        control.begin_step(after)
        late = early.detection(0 if policy != "reference" else after, sequence=2)
        control.commit_step(after, {early.sensor.source_id: 1})

        control.begin_step(2.1)
        early.sensor = replace(early.sensor, east=50)
        early.send(early.codec.status(early.sensor, 2.1))
        future = early.detection(2.1, sequence=3, east=1015) if deliver_future else None
        control.commit_step(2.1, {early.sensor.source_id: 1 + deliver_future})

        control.begin_step(8)
        control.commit_step(8)
        control.end(8)

    with RecordingReader(path) as reader:
        exact_row = reader.report(exact)
        assert exact_row.received_at == cutoff
        assert exact_row.incorporated_at == cutoff
        late_row = reader.report(late)
        if policy == "available":
            assert late_row.status == "rejected_group_closed"
        elif policy == "immediate":
            assert late_row.status == "rejected_out_of_sequence"
            assert late_row.decision_at == late_row.received_at
        else:
            assert late_row.incorporated_at == 2
        assert reader.report(initial).status == "incorporated"
        assert reader.report(other).status == "incorporated"
        tape_at_cutoff = [SapientMessage.FromString(payload) for time, kind, _, payload in reader.causal_events()
                          if time == cutoff and kind == "frame"]
        assert [message.node_id for message in tape_at_cutoff] == [early.sensor.source_id] + [later.sensor.source_id] * 3
        assert [message.WhichOneof("content") for message in tape_at_cutoff[1:]] == [
            "registration", "status_report", "detection_report",
        ]
        snapshots = [reader.snapshot(index) for index in range(reader.snapshot_count)]
        assert any(frame.tracks for frame in snapshots)
        assert snapshots[-1].tracks == ()
        if future:
            future_row = reader.report(future)
            assert future_row.status == "incorporated"
            at_three = next(frame for frame in snapshots if frame.time == 3)
            track = next(track for track in at_three.tracks if track.number == future_row.track_number)
            assert track.last_kinematic_at == pytest.approx(2.1)
            assert track.position_aoi == pytest.approx(.9)
            expiry = next(event for event in reader.events()
                          if event["kind"] == "track_expired" and event["track_number"] == track.number)
            assert expiry["time"] >= 4.6 - 1e-9


@pytest.mark.parametrize("policy", ["available", "reference", "immediate"])
def test_simulated_tcp_replays_fragments_exact_and_late_cutoffs_context_and_silence(tmp_path, policy):
    capture = tmp_path / "direct.sqlite"
    _simulated_capture(capture, policy)
    comparison = compare_capture(capture, tmp_path / "replay.sqlite")
    assert comparison["identical"], comparison
    assert comparison["decisions"]["compared"] == 5
    assert comparison["publications"]["compared"] >= 9
    assert comparison["events"]["compared"] >= 1


@pytest.mark.parametrize("policy", ["available", "reference", "immediate"])
def test_local_clock_tcp_replays_processed_and_empty_publications(tmp_path, policy):
    config = _configuration(policy)
    capture = tmp_path / "direct.sqlite"
    receiver = ReceptionService(config, recording_path=capture, causal_input=True)
    receiver.activate(port=0)
    config.epoch = receiver.public_config["epoch"]
    with ExitStack() as stack:
        stack.callback(receiver.stop)
        with pytest.raises(ValueError):
            receiver.set_desktop_temporal_mode("reference" if policy == "available" else "available")
        source = Source(receiver, config)
        stack.callback(source.close)
        wait_for(lambda: any(item["status_received"] for item in receiver.sources()))
        report_id = source.detection(0)
        wait_for(lambda: receiver.latest_snapshot is not None and receiver.latest_snapshot.tracks)
        source.close()
        wait_for(lambda: receiver.latest_snapshot is not None and not receiver.latest_snapshot.tracks, timeout=5)
    comparison = compare_capture(capture, scratch_directory=tmp_path)
    assert comparison["identical"], comparison
    assert comparison["decisions"]["compared"] == 1
    assert comparison["publications"]["compared"] >= 3
    if policy == "immediate":
        with RecordingReader(capture) as reader:
            report = reader.report(report_id)
            assert report.received_at == report.incorporated_at == report.decision_at
            assert reader.configuration["cycle_interval"] is None
            assert reader.configuration["data_group_wait"] is None


def _decision_prefix(path, cutoff):
    with RecordingReader(path) as reader:
        prefix = []
        for table, field in (("reports", "decision_at"), ("snapshots", "time")):
            for (row,) in reader.connection.execute(f"SELECT data FROM {table} ORDER BY id"):
                data = json.loads(row)
                if data[field] is not None and data[field] <= cutoff:
                    data.pop("received_wall_at", None)
                    data.pop("execution_id", None)
                    prefix.append(data)
        return prefix


@pytest.mark.parametrize("policy", ["available", "reference", "immediate"])
def test_a_different_future_delivery_cannot_change_existing_decisions(tmp_path, policy):
    left = tmp_path / "near.sqlite"
    right = tmp_path / "far.sqlite"
    _simulated_capture(left, policy)
    _simulated_capture(right, policy, deliver_future=False)
    assert _decision_prefix(left, 2) == _decision_prefix(right, 2)
    assert _decision_prefix(left, 8) != _decision_prefix(right, 8)


def test_recording_is_readable_without_a_causal_tape(tmp_path):
    path = tmp_path / "without_tape.sqlite"
    store = RecordingStore(path, {}, "schema3")
    store.close()
    with RecordingReader(path) as reader:
        assert reader.snapshot_count == 0
        with pytest.raises(ValueError, match="no supported causal input tape"):
            list(reader.causal_events())
    with pytest.raises(ValueError, match="no supported causal input tape"):
        compare_capture(path)


def test_incomplete_capture_is_not_used_for_equivalence(tmp_path):
    path = tmp_path / "incomplete.sqlite"
    store = RecordingStore(path, {}, "incomplete")
    store.start_causal_capture("test", {})
    store.close("interrupted")
    with pytest.raises(ValueError, match="closed, completed"):
        compare_capture(path)
