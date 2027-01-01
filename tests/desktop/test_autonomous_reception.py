"""Enable the causal Console without creating a Simulator scenario."""

import pytest

from coastal_fusion.autonomous_reception_verification import verify_autonomous
from coastal_fusion.product_window import ProductWindow


@pytest.mark.parametrize("policy", ["available", "reference", "immediate"])
def test_fresh_console_accepts_external_sapient_without_scenario(qtbot, tmp_path, policy):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    window.show()
    window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
    window.console_cycle.setValue(0.5)
    result = verify_autonomous(window)
    assert result["registered"]
    assert result["recorded_status"] == "incorporated"


def test_fresh_console_in_test_mode_waits_for_simulation(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    window.console_test_mode.setChecked(True)
    window.receive_button.click()
    assert window.receiver.is_active
    assert window.receiver.control_endpoint is not None
    assert window.receiver.statistics()["effective_clock_mode"] == "waiting"
    assert window.receiver.recording_path is None
    assert not window.editor.origin_confirmed and window.simulator is None
