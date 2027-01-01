"""Real-loopback contracts; no simulator truth enters reception.

These checks preserve the existing scientific oracles. They exercise complete
TCP framing, causal decisions and resource closure using public source data.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import socket
import struct
import time

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient
from tests.reception.test_reception_service import Source, wait_for


def public_input_configuration(*, period=5.0, confirmation_hits=1, kinds=("radar", "ais", "eoir")):
    config = ScenarioConfig(duration=400, fusion_period=period)
    config.vessels = []
    config.sensors = [sensor for sensor in config.sensors if sensor.kind in kinds]
    for sensor in config.sensors:
        sensor.period = period
        sensor.loss_probability = sensor.channel_loss_probability = 0.0
        sensor.send_delay = sensor.delay = sensor.delay_jitter = 0.0
    config.tracking.confirmation_hits = confirmation_hits
    return config


@contextmanager
def tcp_session(tmp_path, config, *, history_limit=16):
    receiver = ReceptionService(recording_path=tmp_path / "recordings",
                                history_limit=history_limit, test_mode=True)
    receiver.activate(port=0)
    sources = []
    try:
        with SessionClient(receiver.control_endpoint, timeout=15) as control:
            control.begin(config)
            control.begin_step(0)
            sources = [Source(receiver, config, sensor) for sensor in config.sensors]
            yield receiver, control, sources
    finally:
        for source in sources:
            source.close()
        receiver.stop()


def commit_initial(control, sources, *, detections=True):
    counts = {}
    for source in sources:
        if detections:
            source.detection(0, identity="224000001" if source.sensor.kind == "ais" else None,
                             classification="Small boat" if source.sensor.kind == "eoir" else None)
        counts[source.sensor.source_id] = 3 if detections else 2
    return control.commit_step(0, counts)


def test_fragmented_detection_cannot_satisfy_complete_frame_barrier(tmp_path):
    config = public_input_configuration(kinds=("radar",))
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        source = sources[0]
        wait_for(lambda: receiver.statistics()["frames_received"] == 2)
        observation = source.observation(0)
        payload = source.codec.detection(observation).SerializeToString()
        framed = struct.pack("<I", len(payload)) + payload
        source.socket.sendall(framed[:7])
        with ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(control.commit_step, 0, {source.sensor.source_id: 3})
            time.sleep(.08)
            assert not result.done()
            assert receiver.statistics()["frames_received"] == 2
            assert receiver.latest_snapshot is None
            source.socket.sendall(framed[7:19])
            time.sleep(.03)
            assert not result.done()
            source.socket.sendall(framed[19:])
            result.result(timeout=4)
        assert receiver.statistics()["frames_received"] == 3
        assert len(receiver.latest_snapshot.tracks) == 1
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(observation.report_id)
            assert row.received_at == row.incorporated_at == row.decision_at == 0
            assert row.status == "incorporated"


def test_tcp_old_origins_and_duplicate_wire_attempts_keep_original_decision(tmp_path):
    config = public_input_configuration()
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        radar, ais, eoir = sources
        first = radar.observation(0)
        radar.send(radar.codec.detection(first))
        ais.detection(0, identity="224000001")
        eoir.detection(0, classification="Small boat")
        control.commit_step(0, {source.sensor.source_id: 3 for source in sources})
        control.begin_step(2)
        radar.detection(1)
        ais.detection(2, identity="224000001")
        eoir.detection(2, classification="Small boat")
        control.commit_step(2, {source.sensor.source_id: 1 for source in sources})
        control.begin_step(5)
        control.commit_step(5)
        control.begin_step(6)
        radar.send(radar.codec.detection(first))
        late = radar.detection(1.5, sequence=100)
        control.commit_step(6, {radar.sensor.source_id: 2})
        control.begin_step(10)
        control.commit_step(10)
        with RecordingReader(receiver.recording_path) as reader:
            original, rejected = reader.report(first.report_id), reader.report(late)
            assert original.status == "incorporated" and original.incorporated_at == 0
            assert rejected.status == "rejected_out_of_sequence"
            assert rejected.incorporated_at is None and rejected.track_number is None
            assert rejected.decision_at >= rejected.received_at
            assert any(event["kind"] == "duplicate_report_received" for event in reader.events())
            assert reader.report_count == 7
        track = receiver.latest_snapshot.tracks[0]
        assert track.last_kinematic_at == 2 and track.position_aoi == 8


def test_tcp_publication_prediction_does_not_refresh_position_or_attributes(tmp_path):
    config = public_input_configuration()
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        radar, _ais, eoir = sources
        commit_initial(control, sources)
        control.begin_step(5)
        radar.detection(4)
        eoir.detection(5, classification="Large ship")
        control.commit_step(5, {radar.sensor.source_id: 1, eoir.sensor.source_id: 1})
        first = receiver.latest_snapshot.tracks[0]
        assert (first.last_kinematic_at, first.position_aoi) == (4, 1)
        assert (first.identity_at, first.identity_aoi) == (0, 5)
        assert (first.classification_at, first.classification_aoi) == (5, 0)
        assert first.classification == "Large ship"
        control.begin_step(10)
        control.commit_step(10)
        second = receiver.latest_snapshot.tracks[0]
        assert second.internal_time == first.internal_time
        assert (second.last_kinematic_at, second.position_aoi) == (4, 6)
        assert (second.identity_at, second.identity_aoi) == (0, 10)
        assert (second.classification_at, second.classification_aoi) == (5, 5)
        assert second.distinct_hits == first.distinct_hits


def test_tcp_confirmation_recovery_at_expiry_boundary_and_new_number_after_drop(tmp_path):
    config = public_input_configuration(period=1.0, confirmation_hits=3, kinds=("radar",))
    config.sensors[0].period = .4  # Five radar sweeps, independent of the 1 s publication grid.
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        source = sources[0]
        commit_initial(control, sources)
        assert not receiver.latest_snapshot.tracks[0].confirmed
        for origin in (1, 2):
            control.begin_step(origin)
            source.detection(origin)
            control.commit_step(origin, {source.sensor.source_id: 1})
        confirmed = receiver.latest_snapshot.tracks[0]
        assert confirmed.number == "TR001" and confirmed.confirmed
        assert confirmed.distinct_hits == 3
        control.begin_step(3)
        control.commit_step(3)
        assert receiver.latest_snapshot.tracks[0].last_kinematic_at == 2
        # No earlier tick has exceeded the timeout. An actual observation at
        # equality may preserve the existing track; prediction alone does not.
        control.begin_step(4)
        source.detection(4)
        control.commit_step(4, {source.sensor.source_id: 1})
        recovered = receiver.latest_snapshot.tracks[0]
        assert recovered.number == "TR001" and recovered.last_kinematic_at == 4
        assert recovered.position_aoi == 0 and recovered.distinct_hits == 4
        for instant in (5, 6):
            control.begin_step(instant)
            control.commit_step(instant)
            assert receiver.latest_snapshot.tracks[0].number == "TR001"
        assert receiver.latest_snapshot.tracks[0].position_aoi == 2
        control.begin_step(7)
        control.commit_step(7)
        assert receiver.latest_snapshot.tracks == ()
        control.begin_step(8)
        source.detection(8)
        control.commit_step(8, {source.sensor.source_id: 1})
        new = receiver.latest_snapshot.tracks[0]
        assert new.number == "TR002" and not new.confirmed and new.distinct_hits == 1
        assert new.last_kinematic_at == 8 and new.position_aoi == 0
        with RecordingReader(receiver.recording_path) as reader:
            expired = [row for row in reader.events() if row["kind"] == "track_expired"]
            assert [(row["track_number"], row["time"]) for row in expired] == [("TR001", 7)]


def test_unconfirmed_candidate_expires_during_silence_and_cannot_reuse_number(tmp_path):
    config = public_input_configuration(period=1.0, confirmation_hits=3, kinds=("radar",))
    config.sensors[0].period = .4
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        source = sources[0]
        commit_initial(control, sources)
        for instant in (1, 2):
            control.begin_step(instant)
            control.commit_step(instant)
            assert not receiver.latest_snapshot.tracks[0].confirmed
        control.begin_step(3)
        control.commit_step(3)
        assert receiver.latest_snapshot.tracks == ()
        control.begin_step(4)
        source.detection(4)
        control.commit_step(4, {source.sensor.source_id: 1})
        candidate = receiver.latest_snapshot.tracks[0]
        assert candidate.number == "TR002" and not candidate.confirmed


def available_configuration(*, period=1.0, group_wait=.2, kinds=("radar",)):
    config = public_input_configuration(period=period, kinds=kinds)
    config.temporal_mode = "available"
    config.data_group_wait = group_wait
    return config


def test_available_group_waits_for_its_window_and_accepts_exact_deadline(tmp_path):
    config = available_configuration(group_wait=.4)
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        source = sources[0]
        commit_initial(control, sources, detections=False)
        first = source.observation(0, sequence=1, east=1000)
        second = source.observation(0, sequence=2, east=3000)
        control.begin_step(.1)
        source.send(source.codec.detection(first))
        control.commit_step(.1, {source.sensor.source_id: 1})
        with RecordingReader(receiver.recording_path) as reader:
            pending = reader.report(first.report_id)
            assert pending.status == "pending_fusion" and pending.track_number is None
        assert receiver.latest_snapshot.time == 0 and receiver.latest_snapshot.tracks == ()
        assert receiver._coordinator.tracker._tracks == {}
        # A duplicate frame cannot close the group or move its deadline.
        control.begin_step(.2)
        source.send(source.codec.detection(first))
        control.commit_step(.2, {source.sensor.source_id: 1})
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.report(first.report_id).status == "pending_fusion"
            assert any(row["kind"] == "duplicate_report_received" for row in reader.events())
        control.begin_step(.5)
        source.send(source.codec.detection(second))
        control.commit_step(.5, {source.sensor.source_id: 1})
        with RecordingReader(receiver.recording_path) as reader:
            actual = [reader.report(item.report_id) for item in (first, second)]
            assert [row.incorporated_at for row in actual] == [.5, .5]
            assert {row.track_number for row in actual} == {"TR001", "TR002"}
            closures = [row for row in reader.events() if row["kind"] == "source_group_closed"]
            assert [(row["closure"], row["received_count"]) for row in closures] == [("bounded_wait", 2)]
        # Incorporation at .5 does not rewrite publication 0 or invent a new
        # scientific publication before the separately configured instant 1.
        assert receiver.latest_snapshot.time == 0 and receiver.latest_snapshot.tracks == ()
        control.begin_step(1)
        control.commit_step(1)
        assert len(receiver.latest_snapshot.tracks) == 2
        assert all(track.position_aoi == 1 for track in receiver.latest_snapshot.tracks)
        control.begin_step(1.1)
        late = source.detection(0, sequence=100, east=3000)
        control.commit_step(1.1, {source.sensor.source_id: 1})
        with RecordingReader(receiver.recording_path) as reader:
            rejected = reader.report(late)
            assert rejected.status == "rejected_group_closed"
            assert rejected.incorporated_at is None and rejected.track_number is None


def test_available_earlier_origin_holds_later_origin_until_its_window_closes(tmp_path):
    config = available_configuration(group_wait=.4, kinds=("radar", "ais"))
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        radar, ais = sources
        commit_initial(control, sources, detections=False)
        cooperative = ais.observation(.05, identity="224000001")
        control.begin_step(.1)
        ais.send(ais.codec.detection(cooperative))
        control.commit_step(.1, {ais.sensor.source_id: 1})
        first = radar.observation(0, sequence=1)
        control.begin_step(.3)
        radar.send(radar.codec.detection(first))
        control.commit_step(.3, {radar.sensor.source_id: 1})
        control.begin_step(.5)
        control.commit_step(.5)
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.report(cooperative.report_id).status == "pending_fusion"
        assert receiver._coordinator.tracker._tracks == {}
        control.begin_step(.7)
        control.commit_step(.7)
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.report(first.report_id).incorporated_at == .7
            assert reader.report(cooperative.report_id).incorporated_at == .7
            assert reader.report_count == 2
            closures = [row for row in reader.events() if row["kind"] == "source_group_closed"]
            assert [(row["observed_at"], row["time"]) for row in closures] == [(0, .7), (.05, .7)]
        control.begin_step(1)
        control.commit_step(1)
        track = receiver.latest_snapshot.tracks[0]
        assert track.identity == "224000001" and track.last_kinematic_at == .05
        assert track.position_aoi == pytest.approx(.95)


def test_available_open_group_closes_after_source_disconnect_without_another_frame(tmp_path):
    config = available_configuration(group_wait=.4)
    with tcp_session(tmp_path, config) as (receiver, control, sources):
        source = sources[0]
        commit_initial(control, sources, detections=False)
        first = source.observation(0, sequence=1)
        control.begin_step(.1)
        source.send(source.codec.detection(first))
        control.commit_step(.1, {source.sensor.source_id: 1})
        source.close()
        wait_for(lambda: not receiver.sources()[0]["connected"])
        frames_before_deadline = receiver.statistics()["frames_received"]
        control.begin_step(.5)
        control.commit_step(.5)
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(first.report_id)
            assert row.status == "incorporated" and row.incorporated_at == .5
            assert row.received_at == .1 and row.observed_at == 0
            closures = [event for event in reader.events() if event["kind"] == "source_group_closed"]
            assert [(event["time"], event["received_count"]) for event in closures] == [(.5, 1)]
        control.begin_step(1)
        control.commit_step(1)
        assert receiver.statistics()["frames_received"] == frames_before_deadline
        assert receiver.latest_snapshot.tracks[0].position_aoi == 1
        assert not receiver.sources()[0]["connected"]


def test_available_pending_kinematics_are_processed_before_expiry_without_refreshing_aoi(tmp_path):
    config = available_configuration(group_wait=1.1, kinds=("radar", "ais"))
    config.sensors[0].period = 5.
    with tcp_session(tmp_path, config, history_limit=64) as (receiver, control, sources):
        radar, ais = sources
        commit_initial(control, sources, detections=False)
        initial = radar.observation(10)
        control.begin_step(10)
        radar.send(radar.codec.detection(initial))
        control.commit_step(10, {radar.sensor.source_id: 1})
        control.begin_step(12)
        control.commit_step(12)
        assert receiver.latest_snapshot.tracks[0].number == "TR001"
        cooperative = ais.observation(34.9, identity="224000001")
        control.begin_step(34.9)
        ais.send(ais.codec.detection(cooperative))
        control.commit_step(34.9, {ais.sensor.source_id: 1})
        control.begin_step(35.1)
        control.commit_step(35.1)
        data = receiver._coordinator.tracker._tracks["TR001"]
        assert data.last_kinematic_at == 10
        assert receiver.latest_snapshot.time == 35
        before_closure = receiver.latest_snapshot.tracks[0]
        assert before_closure.last_kinematic_at == 10 and before_closure.position_aoi == 25
        assert before_closure.identity is None
        with RecordingReader(receiver.recording_path) as reader:
            pending = reader.report(cooperative.report_id)
            assert pending.status == "pending_fusion" and pending.track_number is None
            assert not any(row["kind"] == "track_expired" for row in reader.events())
        control.begin_step(36)
        control.commit_step(36)
        recovered = receiver.latest_snapshot.tracks[0]
        assert recovered.number == "TR001" and recovered.last_kinematic_at == 34.9
        assert recovered.position_aoi == pytest.approx(1.1)
        assert recovered.identity == "224000001" and recovered.identity_aoi == pytest.approx(1.1)
        assert before_closure.last_kinematic_at == 10 and before_closure.position_aoi == 25


@pytest.mark.parametrize("pending_kind", [None, "eoir"])
def test_available_silence_or_pending_eoir_cannot_postpone_drop_and_new_identity(tmp_path, pending_kind):
    config = available_configuration(group_wait=1.1, kinds=("radar", "ais", "eoir"))
    config.sensors[0].period = 5.
    with tcp_session(tmp_path, config, history_limit=64) as (receiver, control, sources):
        radar, ais, eoir = sources
        commit_initial(control, sources, detections=False)
        initial = radar.observation(10)
        control.begin_step(10)
        radar.send(radar.codec.detection(initial))
        control.commit_step(10, {radar.sensor.source_id: 1})
        if pending_kind == "eoir":
            attribute = eoir.observation(34.9, classification="Large ship")
            control.begin_step(34.9)
            eoir.send(eoir.codec.detection(attribute))
            control.commit_step(34.9, {eoir.sensor.source_id: 1})
        control.begin_step(35.1)
        control.commit_step(35.1)
        assert receiver._coordinator.tracker._tracks == {}
        with RecordingReader(receiver.recording_path) as reader:
            expirations = [row for row in reader.events() if row["kind"] == "track_expired"]
            assert [(row["track_number"], row["time"]) for row in expirations] == [("TR001", 35.1)]
        new = ais.observation(36, identity="224000001")
        control.begin_step(36)
        ais.send(ais.codec.detection(new))
        control.commit_step(36, {ais.sensor.source_id: 1})
        control.begin_step(38)
        control.commit_step(38)
        track = receiver.latest_snapshot.tracks[0]
        assert track.number == "TR002" and track.last_kinematic_at == 36
        assert track.position_aoi == 2 and track.classification is None


def test_available_standalone_bounded_wait_and_silence_need_no_next_input(tmp_path):
    config = available_configuration(period=.05, group_wait=.05)
    config.tracking.timeout = .2
    receiver = ReceptionService(config, recording_path=tmp_path / "standalone",
                                history_limit=16, test_mode=False)
    receiver.activate(port=0)
    source = None
    try:
        # This is the receiver's public activation epoch, not private truth or
        # an assumption that scenario UTC equals actual computer reception.
        config.epoch = receiver.public_config["epoch"]
        source = Source(receiver, config)
        identifier = source.detection(0)
        wait_for(lambda: any(row.report_id == identifier and row.status == "incorporated"
                             for row in receiver.view_result().reports), timeout=3)
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(identifier)
            assert row.incorporated_at >= row.received_at + .05 - 1e-6
            assert row.observed_at == 0 and row.received_wall_at is not None
        assert receiver.statistics()["effective_clock_mode"] == "realtime"
        assert receiver.statistics()["pending_observations"] == 0
        wait_for(lambda: receiver.current_time > .3 and receiver.latest_snapshot is not None
                 and receiver.latest_snapshot.tracks == (), timeout=3)
        assert receiver.sources()[0]["connected"]
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.report_count == 1
            assert any(event["kind"] == "track_expired" for event in reader.events())
    finally:
        if source is not None:
            source.close()
        receiver.stop()


def test_available_standalone_uses_receiver_window_without_an_explicit_setting(tmp_path):
    config = available_configuration(period=.05, group_wait=None)
    config.sensors[0].period = .5
    receiver = ReceptionService(config, recording_path=tmp_path / "default-window", causal_input=True)
    receiver.activate(port=0)
    source = None
    try:
        config.epoch = receiver.public_config["epoch"]
        source = Source(receiver, config)
        identifier = source.detection(0)
        wait_for(lambda: any(row.report_id == identifier and row.status == "incorporated"
                             for row in receiver.view_result().reports), timeout=3)
        assert receiver.statistics()["pending_observations"] == 0
        with RecordingReader(receiver.recording_path) as reader:
            row = reader.report(identifier)
            assert reader.configuration["data_group_wait"] == .52
            assert row.incorporated_at == pytest.approx(row.received_at + .52)
            assert row.track_number == "TR001"
    finally:
        if source is not None:
            source.close()
        receiver.stop()


def test_causal_clock_rejects_manifests_before_applying_a_step(tmp_path):
    config = available_configuration()
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True, causal_input=True)
    receiver.activate(port=0)
    try:
        with SessionClient(receiver.control_endpoint) as control:
            control.begin(config, clock_only=True)
            with pytest.raises(RuntimeError, match="Unexpected step fields"):
                control._call("begin_step", time=1., group_manifests=[])
            control.begin_step(0.)
            control.commit_step(0.)
            assert receiver.current_time == 0.
    finally:
        receiver.stop()


@pytest.mark.parametrize("repeat", range(3))
def test_reception_stop_closes_partial_connections_and_owned_workers(tmp_path, repeat):
    receiver = ReceptionService(recording_path=tmp_path / f"partial-{repeat}", test_mode=True)
    receiver.activate(port=0)
    endpoints = (receiver.endpoint, receiver.control_endpoint)
    sockets = []
    try:
        sockets = [socket.create_connection(endpoint, timeout=2) for endpoint in endpoints]
        for connection in sockets:
            connection.sendall(struct.pack("<I", 4096) + b"{")
        wait_for(lambda: receiver.statistics()["connections"] == 1
                 and len(receiver._control_connections) == 1)
        workers = [*receiver._server_threads, receiver._clock_thread, receiver._storage_thread]
        started = time.monotonic()
        receiver.stop()
        assert time.monotonic() - started < 2.0
        assert not receiver.is_active and receiver.statistics()["connections"] == 0
        assert all(thread is None or not thread.is_alive() for thread in workers)
        for connection in sockets:
            connection.settimeout(1)
            try:
                assert connection.recv(1) == b""
            except ConnectionResetError:
                pass
    finally:
        for connection in sockets:
            connection.close()
        receiver.stop()

