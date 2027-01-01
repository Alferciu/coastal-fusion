"""One shared causal fusion cycle for recorded simulation and independent reception."""
from collections import defaultdict
from .domain import MetricPoint, Snapshot

SOURCE_ORDER = {"radar": 0, "ais": 1, "eoir": 2}

def process_pending_groups(coordinator, current):
    """Incorporate already closed public input groups without publishing."""
    self = coordinator
    groups = defaultdict(list)
    for observation, record in self.pending:
        key = (observation.observed_at, SOURCE_ORDER[observation.kind], observation.source_id)
        groups[key].append((observation, record))
    self.pending.clear()
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda pair: pair[0].processing_order)
        origin = key[0]
        if self.last_processed_at is not None and origin < self.last_processed_at - 1e-9:
            for _, record in group:
                self._touch(record)
                record.status = "rejected_out_of_sequence"
                record.decision_at = current
                record.reason = f"Observation origin {origin:g} precedes processed origin {self.last_processed_at:g}."
                self._counts["rejected"] += 1
            continue
        admitted = []
        for observation, record in group:
            if observation.kind == "ais":
                # Only identical received content at the same origin is
                # suppressed. MMSI alone never associates or deduplicates.
                transmission = (origin, observation.identity, observation.values)
                if transmission in self.seen_ais:
                    previous = self.seen_ais[transmission]
                    record.status = "duplicate"
                    record.decision_at = current
                    record.association = "duplicate"
                    record.track_number = previous.track_number
                    record.reason = f"Identical AIS broadcast already incorporated as {previous.report_id}."
                    self._touch(record)
                    continue
                self.seen_ais[transmission] = record
            admitted.append((observation, record))
        if admitted:
            outcomes = self.tracker.process_group([observation for observation, _ in admitted], current)
            for observation, record in admitted:
                self._touch(record)
                action, number, reason = outcomes[observation.report_id]
                record.status = "rejected_capacity" if action == "initiation_exhausted" else "incorporated"
                record.decision_at = current
                record.incorporated_at = None if action == "initiation_exhausted" else current
                record.association = action
                record.track_number = number
                record.reason = reason
                self._counts["rejected" if action == "initiation_exhausted" else "admitted"] += 1
                if action == "initiation_exhausted":
                    self.result.control_messages.append(dict(time=current, kind="track_number_exhausted", report_id=record.report_id, reason=reason))
        self.last_processed_at = origin if self.last_processed_at is None else max(origin, self.last_processed_at)
    # Older origins are rejected before deduplication; only the current
    # processed origin can still receive an equal-time duplicate.
    if self.last_processed_at is not None:
        self.seen_ais = {key: record for key, record in self.seen_ais.items()
                         if key[0] >= self.last_processed_at}
    gate = getattr(self, "group_gate", None)
    if gate is not None:
        gate.retire_frontier(self.last_processed_at)


def expire_tracks(coordinator, current, *, pending=()):
    """Apply the lifetime rule after ready inputs; waiting inputs protect only compatible tracks."""
    gate = getattr(coordinator, "group_gate", None)
    waiting = (gate.pending_kinematic_observations if gate is not None
               else (observation for observation, _ in pending))
    oldest = coordinator.last_processed_at
    pending_positions = (observation for observation in waiting
                         if (oldest is None or observation.observed_at >= oldest-1e-9)
                         and (observation.kind != "ais" or (
                             observation.observed_at, observation.identity,
                             observation.values) not in coordinator.seen_ais))
    protected = coordinator.tracker.compatible_pending_tracks(pending_positions)
    expired = coordinator.tracker.expire_with_timing(current, protected_numbers=protected)
    for number, support in expired.items():
        event = dict(time=current, kind="track_expired", track_number=number,
                     visual_lifetime_s=support.visual_lifetime_s)
        if support.visual_period_s is not None:
            event["visual_period_s"] = support.visual_period_s
        coordinator.result.control_messages.append(event)


def publish_fusion_snapshot(coordinator, current, reference_provider=None, evaluator=None):
    """Project and evaluate only; reference never reaches association."""
    self = coordinator
    tracks = self.tracker.snapshot(current)
    truth = () if reference_provider is None else reference_provider(current)
    if reference_provider is None:
        distance, localisation, missed, false = None, None, None, None
    else:
        distance, localisation, missed, false = evaluator.compute(tracks, truth, current)
    metric = MetricPoint(current, distance, localisation, missed, false, None if reference_provider is None else len(truth),
                         sum(track.confirmed for track in tracks), sum(not track.confirmed for track in tracks),
                         self._counts["received"], self._counts["admitted"], self._counts["rejected"], self._counts["dropped"])
    self.result.snapshots.append(Snapshot(current, tracks, truth, metric, self.last_processed_at))
    if self.progress:
        self.progress(1.0 if self.end_time == 0 else min(1.0, current / self.end_time))


def apply_gate_update(coordinator, update):
    """Persist gate diagnostics through the same record-decision hooks."""
    for rejection in update.rejections:
        record = rejection.record
        coordinator._touch(record)
        record.status, record.reason, record.decision_at = (
            rejection.status, rejection.reason, rejection.decision_at)
        coordinator._counts["rejected"] += 1
    for event in update.events:
        coordinator.result.control_messages.append(event)
    return list(update.pairs)

