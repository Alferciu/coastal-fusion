"""Cursor values come from recorded publications and causal AoI segments."""
import math
from dataclasses import replace

import pytest
from PySide6 import QtCore

from coastal_fusion.aoi_history import AoIHistory
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord
from coastal_fusion.plot_readout import age_at, nearby_publication, ordinary_number
from tests.analysis.test_study_data import _row
from tests.analysis.test_study_interactions import _idle, _select
from tests.desktop.test_product_workflow import window
from tests.recording_factory import write_current_recording


def test_free_age_cursor_respects_incorporation_jumps_absence_and_deletion():
    series = ([0., 10., 10., 20., 20., 25.], [10., 20., 1., 11., math.nan, math.nan])
    assert age_at(series, 9.5) == 19.5
    assert age_at(series, 10.) == 1.
    assert age_at(series, 12.5) == 3.5
    assert age_at(series, 19.) == 10.
    assert age_at(series, 20.) is None
    assert age_at(series, 26.) is None
    assert age_at(series, -1.) is None
    assert age_at(([0., 5.], [math.nan, math.nan]), 2.) is None


def test_gospa_snap_is_bounded_to_real_publications_not_interpolated():
    times = [0., 10., 20.]
    assert nearby_publication(times, 10.2, 10.) == 1
    assert nearby_publication(times, 15., 10.) is None
    assert nearby_publication(times, 100., 1.) is None
    assert nearby_publication([], 0., 1.) is None
    assert nearby_publication(times, 5., 1.) == 0


@pytest.mark.parametrize('spanish, expected', [(False, '6.667'), (True, '6,667')])
def test_ordinary_age_rounding_never_changes_source_value(spanish, expected):
    original = 6.666666666666667
    assert ordinary_number(original, spanish=spanish) == expected
    assert original == 6.666666666666667
    assert ordinary_number(None, spanish=spanish) == '—'


# Standalone AnalysisPane tests still use these pyqtgraph fixtures.
def load_history(pane):
    fields = [name for name, _color, _label in pane.aoi_series]
    ages = AoIHistory(
        publication={name: ([0., 10., 20.], [10., 1., math.nan]) for name in fields},
        evolution={name: ([0., 10., 10., 20., 20.], [10., 20., 1., 11., math.nan]) for name in fields},
        track_numbers=('TR001',))
    metrics = [dict(time=0., gospa=5., localisation=9., missed=16., false=0., p=2, execution_id='run'),
               dict(time=10., gospa=None, localisation=None, missed=None, false=None, p=2, execution_id='run'),
               dict(time=20., gospa=2., localisation=4., missed=0., false=0., p=2, execution_id='run')]
    pane._show_history(dict(selected=None, ages=ages, metric_details=metrics,
                            gospa=[(row['time'], row['gospa'], 'run') for row in metrics]))
    for plot in (pane.gospa_plot, pane.aoi_plot):
        plot.setXRange(0., 20., padding=0.)
        plot.setYRange(0., 25., padding=0.)
        plot.resize(600, 250)
    return metrics


def hover(pane, plot, instant, value=5.):
    point = plot.getViewBox().mapViewToScene(QtCore.QPointF(instant, value))
    pane._plot_hover(plot, point)


ATTRIBUTES = ('radar_position', 'ais_position', 'eoir_classification', 'ais_identity')


@pytest.fixture
def cursor_page(window, qtbot, tmp_path):
    """Two tracks with distinct ages, an incorporation between publications and a reference gap."""
    frames, reports = [], []
    for t, total, localisation, missed in ((10., 5., 9., 16.), (20., None, None, None), (30., 2., 4., 0.)):
        frame = _row(t, gospa=total).snapshot
        tracks = []
        for track, initial, update in zip(frame.tracks, (0., 6.), (19., 18.), strict=True):
            radar = initial if t == 10. else update
            ais = t-3.
            origin = max(radar, ais)
            tracks.append(replace(track, last_kinematic_at=origin, position_aoi=t-origin,
                                  identity_aoi=5. if t < 30. else None, classification_aoi=4.,
                                  kinematic_source_origins=(('radar', radar), ('ais', ais)),
                                  kinematic_supports={'radar': {'kind': 'radar'}, 'ais': {'kind': 'ais'}}))
            updates = {'ais': ais}
            if t < 30.:
                updates['radar'] = radar
            for kind, stamp in updates.items():
                reports.append(ReportRecord(f'{track.number}-{kind}-{t}', kind, kind, stamp, None, None,
                                            incorporated_at=t-.5, status='incorporated',
                                            association='confirmed_update', track_number=track.number,
                                            execution_id=frame.execution_id))
        metrics = replace(frame.metrics, localisation=localisation, missed=missed,
                          false=0. if total is not None else None, truth_count=2 if total is not None else None)
        frames.append(replace(frame, tracks=tuple(tracks), metrics=metrics,
                              truth=frame.truth if total is not None else ()))
    path = write_current_recording(tmp_path/'cursor.sqlite', ScenarioConfig(fusion_period=10.), frames, reports)
    window.resize(1440, 960)
    window.spaces.setCurrentIndex(2)
    pane = window.analysis
    pane.open_recording(path, show_reference=True)
    qtbot.waitUntil(lambda: bool(pane.recording and pane.recording.ready), timeout=10000)
    page = pane.recording.page
    _idle(qtbot, page)
    return page


def select_age(page, qtbot, attrs=ATTRIBUTES, number='TR001'):
    age = next(panel for panel in page.panels if panel.spec.query.metric == 'aoi')
    page.activate(age)
    _idle(qtbot, page)
    edit = page.editor
    _select(edit.attr, 'all' if len(attrs) > 1 else attrs[0])
    if len(attrs) > 1:
        edit.attributes.set_selected(attrs)
    edit.individual.setChecked(True)
    edit.mean.setChecked(False)
    tracks = edit.groups['tracks']
    tracks.set_selected([key for key in tracks.model.rows if key.identifier == number])
    assert page.apply_btn.isEnabled()
    page.apply_btn.click()
    _idle(qtbot, page)
    assert age.spec.query.mode == 'individual' and set(age.spec.query.attributes) == set(attrs)
    assert {e.identifier for e in age.spec.query.tracks} == {number}
    return age


def inspect_chart(panel, instant, value=None):
    plot = panel.chart
    rect = plot.plot_rect()
    y = rect.center().y() if value is None else plot._y(value, rect)
    plot._inspect(QtCore.QPointF(plot._x(instant, rect), y))


def geometry(page):
    return page.footer.geometry().getRect(), [
        (p.chart.plot_rect().getRect(), p.chart.time_range, p.chart._y_range) for p in page.panels]


def toggle_series(page, qtbot, series):
    if not page.series_btn.isChecked():
        page.series_btn.click()
    legend = page.legend
    qtbot.waitUntil(legend.isVisible)
    model = legend.model
    row, = [i for i, index in enumerate(model.visible) if model.items[index].key == series.key]
    idx = model.index(row)
    legend.view.scrollTo(idx)
    rect = legend.view.visualRect(idx)
    qtbot.mouseClick(legend.view.viewport(), QtCore.Qt.LeftButton,
                     pos=QtCore.QPoint(rect.left()+13, rect.center().y()))


def test_gospa_cursor_has_components_missing_reference_and_no_camera_jump(cursor_page, qtbot):
    page = cursor_page
    gospa = next(p for p in page.panels if p.spec.query.metric == 'gospa')
    costs = page.add(replace(gospa.spec.query, metric='components'))
    _idle(qtbot, page)
    page.navigate(gospa, 9., 31.)
    bounds = geometry(page)
    inspect_chart(gospa, 10.01, 5.)
    assert gospa.chart._cursor == costs.chart._cursor == page._reading == 10.
    assert page.feedback.value == gospa.reading(10.) and '5,00 m' in page.feedback.value
    assert page.feedback.isVisible() and page.footer.rect().contains(page.feedback.geometry())
    assert not gospa.chart.toolTip()
    assert gospa.chart._hover == gospa.entries[0].key
    inspect_chart(gospa, 10.01, 2.)
    assert not gospa.chart._hover and page._reading == 10.
    actual = {s.label: s.y[0] for s in costs.entries}
    assert actual == {'Localización': 9., 'Omisiones': 16., 'Falsas trazas': 0.}
    assert all(s.unit == 'm²' for s in costs.entries)
    assert sum(actual.values()) == gospa.entries[0].y[0]**2
    for series in costs.entries:
        inspect_chart(costs, 10., series.y[0])
        assert costs.chart._hover == series.key
        assert series.label in page.feedback.value and f'{series.y[0]:.0f},00 m²' in page.feedback.value
    inspect_chart(gospa, 20.)
    assert page.feedback.value == 'Sin referencia en este instante'
    assert not gospa.chart._hover and not gospa.chart._readout_rows[0].valid[1]
    inspect_chart(gospa, 25.)
    assert gospa.chart._cursor == costs.chart._cursor == 25.
    assert page.feedback.value == 'Sin muestra en este instante'
    assert geometry(page) == bounds
    assert gospa.entries[0].y == (5., None, 2.)


def test_aoi_cursor_is_free_localized_and_keeps_published_jumps(cursor_page, qtbot):
    page = cursor_page
    age = select_age(page, qtbot, ('radar_position',))
    line, = age.entries
    assert not age.spec.query.evolution and line.y == (10., 1., 11.)
    bounds = geometry(page)
    inspect_chart(age, 22.666666666666668)
    assert age.chart._cursor == pytest.approx(22.666666666666668)
    assert page.feedback.value == 'Sin muestra en este instante'
    assert page.timestamp.text() == '00:22,667'
    inspect_chart(age, 20., 1.)
    assert 'TR001' in page.feedback.value and '1,00 s' in page.feedback.value
    assert page.footer.rect().contains(page.feedback.geometry()) and not age.chart.toolTip()
    assert age.chart._hover == line.key
    assert geometry(page) == bounds
    # Saved configurations can still include the reconstructed curve.
    evolution_chart = page.add(replace(age.spec.query, evolution=True))
    _idle(qtbot, page)
    assert len(evolution_chart.entries) == 2
    published, curve = evolution_chart.entries
    assert not published.connect and published.y == line.y
    assert [(x, y) for x, y in zip(curve.x, curve.y) if x == 19.5] == [(19.5, 19.5), (19.5, .5)]
    assert 'Sin muestra' in evolution_chart.reading(22.666666666666668)
    inspect_chart(evolution_chart, 19.51, .5)
    assert evolution_chart.chart._cursor == 19.5 and evolution_chart.chart._hover == curve.key
    assert 'Reconstruida' in page.feedback.value
    assert '0,50 s' in page.feedback.value
    age = select_age(page, qtbot, ('ais_identity', 'radar_position'))
    identity, = [s for s in age.entries if s.attribute == 'ais_identity']
    inspect_chart(age, 20., 5.)
    assert 'Identidad AIS' in page.feedback.value and '5,00 s' in page.feedback.value
    toggle_series(page, qtbot, identity)
    assert 'Identidad AIS' not in age.reading(20.) and '5,00 s' not in age.reading(20.)
    toggle_series(page, qtbot, identity)
    assert identity.y[2] is None
    page.visual((), {identity.key})
    assert age.reading(30.) == 'Sin valor disponible'


def test_aoi_checkbox_grid_matches_requested_two_columns(cursor_page, qtbot):
    """The multi-attribute selector and Series list replace the fixed grid."""
    page = cursor_page
    age = select_age(page, qtbot)
    options = page.editor.attributes
    assert options.isVisible() and set(options.model.rows) == {*ATTRIBUTES, 'position'}
    assert set(options.selected()) == set(ATTRIBUTES)
    assert {s.attribute for s in age.entries} == set(ATTRIBUTES)
    labels = set()
    for i in range(options.model.rowCount()):
        index = options.model.index(i)
        key = index.data(QtCore.Qt.UserRole)
        if key in ATTRIBUTES:
            assert index.data(QtCore.Qt.CheckStateRole) == QtCore.Qt.Checked
            labels.add(index.data(QtCore.Qt.AccessibleTextRole))
        else:
            assert key == 'position' and index.data(QtCore.Qt.CheckStateRole) == QtCore.Qt.Unchecked
    assert labels == {'Posición radar', 'Posición AIS', 'Identidad AIS', 'Clasificación EO/IR'}
    # A click changes the draft, without changing the displayed series before Apply.
    for expected in (set(ATTRIBUTES) - {'ais_identity'}, set(ATTRIBUTES)):
        idx = options.model.index(options.model.keys.index('ais_identity'))
        options.view.scrollTo(idx)
        qtbot.mouseClick(options.view.viewport(), QtCore.Qt.LeftButton, pos=options.view.visualRect(idx).center())
        assert set(options.selected()) == expected
        assert {s.attribute for s in age.entries} == set(ATTRIBUTES)
    page.series_btn.click()
    qtbot.waitUntil(page.legend.isVisible)
    model = page.legend.model
    assert model.rowCount() == 4
    assert all(any(name in model.index(i).data() for i in range(model.rowCount())) for name in labels)
    for width in (1050, 1440):
        page.window().resize(width, 900)
        for i in range(model.rowCount()):
            idx = model.index(i)
            assert 'TR001' in idx.data()
            page.legend.view.scrollTo(idx)
            assert page.legend.view.viewport().rect().intersects(page.legend.view.visualRect(idx))


def test_pending_history_never_exposes_previous_track_cursor_values(cursor_page, qtbot):
    page = cursor_page
    age = select_age(page, qtbot, ('radar_position',))
    page.pin(20.)
    original = age.data

    def request():
        selector = page.editor.groups['tracks']
        selector.set_selected([e for e in selector.model.rows if e.identifier == 'TR002'])
        assert page.apply_btn.isEnabled()
        page.apply_btn.click()
        # Results are delivered only by the Qt event loop, even if the worker has finished.
        assert age.busy and age.data is original
        assert {e.identifier for e in age.pending[0].tracks} == {'TR002'}
        assert {e.identifier for e in age.spec.query.tracks} == {'TR001'}
        assert 'TR001' in page.feedback.value and '1,00 s' in page.feedback.value
        assert age.chart._cursor == 20. and age.chart._readout_rows[0].source.y[1] == 1.

    request()
    page.discard.click()
    _idle(qtbot, page)
    assert not age.busy and age.pending is None and age.data is original
    assert 'TR001' in age.reading(20.) and '1,00 s' in age.reading(20.)
    page.pin(20.)
    request()
    _idle(qtbot, page)
    assert not age.busy and age.pending is None and age.data is not original
    assert {e.identifier for e in age.spec.query.tracks} == {'TR002'}
    assert 'TR002' in page.feedback.value and '2,00 s' in page.feedback.value
    assert 'TR001' not in page.feedback.value
    assert age.chart._cursor == 20. and age.chart._readout_rows[0].source.y[1] == 2.
