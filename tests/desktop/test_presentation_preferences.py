"""Only current ordinary preferences persist; technical defaults remain fixed."""

import json

from coastal_fusion.desktop_controls import (
    PresentationDialog, default_presentation, load_presentation, save_presentation,
)
from coastal_fusion import i18n
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog
from PySide6 import QtWidgets


def test_current_preferences_round_trip_without_persisting_technical_overrides():
    values = default_presentation()
    values.update(coordinate_format="UTM", vector_seconds=90.0)
    save_presentation(values)
    loaded = load_presentation()
    assert loaded["geographic_background"] == "iberia"
    assert loaded["coordinate_format"] == "UTM"
    assert loaded["vector_seconds"] == 60.0
    stored = json.loads(i18n.settings().value("presentationCurrent"))
    assert stored["format"] == 1 and stored["values"]["coordinate_format"] == "UTM"
    assert "vector_seconds" not in stored["values"]
    assert values["vector_seconds"] == 90.0


def test_unknown_coordinate_preference_starts_in_wgs84_without_moving_objects(qtbot, tmp_path):
    from coastal_fusion.product_window import ProductWindow

    unknown = {"coordinate_format": "UNKNOWN_GRID", "distance_unit": "km", "show_legend": False}
    i18n.settings().setValue("presentationCurrent", json.dumps({"format": 1, "values": unknown}))
    window = ProductWindow(recording_directory=tmp_path / "records", reception_port=0)
    qtbot.addWidget(window)
    assert window.preferences["coordinate_format"] == "WGS84"
    assert window.preferences["distance_unit"] == "km"
    assert not window.preferences["show_legend"]
    original = window.editor.configuration.to_dict()
    window.apply_preferences(dict(window.preferences, coordinate_format="ENU"))
    window.apply_preferences(dict(window.preferences, **unknown))
    for canvas in (window.console_map, window.sim_map, window.analysis.map):
        assert canvas.preferences["coordinate_format"] == "WGS84"
    for choice, _ in (window.editor.sensor_position, window.editor.vessel_position):
        assert choice.currentText() == "WGS84"
    assert window.editor.configuration.to_dict() == original
    assert load_presentation()["coordinate_format"] == "WGS84"
    window.close()


def test_presentation_dialog_omits_retired_map_and_technical_selectors(qtbot):
    values = default_presentation()
    dialog = PresentationDialog(values)
    qtbot.addWidget(dialog)
    assert not hasattr(dialog, "geographic_background")
    assert not hasattr(dialog, "eoir_history")
    assert dialog.preferences["geographic_background"] == "iberia"
    formats = dialog.coordinate_formats
    assert [formats.itemData(i) for i in range(formats.count())] == ["WGS84", "UTM", "ENU"]


def test_presentation_dialog_remembers_trajectory_detail(qtbot):
    dialog = PresentationDialog(load_presentation())
    qtbot.addWidget(dialog)
    dialog.changed.connect(save_presentation)
    slider = dialog.track_history_interval
    assert slider.accessibleName() == "Detalle de trayectoria"
    assert (slider.minimum(), slider.maximum(), slider.value()) == (1, 10, 1)
    slider.setValue(6)
    assert dialog.track_history_value.text() == "6 s"
    reopened = PresentationDialog(load_presentation())
    qtbot.addWidget(reopened)
    assert reopened.track_history_interval.value() == 6


def test_vessel_form_cancel_button_uses_the_selected_spanish_language(qtbot):
    dialog = VesselCreationDialog(default_presentation())
    qtbot.addWidget(dialog)
    assert dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).text() == "Cancelar"
