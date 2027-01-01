"""Changes made with the publication controls must survive the native recipe round trip."""
from dataclasses import replace

from PySide6 import QtCore as C, QtWidgets as W
import pytest

from coastal_fusion.figure_models import Figure
from coastal_fusion.rc_figure_options import FigureOptions
from coastal_fusion.study_pen import CurveDialog
from tests.analysis.test_campaign_panels import batch, fonts, panel
from tests.analysis.test_rc_figure import page


def test_active_axes_and_physical_settings_roundtrip(page, batch, tmp_path):
    editor, finish = page
    tile = replace(panel(batch, "time"), x_group="timeline")
    second = replace(tile, title="Other", y_group="shared")
    editor.set_document(Figure((tile, second), columns=2, width=260, height=135, formats=("pdf", "csv")))
    finish()
    editor.groups["axes"].header.click()
    assert editor.advanced.isVisible() and editor.advanced.isEnabled()
    edited = []

    def adjust():
        dialog = W.QApplication.activeModalWidget()
        assert isinstance(dialog, FigureOptions)
        for key, text in dict(start="0,5", end="3.5", low="0", high="120", y_group="shared",
                              x_label="Tiempo de publicación", y_label="Error", ticks="15",
                              widths="1,2 1", margin="2,5", gap="2", palette="#1C567F",
                              line_width="1.05", marker_size="3.2").items():
            dialog.fields[key].setText(text)
        dialog.accept()
        edited.append(dialog.error.text())
        if dialog.isVisible():
            dialog.reject()

    C.QTimer.singleShot(0, adjust)
    editor.advanced.click()
    finish()
    assert edited == [""]
    f = editor.figure
    assert (f.widths, f.margin, f.gap, f.style.ticks) == ((1.2, 1.), 2.5, 2., 15)
    assert (f.style.palette, f.style.line_width, f.style.marker_size) == (("#1C567F",), 1.05, 3.2)
    assert all(t.window == (.5, 3.5) and t.panel.style.y_range == (0., 120.) for t in f.tiles)
    assert f.tiles[0].panel.style.x_label == "Tiempo de publicación"
    assert f.tiles[1].panel.style.x_label == ""
    assert f.tiles[0].panel.query == tile.panel.query
    assert editor.export_to(tmp_path, "axes"), editor.status.value
    finish()
    assert {p.suffix for p in editor.last_files} == {".pdf", ".json", ".csv"}
    editor.restore(tmp_path/"axes.json")
    finish()
    assert editor.figure == f
    dialog = FigureOptions(editor)
    dialog.auto.click()
    dialog.fit.click()
    reset = dialog.settings()
    assert all(t.panel.style.y_range is None and t.window == tile.window for t in reset.tiles)
    dialog.reject()
    assert editor.figure == f


def test_invalid_layout_and_incompatible_groups_are_transactional(page, batch):
    editor, finish = page
    tile = panel(batch, "time")
    other = replace(panel(batch, "dot", horizontal=True), y_group="contrast")
    editor.set_document(Figure((tile, other), width=250, height=150, columns=2))
    finish()
    original = editor.figure
    dialog = FigureOptions(editor)
    for key, value in (("low", "2"), ("start", "nan"), ("high", "0"), ("ticks", "1"),
                       ("widths", "1"), ("gap", "300"), ("palette", "#zz00aa"),
                       ("span", "3"), ("y_group", "contrast")):
        field = dialog.fields[key]
        saved = field.text()
        field.setText(value)
        with pytest.raises(ValueError):
            dialog.settings()
        field.setText(saved)
    dialog.fields["span"].setText("2")
    assert dialog.settings().tiles[0].span == 2
    dialog.reject()
    assert editor.figure == original


def test_series_editor_updates_style_without_requerying(page, batch):
    editor, finish = page
    tile = panel(batch, "time")
    editor.set_document((tile,))
    finish()
    series = editor.prepared.data[0].series
    assert editor.series_style.isEnabled()

    def set_style():
        dialog = W.QApplication.activeModalWidget()
        assert isinstance(dialog, CurveDialog)
        dialog.numbers["width"].setValue(2.5)
        dialog.numbers["size"].setValue(6)
        dialog.combos["marker"].setCurrentIndex(dialog.combos["marker"].findData("square"))
        dialog.accept()

    C.QTimer.singleShot(0, set_style)
    editor.series_style.click()
    finish()
    style = dict(editor.figure.tiles[0].panel.overrides)[series[0].key]
    assert (style.width, style.size, style.marker) == (2.5, 6, "square")
    assert editor.prepared.data[0].series[0].y == series[0].y
    assert editor.figure.tiles[0].panel.query == tile.panel.query
