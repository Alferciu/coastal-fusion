"""Reception closure freezes science; source loss while listening does not."""
import socket
import time

import pytest

from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService
from tests.reception.test_recording_modes import configuration
from tests.reception.test_reception_service import wait_for


@pytest.mark.parametrize("test_mode", [False, True])
def test_empty_reception_has_no_fictitious_cycles_and_stop_closes_resources(tmp_path, test_mode):
    receiver = ReceptionService(recording_path=tmp_path, test_mode=test_mode)
    receiver.activate(port=0)
    endpoints = receiver.endpoint, receiver.control_endpoint
    try:
        initial_time = receiver.current_time
        time.sleep(.16)
        assert receiver.current_time == initial_time
        assert receiver.latest_snapshot is None
        assert receiver.view_result().snapshots == []
        receiver.stop_reception()
        frozen = receiver.statistics()
        time.sleep(.16)
        assert receiver.statistics() == frozen
        assert frozen["effective_clock_mode"] == "stopped"
        assert frozen["connections"] == frozen["frames_received"] == 0
        assert receiver._clock_thread is None or not receiver._clock_thread.is_alive()
        for endpoint in endpoints:
            with socket.socket() as probe:
                probe.settimeout(.2)
                assert probe.connect_ex(endpoint) != 0
        if receiver.last_recording_path:
            with RecordingReader(receiver.last_recording_path) as reader:
                assert reader.snapshot_count == reader.report_count == 0
                assert reader.metadata["state"] == "completed"
        receiver.activate(port=0)
        assert receiver.is_active and receiver.latest_snapshot is None
    finally:
        receiver.stop()


def test_stopping_producer_keeps_prediction_expiry_and_recording_until_rx_stop(tmp_path):
    config = configuration(2)
    config.fusion_period = .05
    config.tracking.timeout = .2
    receiver = ReceptionService(config, recording_path=tmp_path)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint)
    try:
        simulator.start(background=False)
        simulator.step_to(.5)
        assert receiver.latest_snapshot.tracks
        simulator.stop()
        assert receiver.is_active and receiver.recording_path
        wait_for(lambda: receiver.latest_snapshot and not receiver.latest_snapshot.tracks)
        states = [track.status for frame in receiver.view_result().snapshots for track in frame.tracks]
        # LOST is a map presentation phase within coasting, not a new filter
        # state; the recorded scientific lifecycle ends with track_expired.
        assert "coasting" in states
        with RecordingReader(receiver.recording_path) as reader:
            assert any(event.get("kind") == "track_expired" for event in reader.events())
        receiver.stop_reception()
        frozen_time = receiver.current_time
        frozen_frames = tuple(receiver.view_result().snapshots)
        with RecordingReader(receiver.last_recording_path) as reader:
            count = reader.snapshot_count
            time.sleep(.12)
            assert reader.snapshot_count == count
        assert receiver.current_time == frozen_time
        assert tuple(receiver.view_result().snapshots) == frozen_frames
        assert not any(t.is_alive() for t in receiver._server_threads)
        assert not receiver._clock_thread.is_alive()
    finally:
        simulator.stop()
        receiver.stop()


@pytest.mark.parametrize("interactive", [False, True])
def test_source_toggle_stops_and_resumes_reports_over_the_same_tcp_connection(tmp_path, interactive):
    config = configuration(5)
    config.interactive = interactive
    config.sensors = config.sensors[:1]
    receiver = ReceptionService(config, recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
    source = config.sensors[0].source_id
    try:
        simulator.start(background=False)
        simulator.step_to(1)
        before = next(row for row in receiver.sources() if row["source_id"] == source)["messages_received"]
        simulator.set_source_availability(source, False)
        simulator.step_to(2.5)
        disabled = next(row for row in receiver.sources() if row["source_id"] == source)
        assert disabled["connected"] and disabled["messages_received"] == before
        assert any(track.predicted for frame in receiver.view_result().snapshots for track in frame.tracks)
        simulator.set_source_availability(source, True)
        simulator.step_to(4)
        resumed = next(row for row in receiver.sources() if row["source_id"] == source)
        assert resumed["connected"] and resumed["messages_received"] > before
        with RecordingReader(receiver.recording_path) as reader:
            reports = [record for record in reader.reports() if record.source_id == source]
            assert any(record.observed_at >= 3 for record in reports)
            assert not any(1 < record.observed_at <= 2.5 for record in reports)
    finally:
        simulator.stop()
        receiver.stop()
