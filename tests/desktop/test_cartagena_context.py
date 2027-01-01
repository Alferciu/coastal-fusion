"""Keep Console-first reception in the scenario's own public frame."""

from datetime import datetime, timezone
from hashlib import sha256
from socket import create_connection

import pytest

from tests.paths import PROJECT_ROOT
from coastal_fusion.cartagena_tracking_verification import verify_cartagena_context
from coastal_fusion.causal_replay import compare_capture
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.domain import Observation
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.session_protocol import SessionClient
from coastal_fusion.transport import receive_payload, send_payload


def test_console_first_cartagena_updates_early_ais_candidates(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    try:
        window.show()
        scenario = PROJECT_ROOT / "tests/fixtures/scientific/cartagena_console_origin.json"
        evidence = verify_cartagena_context(window, scenario)
        assert evidence["initial_origin"] != evidence["effective_origin"]
    finally:
        window.close()


def test_next_simulated_run_can_prepare_a_new_public_frame(tmp_path):
    first = ScenarioConfig(name="First public frame", origin_latitude=42.)
    second = ScenarioConfig(name="Second public frame", origin_latitude=37.58)
    receiver = ReceptionService(recording_path=tmp_path, test_mode=True, causal_input=True)
    try:
        receiver.activate(port=0)
        receiver.prepare_test_configuration(first)
        with SessionClient(receiver.control_endpoint) as client:
            client.begin(first, clock_only=True)
            with pytest.raises(ValueError, match="waiting for a simulated run"):
                receiver.prepare_test_configuration(second)
            client.begin_step(0.)
            client.commit_step(0.)
            client.end(0.)
        first_capture = receiver.last_recording_path
        prior_hash = sha256(first_capture.read_bytes()).digest()
        receiver.prepare_test_configuration(second)
        assert receiver.public_config["origin_latitude"] == first.origin_latitude
        with SessionClient(receiver.control_endpoint) as client:
            client.begin(second, clock_only=True)
            client.begin_step(0.)
            client.commit_step(0.)
            client.end(0.)
        with RecordingReader(receiver.last_recording_path) as reader:
            assert reader.configuration["origin_latitude"] == second.origin_latitude
        assert sha256(first_capture.read_bytes()).digest() == prior_hash
    finally:
        receiver.stop()


def test_idle_normal_reception_rebinds_frame_without_restarting(qtbot, tmp_path):
    sensor = SensorConfig(name="Local radar", period=1.0, east=120.0, north=-80.0)
    scenario = ScenarioConfig(origin_latitude=37.58, origin_longitude=-0.983, sensors=[sensor])
    receiver = ReceptionService(recording_path=tmp_path, causal_input=True,
                                desktop_temporal_mode="available", data_group_wait=.25)
    try:
        receiver.activate(port=0)
        recording, session_id = receiver.recording_path, receiver.session_id
        epoch = receiver.public_config["epoch"]
        receiver.prepare_idle_normal_configuration(scenario)
        assert (receiver.recording_path, receiver.session_id) == (recording, session_id)
        assert receiver.public_config["epoch"] == epoch
        assert receiver.public_config["origin_latitude"] == scenario.origin_latitude

        codec = SapientCodec(scenario)

        def now():
            return scenario.seconds(datetime.now(timezone.utc))

        with create_connection(receiver.endpoint, timeout=3) as connection:
            send_payload(connection, codec.registration(sensor, now()).SerializeToString())
            assert codec.parse(receive_payload(connection)).registration_ack.acceptance
            send_payload(connection, codec.status(sensor, now()).SerializeToString())
            observed = now()
            report_id = codec.report_id(sensor.source_id, observed, 0)
            report = Observation(sensor.source_id, "radar", report_id, report_id, observed, (0.25, 1000.0))
            send_payload(connection, codec.detection(report).SerializeToString())
            receiver.prepare_idle_normal_configuration(ScenarioConfig(origin_latitude=42.0))
            assert receiver.public_config["origin_latitude"] == scenario.origin_latitude
            qtbot.waitUntil(lambda: bool(receiver.latest_snapshot and receiver.latest_snapshot.tracks), timeout=6000)
    finally:
        receiver.stop()

    with RecordingReader(recording) as captured:
        assert captured.configuration["origin_latitude"] == scenario.origin_latitude
        assert captured.configuration["epoch"] == epoch
        assert captured.metadata["causal_replay"]["public_config"] == captured.configuration
        assert captured.report(report_id).status == "incorporated"
    assert compare_capture(recording, scratch_directory=tmp_path)["identical"]
