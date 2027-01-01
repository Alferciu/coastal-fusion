"""Independent source-age oracles and actual-TCP checks.

These checks derive display provenance without introducing per-source filters,
changing the reference inputs, or rewriting stored scientific snapshots.
"""

from tests.paths import PROJECT_ROOT
from copy import deepcopy
from hashlib import sha256
import json
import math
from types import SimpleNamespace

import pytest

from coastal_fusion.aoi_history import AOI_ORIGINS, SOURCE_AOI_ORIGINS, reconstruct_aoi
from coastal_fusion.analysis_queries import AnalysisQueries
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord
from coastal_fusion.recording import RecordingReader, RecordingStore
from tests.simulation.test_fixed_cadence_demonstration import _service_run
from tests.simulation.test_ais_schedule_and_oracle import scientific_payload


ROOT = PROJECT_ROOT
ORDINARY = ROOT / "scenarios/Examples/cartagena_demonstration.json"
DELAYED = ROOT / "scenarios/Examples/cartagena_retardos_experimentales.json"


def _track(time, *, number="TR001", origin=0., identity=None, classification=None,
           confirmed=True):
    return {"number": number, "confirmed": confirmed, "last_kinematic_at": origin,
            "position_aoi": time-origin, "identity_at": identity,
            "identity_aoi": None if identity is None else time-identity,
            "classification_at": classification,
            "classification_aoi": None if classification is None else time-classification}


def _frame(time, *tracks):
    return {"time": time, "tracks": list(tracks)}


def test_source_ages_use_actual_origins_at_incorporation_without_changing_combined():
    frames = [_frame(0., _track(0., confirmed=False)),
              _frame(5., _track(5., origin=4., identity=4.)),
              _frame(10., _track(10., origin=8., identity=4., classification=7.)),
              _frame(15., _track(15., origin=8., identity=4., classification=7.))]
    original = deepcopy(frames)
    updates = [(0., "TR001", "radar", 0.), (5., "TR001", "ais", 4.),
               (10., "TR001", "radar", 8.)]
    combined = reconstruct_aoi(frames, "TR001", end_time=15.5)
    history = reconstruct_aoi(frames, "TR001", end_time=15.5, position_updates=updates)
    assert set(history.publication) == set(AOI_ORIGINS) | set(SOURCE_AOI_ORIGINS)
    for field in AOI_ORIGINS:
        assert history.publication[field][0] == combined.publication[field][0]
        assert history.evolution[field][0] == combined.evolution[field][0]
        # NaN gaps cannot compare equal by normal list equality.
        for actual, expected in zip(history.publication[field][1], combined.publication[field][1]):
            assert math.isnan(actual) if math.isnan(expected) else actual == expected
        for actual, expected in zip(history.evolution[field][1], combined.evolution[field][1]):
            assert math.isnan(actual) if math.isnan(expected) else actual == expected
    assert history.publication["radar_position_aoi"] == ([0., 5., 10., 15.], [0., 5., 2., 7.])
    assert math.isnan(history.publication["ais_position_aoi"][1][0])
    assert history.publication["ais_position_aoi"][1][1:] == [1., 6., 11.]
    assert history.evolution["radar_position_aoi"][1][-1] == 7.5
    assert history.evolution["ais_position_aoi"][1][-1] == 11.5
    assert history.evolution["classification_aoi"][1][-1] == 8.5
    assert frames == original


def test_source_curve_does_not_rejuvenate_before_availability_or_from_prediction():
    frames = [_frame(0., _track(0.)), _frame(5., _track(5., origin=4.)),
              _frame(10., _track(10., origin=4.))]
    history = reconstruct_aoi(frames, "TR001", position_updates=[
        (0., "TR001", "radar", 0.), (5., "TR001", "ais", 4.)])
    xs, ys = history.evolution["ais_position_aoi"]
    assert not any(x == 4. for x in xs)
    assert math.isnan(ys[0])
    assert ys[-1] == 6.
    assert history.publication["radar_position_aoi"][1] == [0., 5., 10.]


def test_missing_source_is_absent_and_global_mean_uses_confirmed_source_participants():
    frames = [_frame(5., _track(5., number="TR001", confirmed=False),
                     _track(5., number="TR002", origin=4., identity=4.)),
              _frame(10., _track(10., number="TR001"),
                     _track(10., number="TR002", origin=4., identity=4.))]
    updates = [(0., "TR001", "radar", 0.), (5., "TR002", "ais", 4.)]
    history = reconstruct_aoi(frames, position_updates=updates)
    assert math.isnan(history.publication["radar_position_aoi"][1][0])
    assert history.publication["radar_position_aoi"][1][1] == 10.
    assert history.publication["ais_position_aoi"][1] == [1., 6.]
    individual = reconstruct_aoi(frames, "TR001", position_updates=updates)
    assert individual.publication["radar_position_aoi"][1] == [5., 10.]
    assert all(math.isnan(value) for value in individual.publication["ais_position_aoi"][1])


def test_drop_and_execution_reset_do_not_extend_or_reuse_source_origins():
    frames = [_frame(0., _track(0., origin=0.)), _frame(10., _track(10., origin=10.))]
    history = reconstruct_aoi(frames, "TR001", boundaries=[(4., "TR001"), (10., None)],
                              end_time=12., position_updates=[(0., "TR001", "ais", 0.),
                                                             (10., "TR001", "radar", 10.)])
    xs, ys = history.evolution["ais_position_aoi"]
    assert xs[:3] == [0., 4., 4.]
    assert ys[:2] == [0., 4.]
    assert all(math.isnan(value) for value in ys[2:])
    assert history.publication["radar_position_aoi"][1][-1] == 0.
    assert history.evolution["radar_position_aoi"][1][-1] == 2.


def test_older_origin_never_replaces_fresher_source_and_invalid_future_origin_fails():
    frames = [_frame(5., _track(5., origin=4.)), _frame(10., _track(10., origin=4.))]
    history = reconstruct_aoi(frames, "TR001", position_updates=[
        (5., "TR001", "radar", 4.), (10., "TR001", "radar", 2.)])
    assert history.publication["radar_position_aoi"][1] == [1., 6.]
    with pytest.raises(ValueError, match="later than its recorded incorporation"):
        reconstruct_aoi(frames, position_updates=[(5., "TR001", "radar", 6.)])


def test_analysis_history_reuses_compact_source_query_across_track_selection():
    class Reader:
        calls = 0
        last_time = 5.

        def aoi_boundaries(self):
            return []

        def publication_metric_details(self):
            return []

        def kinematic_updates(self):
            self.calls += 1
            return [(5., "TR001", "radar", 4.)]

        def iter_publications(self):
            yield _frame(5., _track(5., origin=4.))

    reader = Reader()
    worker = SimpleNamespace(_boundaries=None, _gospa=None, _kinematic_updates=None, _closing=False)
    for selected in (None, "TR001", "TR002"):
        result = AnalysisQueries.query(worker, reader, "history", {"selected": selected})
        assert set(result["ages"].publication) == set(AOI_ORIGINS) | set(SOURCE_AOI_ORIGINS)
    assert reader.calls == 1


def _record(report_id, kind, observed, incorporated, *, status="incorporated",
            association="confirmed_update", track_number="TR001"):
    return ReportRecord(report_id, kind, kind, observed, None, None, sent_at=observed,
                        received_at=observed+.25, incorporated_at=incorporated,
                        decision_at=incorporated, status=status, association=association,
                        track_number=track_number)


def test_recorded_source_query_excludes_duplicates_oos_nonkinematic_and_no_track(tmp_path):
    path = tmp_path / "eligibility.sqlite"
    store = RecordingStore(path, {}, "source-origins")
    try:
        for row in [_record("radar-old", "radar", 1., 5.),
                    _record("radar-new", "radar", 3., 5.),
                    _record("ais", "ais", 2., 5., association="new_candidate"),
                    _record("duplicate", "ais", 4., 5., status="duplicate", association="duplicate"),
                    _record("oos", "radar", 4., None, status="rejected_out_of_sequence"),
                    _record("attribute-only", "ais", 4., 5., association="attribute_update"),
                    _record("no-track", "radar", 4., 5., track_number=None),
                    _record("ambiguous", "eoir", 4., 5., association="ambiguous", track_number=None)]:
            store.add_report(row)
        store.write_event({"event": "reference", "time": 5., "local_time": 5., "truth": []})
        store.write_event({"kind": "track_expired", "time": 9., "track_number": "TR001"})
        store.write_event({"event": "source_report", "kind": "radar", "observed_at": 3.})
    finally:
        store.close()
    before = sha256(path.read_bytes()).hexdigest()
    with RecordingReader(path) as reader:
        assert reader.kinematic_updates() == [(5., "TR001", "ais", 2.), (5., "TR001", "radar", 3.)]
        assert reader.kinematic_updates("TR002") == []
        assert reader.event_count() == reader.event_total == 3
        assert reader.event_count("reference") == 1
        assert reader.event_count("other") == 2
        assert len(reader.events(event_type="reference")) == 1
        assert len(reader.events(event_type="other")) == 2
        assert reader.events(event_type="reference")[0]["local_time"] == 5.
    assert sha256(path.read_bytes()).hexdigest() == before


def test_delayed_cartagena_changes_only_name_and_documented_link_conditions():
    ordinary = json.loads(ORDINARY.read_text(encoding="utf-8"))
    delayed = json.loads(DELAYED.read_text(encoding="utf-8"))
    normalised = deepcopy(delayed)
    normalised["name"] = ordinary["name"]
    for original, variant in zip(ordinary["sensors"], normalised["sensors"]):
        for name in ("send_delay", "delay", "delay_jitter"):
            variant[name] = original[name]
    assert normalised == ordinary
    assert {v["ais_class"] for v in delayed["vessels"]} == {"A", "B_SO", "B_CS", "none"}
    assert all(0 < sensor["send_delay"] < .25 and .25 < sensor["delay"] < 1.
               and sensor["delay_jitter"] == .05 for sensor in delayed["sensors"])


def test_delayed_cartagena_actual_tcp_reproducible_origins_waiting_and_reference(tmp_path):
    configuration = ScenarioConfig.load(DELAYED)
    first, reports, metadata = _service_run(configuration, tmp_path / "rate1", 1)
    second, repeated, repeated_metadata = _service_run(configuration, tmp_path / "rate10", 10)
    assert scientific_payload(first, reports) == scientific_payload(second, repeated)
    assert metadata["simulation_options"]["rate"] == 1
    assert repeated_metadata["simulation_options"]["rate"] == 10
    assert reports and {row.kind for row in reports} == {"radar", "ais", "eoir"}
    incorporated = [row for row in reports if row.status == "incorporated"]
    assert incorporated
    assert all(row.observed_at < row.sent_at < row.received_at <= row.incorporated_at
               for row in incorporated)
    assert any(row.incorporated_at > row.received_at for row in incorporated)
    for row in reports:
        assert row.effective_delay == pytest.approx(row.received_at-row.sent_at, abs=1e-12)
    assert all(point.time == frame.time for frame in first for point in frame.truth)
    assert all(frame.metrics.gospa is not None for frame in first)
    # A 5-s fusion cycle can dominate the subsecond link delays, so GOSPA need not be monotonic.
    assert [frame.time for frame in first] == list(range(0, 181, 5))
    assert not any(row.status == "rejected_out_of_sequence" for row in reports)

    path = next((tmp_path / "rate1" / "recordings").glob("*.sqlite"))
    with RecordingReader(path) as reader:
        updates = reader.kinematic_updates()
        origins = {}
        index = 0
        different_sources = False
        for frame in first:
            while index < len(updates) and updates[index][0] <= frame.time:
                _available, number, kind, origin = updates[index]
                origins.setdefault(number, {})[kind] = origin
                index += 1
            for track in frame.tracks:
                actual = origins[track.number]
                assert max(actual.values()) == track.last_kinematic_at
                if "radar" in actual and "ais" in actual:
                    different_sources |= actual["radar"] != actual["ais"]
        assert different_sources
        selected = first[-1].tracks[0].number
        history = reconstruct_aoi(reader.iter_publications(), selected,
                                  boundaries=reader.aoi_boundaries(),
                                  end_time=reader.last_time, position_updates=updates)
        assert any(math.isfinite(value) for value in history.publication["radar_position_aoi"][1])
        assert set(history.publication) == set(AOI_ORIGINS) | set(SOURCE_AOI_ORIGINS)

