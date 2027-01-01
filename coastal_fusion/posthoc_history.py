"""Event-aware views. Never interpolate an object's identity between publications."""

from dataclasses import dataclass, replace
from itertools import chain
import json
import math

from .analysis_contracts import Entity, Method, Scope, WorkControl
from .aoi_history import reconstruct_aoi
from .batch_export import AOI_COLUMNS
from .posthoc import attribute


@dataclass(frozen=True, slots=True)
class Transition:
    entity: Entity
    time: float
    previous_track: str | None
    track: str | None
    event: str
    method: Method


def correspondence_events(items, *, period, selection=None, control=None):
    """Emit transitions for present references, with one active dictionary per scope.

    Like the original continuity counters, remember the previous ID through
    evaluated omissions only. A missing row or absent object ends that history.
    """
    if not math.isfinite(period) or period <= 0:
        raise ValueError("A positive publication period is required.")
    control = control or WorkControl()
    contexts = {}
    for index, item in enumerate(items):
        if index % 256 == 0:
            control.checkpoint(index, None, "correspondence")
        costs = attribute(item, selection)
        scope, stamp = costs.scope, costs.time
        if scope in contexts and stamp <= contexts[scope][0]:
            raise ValueError("Expected increasing time per scope.")
        if costs.reason:
            contexts[scope] = stamp, set(), {}, None, None
            continue
        if scope in contexts and contexts[scope][-1] is not None:
            last, active, latest, method, original = contexts[scope]
            if original != costs.method:
                raise ValueError("Expected one fixed method per scope.")
            if not math.isclose(stamp - last, period, abs_tol=1e-8, rel_tol=0):
                active, latest = set(), {}
        else:
            active, latest = set(), {}
            method = replace(costs.method, name="object_correspondence",
                             aggregation="fixed spatial matches, reset at absence or clock gap",
                             weighting="one event per change of correspondence for a present object",
                             parameters=(*costs.method.parameters, ("period_s", str(period))))
        now = set()
        retained = {}
        for obj in costs.objects:
            key = obj.truth_id
            previous = latest.get(key)
            if obj.track_id is None:
                retained[key] = previous
                if key not in active and key in latest:
                    continue  # Still omitted. The cost series retains the full support.
                event = "omitted"
            else:
                now.add(key)
                retained[key] = obj.track_id
                if previous is None:
                    event = "start"
                elif previous != obj.track_id:
                    event = "change" if key in active else "return_changed"
                elif key not in active:
                    event = "return"
                else:
                    continue
            yield Transition(Entity(scope, "object", key), stamp, previous, obj.track_id, event, method)
        contexts[scope] = stamp, now, retained, method, costs.method
    control.checkpoint(stage="correspondence_complete")


@dataclass(frozen=True, slots=True)
class AgeCurve:
    attribute: str
    # Repeated times encode actual discontinuities. None represents a gap.
    knots: tuple[tuple[float, float | None], ...]
    incorporations: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class Evolution:
    scope: Scope
    method: Method
    curves: tuple[AgeCurve, ...]


def track_evolution(scope, publications, *, incorporations, boundaries, end_time,
                    entities=None, include_candidate=False, control=None):
    """Use a complete, single-execution, ordered incorporation ledger from its start.

    For a selected set, only confirmed members contribute. For an individual
    include_candidate also allows its pre-confirmation history. The caller
    supplies actual removals and a known end time, not an extrapolation.
    Use age_at for publication markers, all object queries and sparse archives.
    """
    control = control or WorkControl()
    control.checkpoint(stage="evolution")
    keys = None
    if entities is not None:
        chosen = frozenset(entities)
        if not chosen or any(e.kind != "track" or e.scope != scope for e in chosen):
            raise ValueError("Only tracks of the ledger execution can be selected.")
        keys = frozenset(e.identifier for e in chosen)
    if include_candidate and (keys is None or len(keys) != 1):
        raise ValueError("Candidate history requires one individual track.")
    if incorporations is None or boundaries is None or not math.isfinite(end_time):
        raise ValueError("Need the recorded incorporation ledger, boundaries and end time.")

    def frames():
        for row in publications:
            if row.scope != scope or row.snapshot is None:
                raise ValueError("Temporal reconstruction requires one execution and complete snapshots.")
            if keys is None:
                yield row.snapshot
            else:
                yield replace(row.snapshot, tracks=tuple(t for t in row.snapshot.tracks if t.number in keys))

    def filtered(entries):
        for index, entry in enumerate(entries):
            if index % 256 == 0:
                control.checkpoint(index, None, "evolution")
            if keys is None or entry.number in keys:
                yield entry

    iterator = iter(incorporations)
    first = next(iterator, None)
    if first is None:
        raise ValueError("Without incorporations use only discrete publication ages.")
    history = reconstruct_aoi(frames(), selected=next(iter(keys)) if include_candidate else None,
                              boundaries=boundaries, end_time=end_time,
                              incorporated_updates=filtered(chain((first,), iterator)),
                              cancelled=lambda: control.cancelled)
    control.checkpoint(stage="evolution_complete")
    curves = []
    for key, field in AOI_COLUMNS.items():
        knots = tuple((time, None if math.isnan(age) else age)
                      for time, age in zip(*history.evolution[field], strict=True))
        curves.append(AgeCurve(key, knots, history.availability[field]))
    method = Method("track_evolution", "1", "individual including candidate" if include_candidate
                    else "confirmed tracks in selection", "recorded incorporation or publication",
                    "stop at removal, gaps without origin", "reconstruct_aoi with accepted incorporations",
                    "equal weight per contributing track at each change",
                    parameters=(("selection", json.dumps(sorted(keys) if keys else None)),
                                ("unit", "s"), ("end_time", str(end_time))))
    return Evolution(scope, method, tuple(curves))
