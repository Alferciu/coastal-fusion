"""Periodic presentation must never wait on the simulator's engine getters."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from coastal_fusion import i18n
from coastal_fusion.product_window import ProductWindow


@pytest.mark.parametrize(("state", "connection"), [
    ("prepared", "disconnected"),
    ("running", "connected"),
    ("running", "waiting"),
    ("paused", "connected"),
    ("paused", "disconnected"),
    ("stopped", "disconnected"),
])
def test_refresh_uses_one_completed_sample_without_synchronized_getters(qtbot, tmp_path, state, connection):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    window.editor.confirm_origin(37.58, -.983)
    config = window.editor.get_configuration()
    truth = tuple(SimpleNamespace(truth_id=v.truth_id, state=tuple(v.initial_state),
                                  identity=v.identity, classification=v.classification)
                  for v in config.vessels)

    class DisplayOnlySimulator:
        reads = 0
        checking_refresh = False
        stopped = False

        @property
        def running(self):
            if self.checking_refresh:
                raise AssertionError("Periodic refresh called synchronized simulator getter: running")
            return not self.stopped and state in {"running", "paused"}

        def set_execution_mode(self, mode):
            assert mode in {"duration", "continuous", "repeat"}

        def set_rate(self, rate):
            assert rate in {1, 2, 5, 10}

        def display_snapshot(self):
            self.reads += 1
            return dict(time=0., state=state, configuration=deepcopy(config), truth=truth,
                        error="", connection_state=connection, connection_error="",
                        session_id="display-session", evaluation_count=0)

        def stop(self):
            self.stopped = True

        def __getattr__(self, name):
            raise AssertionError(f"Periodic refresh called synchronized simulator getter: {name}")

    simulator = DisplayOnlySimulator()
    window.simulator = simulator
    simulator.checking_refresh = True
    try:
        window.refresh()
    finally:
        simulator.checking_refresh = False
    assert simulator.reads == 1
    assert window.stop_sim_button.isEnabled() == (state in {"running", "paused"})
    assert window.editor._editing_enabled == (state not in {"running", "paused"})
    assert window.editor.tabs.isEnabled()
    if state in {"running", "paused"}:
        spanish = "Conectado" if connection == "connected" else "Esperando receptor"
        english = "connected" if connection == "connected" else "Waiting for receiver"
        assert spanish in window.sim_status.text().split(" · ")
        i18n.set_language("en_GB", persist=False)
        assert english in window.sim_status.text().split(" · ")
    window.close()
