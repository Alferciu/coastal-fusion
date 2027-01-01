"""Visible rounding must not change an untouched speed or its SI baseline."""

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.numeric_controls import PrecisionDoubleSpinBox
from coastal_fusion.scenario_editor import ScenarioEditor


@pytest.mark.parametrize("locale,expected", [("en_GB", "58.32 kt"), ("es_ES", "58,32 kt")])
def test_display_is_short_but_unedited_value_survives_interpretation(qtbot, locale, expected):
    box = PrecisionDoubleSpinBox()
    qtbot.addWidget(box)
    box.setLocale(QtCore.QLocale(locale))
    box.setRange(0, 200)
    box.setSuffix(" kt")
    box.setValue(58.315334773)
    assert box.text() == expected
    for _ in range(4):
        box.interpretText()
        assert box.value() == 58.315334773


def test_typing_is_a_deliberate_value_change_and_focus_loss_does_not_round(qtbot):
    host = QtWidgets.QWidget()
    qtbot.addWidget(host)
    layout = QtWidgets.QVBoxLayout(host)
    box = PrecisionDoubleSpinBox()
    box.setLocale(QtCore.QLocale("en_GB"))
    box.setRange(0, 200)
    other = QtWidgets.QLineEdit()
    layout.addWidget(box)
    layout.addWidget(other)
    host.show()
    host.activateWindow()
    box.setValue(58.315334773)
    box.setFocus()
    qtbot.waitUntil(box.hasFocus)
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Tab)
    assert box.value() == 58.315334773
    box.setFocus()
    box.selectAll()
    qtbot.keyClicks(box, "50.25")
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Tab)
    assert box.value() == 50.25
    box.stepUp()
    assert box.value() == 51.25


def test_editor_unit_roundtrips_preserve_initial_velocity_with_short_display(qtbot):
    editor = ScenarioEditor()
    qtbot.addWidget(editor)
    config = editor.configuration
    config.vessels[0].initial_state[1:4:2] = [30, 0]
    editor.set_configuration(config)
    original = editor.configuration.to_dict()
    for speed in ("kt", "m/s", "kt"):
        editor.set_presentation({"speed_unit": speed})
        assert editor.get_configuration().to_dict() == original
        assert len(editor.vessel_speed.cleanText().split(editor.vessel_speed.locale().decimalPoint())[-1]) == 2


def test_deliberately_typed_precision_survives_later_focus_changes(qtbot):
    host = QtWidgets.QWidget()
    qtbot.addWidget(host)
    layout = QtWidgets.QVBoxLayout(host)
    box = PrecisionDoubleSpinBox()
    box.setLocale(QtCore.QLocale("en_GB"))
    box.setRange(0, 200)
    other = QtWidgets.QLineEdit()
    layout.addWidget(box)
    layout.addWidget(other)
    host.show()
    host.activateWindow()
    box.setFocus()
    qtbot.waitUntil(box.hasFocus)
    box.selectAll()
    qtbot.keyClicks(box, "58.315334773")
    qtbot.keyClick(box, QtCore.Qt.Key.Key_Tab)
    qtbot.waitUntil(other.hasFocus)
    assert box.value() == 58.315334773
    assert box.text() == "58.32"
    for _ in range(3):
        box.setFocus()
        qtbot.waitUntil(box.hasFocus)
        qtbot.keyClick(box, QtCore.Qt.Key.Key_Tab)
        qtbot.waitUntil(other.hasFocus)
        box.interpretText()
        assert box.value() == 58.315334773
