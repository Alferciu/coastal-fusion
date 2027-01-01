"""One confirmation gesture and no destructive Delete during pending drawing."""
from PySide6 import QtCore, QtGui
import pytest
from coastal_fusion.map_view import MapWidget


class Click:
    def __init__(self, position):
        self.position = position
        self.accepted = False

    def scenePos(self):
        return self.position

    def button(self):
        return QtCore.Qt.MouseButton.RightButton

    def modifiers(self):
        return QtCore.Qt.KeyboardModifier.NoModifier

    def accept(self):
        self.accepted = True


@pytest.mark.parametrize("mode", ["route_draw", "annotation_line", "annotation_polygon", "annotation_circle"])
def test_short_right_confirms_pending_geometry(qtbot, mode):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget.resize(800, 600)
    widget.show()
    qtbot.waitExposed(widget)
    widget.set_interaction_mode(mode)
    confirmed = []
    signal = widget.route_finish_requested if mode == "route_draw" else widget.annotation_finish_requested
    signal.connect(lambda: confirmed.append(True))
    event = Click(widget.getViewBox().sceneBoundingRect().center())
    widget._scene_clicked(event)
    assert event.accepted and confirmed == [True]


@pytest.mark.parametrize("mode", ["route_draw", "route_freehand", "annotation_circle"])
def test_delete_during_drawing_never_removes_selected_object(qtbot, mode):
    widget = MapWidget()
    qtbot.addWidget(widget)
    widget._editing_enabled = True
    widget._editable_selection = [("vessel", "v1")]
    widget.set_interaction_mode(mode)
    if mode.startswith("annotation_"):
        widget._annotation_preview = {"kind": "circle", "points": [(0, 0)], "cursor": (1, 1), "radius_m": None}
    deleted = []
    widget.editable_delete_requested.connect(deleted.append)
    event = QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Delete,
                           QtCore.Qt.KeyboardModifier.NoModifier)
    widget.keyPressEvent(event)
    assert deleted == []
