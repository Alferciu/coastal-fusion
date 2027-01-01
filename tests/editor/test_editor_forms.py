"""Editor forms stay readable, use one physical position and share annotation logic."""

from copy import deepcopy

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.annotation_tools import AnnotationDraft
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.configuration_panel import ConfigurationEditor
from coastal_fusion.desktop_controls import default_presentation, load_presentation, save_presentation
from coastal_fusion.map_view import MapWidget
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    qtbot.addWidget(view)
    view.resize(650, 850)
    view.show()
    return view


@pytest.mark.parametrize("state", ["running", "paused"])
def test_all_pages_and_lists_are_readable_while_values_are_locked(editor, qtbot, state):
    original = editor.configuration.to_dict()
    help_before = editor.sensor_fields["max_range_m"].toolTip()
    editor.set_execution_state(state)
    for index in range(editor.tabs.count()):
        editor.tabs.setCurrentIndex(index)
        assert editor.tabs.currentIndex() == index
        assert editor.tabs.widget(index).isEnabled()
    assert editor.sensor_list.isEnabled() and editor.vessel_list.isEnabled()
    editor.sensor_list.setCurrentRow(editor.sensor_list.count()-1)
    assert editor.sensor_position[1].text()
    assert editor.sensor_fields["max_range_m"].isReadOnly()
    assert help_before in editor.sensor_fields["max_range_m"].toolTip()
    assert editor.sensor_fields["max_range_m"].toolTip() != help_before
    assert editor.vessel_speed.isReadOnly()
    editor.add_vessel()
    editor.handle_map_drag("sensor", original["sensors"][0]["node_id"], 111, 222)
    assert editor.configuration.to_dict() == original
    editor.set_execution_state("finished")
    assert not editor.vessel_speed.isReadOnly()
    assert not editor.sensor_position[1].isReadOnly()
    assert editor.sensor_fields["max_range_m"].toolTip() == help_before


def test_advanced_pages_remain_readable_without_changing_model(qtbot):
    panel = ConfigurationEditor()
    qtbot.addWidget(panel)
    original = panel.configuration().to_dict()
    panel.set_editing_enabled(False)
    for index in range(panel.tabs.count()):
        panel.tabs.setCurrentIndex(index)
        assert panel.tabs.currentIndex() == index and panel.tabs.widget(index).isEnabled()
    assert panel.json_editor.isReadOnly() and panel.fusion_spin.isReadOnly()
    panel.fusion_spin.setValue(99)
    assert panel.configuration().to_dict() == original
    panel.set_editing_enabled(True)
    assert not panel.fusion_spin.isReadOnly() and not panel.json_editor.isReadOnly()


def test_seed_has_no_grouping_in_spanish_and_does_not_move_objects(editor):
    original = deepcopy(editor.configuration.to_dict())
    spanish = QtCore.QLocale("es_ES")
    # The seed's explicit locale must omit group separators independently of OS locale.
    assert editor.seed.locale().numberOptions() & QtCore.QLocale.NumberOption.OmitGroupSeparator
    editor.seed.setValue(1234567890)
    assert editor.seed.cleanText() == "1234567890"
    changed = editor.configuration.to_dict()
    assert changed["seed"] == 1234567890
    assert changed["vessels"] == original["vessels"]
    assert changed["sensors"] == original["sensors"]


def test_position_has_one_editor_and_format_changes_do_not_move_objects(editor):
    original = editor.configuration.to_dict()
    assert not hasattr(editor, "vessel_east") and not hasattr(editor, "vessel_north")
    assert "east" not in editor.sensor_fields and "north" not in editor.sensor_fields
    for kind in ("sensor", "vessel"):
        choice, field = getattr(editor, f"{kind}_position")
        assert [choice.itemText(i) for i in range(choice.count())] == ["WGS84", "UTM", "ENU"]
        for format_name in ("UTM", "ENU", "WGS84"):
            choice.setCurrentText(format_name)
            assert field.text()
            if format_name == "ENU":
                config = editor.configuration
                assert "WGS84" in field.toolTip()
                assert f"{config.origin_latitude:.7f}".replace(".", ",") in field.toolTip()
                assert f"{config.origin_longitude:.7f}".replace(".", ",") in field.toolTip()
                assert f"{config.origin_height:g} m".replace(".", ",") in field.toolTip()
                assert editor._presentation["distance_unit"] in field.toolTip()
            assert editor.configuration.to_dict() == original


def test_ais_receiver_has_one_experimental_interval_control(editor):
    index = next(index for index, sensor in enumerate(editor.configuration.sensors) if sensor.kind == "ais")
    editor.sensor_list.setCurrentRow(index)
    editor.sensor_fields["period"].setValue(7.25)
    assert editor.configuration.sensors[index].period == 7.25
    assert "experimental" in editor._sensor_labels["period"].text().lower()


def test_creation_uses_geographic_preference_and_exact_zero_speed(qtbot):
    dialog = VesselCreationDialog(default_presentation(), origin=(37.6, -.98, 0))
    qtbot.addWidget(dialog)
    assert dialog.coordinate_format.currentText() == "WGS84"
    assert dialog.east.isHidden() and dialog.north.isHidden()
    dialog.heading.setValue(123)
    dialog.set_map_position(1234.56789, 678.912345, show_form=False)
    vessel = dialog.vessel_configuration()
    assert vessel.process_noise == 0
    assert vessel.initial_state == [1234.56789, 0.0, 678.912345, 0.0]
    dialog.coordinate_format.setCurrentText("ENU")
    for field in (dialog.east, dialog.north):
        assert "WGS84 37,6000000°" in field.toolTip()
        assert "-0,9800000°" in field.toolTip()
        assert "0 m" in field.toolTip() and "NM" in field.toolTip()
    assert dialog.vessel_configuration().initial_state == vessel.initial_state


def test_coverage_exists_before_selection_and_updates_geometry(qtbot):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.set_editing_enabled(True)
    config = ScenarioConfig()
    widget.update_scene(None, None, config)
    polygons = [item for item in widget.items_by_layer["coverage"] if isinstance(item, QtWidgets.QGraphicsPathItem)]
    assert len(polygons) == len(config.sensors)
    assert all(item.brush().color().alpha() == 0 for item in polygons)
    curves = [item for item in widget.items_by_layer["coverage"] if hasattr(item, "opts")]
    assert curves and all(item.opts["pen"].style() == QtCore.Qt.PenStyle.DashLine for item in curves)
    source = config.sensors[0]
    before = polygons[0].path().boundingRect()
    source.max_range_m *= 2
    widget.update_scene(None, None, config)
    polygons = [item for item in widget.items_by_layer["coverage"] if isinstance(item, QtWidgets.QGraphicsPathItem)]
    assert any(item.path().boundingRect() != before for item in polygons)
    widget.set_editable_selection([("sensor", source.source_id)])
    assert any(item.brush().color().alpha() > 0 for item in polygons)


def test_legend_toggle_works_with_cached_background_and_persists(qtbot):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.show()
    widget.update_scene(None, None, ScenarioConfig())
    signature = widget._background_signature
    widget.set_preferences({"show_legend": False})
    assert widget._legend.isHidden() and widget._background_signature == signature
    preferences = default_presentation()
    preferences["show_legend"] = False
    save_presentation(preferences)
    assert load_presentation()["show_legend"] is False
    widget.set_preferences({"show_legend": True})
    assert not widget._legend.isHidden()


@pytest.mark.parametrize("kind,points,cursor", [
    ("point", [(1, 2)], None), ("line", [(1, 2), (3, 4)], None),
    ("polygon", [(1, 2), (3, 4), (5, 2)], None), ("circle", [(1, 2)], (4, 6)),
])
def test_shared_draft_produces_visual_annotations_without_mutating_config(qtbot, kind, points, cursor):
    draft = AnnotationDraft()
    draft.start(kind)
    for point in points:
        draft.add(*point)
    if cursor:
        draft.move(*cursor)
    preview = draft.preview()
    widget = MapWidget()
    qtbot.addWidget(widget)
    config = ScenarioConfig()
    original = config.to_dict()
    widget.set_editing_enabled(False)
    widget.update_scene(None, None, config)
    widget.set_annotation_preview(**preview)
    annotation = draft.finish("Visual only")
    widget.set_visual_annotations([annotation])
    widget.clear_annotation_preview()
    assert widget.items_by_layer["annotations"]
    assert config.to_dict() == original and not draft.active
    if kind == "circle":
        assert annotation["radius_m"] == 5
    widget.set_selected_annotation(annotation["id"])
    deleted = []
    widget.annotation_delete_requested.connect(deleted.append)
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Delete, QtCore.Qt.KeyboardModifier.NoModifier)
    widget.keyPressEvent(event)
    assert deleted == [annotation["id"]]


def test_shared_draft_rejects_incomplete_geometry_and_cancels():
    draft = AnnotationDraft()
    draft.start("polygon")
    draft.add(1, 2)
    with pytest.raises(ValueError):
        draft.finish()
    assert draft.active
    draft.cancel()
    assert draft.preview() is None
