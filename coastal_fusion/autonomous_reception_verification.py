"""Verify an independent SAPIENT source against a fresh Console."""

from datetime import datetime, timezone
import socket
from time import monotonic, sleep

from PySide6 import QtWidgets

from .config import ScenarioConfig, SensorConfig
from .domain import Observation
from .protocol import SapientCodec
from .recording import RecordingReader
from .transport import receive_payload, send_payload


def verify_autonomous(window):
    """Open wall-clock reception and display a radar report from another TCP socket."""
    assert not window.editor.origin_confirmed and window.simulator is None
    assert not window.console_test_mode.isChecked()
    window.receive_button.click()
    receiver = window.receiver
    assert receiver.is_active, window._last_error
    try:
        assert not receiver.public_config["sensors"]
        sensor = SensorConfig(name="Standalone radar", period=1.0, east=120.0, north=-80.0)
        sender = ScenarioConfig(sensors=[sensor], vessels=[])
        codec = SapientCodec(sender)

        def now():
            return sender.seconds(datetime.now(timezone.utc))

        with socket.create_connection(receiver.endpoint, timeout=3) as connection:
            send_payload(connection, codec.registration(sensor, now()).SerializeToString())
            reply = codec.parse(receive_payload(connection))
            assert reply.WhichOneof("content") == "registration_ack" and reply.registration_ack.acceptance
            send_payload(connection, codec.status(sensor, now()).SerializeToString())
            observed = now()
            report_id = codec.report_id(sensor.source_id, observed, 0)
            observation = Observation(sensor.source_id, "radar", report_id, report_id, observed, (0.25, 1000.0))
            send_payload(connection, codec.detection(observation).SerializeToString())

            end = monotonic() + 8
            while not (window.console_map.snapshot and window.console_map.snapshot.tracks):
                if monotonic() >= end:
                    raise TimeoutError("The Console did not display the standalone radar detection.")
                QtWidgets.QApplication.processEvents()
                sleep(0.02)
            source = receiver.sources()[0]
            assert source["source_id"] == sensor.source_id and source["status_received"]
            assert source["geometry_origin"] == "status_report"
            assert receiver.control_endpoint is None and not receiver.statistics()["messages_rejected"]
            assert window.simulator is None and not window.editor.origin_confirmed
            recording = receiver.recording_path
            facts = {"registered": reply.registration_ack.acceptance,
                     "source": source["name"], "report_id": report_id,
                     "track": window.console_map.snapshot.tracks[0].number}
    finally:
        window.stop_reception()
    with RecordingReader(recording) as captured:
        report = captured.report(report_id)
        assert report.status == "incorporated" and report.incorporated_at is not None
        assert captured.metadata["recording_mode"] == "normal" and not captured.executions()
    return {**facts, "recorded_status": report.status, "incorporated_at": report.incorporated_at}
