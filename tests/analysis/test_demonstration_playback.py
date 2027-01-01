"""Analysis reads the recorded TCP demonstration without recomputing tracking."""

from tests.scientific_cases import SCIENTIFIC_FOLDER
import math
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore

from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulation_evaluation import SimulationEvaluator
from coastal_fusion.simulator import SimulatorService


# These numerical checks use the fixed-cadence scenario.
EXAMPLE = SCIENTIFIC_FOLDER / "cartagena_fixed_cadence.json"
ATTRIBUTES = ("position_aoi", "identity_aoi", "classification_aoi")
DISPLAY_ATTRIBUTES = ("radar_position_aoi", "ais_position_aoi", "identity_aoi", "classification_aoi")


@pytest.fixture(scope="module")
def demonstration_recording(tmp_path_factory):
    """One real producer/receiver/evaluator capture shared by all analysis tests."""
    root = tmp_path_factory.mktemp("cartagena-analysis")
    config = ScenarioConfig.load(EXAMPLE)
    receiver = ReceptionService(recording_path=root / "recordings", test_mode=True)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint,
                                 rate=0, clock_step=1, evaluation_sink=SimulationEvaluator(config))
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        path = Path(receiver.recording_path or receiver.last_recording_path)
        assert simulator.state == "completed" and not simulator.error
    finally:
        simulator.stop()
        receiver.stop()
    with RecordingReader(path) as reader:
        frames = [reader.snapshot(index) for index in range(reader.snapshot_count)]
        assert len(reader.reports(limit=5000)) == 636
    return path, config, frames


@pytest.fixture
def analysis(qtbot, demonstration_recording):
    path, _, _ = demonstration_recording
    pane = AnalysisPane({"distance_unit": "NM", "speed_unit": "kt", "coordinate_format": "WGS84"})
    qtbot.addWidget(pane)
    pane.resize(1500, 1000)
    pane.show()
    pane.open_recording(path)
    qtbot.waitUntil(lambda: pane._history_ready)
    yield pane
    pane.close_recording()
    pane.dock_workspace.shutdown()


@pytest.fixture(scope="module")
def kinematic_updates(demonstration_recording):
    path, _, _ = demonstration_recording
    with RecordingReader(path) as reader:
        # The helper requires actual kinematic incorporation actions, not mere
        # arrivals or a duplicate that happens to carry a track number.
        return reader.kinematic_updates()


def expected_ages(frames, attribute, selected=None, updates=()):
    values = []
    origins, index = {}, 0
    for frame in frames:
        while index < len(updates) and updates[index][0] <= frame.time:
            _incorporation, number, kind, origin = updates[index]
            key = (number, kind)
            origins[key] = max(origin, origins.get(key, origin))
            index += 1
        ages = []
        for track in frame.tracks:
            if not (selected is None and track.confirmed or track.number == selected):
                continue
            if attribute in ("radar_position_aoi", "ais_position_aoi"):
                origin = origins.get((track.number, attribute.split("_", 1)[0]))
                age = None if origin is None else frame.time-origin
            else:
                age = getattr(track, attribute)
            if age is not None:
                ages.append(age)
        values.append(sum(ages) / len(ages) if ages else float("nan"))
    return values


def assert_finite_markers(curve, times, values):
    """Rendering can omit gaps; the raw history must retain them separately."""
    expected = [(time, value) for time, value in zip(times, values) if math.isfinite(value)]
    x, y = curve.getData()
    if not expected:
        assert x is None or len(x) == 0
        assert y is None or len(y) == 0
        return
    np.testing.assert_allclose(x, [item[0] for item in expected])
    np.testing.assert_allclose(y, [item[1] for item in expected])


def raw_history(analysis):
    return analysis._history_cache[analysis.aoi_track.currentData()]["ages"]


def test_four_aoi_curves_preserve_recorded_attributes_and_derived_source_origins_without_false_zeros(analysis, demonstration_recording, kinematic_updates):
    _, _, frames = demonstration_recording
    analysis.set_frame(len(frames) - 1)
    assert analysis.aoi_track.currentData() is None
    history = raw_history(analysis)
    assert set(analysis.aoi_curves) == set(DISPLAY_ATTRIBUTES)
    assert set(history.publication) == set(ATTRIBUTES) | set(DISPLAY_ATTRIBUTES)
    for attribute in history.publication:
        x, y = history.publication[attribute]
        np.testing.assert_allclose(x, [frame.time for frame in frames])
        np.testing.assert_allclose(y, expected_ages(frames, attribute, updates=kinematic_updates), equal_nan=True)
        # Initial candidates have no published confirmed attribute mean.
        assert np.isnan(y[0]) and np.isnan(y[1])
        if attribute in analysis.aoi_curves:
            assert_finite_markers(analysis.aoi_curves[attribute], x, y)
    for frame in frames:
        for track in frame.tracks:
            assert track.position_aoi == pytest.approx(frame.time - track.last_kinematic_at)
            for attribute, origin in (("identity_aoi", track.identity_at),
                                      ("classification_aoi", track.classification_at)):
                if origin is None:
                    assert getattr(track, attribute) is None
                else:
                    assert getattr(track, attribute) == pytest.approx(frame.time - origin)


def test_track_selection_keeps_gaps_after_drop_and_absent_classes(analysis, demonstration_recording, kinematic_updates, qtbot):
    _, _, frames = demonstration_recording
    analysis.set_frame(len(frames) - 1)
    for selected in ("TR002", "TR007"):
        index = analysis.aoi_track.findData(selected)
        assert index >= 0
        analysis.aoi_track.setCurrentIndex(index)
        qtbot.waitUntil(lambda: analysis._history_ready)
        history = raw_history(analysis)
        for attribute in history.publication:
            x, y = history.publication[attribute]
            np.testing.assert_allclose(x, [frame.time for frame in frames])
            np.testing.assert_allclose(y, expected_ages(frames, attribute, selected, kinematic_updates), equal_nan=True)
            if attribute in analysis.aoi_curves:
                assert_finite_markers(analysis.aoi_curves[attribute], x, y)
        if selected == "TR002":
            # The original combined-position oracle remains in the raw history
            # even though the panel now separates radar and AIS position.
            x, y = history.publication["position_aoi"]
            assert all(np.isnan(age) for time, age in zip(x, y) if time >= 95)
            for attribute in ("radar_position_aoi", "ais_position_aoi"):
                x, y = history.publication[attribute]
                assert all(np.isnan(age) for time, age in zip(x, y) if time >= 95)
        else:
            assert all(np.isnan(value) for value in history.publication["classification_aoi"][1])
            assert_finite_markers(analysis.aoi_curves["classification_aoi"],
                                  *history.publication["classification_aoi"])
            assert analysis.metrics.item(0, 7).text() == "—"


def test_periodic_class_updates_keep_sawtooth_values_and_independent_position_age(analysis, demonstration_recording, qtbot):
    _, _, frames = demonstration_recording
    analysis.set_frame(len(frames) - 1)
    analysis.aoi_track.setCurrentIndex(analysis.aoi_track.findData("TR001"))
    qtbot.waitUntil(lambda: analysis._history_ready)
    times, ages = raw_history(analysis).publication["classification_aoi"]
    adjacent = [(first, second) for first, second in zip(ages, ages[1:])
                if math.isfinite(first) and math.isfinite(second)]
    assert any(second > first for first, second in adjacent)
    assert any(second < first for first, second in adjacent)
    # Neither interpolation nor smoothing replaces the stored publication ages.
    np.testing.assert_allclose(ages, expected_ages(frames, "classification_aoi", "TR001"), equal_nan=True)
    assert_finite_markers(analysis.aoi_curves["classification_aoi"], times, ages)
    assert any(track.classification_aoi is not None and track.classification_aoi > track.position_aoi
               for frame in frames for track in frame.tracks if track.number == "TR001")


def test_selecting_track_during_playback_preserves_play_state_cursor_and_anchors(analysis):
    analysis.set_frame(13)
    analysis.toggle_play()
    before = (analysis.index, analysis._anchor_time, analysis._anchor_wall)
    assert analysis._playing and analysis.timer.isActive()
    analysis.aoi_track.setCurrentIndex(analysis.aoi_track.findData("TR001"))
    assert (analysis.index, analysis._anchor_time, analysis._anchor_wall) == before
    assert analysis._playing and analysis.timer.isActive()
    analysis.stop_playback()
    analysis.aoi_track.setCurrentIndex(0)
    assert not analysis._playing and not analysis.timer.isActive()
    assert analysis.index == before[0]


def test_analysis_uses_clear_units_and_legend_outside_plot_canvas(analysis, qtbot):
    analysis.set_frame(36)
    qtbot.wait(30)
    assert analysis.gospa_time_axis.unit == analysis.aoi_time_axis.unit == "mm:ss"
    assert analysis.aoi_time_axis.tickStrings([0, 60, 180], 1, 1) == ["00:00.000", "01:00.000", "03:00.000"]
    assert analysis.aoi_age_axis.unit == "s"
    assert analysis.gospa_plot.getAxis("left").labelUnits == "m"
    assert analysis._metric_times[-1] == frames_end(analysis)
    assert analysis.gospa_curve.getData()[0][-1] <= frames_end(analysis)
    assert analysis.metrics.item(0, 1).text().endswith(" m")
    assert analysis.aoi_plot.getPlotItem().legend is None
    assert analysis.aoi_legend.isVisible()
    legend = QtCore.QRect(analysis.aoi_legend.mapTo(analysis, QtCore.QPoint()), analysis.aoi_legend.size())
    canvas = QtCore.QRect(analysis.aoi_plot.mapTo(analysis, QtCore.QPoint()), analysis.aoi_plot.size())
    assert not legend.intersects(canvas)
    assert analysis.rect().contains(legend)


def test_gospa_curve_is_same_time_recorded_evaluation_and_reference_toggle_is_read_only(analysis, demonstration_recording):
    _, config, frames = demonstration_recording
    evaluator = GospaEvaluator(config.metrics, config.epoch_datetime)
    analysis.set_frame(len(frames) - 1)
    x, y = analysis.gospa_curve.getData()
    evaluated = [frame for frame in frames if frame.metrics.gospa is not None]
    np.testing.assert_allclose(x, [frame.time for frame in evaluated])
    np.testing.assert_allclose(y, [frame.metrics.gospa for frame in evaluated])
    assert [row['gospa'] for row in analysis._metric_details] == [frame.metrics.gospa for frame in frames]
    for frame in frames:
        assert all(track.time == frame.time for track in frame.tracks)
        assert all(truth.time == frame.time for truth in frame.truth)
        if frame.time > config.duration:
            assert not frame.truth and frame.metrics.gospa is None
            continue
        expected = evaluator.compute(frame.tracks, frame.truth, frame.time)
        assert (frame.metrics.gospa, frame.metrics.localisation, frame.metrics.missed, frame.metrics.false) == pytest.approx(expected)
        assert frame.metrics.gospa**config.metrics.p == pytest.approx(
            frame.metrics.localisation + frame.metrics.missed + frame.metrics.false)
    before = [curve.getData()[1].copy() for curve in analysis.aoi_curves.values()]
    analysis.truth_check.setChecked(True)
    analysis.truth_check.setChecked(False)
    for curve, previous in zip(analysis.aoi_curves.values(), before):
        np.testing.assert_allclose(curve.getData()[1], previous, equal_nan=True)
    np.testing.assert_allclose(analysis.gospa_curve.getData()[1], y)


def frames_end(analysis):
    return analysis.frame(analysis.frame_count-1).time

