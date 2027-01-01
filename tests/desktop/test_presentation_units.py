import math

import pytest

from coastal_fusion.presentation_units import (course_degrees, distance_from_meters,
    distance_to_meters, format_course, format_eta, speed_from_mps, speed_to_mps)


def test_international_nautical_mile_and_knot_are_exact_display_conversions():
    assert distance_from_meters(1852, "NM") == 1
    assert distance_to_meters(2, "NM") == 3704
    assert speed_from_mps(1852/3600, "kt") == 1
    assert speed_to_mps(10, "kt") == pytest.approx(5.144444444444445)
    assert distance_from_meters(12345.67, "km") == pytest.approx(12.34567)
    for unit in ("m", "km", "NM"):
        assert distance_to_meters(distance_from_meters(-1234.567, unit), unit) == pytest.approx(-1234.567)


def test_stopped_and_near_stopped_velocity_has_no_course():
    assert course_degrees(0, 0) is None
    assert course_degrees(0.01, 0.01) is None
    assert format_course(None) == "—"
    assert course_degrees(1, 0) == 90
    assert course_degrees(-1, 0) == 270
    assert course_degrees(0, -1) == 180
    assert format_eta(None) == "—"
    assert format_eta(75) == "01:15"
    assert format_eta(3675) == "01:01:15"


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_nonfinite_user_values_are_rejected(value):
    with pytest.raises(ValueError):
        distance_to_meters(value)
    with pytest.raises(ValueError):
        speed_to_mps(value)
