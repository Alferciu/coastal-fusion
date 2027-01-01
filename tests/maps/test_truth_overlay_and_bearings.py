"""Reference overlay and selectable angular measurements on the map."""
from dataclasses import replace
import math

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.i18n import tr
from tests.maps.test_map_gesture_regressions import pixel, scene, settle, widget


@pytest.mark.parametrize('width', [160, 210, 300, 430])
def test_reference_legend_does_not_reflow_existing_cells(widget, width):
    widget.set_editing_enabled(False)
    widget.set_track_status_policy()
    widget.set_reference_visibility(False)
    legend = widget._legend
    legend.setMaximumSize(width, 60)
    before = legend._grid_cells()[0]
    widget.set_reference_visibility(True)
    # The widget chooses its maximum from the map again on refresh.
    legend.setMaximumSize(width, 60)
    after = legend._grid_cells()[0]
    assert after[:-2] == before
    heading, vessel = after[-2:]
    assert ''.join(heading['lines']) == tr('Reference') + ':'
    assert ''.join(vessel['lines']) == tr('Vessel')
    assert vessel['text_indent'] == next(cell['text_indent'] for cell in before if cell['style'])
    heading_font = legend.font()
    heading_font.setBold(True)
    vessel_width = vessel['text_indent'] + 4 + legend.fontMetrics().horizontalAdvance(tr('Vessel'))
    required = QtGui.QFontMetrics(heading_font).horizontalAdvance(tr('Reference') + ':') + 12 + vessel_width
    if width - 10 >= vessel_width:
        assert vessel['lines'] == [tr('Vessel')]
    if width - 10 >= required:
        assert heading['rect'].top() == vessel['rect'].top()


def test_nearby_camera_reports_share_a_picker_and_can_select_the_earlier_ray(widget, qtbot, monkeypatch):
    config, result, frame = scene()
    camera = next(source for source in config.sensors if source.kind == 'eoir')
    camera.east, camera.north, camera.max_range_m = 0., 0., 3500.
    first = replace(result.reports[0], report_id='earlier', source_id=camera.source_id,
                    kind='eoir', values=(0.3,), incorporated_at=5.2, decision_at=5.2)
    second = replace(first, report_id='later', observed_at=6, received_at=6.5,
                     incorporated_at=6.8, decision_at=6.8, values=(0.305,))
    result.reports = [first, second]
    widget.set_preferences({'show_legend': False})
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(-100., 4000.), yRange=(-100., 2000.), padding=0.)
    settle(widget, qtbot)
    before = result.semantic_fingerprint()
    menus = []
    monkeypatch.setattr(widget, '_show_picker', menus.append)
    middle_angle = (first.values[0] + second.values[0]) / 2
    ray = next((start, end) for start, end, target in widget._segment_hits if target == ('report', 'earlier'))
    click_distance = 0.65*math.dist(*ray)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
                    pos=pixel(widget, click_distance*math.cos(middle_angle), click_distance*math.sin(middle_angle)))
    assert len(menus) == 1
    actions = menus[0].actions()
    assert len(actions) == 2
    assert all('EO/IR' in action.text() and '°' in action.text() and ' s ' in action.text()
               for action in actions)
    with qtbot.waitSignal(widget.report_selected) as signal:
        next(action for action in actions if action.text().endswith('earlier')).trigger()
    assert signal.args == ['earlier']
    assert widget.selected_report == 'earlier'
    assert any(layer == 'eoir' and width == 2 for layer, _, width, _ in widget._line_batches)
    assert result.semantic_fingerprint() == before
