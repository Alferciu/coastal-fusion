"""Validated display/input conversions; scientific states remain in SI units."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from .i18n import register_translations, tr

register_translations({
    "A presentation value must be finite.": "El valor mostrado debe ser un número finito.",
    "Local physical reception": "Recepción física local",
    "Relative session reception": "Recepción relativa de sesión",
    "Relative session time": "Tiempo relativo de sesión",
    "Relative": "Relativo",
    "No data": "Sin datos",
})


DISTANCE_UNITS = ("m", "km", "NM")
SPEED_UNITS = ("m/s", "kt")
DISTANCE_FACTORS = {"m": 1.0, "km": 1000.0, "NM": 1852.0}
SPEED_FACTORS = {"m/s": 1.0, "kt": 1852.0 / 3600.0}
DEFAULT_PRESENTATION_UNITS = {"distance_unit": "NM", "speed_unit": "kt", "coordinate_format": "WGS84"}


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("A presentation value must be finite.")
    return number


def _factor(unit, factors):
    try:
        return factors[unit]
    except KeyError as error:
        raise ValueError(f"Unsupported presentation unit: {unit}") from error


def distance_from_meters(value, unit="NM"):
    return _finite(value) / _factor(unit, DISTANCE_FACTORS)


def distance_to_meters(value, unit="NM"):
    return _finite(value) * _factor(unit, DISTANCE_FACTORS)


def speed_from_mps(value, unit="kt"):
    return _finite(value) / _factor(unit, SPEED_FACTORS)


def speed_to_mps(value, unit="kt"):
    return _finite(value) * _factor(unit, SPEED_FACTORS)


def format_distance(value, unit="NM", decimals=2):
    return f"{distance_from_meters(value, unit):.{decimals}f} {unit}"


def format_speed(value, unit="kt", decimals=1):
    return f"{speed_from_mps(value, unit):.{decimals}f} {unit}"


def course_degrees(east_velocity, north_velocity, minimum_speed=0.05):
    """A stationary velocity has no estimated course, rather than north 000°."""
    east, north = _finite(east_velocity), _finite(north_velocity)
    if math.hypot(east, north) < max(0.0, _finite(minimum_speed)) or east == north == 0:
        return None
    return math.degrees(math.atan2(east, north)) % 360.0


def format_course(course, decimals=0):
    if course is None:
        return "—"
    return f"{_finite(course) % 360.0:0{3 + (decimals + 1 if decimals else 0)}.{decimals}f}°"


def format_eta(seconds):
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "—"
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def reception_instant(wall_timestamp, logical_timestamp, *, local_timezone=None):
    """Format only an explicitly recorded physical epoch, otherwise relative time.

    No observation timestamp or simulation epoch is treated as wall reception.
    The returned detail preserves both clocks without changing their values.
    """
    if wall_timestamp is not None and not isinstance(wall_timestamp, bool):
        try:
            stamp = _finite(wall_timestamp)
            local = datetime.fromtimestamp(stamp, timezone.utc).astimezone(local_timezone)
            return (local.strftime('%H:%M:%S.')+f'{local.microsecond//1000:03d}',
                    f'{tr("Local physical reception")}: {local.isoformat(timespec="microseconds")}\n'
                    f'Unix: {wall_timestamp!r} s\n{tr("Relative session time")}: {logical_timestamp!r} s')
        except (ValueError, TypeError, OSError, OverflowError):
            pass
    if logical_timestamp is not None and not isinstance(logical_timestamp, bool):
        try:
            relative = _finite(logical_timestamp)
            # This is deliberately not converted to a calendar instant.
            return (f'{tr("Relative")} {relative:.3f} s',
                    f'{tr("Relative session time")}: {logical_timestamp!r} s')
        except (ValueError, TypeError):
            pass
    return tr('No data'), tr('No data')
