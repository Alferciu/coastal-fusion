"""External profile provenance and mapping remain separate from simulated errors."""
from copy import deepcopy
import json

from coastal_fusion.profiles import SensorProfile, discover_profiles, profile_directory
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.i18n import language, set_language
import pytest


def test_initial_profiles_are_external_validated_and_keep_assumptions_separate():
    profiles, errors = discover_profiles()
    assert errors == [] and {profile.identifier for profile in profiles} == {"garmin-gmr18-xhd3", "flir-m232"}
    radar = next(profile for profile in profiles if profile.data["kind"] == "radar")
    camera = next(profile for profile in profiles if profile.data["kind"] == "eoir")
    assert radar.new_sensor().max_range_m == 48*1852
    assert radar.data["verified_parameters"]["max_range_m"]["source"] == 0
    assert "bearing_std_deg" in radar.data["simulation_assumptions"]
    assert "bearing_std_deg" not in radar.data["verified_parameters"]
    assert camera.new_sensor().fov_deg == 24 and camera.new_sensor().period == 4
    assert camera.data["specifications"]["video_refresh_hz"] == 9
    assert "period" in camera.data["simulation_assumptions"]


@pytest.mark.parametrize("change", [
    lambda data: data.update(schema_version=2),
    lambda data: data["verified_parameters"].update(node_id={"value": 1, "source": 0, "meaning": "Invalid"}),
    lambda data: data["simulation_assumptions"]["period"].update(value=float("nan")),
    lambda data: data["simulation_assumptions"]["period"].update(reason=""),
    lambda data: data["verified_parameters"]["max_range_m"].update(source=99),
    lambda data: data["simulation_assumptions"].update(max_range_m={"value": 1, "reason": "Contradiction"}),
])
def test_external_profile_rejects_invalid_or_contradictory_mapping(tmp_path, change):
    data = json.loads((profile_directory()/"garmin_gmr18_xhd3.json").read_text())
    change(data)
    path = tmp_path/"invalid.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        SensorProfile.load(path)
    assert discover_profiles(tmp_path)[1]


def test_add_profile_copies_parameters_to_one_new_sensor_and_preserves_profile(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    previous = editor.configuration.to_dict()["sensors"]
    profile = editor._profiles["flir-m232"]
    original = deepcopy(profile.data)
    editor.sensor_profile.setCurrentIndex(editor.sensor_profile.findData(profile.identifier))
    assert "9" in editor.sensor_profile_info.toPlainText() and "4" in editor.sensor_profile_info.toPlainText()
    first = editor.add_sensor_profile()
    assert editor.configuration.to_dict()["sensors"][:-1] == previous
    assert editor._selected_sensor().profile_id == "flir-m232"
    editor.sensor_fields["period"].setValue(10)
    assert profile.data == original and editor._selected_sensor().period == 10
    second = editor.add_sensor_profile()
    assert first != second and editor._selected_sensor().period == 4
    assert editor._selected_sensor().name.endswith("2")
    editor.set_editing_enabled(False)
    count = len(editor.configuration.sensors)
    editor.add_sensor_profile()
    assert len(editor.configuration.sensors) == count


def test_editor_rejects_accidental_duplicate_mmsi_but_loads_stored_data(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    first = editor.configuration.vessels[0].identity
    editor.add_vessel()
    second = editor._selected_vessel().identity
    assert second != first
    editor.vessel_mmsi.setText(first)
    editor._vessel_changed()
    assert editor._selected_vessel().identity == second


def test_profile_assumptions_and_new_route_controls_translate_without_changing_data(qtbot):
    original_language = language()
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    editor.sensor_profile.setCurrentIndex(editor.sensor_profile.findData("flir-m232"))
    before = editor.configuration.to_dict()
    try:
        set_language("es_ES")
        assert "Supuestos de simulación" in editor.sensor_profile_info.toPlainText()
        assert "campo de visión" in editor.sensor_profile_info.toPlainText()
        assert editor.route_end.itemText(1) == "Continuar recto"
        set_language("en_GB")
        assert "Simulation assumptions" in editor.sensor_profile_info.toPlainText()
        assert editor.route_end.itemText(1) == "Continue straight"
        assert editor.configuration.to_dict() == before
    finally:
        set_language(original_language)
