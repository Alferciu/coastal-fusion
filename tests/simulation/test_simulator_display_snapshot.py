"""The GUI reads a detached completed sample without the TCP/worker condition."""
from copy import deepcopy
import threading

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.simulator import SimulatorService


def simulator(*, duration=2, continuous=True):
    config = ScenarioConfig(duration=duration, truth_step=.1, fusion_period=.1, interactive=True)
    for source in config.sensors:
        source.period, source.offset = .1, 0
    return SimulatorService(config, ("127.0.0.1", 50000), None,
        continuous=continuous, rate=0, evaluation_sink=False)


def test_display_snapshot_does_not_wait_for_a_worker_holding_its_condition():
    service = simulator()
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    samples = []

    def hold_worker():
        with service._condition:
            entered.set()
            release.wait(3)

    def read_display():
        samples.append(service.display_snapshot())
        returned.set()

    holder = threading.Thread(target=hold_worker)
    reader = threading.Thread(target=read_display)
    holder.start()
    try:
        assert entered.wait(1)
        reader.start()
        completed_before_release = returned.wait(.5)
    finally:
        release.set()
        holder.join(2)
        if reader.ident is not None:
            reader.join(2)
        service.stop()
    assert completed_before_release
    assert samples[0]["state"] == "prepared" and samples[0]["time"] == 0


def test_mid_step_keeps_previous_complete_time_truth_even_with_transport_transition(monkeypatch):
    service = simulator()
    service.start(background=False)
    previous = service.display_snapshot()
    entered, release = threading.Event(), threading.Event()
    original_advance = service._advance_event_time
    errors = []

    def blocked_advance(target, **kwargs):
        result = original_advance(target, **kwargs)
        if not entered.is_set() and target > 0:
            # The world and raw clock have advanced internally. A connection
            # transition must still publish the previous complete GUI origin.
            service._disconnect_transport("in-flight diagnostic disconnect")
            entered.set()
            release.wait(3)
        return result

    def advance_worker():
        try:
            service.step_to(.5)
        except Exception as error:
            errors.append(error)

    monkeypatch.setattr(service, "_advance_event_time", blocked_advance)
    worker = threading.Thread(target=advance_worker)
    worker.start()
    try:
        assert entered.wait(2)
        assert service._time > previous["time"]
        during = service.display_snapshot()
        assert during["time"] == previous["time"] and during["truth"] == previous["truth"]
        assert during["connection_error"] == "in-flight diagnostic disconnect"
    finally:
        release.set()
        worker.join(3)
        service.stop()
    assert not errors and not worker.is_alive()
    completed = service.display_snapshot()
    assert completed["time"] == .5 and all(point.time == .5 for point in completed["truth"])
    assert completed["state"] == "stopped"


def test_display_configuration_is_cached_between_steps_and_every_result_is_detached(monkeypatch):
    import coastal_fusion.simulator as module
    service = simulator()
    service.start(background=False)
    original_copy = module.deepcopy
    live_config = service._config
    cached_config = service._display_configuration

    def reject_recopying_unchanged_configuration(value):
        if value is live_config:
            raise AssertionError("An unchanged configuration must not be copied per heartbeat.")
        return original_copy(value)

    try:
        monkeypatch.setattr(module, "deepcopy", reject_recopying_unchanged_configuration)
        service.step_to(.6)
        assert service._display_configuration is cached_config
        first, second = service.display_snapshot(), service.display_snapshot()
        expected = deepcopy(second["configuration"])
        first["configuration"].vessels[0].initial_state[0] = -9999
        first["configuration"].sensors[0].name = "local display edit"
        first["state"], first["time"] = "local", -1
        assert second["configuration"] == expected
        assert service.display_snapshot()["configuration"] == expected
        monkeypatch.setattr(module, "deepcopy", original_copy)
        assert service.configuration == expected
        service.pause()
        before = service.display_snapshot()
        service.command("vessel-1", "course", speed=12, heading_deg=90)
        changed = service.display_snapshot()
        assert service._display_configuration is not cached_config
        assert changed["configuration"].control_events[-1]["speed"] == 12
        assert (changed["time"], changed["truth"]) == (before["time"], before["truth"])
    finally:
        monkeypatch.setattr(module, "deepcopy", original_copy)
        service.stop()


def test_display_pause_completion_and_reset_have_fresh_lifecycle_and_epoch():
    service = simulator(duration=.3, continuous=False)
    initial = service.display_snapshot()
    assert initial["state"] == "prepared" and initial["session_id"] is None and initial["truth"] == ()
    try:
        service.start(background=False)
        identifier = service.display_snapshot()["execution_id"]
        service.pause()
        assert service.display_snapshot()["state"] == "paused"
        service.resume()
        assert service.display_snapshot()["state"] == "running"
        service.step_to(.3)
        completed = service.display_snapshot()
        assert completed["state"] == "completed" and completed["connection_state"] == "disconnected"
        assert completed["time"] == .3 and all(point.time == .3 for point in completed["truth"])
        synchronous = service.presentation_view()
        assert all(completed[key] == value for key,value in synchronous.items())
        service.reset()
        reset = service.display_snapshot()
        assert reset["state"] == "prepared" and reset["time"] == 0 and reset["truth"] == ()
        assert reset["session_id"] is None and reset["evaluation_count"] == 0 and not reset["error"]
        service.start(background=False)
        restarted = service.display_snapshot()
        assert restarted["execution_id"] != identifier and restarted["time"] == 0
        assert all(point.time == 0 for point in restarted["truth"])
    finally:
        service.stop()


def test_display_failure_is_published_even_when_initialization_raises(monkeypatch):
    service = simulator()

    def failed_initialize():
        raise RuntimeError("injected initialization failure")

    monkeypatch.setattr(service, "_initialize", failed_initialize)
    with pytest.raises(RuntimeError, match="injected initialization"):
        service.start(background=False)
    failure = service.display_snapshot()
    assert failure["state"] == "failed" and "injected initialization failure" in failure["error"]
    assert failure["time"] == 0 and failure["truth"] == ()
    assert failure["connection_state"] == "disconnected"
    service.stop()
