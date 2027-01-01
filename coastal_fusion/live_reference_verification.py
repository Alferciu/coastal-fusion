"""Verify the live Console's private reference between public clock commits."""

from .config import ScenarioConfig, SensorConfig
from .geometry import enu_to_wgs84, wgs84_to_enu
from .simulator import SimulatorService


def verify_live_reference(window) -> dict:
    """Exercise the real GUI with deterministic SAPIENT/TCP delivery times."""
    scenario = ScenarioConfig(
        name="Live reference verification",
        duration=4.0,
        fusion_period=1.0,
        sensors=[SensorConfig(kind="radar", name="Verification radar", period=2.0, offset=.3)],
    )
    window.editor.set_configuration(scenario)
    window.spaces.setCurrentIndex(0)
    window.console_test_mode.setChecked(True)
    window.activate_reception()
    receiver = window.receiver
    simulator = SimulatorService(scenario, receiver.endpoint, receiver.control_endpoint,
                                 causal_input=True)
    window.simulator = simulator
    try:
        simulator.start(background=False)
        simulator.step_to(0.0)
        window.truth_check.setChecked(True)
        samples = []
        for stamp in (0.0, .31, .48, .74, 1.0, 1.37):
            simulator.step_to(stamp)
            window.refresh()
            overlay = window.console_map
            if not overlay.live_truth or not overlay.items_by_layer.get("truth"):
                raise AssertionError(f"Live reference disappeared at simulated t={stamp:g} s.")
            if overlay.reference_presented_at != stamp or overlay.live_truth[0].time != stamp:
                raise AssertionError(f"The live reference did not advance to t={stamp:g} s.")
            samples.append({"reference_at": stamp, "receiver_at": receiver.current_time,
                            "east_m": overlay.live_truth[0].state[0]})
        if not any(row["reference_at"] > row["receiver_at"] for row in samples):
            raise AssertionError("This exercise did not observe a gap between TCP clock commits.")
        if any(later["east_m"] <= earlier["east_m"] for earlier, later in zip(samples, samples[1:])):
            raise AssertionError("The live reference stopped moving between TCP commits.")

        latest = receiver.latest_snapshot
        if latest is None or latest.truth:
            raise AssertionError("The private reference must stay out of public tracking snapshots.")
        window.truth_check.setChecked(False)
        window.refresh()
        if overlay.live_truth or overlay.items_by_layer.get("truth"):
            raise AssertionError("The Console drew the reference after switching it off.")
        window.truth_check.setChecked(True)
        window.refresh()
        if not overlay.items_by_layer.get("truth") or receiver.latest_snapshot != latest:
            raise AssertionError("Toggling the reference did not restore just the visual overlay.")
        simulator.stop()
        window.refresh()
        if overlay.live_truth or overlay.items_by_layer.get("truth"):
            raise AssertionError("The Console kept displaying the ended simulator's reference.")
        return {"clock": receiver.clock_mode, "samples": samples,
                "public_snapshot_contains_truth": False, "hide_and_restore": True,
                "cleared_at_finish": True}
    finally:
        simulator.stop()
        window.stop_reception()


def verify_cartagena_reference(window, scenario_path, *, test_mode) -> dict:
    """Render Cartagena in an already opened receiver's autonomous map frame."""
    scenario = ScenarioConfig.load_scenario(scenario_path)
    assert scenario.duration >= 10.1
    window.spaces.setCurrentIndex(0)
    window.console_test_mode.setChecked(test_mode)
    window.activate_reception()
    receiver = window.receiver
    window.editor.set_configuration(scenario)
    simulator = SimulatorService(scenario, receiver.endpoint, receiver.control_endpoint,
                                 rate=1.0, causal_input=True, simulated_clock=test_mode)
    window.simulator = simulator
    try:
        simulator.start(background=False)
        window.truth_check.setChecked(True)
        overlay = window.console_map
        samples = []
        positions = {}
        source_origin = scenario.origin_latitude, scenario.origin_longitude, scenario.origin_height
        for stamp in (0.0, 0.6, 1.4, 4.2, 10.1):
            simulator.step_to(stamp)
            window.refresh()
            presentation = simulator.display_snapshot()
            raw = {point.truth_id: point.state for point in presentation['truth']}
            map_origin = overlay._origin()
            assert source_origin != map_origin, 'This exercise requires a differing map origin.'
            assert raw and overlay.items_by_layer.get('truth'), f'No live reference drawn at {stamp:g} s.'
            assert {point.truth_id for point in overlay.live_truth} == raw.keys()
            assert overlay.reference_presented_at == stamp
            for point in overlay.live_truth:
                state = raw[point.truth_id]
                expected = wgs84_to_enu(*enu_to_wgs84(state[0], state[2], *source_origin), *map_origin)
                assert abs(point.state[0] - expected[0]) < .001
                assert abs(point.state[2] - expected[1]) < .001
                positions.setdefault(point.truth_id, set()).add((point.state[0], point.state[2]))
            samples.append({'simulator_at': stamp, 'receiver_at': receiver.current_time,
                            'generated_vessels': len(raw), 'displayed_vessels': len(overlay.live_truth)})
        assert any(len(states) > 1 for states in positions.values())
        assert all(not frame.truth for frame in receiver.view_result().snapshots)
        window.truth_check.setChecked(False)
        window.refresh()
        assert not overlay.live_truth and not overlay.items_by_layer.get('truth')
        window.truth_check.setChecked(True)
        window.refresh()
        assert overlay.items_by_layer.get('truth')
        simulator.stop()
        window.refresh()
        assert not overlay.live_truth and not overlay.items_by_layer.get('truth')
        return {'clock': receiver.clock_mode, 'samples': samples, 'scenario_origin': source_origin,
                'console_origin': map_origin, 'hide_and_restore': True, 'cleared_at_finish': True,
                'public_snapshot_contains_truth': False}
    finally:
        simulator.stop()
        window.stop_reception()
