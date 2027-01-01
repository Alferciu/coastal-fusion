"""Fast-target prior adequacy, without replacing scientific components."""
from tests.paths import PROJECT_ROOT
from datetime import datetime, timezone
import math

import numpy as np
import pytest
from stonesoup.types.detection import Detection

from coastal_fusion.config import ScenarioConfig, TrackingConfig
from coastal_fusion.domain import Observation, SensorContext
from coastal_fusion.tracking import FusionTracker

EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
KNOT = 1852 / 3600
ENVELOPE_KT = 100.
PROFILE_STD = ENVELOPE_KT * KNOT / 2


def tracker(prior=8., *, near_exact=False):
    contexts = {
        "radar": SensorContext("radar", "radar", "Radar", range_std_m=1e-4 if near_exact else 10.,
                               bearing_std_deg=1e-5 if near_exact else .3),
        "ais": SensorContext("ais", "ais", "AIS", position_std_m=1e-4 if near_exact else 8.),
    }
    return FusionTracker(TrackingConfig(initial_velocity_std=prior), contexts, EPOCH)


def observation(kind, origin, speed_kt, *, identity="224000001"):
    east, north = 1000. + speed_kt*KNOT*origin, 500.
    values = ((math.atan2(north, east), math.hypot(east, north)) if kind == "radar" else (east, north))
    return Observation(kind, kind, f"{kind}-{origin}", "opaque-report-object", origin, values,
                       received_at=origin, identity=identity if kind == "ais" else None)


@pytest.mark.parametrize("kind", ["radar", "ais"])
def test_default_prior_reproduces_fast_target_gate_failure_without_a_library_defect(kind):
    view = tracker(near_exact=True)
    first = observation(kind, 0., 100.)
    view.process_group([first], 0.)
    state = view.snapshot(0.)[0]
    assert state.state[1] == state.state[3] == 0.
    assert state.covariance[1][1] == pytest.approx(8.**2, abs=1e-8)
    second = observation(kind, 5., 100.)
    model = view._measurement_model(view.contexts[kind])
    prediction = view.predictor.predict(view._tracks["TR001"].track, timestamp=view._timestamp(5.))
    measured = view.updater.predict_measurement(prediction, measurement_model=model)
    detection = Detection(second.values, timestamp=view._timestamp(5.), measurement_model=model)
    innovation = np.asarray(detection.state_vector-measured.state_vector, dtype=float)
    expected_distance = math.sqrt(float((innovation.T @ np.linalg.solve(measured.covar, innovation)).item()))
    assert float(view.measure(measured, detection)) == pytest.approx(expected_distance)
    assert expected_distance > view.settings.gate == 5.
    assert view.process_group([second], 5.)[second.report_id][:2] == ("new_candidate", "TR002")
    assert not any(item.confirmed for item in view.snapshot(5.))


@pytest.mark.parametrize("mode", ["radar", "ais", "combined"])
@pytest.mark.parametrize("speed_kt", [5., 15., 30., 60., 100.])
def test_one_declared_prior_supports_consecutive_fast_and_slow_measurements(mode, speed_kt):
    view = tracker(PROFILE_STD)
    kinds = ("radar", "ais") if mode == "combined" else (mode,)
    for origin in (0., 5., 10.):
        for kind in kinds:
            item = observation(kind, origin, speed_kt)
            view.process_group([item], origin)
    states = view.snapshot(10.)
    assert len(states) == 1 and states[0].number == "TR001"
    assert states[0].confirmed and states[0].distinct_hits == 3
    velocity_error = abs(states[0].state[1]-speed_kt*KNOT)
    assert velocity_error < speed_kt*KNOT  # Better than the zero initial mean.
    assert velocity_error <= 3*math.sqrt(states[0].covariance[1][1])
    assert states[0].identity == ("224000001" if "ais" in kinds else None)
    assert view.settings.gate == 5. and view.settings.process_noise == .08


def test_publishing_a_prediction_preserves_confirmation_and_observation_origin():
    view = tracker()
    for origin in (0., 5., 10.):
        item = observation("ais", origin, 15.)
        view.process_group([item], origin)
    state = view.snapshot(12.5)[0]
    assert state.confirmed and state.status == "confirmed" and state.predicted
    assert state.last_kinematic_at == state.internal_time == 10.
    assert state.position_aoi == state.identity_aoi == 2.5
    assert view.expire(40.) == []
    assert view.expire(40.001) == ["TR001"]


def test_the_experimental_prior_is_not_a_universal_fix_for_extremely_precise_nonlinear_radar():
    view = tracker(PROFILE_STD, near_exact=True)
    for origin in (0., 5.):
        item = observation("radar", origin, 100.)
        view.process_group([item], origin)
    final = observation("radar", 10., 100.)
    model = view._measurement_model(view.contexts["radar"])
    prediction = view.predictor.predict(view._tracks["TR001"].track, timestamp=view._timestamp(10.))
    expected = view.updater.predict_measurement(prediction, measurement_model=model)
    detection = Detection(final.values, timestamp=view._timestamp(10.), measurement_model=model)
    assert float(view.measure(expected, detection)) > view.settings.gate
    assert view.process_group([final], 10.)[final.report_id][0] == "new_candidate"
    # A documented covariance/linearisation limitation is not repaired by
    # silently weakening the gate or pretending that all inputs must confirm.


def test_fast_demonstration_has_explicit_prior_without_changing_default_or_reading_truth():
    root = PROJECT_ROOT
    cfg = ScenarioConfig.load(root/"scenarios/Examples/fast_target_demonstration.json")
    assert TrackingConfig().initial_velocity_std == 8.
    assert cfg.tracking.initial_velocity_std == PROFILE_STD
    assert cfg.tracking.gate == 5.
    original = cfg.tracking.initial_velocity_std
    cfg.vessels[0].initial_state[1:4:2] = [200.*KNOT, 0.]
    cfg.validate(require_sources=True)
    assert cfg.tracking.initial_velocity_std == original
    # Changing private motion never silently retunes the public tracker prior.
    state = tracker(cfg.tracking.initial_velocity_std)
    state.process_group([observation("ais", 0., 5.)], 0.)
    assert state.snapshot(0.)[0].state[1] == state.snapshot(0.)[0].state[3] == 0.


@pytest.mark.parametrize("language, meaning, effect", [
    ("en_GB", "Standard deviation per velocity component", "a wider range of speeds"),
    ("es_ES", "Desviación típica por componente de velocidad", "un intervalo de velocidades más amplio"),
])
def test_advanced_prior_tooltip_explains_uncertainty_and_tradeoff(qtbot, language, meaning, effect):
    from coastal_fusion.configuration_panel import ConfigurationEditor
    from coastal_fusion.i18n import language as current_language, set_language
    previous = current_language()
    try:
        set_language(language, persist=False)
        editor = ConfigurationEditor()
        qtbot.addWidget(editor)
        text = editor.velocity_std_spin.toolTip()
        assert meaning in text and effect in text
        assert editor.form.labelForField(editor.velocity_std_spin).toolTip() == text
        assert editor.configuration().tracking.initial_velocity_std == 8.
    finally:
        set_language(previous, persist=False)
