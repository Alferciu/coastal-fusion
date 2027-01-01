"""Discrete age of information on the recorded publication grid.

Objects use the supplied full assignment at this instant only. Continuous track
histories, including asynchronous incorporation and removal, live in aoi_history.
"""

from array import array
from dataclasses import dataclass, replace
from functools import lru_cache
import json
import math

from .analysis_contracts import Entity, Method, Publication, Scope
from .batch_export import AOI_COLUMNS


TRACK_STATES = frozenset({"confirmed", "coasting", "lost", "candidate"})


@dataclass(frozen=True, slots=True)
class AoIMember:
    """A selected entity, including gaps. A change of track breaks an object segment."""

    entity: Entity
    track: Entity | None
    state: str | None
    predicted: bool | None
    eligible: bool | None
    age: float | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class AoIPoint:
    """All ages in seconds. None counts indicate unavailable or inapplicable evidence."""

    scope: Scope
    time: float
    published: bool
    reference_present: bool
    kind: str
    attribute: str
    method: Method
    members: tuple[AoIMember, ...] = ()
    eligible: int | None = None
    matched: int | None = None
    available: int | None = None
    mean: float | None = None
    original_available: bool | None = None
    reason: str | None = None

    @property
    def unmatched(self):
        return self.eligible - self.matched if self.matched is not None else None

    @property
    def missing_attribute(self):
        support = self.matched if self.kind == "object" else self.eligible
        return support - self.available if self.available is not None else None

    @property
    def availability(self):
        return self.available / self.eligible if self.eligible and self.available is not None else None

    @property
    def coverage(self):
        return self.matched / self.eligible if self.eligible and self.matched is not None else None

    @property
    def contributors(self):
        if self.kind == "original" or self.available is None:
            return None
        return tuple(member.entity for member in self.members if member.age is not None)


@lru_cache
def _method(kind, attribute, selection, states, sensor_kinds):
    parameters = [("attribute", attribute), ("unit", "s")]
    if kind == "original":
        population = "all published confirmed tracks"
        aggregation = "stored conditional mean and binary publication flag"
        weighting = "original publication"
    else:
        parameters.append(("selection", json.dumps(selection)))
        if kind == "track":
            population = "present selected tracks in the requested states"
            parameters.append(("states", json.dumps(sorted(states)) if states else "all confirmed"))
        else:
            population = "present selected objects including unmatched objects"
            parameters.append(("assignment", "fixed full-population pairs in Publication.matches"))
        if attribute in ("radar_position", "ais_position"):
            parameters.append(("age", "publication minus latest incorporated source origin"))
            if sensor_kinds is not None:
                parameters.append(("sensor_kinds", json.dumps(dict(sensor_kinds), sort_keys=True)))
        aggregation = "conditional mean over available ages, availability over eligible members"
        weighting = "one per eligible member, one age at most"
    return Method(f"aoi_{kind}", "1", population, "recorded publication",
                  "exclude missing ages, retain gaps and unknown counts", aggregation, weighting,
                  ("scope", "attribute", "time"), tuple(parameters))


def _check_age(age):
    if age is not None and (isinstance(age, bool) or not math.isfinite(age) or age < 0):
        raise ValueError("Invalid recorded age.")
    return age


def _original(point, row):
    values = dict(row.values)
    key = f"aoi_{point.attribute}_s"
    age = _check_age(values.get(key))
    flag = values.get(f"availability_{point.attribute}")
    if flag is not None and flag != (age is not None):
        raise ValueError("Stored age and availability disagree.")
    # Combined position is mandatory on every confirmed track. Require
    # corroborating publication evidence before using that count on a batch.
    count = None
    if (point.attribute == "position" and row.confirmed is not None and key in values
            and flag == (row.confirmed > 0)):
        count = row.confirmed
    reason = None
    if key not in values or age is None and flag is None:
        reason = "missing_original"
    elif age is None:
        reason = "no_eligible" if row.confirmed == 0 else "missing_attribute"
    return replace(point, eligible=row.confirmed, available=count, mean=age,
                   original_available=None if flag is None else bool(flag), reason=reason)


def _track_age(track, attribute, sensor_kinds):
    if attribute not in ("radar_position", "ais_position"):
        age = _check_age(getattr(track, AOI_COLUMNS[attribute]))
        return age, "missing_attribute" if age is None else None

    # A snapshot may lack source metadata entirely. Unknown origins
    # cannot prove the absence of an attribute or support a partial mean.
    if not track.kinematic_source_origins:
        return None, "missing_origins"
    latest = None
    for source, origin in track.kinematic_source_origins:
        recorded = track.kinematic_supports.get(source, {}).get("kind")
        kind = sensor_kinds.get(source, recorded) if sensor_kinds is not None else recorded
        if kind is None:
            return None, "missing_sensor_kind"
        if kind not in ("radar", "ais") or recorded is not None and recorded != kind:
            raise ValueError("Invalid or conflicting kinematic sensor kind.")
        if not math.isfinite(origin) or origin > track.time + 1e-9:
            raise ValueError("Invalid incorporated position origin.")
        if attribute == f"{kind}_position" and (latest is None or latest < origin):
            latest = origin
    if latest is None:
        return None, "missing_attribute"
    return max(0., track.time - latest), None


def _assignments(row, tracks):
    if row.matches is None:
        return None
    pairs = dict(row.matches)
    numbers = set(pairs.values())
    if (len(pairs) != len(row.matches) or len(numbers) != len(pairs)
            or pairs.keys() - set(row.truth_ids) or any(not isinstance(n, str) or not n for n in numbers)
            or row.confirmed is not None and len(pairs) > row.confirmed
            or tracks is not None and any(n not in tracks or not tracks[n].confirmed for n in numbers)):
        raise ValueError("Expected one-to-one recorded assignments to confirmed tracks.")
    return pairs


def aoi_at(row: Publication, attribute="position", *, kind="track", entities=None,
           states=None, sensor_kinds=None) -> AoIPoint:
    """Read one instant, preserving explicit selections even when absent.

    Attribute names follow batch_export.AOI_COLUMNS. Track selection defaults
    to all confirmed tracks (including predictions and LOST). Pass TRACK_STATES
    to include candidates. Object mode requires fixed full-set pairs. Without
    snapshots it reports coverage only. Original mode reads the saved ensemble
    values and never projects a mean back onto an individual.
    """
    if attribute not in AOI_COLUMNS or kind not in ("track", "object", "original"):
        raise ValueError("Unknown AoI attribute or population.")
    if states is not None:
        states = frozenset(states)
        if kind != "track" or not states or not states <= TRACK_STATES:
            raise ValueError("Invalid track state selection.")
    selection = None
    if entities is not None:
        entities = frozenset(entities)
        if not entities or any(not isinstance(e, Entity) or e.kind != kind or e.scope != row.scope
                               for e in entities):
            raise ValueError("Select entities in the same scope and population.")
        selection = tuple(sorted(e.identifier for e in entities))
    kinds = tuple(sorted(sensor_kinds.items())) if sensor_kinds and attribute in (
        "radar_position", "ais_position") else None
    method = _method(kind, attribute, selection, states, kinds)
    point = AoIPoint(row.scope, row.time, row.published, row.truth_ids is not None,
                     kind, attribute, method)
    if kind == "original":
        return _original(point, row) if row.published else replace(point, reason="missing_publication")

    tracks = None
    if row.snapshot is not None:
        tracks = {track.number: track for track in row.snapshot.tracks}
        if (len(tracks) != len(row.snapshot.tracks) or any(t.time != row.time for t in tracks.values())
                or row.confirmed is not None and sum(t.confirmed for t in tracks.values()) != row.confirmed):
            raise ValueError("Inconsistent track identifiers, times or confirmed count.")
    objects = kind == "object"
    pairs = _assignments(row, tracks) if objects else None
    present = set(row.truth_ids or ()) if objects else tracks
    keys = selection if selection is not None else (row.truth_ids if objects else tracks)
    gap = None
    if not row.published:
        gap = "missing_publication"
    elif objects and row.truth_ids is None:
        gap = "missing_reference"
    elif not objects and tracks is None:
        gap = "missing_snapshot"

    def member(key):
        entity = Entity(row.scope, kind, key)
        if gap:
            return AoIMember(entity, None, None, None, None, None, gap)
        if key not in present:
            return AoIMember(entity, None, None, None, False, None, "absent")
        if objects and pairs is None:
            return AoIMember(entity, None, None, None, True, None, "missing_assignment")
        if objects and key not in pairs:
            return AoIMember(entity, None, None, None, True, None, "unmatched")
        identity = Entity(row.scope, "track", pairs[key]) if objects else entity
        if tracks is None:
            return AoIMember(entity, identity, None, None, True, None, "missing_snapshot")
        track = tracks[identity.identifier]
        eligible = objects or (track.confirmed if states is None else track.status in states)
        age, reason = (_track_age(track, attribute, sensor_kinds) if eligible
                       else (None, "excluded_state"))
        return AoIMember(entity, identity, track.status, track.predicted, eligible, age, reason)

    members = tuple(member(key) for key in keys or ())
    if gap:
        return replace(point, members=members, reason=gap)
    eligible = sum(m.eligible for m in members)
    matched = sum(m.track is not None for m in members) if pairs is not None else None
    point = replace(point, members=members, eligible=eligible, matched=matched)
    if objects and pairs is None:
        return replace(point, reason="missing_assignment")
    if tracks is None:
        return replace(point, reason="missing_snapshot")
    for item in members:
        if item.reason in ("missing_origins", "missing_sensor_kind"):
            return replace(point, reason=item.reason)
    ages = [m.age for m in members if m.age is not None]
    if ages:
        # Match the order and arithmetic of the original publication history.
        return replace(point, available=len(ages), mean=sum(ages) / len(ages))
    reason = "no_eligible" if not eligible else "unmatched" if matched == 0 else "missing_attribute"
    return replace(point, available=0, reason=reason)


@dataclass(frozen=True, slots=True)
class RatioSummary:
    """Discrete mean (one per valid publication) and pooled fraction (one per member)."""

    publications: int
    numerator: int
    denominator: int
    mean_ratio: float | None

    @property
    def pooled_ratio(self):
        return self.numerator / self.denominator if self.denominator else None


@dataclass(frozen=True, slots=True)
class AvailabilitySummary:
    scope: Scope
    method: Method
    rows: int
    availability: RatioSummary
    coverage: RatioSummary | None
    original_publications: int
    original_available: int

    @property
    def original_fraction(self):
        return self.original_available / self.original_publications if self.original_publications else None


def availability_summary(points, *, control=None) -> AvailabilitySummary:
    """Reduce one ordered series, independently retaining support for each ratio."""
    first = previous = None
    rows = flags = positive = 0
    available = eligible = matched = present = 0
    availability = array("d")
    coverage = array("d")
    if control:
        control.checkpoint(0, None, "availability")
    for rows, point in enumerate(points, 1):
        if control and rows % 256 == 0:
            control.checkpoint(rows, None, "availability")
        if first is None:
            first = point
        if point.scope != first.scope or point.method != first.method:
            raise ValueError("Availability requires one scope and one population method.")
        if previous is not None and point.time <= previous:
            raise ValueError("Availability requires strictly increasing publication times.")
        previous = point.time
        if point.original_available is not None:
            flags += 1
            positive += point.original_available
        if point.availability is not None:
            available += point.available
            eligible += point.eligible
            availability.append(point.availability)
        if point.coverage is not None:
            matched += point.matched
            present += point.eligible
            coverage.append(point.coverage)
    if control:
        control.checkpoint(rows, rows, "availability")
    if first is None:
        raise ValueError("Availability requires a nonempty series.")

    def summary(values, numerator, denominator):
        return RatioSummary(len(values), numerator, denominator,
                            math.fsum(values) / len(values) if values else None)

    method = replace(first.method, name=f"{first.method.name}_availability",
                     granularity="recorded series", group_by=("scope", "attribute"),
                     missing="omit undefined proportions separately, no interpolation",
                     aggregation="mean of ratios, ratio of sums and original positive flag fraction",
                     weighting="mean and flags per valid publication, pooled per eligible member",
                     parameters=tuple((key, "fraction" if key == "unit" else value)
                                      for key, value in first.method.parameters))
    return AvailabilitySummary(first.scope, method, rows, summary(availability, available, eligible),
                               summary(coverage, matched, present) if first.kind == "object" else None,
                               flags, positive)
