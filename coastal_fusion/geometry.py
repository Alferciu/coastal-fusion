"""Public coordinate conversions used by sensor adapters and the receiver."""

from __future__ import annotations

import math

import pymap3d as pm


def wrap_angle(angle: float) -> float:
    """Return radians in [-pi, pi), including the east-origin bearing convention."""
    return (float(angle) + math.pi) % (2.0 * math.pi) - math.pi


def bearing_to_azimuth(bearing_rad: float) -> float:
    """East-origin counterclockwise radians -> true-north clockwise degrees."""
    return (90.0 - math.degrees(bearing_rad)) % 360.0


def azimuth_to_bearing(azimuth_deg: float) -> float:
    return wrap_angle(math.radians(90.0 - azimuth_deg))


def enu_to_wgs84(east, north, latitude, longitude, height=0.0):
    """Convert the local horizontal plane to (latitude, longitude, height).

    Up is zero in the demonstrator's local plane. The derived ellipsoidal
    height completes an invertible coordinate conversion; it is not an
    independent altitude measurement from AIS or another sensor.
    """
    lat, lon, alt = pm.enu2geodetic(east, north, 0.0, latitude, longitude, height)
    return float(lat), float(lon), float(alt)


def wgs84_to_enu(lat, lon, alt, latitude, longitude, height=0.0):
    east, north, _ = pm.geodetic2enu(lat, lon, alt, latitude, longitude, height)
    return float(east), float(north)
