"""Presentation controls never add or recompute recorded metric results."""
import json
import math

import numpy as np
import pyqtgraph as pg
from pyqtgraph.exporters import CSVExporter, MatplotlibExporter
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion import analysis_controls
from coastal_fusion.analysis_controls import AnalysisViewBox, ProjectPlotExportDialog
from coastal_fusion.i18n import tr, set_language
from coastal_fusion.plot_readout import recorded_metric_line
from tests.analysis.test_metric_cursor import load_history, hover


def metric(stamp, value, execution='a', order=2):
    return dict(time=stamp, gospa=value, localisation=None if value is None else value**order,
                missed=None if value is None else 0., false=None if value is None else 0.,
                execution_id=execution, p=order)


def test_connectors_use_only_recorded_values_with_reference_and_execution_breaks():
    rows = [metric(0., 1.), metric(1., 2.), metric(2., None), metric(3., 3.),
            metric(4., 4., 'b'), metric(5., 5., 'b'), metric(6., None, 'b')]
    x, y = recorded_metric_line(rows)
    np.testing.assert_allclose(x, [0., 1., math.nan, 3., math.nan, 4., 5.], equal_nan=True)
    np.testing.assert_allclose(y, [1., 2., math.nan, 3., math.nan, 4., 5.], equal_nan=True)
    assert [(stamp, value) for stamp, value in zip(x, y) if math.isfinite(value)] == [
        (row['time'], row['gospa']) for row in rows if row['gospa'] is not None]
    assert recorded_metric_line([metric(0., None)]) == ([], [])


def test_component_lines_never_mix_orders_or_bridge_different_units():
    rows = [metric(0., 2., order=2), metric(1., 3., order=1), metric(2., 4., order=2)]
    x, y = recorded_metric_line(rows, 'localisation', order=2)
    np.testing.assert_allclose(x, [0., math.nan, 2.], equal_nan=True)
    np.testing.assert_allclose(y, [4., math.nan, 16.], equal_nan=True)
    assert recorded_metric_line(rows, 'localisation', order=1) == ([1.], [3.])


@pytest.fixture
def pane(qtbot):
    widget = AnalysisPane({'distance_unit': 'NM', 'speed_unit': 'kt', 'coordinate_format': 'WGS84'})
    qtbot.addWidget(widget)
    widget.resize(1400, 900)
    widget.show()
    load_history(widget)
    yield widget
    widget.close_recording()
    widget.dock_workspace.shutdown()


def test_aoi_snap_is_optional_nearby_and_retains_causal_jump_values(pane):
    plot = pane.aoi_plot
    assert not pane.aoi_snap.isChecked()
    hover(pane, plot, 10.1)
    assert pane.hover_cursors[plot].value() == pytest.approx(10.1)
    original_x, original_y = pane.aoi_evolution_curves['radar_position_aoi'].getData()
    pane.aoi_snap.setChecked(True)
    hover(pane, plot, 10.1)
    assert pane.hover_cursors[plot].value() == 10.
    raw = json.loads(pane.plot_readouts[plot].toolTip())
    assert raw['radar_position_aoi'] == 1.
    assert tr('Published value') in pane.plot_readouts[plot].text()
    hover(pane, plot, 12.)
    assert pane.hover_cursors[plot].value() == pytest.approx(12.)
    assert json.loads(pane.plot_readouts[plot].toolTip())['radar_position_aoi'] == pytest.approx(3.)
    pane.aoi_snap.setChecked(False)
    hover(pane, plot, 10.1)
    assert pane.hover_cursors[plot].value() == pytest.approx(10.1)
    current_x, current_y = pane.aoi_evolution_curves['radar_position_aoi'].getData()
    np.testing.assert_array_equal(current_x, original_x)
    np.testing.assert_array_equal(current_y, original_y)


def test_aoi_snap_does_not_select_missing_attributes_or_unrecorded_times(pane):
    pane.aoi_snap.setChecked(True)
    assert pane._aoi_snap_times == [0., 10.]
    hover(pane, pane.aoi_plot, 19.9)
    assert pane.hover_cursors[pane.aoi_plot].value() == pytest.approx(19.9)
    for check in pane.aoi_checks.values():
        check.setChecked(False)
    assert not pane._aoi_snap_times
    hover(pane, pane.aoi_plot, 10.1)
    assert pane.hover_cursors[pane.aoi_plot].value() == pytest.approx(10.1)


def test_total_and_components_have_exclusive_axes_and_exact_recorded_costs(pane):
    assert pane.gospa_view.currentData() is None
    assert pane.gospa_curve.isVisible() and pane.gospa_line.isVisible()
    assert pane.gospa_line.opts['pen'] is not None
    x, y = pane.gospa_line.getData()
    np.testing.assert_allclose(x, [0., math.nan, 20.], equal_nan=True)
    np.testing.assert_allclose(y, [5., math.nan, 2.], equal_nan=True)
    pane.gospa_view.setCurrentIndex(pane.gospa_view.findData(2))
    assert not pane.gospa_curve.isVisible() and not pane.gospa_line.isVisible()
    plots = pane.gospa_component_plots
    assert [plot.getPlotItem().titleLabel.text for plot in plots.values()] == [
        'Localización (m²)', 'Omisiones (m²)', 'Falsas trazas (m²)']
    assert all(not plot.getAxis('left').labelText for plot in plots.values())
    assert [plot.getAxis('bottom').isVisible() for plot in plots.values()] == [False, False, True]
    assert all(curve.isVisible() for curve in pane.gospa_component_curves.values())
    for name, expected in (('localisation', [9., math.nan, 4.]),
                           ('missed', [16., math.nan, 0.]),
                           ('false', [0., math.nan, 0.])):
        stamps, values = pane.gospa_component_curves[name].getData()
        np.testing.assert_allclose(stamps, [0., math.nan, 20.], equal_nan=True)
        np.testing.assert_allclose(values, expected, equal_nan=True)
    localisation = plots['localisation']
    plots['missed'].setXRange(-1., 22., padding=0.)
    assert all(plot.getViewBox().viewRange()[0] == [-1., 22.] for plot in plots.values())
    missed_scale = plots['missed'].getViewBox().viewRange()[1]
    localisation.setYRange(0., 10., padding=0.)
    assert plots['missed'].getViewBox().viewRange()[1] == missed_scale
    hover(pane, localisation, .01, 9.)
    assert all(pane.hover_cursors[plot].isVisible() and pane.hover_cursors[plot].value() == 0.
               for plot in plots.values())
    assert '9,000 m²' in pane.plot_readouts[localisation].text()
    assert all(pane.plot_readouts[plots[key]].isHidden() for key in ('missed', 'false'))
    hover(pane, localisation, 10., 9.)
    assert tr('No reference') in pane.plot_readouts[localisation].text()
    assert all(not pane.hover_markers[plot].isVisible() for plot in plots.values())
    pane.gospa_view.setCurrentIndex(0)
    assert pane.gospa_curve.isVisible() and pane.gospa_line.isVisible()
    assert pane.gospa_plot.getAxis('left').labelUnits == 'm'
    assert all(not curve.isVisible() for curve in pane.gospa_component_curves.values())


def test_repeated_component_hover_reuses_guides_and_leaves_playback_cursor(pane):
    pane.gospa_view.setCurrentIndex(pane.gospa_view.findData(2))
    plots = pane.gospa_component_plots
    plots['localisation'].setXRange(-1., 21., padding=0.)
    plots['localisation'].setYRange(0., 10., padding=0.)
    plots['missed'].setYRange(-1., 18., padding=0.)
    guides = {
        plot: {item for item in plot.scene().items() if isinstance(item, pg.InfiniteLine)}
        for plot in plots.values()
    }
    for _ in range(15):
        for name, instant, value in (('localisation', 0., 9.), ('missed', 20., 0.)):
            source = plots[name]
            hover(pane, source, instant, value)
            for plot in plots.values():
                cursor = pane.hover_cursors[plot]
                assert cursor.isVisible() and cursor.value() == instant
                assert cursor.pen.style() == QtCore.Qt.PenStyle.DotLine
                assert cursor.pen.color().name() == '#74d6df'
                assert {item for item in plot.scene().items() if isinstance(item, pg.InfiniteLine)} == guides[plot]
    QtWidgets.QApplication.sendEvent(plots['missed'].viewport(), QtCore.QEvent(QtCore.QEvent.Type.Leave))
    assert all(sum(item.isVisible() for item in items) == 1 for items in guides.values())
    assert all(not pane.hover_markers[plot].isVisible() for plot in plots.values())


def wheel_on_axis(plot, orientation, delta=120):
    """Deliver the same wheel event Qt creates over a visible axis."""
    bounds = plot.getAxis(orientation).sceneBoundingRect()
    position = plot.mapFromScene(bounds.center())
    viewport = plot.viewport()
    event = QtGui.QWheelEvent(QtCore.QPointF(position), QtCore.QPointF(viewport.mapToGlobal(position)),
        QtCore.QPoint(), QtCore.QPoint(0, delta), QtCore.Qt.MouseButton.NoButton,
        QtCore.Qt.KeyboardModifier.AltModifier, QtCore.Qt.ScrollPhase.NoScrollPhase, False)
    QtWidgets.QApplication.sendEvent(viewport, event)
    return event.isAccepted()


@pytest.mark.parametrize("name", ["gospa", "aoi"])
def test_alt_wheel_zooms_only_the_aimed_axis_and_keeps_cursor(pane, qtbot, name):
    plot = getattr(pane, f"{name}_plot")
    control = getattr(pane, f"{name}_window")
    view = plot.getViewBox()
    qtbot.wait(30)
    initial_x, initial_y = view.viewRange()
    pane.center_plots()
    qtbot.wait(30)
    automatic_y = view.viewRange()[1]
    assert wheel_on_axis(plot, 'bottom')
    qtbot.wait(20)
    assert view.viewRange()[1] == automatic_y
    pane.center_plots()
    plot.setXRange(*initial_x, padding=0)
    plot.setYRange(*initial_y, padding=0)
    curve = pane.gospa_line if name == 'gospa' else pane.aoi_evolution_curves['radar_position_aoi']
    original_data = curve.getData()
    assert wheel_on_axis(plot, 'left')
    qtbot.wait(10)
    x, y = view.viewRange()
    assert x == initial_x and (y[1]-y[0]) == pytest.approx((initial_y[1]-initial_y[0])*.8)
    assert control.follow.isChecked()
    assert not view.autoRangeEnabled()[1]
    assert wheel_on_axis(plot, 'bottom')
    qtbot.wait(10)
    narrowed, after_y = view.viewRange()
    assert after_y == y and (narrowed[1]-narrowed[0]) == pytest.approx((x[1]-x[0])*.8)
    assert not control.follow.isChecked()
    assert wheel_on_axis(plot, 'bottom', -120)
    assert view.viewRange()[0][1] - view.viewRange()[0][0] == pytest.approx(initial_x[1]-initial_x[0])
    assert view.viewRange()[0][0] >= 0. and view.viewRange()[1][0] >= 0.
    before_hover = view.viewRange()
    hover(pane, plot, 10.1, 10.)
    assert view.viewRange() == before_hover
    pane.center_plots()
    assert control.follow.isChecked() and view.autoRangeEnabled()[1]
    for data, original in zip(curve.getData(), original_data):
        np.testing.assert_array_equal(data, original)


def test_alt_wheel_links_component_time_but_keeps_independent_values(pane, qtbot):
    pane.gospa_view.setCurrentIndex(pane.gospa_view.findData(2))
    plots = pane.gospa_component_plots
    for index, plot in enumerate(plots.values()):
        plot.setYRange(0., 10.+index, padding=0)
    bottom = plots['false']
    qtbot.wait(30)
    before = {name: plot.viewRange() for name, plot in plots.items()}
    assert wheel_on_axis(bottom, 'bottom')
    after_x = bottom.viewRange()[0]
    assert after_x != before['false'][0]
    assert all(plot.viewRange()[0] == after_x and plot.viewRange()[1] == before[name][1]
               for name, plot in plots.items())
    for name, plot in plots.items():
        other_ranges = {other: candidate.viewRange() for other, candidate in plots.items() if other != name}
        assert wheel_on_axis(plot, 'left')
        assert plot.viewRange()[0] == after_x and plot.viewRange()[1] != before[name][1]
        assert all(plots[key].viewRange() == span for key, span in other_ranges.items())
    pane.center_plots()
    assert all(plot.getViewBox().autoRangeEnabled()[1] for plot in plots.values())


def test_time_zoom_preserves_automatic_value_ranges_after_hiding_a_peak(pane, qtbot):
    pane._metric_details = [metric(0., 9.), metric(1., 2.), metric(2., 2.5), metric(4., 2.)]
    pane.gospa_plot.setXRange(0., 4., padding=0)
    pane.gospa_view.setCurrentIndex(pane.gospa_view.findData(2))
    pane.center_plots()
    qtbot.wait(100)
    plots = pane.gospa_component_plots
    before = {name: plot.viewRange() for name, plot in plots.items()}
    assert before['localisation'][1][1] > 80.
    assert all(plot.getViewBox().autoRangeEnabled()[1] for plot in plots.values())
    assert wheel_on_axis(plots['false'], 'bottom')
    qtbot.wait(100)
    common = plots['false'].viewRange()[0]
    assert common[0] > 0. and common[1] < 4.
    assert all(plot.viewRange()[0] == common and plot.viewRange()[1] == before[name][1]
               for name, plot in plots.items())
    pane.center_plots()
    assert all(plot.getViewBox().autoRangeEnabled()[1] for plot in plots.values())


def test_views_and_snap_are_translated_and_cleanup_drops_old_recording(pane):
    pane.gospa_view.setCurrentIndex(1)
    set_language('en_GB', persist=False)
    assert pane.aoi_snap.text() == 'Snap to points'
    assert pane.gospa_view.currentText() == 'Component costs (m²)'
    assert pane.gospa_component_plots['localisation'].getPlotItem().titleLabel.text == 'Localisation (m²)'
    set_language('es_ES', persist=False)
    assert pane.aoi_snap.text() == tr('Snap to points')
    assert pane.gospa_view.currentData() == 2
    assert pane.gospa_component_plots['localisation'].getPlotItem().titleLabel.text == 'Localización (m²)'
    pane.close_recording()
    assert pane.gospa_view.count() == 1 and pane.gospa_view.currentData() is None
    assert not pane._aoi_snap_times
    assert pane.gospa_line.getData() == (None, None)
    for curve in pane.gospa_component_curves.values():
        assert curve.getData() == (None, None)


def test_context_menu_uses_only_our_view_and_export_actions(pane, monkeypatch):
    view = pane.gospa_plot.getViewBox()
    assert isinstance(view, AnalysisViewBox)
    menu = view.build_analysis_menu()
    try:
        assert [action.text() for action in menu.actions() if not action.isSeparator()] == [
            tr('Fit plot'), tr('Pan plot'), tr('Rectangle zoom'), tr('Export plot…')]
        actions = menu.actions()
        actions[2].trigger()
        assert view.state['mouseMode'] == view.RectMode
        actions[1].trigger()
        assert view.state['mouseMode'] == view.PanMode
        exports = []
        monkeypatch.setattr(ProjectPlotExportDialog, 'show', lambda sender, plot: exports.append(plot))
        actions[-1].trigger()
        assert exports == [pane.gospa_plot.getPlotItem()]
        actions[0].trigger()
        assert not pane.gospa_window.follow.isChecked()
    finally:
        menu.deleteLater()


def test_plot_exports_start_in_recordings_and_allow_explicit_path(qtbot, tmp_path, monkeypatch):
    widget = pg.PlotWidget()
    qtbot.addWidget(widget)
    plot = widget.getPlotItem()
    plot.plot([0, 1], [0, 2])
    dialog = ProjectPlotExportDialog(widget.scene())
    dialog.show(plot)
    formats = dialog.ui.formatList
    classes = [formats.item(row).expClass for row in range(formats.count())]
    assert MatplotlibExporter not in classes
    formats.setCurrentRow(classes.index(CSVExporter))

    root = tmp_path / 'recordings'
    monkeypatch.setattr(analysis_controls, 'recordings_directory', lambda: root)
    def choose(parent, title, initial, filters):
        assert initial == str(root / 'plot')
        return str(root / 'plot'), '*.csv'
    monkeypatch.setattr(QtWidgets.QFileDialog, 'getSaveFileName', choose)
    dialog.exportClicked()
    rows = (root / 'plot.csv').read_text(encoding='utf-8').splitlines()
    assert [float(value) for value in rows[-1].split(',')] == [1, 2]

    outside = tmp_path / 'outside.csv'
    monkeypatch.setattr(QtWidgets.QFileDialog, 'getSaveFileName', lambda *_: (str(outside), '*.csv'))
    dialog.exportClicked()
    assert outside.read_text(encoding='utf-8').splitlines()[1:] == rows[1:]
    dialog.close()
