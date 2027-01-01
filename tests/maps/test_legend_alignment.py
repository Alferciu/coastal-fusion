"""Aligned legend cells and compact prediction rings are presentation only."""
from copy import deepcopy
from dataclasses import replace
import math

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.i18n import set_language, tr
from coastal_fusion.map_view import (
    PREDICTION_INNER_SCALE, TRACK_PREDICTION, TRACK_GREEN, _MapLegend,
)
from tests.maps.test_map_view import experiment, map_widget, track


@pytest.mark.parametrize("language", ["es_ES", "en_GB"])
@pytest.mark.parametrize("pixels", [9, 11, 13])
@pytest.mark.parametrize("width", [110, 160, 210, 300, 430])
def test_legend_cells_wrap_align_and_never_overlap(map_widget, language, pixels, width):
    set_language(language, persist=False)
    map_widget.set_track_status_policy()
    map_widget._refresh_legend()
    legend = map_widget._legend
    legend.setStyleSheet(f"font-size: {pixels}px;")
    legend.ensurePolished()
    legend.setMaximumWidth(width)
    cells, height = legend._grid_cells()
    assert height > 0
    entries = [cell for cell in cells if cell["style"] is not None]
    assert entries
    # A cell has one symbol column and a shared text column, even after wrap.
    cell_widths = {round(cell["rect"].width(), 6) for cell in entries}
    assert len(cell_widths) == 1
    for index, cell in enumerate(cells):
        rect = cell["rect"]
        assert rect.left() >= 5 and rect.right() <= width-5+.0001
        assert rect.top() >= 5 and rect.bottom() <= height
        font = legend.font()
        font.setBold(cell["style"] is None)
        metrics = QtGui.QFontMetrics(font)
        text_width = rect.width() - (24 if cell["style"] else 0)
        assert all(metrics.horizontalAdvance(line) <= text_width+.0001 for line in cell["lines"])
        assert rect.height() >= len(cell["lines"])*metrics.height()
        assert all(not rect.intersects(other["rect"]) for other in cells[index+1:])
    x_positions = sorted({round(cell["rect"].left(), 6) for cell in entries})
    if len(x_positions) > 1:
        assert all(right-left == pytest.approx(next(iter(cell_widths)))
                   for left, right in zip(x_positions, x_positions[1:]))
    lost = next(cell["rect"] for cell in entries if cell["text"] == tr("LOST"))
    drop = next(cell["rect"] for cell in entries if cell["text"] == tr("DROP"))
    if len(x_positions) > 1:
        assert lost.top() == drop.top() and drop.left() >= lost.right()
    else:
        assert drop.top() >= lost.bottom() and drop.left() == lost.left()


@pytest.mark.parametrize("width,height", [(700, 100), (125, 300), (140, 90), (428, 190), (273, 260)])
def test_compact_map_opens_uncropped_legend_without_changing_preference(map_widget, qtbot, width, height):
    map_widget.set_track_status_policy()
    map_widget.resize(width, height)
    qtbot.waitUntil(map_widget._legend.isHidden)
    button = map_widget._legend_button
    auto_fit = map_widget._auto_fit_button
    assert button.isVisible() and button.isChecked()
    assert auto_fit.text() == "A" and auto_fit.isVisible()
    assert auto_fit.geometry().right() < button.geometry().left()
    assert map_widget.rect().contains(button.geometry()) and map_widget.rect().contains(auto_fit.geometry())
    clicked = []
    map_widget.map_clicked.connect(lambda *point: clicked.append(point))
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    popup = map_widget._legend_popup
    qtbot.waitUntil(popup.isVisible)
    legend = map_widget._legend_popup_view
    assert legend._groups == map_widget._legend._groups
    cells, content_height = legend._grid_cells()
    assert cells and content_height <= legend.height()
    assert not legend.findChildren(QtWidgets.QScrollBar)
    assert button.isChecked() and map_widget.preferences["show_legend"]
    assert not clicked
    qtbot.keyClick(popup, QtCore.Qt.Key.Key_Escape)
    qtbot.waitUntil(popup.isHidden)
    map_widget.resize(700, 500)
    qtbot.waitUntil(map_widget._legend.isVisible)
    assert button.isChecked()


@pytest.mark.parametrize("selected", [False, True])
def test_prediction_outer_diameter_matches_normal_track_even_with_unequal_axis_scales(map_widget, selected):
    config, result = experiment()
    ordinary = track()
    result.snapshots[1] = replace(result.snapshots[1], tracks=(ordinary,))
    if selected:
        map_widget.selected_track = ordinary.number
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    normal = map_widget._point_batches["confirmed"][0]
    normal_pen = map_widget.items_by_layer["confirmed"][0].points()[0].pen()
    prediction = replace(ordinary, predicted=True)
    result.snapshots[1] = replace(result.snapshots[1], tracks=(prediction,))
    before = deepcopy(result.to_dict())
    view = map_widget.getViewBox()
    view.setAspectLocked(False)
    map_widget.setRange(xRange=(-1000, 3000), yRange=(-10000, 20000), padding=0)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    point = map_widget._point_batches["predictions"][0]
    assert point[3] == pytest.approx(normal[3]*PREDICTION_INNER_SCALE)
    assert not point[6] and point[4] == QtGui.QColor(TRACK_PREDICTION).rgba()
    ring = map_widget.items_by_layer["prediction_state"][0]
    assert ring.pen().widthF() == normal_pen.widthF()
    starts = [ring.path().elementAt(index) for index in range(ring.path().elementCount())
              if ring.path().elementAt(index).isMoveTo()]
    assert len(starts) == 4
    for index, start in enumerate(starts):
        next_start = starts[(index + 1) % 4]
        assert (next_start.x, next_start.y) == pytest.approx((start.y, -start.x), abs=.003)
    for x_range, y_range in (((-1000, 3000), (-10000, 20000)), ((750, 1250), (200, 710))):
        map_widget.setRange(xRange=x_range, yRange=y_range, padding=0)
        center_scene = view.mapViewToScene(QtCore.QPointF(*point[:2]))
        transform = ring.deviceTransform(map_widget.viewportTransform())
        box = transform.map(ring.path()).boundingRect()
        center = map_widget.viewportTransform().map(center_scene)
        assert (box.center().x(), box.center().y()) == pytest.approx((center.x(), center.y()), abs=.001)
        assert (box.width(), box.height()) == pytest.approx((normal[3], normal[3]), abs=.001)
    assert result.to_dict() == before


def test_prediction_legend_is_hollow_and_uses_the_normal_circle_extent(qtbot, tmp_path):
    legend = _MapLegend()
    legend.setStyleSheet("font-size: 11px;")
    legend.setMaximumSize(300, 400)
    legend.set_entries([("Tracks", [("o", TRACK_GREEN, True, "Confirmed"),
                                    ("prediction", TRACK_PREDICTION, False, "Prediction")])])
    legend.resize(legend.sizeHint())
    qtbot.addWidget(legend)
    legend.show()
    qtbot.waitExposed(legend)
    image = legend.grab().toImage()
    image.save(str(tmp_path / "prediction-legend.png"))
    cells, _ = legend._grid_cells()
    scale = image.devicePixelRatio()
    extents = []
    for cell in [cell for cell in cells if cell["style"]]:
        # QWidget geometry is logical; a Windows grab contains device pixels.
        center = QtCore.QPointF((cell["rect"].left()+8)*scale,
                               (cell["rect"].top()+legend.fontMetrics().height()/2)*scale)
        pixels = []
        radius = math.ceil(9*scale)
        for x in range(round(center.x())-radius, round(center.x())+radius+1):
            for y in range(round(center.y())-radius, round(center.y())+radius+1):
                color = image.pixelColor(x, y)
                if cell["text"] == "Prediction":
                    visible = color.blue()-color.red() > 15 and color.red()-color.green() > 6
                else:
                    visible = color.green()-color.red() > 30 and color.green()-color.blue() > 10
                if visible:
                    pixels.append((x, y))
        assert pixels, (cell["text"], image.size(), image.devicePixelRatio(), center,
                        image.pixelColor(round(center.x()), round(center.y())).name())
        extents.append((max(x for x, _ in pixels)-min(x for x, _ in pixels)+1,
                        max(y for _, y in pixels)-min(y for _, y in pixels)+1))
        center_color = image.pixelColor(round(center.x()), round(center.y()))
        if cell["text"] == "Prediction":
            assert center_color == image.pixelColor(0, 0)
        else:
            assert center_color == QtGui.QColor(TRACK_GREEN)
    tolerance = math.ceil(scale)  # At most one logical pixel of antialiasing.
    assert extents[1][0] <= extents[0][0]+tolerance and extents[1][1] <= extents[0][1]+tolerance
    assert extents[1][0] >= extents[0][0]-tolerance and extents[1][1] >= extents[0][1]-tolerance
