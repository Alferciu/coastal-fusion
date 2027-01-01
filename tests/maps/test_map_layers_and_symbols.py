"""Local presentation changes keep received records and tracker state intact."""
from copy import deepcopy
from dataclasses import replace

import pytest
from PySide6 import QtCore, QtGui

from coastal_fusion.i18n import tr
from coastal_fusion.domain import ReportRecord
from coastal_fusion.map_view import (
    SOURCE_SYMBOLS, TRACK_GREEN, TRACK_LOST, TRACK_PREDICTION, track_appearance,
)
from tests.maps.test_map_view import experiment, map_widget, track


@pytest.mark.parametrize("confirmed", [False, True])
def test_prediction_is_purple_hollow_with_dashed_outer_ring(map_widget, confirmed):
    config, result = experiment()
    prediction = replace(track(), confirmed=confirmed, predicted=True)
    result.snapshots[1] = replace(result.snapshots[1], tracks=(prediction,))
    original = deepcopy(result.to_dict())
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    point = map_widget._point_batches["predictions"][0]
    assert point[2] == "o"
    assert point[4] == QtGui.QColor(TRACK_PREDICTION).rgba()
    assert not point[6]
    ring = map_widget.items_by_layer["prediction_state"][0]
    assert ring.pen().capStyle() == QtCore.Qt.PenCapStyle.FlatCap
    assert ring.pen().color() == QtGui.QColor(TRACK_PREDICTION)
    assert sum(ring.path().elementAt(index).isMoveTo()
               for index in range(ring.path().elementCount())) == 4
    assert prediction.confirmed is confirmed
    assert (tr("Confirmed") not in map_widget._track_label(prediction) if confirmed
            else tr("Candidate") in map_widget._track_label(prediction))
    assert tr("Prediction") in map_widget._track_label(prediction)
    assert result.to_dict() == original


def test_prediction_legend_matches_map_and_other_track_symbols_are_preserved(map_widget):
    legend = next(entries for title, entries in map_widget._legend._groups if title == tr("Tracks"))
    assert ("prediction", TRACK_PREDICTION, False, tr("Prediction")) in legend
    assert track_appearance(False) == ("o", TRACK_GREEN, False, False)
    assert track_appearance(True) == ("o", TRACK_GREEN, True, False)
    assert track_appearance(True, predicted=True, lost=True) == ("o", TRACK_LOST, False, False)


def test_ais_report_keeps_square_instead_of_ambiguous_direction_triangle():
    # The sensor/EOIR family already contains triangles; course arrows are
    # directional. A fixed upward triangle would add an apparent direction to
    # a source report without encoding a measured course.
    assert SOURCE_SYMBOLS == {"radar": "+", "ais": "s", "eoir": "t1"}


def report_scene(widget, *, history=30.):
    config, result = experiment()
    result.reports = [ReportRecord(f"received-{sensor.kind}", sensor.source_id, sensor.kind, 7., 7., 0.,
        sent_at=7., received_at=8., incorporated_at=10., decision_at=10., status="incorporated",
        association="confirmed_update", track_number="TR001",
        values=(1000., 500.) if sensor.kind == "ais" else (.3, 1100.) if sensor.kind == "radar" else (.3,))
        for sensor in config.sensors]
    widget.set_preferences({"observation_history_seconds": history})
    widget.update_scene(result.snapshots[1], result, config, 1)
    return config, result


def test_completed_recent_reports_expire_without_advancing_science(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    _, result = report_scene(map_widget)
    original = deepcopy(result.to_dict())
    map_widget.set_console_reception_active(True, completed=True)
    assert {item[0].kind for item in map_widget._visible_reports()} == {"radar", "ais", "eoir"}
    now[0] = 127.9
    map_widget.refresh()
    assert map_widget._visible_reports()  # The original 30 s budget has 0.1 s left.
    now[0] = 128.1
    map_widget.refresh()
    assert not map_widget._visible_reports()
    assert not any(map_widget.items_by_layer.get(kind) for kind in ("radar", "ais", "eoir"))
    assert map_widget.presentation_now == 10.
    assert result.to_dict() == original and len(result.reports) == 3


def test_active_reception_and_pause_do_not_age_reports_by_wall_time(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_console_reception_active(True)
    now[0] = 200.
    map_widget.refresh()
    assert map_widget._visible_reports()
    map_widget.set_console_reception_active(True, completed=True, paused=True)
    now[0] = 1200.
    map_widget.refresh()
    assert map_widget._observation_display_now() == 10.
    assert map_widget._visible_reports()
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 1228.1
    map_widget.refresh()
    assert not map_widget._visible_reports()


def test_stopping_reception_keeps_completed_report_expiry_and_never_resurrects_reports(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 110.
    map_widget.set_console_reception_active(False, completed=True)
    now[0] = 1000.
    map_widget.refresh()
    assert map_widget._observation_display_now() == 910.
    assert not map_widget._visible_reports()
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 1018.1
    map_widget.refresh()
    assert not map_widget._visible_reports()
    map_widget.set_console_reception_active(False, completed=True)
    now[0] = 2000.
    map_widget.refresh()
    assert not map_widget._visible_reports()


def test_replay_reports_and_explicit_selection_remain_available(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    _, result = report_scene(map_widget)
    now[0] = 1000.
    map_widget.refresh()
    assert map_widget._console_reception_active is None
    assert map_widget._visible_reports()  # Historical inspection uses recorded time.
    map_widget.set_clock_time(40.)
    map_widget.refresh()
    assert not map_widget._visible_reports()
    map_widget.set_selected_report("received-radar")
    assert map_widget.items_by_layer.get("radar")
    assert map_widget.items_by_layer.get("selected_report")
    assert len(result.reports) == 3


def test_final_report_display_clock_uses_maximum_not_sum(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 105.
    map_widget.set_clock_time(20.)
    assert map_widget._observation_display_now() == 20.  # max(20, 10+5), not 25.
    now[0] = 112.
    assert map_widget._observation_display_now() == 22.
    assert map_widget.presentation_now == 20.


def test_accelerated_tail_preserves_visual_age_and_pause_at_the_clock_handoff(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    _, result = report_scene(map_widget)
    original = deepcopy(result.to_dict())
    map_widget.set_console_reception_active(True, completed=True, clock_advancing=True, rate=10.)
    now[0] = 102.6
    map_widget.set_clock_time(30.)  # A hidden Console has not drawn the receiver's final logical tick.
    map_widget.set_console_reception_active(True, completed=True, clock_time=36.)
    map_widget.set_selected_report('received-ais')
    assert map_widget._observation_display_now() == 36.
    now[0] += .1
    map_widget.set_console_reception_active(True, completed=True, paused=True)
    assert map_widget._observation_display_now() == pytest.approx(37.)
    assert 0. < QtGui.QColor.fromRgba(map_widget._point_batches['ais'][0][4]).alphaF() < 1.
    now[0] = 500.
    assert map_widget._observation_display_now() == pytest.approx(37.)
    map_widget.set_console_reception_active(True, completed=True)
    now[0] += .11
    map_widget.refresh()
    assert not map_widget._visible_reports()
    assert not any(map_widget.items_by_layer.get(layer) for layer in ('ais', 'radar', 'eoir', 'selected_report'))
    assert map_widget.presentation_now == 30. and result.to_dict() == original


def test_report_display_age_cannot_reveal_future_decisions(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_clock_time(8.)
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 105.
    assert map_widget._observation_display_now() == 13.
    reports = map_widget._visible_reports()
    assert reports and all(item[2] == "pending" for item in reports)
    assert all(item[1]["incorporated_at"] is None for item in reports)
    assert map_widget.presentation_now == 8.


def test_new_execution_resets_terminal_report_display_anchor(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_console_reception_active(True, completed=True)
    now[0] = 200.
    assert not map_widget._visible_reports()
    config, result = experiment()
    result.run_id = "different-execution"
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert not map_widget._console_reports_completed
    assert map_widget._observation_display_now() == 10.
    assert map_widget._visible_reports()
    map_widget.reset_session()
    assert map_widget._console_report_anchor is None


def test_completed_report_expiry_repaints_without_another_received_message(map_widget, qtbot):
    _, result = report_scene(map_widget, history=.05)
    map_widget.set_clock_time(8.)
    original = deepcopy(result.to_dict())
    map_widget.set_console_reception_active(True, completed=True)
    assert map_widget.items_by_layer.get("radar")
    qtbot.waitUntil(lambda: not map_widget.items_by_layer.get("radar"), timeout=1000)
    assert not map_widget.items_by_layer.get("ais") and not map_widget.items_by_layer.get("eoir")
    assert map_widget.presentation_now == 8. and result.to_dict() == original
    assert not map_widget._presentation_timer.isActive()
