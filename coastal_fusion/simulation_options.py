"""Execution-only simulator options; scenario physics stay in ScenarioConfig."""

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class SimulationOptions:
    continuous: bool = False
    rate: float = 1.0
    clock_step: float = 0.1
    history_limit: int = 2000
    max_pending_events: int = 100000
    max_vessels: int = 1000
    repeat: bool = False

    def validate(self):
        if not isinstance(self.continuous, bool):
            raise ValueError("Continuous simulation must be a boolean.")
        if not isinstance(self.repeat, bool) or self.repeat and self.continuous:
            raise ValueError("Choose continuous simulation or repeated finite executions.")
        if isinstance(self.rate, bool) or not isinstance(self.rate, (int, float)) or not math.isfinite(self.rate) or self.rate < 0:
            raise ValueError("Simulation rate must be finite and nonnegative.")
        if not isinstance(self.clock_step, (int, float)) or isinstance(self.clock_step, bool) or not math.isfinite(self.clock_step) or self.clock_step <= 0:
            raise ValueError("Simulation clock step must be positive and finite.")
        if not isinstance(self.history_limit, int) or isinstance(self.history_limit, bool) or self.history_limit < 2:
            raise ValueError("Simulation history limit must be at least two.")
        if not isinstance(self.max_pending_events, int) or self.max_pending_events < 10:
            raise ValueError("Simulation event limit must be at least ten.")
        if not isinstance(self.max_vessels, int) or isinstance(self.max_vessels, bool) or self.max_vessels < 1:
            raise ValueError("Simulation vessel capacity must be a positive integer.")
