"""A virtual wall clock isolates pacing from TCP and processing variability."""

import heapq
from types import SimpleNamespace

import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion import simulator as module


def virtual_service(monkeypatch, *, processing=0.04, operation=None):
    clock = SimpleNamespace(value=0.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.value))
    service = module.SimulatorService(ScenarioConfig(), ("127.0.0.1", 50001),
                                      ("127.0.0.1", 50002), rate=10, evaluation_sink=False)
    processed, waits = [], []

    def initialize():
        service._events = [(float(index), 0, index, "tick", None) for index in range(1, 6)]
        heapq.heapify(service._events)

    def advance(target):
        heapq.heappop(service._events)
        clock.value += processing
        service._time = target
        processed.append(target)
        if target == 2 and operation == "pause":
            service.pause()
        elif target == 2 and operation == "rate":
            service.set_rate(5)
        if target == 5:
            service._state = "completed"

    def wait(timeout=None):
        if timeout is None:
            assert service.paused
            clock.value += 10
            service.resume()
        else:
            assert timeout >= 0
            waits.append(timeout)
            clock.value += timeout

    monkeypatch.setattr(service, "_initialize", initialize)
    monkeypatch.setattr(service, "_advance_to", advance)
    monkeypatch.setattr(service, "_close_session", lambda: None)
    monkeypatch.setattr(service._condition, "wait", wait)
    service._state = "running"
    return service, clock, processed, waits


def test_processing_cost_is_not_added_to_every_requested_period(monkeypatch):
    service, clock, processed, waits = virtual_service(monkeypatch)
    service._run()
    # Five logical seconds at 10x take 0.5 s to start the final computation,
    # plus its unavoidable 0.04 s processing cost; previous work overlaps waits.
    assert clock.value == pytest.approx(0.54)
    assert processed == [1, 2, 3, 4, 5]
    assert waits == pytest.approx([0.1, 0.06, 0.06, 0.06, 0.06])


def test_overdue_work_does_not_skip_logical_events_to_claim_requested_rate(monkeypatch):
    service, clock, processed, waits = virtual_service(monkeypatch, processing=0.2)
    service._run()
    assert clock.value == pytest.approx(1.1)
    assert processed == [1, 2, 3, 4, 5]
    assert waits == pytest.approx([0.1])


@pytest.mark.parametrize("operation,expected", [("pause", 10.58), ("rate", 0.88)])
def test_pause_resume_and_rate_change_reanchor_from_current_logical_time(monkeypatch, operation, expected):
    service, clock, processed, _ = virtual_service(monkeypatch, operation=operation)
    service._run()
    assert clock.value == pytest.approx(expected)
    assert processed == [1, 2, 3, 4, 5]
    assert service.state == "completed"


def test_reset_starts_a_fresh_wall_anchor_without_changing_events(monkeypatch):
    service, clock, processed, _ = virtual_service(monkeypatch)
    service._run()
    service.reset()
    clock.value += 50
    before = clock.value
    service._state = "running"
    service._run()
    assert clock.value-before == pytest.approx(0.54)
    assert processed == [1, 2, 3, 4, 5, 1, 2, 3, 4, 5]
