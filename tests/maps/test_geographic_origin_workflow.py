"""Explicit-origin workflow and independent WGS84 local-plane checks."""

from copy import deepcopy
import math

import pytest
from PySide6 import QtCore

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.geographic_formats import geographic_to_enu, local_plane_distances, parse_wgs84
from coastal_fusion.i18n import language, set_language
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.scenario_origin import ScenarioOriginDialog, scenario_geometry_diagnostic


@pytest.fixture
def editor(qtbot):
    original = language()
    set_language("en_GB", persist=False)
    widget = ScenarioEditor()
    qtbot.addWidget(widget)
    yield widget
    set_language(original, persist=False)


def test_new_scenario_anchors_automatically_on_first_creation(editor, tmp_path):
    editor.new_scenario()
    assert not editor.origin_confirmed
    assert not editor.configuration.vessels and not editor.configuration.sensors
    assert all(button.isEnabled() for button in editor._origin_controls)
    with pytest.raises(ValueError, match="prepare"):
        editor.get_configuration()
    editor.set_origin_provider(lambda: (28.1, -15.2, 0.))
    assert editor.add_sensor("radar")
    assert editor.origin_confirmed and editor._origin() == (28.1, -15.2, 0.)
    assert editor.configuration.sensors[0].east == editor.configuration.sensors[0].north == 0.


def test_confirmed_origin_is_fixed_and_round_trips_with_existing_scenario(editor, scenario_library):
    editor.catalog = scenario_library
    editor.new_scenario()
    assert editor.confirm_origin(28.123456789, -15.432198765, 0.)
    assert editor.origin_confirmed
    assert editor._origin() == (28.123456789, -15.432198765, 0.)
    identifier = editor.add_sensor("radar")
    assert identifier and editor.configuration.sensors[0].east == 0
    assert geographic_to_enu(28.123456789, -15.432198765, editor._origin()) == pytest.approx((0., 0.), abs=1e-8)
    editor.add_vessel()
    destination = editor.save_scenario(scenario_library.own_dir / "las_palmas.json")
    expected = editor.configuration.to_dict()
    editor.new_scenario()
    requests = []
    editor.origin_selection_requested.connect(lambda: requests.append(True))
    editor.open_scenario(destination)
    assert editor.origin_confirmed and editor.configuration.to_dict() == expected
    assert not requests
    with pytest.raises(ValueError, match="empty new scenario"):
        editor.confirm_origin(0., 0.)
    assert editor.configuration.to_dict() == expected


def test_invalid_origin_and_lock_restore_cannot_confirm_a_draft(editor):
    editor.new_scenario()
    before = editor.configuration.to_dict()
    with pytest.raises(ValueError):
        editor.confirm_origin(95., 0.)
    assert not editor.origin_confirmed and editor.configuration.to_dict() == before
    editor.set_editing_enabled(False)
    assert editor.add_sensor("radar") is None
    editor.set_editing_enabled(True)
    assert not editor.origin_confirmed
    editor.confirm_origin(37.58, -.983)
    assert editor.add_sensor("radar")


def test_origin_dialog_starts_blank_and_requires_a_valid_explicit_point(qtbot):
    dialog = ScenarioOriginDialog()
    qtbot.addWidget(dialog)
    assert dialog.position_edit.text() == ""
    assert not dialog.confirm_button.isEnabled()
    dialog.position_edit.setText("90; 10")
    assert not dialog.confirm_button.isEnabled()
    dialog.position_edit.setText("28.1; -181")
    assert not dialog.confirm_button.isEnabled()
    dialog.set_map_position(28.123456789012, -15.123456789012)
    assert dialog.confirm_button.isEnabled()
    assert dialog.origin() == pytest.approx((28.123456789012, -15.123456789012, 0.), abs=1e-12)
    picks = []
    dialog.pick_map_requested.connect(lambda: picks.append(True))
    qtbot.mouseClick(dialog.map_button, QtCore.Qt.MouseButton.LeftButton)
    assert picks == [True]
    dialog.accept()
    assert dialog.result() == dialog.DialogCode.Accepted


def test_wgs84_parser_does_not_require_or_change_a_scenario_origin():
    assert parse_wgs84("37,580000000; -0,983000000") == (37.58, -.983)
    assert parse_wgs84("28.1 -15.2") == (28.1, -15.2)
    for text in ("", "91; 0", "0; -181", "NaN; 0", "inf; 0"):
        with pytest.raises(ValueError):
            parse_wgs84(text)


@pytest.mark.parametrize("east", [1_000., 10_000., 100_000., 1_000_000.])
def test_plane_diagnostic_matches_independent_equatorial_ellipsoid_geometry(east):
    # On the WGS84 equator, surface distance is a*longitude. For the existing
    # Up=0 tangent plane, longitude=atan(east/a); this needs no geodesic library.
    semimajor = 6_378_137.
    expected_surface = semimajor*math.atan(east/semimajor)
    planar, surface = local_plane_distances([(0., 0.)], [(east, 0.)], (0., 0., 0.))
    assert planar[0] == east
    assert surface[0] == pytest.approx(expected_surface, abs=2e-6)
    assert planar[0]-surface[0] > 0


def test_extent_warning_compares_discrepancy_with_configured_uncertainty_not_fixed_radius():
    config = ScenarioConfig(origin_latitude=0., origin_longitude=0., vessels=[
        VesselConfig(truth_id="vessel-1", initial_state=[100_000., 0., 0., 0.])],
        sensors=[SensorConfig(kind="ais", position_std_m=8.)])
    before = deepcopy(config.to_dict())
    first = scenario_geometry_diagnostic(config)
    assert first["max_error_m"] == pytest.approx(8.1927, abs=.002)
    assert first["warning"] and first["sigma_m"] == 8.
    assert config.to_dict() == before
    config.sensors[0].position_std_m = 20.
    second = scenario_geometry_diagnostic(config)
    assert second["max_error_m"] == first["max_error_m"]
    assert not second["warning"]
    config.sensors = [SensorConfig(kind="eoir")]
    assert scenario_geometry_diagnostic(config)["sigma_m"] is None
    assert not scenario_geometry_diagnostic(config)["warning"]


def test_diagnostic_includes_prepared_waypoints_without_changing_them():
    config = ScenarioConfig(origin_latitude=0., origin_longitude=0., vessels=[
        VesselConfig(truth_id="vessel-1", initial_state=[100., 0., 0., 0.],
                     waypoints=[{"east": 200_000., "north": 0., "speed": 2.}])],
        sensors=[SensorConfig(kind="radar", range_std_m=10.)])
    before = config.to_dict()
    diagnostic = scenario_geometry_diagnostic(config)
    assert diagnostic["max_error_m"] > 60.
    assert diagnostic["warning"]
    assert config.to_dict() == before


def test_sensor_sector_explains_clockwise_coverage_and_preserves_detection_parameters(editor):
    config = ScenarioConfig(sensors=[SensorConfig(kind="radar", heading_deg=225., fov_deg=270.)])
    editor.set_configuration(config)
    assert "90.0°" in editor.sensor_sector_info.text() and "0.0°" in editor.sensor_sector_info.text()
    assert "North 0°" in editor.sensor_fields["heading_deg"].toolTip()
    before = editor.configuration.to_dict()
    assert editor.set_sensor_orientation(config.sensors[0].source_id, 90.)
    changed = editor.configuration.to_dict()
    assert changed["sensors"][0]["fov_deg"] == 270.
    before["sensors"][0]["heading_deg"] = 90.
    assert changed == before
    editor.new_scenario()
    editor.confirm_origin(37.58, -.983)
    editor.add_sensor("radar")
    assert editor.configuration.sensors[0].fov_deg == 360.
    assert "360°" in editor.sensor_sector_info.text()
