"""Local coordinate selector must preserve physical position and precise ENU input."""
import pytest
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.vessel_creation_dialog import VesselCreationDialog


def test_creation_form_switches_all_formats_without_moving_vessel(qtbot):
    form = VesselCreationDialog({"distance_unit": "NM"}, origin=(36.72, -4.42, 0))
    qtbot.addWidget(form)
    form.display_name.setText('Small boat')
    set_language('en_GB', persist=False)
    assert form.windowTitle() == 'Create simulated vessel'
    assert form.vessel_class.currentText() == 'Small boat'
    set_language('es_ES', persist=False)
    assert form.windowTitle() == tr('Create simulated vessel')
    assert form.vessel_class.currentText() == tr('Small boat')
    assert form.display_name.text() == 'Small boat'
    expected = (1234.567891, -987.654321)
    form.set_map_position(*expected, show_form=False)
    choice = form.coordinate_format
    assert [choice.itemText(i) for i in range(choice.count())] == ["WGS84", "UTM", "ENU"]
    for value in ("WGS84", "UTM", "ENU"):
        form.coordinate_format.setCurrentText(value)
        state = form.vessel_configuration().initial_state
        assert (state[0], state[2]) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("invalid", ["not a position", "15TWG0000049776"])
def test_invalid_geographic_input_does_not_create_vessel_or_lose_form(qtbot, invalid):
    form = VesselCreationDialog({"coordinate_format": "UNKNOWN_GRID"}, origin=(36.72, -4.42, 0))
    qtbot.addWidget(form)
    assert form.coordinate_format.currentText() == "WGS84"
    form.geographic_position.setText(invalid)
    submitted = []
    form.vessel_submitted.connect(submitted.append)
    form._submit()
    assert not submitted
    assert form.error_label.text()
    form.coordinate_format.setCurrentText("ENU")
    assert form.coordinate_format.currentText() == "WGS84"
