"""Advanced numeric input converts presentation units without altering SI data."""

from PySide6 import QtCore, QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.configuration_panel import ConfigurationEditor


def test_advanced_unit_changes_do_not_emit_or_round_underlying_values(qtbot):
    view = ConfigurationEditor()
    qtbot.addWidget(view)
    config = ScenarioConfig()
    config.sensors[0].range_std_m = 9.876543210123
    view.set_configuration(config)
    changes = []
    view.configuration_changed.connect(changes.append)
    original = view.configuration().to_dict()
    for unit in ("m", "NM", "km", "NM"):
        view.set_presentation({"distance_unit": unit})
        assert view.configuration().to_dict() == original
    assert not changes
    view.gospa_cutoff_spin.setValue(0.01)
    assert view.configuration().sensors[0].range_std_m == config.sensors[0].range_std_m
    assert view.configuration().metrics.cutoff == pytest.approx(18.52)
    label = view.form.labelForField(view.gospa_cutoff_spin)
    assert "NM" in label.text()


def test_new_advanced_panel_is_generic_and_hides_presets(qtbot):
    view = ConfigurationEditor()
    qtbot.addWidget(view)
    assert [sensor.name for sensor in view.configuration().sensors] == ["Radar", "AIS", "EOIR"]
    assert not hasattr(view, "scenario_combo")
