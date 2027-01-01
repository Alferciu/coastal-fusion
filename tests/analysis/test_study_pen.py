"""Style edits are scoped by stable series key and committed only on accept."""
from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.study_drawing import curve_style
from coastal_fusion.study_models import CurveStyle, Series
from coastal_fusion.study_pen import CurveDialog, edit_curves


@pytest.fixture
def curves():
    return tuple(Series(f"run-{i}", f"TR{i % 2:03}", "s", (1.,), (5.,), group=f"group-{i % 3}")
                 for i in range(90))


def test_bulk_edits_change_only_the_touched_property(qtbot, curves):
    styles = {"run-3": CurveStyle("#123456", 2., "dot", "square", 4., .85),
              "run-4": CurveStyle("#654321"), "former": CurveStyle("#2499ff")}
    dialog = CurveDialog(None, "en_GB", curves, styles, "run-3")
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.selector.selected == {"run-3"}
    assert dialog.numbers["opacity"].value() == 85.
    dialog.selector.group.setCurrentText("group-0")
    dialog.selector.mark_results.click()
    assert len(dialog.selector.selected) == 30
    assert dialog.combos["marker"].currentText() == "Mixed"
    assert dialog.numbers["width"].text() == "Mixed"
    dialog.numbers["width"].setValue(3.5)
    assert dialog.working["run-3"] == replace(styles["run-3"], width=3.5)
    assert dialog.working["run-4"] == styles["run-4"]
    assert "run-1" not in dialog.working
    # Explicit width must not overwrite adaptive opacity for dense groups.
    auto = curve_style(curves[0], 0, len(curves))
    changed = curve_style(curves[0], 0, len(curves), dialog.working["run-0"])
    assert changed == replace(auto, width=3.5)
    dialog.selector.search.setText("TR001")
    dialog.selector.clear_results.click()
    dialog.restore.click()
    assert "run-0" not in dialog.working and "run-6" not in dialog.working
    assert dialog.working["run-3"] == replace(styles["run-3"], width=3.5)
    assert dialog.working["former"] == styles["former"]
    assert styles["run-3"].width == 2.


@pytest.mark.parametrize("accept", [False, True])
def test_editor_transaction_and_custom_colour(qtbot, curves, accept, monkeypatch):
    styles = {"run-4": CurveStyle("#123456")}
    monkeypatch.setattr(QtWidgets.QColorDialog, "getColor", lambda *args: QtGui.QColor("#019bca"))

    def edit():
        dialog = QtWidgets.QApplication.activeModalWidget()
        dialog.color.click()
        dialog.numbers["opacity"].setValue(67)
        dialog.numbers["size"].setValue(8)
        for field, value in (("marker", "triangle"), ("line", "dashdot")):
            combo = dialog.combos[field]
            combo.setCurrentIndex(combo.findData(value))
        if accept:
            dialog.accept()
        else:
            dialog.reject()

    QtCore.QTimer.singleShot(0, edit)
    result = edit_curves(None, "es", curves, styles, "run-29")
    assert styles == {"run-4": CurveStyle("#123456")}
    if accept:
        assert result == {**styles, "run-29": CurveStyle("#019bca", 0., "dashdot", "triangle", 8., .67)}
    else:
        assert result is None


@pytest.mark.parametrize("kind", ["band", "ci", "event"])
def test_event_and_interval_controls(qtbot, kind):
    series = (Series("expiry", "Caducidad", "", (), (), kind),)
    dialog = CurveDialog(None, "es_ES", series, {})
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.combos["line"].isEnabled() == (kind != "event")
    assert dialog.combos["marker"].isEnabled() == (kind == "event")
    combo = dialog.combos["marker" if kind == "event" else "line"]
    combo.setCurrentIndex(combo.findData("ring" if kind == "event" else "dash"))
    assert "expiry" in dialog.working
    assert not dialog.grab().isNull()
    dialog.selector.none_button.click()
    assert not dialog.controls.isEnabled()
    dialog.selector.all_button.click()
    dialog.restore.click()
    assert not dialog.working
