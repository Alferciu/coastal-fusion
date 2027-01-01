"""The current editor has one data model and independent selection/navigation."""

import math

from PySide6 import QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.configuration_panel import ConfigurationEditor
from coastal_fusion.numeric_controls import PrecisionDoubleSpinBox
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    qtbot.addWidget(view)
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    return view


def test_named_pages_and_route_visibility_options(editor):
    assert tuple(editor._pages) == ("Scenario", "Vessels", "Sensors", "Routes", "Annotations")
    assert editor.tabs.count() == 5
    assert [editor.route_visibility.itemData(i) for i in range(editor.route_visibility.count())] == ["all", "selected", "none"]


def test_map_selection_does_not_navigate_or_cancel_drawing(editor):
    editor.show_page("Annotations")
    editor.request_annotation("line")
    editor.handle_map_click(0, 0)
    pending = editor._pending_action
    sensor = editor.configuration.sensors[-1]
    editor.select_object("sensor", sensor.source_id)
    assert editor.tabs.currentIndex() == editor.page_index("Annotations")
    assert editor._pending_action == pending
    assert editor._annotation_draft.points == [[0.0, 0.0]]


def test_circle_waits_for_explicit_confirmation(editor):
    before = len(editor.configuration.annotations)
    editor.show_page("Annotations")
    editor.request_annotation("circle")
    editor.handle_map_click(10, 20)
    editor.handle_annotation_cursor(13, 24)
    assert len(editor.configuration.annotations) == before
    # Further left clicks may adjust the preview, but never commit a circle.
    editor.handle_map_click(16, 28)
    assert len(editor.configuration.annotations) == before
    assert editor._annotation_draft.points == [[10.0, 20.0]]
    editor.finish_annotation()
    circle = editor.configuration.annotations[-1]
    assert circle["points"] == [[10.0, 20.0]]
    assert circle["radius_m"] == 10


def test_delete_does_not_remove_objects_during_drawing(editor):
    editor.show_page("Vessels")
    original = len(editor.configuration.vessels)
    editor.request_placement("vessel")
    editor.delete_selected()
    assert len(editor.configuration.vessels) == original


def test_execution_state_locks_initial_data_and_restores_editing(editor):
    original = editor.configuration.to_dict()
    for state in ("running", "paused"):
        editor.set_execution_state(state)
        editor.handle_map_drag("sensor", original["sensors"][0]["node_id"], 999, 888)
        assert editor.configuration.to_dict() == original
        assert editor.isEnabled() and editor.tabs.isEnabled()
        assert editor.scenario_name.isReadOnly()
        assert editor.sensor_list.isEnabled() and editor.vessel_list.isEnabled()
    editor.set_execution_state("finished")
    assert editor.isEnabled()
    with pytest.raises(ValueError):
        editor.set_execution_state("unknown")


def test_readable_numbers_do_not_rewrite_underlying_positions(editor):
    config = ScenarioConfig()
    config.vessels[0].initial_state = [1234.123456789, 2.123456789, 5678.987654321, 1.987654321]
    editor.set_configuration(config)
    original = editor.configuration.to_dict()
    assert not hasattr(editor, "vessel_east")
    assert "east" not in editor.sensor_fields
    assert editor.vessel_position[1].property("positionSI") == (1234.123456789, 5678.987654321)
    for distance in ("NM", "km", "m"):
        editor.set_presentation({"distance_unit": distance})
        assert editor.get_configuration().to_dict() == original
    assert math.isclose(editor.configuration.vessels[0].initial_state[0], 1234.123456789)


def test_presentation_preserves_configuration_and_fusion_control_updates_it(qtbot):
    panel = ConfigurationEditor()
    qtbot.addWidget(panel)
    original = panel.configuration().to_dict()
    panel.set_presentation({"distance_unit": "NM"})
    assert panel.configuration().to_dict() == original
    panel.fusion_spin.setValue(2.5)
    assert panel.configuration().fusion_period == 2.5


def test_new_scenario_is_an_empty_geographic_draft(editor):
    previous_origin = editor._origin()
    config = editor.new_scenario()
    assert not config.vessels and not config.sensors
    assert config.map_settings == {"kind": "iberia"}
    assert not editor.origin_confirmed
    assert editor._origin() == previous_origin  # Empty-map transform, not a selected scenario origin.
    editor.confirm_origin(37.6, -.98)
    assert editor.origin_confirmed
    assert (editor.configuration.origin_latitude, editor.configuration.origin_longitude) == (37.6, -.98)


def test_route_controls_follow_the_active_draft_without_a_second_edit_path(editor):
    editor.show_page("Routes")
    assert editor.route_confirmation.isHidden()
    assert editor.route_simplification.isHidden()
    editor.begin_route_drawing()
    assert not editor.route_confirmation.isHidden()
    assert not editor.route_confirm.isEnabled()
    assert not editor.route_add.isEnabled() and not editor.route_table.isEnabled()
    original = editor.configuration.to_dict()
    editor.add_waypoint(30, 40)
    assert editor.configuration.to_dict() == original
    editor.handle_map_click(10, 20)
    assert editor.route_confirm.isEnabled()
    editor.cancel_route_preview()
    assert editor.route_confirmation.isHidden() and editor.route_table.isEnabled()
    editor.route_draw_mode.setCurrentIndex(editor.route_draw_mode.findData("freehand"))
    assert not editor.route_simplification.isHidden()
