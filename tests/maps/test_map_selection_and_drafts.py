"""Only an explicit editor gesture creates a draft."""
from copy import deepcopy
from dataclasses import replace
import math

from PySide6 import QtCore, QtWidgets
import pytest

from coastal_fusion.map_view import MapWidget
from coastal_fusion.offline_atlas import OfflineAtlas, display_lines
from tests.maps.test_map_gesture_regressions import scene


@pytest.fixture
def widget(qtbot):
    current = MapWidget()
    qtbot.addWidget(current)
    current.resize(950, 700)
    current.show()
    qtbot.waitExposed(current)
    qtbot.wait(30)
    yield current
    current.close()


def pixel(widget, east, north):
    return widget.mapFromScene(widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def vector_editor(widget):
    widget.set_simulator_context(True)
    widget.set_editing_enabled(True)
    widget.setRange(xRange=(-100, 500), yRange=(-100, 500), padding=0)
    widget.set_interaction_mode('create_vessel_vector')


def test_track_label_disappears_with_its_off_view_anchor_then_returns(widget, qtbot):
    config, result, frame = scene()
    original = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    widget.setRange(xRange=(500, 1700), yRange=(100, 1100), padding=0)
    widget.refresh()
    labels = list(widget.items_by_layer.get('labels', []))
    assert labels and any(item.isVisible() for item in labels)
    widget.setRange(xRange=(-200, 200), yRange=(-200, 200), padding=0)
    widget.refresh()
    assert not widget.items_by_layer.get('labels')
    assert all(not item.isVisible() for item in labels)
    assert widget.snapshot.tracks == frame.tracks
    widget.setRange(xRange=(500, 1700), yRange=(100, 1100), padding=0)
    widget.refresh()
    assert widget.items_by_layer.get('labels')
    widget.set_preferences({'layers': {'tracks': False}})
    assert not widget.items_by_layer.get('labels')
    assert result.semantic_fingerprint() == original
    widget.reset_session()
    assert not widget.items_by_layer.get('labels')


def drop_scene(widget, duration=5, *, recorded_duration=None):
    config, result, frame = scene()
    track = replace(frame.tracks[0], time=25, last_kinematic_at=0)
    frame = replace(frame, time=25, tracks=(track,))
    empty = replace(frame, time=30, tracks=())
    result.snapshots = [frame, empty]
    if recorded_duration is not None:
        result.control_messages = [dict(kind="track_expired", track_number=track.number,
                                        time=30., visual_lifetime_s=recorded_duration)]
    widget.set_track_status_policy(drop_seconds=duration)
    widget.set_clock_time(25)
    widget.update_scene(frame, result, config, 0)
    widget.set_clock_time(30)
    widget.update_scene(empty, result, config, 1)
    return result, empty


def test_stopped_console_drop_repaints_itself_without_advancing_science(widget, qtbot):
    result, frame = drop_scene(widget, .05)
    original = result.semantic_fingerprint()
    widget.set_console_reception_active(True)
    assert widget.items_by_layer.get('dropped_tracks')
    widget.set_console_reception_active(False)
    qtbot.waitUntil(lambda: not widget.items_by_layer.get('dropped_tracks'), timeout=1000)
    assert widget.presentation_now == 30
    assert widget.snapshot == frame and widget.snapshot.tracks == ()
    assert result.semantic_fingerprint() == original
    assert not widget._presentation_timer.isActive()


def test_drop_wall_deadline_is_not_reset_by_refresh_or_stop_polling(widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    result, _ = drop_scene(widget)
    original = result.semantic_fingerprint()
    widget.set_console_reception_active(False)
    now[0] = 104.
    widget.set_console_reception_active(False)
    widget.refresh()
    assert widget.dropped_track_marks()
    now[0] = 105.1
    widget.refresh()
    assert not widget.dropped_track_marks()
    assert widget.presentation_now == 30 and result.semantic_fingerprint() == original


def test_pause_and_analysis_drop_use_only_their_logical_clock(widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    drop_scene(widget)
    assert widget._console_reception_active is None  # Historical Analysis by default.
    now[0] += 100
    assert widget.dropped_track_marks()
    widget.set_console_reception_active(True, paused=True)  # F6 pauses science, not TCP reception.
    now[0] += 100
    widget.refresh()
    assert widget.dropped_track_marks()
    widget.set_clock_time(35)
    widget.refresh()
    assert not widget.dropped_track_marks()


def test_completed_test_tail_drop_expires_with_reception_still_active(widget, qtbot):
    result, _ = drop_scene(widget, recorded_duration=.05)
    original = result.semantic_fingerprint()
    widget.set_console_reception_active(True)
    qtbot.waitUntil(lambda: not widget.items_by_layer.get('dropped_tracks'), timeout=1000)
    assert widget.presentation_now == 30 and result.semantic_fingerprint() == original


def test_administrative_pause_preserves_remaining_drop_budget(widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    drop_scene(widget, recorded_duration=4.)
    widget.set_console_reception_active(True)
    now[0] = 102.
    widget.set_console_reception_active(True, paused=True)
    now[0] = 202.
    widget.refresh()
    assert widget.dropped_track_marks()
    widget.set_console_reception_active(True, paused=False)
    now[0] = 203.9
    widget.refresh()
    assert widget.dropped_track_marks()
    now[0] = 204.1
    widget.refresh()
    assert not widget.dropped_track_marks()


def test_vector_middle_drag_previews_and_right_confirms_once(widget, qtbot):
    vector_editor(widget)
    start, end = pixel(widget, 0, 0), pixel(widget, 360, 180)
    confirmed = []
    widget.vessel_vector_confirmed.connect(lambda *values: confirmed.append(values))
    qtbot.mousePress(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=start)
    qtbot.mouseMove(widget.viewport(), end)
    qtbot.mouseRelease(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=end)
    assert not confirmed
    assert widget.items_by_layer.get('tool_preview')
    assert '60' in widget.tool_instruction
    actual_start, actual_end = widget._vessel_vector_start, widget._vessel_vector_end
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=pixel(widget, 400, 400))
    assert len(confirmed) == 1 and widget.interaction_mode == 'select'
    east, north, speed, course = confirmed[0]
    assert (east, north) == actual_start
    delta = (actual_end[0]-east, actual_end[1]-north)
    assert speed == pytest.approx(math.hypot(*delta)/60)
    assert course == pytest.approx(math.degrees(math.atan2(*delta)) % 360)
    assert not widget.items_by_layer.get('tool_preview')


def test_null_vector_has_no_invented_east_speed_and_escape_cancels(widget, qtbot):
    vector_editor(widget)
    confirmed, cancelled = [], []
    widget.vessel_vector_confirmed.connect(lambda *values: confirmed.append(values))
    widget.vessel_creation_cancelled.connect(lambda: cancelled.append(True))
    position = pixel(widget, 50, 60)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=position)
    assert any('—' in getattr(item, '_display_text', '') for item in widget.items_by_layer.get('tool_preview', []))
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=position)
    assert confirmed[0][2:] == (0., 0.)
    widget.set_interaction_mode('create_vessel_vector')
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=position)
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
    assert cancelled == [True] and len(confirmed) == 1
    assert not widget.items_by_layer.get('tool_preview')


def test_point_creation_escape_emits_cancel_after_returning_to_selection(widget, qtbot):
    widget.set_simulator_context(True)
    widget.set_editing_enabled(True)
    widget.set_interaction_mode('place_vessel_form')
    cancelled = []
    widget.vessel_creation_cancelled.connect(lambda: cancelled.append(widget.interaction_mode))
    qtbot.keyClick(widget, QtCore.Qt.Key.Key_Escape)
    assert cancelled == ['select']
    widget.cancel_active_tool()
    assert cancelled == ['select']


def test_vector_requires_explicit_stopped_editor_and_does_not_hijack_measure(widget, qtbot):
    confirmed = []
    widget.vessel_vector_confirmed.connect(lambda *values: confirmed.append(values))
    with pytest.raises(ValueError, match='stopped simulator'):
        widget.set_interaction_mode('create_vessel_vector')
    widget.set_simulator_context(True)
    widget.set_editing_enabled(True)
    widget.set_interaction_mode('measure')
    position = pixel(widget, 100, 100)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.MiddleButton, pos=position)
    qtbot.mouseClick(widget.viewport(), QtCore.Qt.MouseButton.RightButton, pos=pixel(widget, 200, 100))
    assert len(widget.measurements) == 1 and not confirmed
    widget.set_interaction_mode('create_vessel_vector')
    widget.set_editing_enabled(False)
    assert widget.interaction_mode == 'select'
    with pytest.raises(ValueError):
        widget.set_interaction_mode('create_vessel_vector')
    assert not confirmed


def test_observation_shapes_preserved_and_confirmed_track_draws_above_them(widget):
    config, result, frame = scene()
    track = frame.tracks[0]
    source = result.reports[-1]
    result.reports = [replace(source, values=(math.atan2(track.state[2], track.state[0]),
                                             math.hypot(track.state[0], track.state[2])))]
    original = result.semantic_fingerprint()
    widget.update_scene(frame, result, config)
    report_item = widget.items_by_layer['radar'][0]
    track_item = widget.items_by_layer['confirmed'][0]
    assert report_item._point_signature[0][2] == '+'
    assert report_item._point_signature[0][6] is True
    assert track_item.zValue() > report_item.zValue()
    assert not widget._legend.toolTip()
    widget.selected_report = source.report_id
    widget.refresh()
    assert widget.items_by_layer['report_selection'][0].zValue() > track_item.zValue()
    assert result.semantic_fingerprint() == original


def test_cartographic_exact_precedence_keeps_nearby_distinct_lines_and_inputs():
    features = [dict(kind='coast', points=[(0,0),(1,0),(2,0)]),
                dict(kind='structure', points=[(1,0),(0,0)]),
                dict(kind='port', points=[(0,0),(1,0)]),
                dict(kind='coast', points=[(0,.000000000001),(1,.000000000001)])]
    original = deepcopy(features)
    actual = display_lines(features)
    assert ('structure', ((1.,0.),(0.,0.))) in actual
    assert ('coast', ((1.,0.),(2.,0.))) in actual
    assert ('coast', ((0.,.000000000001),(1.,.000000000001))) in actual
    assert not any(kind == 'port' for kind, _ in actual)
    assert features == original


@pytest.mark.parametrize('bounds', [(-5.4,35.87,-5.27,35.94),(-3.06,35.92,-3.01,35.96),
                                  (-6.34,36.48,-6.24,36.57),(-6.39,36.60,-6.34,36.64)])
@pytest.mark.parametrize('resolution', [2,20,200,1500])
def test_atlas_zones_one_lod_exact_rendering_without_asset_changes(bounds, resolution):
    with OfflineAtlas() as atlas:
        view = atlas.query(bounds, resolution)
        original = deepcopy(view.features)
        lines = display_lines(item for item in view.features if 'points' in item)
        seen = set()
        for _, points in lines:
            for start, end in zip(points, points[1:]):
                key = tuple(sorted((start,end)))
                assert key not in seen
                seen.add(key)
        assert view.features == original
        if resolution < 120:
            assert any(item['kind'] == 'coast' for item in view.features)
        else:
            # Tiny island parts may legitimately be culled at overview scale.
            assert all(item['kind'] not in {'structure', 'port'} for item in view.features)
        assert 'IGN/SCNE' in view.attribution
