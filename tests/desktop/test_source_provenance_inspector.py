"""Inspector provenance is derived from public estimates and recorded decisions."""
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace

import pytest

from coastal_fusion.config import TrackingConfig
from coastal_fusion.domain import Observation, ReportRecord, SensorContext, TrackSnapshot
from coastal_fusion.provenance import source_provenance
from coastal_fusion.reception import _Coordinator
from coastal_fusion.recording import RecordingReader, RecordingStore
from coastal_fusion.source_inspection import calculated_track_geometry, duplicate_sources_at
from tests.recording_factory import write_current_recording


def track(**changes):
    fields = dict(number="TR001", confirmed=True, status="coasting", time=10.,
                  state=(310., 9., 420., 8.), covariance=((1., 0., 0., 0.),)*4,
                  internal_time=8., last_kinematic_at=8., distinct_hits=2,
                  source_ids=("ais-a",), position_aoi=2., identity="224000001",
                  identity_source="ais-a", identity_at=8., identity_aoi=2.)
    fields.update(changes)
    return TrackSnapshot(**fields)


def record(identifier="canonical", source="ais-a", **changes):
    fields = dict(report_id=identifier, source_id=source, kind="ais", observed_at=8.,
                  scheduled_send_at=8., requested_delay=0., sent_at=8., received_at=8.5,
                  incorporated_at=9., decision_at=9., status="incorporated",
                  association="confirmed_update", track_number="TR001",
                  values=(310., 420.), identity="224000001", execution_id="run-1")
    fields.update(changes)
    return ReportRecord(**fields)


def copy_record(identifier="copy-b", source="ais-b", **changes):
    fields = dict(status="duplicate", association="duplicate", received_at=8.75,
                  decision_at=9., incorporated_at=None)
    fields.update(changes)
    return record(identifier, source, **fields)


class PublicSource:
    east, north = 10., 20.

    def __getattr__(self, name):
        raise AssertionError("Non-position source field was read: " + name)


class PublishedEstimate:
    # No truth, configuration, world, covariance or velocity attributes exist.
    time, state = 10., (310., 1234., 420., 5678.)

    def __getattr__(self, name):
        raise AssertionError("Private/non-publication field was read: " + name)


def test_eoir_calculated_distance_works_without_any_true_reference_or_camera_range():
    geometry = calculated_track_geometry(PublicSource(), PublishedEstimate(), 10.)
    assert geometry == {"distance_m": 500., "bearing_deg": pytest.approx(36.86989764584402),
                        "reference_time": 10.}


def test_distance_uses_published_prediction_not_old_internal_state_or_measurement_origin():
    estimate = track()
    before = deepcopy(estimate)
    geometry = calculated_track_geometry({"east": 10., "north": 20., "max_range_m": 1.}, estimate, 10.)
    assert geometry["distance_m"] == 500.
    assert geometry["reference_time"] == 10.
    assert estimate.internal_time == estimate.last_kinematic_at == 8.
    assert estimate == before


@pytest.mark.parametrize("sensor,estimate,instant", [
    (None, track(), 10.), ({"east": 10.}, track(), 10.),
    ({"east": float("nan"), "north": 20.}, track(), 10.),
    ({"east": 10., "north": 20.}, track(time=9.), 10.),
    ({"east": 10., "north": 20.}, track(state=(float("inf"), 0., 420., 0.)), 10.),
    ({"east": 10., "north": 20.}, track(), float("nan")),
])
def test_missing_or_incoherent_geometry_does_not_invent_a_distance(sensor, estimate, instant):
    assert calculated_track_geometry(sensor, estimate, instant) is None


def test_zero_distance_is_valid_but_has_no_defined_bearing():
    assert calculated_track_geometry({"east": 310., "north": 420.}, track(), 10.) == {
        "distance_m": 0., "bearing_deg": None, "reference_time": 10.}


def sources():
    return [{"node_id": "ais-a", "name": "AIS one"},
            {"node_id": "ais-b", "name": "AIS two"},
            {"node_id": "ais-c", "name": "AIS three"}]


def test_duplicate_receivers_are_separate_from_actual_updates_and_do_not_rejuvenate_attributes(tmp_path):
    estimate = track()
    reports = [record(), copy_record(), copy_record("copy-c", "ais-c", track_number=None)]
    saved = deepcopy((estimate, reports))
    path = write_current_recording(tmp_path/"copies.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        rows = duplicate_sources_at(reader, estimate, 10., sources(), "run-1")
        assert [row["source_id"] for row in rows] == ["ais-b", "ais-c"]
        assert [row["name"] for row in rows] == ["AIS two", "AIS three"]
        assert all(row["role"] == "duplicate_reception" and row["duplicate_count"] == 1 for row in rows)
        assert all(row["latest_report"].incorporated_at is None for row in rows)
        assert source_provenance(estimate, reports, sources(), 10., 10.)[0]["source_id"] == "ais-a"
        assert len(source_provenance(estimate, reports, sources(), 10., 10.)) == 1
        assert reader.report_count == 3
    assert (estimate, reports) == saved
    assert estimate.position_aoi == estimate.identity_aoi == 2.
    assert estimate.source_ids == ("ais-a",)


def test_duplicate_query_reads_only_report_evidence_and_never_private_reference_tables(tmp_path):
    reports = [record(), copy_record()]
    path = write_current_recording(tmp_path/"no-reference.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        touched = []

        def authorize(action, table, _column, _database, _trigger):
            if action == sqlite3.SQLITE_READ:
                touched.append(table)
                if table in {"evaluations", "snapshots", "metadata", "executions"}:
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        reader.connection.set_authorizer(authorize)
        assert duplicate_sources_at(reader, track(), 10., sources(), "run-1")[0]["source_id"] == "ais-b"
        assert "reports" in touched
        assert not {"evaluations", "snapshots", "metadata", "executions"}.intersection(touched)


@pytest.mark.parametrize("change", [
    {"status": "pending_fusion"}, {"association": "unassociated"},
    {"kind": "radar"}, {"kind": "eoir"}, {"track_number": "TR002"},
    {"observed_at": 10.5}, {"received_at": 10.5}, {"decision_at": 10.5},
    {"sent_at": 10.5}, {"decision_at": None}, {"execution_id": "run-2"},
])
def test_duplicate_display_excludes_unavailable_unclassified_or_other_execution_decisions(tmp_path, change):
    reports = [record(), copy_record(**change)]
    path = write_current_recording(tmp_path/"causal.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        assert duplicate_sources_at(reader, track(), 10., sources(), "run-1") == []
    assert duplicate_sources_at(None, track(), 10., sources(), "run-1", reports=reports) == []


@pytest.mark.parametrize("change", [
    {"identity": "224000002"}, {"observed_at": 7.}, {"values": (311., 420.)},
    {"values": (310., 420., 0.)}, {"execution_id": "run-2"},
])
def test_trackless_duplicate_requires_complete_existing_product_not_mmsi_alone(tmp_path, change):
    reports = [record(), copy_record(track_number=None, **change)]
    path = write_current_recording(tmp_path/"strict-product.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        assert duplicate_sources_at(reader, track(), 10., sources()) == []
    assert duplicate_sources_at(None, track(), 10., sources(), reports=reports) == []


def test_trackless_copy_does_not_reveal_a_canonical_association_before_its_decision(tmp_path):
    reports = [record(decision_at=11., incorporated_at=11.), copy_record(track_number=None)]
    path = write_current_recording(tmp_path/"later-association.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        assert duplicate_sources_at(reader, track(), 10., sources(), "run-1") == []
        assert len(duplicate_sources_at(reader, track(), 11., sources(), "run-1")) == 1


def test_database_and_memory_fallback_keep_counts_latest_receipt_and_full_numeric_equality(tmp_path):
    reports = [record(values=(310, 420)), copy_record(track_number=None),
               copy_record("second-copy", received_at=9.5, decision_at=10., track_number=None),
               copy_record("future-copy", received_at=10.5, decision_at=11., track_number=None)]
    path = write_current_recording(tmp_path/"latest.sqlite", {}, reports=reports)
    memory = duplicate_sources_at(None, track(), 10., sources(), "run-1", reports=reports)
    with RecordingReader(path) as reader:
        stored = duplicate_sources_at(reader, track(), 10., sources(), "run-1")
        assert stored == memory
        assert stored[0]["duplicate_count"] == 2
        assert stored[0]["latest_report_id"] == "second-copy"
        assert stored[0]["latest_received_at"] == 9.5
        assert stored[0]["age"] == 2.


def test_independent_radar_and_camera_contributors_remain_updates_not_duplicate_receivers(tmp_path):
    reports = [record(),
               record("radar-a", "radar-a", kind="radar", identity=None),
               record("radar-b", "radar-b", kind="radar", identity=None),
               record("camera-a", "camera-a", kind="eoir", identity=None, values=(.3,), association="attribute_update"),
               record("camera-b", "camera-b", kind="eoir", identity=None, values=(.3,), association="attribute_update")]
    estimate = track(source_ids=tuple(report.source_id for report in reports))
    path = write_current_recording(tmp_path/"independent.sqlite", {}, reports=reports)
    with RecordingReader(path) as reader:
        assert duplicate_sources_at(reader, estimate, 10., sources(), "run-1") == []
        contributions = source_provenance(estimate, reports, sources(), 10., 10.)
        assert {row["source_id"] for row in contributions} == set(estimate.source_ids)
        assert reader.report_count == 5


@pytest.mark.parametrize("different_ais_position", [False, True])
def test_existing_fusion_keeps_independent_radars_cameras_and_full_ais_products(tmp_path, different_ais_position):
    # The existing production cycle runs without any simulator or reference
    # provider. These exact public observations are the only measurements.
    contexts = {identifier: SensorContext(identifier, kind, identifier,
                range_std_m=1., position_std_m=1., bearing_std_deg=.1)
                for kind, identifiers in (("radar", ("radar-a", "radar-b")),
                    ("ais", ("ais-a", "ais-b", "ais-c")),
                    ("eoir", ("camera-a", "camera-b"))) for identifier in identifiers}
    settings = SimpleNamespace(tracking=TrackingConfig(confirmation_hits=1),
        epoch_datetime=datetime(2026, 1, 1, tzinfo=timezone.utc), fusion_period=1., fusion_start=0.)
    path = tmp_path/"actual-cycle.sqlite"
    store = RecordingStore(path, {}, "public-only")
    cycle = _Coordinator(settings, SimpleNamespace(contexts=contexts), store, 256)
    products = []
    try:
        for identifier, context in contexts.items():
            values = {"radar": (0., 1000.), "ais": (1000., 0.), "eoir": (0.,)}[context.kind]
            if different_ais_position and identifier == "ais-c":
                values = (1001., 0.)
            item = Observation(identifier, context.kind, identifier+"-report", "opaque-object", 0., values,
                               0., 0., "224000001" if context.kind == "ais" else None,
                               "Small boat" if context.kind == "eoir" else None, .9)
            product = record(item.report_id, identifier, kind=item.kind, observed_at=0.,
                scheduled_send_at=0., sent_at=0., received_at=0., status="pending_fusion",
                association="", track_number=None, incorporated_at=None, decision_at=None,
                values=item.values, identity=item.identity, classification=item.classification)
            store.add_report(product)
            cycle.waiting.append((item, product))
            cycle._counts["received"] += 1
            products.append(product)
        frame = cycle.advance(0.)[-1]
        assert frame.truth == () and frame.metrics.gospa is None
        assert len(frame.tracks) == 1
        assert all(product.status == "incorporated" for product in products if product.kind in {"radar", "eoir"})
        duplicates = [product for product in products if product.status == "duplicate"]
        expected = {"ais-b"} if different_ais_position else {"ais-b", "ais-c"}
        assert {product.source_id for product in duplicates} == expected
        assert all(product.incorporated_at is None for product in duplicates)
        if different_ais_position:
            assert next(product for product in products if product.source_id == "ais-c").status == "incorporated"
        before = deepcopy(frame)
        with RecordingReader(path) as reader:
            rows = duplicate_sources_at(reader, frame.tracks[0], 0., [], "run-1")
            assert {row["source_id"] for row in rows} == expected
            assert reader.report_count == len(products)
        assert frame == before
    finally:
        store.close()
