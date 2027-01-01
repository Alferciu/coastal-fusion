"""Chart presentation and interaction with native Qt input."""
from copy import deepcopy
from dataclasses import replace
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.analysis_controls import format_time, format_age, TimeAxis
from coastal_fusion.domain import MetricPoint, Snapshot
from coastal_fusion.track_selector import TrackSelector
from coastal_fusion.i18n import tr
from tests.analysis.test_metric_cursor import ATTRIBUTES, cursor_page, select_age, toggle_series
from tests.desktop.test_product_workflow import window, set_scenario, small_configuration


@pytest.mark.parametrize('value, expected', [(39.100055, '00:39.100'), (75.86, '01:15.860'),
    (526.2, '08:46.200'), (3725.5, '01:02:05.500'), (59.9999, '01:00.000'),
    (3599.9999, '01:00:00.000'), (-1.25, '-00:01.250'), (None, '—')])
def test_clock_labels_retain_exact_seconds(value, expected):
    result = format_time(value)
    assert str(result) == expected
    if value is not None:
        assert result.exact == f'{value!r} s'


def test_axis_distinguishes_elapsed_time_from_aoi_units(qtbot):
    bottom, left = TimeAxis('bottom', 'Time'), TimeAxis('left', 'AoI')
    bottom.set_extent(4000)
    left.set_extent(.05)
    assert bottom.tickStrings([75.86], 1, 1) == ['01:15.860']
    assert bottom.factor == 1 and left.unit == 'ms'
    assert left.tickStrings([.005], 1, .001) == ['5']
    assert format_age(526.2) == '08:46.200'


def test_track_selector_search_is_bounded_and_preserves_data(qtbot):
    combo = TrackSelector()
    qtbot.addWidget(combo)
    combo.addItem('Mean', None)
    for number in range(1, 1000):
        combo.addItem(f'TR{number:03}', f'TR{number:03}')
    combo.show()
    combo.showPopup()
    assert combo.view().height() <= 290
    combo.hidePopup()
    combo.completer().setCompletionPrefix('TR998')
    assert combo.completer().completionCount() == 1
    assert combo.completer().currentCompletion() == 'TR998'
    combo.setCurrentIndex(combo.findText(combo.completer().currentCompletion()))
    assert combo.currentData() == 'TR998'
    combo.setEditText('Not a recorded track')
    combo.lineEdit().editingFinished.emit()
    assert combo.currentText() == 'TR998' and combo.currentData() == 'TR998'



def test_existing_velocity_edit_preserves_all_non_velocity_fields(window):
    configuration = small_configuration()
    configuration.vessels[0].display_name = 'Keep this name'
    set_scenario(window, configuration)
    window.spaces.setCurrentIndex(1)
    original = deepcopy(window.editor.configuration.vessels[0])
    window._edit_velocity_vector(original.truth_id)
    assert window._placement_kind == 'edit_vector'
    assert window.cancel_tool_action.isEnabled()
    window._submit_vessel_vector(9999., 8888., 7., 90.)
    actual = window.editor.configuration.vessels[0]
    expected = deepcopy(original)
    expected.initial_state[1], expected.initial_state[3] = 7., 7.*math.cos(math.pi/2)
    assert actual == expected
    assert window.sim_map.interaction_mode == 'select'
    assert not window.cancel_tool_action.isEnabled()


def test_four_aoi_series_filter_and_hidden_metrics_row_header(window, cursor_page, qtbot):
    pane = window.analysis
    assert pane.metrics.verticalHeader().isHidden()
    assert pane.event_filter.findData('reference') >= 0
    assert pane.event_filter.itemText(pane.event_filter.findData('reference')) == tr('Simulated reference')
    page = cursor_page
    age = select_age(page, qtbot)
    assert {s.attribute for s in age.entries} == set(ATTRIBUTES)
    evolution_chart = page.add(replace(age.spec.query, evolution=True))
    qtbot.waitUntil(lambda: not page.jobs.pending, timeout=10000)
    for panel, expected in ((age, 1), (evolution_chart, 2)):
        page.activate(panel)
        query, entries = panel.spec.query, panel.entries
        ais = [s for s in entries if s.attribute == 'ais_position']
        assert len(ais) == expected
        hidden = set()
        for series in ais:
            toggle_series(page, qtbot, series)
            hidden.add(series.key)
            assert panel.spec.hidden == panel.chart._hidden == hidden
            assert not panel.spec.highlighted and panel.spec.query == query
            assert panel.entries is entries and 'ais_position' in query.attributes
            assert {s.source.key for s in panel.chart._readout_rows} == {s.key for s in entries} - hidden
        for series in ais:
            toggle_series(page, qtbot, series)
        assert not panel.spec.hidden and not panel.chart._hidden
        assert {s.source.key for s in panel.chart._readout_rows} == {s.key for s in entries}


def test_zero_vector_horizon_cannot_leave_a_phantom_existing_edit(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    window.sim_map.set_preferences({'vector_seconds': 0.})
    with pytest.raises(ValueError):
        window._edit_velocity_vector(window.editor.configuration.vessels[0].truth_id)
    assert window._placement_kind is None and window._vector_edit_vessel is None
    assert window.sim_map.interaction_mode == 'select'
    assert not window.cancel_tool_action.isEnabled()


def test_cancel_action_tracks_actual_operation_not_status_text(window):
    window.spaces.setCurrentIndex(1)
    window._tool_instruction_changed('An unrelated status')
    assert not window.cancel_tool_action.isEnabled()
    window.sim_map.set_interaction_mode('measure')
    assert window.cancel_tool_action.isEnabled()
    assert window.cancel_tool_action.text() == tr('Cancel measurement')
    window.cancel_tool()
    assert not window.cancel_tool_action.isEnabled()


def test_global_cancel_covers_empty_route_and_staged_freehand_preview(window):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    window.editor.select_object('vessel', window.editor.configuration.vessels[0].truth_id)
    assert window.editor.begin_route_drawing()
    assert window.cancel_tool_action.isEnabled()
    window.cancel_tool()
    assert 'route_draft' not in window.editor._input_errors
    assert window.editor.request_freehand_route()
    window.editor.handle_freehand_route([(0., 0.), (100., 0.), (100., 100.)])
    window.sim_map.set_interaction_mode('select')
    assert window.cancel_tool_action.isEnabled()
    assert window.cancel_tool_action.text() == tr('Cancel route')
    window.cancel_tool()
    assert window.editor._route_preview is None
    assert not window.cancel_tool_action.isEnabled()


def test_source_table_exposes_exact_session_time_and_real_age(window):
    window._fill_sources_table(window.sources_table, [{'source_id': 'test-radar', 'name': 'Radar', 'kind': 'radar',
        'last_received_at': 39.100055, 'last_detection_received_at': 35.100055,
        'observation_age_wall_seconds': 75.8600001}])
    assert window.sources_table.item(0, 3).text() == tr('Relative')+' 39.100 s'
    assert '39.100 s' in window.sources_table.item(0, 3).toolTip()
    assert window.sources_table.item(0, 4).text() == tr('Relative')+' 35.100 s'
    assert '75,9 s' in window.sources_table.item(0, 4).toolTip()


@pytest.mark.parametrize('kind', ['sensor', 'vessel'])
@pytest.mark.parametrize('cancel_method', ['menu', 'escape'])
def test_cancel_placement_clears_map_and_editor_intent(window, qtbot, kind, cancel_method):
    set_scenario(window, small_configuration())
    window.spaces.setCurrentIndex(1)
    item = (window.editor.configuration.sensors[0] if kind == 'sensor'
            else window.editor.configuration.vessels[0])
    identifier = item.source_id if kind == 'sensor' else item.truth_id
    window.editor.select_object(kind, identifier)
    original = deepcopy(window.editor.configuration)
    window.editor.request_placement(kind)
    assert window.cancel_tool_action.text() == tr('Cancel placement')
    assert window.cancel_tool_action.isEnabled()
    if cancel_method == 'menu':
        window.cancel_tool_action.trigger()
    else:
        qtbot.keyClick(window.sim_map, QtCore.Qt.Key.Key_Escape)
    assert window.sim_map.interaction_mode == 'select'
    assert window.editor._pending_action is None
    assert not window.cancel_tool_action.isEnabled()
    window.editor.handle_map_click(5000., 6000.)
    assert window.editor.configuration == original
