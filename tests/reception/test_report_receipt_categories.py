"""Real TCP receipt categories cannot overwrite an original scientific report."""

from dataclasses import asdict

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient
from coastal_fusion.transport import receive_payload, send_payload
from tests.reception.test_reception_service import Source


def test_repeated_wire_identifier_preserves_original_report_and_counts_the_attempt(tmp_path):
    config = ScenarioConfig(duration=2., fusion_period=1.)
    config.sensors = [SensorConfig(kind="ais", name="AIS")]
    config.tracking.confirmation_hits = 1
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    source = None
    try:
        with SessionClient(receiver.control_endpoint) as clock:
            clock.begin(config)
            clock.begin_step(0.)
            source = Source(receiver, config)
            observation = source.observation(0., identity="224000001")
            message = source.codec.detection(observation)
            source.send(message)
            clock.commit_step(0., {source.sensor.source_id: 3})
            with RecordingReader(receiver.recording_path) as reader:
                original = asdict(reader.report(observation.report_id))
                assert original["status"] == "incorporated"
                assert original["track_number"] == "TR001"
                clock.begin_step(1.)
                source.send(message)  # Exact same bytes and report identifier.
                clock.commit_step(1., {source.sensor.source_id: 1})
                assert reader.report_count == 1
                assert asdict(reader.report(observation.report_id)) == original
                assert reader.connection.execute("SELECT COUNT(*) FROM frames WHERE content='detection_report'").fetchone()[0] == 2
                duplicates = [event for event in reader.events(limit=100) if event["kind"] == "duplicate_report_received"]
                assert len(duplicates) == 1
                assert duplicates[0]["source_id"] == source.sensor.source_id
                assert duplicates[0]["report_id"] == observation.report_id
                assert duplicates[0]["time"] == 1.
                frame_id, received, raw = reader.connection.execute(
                    "SELECT id,received_at,payload FROM frames WHERE content='detection_report' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                assert (duplicates[0]["frame_id"], duplicates[0]["time"], raw) == (
                    frame_id, received, message.SerializeToString())
                frame = reader.snapshot(reader.snapshot_count-1)
                assert frame.metrics.received_count == 2
                assert frame.metrics.admitted_count == 1
                assert frame.metrics.rejected_count == 1
                assert len(frame.tracks) == 1
                assert frame.tracks[0].distinct_hits == 1
                assert frame.tracks[0].last_kinematic_at == 0.
                assert frame.tracks[0].position_aoi == 1.
    finally:
        if source is not None:
            source.close()
        receiver.stop()


@pytest.mark.parametrize("invalid_kind,scientific_received,scientific_rejected", [
    ("status", 1, 0),
    ("registration", 1, 0),
    ("detection", 2, 1),
    ("malformed_unknown", 1, 0),
])
def test_technical_rejections_do_not_pollute_detection_counters(
        tmp_path, invalid_kind, scientific_received, scientific_rejected):
    config = ScenarioConfig(duration=2., fusion_period=1.)
    config.sensors = [SensorConfig(kind="ais", name="AIS")]
    config.tracking.confirmation_hits = 1
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    source = None
    try:
        with SessionClient(receiver.control_endpoint) as clock:
            clock.begin(config)
            clock.begin_step(0.)
            source = Source(receiver, config)
            report_id = source.detection(0., identity="224000001")
            clock.commit_step(0., {source.sensor.source_id: 3})
            clock.begin_step(1.)
            if invalid_kind == "status":
                message = source.codec.status(source.sensor, 1.)
                message.status_report.ClearField("mode")  # Mandatory field, not an observation.
                source.send(message)
            elif invalid_kind == "registration":
                message = source.codec.registration(source.sensor, 1.)
                message.registration.ClearField("node_definition")
                source.send(message)
                acknowledgement = source.codec.parse(receive_payload(source.socket))
                assert acknowledgement.registration_ack.acceptance is False
            elif invalid_kind == "detection":
                message = source.codec.detection(source.observation(1.))
                message.detection_report.ClearField("location")  # Still identifiable as DetectionReport.
                source.send(message)
            else:
                send_payload(source.socket, b"\xff")  # No identifiable protobuf content.
            clock.commit_step(1., {source.sensor.source_id: 1})
            statistics = receiver.statistics()
            assert statistics["frames_received"] == 4
            assert statistics["messages_rejected"] == 1
            frame = receiver.latest_snapshot
            assert frame.metrics.received_count == scientific_received
            assert frame.metrics.rejected_count == scientific_rejected
            assert frame.metrics.admitted_count == 1
            assert len(frame.tracks) == 1
            assert frame.tracks[0].distinct_hits == 1
            assert frame.tracks[0].last_kinematic_at == 0.
            assert frame.tracks[0].position_aoi == 1.
            with RecordingReader(receiver.recording_path) as reader:
                assert reader.report_count == 1
                assert reader.report(report_id).status == "incorporated"
                assert reader.connection.execute(
                    "SELECT COUNT(*) FROM frames WHERE direction='source_to_receiver'").fetchone()[0] == 4
                rejected = [event for event in reader.events(limit=100) if event["kind"] == "rejected_message"]
                assert len(rejected) == 1 and rejected[0]["error"]
                assert rejected[0]["source_id"] == source.sensor.source_id
                content = {"malformed_unknown": "invalid", "registration": "registration"}.get(
                    invalid_kind, f"{invalid_kind}_report")
                assert reader.connection.execute(
                    "SELECT source_id,content FROM frames WHERE id=?", (rejected[0]["frame_id"],)
                ).fetchone() == (source.sensor.source_id, content)
    finally:
        if source is not None:
            source.close()
        receiver.stop()
