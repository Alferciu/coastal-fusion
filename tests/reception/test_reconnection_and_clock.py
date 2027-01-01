"""Independent startup, causal reconnection and explicit automatic clock changes."""
from dataclasses import asdict
from datetime import datetime
import socket
import time

import pytest

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient, public_configuration
from coastal_fusion.simulator import SimulatorService


def configuration(duration=5):
    config = ScenarioConfig(duration=duration, fusion_period=1, truth_step=.1, interactive=True)
    config.tracking.confirmation_hits = 1
    for source in config.sensors:
        source.period, source.offset = 1, 0
    return config


def unused_endpoints():
    with socket.socket() as data, socket.socket() as control:
        data.bind(("127.0.0.1", 0))
        control.bind(("127.0.0.1", 0))
        return data.getsockname(), control.getsockname()


def wait_for(predicate, timeout=5):
    deadline = time.monotonic()+timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for causal service state")
        time.sleep(.01)


def assert_original_observation_mapping(reports, config, marker, local_minimum):
    """Check actual local/session/UTC evidence instead of weakening origin checks."""
    assert reports
    for report in reports:
        assert report.observed_local_at >= local_minimum
        assert report.observed_at == pytest.approx(report.observed_local_at + marker["session_offset"], abs=1e-6)
        assert (datetime.fromisoformat(report.observed_utc)-config.epoch_datetime).total_seconds() == pytest.approx(report.observed_local_at, abs=1e-6)


def test_simulator_advances_without_receiver_and_late_connection_sends_only_new_reports(tmp_path):
    data, control = unused_endpoints()
    simulator = SimulatorService(configuration(), data, control, rate=0)
    receiver = ReceptionService(recording_path=tmp_path/"late", test_mode=True)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        assert simulator.state == "running" and simulator.current_time == 2
        assert simulator.connection_state == "waiting" and not simulator.error
        assert simulator.truth_snapshot
        receiver.activate(port=data[1], control_port=control[1])
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint)
        simulator.step_to(5)
        assert simulator.state == "completed" and not simulator.error
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            reports = reader.reports(limit=1000)
            marker = reader.executions()[0]
            assert_original_observation_mapping(reports, simulator.configuration, marker, 2)
            assert reader.snapshot(0).local_time >= 2
            assert reader.snapshot(0).time >= marker["session_start"]
            assert any(reader.snapshot(i).metrics.gospa is not None for i in range(reader.snapshot_count))
            assert reader.snapshot(reader.snapshot_count-1).metrics.gospa is None
            assert reader.metadata["simulation_options"]["clock_step"] == .1
        assert any(report["status"] == "receiver_unavailable" for report in simulator.recent_reports)
        assert receiver.latest_snapshot.truth == ()
    finally:
        simulator.stop()
        receiver.stop()


@pytest.mark.parametrize(("mode", "decision_time", "first_track_publication"), [
    ("available", .35, .6),
    ("reference", 4.6, 4.6),
])
def test_late_receiver_attachment_preserves_group_origins_and_publications(
        tmp_path, mode, decision_time, first_track_publication):
    config = configuration(duration=8)
    config.temporal_mode = mode
    config.cycle_interval = 5. if mode == "reference" else None
    config.data_group_wait = .25 if mode == "available" else None
    config.vessels.extend([
        VesselConfig(truth_id="second", identity="224000002", initial_state=[2000, 2, 900, 1]),
        VesselConfig(truth_id="third", identity="224000003", initial_state=[2800, 2, 1400, 1]),
    ])
    for source in config.sensors:
        source.period = .25
    unused, _ = unused_endpoints()
    simulator = SimulatorService(config, unused, None, rate=0)
    receiver = ReceptionService(recording_path=tmp_path, test_mode=True,
                                desktop_temporal_mode=mode, desktop_cycle_interval=5.)
    try:
        simulator.start(background=False)
        simulator.step_to(.35)
        assert simulator.running and simulator.connection_state == "waiting"
        receiver.activate(port=0)
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint,
                                  console_processing=(mode, 5.))
        # The next heartbeat attaches at local .4 with a fresh capture at 0.
        # The first observation is local .5: raw binary subtraction and the
        # timestamp decoded from SAPIENT represent session .1 differently.
        simulator.step_to(1.)
        assert simulator.connection_state == "connected", simulator.connection_error
        assert simulator.session_offset == -.4
        if mode == "reference":
            assert receiver.latest_snapshot.time == .6
            assert not receiver.latest_snapshot.tracks
            simulator.step_to(5.)
        with RecordingReader(receiver.recording_path) as reader:
            marker = reader.executions()[0]
            assert marker["local_start"] == .4 and marker["session_start"] == 0.
            reports = reader.reports(limit=1000)
            assert_original_observation_mapping(reports, config, marker, .5)
            first = [report for report in reports if report.observed_local_at == .5]
            assert len(first) == 9
            assert {(report.observed_at, report.received_at) for report in first} == {(.1, .1)}
            assert {report.status for report in first} == {"incorporated"}
            assert {report.incorporated_at for report in first} == {decision_time}
            candidates = {r.track_number for r in first if r.kind == "radar" and r.association == "new_candidate"}
            confirmed = {r.track_number for r in first if r.kind == "ais" and r.association == "confirmed_update"}
            assert len(candidates) == 3 and confirmed == candidates
            if mode == "available":
                events = reader.events(limit=1000)
                closed = [event for event in events if event.get("kind") == "source_group_closed"
                          and event["observed_at"] == .1]
                assert len(closed) == 3
                assert all(event["time"] == .35 and event["received_count"] == 3
                           and event["closure"] == "bounded_wait" for event in closed)
            output = next(reader.snapshot(index) for index in range(reader.snapshot_count)
                          if reader.snapshot(index).tracks)
            assert output.time == first_track_publication
            assert {track.number for track in output.tracks if track.confirmed} == candidates
    finally:
        simulator.stop()
        receiver.stop()


def test_receiver_restart_creates_new_session_without_replaying_old_observations(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"reconnect", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(configuration(8), receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        first_id = receiver.session_id
        receiver.stop()
        assert all(not source["connected"] for source in receiver.sources())
        simulator.step_to(4)
        assert simulator.running and not simulator.error and simulator.connection_state == "waiting"
        receiver.activate(port=0)
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint)
        simulator.step_to(8)
        assert receiver.session_id != first_id
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            marker = reader.executions()[0]
            assert_original_observation_mapping(reader.reports(limit=1000), simulator.configuration, marker, 4)
            assert reader.snapshot(0).local_time >= 4
            assert reader.snapshot(0).time >= marker["session_start"]
        assert simulator.state == "completed"
    finally:
        simulator.stop()
        receiver.stop()


def test_test_clock_freezes_during_pause_then_finalizes_prediction_tail(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"clock", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(configuration(20), receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        simulator.pause()
        paused_time = receiver.current_time
        time.sleep(.15)
        assert receiver.current_time == paused_time
        assert receiver.statistics()["effective_clock_mode"] == "simulated"
        simulator.resume()
        simulator.step_to(3)
        simulator.stop()
        wait_for(lambda: receiver.current_time > 3.1)
        assert receiver.statistics()["effective_clock_mode"] == "waiting"
        assert all(not source["connected"] for source in receiver.sources())
        assert receiver.latest_snapshot.metrics.gospa is None
    finally:
        simulator.stop()
        receiver.stop()


def test_static_geography_is_public_but_reference_and_controls_are_not():
    config = configuration()
    config.map_settings = {"kind": "iberia", "vessels": [{"private": True}]}
    public = public_configuration(config)
    assert public["map_settings"] == {"kind": "iberia"}
    assert not {"vessels", "control_events", "seed"} & public.keys()


def test_atomic_presentation_view_does_not_change_the_simulated_world(tmp_path):
    data, control = unused_endpoints()
    simulator = SimulatorService(configuration(), data, control, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        view = simulator.presentation_view()
        assert view["time"] == 2 and all(point.time == 2 for point in view["truth"])
        view["configuration"].vessels.clear()
        assert simulator.configuration.vessels
    finally:
        simulator.stop()


def test_unexpected_control_disconnect_coasts_and_reconnects_without_old_reports(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"unexpected", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(configuration(8), receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        previous = receiver.session_id
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            original_ids = {row.report_id for row in reader.reports(limit=1000)}
        simulator._session.connection.shutdown(socket.SHUT_RDWR)
        simulator._session.connection.close()
        wait_for(lambda: receiver.statistics()["effective_clock_mode"] == "coasting")
        simulator.step_to(3)
        assert simulator.running and simulator.connection_state == "waiting"
        assert simulator.evaluation_sink.writer is None
        simulator.set_destination(receiver.endpoint, receiver.control_endpoint)
        simulator.step_to(5)
        assert receiver.session_id == previous and simulator.connection_state == "connected"
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            rows = reader.reports(limit=1000)
            assert original_ids <= {row.report_id for row in rows}
            resumed = [row for row in rows if row.report_id not in original_ids]
            assert_original_observation_mapping(resumed, simulator.configuration, reader.executions()[0], 3)
            assert len(reader.executions()) == 1
    finally:
        simulator.stop()
        receiver.stop()


@pytest.mark.parametrize("limits", [{"max_recording_bytes": 1}, {"max_session_seconds": .15}])
def test_recording_limits_close_reception_and_preserve_the_session(tmp_path, limits):
    receiver = ReceptionService(recording_path=tmp_path/"quota", **limits)
    receiver.activate(port=0)
    path = receiver.recording_path
    try:
        wait_for(lambda: not receiver.is_active)
        receiver.stop()
        assert receiver.statistics()["state"] == "quota_reached"
        assert receiver.statistics()["error"]
        assert path.is_file()
        with RecordingReader(path) as reader:
            assert reader.metadata["state"] == "quota_reached"
            assert any(row["kind"] == "recording_limit" for row in reader.events())
        assert not any(thread.is_alive() for thread in receiver._server_threads)
    finally:
        receiver.stop()


def test_wall_limit_during_pause_closes_the_simulator_evaluation_writer(tmp_path):
    receiver = ReceptionService(recording_path=tmp_path/"paused-quota", max_session_seconds=.7, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(configuration(10), receiver.endpoint, receiver.control_endpoint, rate=10)
    try:
        simulator.start()
        wait_for(lambda: simulator.current_time >= .2)
        simulator.pause()
        stamp = simulator.current_time
        wait_for(lambda: not receiver.is_active)
        wait_for(lambda: simulator.connection_state == "waiting")
        assert simulator.paused and simulator.current_time == stamp
        assert simulator.evaluation_sink.writer is None
        assert all(not source["connected"] for source in receiver.sources())
    finally:
        simulator.stop()
        receiver.stop()


def test_automatic_coasting_expires_tracks_without_fabricating_reference(tmp_path):
    config = configuration(3)
    config.fusion_period = .1
    config.tracking.timeout = .25
    for source in config.sensors:
        source.period = .1
    receiver = ReceptionService(recording_path=tmp_path/"expiry", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(.3)
        assert any(track.confirmed for track in receiver.latest_snapshot.tracks)
        simulator.stop()
        wait_for(lambda: receiver.latest_snapshot.time >= .6)
        assert not receiver.latest_snapshot.tracks
        assert receiver.latest_snapshot.truth == ()
        assert receiver.latest_snapshot.metrics.gospa is None
    finally:
        simulator.stop()
        receiver.stop()


def test_offline_simulator_accepts_and_records_motion_and_source_controls():
    data, control = unused_endpoints()
    simulator = SimulatorService(configuration(5), data, control, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(1)
        simulator.command("vessel-1", "stop")
        simulator.availability("vessel-1", "ais", False)
        simulator.step_to(3)
        assert simulator.running and simulator.connection_state == "waiting"
        assert [event["action"] for event in simulator.commands] == ["stop", "availability"]
        assert all(event["issued_at"] == 1 for event in simulator.commands)
        assert simulator.availability_state("vessel-1", "ais") is False
        assert simulator.truth_snapshot[0].state[1] == pytest.approx(0, abs=.01)
        assert simulator.truth_snapshot[0].state[3] == pytest.approx(0, abs=.01)
    finally:
        simulator.stop()


def test_set_destination_retries_a_closed_connection_even_when_ports_are_unchanged(tmp_path):
    data, control = unused_endpoints()
    receiver = ReceptionService(recording_path=tmp_path/"same-ports", test_mode=True)
    receiver.activate(port=data[1], control_port=control[1])
    simulator = SimulatorService(configuration(8), data, control, rate=0)
    try:
        simulator.start(background=False)
        simulator.step_to(2)
        old_session = receiver.session_id
        receiver.stop()
        receiver.activate(port=data[1], control_port=control[1])
        simulator.set_destination(data, control)
        simulator.step_to(4)
        assert simulator.connection_state == "connected" and not simulator.error
        assert receiver.session_id != old_session
        with RecordingReader(receiver.recording_path or receiver.last_recording_path) as reader:
            assert_original_observation_mapping(reader.reports(limit=1000), simulator.configuration, reader.executions()[0], 2)
    finally:
        simulator.stop()
        receiver.stop()
