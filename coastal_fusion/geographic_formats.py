"""WGS84, UTM and local ENU presentation with validated manual input.

UTM uses an explicit zone and hemisphere rather than a latitude-band letter.
"""

from __future__ import annotations

import math
import re

import numpy as np
import pymap3d as pm
import utm
from pymap3d.vincenty import vdist

from .geometry import enu_to_wgs84
from .presentation_units import distance_from_meters, distance_to_meters
from .i18n import register_translations

register_translations({
    "Invalid coordinate number.": "El valor de la coordenada no es válido.",
    "Coordinates must be finite.": "Las coordenadas deben ser números finitos.",
    "Enter two coordinate values separated by a space or semicolon.":
        "Introduce dos coordenadas separadas por un espacio o punto y coma.",
    "Latitude or longitude is outside WGS84 limits.": "La latitud o longitud está fuera de los límites WGS84.",
    "Coordinate is beyond the scenario's local ENU region.": "La coordenada está fuera de la región ENU local del escenario.",
    "UTM input must contain a zone, hemisphere N/S, easting and northing in metres.":
        "La coordenada UTM debe incluir zona, hemisferio N/S y coordenadas este y norte en metros.",
    "Invalid UTM coordinate.": "La coordenada UTM no es válida.",
})


COORDINATE_FORMATS = ("WGS84", "UTM", "ENU")


def display_coordinate_format(value):
    """Recover retired presentation settings without guessing the format of user input."""
    return value if value in COORDINATE_FORMATS else "WGS84"


def _number(value):
    try:
        result = float(str(value).strip().replace(",", "."))
    except (ValueError, TypeError) as error:
        raise ValueError("Invalid coordinate number.") from error
    if not math.isfinite(result):
        raise ValueError("Coordinates must be finite.")
    return result


def _pair(text):
    text = text.strip().replace("°", "").replace("·", ";")
    # Strip labels only next to their numeric component. Removing arbitrary
    # letters could convert an unsupported grid reference into two numbers.
    if re.match(r"^[EN]\s", text, flags=re.IGNORECASE):
        text = re.sub(r"\b[EN]\s+(?=[+-]?[\d.,])", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<=\d)\s+(?:NM|km|m)\b", "", text, flags=re.IGNORECASE)
    if ";" in text:
        tokens = [part.strip() for part in text.split(";") if part.strip()]
    else:
        tokens = text.split()
        if len(tokens) != 2:
            tokens = [part.strip() for part in text.split(",")]
        elif tokens[0].endswith(","):
            tokens[0] = tokens[0][:-1]
    if len(tokens) != 2:
        raise ValueError("Enter two coordinate values separated by a space or semicolon.")
    return _number(tokens[0]), _number(tokens[1])


def geographic_to_enu(latitude, longitude, origin):
    """Intersect the coordinate's ellipsoid normal with local Up=0.

    This is the inverse of enu_to_wgs84 for the horizontal scenario plane; it
    avoids discarding its derived ellipsoidal height on an edit round trip.
    It does not invent an independent altitude observation for the sensors.
    """
    lat, lon = np.asarray(latitude, dtype=float), np.asarray(longitude, dtype=float)
    if not np.isfinite(lat).all() or not np.isfinite(lon).all() or (np.abs(lat)>90).any() or (np.abs(lon)>180).any():
        raise ValueError("Latitude or longitude is outside WGS84 limits.")
    lat0, lon0, height0 = map(_number, origin)
    _, _, up = pm.geodetic2enu(lat, lon, 0, lat0, lon0, height0)
    coefficient = (np.sin(np.radians(lat)) * math.sin(math.radians(lat0))
                   + np.cos(np.radians(lat)) * math.cos(math.radians(lat0))
                   * np.cos(np.radians(lon-lon0)))
    if (coefficient <= 0.01).any():
        raise ValueError("Coordinate is beyond the scenario's local ENU region.")
    east, north, _ = pm.geodetic2enu(lat, lon, -up/coefficient, lat0, lon0, height0)
    return (float(east), float(north)) if lat.ndim == lon.ndim == 0 else (east, north)


def parse_wgs84(text):
    """Read latitude/longitude without inventing a local scenario origin."""
    latitude, longitude = _pair(text)
    if abs(latitude) > 90 or abs(longitude) > 180:
        raise ValueError("Latitude or longitude is outside WGS84 limits.")
    return latitude, longitude


def local_plane_distances(starts, ends, origin):
    """Compare current horizontal-plane lengths with WGS84 surface geodesics.

    This diagnoses the chosen 2D approximation; it does not change coordinates
    or supply a correction to measurements. PROJ's topocentric definition fixes
    ENU to a local tangent plane. The surface reference uses pymap3d's WGS84
    Vincenty inverse, not a spherical Earth radius or an arbitrary distance cap.
    """
    starts, ends = np.asarray(starts, dtype=float), np.asarray(ends, dtype=float)
    starts = np.atleast_2d(starts)
    ends = np.atleast_2d(ends)
    if starts.shape != ends.shape or starts.shape[1] != 2:
        raise ValueError("Distance pairs must have matching east/north coordinates.")
    if not np.isfinite(starts).all() or not np.isfinite(ends).all():
        raise ValueError("Coordinates must be finite.")
    lat0, lon0, height0 = map(_number, origin)
    start_lat, start_lon, _ = pm.enu2geodetic(starts[:, 0], starts[:, 1], 0., lat0, lon0, height0)
    end_lat, end_lon, _ = pm.enu2geodetic(ends[:, 0], ends[:, 1], 0., lat0, lon0, height0)
    # Scalar inverse calls also handle equatorial pairs in pymap3d 3.2's
    # numerical-limit fallback, which is not safe for mixed vector inputs.
    surface = [vdist(float(lat1), float(lon1), float(lat2), float(lon2))[0]
               for lat1, lon1, lat2, lon2 in zip(np.atleast_1d(start_lat), np.atleast_1d(start_lon),
                                                np.atleast_1d(end_lat), np.atleast_1d(end_lon))]
    planar = np.linalg.norm(ends-starts, axis=1)
    return planar, np.asarray(surface, dtype=float)


def format_position(east, north, origin, coordinate_format="WGS84", distance_unit="NM"):
    east, north = _number(east), _number(north)
    if coordinate_format == "ENU":
        decimals = 2 if distance_unit == "m" else 6
        return (f"E {distance_from_meters(east, distance_unit):.{decimals}f} {distance_unit} · "
                f"N {distance_from_meters(north, distance_unit):.{decimals}f} {distance_unit}")
    latitude, longitude, _ = enu_to_wgs84(east, north, *origin)
    if coordinate_format == "WGS84":
        return f"{latitude:.7f}°, {longitude:.7f}°"
    if coordinate_format == "UTM":
        if not -80 <= latitude <= 84:
            return "UTM —"
        easting, northing, zone, _ = utm.from_latlon(latitude, longitude)
        return f"{zone}{'N' if latitude >= 0 else 'S'} {easting:.2f} {northing:.2f} m"
    raise ValueError(f"Unsupported coordinate format: {coordinate_format}")


def parse_position(text, origin, coordinate_format="WGS84", distance_unit="NM"):
    """Return internal east/north metres; never mutate a configuration."""
    if coordinate_format == "ENU":
        east, north = _pair(text)
        return distance_to_meters(east, distance_unit), distance_to_meters(north, distance_unit)
    if coordinate_format == "WGS84":
        latitude, longitude = parse_wgs84(text)
    elif coordinate_format == "UTM":
        match = re.fullmatch(r"\s*(\d{1,2})\s*([NSns])\s*[,; ]+(.+?)\s*(?:m)?\s*", text)
        if not match:
            raise ValueError("UTM input must contain a zone, hemisphere N/S, easting and northing in metres.")
        zone = int(match[1])
        easting, northing = _pair(match[3])
        try:
            latitude, longitude = utm.to_latlon(easting, northing, zone, northern=match[2].upper()=="N")
        except Exception as error:
            raise ValueError("Invalid UTM coordinate.") from error
    else:
        raise ValueError(f"Unsupported coordinate format: {coordinate_format}")
    return geographic_to_enu(latitude, longitude, origin)
