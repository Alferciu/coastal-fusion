"""Stopping reception must not restart an earlier source-retention period."""
import time

import pytest

from coastal_fusion.reception import ReceptionService
from tests.reception.test_reception_service import Source, configuration, wait_for


@pytest.mark.parametrize("prior_state", ["disconnected", "connected", "disconnected_missing_time"])
def test_stop_preserves_prior_disconnect_and_timestamps_only_new_disconnects(tmp_path, prior_state):
    config = configuration()
    receiver = ReceptionService(recording_path=tmp_path, test_mode=True)
    receiver.activate(port=0)
    source = Source(receiver, config)
    source_id = source.sensor.source_id
    try:
        wait_for(lambda: receiver.sources() and receiver.sources()[0].get("registered"))
        if prior_state != "connected":
            source.close()
            wait_for(lambda: receiver.statistics()["connections"] == 0)
        with receiver.lock:
            state = receiver._states[source_id]
            assert state["connected"] == (prior_state == "connected")
            if prior_state == "disconnected_missing_time":
                # A disconnected source without a recorded wall instant still
                # needs a finite display-retention reference when RX closes.
                state.pop("disconnected_wall", None)
            else:
                # Age only the administrative display timestamp. The source
                # connection and disconnection above use the real TCP service.
                state["disconnected_wall"] = time.time()-61
            previous_disconnect = state.get("disconnected_wall")

        receiver.stop_reception()
        assert not state["connected"]
        expected = (previous_disconnect if prior_state == "disconnected"
                    else receiver._closed_wall_at)
        assert state["disconnected_wall"] == expected
        assert isinstance(expected, float) and expected > 0

        # A repeated stop is idempotent, including the retention timestamp.
        closed_at = receiver._closed_wall_at
        receiver.stop_reception()
        assert receiver._closed_wall_at == closed_at
        assert state["disconnected_wall"] == expected
        assert not state["connected"]
    finally:
        source.close()
        receiver.stop()
