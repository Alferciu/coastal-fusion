"""Finite observation-origin deadlines shared by both processing policies."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math


EPSILON = 1e-9
PREDICTION_AFTER_SECONDS = 6.0
LOST_AFTER_SECONDS = 11.0
AIS_MAX_NOMINAL_INTERVAL_SECONDS = 180.0
AIS_INTERVALS_BEFORE_LOST = 3
AIS_UNKNOWN_LIFETIME_SECONDS = 30.0
DEFAULT_AIS_LOST_MAX_SECONDS = 10.0
DEFAULT_DROP_DISPLAY_SECONDS = 5.0


@dataclass(frozen=True)
class KinematicSupport:
    observed_at: float
    expected_until: float
    lost_at: float
    drop_at: float
    period: float | None = None
    revised_at: float | None = None
    visual_lifetime_s: float = DEFAULT_DROP_DISPLAY_SECONDS
    visual_period_s: float | None = None


def maintenance_deadlines(last_kinematic_at: float, timeout: float) -> dict[str, float]:
    """Return activity and deletion deadlines measured from observation origin.

    When no usable period is available, use the configured timeout. For short timeouts, retain a positive interval for each phase.
    """
    origin = float(last_kinematic_at)
    limit = float(timeout)
    scale = min(1.0, limit / (LOST_AFTER_SECONDS + 1.0))
    return dict(expected_until=origin + PREDICTION_AFTER_SECONDS * scale,
                lost_at=origin + LOST_AFTER_SECONDS * scale,
                drop_at=origin + limit)


def radar_support(origin: float, period: float | None, *, fallback_timeout: float,
                  sweeps: tuple[int, int, int]) -> KinematicSupport:
    """Convert accumulated sweep counts into a single radar's deadlines."""
    if period is None or not math.isfinite(period) or period <= 0:
        return KinematicSupport(origin, **maintenance_deadlines(origin, fallback_timeout))
    expected, lost, drop = (origin + count * period for count in sweeps)
    if not math.isfinite(drop):
        return KinematicSupport(origin, **maintenance_deadlines(origin, fallback_timeout))
    return KinematicSupport(origin, expected, lost, drop, period, visual_period_s=period)


def ais_support(origin: float, period: float | None, *,
                lost_max_seconds: float = DEFAULT_AIS_LOST_MAX_SECONDS) -> KinematicSupport:
    """Allow recovery during LOST after the third expected AIS interval."""
    if period is None or not math.isfinite(period) or period <= 0:
        expected = origin + PREDICTION_AFTER_SECONDS
        drop = origin + AIS_UNKNOWN_LIFETIME_SECONDS
        lost = drop - min(lost_max_seconds, (drop - expected) / 2)
        return KinematicSupport(origin, expected, lost, drop)
    # Laboratory schedules above 180 s retain their transmission period.
    # Only the receiver's expected interval is capped for maintenance.
    period = min(period, AIS_MAX_NOMINAL_INTERVAL_SECONDS)
    lost = origin + AIS_INTERVALS_BEFORE_LOST * period
    drop = lost + min(lost_max_seconds, period)
    return KinematicSupport(origin, origin + period, lost, drop, period)


def revise_ais_support(support: KinematicSupport, period: float,
                       incorporated_at: float, *,
                       lost_max_seconds: float = DEFAULT_AIS_LOST_MAX_SECONDS) -> KinematicSupport:
    """Apply one prospective revision without changing the last AIS origin."""
    if (support.revised_at is not None or support.period == period
            or incorporated_at > support.drop_at + EPSILON):
        return support
    proposed = ais_support(support.observed_at, period, lost_max_seconds=lost_max_seconds)
    # A shorter cadence can be adopted up to its second expected opportunity.
    revision_age = LOST_AFTER_SECONDS if proposed.period is None else 2 * proposed.period
    if proposed.drop_at < support.drop_at and incorporated_at > support.observed_at + revision_age + EPSILON:
        return support
    return replace(proposed, revised_at=incorporated_at)


def combined_deadlines(supports) -> dict[str, float]:
    """Keep the most recent applicable deadline of each operational phase."""
    return {name: max(getattr(support, name) for support in supports)
            for name in ("expected_until", "lost_at", "drop_at")}


def maintenance_phase(deadlines, now: float, confirmed: bool = True) -> str:
    """Return the activity phase of a track that has not yet been deleted."""
    if not confirmed:
        return "candidate"
    if float(now) <= float(deadlines["expected_until"]) + EPSILON:
        return "updated"
    if float(now) < float(deadlines["lost_at"]) - EPSILON:
        return "prediction"
    return "lost"
