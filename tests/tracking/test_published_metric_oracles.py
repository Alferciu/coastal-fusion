"""Independent small oracles for origins, availability, life cycles and GOSPA.

Expected ages are elementary subtractions written in the assertions. The GOSPA
oracle enumerates partial assignments; it never calls Stone Soup/SciPy's solver.
"""

from dataclasses import asdict, replace
from datetime import datetime, timezone
from itertools import combinations, permutations
import math
from types import SimpleNamespace

import pytest

from coastal_fusion.aoi_history import AOI_ORIGINS, reconstruct_aoi
from coastal_fusion.config import MetricConfig, TrackingConfig
from coastal_fusion.domain import Observation, ReportRecord, SensorContext, TruthPoint
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.reception import _Coordinator
from coastal_fusion.recording import EvaluationWriter, RecordingReader, RecordingStore
from coastal_fusion.tracking import FusionTracker


EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
CONTEXTS = {
    "radar": SensorContext("radar", "radar", "Radar", range_std_m=1, bearing_std_deg=0.1),
    "ais": SensorContext("ais", "ais", "AIS", position_std_m=1),
    "eoir": SensorContext("eoir", "eoir", "EO/IR", bearing_std_deg=0.1),
}


def observation(kind, origin, report_id=None, *, received=None, sent=None,
                identity="224000001", classification="Small boat", east=1000., north=0.):
    values = {"radar": (math.atan2(north, east), math.hypot(east, north)),
              "ais": (east, north), "eoir": (math.atan2(north, east),)}[kind]
    return Observation(kind, kind, report_id or f"{kind}-{origin}", "independent-report",
                       origin, values, origin if sent is None else sent,
                       origin if received is None else received,
                       identity if kind == "ais" else None,
                       classification if kind == "eoir" else None,
                       0.9 if kind == "eoir" and classification is not None else None)


@pytest.fixture
def coordinator(tmp_path):
    store = RecordingStore(tmp_path/"independent.sqlite", {}, "independent")
    settings = SimpleNamespace(tracking=TrackingConfig(confirmation_hits=1),
                               epoch_datetime=EPOCH, fusion_period=1., fusion_start=0.)
    value = _Coordinator(settings, SimpleNamespace(contexts=CONTEXTS), store, 256)
    yield value
    store.close()


def enqueue(coordinator, item):
    record = ReportRecord(item.report_id, item.source_id, item.kind, item.observed_at,
                          item.sent_at, None, sent_at=item.sent_at, received_at=item.received_at,
                          values=item.values, identity=item.identity, classification=item.classification,
                          status="pending_fusion")
    coordinator.store.add_report(record)
    coordinator.waiting.append((item, record))
    coordinator._counts["received"] += 1
    return record


def publications(coordinator):
    return [asdict(frame) for frame in coordinator.result.snapshots]


def last_age(history, field):
    return history.evolution[field][1][-1]


def test_different_origin_send_receive_incorporation_round_trip_all_three_attributes(coordinator):
    coordinator.next_cycle = 9.
    records = [enqueue(coordinator, observation(kind, 8.250, sent=8.400, received=8.700))
               for kind in ("radar", "ais", "eoir")]
    assert coordinator.advance(8.999) == []
    assert not coordinator.tracker.snapshot(8.999)
    frame = coordinator.advance(9.)[-1]
    track = frame.tracks[0]
    assert [record.incorporated_at for record in records] == [9., 9., 9.]
    assert (track.position_aoi, track.identity_aoi, track.classification_aoi) == pytest.approx((.750, .750, .750))
    history = reconstruct_aoi(publications(coordinator), "TR001", end_time=9.010)
    for field in AOI_ORIGINS:
        assert history.publication[field] == ([9.], [.750])
        assert last_age(history, field) == pytest.approx(.760)
        assert last_age(history, field) != pytest.approx(.010)
    coordinator.store.flush()
    with RecordingReader(coordinator.store.path) as reader:
        stored = reader.snapshot(0).tracks[0]
        assert (stored.last_kinematic_at, stored.identity_at, stored.classification_at) == (8.250,)*3
        assert stored.position_aoi == .750
        received = reader.reports(limit=20)
        assert {(item.observed_at, item.sent_at, item.received_at, item.incorporated_at) for item in received} == {(8.250, 8.400, 8.700, 9.)}


@pytest.mark.parametrize("instant,expected", [(9.010, .010), (9.100, .100), (9.500, .500)])
def test_subsecond_age_is_not_quantized_to_fusion_cycles(coordinator, instant, expected):
    coordinator.next_cycle = 9.
    enqueue(coordinator, observation("ais", 9.))
    coordinator.advance(9.)
    history = reconstruct_aoi(publications(coordinator), "TR001", end_time=instant)
    assert last_age(history, "position_aoi") == pytest.approx(expected)
    assert last_age(history, "identity_aoi") == pytest.approx(expected)
    assert math.isnan(last_age(history, "classification_aoi"))
    assert len(coordinator.result.snapshots) == 1  # No extra scientific/filter cycle.


def test_between_cycle_origin_is_available_only_after_its_receiving_cycle(coordinator):
    enqueue(coordinator, observation("ais", .250, sent=.4, received=.7))
    coordinator.advance(.99)
    assert not coordinator.result.snapshots[-1].tracks
    frame = coordinator.advance(1.)[-1]
    assert frame.tracks[0].last_kinematic_at == .250
    assert frame.tracks[0].position_aoi == .750


def test_two_sources_keep_the_latest_kinematic_origin_but_separate_identity(coordinator):
    enqueue(coordinator, observation("ais", .125))
    enqueue(coordinator, observation("radar", .625))
    track = coordinator.advance(1.)[-1].tracks[0]
    assert track.position_aoi == .375
    assert track.identity_aoi == .875


def test_radar_absence_does_not_age_position_while_ais_continues(coordinator):
    enqueue(coordinator, observation("radar", 0.))
    coordinator.advance(0.)
    enqueue(coordinator, observation("ais", 2., received=2.25))
    track = coordinator.advance(3.)[-1].tracks[0]
    assert track.position_aoi == 1.
    assert track.identity_aoi == 1.


def test_ais_absence_ages_identity_while_radar_refreshes_position(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(0.)
    enqueue(coordinator, observation("radar", 2., received=2.25))
    track = coordinator.advance(3.)[-1].tracks[0]
    assert track.position_aoi == 1.
    assert track.identity_aoi == 3.


def test_unassociated_eoir_does_not_create_or_refresh_an_attribute(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(0.)
    record = enqueue(coordinator, observation("eoir", 1., east=0., north=1000.))
    track = coordinator.advance(2.)[-1].tracks[0]
    assert (record.status, record.association, record.track_number) == ("incorporated", "unassociated", None)
    assert track.classification_at is None and track.classification_aoi is None
    assert track.position_aoi == 2.


def test_associated_eoir_classification_has_its_own_origin(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(0.)
    record = enqueue(coordinator, observation("eoir", 1.25, received=1.5))
    track = coordinator.advance(2.)[-1].tracks[0]
    assert record.association == "attribute_update" and record.track_number == "TR001"
    assert (track.position_aoi, track.identity_aoi, track.classification_aoi) == (2., 2., .750)


def test_late_but_causal_report_is_not_rejected_by_a_display_prediction(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(5.)
    record = enqueue(coordinator, observation("radar", 2., received=6.5))
    track = coordinator.advance(7.)[-1].tracks[0]
    assert record.association == "confirmed_update"
    assert track.last_kinematic_at == 2. and track.position_aoi == 5.
    assert coordinator.result.snapshots[-3].time == 5.
    assert coordinator.result.snapshots[-3].tracks[0].position_aoi == 5.  # Past output unchanged.


def test_out_of_sequence_report_does_not_refresh_any_attribute(coordinator):
    enqueue(coordinator, observation("ais", 5.))
    coordinator.advance(5.)
    record = enqueue(coordinator, observation("ais", 4., received=6., identity="224000009"))
    track = coordinator.advance(7.)[-1].tracks[0]
    assert record.status == "rejected_out_of_sequence" and record.incorporated_at is None
    assert track.identity == "224000001" and track.identity_at == 5.
    assert track.position_aoi == track.identity_aoi == 2.


def test_identical_ais_reception_is_a_duplicate_not_a_new_update(coordinator):
    first = enqueue(coordinator, observation("ais", .250, "a-first", received=.5))
    second = enqueue(coordinator, observation("ais", .250, "b-copy", received=.750))
    track = coordinator.advance(1.)[-1].tracks[0]
    assert first.association == "new_candidate" and second.status == "duplicate"
    assert second.incorporated_at is None
    assert track.distinct_hits == 1 and track.position_aoi == .750


def test_predictions_lost_and_drop_keep_origins_and_do_not_erase_history(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(0.)
    predicted = coordinator.advance(25.)[-1].tracks[0]
    assert predicted.predicted and predicted.position_aoi == 25.
    # LOST is a display phase of this still-confirmed predicted estimate.
    lost = replace(predicted, status="LOST")
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    point = TruthPoint("unrelated", 25., predicted.state, "Small boat", "not-an-association-key")
    assert evaluator.compute((lost,), (point,), 25.) == (0., 0., 0., 0.)
    assert coordinator.advance(31.)[-1].tracks == ()
    events = [event for event in coordinator.result.control_messages if event["kind"] == "track_expired"]
    assert events[-1]["time"] == 31.
    history = reconstruct_aoi(publications(coordinator), "TR001", boundaries=[(31., "TR001")], end_time=35.)
    x, y = history.evolution["position_aoi"]
    assert (31., 31.) in list(zip(x, y))
    assert math.isnan(y[-1]) and not any(time > 31. and math.isfinite(age) for time, age in zip(x, y))
    assert history.publication["position_aoi"][1][25] == 25.


def test_reappearance_after_expiry_gets_a_new_canonical_trace(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(31.)
    enqueue(coordinator, observation("ais", 32.))
    track = coordinator.advance(32.)[-1].tracks[0]
    assert track.number == "TR002" and track.position_aoi == 0.


def test_absent_attributes_and_empty_global_means_are_not_zero(coordinator):
    enqueue(coordinator, observation("radar", 0.))
    coordinator.advance(1.)
    history = reconstruct_aoi(publications(coordinator))
    assert history.publication["position_aoi"][1] == [0., 1.]
    assert all(math.isnan(value) for value in history.publication["identity_aoi"][1])
    assert all(math.isnan(value) for value in history.evolution["classification_aoi"][1])
    empty = reconstruct_aoi([{"time": 0., "tracks": []}])
    assert math.isnan(empty.publication["position_aoi"][1][0])


def test_aoi_reconstruction_has_vertical_jumps_not_gradual_descents(coordinator):
    enqueue(coordinator, observation("ais", 0.))
    coordinator.advance(1.)
    enqueue(coordinator, observation("ais", 1.250, received=1.5))
    coordinator.advance(2.)
    history = reconstruct_aoi(publications(coordinator), "TR001", end_time=2.010)
    x, y = history.evolution["position_aoi"]
    assert [(time, age) for time, age in zip(x, y) if time == 2.] == [(2., 2.), (2., .750)]
    assert y[-1] == pytest.approx(.760)


def test_global_mean_uses_available_attributes_of_confirmed_tracks_only():
    def row(number, origin, confirmed, identity=None):
        return dict(number=number, confirmed=confirmed, last_kinematic_at=origin,
                    identity_at=identity, classification_at=None,
                    position_aoi=10-origin, identity_aoi=None if identity is None else 10-identity,
                    classification_aoi=None)
    frames = [{"time": 10., "tracks": [row("TR001", 8., True, 7.), row("TR002", 9., True), row("TR003", 10., False)]}]
    mean = reconstruct_aoi(frames, end_time=10.5)
    assert mean.publication["position_aoi"][1] == [1.5]
    assert mean.publication["identity_aoi"][1] == [3.]
    assert last_age(mean, "position_aoi") == 2.
    individual = reconstruct_aoi(frames, "TR003", end_time=10.5)
    assert individual.publication["position_aoi"][1] == [0.]
    assert last_age(individual, "position_aoi") == .5


def test_explicit_world_boundary_stops_old_track_before_next_publication():
    item = dict(number="TR001", confirmed=True, last_kinematic_at=0., position_aoi=5.,
                identity_at=None, identity_aoi=None, classification_at=None, classification_aoi=None)
    history = reconstruct_aoi([{"time": 5., "tracks": [item]}, {"time": 10., "tracks": []}],
                              "TR001", boundaries=[(7., None), (7., "TR001")], end_time=11.)
    x, y = history.evolution["position_aoi"]
    assert (7., 7.) in list(zip(x, y))
    assert not any(time > 7. and math.isfinite(age) for time, age in zip(x, y))


def brute_force_gospa(estimates, reference, p, cutoff):
    best = None
    for count in range(min(len(estimates), len(reference))+1):
        for truths in combinations(range(len(reference)), count):
            for estimated in permutations(range(len(estimates)), count):
                distances = [math.dist(reference[i], estimates[j]) for i, j in zip(truths, estimated)]
                if any(distance >= cutoff for distance in distances):
                    continue
                localisation = sum(distance**p for distance in distances)
                missed = (len(reference)-count)*cutoff**p/2
                false = (len(estimates)-count)*cutoff**p/2
                components = (localisation+missed+false, localisation, missed, false)
                if best is None or components[0] < best[0]:
                    best = components
    return (best[0]**(1/p), *best[1:])


def published_track(number, east, north, *, confirmed=True, time=0.):
    tracker = FusionTracker(TrackingConfig(confirmation_hits=1), CONTEXTS, EPOCH)
    tracker.process_group([observation("ais", time, east=east, north=north)], time)
    return replace(tracker.snapshot(time)[0], number=number, confirmed=confirmed)


@pytest.mark.parametrize("p", [1., 2., 3.])
@pytest.mark.parametrize("estimates,reference", [
    ([], []), ([], [(0., 0.)]), ([(0., 0.)], []),
    ([(3., 4.)], [(0., 0.)]), ([(100., 0.)], [(0., 0.)]),
    ([(2., 1.), (7., 0.)], [(6., 0.), (0., 0.), (500., 0.)]),
    ([(1., 0.), (500., 0.)], [(0., 0.)]),
])
def test_gospa_matches_independent_partial_assignment_oracle(p, estimates, reference):
    tracks = tuple(published_track(f"TR{i+1:03d}", *point) for i, point in enumerate(estimates))
    truth = tuple(TruthPoint(f"different-{i}", 0., (point[0], -999., point[1], 999.), "Small boat", "224000009")
                  for i, point in enumerate(reference))
    actual = GospaEvaluator(MetricConfig(p=p, cutoff=100.), EPOCH).compute(tracks, truth, 0.)
    assert actual == pytest.approx(brute_force_gospa(estimates, reference, p, 100.))
    assert actual[0]**p == pytest.approx(sum(actual[1:]))


def test_gospa_excludes_candidates_and_rejects_wrong_time_instead_of_relabelling():
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    candidate = published_track("TR001", 0., 0., confirmed=False)
    assert evaluator.compute((candidate,), (), 0.) == (0., 0., 0., 0.)
    confirmed = replace(candidate, confirmed=True)
    with pytest.raises(ValueError, match="evaluation time"):
        evaluator.compute((confirmed,), (), .001)
    with pytest.raises(ValueError, match="evaluation time"):
        evaluator.compute((), (TruthPoint("private", 1., (0., 0., 0., 0.), "Small boat", ""),), 0.)


def test_false_cost_remains_in_sqlite_after_track_is_removed(tmp_path):
    path = tmp_path/"historic-false.sqlite"
    store = RecordingStore(path, {}, "historical-cost")
    evaluator = GospaEvaluator(MetricConfig(), EPOCH)
    from coastal_fusion.domain import MetricPoint, Snapshot
    track = published_track("TR001", 500., 0.)
    for time, tracks in ((0., (track,)), (30., ())):
        store.write_snapshot(Snapshot(time, tracks, (), MetricPoint(time, None, None, None, None, None, len(tracks), 0), None))
    writer = EvaluationWriter(path)
    first = evaluator.compute((track,), (), 0.)
    writer.update_evaluation(0., (), asdict(MetricPoint(0., *first, 0, 1, 0)))
    writer.update_evaluation(30., (), asdict(MetricPoint(30., 0., 0., 0., 0., 0, 0, 0)))
    writer.close()
    store.close()
    with RecordingReader(path) as reader:
        assert reader.snapshot(0).metrics.false == 5000.
        assert reader.snapshot(1).metrics.false == 0.
        assert reader.snapshot(0).metrics.gospa == pytest.approx(math.sqrt(5000.))
