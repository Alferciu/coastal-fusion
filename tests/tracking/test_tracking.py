from datetime import datetime, timezone
from dataclasses import replace
import math

import numpy as np
import pytest
from stonesoup.dataassociator.neighbour import GNNWith2DAssignment
from stonesoup.hypothesiser.distance import DistanceHypothesiser
from stonesoup.initiator.simple import SimpleMeasurementInitiator
from stonesoup.measures import Mahalanobis
from stonesoup.models.transition.linear import CombinedLinearGaussianTransitionModel, ConstantVelocity
from stonesoup.predictor.kalman import ExtendedKalmanPredictor
from stonesoup.updater.kalman import ExtendedKalmanUpdater

from coastal_fusion.config import ScenarioConfig, SensorConfig, TrackingConfig
from coastal_fusion.domain import Observation, SensorContext
from coastal_fusion.protocol import SapientCodec, SourceRegistry
from coastal_fusion.simulation import ReferenceWorld, SourceSimulator
from coastal_fusion.tracking import FusionTracker
from coastal_fusion.tracking_components import ExternallyScheduledDeleter


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


def contexts():
    return {
        "radar": SensorContext("radar", "radar", "Radar", range_std_m=2,
                               bearing_std_deg=0.2),
        "ais": SensorContext("ais", "ais", "AIS", position_std_m=1),
        "eoir": SensorContext("eoir", "eoir", "EO/IR", bearing_std_deg=0.3),
    }


def ais(report, origin, east, north, identity=None, object_id="opaque"):
    return Observation("ais", "ais", report, object_id, origin, (east, north),
                       received_at=origin, identity=identity)


def radar(report, origin, east, north):
    return Observation("radar", "radar", report, "opaque", origin,
                       (math.atan2(north, east), math.hypot(east, north)), received_at=origin)


def eoir(report, origin, bearing, classification="Small boat"):
    return Observation("eoir", "eoir", report, "unrelated", origin, (bearing,),
                       received_at=origin, classification=classification,
                       classification_confidence=0.8 if classification is not None else None)


def test_real_stonesoup_components_and_measurement_only_initiation():
    tracker = FusionTracker(TrackingConfig(initial_velocity_std=7), contexts(), EPOCH)
    assert isinstance(tracker.transition_model, CombinedLinearGaussianTransitionModel)
    assert all(isinstance(model, ConstantVelocity) for model in tracker.transition_model.model_list)
    assert isinstance(tracker.predictor, ExtendedKalmanPredictor)
    assert isinstance(tracker.updater, ExtendedKalmanUpdater)
    assert isinstance(tracker.hypothesiser, DistanceHypothesiser)
    assert isinstance(tracker.measure, Mahalanobis)
    assert isinstance(tracker.associator, GNNWith2DAssignment)
    assert isinstance(tracker.initiator, SimpleMeasurementInitiator)
    assert isinstance(tracker.native.deleter, ExternallyScheduledDeleter)
    assert tracker.process_group([radar("r0", 0, 300, 400)], 0)["r0"][:2] == (
        "new_candidate", "TR001"
    )
    snapshot = tracker.snapshot(0)[0]
    assert snapshot.state == pytest.approx((300, 0, 400, 0))
    assert snapshot.covariance[1][1] == pytest.approx(49)
    assert snapshot.covariance[3][3] == pytest.approx(49)


def test_radar_initiation_uses_the_sensor_translation():
    source_contexts = contexts()
    source_contexts["radar"] = SensorContext(
        "radar", "radar", "Radar", east=100, north=-50,
        range_std_m=2, bearing_std_deg=0.2,
    )
    tracker = FusionTracker(TrackingConfig(), source_contexts, EPOCH)
    tracker.process_group([radar("r", 0, 300, 400)], 0)
    assert tracker.snapshot(0)[0].state == pytest.approx((400, 0, 350, 0))


def test_same_instant_multisource_updates_do_not_double_confirm():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=3), contexts(), EPOCH)
    tracker.process_group([radar("r0", 0, 100, 20)], 0)
    tracker.process_group([ais("a0", 0, 100, 20)], 0)
    assert tracker.snapshot(0)[0].distinct_hits == 1
    assert not tracker.snapshot(0)[0].confirmed
    tracker.process_group([ais("a1", 1, 101, 20)], 1)
    assert tracker.snapshot(1)[0].distinct_hits == 2
    assert not tracker.snapshot(1)[0].confirmed
    tracker.process_group([radar("r2", 2, 102, 20)], 2)
    tracker.process_group([ais("a2", 2, 102, 20)], 2)
    assert len(tracker.snapshot(2)) == 1
    assert tracker.snapshot(2)[0].number == "TR001"
    assert tracker.snapshot(2)[0].distinct_hits == 3
    assert tracker.snapshot(2)[0].confirmed


def test_candidate_and_confirmed_tracks_compete_in_one_assignment():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=2, gate=100), contexts(), EPOCH)
    tracker.process_group([ais("a", 0, 0, 0), ais("b", 0, 100, 0)], 0)
    tracker.process_group([ais("c", 1, 0, 0)], 1)
    assert tracker.snapshot(1)[0].confirmed
    assert not tracker.snapshot(1)[1].confirmed
    decisions = tracker.process_group([ais("d", 2, 99, 0)], 2)
    assert decisions["d"][:2] == ("candidate_update", "TR002")
    assert len(tracker.snapshot(2)) == 2


def test_snapshot_predictions_do_not_advance_or_mutate_internal_filter():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), contexts(), EPOCH)
    tracker.process_group([ais("a0", 0, 100, 20)], 0)
    track = tracker._tracks["TR001"].track
    length, timestamp = len(track), track.timestamp
    initial_state, initial_covar = track.state_vector.copy(), track.covar.copy()
    first = tracker.snapshot(10)
    assert tracker.snapshot(10) == first
    assert (len(track), track.timestamp) == (length, timestamp)
    np.testing.assert_array_equal(track.state_vector, initial_state)
    np.testing.assert_array_equal(track.covar, initial_covar)
    assert first[0].internal_time == 0
    assert first[0].time == 10
    assert first[0].position_aoi == 10
    assert first[0].predicted
    assert first[0].covariance[0][0] > float(initial_covar[0, 0])
    tracker.process_group([ais("a5", 5, 105, 20)], 10)
    assert tracker.snapshot(10)[0].internal_time == 5
    assert tracker.snapshot(10)[0].position_aoi == 5


def test_timeout_includes_equality_and_is_explicitly_applied_after_batch():
    tracker = FusionTracker(TrackingConfig(timeout=25, confirmation_hits=1), contexts(), EPOCH)
    tracker.process_group([ais("a0", 0, 100, 20)], 0)
    assert tracker.expire(30) == []
    assert tracker.expire(30.001) == ["TR001"]
    assert tracker.snapshot(30.001) == ()
    # A timely report may still be incorporated in a later batch.
    tracker = FusionTracker(TrackingConfig(timeout=25, confirmation_hits=1), contexts(), EPOCH)
    tracker.process_group([ais("a0", 0, 100, 20)], 0)
    timely = replace(ais("a30", 29.9, 100, 20), received_at=30.)
    tracker.process_group([timely], 35)
    assert tracker.expire(35) == []
    assert tracker.snapshot(35)[0].number == "TR001"


def test_eoir_ambiguity_does_not_resolve_using_object_id_or_class():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), contexts(), EPOCH)
    tracker.process_group([ais("a", 0, 100, 0), ais("b", 0, 200, 0)], 0)
    decision = tracker.process_group([eoir("e", 5, 0)], 5)["e"]
    assert decision[:2] == ("ambiguous", None)
    assert all(item.classification is None for item in tracker.snapshot(5))
    assert all(item.internal_time == 5 for item in tracker.snapshot(5))
    assert all(item.last_kinematic_at == 0 for item in tracker.snapshot(5))


def test_eoir_attribute_uses_sensor_origin_uncertainty_and_own_age():
    source_contexts = contexts()
    source_contexts["eoir"] = SensorContext(
        "eoir", "eoir", "EO/IR", north=100, bearing_std_deg=0.3
    )
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), source_contexts, EPOCH)
    tracker.process_group([ais("a", 0, 100, 0, identity="111111111")], 0)
    expected = tracker.snapshot(12)[0]
    decision = tracker.process_group([eoir("e", 12, -math.pi / 4)], 15)["e"]
    assert decision[:2] == ("attribute_update", "TR001")
    snapshot = tracker.snapshot(15)[0]
    assert tracker.snapshot(12)[0].state == pytest.approx(expected.state)
    np.testing.assert_allclose(tracker.snapshot(12)[0].covariance, expected.covariance)
    assert snapshot.internal_time == 12
    assert snapshot.classification == "Small boat"
    assert snapshot.classification_at == 12
    assert snapshot.classification_aoi == 3
    assert snapshot.classification_source == "eoir"
    assert snapshot.classification_confidence == 0.8
    assert snapshot.identity == "111111111"
    assert snapshot.identity_aoi == snapshot.position_aoi == 15
    assert snapshot.distinct_hits == 1
    assert snapshot.predicted


def test_eoir_does_not_initiate_or_rejuvenate_kinematic_tracks():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1, timeout=25), contexts(), EPOCH)
    assert tracker.process_group([eoir("empty", 0, 0)], 0)["empty"][:2] == (
        "unassociated", None
    )
    assert tracker.snapshot(0) == ()
    tracker.process_group([ais("a", 0, 100, 0)], 0)
    tracker.process_group([eoir("e", 20, 0)], 20)
    assert tracker.snapshot(20)[0].last_kinematic_at == 0
    assert tracker.expire(30.001) == ["TR001"]


@pytest.mark.parametrize("has_previous_classification", [False, True])
def test_eoir_without_class_preserves_attributes_and_their_origin(has_previous_classification):
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), contexts(), EPOCH)
    tracker.process_group([ais("a", 0, 1000, 0, identity="111111111")], 0)
    if has_previous_classification:
        tracker.process_group([eoir("classified", 2, 0, classification="Large ship")], 2)
    expected = tracker.snapshot(4)[0]
    decision = tracker.process_group([eoir("bearing-only", 4, 0, classification=None)], 4)["bearing-only"]
    assert decision[:2] == ("associated", "TR001")
    actual = tracker.snapshot(4)[0]
    for name in ("classification", "classification_source", "classification_at",
                 "classification_aoi", "classification_confidence", "identity",
                 "identity_source", "identity_at", "identity_aoi"):
        assert getattr(actual, name) == getattr(expected, name)
    assert actual.state == pytest.approx(expected.state)
    np.testing.assert_allclose(actual.covariance, expected.covariance)
    assert actual.last_kinematic_at == 0
    assert actual.distinct_hits == 1
    assert actual.internal_time == 4
    assert "bearing-only" in actual.report_ids
    assert "eoir" in actual.source_ids


def test_eoir_sensor_field_of_view_is_applied():
    source_contexts = contexts()
    source_contexts["eoir"] = SensorContext(
        "eoir", "eoir", "EO/IR", heading_deg=180, fov_deg=20
    )
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), source_contexts, EPOCH)
    tracker.process_group([ais("a", 0, 100, 0)], 0)
    assert tracker.process_group([eoir("e", 1, 0)], 1)["e"][:2] == ("unassociated", None)


@pytest.mark.parametrize("heading_deg, target_azimuth, expected", [
    (0, 0, "attribute_update"),  # heading zero points north
    (0, 90, "unassociated"),    # an eastward track lies outside the north-facing cone
    (350, 5, "attribute_update"),
    (5, 350, "attribute_update"),
])
def test_eoir_fov_uses_north_clockwise_headings_and_wraps(heading_deg, target_azimuth, expected):
    source_contexts = contexts()
    source_contexts["eoir"] = SensorContext(
        "eoir", "eoir", "EO/IR", east=250, north=-50,
        heading_deg=heading_deg, fov_deg=40, bearing_std_deg=0.3,
    )
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), source_contexts, EPOCH)
    bearing = math.radians(90 - target_azimuth)
    target_east = 250 + 1000 * math.cos(bearing)
    target_north = -50 + 1000 * math.sin(bearing)
    tracker.process_group([ais("a", 0, target_east, target_north)], 0)
    decision = tracker.process_group([eoir("e", 1, bearing)], 1)["e"]
    assert decision[0] == expected
    snapshot = tracker.snapshot(1)[0]
    assert (snapshot.classification == "Small boat") == (expected == "attribute_update")
    assert snapshot.last_kinematic_at == 0


def test_north_facing_eoir_survives_simulator_wire_registry_tracker_pipeline():
    config = ScenarioConfig(duration=1)
    config.vessels[0].initial_state = [250, 0, 950, 0]
    config.sensors = [
        SensorConfig(kind="ais", name="Public AIS", position_std_m=0.001),
        SensorConfig(kind="eoir", name="North-facing EO/IR", east=250, north=-50,
                     heading_deg=0, fov_deg=20, bearing_std_deg=1e-6,
                     classification_accuracy=1),
    ]
    config.tracking.confirmation_hits = 1
    simulator = SourceSimulator(config, ReferenceWorld(config))
    encoder, decoder = SapientCodec(config), SapientCodec(config)
    registry = SourceRegistry(decoder, {sensor.source_id: sensor.context() for sensor in config.sensors})
    for sensor in config.sensors:
        for control in (encoder.registration(sensor), encoder.status(sensor)):
            registry.handle(decoder.parse(control.SerializeToString()), 0, 0)
    tracker = FusionTracker(config.tracking, registry.contexts, config.epoch_datetime)
    decoded = []
    for sensor in config.sensors:
        observation = simulator.generate(sensor, 0)[0].observation
        observation = replace(observation,
                              report_id=encoder.report_id(sensor.source_id, 0, 0),
                              object_id=encoder.report_id(sensor.source_id, 0, 0, "object"))
        message = decoder.parse(encoder.detection(observation).SerializeToString())
        decoded.append(registry.handle(message, 0, 0))
    tracker.process_group([decoded[0]], 0)
    decision = tracker.process_group([decoded[1]], 0)[decoded[1].report_id]
    assert decision[:2] == ("attribute_update", "TR001")
    assert decoded[1].values == pytest.approx((math.pi / 2,), abs=1e-6)
    snapshot = tracker.snapshot(0)[0]
    assert snapshot.classification == config.vessels[0].classification
    assert snapshot.classification_source == config.sensors[1].source_id
    assert snapshot.last_kinematic_at == 0


def test_eoir_gate_includes_predicted_track_uncertainty():
    source_contexts = contexts()
    source_contexts["eoir"] = SensorContext(
        "eoir", "eoir", "EO/IR", bearing_std_deg=0.1
    )
    decisions = []
    for velocity_std in (0.1, 100):
        tracker = FusionTracker(
            TrackingConfig(confirmation_hits=1, initial_velocity_std=velocity_std,
                           process_noise=0), source_contexts, EPOCH,
        )
        tracker.process_group([ais("a", 0, 1000, 0)], 0)
        decisions.append(tracker.process_group([eoir("e", 1, 0.05)], 1)["e"][0])
    assert decisions == ["unassociated", "attribute_update"]


def test_ais_identity_is_an_attribute_and_never_an_association_key():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1, gate=10), contexts(), EPOCH)
    tracker.process_group([ais("a", 0, 0, 0, "111111111"),
                           ais("b", 0, 1000, 0, "222222222")], 0)
    decision = tracker.process_group([ais("c", 1, 0, 0, "222222222", "different")], 1)["c"]
    assert decision[:2] == ("confirmed_update", "TR001")
    assert tracker.snapshot(1)[0].identity == "222222222"
    assert tracker.snapshot(1)[0].identity_source == "ais"
    assert tracker.snapshot(1)[0].identity_at == 1


def test_radar_bearing_wrap_near_pi_keeps_one_track():
    tracker = FusionTracker(TrackingConfig(confirmation_hits=2), contexts(), EPOCH)
    tracker.process_group([radar("r0", 0, -1000, 0.1)], 0)
    decision = tracker.process_group([radar("r1", 1, -1000, -0.1)], 1)["r1"]
    assert decision[:2] == ("candidate_update", "TR001")
    assert len(tracker.snapshot(1)) == 1
