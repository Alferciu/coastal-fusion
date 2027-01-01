"""Event support uses archival seconds and a separate publication clock."""
from concurrent.futures import CancelledError
from copy import copy
from dataclasses import replace
from types import SimpleNamespace
import json
import sqlite3

import pytest

from coastal_fusion.analysis_contracts import Entity, Scope, WorkControl
from coastal_fusion.study_data import localize
from coastal_fusion.study_events import report_events, report_statuses, timeline
from coastal_fusion.study_models import StudySpec


def test_decision_is_not_a_reception_or_an_incorporation():
    row = dict(status="rejected_out_of_sequence", observed_at=0., received_at=.000001,
               decision_at=.000003, incorporated_at=None)
    assert list(report_events(row)) == [("observation", 0.), ("reception", .000001), ("rejection", .000003)]
    assert list(report_events(dict(row, status="pending", decision_at=None))) == list(report_events(row))[:2]
    assert list(report_events(dict(row, status="duplicate")))[-1] == ("duplicate", .000003)
    tied = dict(status="incorporated", received_at=.125, incorporated_at=.125, association="new_candidate")
    assert list(report_events(tied)) == [("reception", .125), ("incorporation", .125), ("creation", .125)]


@pytest.fixture
def sources():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE reports(id INTEGER PRIMARY KEY,data TEXT)")
    db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY,time REAL, data TEXT)")
    record = dict(report_id="ABC", track_number="TR001", source_id="radar", observed_at=1.,
                  received_at=1.5, status="incorporated", incorporated_at=2.)
    for number in ("TR001", "TR002"):
        db.execute("INSERT INTO events(time,data) VALUES(3,?)",
                   (json.dumps(dict(kind="track_expired", track_number=number)),))
    db.execute("INSERT INTO reports(data) VALUES(?)", (json.dumps(record),))
    def frames():
        for i in range(3):
            yield dict(time=i, tracks=[dict(number="TR001", confirmed=i >= 1,
                                             status=("candidate", "confirmed", "lost")[i])])
    reader = SimpleNamespace(connection=db, source_names=lambda: {}, iter_publications=frames)
    yield tuple(SimpleNamespace(reader=copy(reader), check_revision=lambda: None,
                                info=SimpleNamespace(scopes=(Scope("x", variant=v, execution=v),)))
                for v in ("a", "b"))
    db.close()


def test_preserve_lanes_ties_filters_and_first_publication(sources):
    q = StudySpec(start=2., end=3., event_kinds=("incorporation", "publication", "transition",
                                                  "first_confirmation", "expiry"))
    rows = timeline(sources, q, "es", WorkControl()).events
    assert {e.lane for e in rows} == {"a", "b"}
    for lane in ("a", "b"):
        assert [e.kind for e in rows if e.lane == lane] == [
            "incorporation", "publication", "transition", "expiry", "expiry"]
    scope = sources[0].info.scopes[0]
    restricted = replace(q, start=1., tracks=frozenset({Entity(scope, "track", "TR001")}))
    filtered = timeline(sources, restricted, "en", WorkControl()).events
    assert [(e.time, e.lane) for e in filtered if e.kind == "first_confirmation"] == [(1., "a")]
    assert [(e.time, e.lane) for e in filtered if e.kind == "expiry"] == [(3., "a")]
    assert sum(e.kind == "publication" for e in filtered) == 4
    unmatched = timeline(sources, replace(q, report="missing"), "es", WorkControl()).events
    assert [e.kind for e in unmatched] == ["publication"] * 2
    stop = WorkControl()
    stop.cancel()
    with pytest.raises(CancelledError):
        timeline(sources, q, "es", stop)


def test_switching_event_language_keeps_report_identifiers_and_exact_instants(sources):
    source = sources[0]
    record = dict(report_id="Publicación", track_number="TR001", observed_at=1.500003,
                  received_at=1.500004, status="invalid")
    source.reader.connection.execute("INSERT INTO reports(data) VALUES(?)", (json.dumps(record),))
    query = StudySpec(event_kinds=("observation", "reception"), report=record["report_id"])
    data = timeline(sources, query, "es", WorkControl())
    translated = localize(data, "en")
    assert translated.description.startswith("Logical time") and translated.description.endswith("Publicación")
    assert {e.label for e in translated.events} == {"Observation", "Reception"}
    for before, after in zip(data.events, translated.events, strict=True):
        assert before.time == after.time and before.lane == after.lane
        assert before.detail == after.detail and "Publicación" in after.detail
    assert localize(translated, "es") == data


def test_publication_requires_exact_report_and_track_in_same_scope(sources):
    a, b = sources
    a.info.scopes = (Scope('source', variant='cycles-0.7'),)
    b.info.scopes = (Scope('source', variant='immediate'),)
    a.reader.iter_publications = lambda: iter((
        dict(time=2., tracks=[dict(number='TR001', report_ids=['OTHER']),
                              dict(number='TR002', report_ids=['ABC'])]),
        dict(time=2.3, tracks=[dict(number='TR001', report_ids=['ABC'])]),
    ))
    b.reader.iter_publications = lambda: iter((dict(time=2., tracks=[dict(number='TR001')]),))
    data = timeline(sources, StudySpec(report="abc", start=1.6), "es", WorkControl())
    assert data.report_id == "ABC"
    assert report_statuses(data, 1.6, "es") == (("Ciclo de 0,7 s", "Pendiente"), ("Inmediato", "Pendiente"))
    assert report_statuses(data, 2., "es") == (("Ciclo de 0,7 s", "Incorporado"), ("Inmediato", "Incorporado"))
    assert report_statuses(data, 2.3, "en") == (
        ("0.7 s cycle", "Incorporated and published"), ("Immediate", "Incorporated"))
    assert [(e.time, e.scope.variant, e.public_tracks) for e in data.events if e.public_tracks] == [
        (2.3, "cycles-0.7", ("TR001",))]
    assert {e.lane for e in localize(data, "en").events} == {"0.7 s cycle", "Immediate"}


def test_report_instant_is_inclusive_and_decision_does_not_leak_into_past(sources):
    source = sources[0]
    record = dict(report_id="R", status="rejected_out_of_sequence", observed_at=1.5,
                  received_at=1.500003, decision_at=1.500003)
    source.reader.connection.execute("INSERT INTO reports(data) VALUES(?)", (json.dumps(record),))
    q = StudySpec(report="R", start=1.5, end=1.500003)
    data = timeline(sources, q, "es", WorkControl())
    assert [s for _, s in report_statuses(data, 1.500002, "es")] == ["Observado"]*2
    assert [s for _, s in report_statuses(data, 1.500003, "es")] == ["Rechazado"]*2
    assert not report_statuses(data, None, "es")
    pending = timeline(sources, replace(q, report="ABC"), "es", WorkControl())
    assert [s for _, s in report_statuses(pending, 1.500003, "es")] == ["Pendiente"]*2


def test_ambiguous_search_never_attests_to_a_specific_report(sources):
    sources[0].reader.iter_publications = lambda: iter((
        dict(time=2., tracks=[dict(number="TR001", report_ids=["ABC"])]),))
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE reports(id INTEGER PRIMARY KEY,data TEXT)")
        record = dict(report_id="ABC2", status="pending", observed_at=1., received_at=1.5)
        db.execute("INSERT INTO reports(data) VALUES(?)", (json.dumps(record),))
        sources[1].reader.connection = db
        data = timeline(sources, StudySpec(report="ABC"), "en", WorkControl())
        assert not data.report_id and not report_statuses(data, 2., "es")
        assert not any(e.public_tracks for e in data.events)
        assert "Multiple matches" in data.note
        received = timeline((sources[1],), StudySpec(report="ABC"), "en", WorkControl())
        assert report_statuses(received, 2., "en") == (("b", "Received"),)
    finally:
        db.close()
