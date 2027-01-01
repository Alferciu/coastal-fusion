"""Source contribution history is causal and does not claim current vision."""
from copy import deepcopy
from dataclasses import replace

import pytest

from coastal_fusion.config import SensorConfig
from coastal_fusion.domain import ReportRecord, TrackSnapshot
from coastal_fusion.provenance import source_provenance
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_current_recording


def track(**changes):
    values = dict(number="TR001", confirmed=True, status="coasting", time=30,
                  state=(100, 1, 200, 0), covariance=((1, 0, 0, 0),)*4,
                  internal_time=30, last_kinematic_at=20, distinct_hits=3,
                  source_ids=("radar-raw", "camera-raw"), position_aoi=10,
                  classification="Small boat", classification_source="camera-raw",
                  classification_at=8, classification_aoi=22)
    values.update(changes)
    return TrackSnapshot(**values)


def report(identifier="r1", source="radar-raw", kind="radar", observed=20,
           received=21, incorporated=22, **changes):
    values = dict(report_id=identifier, source_id=source, kind=kind,
                  observed_at=observed, scheduled_send_at=observed, requested_delay=0,
                  sent_at=observed, received_at=received, incorporated_at=incorporated,
                  decision_at=incorporated, status="incorporated", track_number="TR001")
    values.update(changes)
    return ReportRecord(**values)


def test_historical_sources_remain_when_their_details_are_missing():
    rows = source_provenance(track(), [report()], [], 30, 5)
    assert [row["source_id"] for row in rows] == ["camera-raw", "radar-raw"]
    assert "TR001" not in [row["source_id"] for row in rows]
    assert rows[0]["age"] is None and rows[0]["latest_received_at"] is None
    assert rows[0]["recent"] is False
    assert rows[1]["age"] == 10 and rows[1]["recent"] is False
    assert all(row["current_observability"] == "unknown" for row in rows)


def test_independent_timestamp_maxima_and_age_of_last_received_older_report():
    reports = [report("new-observation", observed=20, received=21, incorporated=29),
               report("late-older-observation", observed=10, received=28, incorporated=28)]
    row = source_provenance(track(source_ids=("radar-raw",)), reports, [], 30, 10)[0]
    assert row["latest_report_id"] == "new-observation"
    assert (row["latest_received_at"], row["latest_observed_at"], row["latest_incorporated_at"]) == (28, 20, 29)
    assert row["age"] == 10 and row["recent"] is True
    assert row["latest_received_report_id"] == "late-older-observation"
    assert row["latest_received_report_observed_at"] == 10
    assert row["latest_received_report_age"] == 20


@pytest.mark.parametrize("changes", [
    {"status": "pending_fusion"}, {"status": "duplicate"},
    {"status": "rejected_out_of_sequence"}, {"track_number": "T002"},
    {"incorporated_at": None}, {"received_at": None},
    {"observed_at": 31}, {"received_at": 31}, {"incorporated_at": 31},
    {"decision_at": 31}, {"sent_at": 31}, {"observed_at": float("nan")},
])
def test_unincorporated_wrong_track_and_future_information_is_excluded(changes):
    candidate = report(**changes)
    row = source_provenance(track(source_ids=("radar-raw",)), [candidate], [], 30, 5)[0]
    assert row["latest_report_id"] is None
    assert row["age"] is None and row["recent"] is False


def test_deterministic_ties_raw_source_ids_and_public_names():
    reports = [report("a"), report("z")]
    sensors = [{"source_id": "radar-raw", "name": "Radar del puerto", "kind": "radar"}]
    one = source_provenance(track(), reports, sensors, 30, 10)
    two = source_provenance(track(), list(reversed(reports)), sensors, 30, 10)
    assert one == two
    row = one[1]
    assert row["name"] == "Radar del puerto" and row["source_id"] == "radar-raw"
    assert row["kind"] == "radar" and row["latest_report_id"] == "z"
    # No rule guesses IDs from a prefix: a source genuinely named T001 remains a source.
    sensor = SensorConfig(kind="eoir", name="Camera", node_id="T001")
    result = source_provenance(track(source_ids=(sensor.source_id,)), [], [sensor], 30, 5)[0]
    assert result["source_id"] == sensor.source_id and result["name"] == "Camera"


def test_prediction_and_changed_field_of_view_do_not_rejuvenate_or_erase_classification():
    original = track()
    report_ = report(source="camera-raw", kind="eoir", observed=8, received=9, incorporated=10,
                     classification="Small boat")
    sensor = {"source_id": "camera-raw", "name": "Camera", "kind": "eoir", "fov_deg": 1,
              "heading_deg": 180, "max_range_m": 1}
    saved = deepcopy((original, report_, sensor))
    first = source_provenance(original, [report_], [sensor], 20, 5)[0]
    later = source_provenance(replace(original, time=30, predicted=True), [report_], [sensor], 30, 5)[0]
    assert first["age"] == 12 and later["age"] == 22
    assert later["recent"] is False and later["current_observability"] == "unknown"
    assert original.classification == "Small boat" and original.classification_at == 8
    assert (original, report_, sensor) == saved


def test_source_classification_stays_with_its_own_causal_report(tmp_path):
    history = [report('first', source='camera-raw', kind='eoir', observed=8, received=9, incorporated=10,
                      classification='Small boat'),
               report('no-class', source='camera-raw', kind='eoir', observed=11, received=12, incorporated=13),
               report('other-camera', source='camera-other', kind='eoir', observed=14, received=15, incorporated=16,
                      classification='Large vessel'),
               report('too-late', source='camera-raw', kind='eoir', observed=17, received=18, incorporated=21,
                      classification='Large vessel')]
    sources = {row['source_id']: row for row in source_provenance(track(), history, [], 20, 5)}
    camera = sources['camera-raw']
    assert camera['latest_report_id'] == 'no-class'
    assert camera['latest_classification'] == 'Small boat' and camera['classification_observed_at'] == 8
    assert sources['camera-other']['latest_classification'] == 'Large vessel'
    assert sources['radar-raw']['latest_classification'] is None
    path = write_current_recording(tmp_path / 'camera-evidence.sqlite', {}, reports=history)
    with RecordingReader(path) as reader:
        assert source_provenance(track(), reader.track_contributions_at('TR001', 20), [], 20, 5) == list(sources.values())


def test_ais_navigation_status_is_causal_and_kept_per_source_and_mmsi(tmp_path):
    identity = '224000001'
    estimate = track(source_ids=('ais-a', 'ais-b', 'ais-c'), identity=identity)
    status = report('anchored', source='ais-a', kind='ais', observed=2., received=3., incorporated=4.,
                    identity=identity, ais_class='A', navigation_status='at_anchor', execution_id='run')
    history = [status,
               replace(status, report_id='no-status', observed_at=10., received_at=11., incorporated_at=12.,
                       navigation_status=None),
               replace(status, report_id='foreign-mmsi', identity='224000002', observed_at=12.,
                       received_at=13., incorporated_at=14., navigation_status='under_way'),
               replace(status, report_id='b-class', source_id='ais-b', ais_class='B_SO'),
               replace(status, report_id='at-sea', source_id='ais-c', navigation_status='under_way'),
               replace(status, report_id='new-status', observed_at=14., received_at=15., incorporated_at=16.,
                       decision_at=16., navigation_status='moored')]
    other_execution = replace(status, report_id='other-run', execution_id='other', observed_at=13.,
                              received_at=14., incorporated_at=15., navigation_status='fishing')
    path = write_current_recording(tmp_path / 'ais-navigation.sqlite', {}, reports=(*history, other_execution))
    with RecordingReader(path) as reader:
        for timestamp, expected in ((15., ('at_anchor', 2.)), (16., ('moored', 14.))):
            recorded = reader.track_contributions_at(estimate.number, timestamp, identity=identity, execution_id='run')
            sources = source_provenance(estimate, recorded, [], timestamp, 5)
            assert sources == source_provenance(estimate, history, [], timestamp, 5)
            assert [(row['navigation_status'], row['navigation_observed_at']) for row in sources] == [
                expected, (None, None), ('under_way', 2.),
            ]


@pytest.mark.parametrize("now,recent", [(float("nan"), 5), (30, -1), (30, float("inf"))])
def test_display_time_and_interval_must_be_valid(now, recent):
    with pytest.raises(ValueError):
        source_provenance(track(), [], [], now, recent)
