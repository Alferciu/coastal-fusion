"""Screen geometry and scientific readout of native study plots."""
from dataclasses import replace

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from coastal_fusion.study_axes import ticks
from coastal_fusion.study_chart import StudyChart
from coastal_fusion.study_drawing import BACKGROUND, band_brush, curve_style, event_style, visible_indices
from coastal_fusion.study_models import CurveStyle, Event, PanelData, PlotStyle, Series


@pytest.fixture
def chart(qtbot):
    view = StudyChart('en')
    qtbot.addWidget(view)
    view.resize(790, 320)
    view.show()
    return view


def _dot(view, t, value):
    rect = view.plot_rect()
    return QtCore.QPointF(view._x(t, rect), view._y(value, rect))


def test_zoom_preserves_anchor_outside_home_and_at_subnanosecond_scale(chart):
    for stop in (5e6, 1e-11):
        chart.set_range(0., stop)
        chart._zoom(stop / 2, .5)
        left, right = chart.time_range
        assert left == stop / 4
        # Subtracting the rounded endpoints may move the span by one ULP.
        assert abs((right - left) - stop / 2) <= np.spacing(stop / 2)


def _color(view, t, value):
    img = view.grab().toImage()
    point = (_dot(view, t, value) * img.devicePixelRatio()).toPoint()
    return img.pixelColor(point).name()


def test_linked_peer_margins_include_units_events_scrollbar_and_font(qtbot):
    host = QtWidgets.QWidget()
    qtbot.addWidget(host)
    stack = QtWidgets.QVBoxLayout(host)
    first, second, events = views = [StudyChart() for _ in range(3)]
    for i, view in enumerate(views):
        stack.addWidget(view)
        view.set_link_group(host)
        view.setFont(QtGui.QFont('Segoe UI', 8+i))
    first.set_data(PanelData(series=(Series('x', 'Age', 's', (0., 1.), (1., 5.)),)))
    second.set_data(PanelData(series=(Series('y', 'Cost', 'm²', (0., 1.), (2e8, 3e8)),)))
    events.set_data(PanelData(events=tuple(
        Event(.33, 'This lane has a long name', 'Reception', 'reception', str(i)) for i in range(100))))
    events.set_range(0, 1)
    host.show()
    for size in ((800, 640), (1280, 960)):
        host.resize(*size)
        for language in ('es', 'en'):
            first.set_language(language)
            first.set_style(PlotStyle(age_unit='ms', y_label='Age'), {})
            second.set_style(PlotStyle(time_format='seconds', y_range=(0., 5e10)), {})
            QtWidgets.QApplication.processEvents()
            for t in (0., .33, .77, 1.):
                pixels = {view.mapToGlobal(QtCore.QPointF(view._x(t, view.plot_rect()), 0)).x()
                          for view in views}
                assert len(pixels) == 1
            assert events._scroll.isVisible()
    second.set_link_group(None)
    second.set_range(.15, .55)
    assert first.time_range == (0., 1.) == events.time_range


def test_no_bridge_over_absence_and_singletons_stay_visible(chart):
    series = Series('TR001', 'TR001', 's', (0., 1., 2., 3., 4., 5.), (2., 2., None, 2., None, 0.))
    chart.set_data(PanelData(series=(series,)))
    chart.set_style(PlotStyle(grid=False, y_range=(-1., 4.)), {'TR001': CurveStyle(marker='none')})
    assert _color(chart, 2., 2.) == BACKGROUND
    assert _color(chart, 3., 2.) != BACKGROUND
    assert _color(chart, 4., 1.) == BACKGROUND
    assert _color(chart, 5., 0.) != BACKGROUND
    chart.set_cursor(2.)
    assert 'TR001  —' in chart.readout()
    chart.set_cursor(5.)
    assert 'TR001  0.0 s' in chart.readout()
    chart.set_cursor(4.5)
    assert 'No sample' in chart.readout()
    chart.set_data(PanelData(series=(replace(series, connect=False),)))
    assert _color(chart, .5, 2.) == BACKGROUND
    assert _color(chart, 1., 2.) != BACKGROUND


def test_missing_values_empty_selections_and_hidden_bands(chart):
    for data in (PanelData(), PanelData(series=(Series('A', 'A', 's', (1., 2.), (None, None)),))):
        chart.set_data(data)
        assert not chart.grab().isNull()
        assert not chart._has_values
    band = Series('p', 'P10–P90', 's', (1., 2., 3., 4.), (), 'band',
                  (2., 2., None, 2.), (6., 6., 6., 6.))
    chart.set_data(PanelData(series=(band,)))
    chart.set_style(PlotStyle(grid=False), {})
    assert _color(chart, 1.5, 4.) != BACKGROUND
    assert _color(chart, 3., 4.) == BACKGROUND
    chart.set_cursor(2.)
    assert '2.0 – 6.0 s' in chart.readout()
    chart.set_style(PlotStyle(bands=False), {})
    assert 'No sample' in chart.readout()
    assert curve_style(band, 0, 1).color != curve_style(replace(band, kind='ci'), 0, 1).color


def test_compact_readings_percent_axis_and_precision_do_not_change_source_values(chart):
    source = Series('A', 'Availability', 'fraction', (0., 1., 2., 3.), (.98254321, .000001, 0., None))
    chart.set_data(PanelData(series=(source,)))
    chart.set_style(PlotStyle(y_range=(0., 1.)), {})
    chart.set_cursor(0.)
    chart.grab()
    assert chart._y_title == '%' and (1., '100') in chart._y_ticks
    assert '0 s   ·   Availability  98.25 %' in chart.readout(exact=False)
    assert '98.254321' in chart.readout() and chart.readout().endswith(' %')
    chart.set_language('es')
    chart.set_style(PlotStyle(decimals=3), {})
    for t, reading in enumerate(('98,254 %', '<0,001 %', '0,000 %', '—')):
        chart.set_cursor(t)
        assert reading in chart.readout(exact=False)
    assert chart.data.series[0] is source and source.y[0] == .98254321


def test_overlapping_bands_use_different_texture_even_in_one_group(chart):
    band = Series('p', 'P10–P90', 's', (1., 2.), (), 'band', (1., 1.), (6., 6.), style_key='group:A')
    ci = replace(band, key='ci', label='Student', kind='ci', low=(2., 2.), high=(5., 5.))
    chart.set_data(PanelData(series=(ci, band)))
    chart.grab()
    a, b = curve_style(band, 0, 2), curve_style(ci, 1, 2)
    assert a.color == b.color and a.line != b.line
    assert band_brush(a, 'band').style() == QtCore.Qt.BrushStyle.SolidPattern
    assert band_brush(b, 'ci').style() == QtCore.Qt.BrushStyle.BDiagPattern


def test_recorded_reference_remains_annotated_among_context_curves(chart):
    rows = tuple(Series(f'c{i}', f'{i} m', 'm', (1., 2.), (float(i), float(i)), reference=i == 17)
                 for i in range(20))
    chart.set_data(PanelData(series=rows))
    chart.set_visual(set(), {'c9'})
    chart.grab()
    legend = [(key, title) for _, key, title in chart._legend_regions]
    assert legend == [('c9', '★ 9 m'), ('c17', '17 m')]
    ref, context = [chart._curve(chart._samples[k]) for k in ('c17', 'c1')]
    assert ref.width > context.width and ref.marker != context.marker
    assert ref.opacity > context.opacity
    chart._inspect(chart._legend_regions[1][0].center())
    assert chart._hover == 'c17'
    assert chart.data.series == rows


def test_interval_summary_retains_support_inside_zoom_without_imputing_points(chart):
    summary = Series('agg', 'Interval mean', 's', (0., 80.), (.125, .125), 'mean', interval=True)
    series = Series('a', 'ABC', 's', (0., 80.), (.125, .125), connect=False)
    chart.set_data(PanelData(series=(summary, series)))
    chart.set_range(20., 45.)
    chart.set_cursor(33.345)
    chart.grab()
    assert chart._has_values
    assert 'Interval mean  0.125 s' in chart.readout()
    assert 'ABC' not in chart.readout()
    chart.set_range(81., 82.)
    chart.set_cursor(81.25)
    assert 'No sample' in chart.readout()
    assert not chart._has_values


def test_repeated_timestamps_right_limit_units_and_visual_state(chart):
    identity = Series('run1/TR001', 'Run 1 / TR001', 's', (0., .2, .2, .4), (.3, .5, .125, .325))
    other = replace(identity, key='run2/TR001', label='Run 2 / TR001')
    mean = Series('m', 'Mean', 's', (.2,), (.125,), 'mean', details=('n=2/2',))
    original = PanelData(series=(identity, other, mean))
    chart.set_data(original)
    chart.set_style(PlotStyle(age_unit='ms', time_format='ms'), {})
    chart.set_cursor(.2)
    chart.set_visual({identity.key}, {other.key})
    assert '125.0 ms' in chart.readout()
    assert 'Run 2 / TR001' in chart.readout() and 'Run 1' not in chart.readout()
    assert 'n=2/2' in chart.readout()
    assert chart.data is original
    assert chart._y_range[1] < 1.
    chart.set_visual(set(), set())
    assert 'Run 1' in chart.readout()
    chart.set_language('es')
    assert '125,0 ms' in chart.readout()


def test_exact_cursor_click_zoom_restore_and_silent_sync(chart, qtbot):
    chart.set_data(PanelData(series=(Series('a', 'A', 's', (0., 3., 5.), (1., 1., 1.)),)))
    chart.grab()
    layer = chart._layer
    times, spans, toggles = [], [], []
    chart.rangeChanged.connect(lambda *args: spans.append(args))
    chart.cursorMoved.connect(times.append)
    chart.toggleHighlight.connect(toggles.append)
    chart.set_cursor(1.2)
    chart._inspect(_dot(chart, 3., 1.) + QtCore.QPointF(3, 0))
    assert times == [3.]
    assert chart._layer is layer
    qtbot.mouseClick(chart, QtCore.Qt.MouseButton.LeftButton, pos=_dot(chart, 3., 1.).toPoint())
    assert toggles == ['a']
    chart.set_range(1., 4.)
    assert not spans
    qtbot.keyClick(chart, QtCore.Qt.Key.Key_Plus)
    assert spans[-1][1]-spans[-1][0] < 3.
    qtbot.keyClick(chart, QtCore.Qt.Key.Key_Right)
    assert spans[-1][0] > spans[-2][0]
    qtbot.keyClick(chart, QtCore.Qt.Key.Key_Home)
    assert spans[-1] == (0., 5.)


def test_lane_collisions_accessible_and_precision_preserved(chart):
    t = 256.9669942104
    events = (Event(t, 'A', 'Reception', 'reception', 'ID 1'),
              Event(t, 'A', 'Rejection', 'rejection', 'ID 2'),
              Event(t+1e-7, 'A', 'Processing', 'incorporation', 'ID 3'),
              Event(257., 'B', 'Publication', 'publication', 'ID 4'))
    chart.set_data(PanelData(events=events))
    chart.set_range(256., 259.)
    chart.grab()
    locations = {entry: point for point, entry in chart._timeline.hits}
    assert len(locations) == 4
    assert locations[events[0]].x() == locations[events[1]].x() < locations[events[2]].x()
    assert len({locations[e].y() for e in events[:3]}) == 3
    for event, point in locations.items():
        chart._inspect(point)
        assert chart._cursor == event.time
        shown = f"{event.time:.6f}".rstrip("0").rstrip(".")
        assert event.detail in chart.readout() and chart.readout().startswith(shown + " s")
    chart.set_visual({'rejection'}, {'reception'})
    chart.grab()
    assert len(chart._timeline.hits) == 3
    assert event_style('confirmation').marker != event_style('first_confirmation').marker


def test_dense_display_preserves_extrema_repeated_jumps_and_holes(chart):
    x = np.arange(120000, dtype=float)
    x[333:336] = x[333]
    y = np.sin(x)
    y[8000:8100] = np.nan
    y[4033], y[4035] = 4., -3.
    keep = visible_indices(x / 200., np.isfinite(y), [y], 600)
    assert keep.sum() < len(x) / 10
    assert keep[[0, -1, 333, 334, 335, 4033, 4035, 7999, 8000, 8099, 8100]].all()
    series = Series('age', 'Age', 's', tuple(x), tuple(y))
    chart.set_data(PanelData(series=(series,)))
    chart.grab()
    chart.set_cursor(x[37])
    assert str(y[37]) in chart.readout()
    assert chart.data.series[0].y is series.y
    peak = _dot(chart, x[4033], y[4033])
    chart._inspect(peak + QtCore.QPointF(1, 0))
    assert chart._cursor == x[4033]


def test_many_series_use_contextual_styling_and_real_keys(chart):
    times = tuple(range(121))
    rows = tuple(Series(f'{i}/TR001', f'E{i} / TR001', 's', times, tuple((i+t)%19 for t in times),
                        group=f'G{i%3}') for i in range(1248))
    chart.set_data(PanelData(series=rows))
    chart.set_visual(set(), {'34/TR001', '1247/TR001'})
    chart.grab()
    chart.set_cursor(16.)
    assert 'E1247 / TR001' in chart.readout()
    assert len(chart._visible_rows) == len(rows)
    assert len({id(row.x) for row in chart._visible_rows}) == 1
    context = chart._curve(chart._samples['2/TR001'])
    focus = chart._curve(chart._samples['34/TR001'])
    assert focus.width > context.width and focus.opacity > context.opacity
    assert context.marker == 'none' and focus.marker != 'none'
    assert curve_style(rows[2], 2, 1248, CurveStyle(opacity=-1.)).opacity == context.opacity / .55
    first = curve_style(replace(rows[0], style_key='TR002|position'), 0, 2)
    other = curve_style(replace(rows[1], style_key='TR004|position'), 1, 2)
    assert first.color == other.color and first.marker != other.marker


def test_shared_grid_context_path_keeps_separators_and_isolated_points(chart):
    x = tuple(range(7))
    rows = tuple(Series(str(i), str(i), 'm', x, (1., 1., None, 2., None, 3., 3.)) for i in range(24))
    chart.set_data(PanelData(series=rows))
    chart.set_style(PlotStyle(grid=False, y_range=(0., 4.)), {})
    assert _color(chart, 3., 2.) != BACKGROUND
    assert _color(chart, 2., 1.5) == BACKGROUND
    assert _color(chart, 4., 2.5) == BACKGROUND
    # There must also be no diagonal joining the last vertex of one row
    # to the first vertex of the next row.
    assert _color(chart, 1.5, 1.5) == BACKGROUND


@pytest.mark.parametrize('lo,hi,unit', [
    (-1e308, 1e308, 's'), (1e307, 1e308, 'ms'), (0., 1e-320, 'h'), (0., 1e-320, 'ms'),
])
def test_extreme_axes_have_finite_positions_and_real_labels(chart, lo, hi, unit):
    labels = tuple(ticks(lo, hi, 4, False, unit=unit))
    assert labels and all(np.isfinite(value) and 'inf' not in text for value, text in labels)
    assert len(set(text for _, text in labels)) == len(labels)
    chart.set_data(PanelData(series=(Series('x', 'Age', 's', (0., 1.), (lo, hi)),)))
    chart.set_style(PlotStyle(age_unit=unit), {})
    chart.set_cursor(1.)
    assert not chart.grab().isNull()
    assert 'inf' not in chart.readout()
    assert np.isfinite(_dot(chart, 1., hi).y())
    for t in (1e308, -1e308):
        start, end = chart._interval(t, t)
        assert start < end and start <= t <= end
