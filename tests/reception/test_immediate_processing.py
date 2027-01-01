"""Immediate processing contracts shared by live reception and replay."""

from contextlib import ExitStack
import math
import struct

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import Observation
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient, public_configuration
from tests.reception.test_reception_service import Source, wait_for


@pytest.mark.parametrize("causal_input", [False, True])
def test_immediate_local_input_wakes_on_a_complete_frame(tmp_path, monkeypatch, causal_input):
    config = ScenarioConfig()
    receiver = ReceptionService(recording_path=tmp_path / "direct.sqlite", causal_input=causal_input,
                                desktop_temporal_mode="immediate")
    clock_wait = receiver._clock_wakeup.wait
    # Prevent clock polling from accidentally satisfying this check. Input and
    # shutdown must notify the clock; wall-time speed is not an assertion.
    monkeypatch.setattr(receiver._clock_wakeup, "wait", lambda *_: clock_wait(10))
    receiver.activate(port=0)
    with ExitStack() as stack:
        stack.callback(receiver.stop)
        config.epoch = receiver.public_config["epoch"]
        source = Source(receiver, config)
        stack.callback(source.close)
        wait_for(lambda: receiver.sources() and receiver.sources()[0]["status_received"])
        observation = source.observation(0)
        payload = source.codec.detection(observation).SerializeToString()
        framed = struct.pack("<I", len(payload)) + payload
        source.socket.sendall(framed[:7])
        assert not receiver.view_result().reports
        source.socket.sendall(framed[7:])
        wait_for(lambda: any(row.report_id == observation.report_id and row.status == "incorporated"
                             for row in receiver.view_result().reports))
        assert receiver.statistics()["pending_observations"] == 0
        source.close()
        wait_for(lambda: not receiver.sources()[0]["connected"])
    with RecordingReader(tmp_path / "direct.sqlite") as reader:
        row = reader.report(observation.report_id)
        assert row.received_at == row.incorporated_at == row.decision_at
        assert reader.configuration["temporal_mode"] == "immediate"
        assert reader.configuration["sensors"] == []


def test_immediate_cohort_assigns_jointly_and_allows_equal_origin_later(tmp_path):
    config = ScenarioConfig(temporal_mode="immediate", fusion_period=1)
    config.sensors = config.sensors[:1]
    config.tracking.confirmation_hits = 2
    capture = tmp_path / "cohort.sqlite"
    receiver = ReceptionService(config, recording_path=capture, test_mode=True, causal_input=True)
    receiver.activate(port=0)
    source_id = config.sensors[0].source_id
    with ExitStack() as stack:
        stack.callback(receiver.stop)
        control = stack.enter_context(SessionClient(receiver.control_endpoint))
        control.begin(config)
        control.begin_step(0)
        source = Source(receiver, config)
        stack.callback(source.close)
        source.detection(0, 1, east=1000)
        source.detection(0, 2, east=1040)
        control.commit_step(0, {source_id: 4})
        assert len(receiver.latest_snapshot.tracks) == 2
        assert not any(track.confirmed for track in receiver.latest_snapshot.tracks)

        control.begin_step(1)
        cohort = [source.detection(.75, sequence, east=east)
                  for sequence, east in ((3, 1010), (4, 1011))]
        control.commit_step(1, {source_id: 2})
        frame = receiver.latest_snapshot
        assert frame.time == 1
        assert len(frame.tracks) == 2 and all(track.confirmed for track in frame.tracks)
        assert all(track.distinct_hits == 2 and track.position_aoi == .25 for track in frame.tracks)

        control.begin_step(1.25)
        equal = source.detection(.75, 5, east=1012)
        control.commit_step(1.25, {source_id: 1})
        assert receiver.latest_snapshot == frame
        control.begin_step(2)
        control.commit_step(2)
        assert all(track.distinct_hits == 2 and track.position_aoi == 1.25
                   for track in receiver.latest_snapshot.tracks)
        control.end(2)
    with RecordingReader(capture) as reader:
        rows = [reader.report(identifier) for identifier in cohort]
        assert {row.track_number for row in rows} == {"TR001", "TR002"}
        assert all(row.received_at == row.incorporated_at == 1 for row in rows)
        continued = reader.report(equal)
        assert continued.status == "incorporated"
        assert continued.received_at == continued.incorporated_at == 1.25
        assert not any(event["kind"] == "source_group_closed" for event in reader.events())


def test_immediate_replay_does_not_quantize_a_frame_next_to_publication(tmp_path):
    config = ScenarioConfig(temporal_mode="immediate", fusion_period=1)
    config.tracking.confirmation_hits = 1
    public = public_configuration(config)
    codec = SapientCodec(config)
    receiver = ReceptionService(public, recording_path=tmp_path / "precision.sqlite", causal_input=True)
    store = receiver.initialize_replay(public, in_memory=True)
    sensor = config.sensors[0]
    below = math.nextafter(1., -math.inf)
    report_id = codec.report_id(sensor.source_id, .5, 1)
    observation = Observation(sensor.source_id, "radar", report_id, report_id, .5, (0., 1000.))
    try:
        for message in (codec.registration(sensor, 0), codec.status(sensor, 0)):
            receiver.replay_event(0, "frame", "C1", message.SerializeToString())
        receiver.replay_event(0, "boundary")
        receiver.replay_event(below, "frame", "C1", codec.detection(observation).SerializeToString())
        receiver.replay_event(below, "boundary")
        assert receiver.latest_snapshot.time == 0
        assert receiver.view_result().reports[0].incorporated_at == below
        receiver.replay_event(1., "boundary")
        assert receiver.latest_snapshot.time == 1.
        assert len(receiver.latest_snapshot.tracks) == 1
        assert store.connection.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2
    finally:
        receiver.stop()


def test_immediate_simultaneous_sources_keep_identity_classification_and_ais_deduplication(tmp_path):
    config = ScenarioConfig(temporal_mode="immediate", fusion_period=1)
    config.sensors.append(SensorConfig(kind="ais", name="Second AIS"))
    config.tracking.confirmation_hits = 1
    capture = tmp_path / "attributes.sqlite"
    receiver = ReceptionService(config, recording_path=capture, test_mode=True, causal_input=True)
    receiver.activate(port=0)
    with ExitStack() as stack:
        stack.callback(receiver.stop)
        control = stack.enter_context(SessionClient(receiver.control_endpoint))
        control.begin(config)
        control.begin_step(0)
        sources = [Source(receiver, config, sensor) for sensor in config.sensors]
        for source in sources:
            stack.callback(source.close)
        ids = {}
        for source in reversed(sources):
            identifier = source.detection(0., identity="224000001" if source.sensor.kind == "ais" else None,
                                          classification="Small boat" if source.sensor.kind == "eoir" else None)
            ids.setdefault(source.sensor.kind, []).append(identifier)
        control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
        track, = receiver.latest_snapshot.tracks
        assert track.confirmed and track.distinct_hits == 1
        assert track.identity == "224000001" and track.classification == "Small boat"
        assert track.position_aoi == track.identity_aoi == track.classification_aoi == 0.

        camera = next(source for source in sources if source.sensor.kind == "eoir")
        control.begin_step(1)
        classification = camera.detection(1., classification="Large ship")
        control.commit_step(1, {camera.sensor.source_id: 1})
        track, = receiver.latest_snapshot.tracks
        assert track.classification == "Large ship" and track.classification_aoi == 0.
        assert track.identity_aoi == track.position_aoi == 1.
        control.end(1)
    with RecordingReader(capture) as reader:
        assert {reader.report(identifier).status for identifier in ids["ais"]} == {"duplicate", "incorporated"}
        row = reader.report(classification)
        assert row.association == "attribute_update" and row.received_at == row.incorporated_at == 1.
