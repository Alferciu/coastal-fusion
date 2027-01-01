import pytest

from coastal_fusion.geographic_formats import format_position, parse_position
from coastal_fusion.geometry import enu_to_wgs84
from coastal_fusion.geographic_formats import geographic_to_enu


ORIGIN = (37.6, -0.98, 0)


@pytest.mark.parametrize("mode,tolerance", [("WGS84", .02), ("UTM", .02), ("ENU", .01)])
def test_manual_display_roundtrip_preserves_local_plane(mode, tolerance):
    for point in [(0, 0), (1234.5, -567.8), (-25000.5, 10000.5)]:
        text = format_position(*point, ORIGIN, mode)
        assert parse_position(text, ORIGIN, mode) == pytest.approx(point, abs=tolerance)


def test_decimal_comma_and_explicit_separators_are_not_confused():
    expected = parse_position("37.6, -0.98", ORIGIN)
    assert parse_position("37,6; -0,98", ORIGIN) == pytest.approx(expected)
    assert parse_position("37,6 -0,98", ORIGIN) == pytest.approx(expected)
    assert parse_position("1,5; -2,5", ORIGIN, "ENU", "km") == pytest.approx((1500, -2500))
    assert parse_position("30N 678901,25; 4167890,75", ORIGIN, "UTM") == pytest.approx(
        parse_position("30N 678901.25 4167890.75", ORIGIN, "UTM"))


def test_utm_selects_actual_zone_on_each_side_of_boundary_and_exceptions():
    assert format_position(0, 0, (40, -6.00001, 0), "UTM").startswith("29N ")
    assert format_position(0, 0, (40, -5.99999, 0), "UTM").startswith("30N ")
    assert format_position(0, 0, (60, 6, 0), "UTM").startswith("32N ")
    assert format_position(0, 0, (78, 20, 0), "UTM").startswith("33N ")
    assert format_position(0, 0, (-33, 18, 0), "UTM").startswith("34S ")
    assert format_position(0, 0, (85, 0, 0), "UTM") == "UTM —"


def test_unsupported_coordinate_format_is_never_used_for_conversion():
    with pytest.raises(ValueError, match="Unsupported coordinate format"):
        format_position(0, 0, ORIGIN, "UNKNOWN_GRID")
    with pytest.raises(ValueError, match="Unsupported coordinate format"):
        parse_position("37.6 -0.98", ORIGIN, "UNKNOWN_GRID")


@pytest.mark.parametrize("text", ["15TWG0000049776", "15T WG 00000 49776", "32 N M E 22", "32 NM E 22"])
@pytest.mark.parametrize("mode", ["WGS84", "UTM", "ENU"])
def test_grid_references_are_not_reinterpreted_as_numeric_pairs(text, mode):
    with pytest.raises(ValueError):
        parse_position(text, ORIGIN, mode)


def test_overview_coast_and_coordinate_cursor_share_the_same_projection():
    origin = (39, -4, 0)
    for latitude, longitude in ((43.5, -9.0), (36.0, -5.6), (41.0, 3.0)):
        east, north = geographic_to_enu(latitude, longitude, origin)
        converted = enu_to_wgs84(east, north, *origin)
        assert converted[:2] == pytest.approx((latitude, longitude), abs=1e-9)


@pytest.mark.parametrize("text,mode", [("nan 0", "WGS84"), ("91 0", "WGS84"),
    ("0 181", "WGS84"), ("0N 500000 4000000", "UTM"), ("30N 5 -1", "UTM"),
    ("30ZXX0000000000", "UTM"), ("inf 4", "ENU"), ("0;1;2", "ENU")])
def test_invalid_coordinate_input_never_produces_internal_values(text, mode):
    with pytest.raises(ValueError):
        parse_position(text, ORIGIN, mode)
