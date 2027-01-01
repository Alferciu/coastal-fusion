"""Graphical scenario operations preserve data and never edit estimated tracks."""

import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6 import QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.scenario_catalog import ScenarioCatalog
from coastal_fusion.help_dialog import HelpDialog
from coastal_fusion.i18n import language, set_language
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    qtbot.addWidget(view)
    yield view
    view.close()


def test_current_scenarios_are_loaded_without_mutating_their_sources(editor):
    for config in (ScenarioConfig(), ScenarioConfig(name="Second current scenario", seed=17, map_settings={"kind": "iberia"})):
        original = config.to_dict()
        editor.set_configuration(config)
        loaded = editor.get_configuration()
        assert loaded.name == config.name
        assert [sensor.source_id for sensor in loaded.sensors] == [sensor.source_id for sensor in config.sensors]
        assert [vessel.initial_state for vessel in loaded.vessels] == [vessel.initial_state for vessel in config.vessels]
        assert config.to_dict() == original


def test_sensor_crud_and_map_placement_have_distinct_ids(editor):
    initial_count = len(editor.get_configuration().sensors)
    first = editor.add_sensor("radar")
    second = editor.duplicate_sensor()
    assert first != second
    assert len(editor.get_configuration().sensors) == initial_count + 2
    editor.sensor_fields["period"].setValue(2.5)
    editor.request_placement("sensor")
    editor.handle_map_click(120, -50)
    selected = next(sensor for sensor in editor.get_configuration().sensors if sensor.source_id == second)
    assert (selected.east, selected.north, selected.period) == (120, -50, 2.5)
    assert editor.sensor_id.text() == second
    editor.handle_map_drag("sensor", second, 200, 300)
    assert editor._selected_sensor().east == 200
    editor.remove_sensor()
    assert len(editor.get_configuration().sensors) == initial_count + 1


def test_sensor_windows_are_editable_without_json(editor):
    editor.add_sensor_window("blackout")
    editor.blackout_table.item(0, 0).setText("3")
    editor.blackout_table.item(0, 1).setText("8")
    editor.add_sensor_window("delay")
    editor.delay_table.item(0, 0).setText("2")
    editor.delay_table.item(0, 1).setText("9")
    editor.delay_table.item(0, 2).setText("4")
    selected = editor.get_configuration().sensors[editor.sensor_list.currentRow()]
    assert selected.blackout_windows == [[3, 8]]
    assert selected.delay_windows == [{"start": 2, "end": 9, "delay": 4}]
    editor.delay_table.item(0, 2).setText("not a number")
    with pytest.raises(ValueError):
        editor.get_configuration()
    editor.delay_table.item(0, 2).setText("5")
    assert not editor.validation_error
    assert editor.get_configuration().sensors[editor.sensor_list.currentRow()].delay_windows[0]["delay"] == 5


def test_type_specific_controls_and_availability(editor):
    editor.add_sensor("ais")
    assert editor.sensor_fields["position_std_m"].isHidden() is False
    assert editor.sensor_fields["range_std_m"].isHidden()
    editor.add_sensor("eoir")
    assert not editor.sensor_fields["classification_confidence"].isHidden()
    assert editor.sensor_fields["position_std_m"].isHidden()
    editor.sensor_fields["enabled"].setChecked(False)
    assert editor.get_configuration().sensors[-1].enabled is False


def test_vessel_state_course_and_waypoints_are_real_configuration(editor):
    identifier = editor.add_vessel()
    editor.vessel_speed.setValue(5)
    editor.vessel_course.setValue(90)
    editor.vessel_position[0].setCurrentText("ENU")
    editor.vessel_position[1].setText("100, 200")
    assert editor.apply_position("vessel")
    editor.vessel_mmsi.setText("224123456")
    editor.vessel_mmsi.editingFinished.emit()
    vessel = editor.get_configuration().vessels[-1]
    assert vessel.initial_state[0] == 100
    assert vessel.initial_state[1] == pytest.approx(5)
    assert vessel.initial_state[2] == 200
    assert vessel.initial_state[3] == pytest.approx(0, abs=1e-10)
    editor.request_route_drawing()
    editor.handle_map_click(500, 200)
    editor.handle_map_click(500, 700)
    assert editor.finish_route_drawing()
    editor.route_table.item(1, 3).setText("3")
    editor.route_end.setCurrentIndex(editor.route_end.findData("repeat"))
    vessel = editor.get_configuration().vessels[-1]
    assert vessel.waypoints == [{"east": 500, "north": 200, "speed": 5}, {"east": 500, "north": 700, "speed": 3}]
    assert vessel.route_end == "repeat"
    editor.handle_map_drag("waypoint", f"{identifier}:0", 600, 250)
    assert editor.get_configuration().vessels[-1].waypoints[0]["east"] == 600
    duplicate = editor.duplicate_vessel()
    assert duplicate != identifier
    copied = editor.get_configuration().vessels[-1]
    assert copied.waypoints == editor.get_configuration().vessels[-2].waypoints
    assert copied.identity != "224123456"


def test_annotation_tools_create_only_graphic_data(editor):
    old_sensor_count = len(editor.get_configuration().sensors)
    old_vessel_count = len(editor.get_configuration().vessels)
    editor.annotation_label.setText("Review area")
    editor.request_annotation("polygon")
    for point in ((0, 0), (100, 0), (100, 200)):
        editor.handle_map_click(*point)
    editor.finish_annotation()
    config = editor.get_configuration()
    assert config.annotations[-1]["points"] == [[0, 0], [100, 0], [100, 200]]
    assert config.annotations[-1]["label"] == "Review area"
    assert len(config.sensors) == old_sensor_count
    assert len(config.vessels) == old_vessel_count
    annotation_id = config.annotations[-1]["id"]
    editor.handle_map_drag("annotation", annotation_id, 10, 20)
    assert editor.get_configuration().annotations[-1]["points"][1] == [110, 20]


def test_save_restore_requires_explicit_overwrite_of_owned_scenarios(editor, tmp_path):
    editor.add_vessel()
    editor.route_speed.setValue(5)
    editor.add_waypoint(1500, 500)
    config = editor.configuration
    config.origin_latitude = 37.583333333
    config.origin_longitude = -0.983333333
    config.map_settings = {"kind": "iberia"}
    editor.set_configuration(config)
    editor.catalog = ScenarioCatalog(user_root=tmp_path)
    destination = editor.save_scenario(tmp_path / "own_scenario.json")
    restored = ScenarioConfig.load(destination)
    assert restored.map_settings["kind"] == "iberia"
    assert restored.origin_latitude == pytest.approx(37.583333333, abs=1e-7)
    assert restored.vessels[-1].waypoints[0]["east"] == 1500
    with pytest.raises(FileExistsError):
        editor.save_scenario(destination)
    own_file = editor.catalog.ensure_directory('own') / 'another.json'
    ScenarioConfig(name='Existing own scenario').save(own_file)
    unchanged = own_file.read_bytes()
    with pytest.raises(FileExistsError):
        editor.save_scenario(own_file)
    assert own_file.read_bytes() == unchanged
    assert editor.save_scenario(own_file, overwrite=True) == own_file.resolve()
    assert ScenarioConfig.load(own_file).to_dict() == restored.to_dict()
    editor.new_scenario()
    editor.open_scenario(destination)
    assert editor.get_configuration().to_dict() == restored.to_dict()


def test_route_table_invalid_value_blocks_execution(editor):
    editor.add_waypoint()
    editor.route_table.item(0, 1).setText("abc")
    with pytest.raises(ValueError):
        editor.get_configuration()
    editor.route_table.item(0, 1).setText("1200")
    assert editor.get_configuration().vessels[0].waypoints[0]["east"] == 1200


def test_language_change_relabels_editor_and_opens_current_help(editor, qtbot):
    original = language()
    try:
        set_language("es_ES")
        assert editor.tabs.tabText(editor.page_index("Sensors")) == "Sensores"
        help_view = HelpDialog()
        qtbot.addWidget(help_view)
        assert "clasificación" in help_view.browser.toPlainText()
        assert "Consola" in help_view.browser.toPlainText()
        help_view.close()
        set_language("en_GB")
        assert editor.tabs.tabText(editor.page_index("Sensors")) == "Sensors"
        help_view = HelpDialog()
        qtbot.addWidget(help_view)
        assert "classification" in help_view.browser.toPlainText()
        assert "Console" in help_view.browser.toPlainText()
        help_view.close()
    finally:
        set_language(original)


def test_editor_map_signal_can_be_wired_without_track_identifiers(editor, qtbot):
    sensor = editor._selected_sensor()
    with qtbot.waitSignal(editor.map_mode_requested) as mode:
        editor.request_placement("sensor")
    assert mode.args == ["place_sensor"]
    with qtbot.waitSignal(editor.config_changed) as changed:
        editor.handle_map_click(50, 60)
    assert isinstance(changed.args[0], ScenarioConfig)
    assert changed.args[0].sensors[0].source_id == sensor.source_id


def test_full_unsigned_seed_range_is_preserved(editor):
    config = ScenarioConfig(seed=2**32 - 1)
    editor.set_configuration(config)
    editor.duration.setValue(90)
    assert editor.get_configuration().seed == 2**32 - 1


def test_graphic_selection_updates_the_object_without_changing_the_editor_page(editor):
    editor.add_waypoint()
    vessel = editor.get_configuration().vessels[0]
    editor.select_object("waypoint", f"{vessel.truth_id}:0")
    assert editor.tabs.currentIndex() == 0
    assert editor.route_table.currentRow() == 0
    editor.select_object("sensor", editor.get_configuration().sensors[0].source_id)
    assert editor.tabs.currentIndex() == 0


def test_unit_switches_and_unrelated_edits_preserve_exact_si(editor, qtbot):
    config = ScenarioConfig()
    config.sensors[0].east = 1234.567891234
    config.sensors[0].range_std_m = 9.876543210123
    config.vessels[0].initial_state = [1234.567891234, 3.456789123, -765.432109876, 1.234567891]
    config.vessels[0].waypoints = [{"east": 2345.67891234, "north": 654.32109876, "speed": 2.123456789}]
    editor.set_configuration(config)
    changes = []
    editor.config_changed.connect(changes.append)
    original = editor.get_configuration().to_dict()
    for distance, speed in (("NM", "kt"), ("km", "m/s"), ("m", "kt"), ("NM", "kt")):
        editor.set_presentation({"distance_unit": distance, "speed_unit": speed})
        assert editor.get_configuration().to_dict() == original
    assert not changes
    editor.sensor_fields["period"].setValue(7)
    editor.vessel_mmsi.setText("224999999")
    editor.vessel_mmsi.editingFinished.emit()
    editor.route_end.setCurrentIndex(editor.route_end.findData("repeat"))
    updated = editor.get_configuration()
    assert updated.sensors[0].east == config.sensors[0].east
    assert updated.sensors[0].range_std_m == config.sensors[0].range_std_m
    assert updated.vessels[0].initial_state == config.vessels[0].initial_state
    assert updated.vessels[0].waypoints == config.vessels[0].waypoints
    editor.vessel_speed.setValue(10)
    assert math.hypot(*updated.vessels[0].initial_state[1::2]) != 10
    assert math.hypot(*editor.get_configuration().vessels[0].initial_state[1::2]) == pytest.approx(10 * 1852 / 3600)


def test_coordinate_entry_validates_and_changes_only_selected_position(editor):
    choice, field = editor.sensor_position
    choice.setCurrentText("ENU")
    field.setText("200 350")
    assert editor.apply_position("sensor")
    sensor = editor.get_configuration().sensors[0]
    assert (sensor.east, sensor.north) == (200, 350)
    before = editor.get_configuration().to_dict()
    choice.setCurrentText("WGS84")
    field.setText("91, 10")
    assert not editor.apply_position("sensor")
    assert editor.get_configuration().to_dict() == before




