"""Continuity of the simulated reference on the live surveillance map."""

import pytest

from tests.paths import PROJECT_ROOT
from coastal_fusion.live_reference_verification import verify_cartagena_reference, verify_live_reference
from coastal_fusion.product_window import ProductWindow


def test_live_reference_stays_visible_between_tcp_clock_commits(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    try:
        window.show()
        evidence = verify_live_reference(window)
        assert evidence["clock"] == "simulated"
        assert evidence["hide_and_restore"]
        assert evidence["cleared_at_finish"]
    finally:
        window.close()


@pytest.mark.parametrize("test_mode", [False, True])
def test_cartagena_reference_uses_the_console_map_frame(qtbot, tmp_path, test_mode):
    window = ProductWindow(recording_directory=tmp_path, reception_port=0, causal_input=True)
    qtbot.addWidget(window)
    try:
        window.show()
        scenario = PROJECT_ROOT / "tests/fixtures/scientific/cartagena_console_origin.json"
        evidence = verify_cartagena_reference(window, scenario, test_mode=test_mode)
        assert evidence['clock'] == ('simulated' if test_mode else 'realtime')
        assert evidence['hide_and_restore']
        assert evidence['cleared_at_finish']
    finally:
        window.close()
