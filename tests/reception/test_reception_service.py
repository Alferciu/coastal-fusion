"""Independent reception, causal clocks and bounded recording over real TCP."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import csv
import json
import math
import socket
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import Observation, TruthPoint
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import EvaluationWriter, RecordingReader
from coastal_fusion.session_protocol import SessionClient, public_configuration


def test_export_preserves_private_reproduction_metadata_without_changing_receiver_configuration(tmp_path):
    from coastal_fusion.recording import RecordingStore
    public = {"vessels": [], "sensors": []}
    private = ScenarioConfig(seed=123).to_dict()
    store = RecordingStore(tmp_path/"source.sqlite", public, "recording-with-reference")
    store.set_metadata("simulation_configuration", private)
    store.close()
    with RecordingReader(tmp_path/"source.sqlite") as reader:
        folder = reader.export(tmp_path/"exports")
    assert json.loads((folder/"configuration.json").read_text()) == public
    assert json.loads((folder/"simulation_configuration.json").read_text()) == private
    assert json.loads((folder/"metadata.json").read_text())["simulation_configuration"]["seed"] == 123
from coastal_fusion.transport import receive_payload, send_payload


def wait_for(predicate, timeout=3):
    deadline = time.monotonic()+timeout
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail("Timed out waiting for receiver state.")
        time.sleep(0.005)


def configuration():
    config = ScenarioConfig(duration=10, fusion_period=1)
    config.tracking.confirmation_hits = 1
    return config


class Source:
    def __init__(self, service, config, sensor=None, now=0):
        self.service = service
        self.sensor = sensor or config.sensors[0]
        self.codec = SapientCodec(config)
        self.socket = socket.create_connection(service.endpoint, timeout=3)
        self.socket.settimeout(3)
        self.send(self.codec.registration(self.sensor, now))
        acknowledgement = self.codec.parse(receive_payload(self.socket))
        assert acknowledgement.registration_ack.acceptance
        self.send(self.codec.status(self.sensor, now))

    def send(self, message):
        send_payload(self.socket, message.SerializeToString())

    def observation(self, origin, sequence=0, *, east=1000, north=500, identity=None, classification=None):
        sensor, codec = self.sensor, self.codec
        kind = sensor.kind
        report = codec.report_id(sensor.source_id, origin, sequence)
        dx, dy = east-sensor.east, north-sensor.north
        values = ((math.atan2(dy, dx), math.hypot(dx, dy)) if kind == "radar" else
                  (east, north) if kind == "ais" else (math.atan2(dy, dx),))
        return Observation(sensor.source_id, kind, report, report, origin, values,
            identity=identity, classification=classification,
            classification_confidence=0.8 if classification else None)

    def detection(self, origin, sequence=0, **values):
        observation = self.observation(origin, sequence, **values)
        self.send(self.codec.detection(observation))
        return observation.report_id

    def close(self):
        self.socket.close()


@pytest.fixture
def service(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"receiving", history_limit=10, test_mode=True)
    receiver.activate(port=0)
    yield receiver
    receiver.stop()


def test_inactive_service_needs_neither_scenario_nor_reference(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"recording.sqlite", test_mode=True)
    assert not receiver.is_active and receiver.latest_snapshot is None
    assert receiver.statistics()["pending_observations"] == 0
    assert receiver.statistics()["snapshot_cache"] == 0
    assert receiver.view_result().snapshots == []
    assert "vessels" not in receiver.view_result().configuration
    receiver.activate(port=0)
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin()
            control.begin_step(0)
            control.commit_step(0)
            assert receiver.latest_snapshot.tracks == ()
            assert receiver.latest_snapshot.metrics.gospa is None
    finally:
        receiver.stop()


def test_public_configuration_removes_private_simulation_data():
    config = configuration()
    config.control_events = [{"time": 0, "vessel_id": "secret", "action": "stop"}]
    config.sensors[0].profile_id = "private-profile"
    public = public_configuration(config)
    assert not {"vessels", "seed", "control_events", "live_limits", "truth_step", "duration"} & public.keys()
    assert "profile_id" not in public["sensors"][0]
    assert "vessel-1" not in json.dumps(public)
    assert public["sensors"][0]["range_std_m"] == config.sensors[0].range_std_m


def test_late_unknown_source_registers_and_fuses_without_truth(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin({"fusion_period": 1})  # No configured sources or vessels.
        control.begin_step(0)
        source = Source(service, config)
        try:
            report = source.detection(0)
            reply = control.commit_step(0, {source.sensor.source_id: 3})
            assert len(reply["snapshots"]) == 1
            frame = service.latest_snapshot
            assert len(frame.tracks) == 1 and frame.truth == ()
            assert frame.metrics.gospa is None and frame.metrics.truth_count is None
            assert service.sources()[0]["registered"] and service.sources()[0]["status_received"]
            with RecordingReader(service.recording_path) as reader:
                record = reader.report(report)
                assert record.status == "incorporated" and record.track_number == "TR001"
                assert record.incorporated_at == record.decision_at == 0
                assert record.sent_at is None and record.effective_delay is None
        finally:
            source.close()


def test_reception_later_than_a_cycle_waits_for_the_next_cycle(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(1.3)
        source = Source(service, config)
        try:
            report = source.detection(1)
            control.commit_step(1.3, {source.sensor.source_id: 3})
            assert service.latest_snapshot.time == 1
            assert service.latest_snapshot.tracks == ()
            assert service.statistics()["pending_observations"] == 1
            control.begin_step(2)
            control.commit_step(2)
            track = service.latest_snapshot.tracks[0]
            assert track.internal_time == track.last_kinematic_at == 1
            assert track.position_aoi == 1
            with RecordingReader(service.recording_path) as reader:
                assert reader.report(report).incorporated_at == 2
                earlier = reader.reports_at(1.3)[0]
                assert earlier.status == "pending_fusion" and earlier.track_number is None
                assert earlier.incorporated_at is None and earlier.decision_at is None
                assert reader.reports_at(1) == []
        finally:
            source.close()


def test_known_send_time_is_explicit_and_oos_decisions_are_recorded(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            control.commit_step(0, {source.sensor.source_id: 2})
            known = source.observation(2)
            control.begin_step(4, {source.sensor.source_id: {known.report_id: 3}})
            source.send(source.codec.detection(known))
            control.commit_step(4, {source.sensor.source_id: 1})
            control.begin_step(5)
            old = source.detection(1)
            control.commit_step(5, {source.sensor.source_id: 1})
            with RecordingReader(service.recording_path) as reader:
                record = reader.report(known.report_id)
                assert (record.observed_at, record.sent_at, record.received_at, record.incorporated_at) == (2, 3, 4, 4)
                assert record.effective_delay == 1
                rejected = reader.report(old)
                assert rejected.status == "rejected_out_of_sequence"
                assert rejected.decision_at == 5 and rejected.incorporated_at is None
                assert "precedes processed origin 2" in rejected.reason
            assert service.latest_snapshot.tracks[0].position_aoi == 3
        finally:
            source.close()


def test_expiry_events_persist_after_small_event_cache_fills(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"expiry.sqlite", history_limit=2, test_mode=True)
    receiver.activate(port=0)
    config = configuration()
    config.sensors[0].period = .4
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            source = Source(receiver, config)
            try:
                source.detection(0)
                control.commit_step(0, {source.sensor.source_id: 3})
                for second in (1, 2, 3):
                    control.begin_step(second)
                    control.commit_step(second)
                assert receiver.latest_snapshot.tracks == ()
                with RecordingReader(receiver.recording_path) as reader:
                    events = [json.loads(row[0]) for row in reader.connection.execute("SELECT data FROM events")]
                    events = [event for event in events if not event["kind"].startswith(("source_", "execution_"))]
                    assert [event["kind"] for event in events] == ["registration", "status_report", "track_expired"]
                    assert events[-1]["time"] == 3
                    assert reader.continuity_summary() == [{"track_number": "TR001", "report_count": 1,
                        "first_observed_at": 0, "last_observed_at": 0, "first_incorporated_at": 0,
                        "last_incorporated_at": 0, "first_kinematic_at": 0, "last_kinematic_at": 0, "expired_at": 3}]
                assert len(receiver.view_result().control_messages) == 2
            finally:
                source.close()
    finally:
        receiver.stop()


def test_attributes_keep_their_own_origins_and_never_extend_kinematic_lifetime(service):
    config = configuration()
    config.sensors[0].period = .4
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        sources = [Source(service, config, sensor) for sensor in config.sensors]
        radar, ais, eoir = sources
        try:
            radar.detection(0)
            ais.detection(0, identity="224000001")
            eoir.detection(0, classification="Small boat")
            control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
            control.begin_step(3)
            radar.detection(2)  # Origin 2, delivered and incorporated at 3.
            eoir.detection(3, classification="Large ship")
            control.commit_step(3, {radar.sensor.source_id: 1, eoir.sensor.source_id: 1})
            track = service.latest_snapshot.tracks[0]
            assert track.last_kinematic_at == 2 and track.position_aoi == 1
            assert track.identity_at == 0 and track.identity_aoi == 3
            assert track.classification_at == 3 and track.classification_aoi == 0
            assert track.classification == "Large ship"
            control.begin_step(5)
            eoir.detection(5, classification="Small boat")
            control.commit_step(5, {eoir.sensor.source_id: 1})
            track = service.latest_snapshot.tracks[0]
            assert track.last_kinematic_at == 2 and track.identity_at == 0
            assert track.classification_at == 5 and track.maintenance["drop_at"] == 30
            for instant in (10, 15, 20, 25, 30):
                control.begin_step(instant)
                control.commit_step(instant)
            assert service.latest_snapshot.tracks[0].status == "lost"
            control.begin_step(31)
            control.commit_step(31)
            assert service.latest_snapshot.tracks == ()
        finally:
            for source in sources:
                source.close()


def test_disk_deduplication_survives_cache_eviction_and_reconnection(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        message = source.codec.detection(source.observation(0))
        source.send(message)
        control.commit_step(0, {source.sensor.source_id: 3})
        source.close()
        wait_for(lambda: not service.sources()[0]["connected"])
        control.begin_step(1)
        replacement = Source(service, config, now=1)
        try:
            replacement.send(message)
            control.commit_step(1, {replacement.sensor.source_id: 3})
            with RecordingReader(service.recording_path) as reader:
                rows = reader.reports()
                assert [row.status for row in rows] == ['incorporated']
                assert reader.report(rows[0].report_id).status == 'incorporated'
                duplicates = [event for event in reader.events() if event['kind'] == 'duplicate_report_received']
                assert len(duplicates) == 1
                assert duplicates[0]['report_id'] == rows[0].report_id
                assert duplicates[0]['error'] == 'Duplicate source/report identifier.'
            assert service.sources()[0]["connected"]
        finally:
            replacement.close()


def test_identical_ais_broadcast_from_two_receivers_updates_only_once(service):
    config = configuration()
    config.sensors = [SensorConfig(kind="ais", name="First"), SensorConfig(kind="ais", name="Second")]
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        sources = [Source(service, config, sensor) for sensor in config.sensors]
        try:
            for source in sources:
                source.detection(0, identity="224000001")
            control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
            with RecordingReader(service.recording_path) as reader:
                records = reader.reports()
                assert sorted(record.status for record in records) == ["duplicate", "incorporated"]
                assert all(record.track_number == "TR001" for record in records)
            assert service.latest_snapshot.tracks[0].distinct_hits == 1
        finally:
            for source in sources:
                source.close()


def test_invalid_frames_count_for_the_bound_source_and_do_not_poison_next_frame(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            send_payload(source.socket, b"\xff")
            source.detection(0)
            control.commit_step(0, {source.sensor.source_id: 4})
            state = service.sources()[0]
            assert state["messages_received"] == 4 and state["messages_rejected"] == 1
            assert service.latest_snapshot.metrics.admitted_count == 1
            with RecordingReader(service.recording_path) as reader:
                assert reader.connection.execute("SELECT COUNT(*) FROM frames WHERE direction='source_to_receiver'").fetchone()[0] == 4
        finally:
            source.close()


def test_one_connection_cannot_change_its_source_identity(service):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            second = config.sensors[1]
            source.send(source.codec.registration(second))
            assert not source.codec.parse(receive_payload(source.socket)).registration_ack.acceptance
            control.commit_step(0, {source.sensor.source_id: 2, second.source_id: 1})
            assert len(service.sources()) == 1
            assert service.sources()[0]["source_id"] == source.sensor.source_id
        finally:
            source.close()


def test_begin_execution_resets_context_and_file_but_keeps_session_and_listener(service):
    config = configuration()
    address = service.endpoint
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        source.detection(0)
        control.commit_step(0, {source.sensor.source_id: 3})
        old_path = service.recording_path
        old_session = control.session_id
        control.begin(config)
        assert service.endpoint == address and service.is_active
        assert service.session_id == old_session and service.recording_path != old_path
        assert service.current_time == 0 and service.sources() == []
        assert not service._coordinator.tracker._tracks
        assert source.socket.recv(1) == b""
        source.close()
        control.begin_step(0)
        reply = control.commit_step(0)
        assert reply["snapshots"][0]["tracks"] == []
        with RecordingReader(old_path) as previous:
            assert previous.snapshot_count == 1 and previous.snapshot(0).tracks[0].number == "TR001"
            assert len(previous.executions()) == 1


def test_progressive_recording_keeps_full_history_while_caches_are_bounded(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"bounded.sqlite", history_limit=4, test_mode=True)
    receiver.activate(port=0)
    config = configuration()
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            source = Source(receiver, config)
            try:
                for second in range(280):
                    if second:
                        control.begin_step(second)
                    source.detection(second)
                    control.commit_step(second, {source.sensor.source_id: 3 if second == 0 else 1})
                assert receiver.statistics()["report_cache"] == 4
                assert receiver.statistics()["snapshot_cache"] == 4
                data = receiver._coordinator.tracker._tracks["TR001"]
                assert len(data.track.states) <= 256 and len(data.hit_times) <= 256 and len(data.report_ids) <= 256
                assert len(data.track.metadatas) == len(data.track.states)
                assert receiver.latest_snapshot.tracks[0].distinct_hits == 280
                with RecordingReader(receiver.recording_path) as reader:
                    assert reader.snapshot_count == reader.report_count == 280
                    assert reader.snapshot(0).tracks[0].number == "TR001"
                    assert reader.reports(limit=1, offset=0, track_number="TR001")[0].observed_at == 0
                    assert reader.reports(limit=1, offset=279)[0].status == "incorporated"
                    assert reader.report(reader.reports(limit=1)[0].report_id).incorporated_at == 0
                    assert [record.observed_at for record in reader.reports_at(279, limit=2)] == [279, 278]
            finally:
                source.close()
    finally:
        receiver.stop()


def test_evaluation_is_offline_and_export_uses_the_whole_recording(service, tmp_path):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            source.detection(0)
            control.commit_step(0, {source.sensor.source_id: 3})
            frame = service.latest_snapshot
            writer = EvaluationWriter(service.recording_path)
            truth = [TruthPoint("private-reference", 0, (1000, 0, 500, 0), "Small boat", "224000001")]
            metrics = replace(frame.metrics, gospa=12.5, localisation=12.5, missed=0, false=0, truth_count=1)
            writer.update_evaluation(0, truth, metrics)
            writer.write_event({"kind": "simulator_control", "time": 0, "action": "test"})
            writer.close()
            assert service.latest_snapshot.truth == () and service.latest_snapshot.metrics.gospa is None
            with RecordingReader(service.recording_path) as reader:
                assert reader.snapshot(0).truth == tuple(truth)
                assert reader.snapshot(0).metrics.gospa == 12.5
                exported = reader.export(tmp_path/"export")
            with (exported/"reference.csv").open(encoding="utf-8-sig", newline="") as stream:
                assert json.loads(next(csv.DictReader(stream))["state"]) == list(truth[0].state)
            with (exported/"metrics.csv").open(encoding="utf-8-sig", newline="") as stream:
                assert float(next(csv.DictReader(stream))["gospa"]) == 12.5
            assert any(json.loads(line).get("kind") == "simulator_control" for line in (exported/"events.jsonl").read_text().splitlines())
            assert not (exported/"recording.sqlite").exists() and not (exported/"run.json").exists()
            with (exported/"reports.csv").open(encoding="utf-8-sig", newline="") as stream:
                assert len(list(csv.DictReader(stream))) == 1
        finally:
            source.close()


def test_realtime_has_explicit_epoch_and_publishes_without_a_simulator(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"real.sqlite", history_limit=5)
    receiver._initial["fusion_period"] = 0.05
    time.sleep(0.03)  # Construction time is not silently treated as delivery delay.
    receiver.activate(port=0)
    source = Source(receiver, configuration())
    try:
        wait_for(lambda: receiver.latest_snapshot is not None and receiver.latest_snapshot.time >= 0.1)
        first_time = receiver.current_time
        wait_for(lambda: receiver.current_time >= first_time+0.05)
        assert receiver.statistics()["error"] == ""
        assert receiver.latest_snapshot.metrics.gospa is None
        assert receiver.latest_snapshot.tracks == ()
        assert receiver.current_time < 2
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.metadata["clock_mode"] == "realtime"
    finally:
        source.close()
        receiver.stop()


def test_normal_capture_uses_activation_epoch_instead_of_scenario_epoch(tmp_path):
    public = public_configuration({"epoch": (datetime.now(timezone.utc)-timedelta(seconds=20)).isoformat(), "fusion_period": 0.05})
    receiver = ReceptionService(public, tmp_path/"epoch.sqlite", history_limit=3)
    receiver.activate(port=0)
    source = Source(receiver, configuration())
    try:
        wait_for(lambda: receiver.latest_snapshot is not None)
        assert 0 <= receiver.current_time < 3
        assert receiver.statistics()["error"] == ""
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.snapshot(0).time < 3
            assert reader.snapshot_count < 10
    finally:
        source.close()
        receiver.stop()


def test_backend_imports_without_initialising_qt_or_a_simulator():
    script = "import sys; from coastal_fusion.reception import ReceptionService; r=ReceptionService(); assert not any(x.startswith('PySide6') for x in sys.modules); assert 'coastal_fusion.simulator' not in sys.modules; assert not hasattr(r, 'world')"
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_realtime_respects_configured_first_cycle(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"start.sqlite")
    receiver._initial.update(fusion_period=0.05, fusion_start=0.2)
    receiver.activate(port=0)
    source = Source(receiver, configuration())
    try:
        wait_for(lambda: receiver.latest_snapshot is not None)
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.snapshot(0).time == 0.2
    finally:
        source.close()
        receiver.stop()


def test_oversized_clock_step_is_rejected_before_opening_it(service):
    with SessionClient(service.control_endpoint) as control:
        control.begin({"fusion_period": 1})
        with pytest.raises(RuntimeError, match="bounded cycle budget"):
            control.begin_step(100)
        control.begin_step(0)
        control.commit_step(0)
        assert service.latest_snapshot.time == 0


def test_reused_completed_execution_identifier_cannot_overwrite_session_history(service):
    with SessionClient(service.control_endpoint) as control:
        control.begin(configuration())
        first_id, first_path = control.execution_id, service.recording_path
        session = service.session_id
        control.begin_step(0)
        control.commit_step(0)
        # Rebinding the current run is idempotent and does not allocate a run.
        control.begin(configuration(), first_id)
        assert service.session_id == session and service.latest_snapshot.time == 0
        control.begin(configuration())
        second_id, second_path = control.execution_id, service.recording_path
        with pytest.raises(RuntimeError, match="already exists"):
            control.begin(configuration(), first_id)
        assert service.session_id == session and control.execution_id == second_id and service.recording_path == second_path
        with RecordingReader(first_path) as reader:
            assert reader.snapshot_count == 1


def test_connection_lifecycle_records_logical_and_wall_clocks_without_treating_silence_as_loss(service):
    config = configuration()
    config.sensors[0].east, config.sensors[0].north = 150, -25
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        control.commit_step(0, {source.sensor.source_id: 2})
        control.begin_step(2)
        control.commit_step(2)
        state = service.sources()[0]
        assert state["connected"] and state["messages_received"] == 2
        assert state["east"] == pytest.approx(150, abs=1e-6)
        assert state["north"] == pytest.approx(-25, abs=1e-6)
        assert state["geometry_origin"] == "status_report"
        with RecordingReader(service.recording_path) as reader:
            assert not any(event["kind"] == "source_disconnected" for event in reader.events())
        source.close()
        wait_for(lambda: not service.sources()[0]["connected"])
        control.begin_step(3)
        replacement = Source(service, config, now=3)
        try:
            control.commit_step(3, {replacement.sensor.source_id: 2})
            with RecordingReader(service.recording_path) as reader:
                events = [event for event in reader.events() if event["kind"].startswith("source_")]
            assert [event["kind"] for event in events] == ["source_connection_open", "source_connected",
                "source_disconnected", "source_connection_open", "source_connected"]
            assert [event["time"] for event in events] == [0, 0, 2, 3, 3]
            assert events[0]["source_id"] is None
            assert events[1]["source_id"] == events[2]["source_id"] == source.sensor.source_id
            assert events[0]["connection_id"] == events[2]["connection_id"] == "C000001"
            assert events[3]["connection_id"] == "C000002"
            assert all(isinstance(event["wall_time"], (int, float)) and event["clock_mode"] == "simulated" for event in events)
            assert events[2]["wall_time"] >= events[0]["wall_time"]
            assert not any({"host", "port", "truth", "truth_id"} & event.keys() for event in events)
        finally:
            replacement.close()


def test_paged_event_history_retains_expiry_errors_and_connection_diagnostics(service):
    config = configuration()
    config.sensors[0].period = .2
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        source.detection(0)
        send_payload(source.socket, b"\xff")
        control.commit_step(0, {source.sensor.source_id: 4})
        control.begin_step(2)
        control.commit_step(2)
        source.close()
        wait_for(lambda: not service.sources()[0]["connected"])
        with RecordingReader(service.recording_path) as reader:
            all_events = reader.events(limit=100)
            paged = []
            for offset in range(0, len(all_events)+2, 2):
                paged.extend(reader.events(limit=2, offset=offset))
            assert paged == all_events
            kinds = [event["kind"] for event in paged]
            assert {"rejected_message", "track_expired", "source_disconnected"} <= set(kinds)
            assert kinds.count("track_expired") == kinds.count("rejected_message") == 1
            assert next(event for event in paged if event["kind"] == "track_expired")["time"] == 2
            assert reader.events(limit=2, offset=len(all_events)) == []


def test_export_uses_one_read_transaction_while_live_receiver_advances(service, tmp_path, monkeypatch):
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            source.detection(0)
            control.commit_step(0, {source.sensor.source_id: 3})
            original_export = RecordingReader._export_data
            advanced = []

            def export_then_advance(reader, path):
                assert reader.snapshot_count == 1
                if not advanced:
                    advanced.append(True)
                    control.begin_step(1)
                    source.detection(1)
                    control.commit_step(1, {source.sensor.source_id: 1})
                return original_export(reader, path)

            monkeypatch.setattr(RecordingReader, "_export_data", export_then_advance)
            with RecordingReader(service.recording_path) as live_reader:
                folder = live_reader.export(tmp_path/"consistent-export")
                assert live_reader.snapshot_count == live_reader.report_count == 2
            assert not (folder/"run.json").exists() and not (folder/"recording.sqlite").exists()
            with (folder/"metrics.csv").open(encoding="utf-8-sig", newline="") as stream:
                metrics = list(csv.DictReader(stream))
            with (folder/"reports.csv").open(encoding="utf-8-sig", newline="") as stream:
                reports = list(csv.DictReader(stream))
            assert len(metrics) == len(reports) == 1
            assert float(metrics[0]["time"]) == 0
        finally:
            source.close()


def test_control_connection_capacity_rejects_excess_and_releases_closed_slots(service, monkeypatch):
    import coastal_fusion.reception as reception
    assert reception.MAX_CONNECTIONS == 128
    monkeypatch.setattr(reception, "MAX_CONNECTIONS", 2)
    clients = []
    try:
        for count in (1, 2):
            clients.append(socket.create_connection(service.control_endpoint, timeout=2))
            wait_for(lambda: len(service._control_connections) == count)
        excess = socket.create_connection(service.control_endpoint, timeout=2)
        excess.settimeout(2)
        try:
            assert excess.recv(1) == b""
        finally:
            excess.close()
        assert len(service._control_connections) == 2
        clients.pop().close()
        wait_for(lambda: len(service._control_connections) == 1)
        with SessionClient(service.control_endpoint) as replacement:
            replacement.begin(configuration())
            wait_for(lambda: len(service._control_connections) == 2)
            replacement.begin_step(0)
            replacement.commit_step(0)
            assert service.latest_snapshot.time == 0
    finally:
        for client in clients:
            client.close()
        wait_for(lambda: len(service._control_connections) == 0)


def test_optional_view_limits_slice_before_copy_without_changing_latest_output_or_recording(service, monkeypatch):
    import coastal_fusion.reception as reception
    from coastal_fusion.domain import ReportRecord
    config = configuration()
    with SessionClient(service.control_endpoint) as control:
        control.begin(config)
        control.begin_step(0)
        source = Source(service, config)
        try:
            for second in range(6):
                if second:
                    control.begin_step(second)
                source.detection(second)
                control.commit_step(second, {source.sensor.source_id: 3 if second == 0 else 1})
            full = service.view_result()
            original_copy, copied_report_lengths = reception.deepcopy, []

            def observed_copy(value):
                if isinstance(value, list) and value and isinstance(value[0], ReportRecord):
                    copied_report_lengths.append(len(value))
                return original_copy(value)

            monkeypatch.setattr(reception, "deepcopy", observed_copy)
            limited = service.view_result(snapshot_limit=2, report_limit=3)
            assert copied_report_lengths == [3]
            assert limited.snapshots == full.snapshots[-2:]
            assert limited.snapshots[-1] is service.latest_snapshot
            assert limited.reports == full.reports[-3:]
            limited.reports[0].status = "local view edit"
            assert all(record.status == "incorporated" for record in service.view_result().reports)
            empty = service.view_result(snapshot_limit=0, report_limit=0)
            assert empty.snapshots == empty.reports == []
            with pytest.raises(ValueError, match="View limits"):
                service.view_result(report_limit=-1)
            with RecordingReader(service.recording_path) as reader:
                assert reader.snapshot_count == reader.report_count == 6
                assert reader.snapshot(5) == full.snapshots[-1]
                assert reader.reports(limit=20) == full.reports
            assert len(service.view_result().snapshots) == len(service.view_result().reports) == 6
        finally:
            source.close()


def test_opt_in_retention_preserves_filter_values_confirmation_and_expiry():
    from coastal_fusion.tracking import FusionTracker
    config = configuration()
    context = config.sensors[0].context()
    full = FusionTracker(config.tracking, {context.source_id: context}, config.epoch_datetime)
    bounded = FusionTracker(config.tracking, {context.source_id: context}, config.epoch_datetime, retention_limit=8)
    for second in range(30):
        report = str(second)
        observation = Observation(context.source_id, "radar", report, "opaque", second,
                                  (math.atan2(500+second, 1000+2*second), math.hypot(1000+2*second, 500+second)))
        assert full.process_group([observation], second) == bounded.process_group([observation], second)
        expected, actual = full.snapshot(second)[0], bounded.snapshot(second)[0]
        assert replace(expected, report_ids=()) == replace(actual, report_ids=())
    # EO/IR predictions may advance internal states; the retained real Update
    # remains available to Stone Soup's existing time-based deleter.
    assert full.expire(54) == bounded.expire(54) == []
    assert full.expire(55) == bounded.expire(55) == ["TR001"]


def test_partial_frame_polls_share_one_deadline_per_recv(monkeypatch):
    from coastal_fusion import reception

    class DelayedSocket:
        now = 0

        def settimeout(self, timeout):
            self.wait = timeout

        def recv(self, size):
            self.now += self.wait
            if self.now == 1:
                return b"x"
            raise socket.timeout()

    request = DelayedSocket()
    monkeypatch.setattr(reception, "time", SimpleNamespace(monotonic=lambda: request.now))
    monkeypatch.setattr(reception, "IO_TIMEOUT", 1.25)
    reader = reception._FrameReader(request, lambda: request.now < 3)
    assert reader.recv(1) == b"x"
    with pytest.raises(socket.timeout):
        reader.recv(1)
    assert request.now == 2.25


@pytest.mark.parametrize("channel", ["endpoint", "control_endpoint"])
def test_stop_leaves_accepted_socket_close_to_its_reader(service, monkeypatch, channel):
    server, = (item for item in service._servers if item.server_address == getattr(service, channel))
    accept = server.get_request
    reading = threading.Event()
    accepted = []
    closed_by = []

    class ObservedRequest:
        def __init__(self, request):
            self.request = request

        def __getattr__(self, name):
            return getattr(self.request, name)

        def recv(self, size):
            self.reader = threading.current_thread()
            reading.set()
            return self.request.recv(size)

        def close(self):
            closed_by.append(threading.current_thread())
            # Record an unsafe close without actually racing Winsock in the test.
            if threading.current_thread() is self.reader:
                self.request.close()

    def observe_accept():
        request, address = accept()
        observed = ObservedRequest(request)
        accepted.append(observed)
        return observed, address

    monkeypatch.setattr(server, "get_request", observe_accept)
    with socket.create_connection(server.server_address, timeout=2):
        assert reading.wait(3)
        service.stop()
        request, = accepted
        assert closed_by == [request.reader]
        assert request.fileno() == -1


def test_stop_closes_own_partial_data_and_control_frames_without_waiting_for_timeout(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"close.sqlite", test_mode=True)
    receiver.activate(port=0)
    endpoints = receiver.endpoint, receiver.control_endpoint
    connections = [socket.create_connection(endpoint, timeout=2) for endpoint in endpoints]
    try:
        for connection in connections:
            connection.sendall(struct.pack("<I", 100)+b"{")
        wait_for(lambda: receiver.statistics()["connections"] == 1 and len(receiver._control_connections) == 1)
        workers = list(receiver._server_threads)
        started = time.monotonic()
        receiver.stop()
        assert time.monotonic()-started < 2
        assert not receiver.is_active and receiver.statistics()["connections"] == 0
        assert workers and not any(thread.is_alive() for thread in workers)
        for connection in connections:
            connection.settimeout(1)
            try:
                assert connection.recv(1) == b""
            except ConnectionResetError:
                pass  # Windows may reset an intentionally incomplete frame.
    finally:
        for connection in connections:
            connection.close()
        receiver.stop()


@pytest.mark.parametrize("update,match", [
    ({"fusion_period": 0}, "Fusion period"),
    ({"metrics": {"p": 0}}, "GOSPA order"),
    ({"epoch": "2026-01-01T00:00:00"}, "UTC offset"),
])
def test_invalid_new_session_does_not_destroy_active_session(service, update, match):
    with SessionClient(service.control_endpoint) as control:
        control.begin(configuration())
        session, path = service.session_id, service.recording_path
        with pytest.raises(RuntimeError, match=match):
            control.begin(update)
        assert service.session_id == session and service.recording_path == path and service.is_active

