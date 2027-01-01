"""Release received source/origin groups independently of publication."""
from __future__ import annotations

from dataclasses import dataclass, field
import math

from .domain import Observation, ReportRecord


EPSILON = 1e-9
SOURCE_ORDER = {"radar": 0, "ais": 1, "eoir": 2}
DEFAULT_DATA_GROUP_WAIT = .52


def _time(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    return float(value)


@dataclass(frozen=True)
class RejectedReport:
    observation: Observation
    record: ReportRecord
    status: str
    reason: str
    decision_at: float


@dataclass(frozen=True)
class GateUpdate:
    pairs: tuple[tuple[Observation, ReportRecord], ...] = ()
    rejections: tuple[RejectedReport, ...] = ()
    events: tuple[dict, ...] = ()


@dataclass
class _OpenGroup:
    source_id: str
    observed_at: float
    deadline: float
    kind: str
    pairs: dict[str, tuple[Observation, ReportRecord]] = field(default_factory=dict)


class PublicGroupGate:
    """Close each group after a wait from its first admissible complete frame.

    Deliver all frames at the same logical instant before calling advance.
    """

    def __init__(self, data_group_wait, *, max_groups=4096, max_reports=100000,
                 max_closed_groups=8192):
        data_group_wait = _time(data_group_wait, "Data group wait")
        if data_group_wait <= 0:
            raise ValueError("Data group wait must be positive.")
        for value in (max_groups, max_reports, max_closed_groups):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Group bookkeeping capacities must be positive integers.")
        self.data_group_wait = data_group_wait
        self.max_groups, self.max_reports = max_groups, max_reports
        self.max_closed_groups = max_closed_groups
        self._open = {}
        self._closed = set()
        self._frontier = None
        self._clock = None
        self._pending_count = 0

    @property
    def pending_report_count(self):
        return self._pending_count

    @property
    def pending_group_count(self):
        return len(self._open)

    @property
    def next_deadline(self):
        if not self._open:
            return None
        first = min(self._open.values(), key=lambda group: (
            group.observed_at, SOURCE_ORDER[group.kind], group.source_id))
        return first.deadline

    @property
    def latest_deadline(self):
        """Finite upper bound for resolving all open groups."""
        return max((group.deadline for group in self._open.values()), default=None)

    @property
    def pending_kinematic_observations(self):
        """Received positions for compatibility checks while a group waits."""
        return tuple(observation for key in sorted(self._open, key=lambda key: (key[1], key[0]))
                     for observation, _ in self._open[key].pairs.values()
                     if observation.kind in {"radar", "ais"}
                     and (self._frontier is None
                          or observation.observed_at >= self._frontier-EPSILON))

    def _check_clock(self, now):
        now = _time(now, "Group clock")
        if self._clock is not None and now < self._clock-EPSILON:
            raise ValueError("The group clock cannot move backwards.")
        return now

    def _accept_clock(self, now):
        # Validation failures must not leave the gate ahead of its coordinator.
        self._clock = now if self._clock is None else max(self._clock, now)

    def receive(self, observation, record, *, now):
        now = self._check_clock(now)
        if observation.received_at > now+EPSILON or observation.observed_at > observation.received_at+EPSILON:
            raise ValueError("A group report must already have been received after its observation.")
        self._accept_clock(now)
        key = (observation.source_id, observation.observed_at)

        def reject(status, reason):
            return GateUpdate(rejections=(RejectedReport(observation, record, status, reason, now),))

        if self._frontier is not None and observation.observed_at < self._frontier-EPSILON:
            return reject("rejected_out_of_sequence", "Observation origin precedes the processed temporal frontier.")
        if key in self._closed:
            return reject("rejected_group_closed", "The source/origin group has already closed; later members are not incorporated.")
        group = self._open.get(key)
        if group is not None:
            if group.kind != observation.kind:
                return reject("invalid", "One source/origin group cannot mix sensor kinds.")
            if observation.received_at > group.deadline+EPSILON:
                return reject("rejected_group_closed", "The report arrived after its public group completion deadline.")
            if observation.report_id in group.pairs:
                return reject("duplicate", "The same source/report identifier is already pending in this group.")
        if self.pending_report_count >= self.max_reports:
            return reject("rejected_capacity", "Pending group-report capacity reached.")
        if group is None:
            if len(self._open) >= self.max_groups:
                return reject("rejected_capacity", "Pending source-group capacity reached.")
            group = _OpenGroup(observation.source_id, observation.observed_at,
                               observation.received_at+self.data_group_wait, observation.kind)
            self._open[key] = group
        group.pairs[observation.report_id] = (observation, record)
        self._pending_count += 1
        return GateUpdate()

    def advance(self, now):
        now = self._check_clock(now)
        pairs, events = [], []
        ordered = sorted(self._open, key=lambda key: (
            key[1], SOURCE_ORDER[self._open[key].kind], key[0]))
        ready = []
        for key in ordered:
            group = self._open[key]
            if now < group.deadline-EPSILON:
                # The earlier origin can still receive members, even in silence.
                break
            ready.append(key)
        # Check the whole mutation budget before consuming any group.
        if len(self._closed)+len(ready) > self.max_closed_groups:
            raise ValueError("Closed source-group bookkeeping capacity reached.")
        self._accept_clock(now)
        for key in ready:
            group = self._open[key]
            pairs.extend(group.pairs[report] for report in sorted(group.pairs))
            # Keep the event shape of previous causal recordings for replay.
            events.append(dict(kind="source_group_closed", time=now, source_id=group.source_id,
                               observed_at=group.observed_at, closure="bounded_wait",
                               received_count=len(group.pairs), complete=False))
            del self._open[key]
            self._pending_count -= len(group.pairs)
            self._closed.add(key)
        return GateUpdate(pairs=tuple(pairs), events=tuple(events))

    def retire_frontier(self, last_processed):
        if last_processed is None:
            return
        frontier = _time(last_processed, "Processed temporal frontier")
        if self._frontier is not None and frontier < self._frontier-EPSILON:
            raise ValueError("The processed temporal frontier cannot move backwards.")
        self._frontier = frontier
        self._closed = {key for key in self._closed if key[1] >= frontier-EPSILON}


class ImmediateCohortGate:
    """Release only the complete frames of the current reception instant.

    The coordinator delivers a cohort before calling advance. The shared
    fusion cycle groups it by source and origin and enforces the processed
    frontier. There is no deadline or closed-group ledger.
    """

    next_deadline = latest_deadline = None
    pending_kinematic_observations = ()

    def __init__(self):
        self._cohort = []

    @property
    def pending_report_count(self):
        return len(self._cohort)

    def receive(self, observation, record, *, now):
        if observation.received_at != now:
            raise ValueError("An immediate report must belong to the current reception instant.")
        if observation.observed_at > observation.received_at:
            return GateUpdate(rejections=(RejectedReport(
                observation, record, "invalid", "Observation origin is later than complete reception.", now),))
        self._cohort.append((observation, record))
        return GateUpdate()

    def advance(self, now):
        if self._cohort and self._cohort[0][0].received_at != now:
            raise ValueError("An immediate cohort must be released at its reception instant.")
        update = GateUpdate(pairs=tuple(self._cohort))
        self._cohort.clear()
        return update

    def retire_frontier(self, last_processed):
        # There is no persistent group bookkeeping in this policy.
        pass


def input_gate(temporal_mode, data_group_wait, *, max_reports=100000):
    if temporal_mode == "available":
        return PublicGroupGate(data_group_wait, max_reports=max_reports)
    if temporal_mode == "immediate":
        return ImmediateCohortGate()
    return None
