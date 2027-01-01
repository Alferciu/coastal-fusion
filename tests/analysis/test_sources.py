"""Small independent, read-only sources. No capture, tracking or tape replay."""

from concurrent.futures import CancelledError
from contextlib import closing
import csv
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3

import pytest

from coastal_fusion.analysis_contracts import Capability, Entity, Query, WorkControl
from coastal_fusion.analysis_sources import ScenarioSource, StatisticsSource, states
from coastal_fusion.batch_statistics import _TABLES, _write_table, analyze_batch
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import MetricPoint, Snapshot, TrackSnapshot, TruthPoint
from coastal_fusion.recording_source import RecordingSource
from tests.batch_statistics_factory import write_example_batch
from tests.recording_factory import write_current_recording


def _snapshots():
    for index, execution in enumerate(("first", "first", "second")):
        stamp = index * .25
        track = TrackSnapshot("TR001", True, "confirmed", stamp, (5., 1., 0., 0.),
                              ((1., 0., 0., 0.),) * 4, stamp, stamp, 3, (), 0.)
        truth = TruthPoint("boat", stamp, (5., 1., 0., 0.), "boat", "123", execution_id=execution)
        yield Snapshot(stamp, (track,), (truth,), MetricPoint(stamp, 0., 0., 0., 0., 1, 1, 0),
                       stamp, execution_id=execution)


def test_nominal_contents_are_not_claimed_as_observations(tmp_path):
    path = tmp_path / "scenario.json"
    scenario = ScenarioConfig()
    scenario.save_scenario(path)
    source = ScenarioSource(path)
    assert source.info.capabilities == {Capability.NOMINAL}
    assert [key.identifier for key in source.entities if key.kind == "object"] == [v.truth_id for v in scenario.vessels]
    assert source.configuration() == json.loads(path.read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        list(states(source))
    path.write_text("{}")
    with pytest.raises(ValueError):
        ScenarioSource(path)


def test_scoped_states_keep_time_and_raw_values_and_scan_once(tmp_path, monkeypatch):
    path = write_current_recording(tmp_path / "test.sqlite", ScenarioConfig(), _snapshots())
    before = path.read_bytes()
    sidecars = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p != path}
    with RecordingSource(path) as source:
        first, second = source.info.scopes
        assert first.execution == "first" and second.execution == "second"
        assert source.info.fingerprint == sha256(before).hexdigest()
        assert Capability.ASSIGNMENTS not in source.info.capabilities
        assert [p.snapshot for p in source.publications()] == list(_snapshots())
        assert list(source.publications(Query(frozenset()))) == []
        assert dict(next(source.publications()).values)["gospa"] == 0.
        assert [x.time for x in states(source, Query(frozenset({second})), kind="object")] == [.5]
        calls = []
        original = source.publications

        def observe(*args, **kwargs):
            calls.append(1)
            yield from original(*args, **kwargs)

        monkeypatch.setattr(source, "publications", observe)
        keys = [Entity(first, "track", f"TR{number:03}") for number in range(1, 2001)]
        samples = list(states(source, Query(start=.25), entities=keys))
        assert [s.time for s in samples] == [.25] and calls == [1]
        assert list(states(source, entities=())) == [] and calls == [1]
        with pytest.raises(ValueError, match="different source"):
            list(states(source, entities=[Entity(replace(first, source="other"), "track", "TR001")]))
    assert path.read_bytes() == before
    assert sidecars == {p.name: p.read_bytes() for p in tmp_path.iterdir() if p != path}
    with pytest.raises(ValueError, match="Closed"):
        list(source.publications())


def test_archived_wal_is_read_on_an_isolated_copy(tmp_path):
    path = write_current_recording(tmp_path / "fixture.sqlite", ScenarioConfig(), _snapshots())
    # Freeze bytes of a committed change which only exists in WAL.
    archived = tmp_path / "archived.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("""UPDATE metadata SET data='"WAL only"' WHERE key='recording_name'""")
        db.commit()
        for suffix in ("", "-wal"):
            shutil.copyfile(str(path) + suffix, str(archived) + suffix)
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    with RecordingSource(archived) as source:
        assert source.reader.metadata["recording_name"] == "WAL only"
        assert len(list(source.publications())) == 3
        assert source.read_path != source.path
    assert not source.read_path.exists()
    assert original == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_desktop_protects_original_and_releases_auxiliary_readers(qtbot, tmp_path, monkeypatch):
    from PySide6 import QtWidgets
    from coastal_fusion.product_window import ProductWindow
    from coastal_fusion.recording_dialog import RecordingManagerDialog

    original = write_current_recording(tmp_path / "input.sqlite", ScenarioConfig(), _snapshots())
    wal = Path(str(original) + "-wal")
    wal.touch()
    before = original.read_bytes(), wal.read_bytes()
    window = ProductWindow(recording_directory=tmp_path / "recordings", reception_port=0)
    qtbot.addWidget(window)
    window.timer.stop()
    window.analysis.open_recording(original, cursor_time=.25)
    temporary = window.analysis.reader.path
    assert temporary != original and temporary.is_file()
    manager = RecordingManagerDialog(window)
    qtbot.addWidget(manager)
    monkeypatch.setattr(manager, "selected_paths", lambda: [original.resolve()])
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *args: pytest.fail("Unsafe deletion prompt."))
    manager.remove_selected()
    assert "close this recording" in manager._error
    window._open_track_reports(2, "TR001")
    dialog, = window._track_report_dialogs
    assert dialog.reader.path == temporary and dialog.isVisible()
    window.analysis.close_recording()
    assert not temporary.exists()
    qtbot.waitUntil(lambda: not window._track_report_dialogs)
    assert before == (original.read_bytes(), wal.read_bytes())


def test_mutated_or_cancelled_sources_are_not_silently_reused(tmp_path):
    path = write_current_recording(tmp_path / "test.sqlite", ScenarioConfig(), _snapshots())
    with RecordingSource(path) as source:
        control = WorkControl(lambda n, total, stage: control.cancel() if n == 1 else None)
        with pytest.raises(CancelledError):
            list(source.publications(control=control))
        assert len(list(source.publications())) == 3
        Path(str(path) + "-wal").touch()
        with pytest.raises(ValueError, match="changed"):
            list(source.publications())


def test_index_handles_bom_unicode_multiline_quoted_names_and_empty_cells(tmp_path):
    series, summary = write_example_batch(tmp_path)
    raw = series.read_text(encoding="utf-8")
    config = json.loads(summary.read_text(encoding="utf-8"))
    name = 'Canal, "γ"\r\nNorte'
    for run in config["runs"]:
        run["scenario"] = name
    raw = raw.replace("Prueba de estadísticas", '"Canal, ""γ""\r\nNorte"')
    series.write_bytes(raw.encode("utf-8-sig"))
    config["series"]["sha256"] = sha256(series.read_bytes()).hexdigest()
    summary.write_text(json.dumps(config), encoding="utf-8")
    result = analyze_batch(series, summary)
    src = result.source
    assert src.info.capabilities == {Capability.REFERENCE_IDS, Capability.ASSIGNMENTS,
                                     Capability.PUBLICATIONS, Capability.GOSPA, Capability.AOI_MEANS}
    assert len(list(src.publications())) == 150
    assert list(src.publications(Query(frozenset()))) == []
    with pytest.raises(ValueError, match="track_states"):
        list(states(src))
    scope = next(s for s in src.info.scopes if s.seed == 6019 and s.variant == "cycles-2" and s.condition == "baseline")
    rows = list(src.publications(Query(frozenset({scope}), 1, 4)))
    assert scope.scenario == name and src.variant(scope)["cycle_s"] == 2.
    assert rows[0].matches == () and rows[0].confirmed == 0
    assert rows[2].truth_ids == ("boat",) and not rows[2].published and rows[2].matches is None
    assert rows[3].truth_ids is None and rows[3].published
    assert rows[2].confirmed is None and dict(rows[2].values)["gospa"] is None
    assert dict(rows[1].values)["availability_position"] == 0
    with pytest.raises(ValueError, match="Unknown batch"):
        list(src.publications(Query(frozenset({replace(scope, source="wrong")}))))
    control = WorkControl(lambda n, total, stage: control.cancel() if n else None)
    with pytest.raises(CancelledError):
        list(src.publications(control=control))
    # Changing the file invalidates the index, even if the old query uses another run.
    with series.open("ab") as stream:
        stream.write(b"\n")
    with pytest.raises(ValueError, match="changed"):
        list(src.publications(Query(frozenset({scope}))))


def test_derived_sources_keep_parent_method_and_sample_counts(tmp_path):
    batch = analyze_batch(*write_example_batch(tmp_path / "input", include_immediate=True))
    fingerprints = set()
    for filename, attribute, fields in _TABLES:
        derived = StatisticsSource(batch, filename)
        source = derived.info
        assert source.version == batch.version
        assert source.method.version == "1"
        assert source.method.population and source.method.weighting
        assert source.parents == (batch.source.info.fingerprint,)
        assert source.fingerprint not in fingerprints
        fingerprints.add(source.fingerprint)
        data = getattr(batch, attribute)
        output = tmp_path / filename
        _write_table(output, data, fields)
        assert derived.verify_table(output) == len(data)
        assert [row for _, row in derived.rows()] == list(data)
        assert not list(derived.rows(scopes=set()))
        assert all(r["metric"] == "gospa" for _, r in derived.rows(metrics={"gospa"}))
        output.write_bytes(output.read_bytes().replace(b"gospa", b"other", 1))
        with pytest.raises(ValueError, match="Different"):
            derived.verify_table(output)


def test_paired_scope_separates_baselines_and_single_use_filters(tmp_path):
    batch = analyze_batch(*write_example_batch(tmp_path, include_immediate=True))
    data = StatisticsSource(batch, "paired-by-seed.csv")
    scopes = [s for s in data.info.scopes if s.condition == "baseline" and s.seed == 6017 and s.variant == "cycles-1"]
    assert {s.baseline for s in scopes} == {"available-0.52", "immediate"}
    for selected in scopes:
        rows = list(data.rows(scopes=iter([selected]), metrics=iter(["gospa"])))
        assert len(rows) == 1
        scope, row = rows[0]
        assert scope == selected and row["baseline"] == selected.baseline and row["direction"] == selected.direction


def test_large_json_fields_keep_all_reference_ids(tmp_path):
    series, summary = write_example_batch(tmp_path)
    with series.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    identifiers = ["boat", *(f"object-{i:08d}" for i in range(12000))]
    for row in rows:
        if row["time_s"] == "0":
            row["truth_ids"] = json.dumps(identifiers)
    with series.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    data = json.loads(summary.read_text(encoding="utf-8"))
    data["series"]["sha256"] = sha256(series.read_bytes()).hexdigest()
    summary.write_text(json.dumps(data), encoding="utf-8")
    old = csv.field_size_limit()
    source = analyze_batch(series, summary).source
    records = list(source.publications(Query(end=0)))
    assert len(records) == 30 and all(row.truth_ids == tuple(identifiers) for row in records)
    assert csv.field_size_limit() == old


def test_missing_expected_instants_must_be_explicit_even_in_unhashed_batches(tmp_path):
    series, summary = write_example_batch(tmp_path)
    data = json.loads(summary.read_text(encoding="utf-8"))
    data["runs"][0]["capture"] = {"effective_stop": 5}
    del data["series"]["sha256"]
    summary.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Incomplete recorded campaign grid"):
        analyze_batch(series, summary)


def test_reference_only_and_interrupted_capture_have_no_invented_publications(tmp_path):
    from coastal_fusion.recording import RecordingStore

    path = tmp_path / "empty.sqlite"
    RecordingStore(path, ScenarioConfig().to_dict(), None).close("interrupted")
    with RecordingSource(path) as source:
        assert not source.info.capabilities and list(source.publications()) == []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE campaign_reference (time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        db.execute("INSERT INTO campaign_reference VALUES (0,'[]')")
    with RecordingSource(path) as source:
        assert source.info.capabilities == {Capability.REFERENCE_STATES, Capability.REFERENCE_IDS}
        row, = source.publications()
        assert row.truth_ids == () and not row.published and row.snapshot is None


def test_campaign_preserves_both_absent_and_reference_only_instants(tmp_path):
    from coastal_fusion.batch_export import AOI_COLUMNS
    from coastal_fusion.campaign_store import _SCHEMA
    from coastal_fusion.recording import RecordingStore

    path = tmp_path / "grid.sqlite"
    config = ScenarioConfig().to_dict()
    writer = RecordingStore(path, config, "test")
    writer.set_metadata("campaign_capture", {"effective_stop": 1})
    writer.close()
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(_SCHEMA)
        db.execute("CREATE TABLE campaign_reference (time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        db.execute("INSERT INTO campaign_reference VALUES (0,'[]')")
        variant = dict(id="one", status="completed", policy="immediate", configuration=config)
        db.execute("INSERT INTO campaign_variants VALUES('one',?)", (json.dumps(variant),))
        ages = dict.fromkeys(AOI_COLUMNS.values())
        for stamp in (0, 1):
            flags = dict(ages, publication=False, reference=stamp == 0, confirmed_tracks=None)
            db.execute("INSERT INTO variant_evaluations VALUES('one',?,0,?,NULL,?,?)",
                       (stamp, stamp == 0, json.dumps(ages), json.dumps(flags)))
    with RecordingSource(path) as source:
        empty, missing = source.publications()
        assert not empty.published and empty.reference == ()
        assert not missing.published and missing.reference is None
        assert dict(missing.values)["availability_position"] is None
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM variant_evaluations WHERE time=1")
    with pytest.raises(ValueError, match="Incomplete"):
        RecordingSource(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM variant_evaluations")
    with pytest.raises(ValueError, match="omits a recorded reference"):
        RecordingSource(path)
