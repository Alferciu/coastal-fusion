"""Console drawing deadlines, compact labels and local legend controls."""
from copy import deepcopy
from dataclasses import replace
from itertools import combinations
import math

import pytest
from PySide6 import QtCore, QtWidgets

from coastal_fusion.desktop_controls import load_presentation
from coastal_fusion.i18n import language, set_language, tr
from coastal_fusion.map_view import TRACK_CIRCLE_PEN_WIDTH
from tests.maps.test_map_view import experiment, map_widget, track
from tests.maps.test_map_layers_and_symbols import report_scene
from tests.maps.test_map_gesture_regressions import settle
from tests.desktop.test_product_workflow import window


@pytest.mark.parametrize("active", [False, True])
def test_terminal_console_reports_exhaust_their_original_budget_with_frozen_clock(map_widget, monkeypatch, active):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    _, result = report_scene(map_widget)
    # No associated track is required to display or expire a received report.
    result.reports[:] = [replace(report, track_number=None, association="unassociated")
                         for report in result.reports]
    map_widget.note_report_updates(result.reports)
    original = deepcopy(result.to_dict())
    map_widget.set_console_reception_active(active, completed=True)
    assert {record.kind for record, *_ in map_widget._visible_reports()} == {"radar", "ais", "eoir"}
    now[0] = 127.9
    map_widget.refresh()
    assert map_widget._visible_reports()
    now[0] = 128.1
    map_widget.refresh()
    assert not map_widget._visible_reports()
    assert not any(map_widget.items_by_layer.get(kind) for kind in ("radar", "ais", "eoir"))
    assert map_widget.presentation_now == 10.
    assert result.to_dict() == original


def test_terminal_inactive_console_repaints_without_receiving_or_publishing(map_widget, qtbot):
    _, result = report_scene(map_widget, history=.05)
    map_widget.set_clock_time(8.)
    original = deepcopy(result.to_dict())
    map_widget.set_console_reception_active(False, completed=True)
    assert map_widget.items_by_layer.get("eoir")
    qtbot.waitUntil(lambda: not any(map_widget.items_by_layer.get(kind)
                                  for kind in ("radar", "ais", "eoir")), timeout=1000)
    assert not map_widget._presentation_timer.isActive()
    assert result.to_dict() == original and map_widget.presentation_now == 8.


def test_explicit_console_pause_freezes_visual_budget_even_without_reception(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    report_scene(map_widget)
    map_widget.set_console_reception_active(False, completed=True)
    now[0] = 110.
    map_widget.set_console_reception_active(False, completed=True, paused=True)
    now[0] = 1000.
    assert map_widget._observation_display_now() == 20.
    assert map_widget._visible_reports()
    map_widget.set_console_reception_active(False, completed=True)
    now[0] = 1018.1
    map_widget.refresh()
    assert not map_widget._visible_reports()


def test_expired_console_report_stays_in_history_without_reviving_the_marker(map_widget, monkeypatch):
    import coastal_fusion.map_view as module
    now = [100.]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    _, result = report_scene(map_widget)
    now[0] = 1000.
    map_widget.refresh()
    assert map_widget._visible_reports()  # Analysis has no Console clock contract.
    map_widget.set_console_reception_active(False, completed=True)
    now[0] += 30.
    map_widget.refresh()
    assert not map_widget._visible_reports()
    map_widget.set_selected_report("received-eoir")
    assert not map_widget.items_by_layer.get("eoir")
    assert not map_widget.items_by_layer.get("selected_report")
    assert map_widget.selected_report == "received-eoir"
    assert len(result.reports) == 3


@pytest.mark.parametrize("language", ["es_ES", "en_GB"])
@pytest.mark.parametrize("state,spanish,origin,layer", [
    ("Candidate", "Candidata", 10., "candidates"),
    ("Updated", "Actualizada", 9., "confirmed"),
    ("Prediction", "Predicción", 0., "predictions"),
    ("LOST", "LOST", 0., "predictions"),
])
def test_compact_track_label_keeps_confirmation_in_scientific_data(map_widget, state, spanish, origin, layer, language):
    config, result = experiment()
    current = replace(track(confirmed=state != "Candidate"), predicted=True, last_kinematic_at=origin,
                      report_ids=tuple(f"long-report-{i}" for i in range(500)))
    result.snapshots[1] = replace(result.snapshots[1], tracks=(current,))
    map_widget.set_track_status_policy(prediction_cycles=0 if state == "LOST" else 3)
    original = deepcopy(result.to_dict())
    set_language(language, persist=False)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    label = spanish if language == "es_ES" else state
    assert map_widget.display_track_status(current) == state
    assert map_widget._track_label(current).splitlines()[0] == "TR001 · " + label
    assert label in map_widget._legend.text()
    tooltip = map_widget._point_batches[layer][0][7]
    assert "500" in tooltip and "long-report-" not in tooltip
    assert current.confirmed is (state != "Candidate") and result.to_dict() == original


@pytest.mark.parametrize("locale,prefix", [("en_GB", "Last measurement"), ("es_ES", "Última medida")])
def test_projection_age_uses_the_viewed_publication_and_survives_rewind(map_widget, locale, prefix):
    config, result = experiment()
    timeline = [(300., "confirmed"), (301., "coasting"), (540., "lost")]
    support = {"source": {"expected_until": 300.5, "lost_at": 530., "drop_at": 540.}}
    result.snapshots[:] = [
        replace(result.snapshots[0], time=stamp, tracks=(replace(
            track(time=stamp), status=phase, predicted=True, last_kinematic_at=288.5, internal_time=290.,
            position_aoi=stamp-288.5, maintenance=support["source"], kinematic_supports=support),))
        for stamp, phase in timeline
    ]
    before = result.semantic_fingerprint()
    map_widget.set_track_status_policy()
    map_widget.set_preferences({"label_fields": ["number", "aoi"]})
    old_language = language()
    try:
        set_language(locale, persist=False)
        for index, value in ((0, None), (1, "00:12"), (2, "04:11"), (1, "00:12")):
            frame = result.snapshots[index]
            map_widget.update_scene(frame, result, config, index)
            map_widget.set_clock_time(925.7)
            text = map_widget._track_label(frame.tracks[0])
            if value is None:
                assert prefix not in text and "AoI 11.5 s" in text
            else:
                assert text.splitlines()[-1] == f"{prefix}: {value}"
                assert "AoI" not in text
        later = replace(track(time=4000.75), status="lost", predicted=True, last_kinematic_at=0.,
                        maintenance={"expected_until": 2500., "lost_at": 3900., "drop_at": 4100.},
                        kinematic_supports=support)
        assert map_widget._track_label(later).splitlines()[-1] == f"{prefix}: 01:06:40"
        assert prefix not in map_widget._track_label(replace(later, confirmed=False))
    finally:
        set_language(old_language, persist=False)
    assert result.semantic_fingerprint() == before


def test_dense_age_labels_keep_visible_symbols_and_non_overlapping_text(map_widget, qtbot):
    config, result = experiment()
    map_widget.resize(730, 275)
    map_widget.set_track_status_policy()
    anchor = QtCore.QPointF(1250., 500.)
    deadlines = {"expected_until": 10., "lost_at": 30., "drop_at": 36.}
    twins = tuple(replace(track(25, anchor.x(), anchor.y(), f"TR{i:03d}"), status="coasting",
                          predicted=True, last_kinematic_at=0., position_aoi=25.,
                          maintenance=deadlines, kinematic_supports={"source": deadlines})
                  for i in range(1, 21))
    result.snapshots[1] = replace(result.snapshots[1], time=25., tracks=twins)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    map_widget.setRange(xRange=(0, 2500), yRange=(0, 1000), padding=0)
    view = map_widget.getViewBox()
    name = tr("Last measurement: {age}", age="00:25")
    for preferences, minimum_labels in (
            ({}, 0),
            ({"show_legend": False, "layers": {"coast": False, "geographic_labels": False, "sensors": False}}, 2)):
        # A compact map can have no clear space after its overlays are reserved.
        # Verify placement with that space freed and hover access in both cases.
        map_widget.set_preferences(preferences)
        settle(map_widget, qtbot)
        bounds = view.sceneBoundingRect()
        assert view.viewRect().contains(anchor)
        map_widget.refresh()
        boxes = [item for item in map_widget.items_by_layer.get("labels", ()) if hasattr(item, "number")]
        assert minimum_labels <= len(boxes) < len(twins)
        assert all(bounds.contains(item.sceneBoundingRect()) and name in item.toPlainText() for item in boxes)
        assert all(not a.sceneBoundingRect().intersects(b.sceneBoundingRect()) for a, b in combinations(boxes, 2))
        symbols = map_widget._point_batches["predictions"]
        assert len(symbols) == len(twins) and all(name in symbol[7] for symbol in symbols)


@pytest.mark.parametrize("phase,expected_until,lost_at", [
    ("Updated", 12., 20.), ("Prediction", 8., 20.), ("LOST", 6., 9.),
])
@pytest.mark.parametrize("velocity", [(0.255, 0.031), (-8., -3.), (0., 4.)])
def test_velocity_leaves_the_marker_at_both_zooms_and_keeps_its_endpoint(
        map_widget, qtbot, phase, expected_until, lost_at, velocity):
    config, result = experiment()
    view = map_widget.getViewBox()
    center = (1000., 500.)
    horizon = 60.
    deadlines = {"expected_until": expected_until, "lost_at": lost_at, "drop_at": 30.}
    current = replace(track(), state=(center[0], velocity[0], center[1], velocity[1]),
                      predicted=True, last_kinematic_at=5., maintenance=deadlines,
                      kinematic_supports={"source": deadlines})
    result.snapshots[1] = replace(result.snapshots[1], tracks=(current,))
    before = result.semantic_fingerprint()
    map_widget.set_track_status_policy()
    map_widget.set_preferences({"vector_seconds": horizon, "label_offsets": {current.number: [70, -55]}})
    map_widget.set_selected_track(current.number)
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    assert map_widget.display_track_status(current) == phase
    end = tuple(position + component * horizon for position, component in zip(center, velocity))
    radius = (map_widget.preferences["symbol_size"] + 7 + TRACK_CIRCLE_PEN_WIDTH) / 2
    for extent in (100., 5000.):
        map_widget.setRange(xRange=(1000.-extent, 1000.+extent), yRange=(500.-extent, 500.+extent), padding=0)
        settle(map_widget, qtbot)
        map_widget.refresh()
        origin = view.mapViewToScene(QtCore.QPointF(*center))

        def distance(point):
            delta = view.mapViewToScene(QtCore.QPointF(*point)) - origin
            return math.hypot(delta.x(), delta.y())

        def segment_distance(first, last):
            start = view.mapViewToScene(QtCore.QPointF(*first)) - origin
            step = view.mapViewToScene(QtCore.QPointF(*last)) - origin - start
            length_squared = QtCore.QPointF.dotProduct(step, step)
            if not length_squared:
                return math.hypot(start.x(), start.y())
            fraction = min(1., max(0., -QtCore.QPointF.dotProduct(start, step) / length_squared))
            nearest = start + step * fraction
            return math.hypot(nearest.x(), nearest.y())

        lines = {layer: line for (layer, *_), batches in map_widget._line_batches.items()
                 for line in batches if layer in {"velocity", "velocity_heads", "labels", "history"}}
        assert distance(lines["labels"][0]) >= radius
        if distance(end) <= radius + .55:
            assert "velocity" not in lines and "velocity_heads" not in lines
        else:
            first, tip = lines["velocity"]
            assert tip == pytest.approx(end)
            assert distance(first) == pytest.approx(radius + .55)
            dx, dy = first[0] - center[0], first[1] - center[1]
            assert dx * velocity[1] - dy * velocity[0] == pytest.approx(0., abs=1e-10)
            assert dx * velocity[0] + dy * velocity[1] > 0
            assert all(distance(point) >= radius for point in lines["velocity_heads"])
        if phase != "Updated" and "history" in lines:
            vertices = lines["history"]
            trail_clearance = radius + .55 + 3.
            finite = [all(map(math.isfinite, point)) for point in vertices]
            assert all(distance(point) >= trail_clearance - 1e-8 for point, valid in zip(vertices, finite) if valid)
            assert all(segment_distance(vertices[index], vertices[index+1]) >= trail_clearance - 1e-8
                       for index in range(len(vertices)-1) if finite[index] and finite[index+1])
    assert result.semantic_fingerprint() == before


def test_legend_keeps_drop_to_the_right_of_lost_when_pair_fits(map_widget):
    map_widget.set_track_status_policy()
    legend = map_widget._legend
    original_style = legend.styleSheet()
    try:
        for pixels in (9, 11, 13):
            # Exercise only this legend's font. A fixed 140 px requirement
            # incorrectly assumed the two entries fit under every app font.
            legend.setStyleSheet(original_style+f"; font-size: {pixels}px;")
            legend.ensurePolished()
            metrics = legend.fontMetrics()
            # The layout aligns complete grid cells rather than flowing two labels
            # with unrelated widths. A single-column grid is valid when two
            # complete cells do not fit; terminal states keep normal row order.
            for width in (430, 300, 210, 160, 110):
                legend.setMaximumWidth(width)
                cells, _ = legend._grid_cells()
                lost = next(cell["rect"] for cell in cells if cell["text"] == tr("LOST"))
                drop = next(cell["rect"] for cell in cells if cell["text"] == tr("DROP"))
                if lost.width()*2 <= width-10:
                    assert lost.top() == drop.top()
                    assert drop.left() >= lost.right()
                else:
                    assert drop.top() >= lost.bottom()
                    assert drop.left() == lost.left()
                assert not lost.intersects(drop)
                assert lost.left() >= 5 and drop.right() <= width-5
    finally:
        legend.setStyleSheet(original_style)


def test_legend_button_matches_presentation_preferences(map_widget, qtbot):
    assert map_widget._legend.isVisible()
    assert not map_widget._legend.toolTip()
    button = map_widget._legend_button
    assert button.isVisible() and button.isChecked()
    assert button.text() == "L" and button.toolTip() == tr("Hide map legend")
    with qtbot.waitSignal(map_widget.legend_visibility_changed) as changed:
        qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    assert changed.args == [False]
    assert map_widget._legend.isHidden()
    assert not button.isChecked() and button.toolTip() == tr("Show map legend")
    map_widget.set_preferences({"show_legend": True})
    assert map_widget._legend.isVisible() and button.isChecked()
    map_widget.set_simulator_context(True)
    assert map_widget._legend.isHidden() and button.isHidden()
    assert map_widget._auto_fit_button.isVisible()


def test_map_auto_fit_and_legend_preferences_remain_independent(window, qtbot):
    window.resize(1200, 800)
    console = window.console_map
    analysis = window.analysis.map
    qtbot.waitUntil(console._legend.isVisible)
    assert "IGN/SCNE" in console._attribution.text() and "href=" in console._attribution.text()
    qtbot.mouseClick(console._legend_button, QtCore.Qt.MouseButton.LeftButton)
    assert not load_presentation()["show_legend"]
    assert not console._legend_button.isChecked() and not analysis._legend_button.isChecked()
    assert console._legend.isHidden()
    origin = console._origin()
    console.auto_fit()
    expected = console.camera_state()
    console.setRange(xRange=(1000, 1100), yRange=(2000, 2100), padding=0)
    assert console.camera_state()["meters_per_pixel"] != expected["meters_per_pixel"]
    button = console._auto_fit_button
    assert button.text() == "A" and button.toolTip() == tr("Auto fit")
    qtbot.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
    actual = console.camera_state()
    assert actual["center"] == pytest.approx(expected["center"])
    assert actual["meters_per_pixel"] == pytest.approx(expected["meters_per_pixel"])
    assert console._origin() == origin and not load_presentation()["show_legend"]
    qtbot.mouseClick(console._legend_button, QtCore.Qt.MouseButton.LeftButton)
    assert load_presentation()["show_legend"]
    assert console._legend_button.isChecked() and analysis._legend_button.isChecked()


def test_track_label_double_click_requests_associated_reports_without_mutation(map_widget, qtbot):
    config, result = experiment()
    original = deepcopy(result.to_dict())
    map_widget.update_scene(result.snapshots[1], result, config, 1)
    label = next(item for item in map_widget.items_by_layer["labels"] if hasattr(item, "number"))
    position = map_widget.mapFromScene(label.sceneBoundingRect().center())
    with qtbot.waitSignal(map_widget.track_reports_requested) as signal:
        qtbot.mouseDClick(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton,
            pos=position)
        # QTest's standalone double-click omits the final release; the scene
        # dispatches its completed click only when that release arrives.
        qtbot.mouseRelease(map_widget.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=position)
    assert signal.args == ["TR001"] and map_widget.selected_track == "TR001"
    assert result.to_dict() == original
