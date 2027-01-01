"""Read-only AoI reconstruction from recorded availability events.

Publication markers retain the ages actually stored by the scientific engine.
The separate evolution uses each attribute's observation origin: age = t-origin.
An origin becomes available at its recorded incorporation, never at its earlier
observation or reception. Sources without an incorporation ledger use
publication-only reconstruction. No filter, association or prediction is rerun.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable


AOI_ORIGINS = {
    "position_aoi": "last_kinematic_at",
    "identity_aoi": "identity_at",
    "classification_aoi": "classification_at",
}

# These are display reconstructions from actual incorporated reports, not new
# tracking estimates.
SOURCE_AOI_ORIGINS = {
    "radar_position_aoi": "last_radar_position_at",
    "ais_position_aoi": "last_ais_position_at",
}


@dataclass
class AoIHistory:
    publication: dict[str, tuple[list[float], list[float]]]
    evolution: dict[str, tuple[list[float], list[float]]]
    track_numbers: tuple[str, ...]
    availability: dict[str, tuple[float, ...]] | None = None


@dataclass(frozen=True)
class AoIIncorporation:
    """Compact public ledger entry, not a new scientific result or filter state."""

    time: float
    number: str
    origins: tuple[tuple[str, float], ...]
    confirmed: bool = False


def _number(value, label):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    return number


def _get(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _participants(tracks, selected):
    return [track for number, track in tracks.items()
            if number == selected or selected is None and _get(track, "confirmed", False)]


def _mean(tracks, field):
    values = [_get(track, field) for track in tracks if _get(track, field) is not None]
    return sum(_number(value, field) for value in values)/len(values) if values else None


def _append_evolution_point(curve, time, age):
    xs, ys = curve
    value = float("nan") if age is None else age
    if xs and xs[-1] == time and (ys[-1] == value or math.isnan(ys[-1]) and math.isnan(value)):
        return
    xs.append(time)
    ys.append(value)


def reconstruct_aoi(publications: Iterable, selected=None, boundaries=(), end_time=None,
                    position_updates=None, incorporated_updates=None, cancelled=None):
    """Return original publication markers and exact piecewise-linear age curves.

    Each publication is a Snapshot or dictionary with ``time`` and ``tracks``.
    Tracks retain their recorded origins and ``*_aoi`` fields. Individual traces
    include their candidate period; the global mean includes only confirmed
    published tracks with the attribute, including predictions/LOST until removal.

    ``boundaries`` are (time, track number) for actual deletion, or (time, None)
    for an execution boundary that resets all tracking context. An execution end
    alone is NOT a deletion. Events sharing a publication time are applied as one
    state change, so no intermediate zero-duration update is fabricated.

    ``end_time``, if supplied, must be a known recording/cursor boundary. It may
    extend the last available origin through that known interval, but never past
    a recorded deletion. The caller must not substitute Windows wall time.
    Missing attributes and removed tracks yield NaN gaps, never zero.

    Optional ``position_updates`` are ordered tuples of (incorporation time,
    track number, radar/ais kind, observation origin). They must describe real
    kinematic incorporations, not mere arrivals or duplicate associations. When
    supplied, two source-position curves are added without modifying the stored
    combined position curve.

    ``incorporated_updates`` supplies actual accepted origin/attribute changes
    and confirmation availability. Its event clock controls the continuous
    curves between publications. Stored combined/attribute markers remain exact;
    source markers are reconstructed from the ledger at each publication.
    """
    if incorporated_updates is not None:
        return _incorporated_history(publications, incorporated_updates, selected,
                                     boundaries, end_time, cancelled)
    origins = dict(AOI_ORIGINS)
    if position_updates is not None:
        origins.update(SOURCE_AOI_ORIGINS)
    publication = {field: ([], []) for field in origins}
    evolution = {field: ([], []) for field in origins}
    last_origins = {field: None for field in origins}
    updates = iter(()) if position_updates is None else iter(position_updates)
    pending_update = next(updates, None)
    source_origins = {}
    previous_update_time = None
    active, numbers = {}, set()
    # Different trace IDs and a global reset may share a time; sort by time only.
    events = sorted(((_number(time, "Lifecycle time"), number) for time, number in boundaries),
                    key=lambda event: event[0])
    event_index, previous_time = 0, None
    stop = None if end_time is None else _number(end_time, "History end time")

    def change(time):
        participants = _participants(active, selected)
        for field, origin_field in origins.items():
            if any(_get(track, origin_field) is not None
                   and _number(_get(track, origin_field), origin_field) > time+1e-9
                   for track in participants):
                raise ValueError("AoI origin is later than its recorded availability.")
            origin = _mean(participants, origin_field)
            if origin is not None and origin > time+1e-9:
                raise ValueError("AoI origin is later than its recorded availability.")
            old = last_origins[field]
            if evolution[field][0] and old is not None:
                _append_evolution_point(evolution[field], time, time-old)
            if old != origin or not evolution[field][0]:
                _append_evolution_point(evolution[field], time, None if origin is None else max(0.0, time-origin))
            last_origins[field] = origin

    def advance_updates(time, *, inclusive=True):
        nonlocal pending_update, previous_update_time
        while pending_update is not None:
            available, number, kind, origin = pending_update
            available = _number(available, "Position incorporation time")
            origin = _number(origin, "Position observation origin")
            if previous_update_time is not None and available < previous_update_time:
                raise ValueError("Position updates must be ordered by incorporation time.")
            if available > time or not inclusive and available == time:
                break
            if not number or kind not in ("radar", "ais"):
                raise ValueError("Position evidence needs a track and radar/AIS source kind.")
            if origin > available + 1e-9:
                raise ValueError("Position origin is later than its recorded incorporation.")
            by_kind = source_origins.setdefault(number, {})
            # An older observation can never rejuvenate a source contribution.
            by_kind[kind] = max(origin, by_kind.get(kind, origin))
            previous_update_time = available
            pending_update = next(updates, None)

    def apply_events(time):
        nonlocal event_index
        advance_updates(time, inclusive=False)
        removed = []
        while event_index < len(events) and events[event_index][0] == time:
            _, number = events[event_index]
            if number is None:
                active.clear()
                source_origins.clear()
            else:
                active.pop(number, None)
                removed.append(number)
            event_index += 1
        # A reset precedes a new execution's reports at the same instant;
        # expiry follows the receiving cycle's incorporations.
        advance_updates(time)
        for number in removed:
            source_origins.pop(number, None)

    for frame in publications:
        time = _number(_get(frame, "time"), "Publication time")
        if previous_time is not None and time <= previous_time:
            raise ValueError("AoI publications must have strictly increasing times.")
        if stop is not None and time > stop:
            break
        while event_index < len(events) and events[event_index][0] < time:
            event_time = events[event_index][0]
            apply_events(event_time)
            if previous_time is not None:
                change(event_time)
        if event_index < len(events) and events[event_index][0] == time:
            apply_events(time)
        advance_updates(time)
        active = {}
        for track in _get(frame, "tracks", ()):
            number = _get(track, "number")
            if position_updates is None:
                active[number] = track
                continue
            # Only the small AoI view is copied. Scientific snapshots, origins,
            # filter states and persisted JSON remain untouched.
            view = {field: _get(track, field) for field in AOI_ORIGINS}
            view.update({field: _get(track, field) for field in AOI_ORIGINS.values()})
            view.update(number=number, confirmed=_get(track, "confirmed", False))
            for kind in ("radar", "ais"):
                origin = source_origins.get(number, {}).get(kind)
                view[f"last_{kind}_position_at"] = origin
                view[f"{kind}_position_aoi"] = None if origin is None else max(0.0, time-origin)
            active[number] = view
        numbers.update(active)
        participants = _participants(active, selected)
        for field in origins:
            age = _mean(participants, field)
            publication[field][0].append(time)
            publication[field][1].append(float("nan") if age is None else age)
        change(time)
        previous_time = time

    if stop is not None and previous_time is not None:
        while event_index < len(events) and events[event_index][0] <= stop:
            event_time = events[event_index][0]
            apply_events(event_time)
            change(event_time)
        change(stop)
    return AoIHistory(publication, evolution, tuple(sorted(numbers)))


def _incorporated_history(publications, incorporations, selected, boundaries, end_time,
                          cancelled=None):
    """Merge three ordered event streams without loading scientific snapshots.

    At an equal instant: execution reset, incorporations, actual removals, then
    publication. Publication membership/markers remain authoritative. Origin
    changes between publications use only already incorporated ledger entries.
    """
    origins = {**AOI_ORIGINS, **SOURCE_AOI_ORIGINS}
    publication = {field: ([], []) for field in origins}
    evolution = {field: ([], []) for field in origins}
    availability = {field: [] for field in origins}
    last_origins = {field: None for field in origins}
    active, source_origins, numbers, retired = {}, {}, set(), set()
    events = sorted(((_number(time, "Lifecycle time"), number) for time, number in boundaries),
                    key=lambda event: event[0])
    event_index, previous_frame, previous_update, last_time = 0, None, None, None
    stop = None if end_time is None else _number(end_time, "History end time")
    frames, updates = iter(publications), iter(incorporations)
    frame, update = next(frames, None), next(updates, None)

    def change(time, touched=()):
        participants = _participants(active, selected)
        for field, origin_field in origins.items():
            origin = _mean(participants, origin_field)
            if origin is not None and origin > time+1e-9:
                raise ValueError("AoI origin is later than its recorded availability.")
            old = last_origins[field]
            # Collinear unit-slope pieces need no extra knot for unrelated
            # reports. This bounds plotting work by actual visible changes.
            if old != origin or not evolution[field][0]:
                if evolution[field][0] and old is not None:
                    _append_evolution_point(evolution[field], time, time-old)
                _append_evolution_point(evolution[field], time, None if origin is None else max(0., time-origin))
            if origin is not None and (field in touched or old != origin and touched):
                if not availability[field] or availability[field][-1] != time:
                    availability[field].append(time)
            last_origins[field] = origin

    while frame is not None or update is not None or event_index < len(events):
        if cancelled is not None and cancelled():
            return AoIHistory(publication, evolution, tuple(sorted(numbers)),
                              {field: tuple(times) for field, times in availability.items()})
        frame_time = None if frame is None else _number(_get(frame, "time"), "Publication time")
        update_time = None if update is None else _number(_get(update, "time"), "Incorporation time")
        times = [value for value in (frame_time, update_time,
                 events[event_index][0] if event_index < len(events) else None) if value is not None]
        time = min(times)
        if stop is not None and time > stop:
            break
        last_time = time
        removals = []
        while event_index < len(events) and events[event_index][0] == time:
            number = events[event_index][1]
            if number is None:
                active.clear(); source_origins.clear(); retired.clear()
            else:
                removals.append(number)
            event_index += 1
        touched = set()
        while update is not None and _number(_get(update, "time"), "Incorporation time") == time:
            if previous_update is not None and time < previous_update:
                raise ValueError("AoI incorporations must be ordered by availability time.")
            number = _get(update, "number")
            if not number:
                raise ValueError("An AoI incorporation needs a track number.")
            numbers.add(number)
            if number not in retired and (selected is None or number == selected):
                view = active.setdefault(number, dict(number=number, confirmed=False))
                was_confirmed = view.get("confirmed", False)
                view["confirmed"] = bool(view.get("confirmed") or _get(update, "confirmed", False))
                for origin_field, origin in _get(update, "origins", ()):
                    if origin_field not in origins.values():
                        raise ValueError("Unknown AoI incorporation attribute.")
                    origin = _number(origin, "Incorporated observation origin")
                    if origin > time+1e-9:
                        raise ValueError("AoI origin is later than its recorded incorporation.")
                    previous = view.get(origin_field)
                    view[origin_field] = origin if previous is None else max(origin, previous)
                    if origin_field in SOURCE_AOI_ORIGINS.values():
                        source_origins.setdefault(number, {})[origin_field] = view[origin_field]
                    if selected is not None or view["confirmed"]:
                        touched.add(next(field for field, name in origins.items() if name == origin_field))
                if selected is None and view["confirmed"] and not was_confirmed:
                    touched.update(field for field, name in origins.items() if view.get(name) is not None)
            previous_update = time
            update = next(updates, None)
            if update is not None and _number(_get(update, "time"), "Incorporation time") < time:
                raise ValueError("AoI incorporations must be ordered by availability time.")
        for number in removals:
            active.pop(number, None); source_origins.pop(number, None); retired.add(number)
        if frame is not None and frame_time == time:
            if previous_frame is not None and time <= previous_frame:
                raise ValueError("AoI publications must have strictly increasing times.")
            active = {}
            for track in _get(frame, "tracks", ()):
                number = _get(track, "number")
                numbers.add(number)
                if selected is not None and number != selected:
                    continue
                view = {name: _get(track, name) for name in AOI_ORIGINS.values()}
                if any(value is not None and _number(value, "Published origin") > time+1e-9
                       for value in view.values()):
                    raise ValueError("AoI origin is later than its recorded availability.")
                view.update({name: _get(track, name) for name in AOI_ORIGINS})
                view.update(number=number, confirmed=_get(track, "confirmed", False))
                for field, origin_field in SOURCE_AOI_ORIGINS.items():
                    origin = source_origins.get(number, {}).get(origin_field)
                    view[origin_field] = origin
                    view[field] = None if origin is None else max(0., time-origin)
                active[number] = view
            participants = _participants(active, selected)
            for field in origins:
                age = _mean(participants, field)
                publication[field][0].append(time)
                publication[field][1].append(float("nan") if age is None else age)
            previous_frame = time
            frame = next(frames, None)
        change(time, touched)
    extent = stop if stop is not None else last_time
    if extent is not None and any(series[0] for series in evolution.values()):
        change(extent)
        for field, origin in last_origins.items():
            _append_evolution_point(evolution[field], extent, None if origin is None else max(0., extent-origin))
    return AoIHistory(publication, evolution, tuple(sorted(numbers)),
                      {field: tuple(times) for field, times in availability.items()})
