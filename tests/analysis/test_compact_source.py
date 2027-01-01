"""Compact capture and retention checks using controlled SQLite rows."""

from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

import pytest

from coastal_fusion.analysis_contracts import Capability, Entity, Query, WorkControl
from coastal_fusion.batch_export import AOI_COLUMNS, BatchSeries
from coastal_fusion.campaign_store import _SCHEMA
from coastal_fusion.compact_source import CompactSource, compact_paths, validate_retention, write_compact
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import Snapshot, MetricPoint, TrackSnapshot, TruthPoint, snapshot_to_dict
from coastal_fusion.posthoc import attribute, cohorts, parameter_grid, sensitivity, ObjectSelection
from coastal_fusion.posthoc_aoi import aoi_at
from coastal_fusion.recording import RecordingStore
from evaluation.batch_checkpoint import BatchCheckpoint
from evaluation.evaluate import parse_arguments, parse_seeds
from evaluation.parallel import run_jobs


def _fixture(path, n=3, *, gaps=False, seed=7):
    cfg = ScenarioConfig(seed=seed).to_dict()
    store = RecordingStore(path, cfg, "test")
    capture = dict(state="completed", effective_stop=n-1, scenario=cfg["name"], seed=seed, version="test",
                   reference_samples=n, frame_digest="a"*64, clock_digest="b"*64, reference_digest="c"*64)
    store.set_metadata("campaign_capture", capture)
    store.set_metadata("campaign_configuration", cfg)
    store.close("completed")
    run = dict(seed=seed, condition="base", scenario=cfg["name"], capture=capture, status="completed", variants=[],
               recording=str(path))
    continuity = {}
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.executescript(_SCHEMA)
        db.execute("CREATE TABLE campaign_reference (time REAL PRIMARY KEY, truth TEXT NOT NULL)")
        for variant, policy in (("fast", "immediate"), ("slow", "available")):
            record = dict(id=variant, status="completed", configuration=cfg, metrics=n, policy=policy,
                          cycle_period=None, group_wait=.52 if policy=="available" else None,
                          gospa=dict(c=100.,p=2.,alpha=2))
            run["variants"].append(record)
            db.execute("INSERT INTO campaign_variants VALUES (?,?)",(variant,json.dumps(record)))
            continuity[variant] = {}
            total = 0
            for index in range(n):
                stamp = float(index)
                missing = gaps and index==1
                position = (index/3 + 0.00000000001, .003, -3.1, 0.)
                truth = TruthPoint("boat", stamp, position, "Small boat", "987")
                if variant=="fast":
                    db.execute("INSERT INTO campaign_reference VALUES (?,?)",(stamp, json.dumps([asdict(truth)])))
                update = dict.fromkeys(AOI_COLUMNS.values())
                if not missing:
                    update.update(position_aoi=0., radar_position_aoi=0.)
                flags = {k: (v is not None if not missing else None) for k,v in update.items()}
                flags.update(publication=not missing,reference=True,confirmed_tracks=None if missing else 1)
                metrics = None
                if not missing:
                    total += 1
                    continuity[variant][stamp]={"boat":"TR001"}
                    track = TrackSnapshot("TR001",True,"confirmed",stamp,position,((1.,0.,0.,0.),)*4,
                                          stamp,stamp,4,("radar",),0., kinematic_source_origins=(("radar",stamp),),
                                          kinematic_supports={"radar":{"kind":"radar"}})
                    point=MetricPoint(stamp,0.,0.,0.,0.,1,1,0)
                    frame=Snapshot(stamp,(track,),(),point,stamp,"run")
                    db.execute("INSERT INTO variant_snapshots VALUES(?,?,?,?)",
                               (variant,total,stamp,json.dumps(snapshot_to_dict(frame))))
                    metrics=json.dumps(asdict(point))
                db.execute("INSERT INTO variant_evaluations VALUES(?,?,?,1,?,?,?)",
                           (variant,stamp,int(not missing),metrics,json.dumps(update),json.dumps(flags)))
    return run,continuity


def test_round_trip_grid_and_consumers(tmp_path):
    origin, path = tmp_path/"in.sqlite", tmp_path/"archive.cfc"
    run,pairs=_fixture(origin,260,gaps=True)
    before=origin.read_bytes()
    receipt=write_compact(origin,path,"base",continuity=pairs)
    assert origin.read_bytes()==before
    saved=CompactSource(path)
    assert saved.count==receipt["rows"]==520
    frames=tuple(saved.publications())
    assert saved.member_ids(WorkControl())==(
        {o for row in frames for o in row.truth_ids or ()},
        {t.number for row in frames if row.snapshot for t in row.snapshot.tracks})
    assert receipt["sha256"]==saved.info.fingerprint==sha256(path.read_bytes()).hexdigest()
    assert Capability.ASSIGNMENTS in saved.info.capabilities and Capability.CAUSAL_TAPE not in saved.info.capabilities
    a,b=saved.info.scopes
    assert saved.acquisition(a)==saved.acquisition(b)
    assert saved.capture_signature(a)!=saved.capture_signature(b)
    assert saved.gospa_parameters(a)==run["variants"][0]["gospa"]
    assert next(saved.publications()).snapshot.tracks[0].state==(1e-11,.003,-3.1,0.)
    assert not list(saved.publications(Query(frozenset())))
    assert [r.time for r in saved.publications(Query(frozenset({b}),127,128))]==[127.,128.]
    with pytest.raises(ValueError,match="Unknown"):
        list(saved.publications(Query(frozenset({replace(b,seed=8)}))))
    first,gap=cohorts(saved, Query(frozenset({a}),0,1))
    assert gap.reason=="no_publication" and gap.row.truth_ids==("boat",)
    assert gap.row.matches is None and all(v is None for k,v in gap.row.values)
    assert first.origin=="stored" and first.row.matches==(("boat","TR001"),)
    assert attribute(first).objects[0].cost==0.
    assert aoi_at(first.row,"radar_position").mean==0.
    assert aoi_at(first.row,"ais_identity",kind="object").mean is None
    assert aoi_at(first.row,kind="object").coverage==1.
    without=ObjectSelection({Entity(a,"object","boat")}, exclude=True)
    reduced,=sensitivity(first, parameter_grid(cutoffs=(35,)),selection=without)
    assert reduced.total==0. and not reduced.references and not reduced.estimates
    with pytest.raises(FileExistsError):
        write_compact(origin,path,"base",continuity=pairs)


@pytest.mark.parametrize("damage", ["change","cut","append","version"])
def test_damage(tmp_path,damage):
    origin, path = tmp_path/"in.sqlite", tmp_path/"archive.cfc"
    run,pairs=_fixture(origin)
    write_compact(origin,path,"base",continuity=pairs)
    saved=CompactSource(path)
    data=bytearray(path.read_bytes())
    if damage=="change":
        data[19]^=1
    elif damage=="cut":
        del data[-64:]
    elif damage=="append":
        data.extend(b"*")
    else:
        data[10]^=1
    path.write_bytes(data)
    with pytest.raises(ValueError):
        CompactSource(path)
    with pytest.raises(ValueError):
        list(saved.publications())


def test_no_partial_output_on_failure_or_cancel(tmp_path,monkeypatch):
    from coastal_fusion import compact_source as mod

    origin,path=tmp_path/"in.sqlite",tmp_path/"archive.cfc"
    run,pairs=_fixture(origin)
    control=WorkControl(lambda n,total,stage:control.cancel() if n and stage=="grid" else None)
    with pytest.raises(CancelledError):
        write_compact(origin,path,"base",continuity=pairs,control=control)
    with pytest.raises(ValueError):
        write_compact(origin,path,"base")
    def fail(_):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(mod.os,"fsync",fail)
        with pytest.raises(OSError,match="disk full"):
            write_compact(origin,path,"base",continuity=pairs)
    pairs["fast"][0.]={"boat":"TR007"}
    with pytest.raises(ValueError,match="assignment"):
        write_compact(origin,path,"base",continuity=pairs)
    del pairs["fast"][0.]
    with pytest.raises(ValueError,match="Missing original"):
        write_compact(origin,path,"base",continuity=pairs)
    assert list(tmp_path.iterdir())==[origin]


def test_checkpoint_publication_resume_and_integrity(tmp_path):
    batch=BatchCheckpoint(tmp_path)
    summary=dict(requested_conditions=["base"],requested_seeds=[7],retention="compact")
    keep=lambda condition,seed:False
    ids=("fast","slow")
    with batch.lock(),batch.seed_lock("base",7):
        batch.save_plan({"summary":summary})
        attempt=batch.prepare_seed("base",7)
        path=attempt/"saved.sqlite"
        run,pairs=_fixture(path)
        series=BatchSeries(attempt/"series.csv")
        run["series"]=series.append(path,run,pairs)
        run["compact"]=write_compact(path,attempt/"states.cfc","base",continuity=pairs)
        run["recording"]=None
        batch.save_run("base",7,run,attempt)
        assert not batch.completed_run("base",7,2,ids,keep)
        assert batch.completed_run("base",7,2,ids,keep,compact=True)==run
        # Interruption after committing the evidence file but before the manifest.
        batch._compact(run,attempt,publish=True)
        assert batch.published() is None
        assert batch.completed_run("base",7,2,ids,keep,compact=True)==run
        batch.publish([run],summary,keep)
        receipt=batch.published()["runs"][0]["compact"]
        assert receipt["path"]=="compact/base/seed-7.cfc"
    batch.cleanup()
    target=tmp_path/receipt["path"]
    assert compact_paths(tmp_path)==(target,)
    assert compact_paths(tmp_path/"compact")== (target,)
    summary_path=tmp_path/"campaign-summary.json"
    saved=summary_path.read_bytes()
    bad=json.loads(saved)
    bad["runs"][0]["compact"]["path"]="../outside.cfc"
    summary_path.write_text(json.dumps(bad))
    with pytest.raises(ValueError,match="path"):
        compact_paths(tmp_path)
    summary_path.write_bytes(saved)
    target.write_bytes(b"bad")
    with pytest.raises(ValueError):
        batch.published()
    with pytest.raises(ValueError):
        compact_paths(tmp_path)


def test_directory_ignores_attempts_and_supports_cancellation(tmp_path):
    private=tmp_path/".campaign-work"
    private.mkdir()
    (private/"states.cfc").write_bytes(b"partial")
    with pytest.raises(ValueError,match="No compact files"):
        compact_paths(tmp_path)
    with pytest.raises(ValueError,match="Select"):
        compact_paths(private)
    control=WorkControl()
    control.cancel()
    with pytest.raises(CancelledError):
        compact_paths(tmp_path,control=control)


def test_mixed_dispositions_are_enforced():
    full=dict(seed=1,condition="base",recording="a.sqlite")
    compact=dict(seed=2,condition="base",recording=None,compact={})
    summary=dict(requested_conditions=["base"],requested_seeds=[1,2],retention="compact",
                 keep_sqlite=[[1,"base"]],runs=[full,compact])
    validate_retention(summary)
    validate_retention({"runs": [full]})  # No declared retention plan.
    for runs in ([full,full],[full],[full,dict(compact,recording="another.sqlite")],
                 [dict(full,recording=None),compact]):
        with pytest.raises(ValueError):
            validate_retention(dict(summary,runs=runs))


@pytest.mark.parametrize("profile",["compact","series","full"])
def test_retention_profiles_and_statistics_only_option(profile):
    args=["example.json","--retention",profile]
    if profile!="full":
        args += ["--keep-sqlite","41:base"]
    read=parse_arguments(args)
    assert read.retention==profile
    assert read.keep_sqlite==([] if profile=="full" else [(41,"base")])
    assert parse_arguments(["example.json","--statistics-only"]).retention=="series"
    assert len(parse_seeds(["0:110"]))==111


def test_default_compact_is_limited_to_new_batches():
    assert parse_arguments(["example.json"]).retention == "compact"
    mixed = parse_arguments(["example.json", "--keep-sqlite-seed", "41"])
    assert mixed.retention == "compact" and mixed.keep_sqlite_seed == [41]
    for args in (["example.json", "--pilot"], ["example.json", "--capture-only"], ["--resume", "test.sqlite"]):
        assert parse_arguments(args).retention == "full"


@pytest.mark.parametrize("options",[["a","--statistics-only","--retention","compact"],
                                    ["a","--retention","full","--keep-sqlite","1:baseline"],
                                    ["--resume-batch","folder","--retention","compact"],
                                    ["a","--retention","compact","--capture-only"]])
def test_bad_options(options):
    with pytest.raises(SystemExit):
        parse_arguments(options)


def test_cooperative_pause_between_seeds():
    done=[]
    with pytest.raises(KeyboardInterrupt):
        run_jobs([1,2],lambda k:k,dict(initial_workers=1,max_workers=1,mode="manual"),
                 lambda k,result:done.append(result),stop_requested=lambda:bool(done))
    assert done==[1]


@pytest.mark.parametrize("code",["es_ES","en_GB"])
def test_dialog_preview_only(tmp_path,qtbot,code):
    from coastal_fusion.compact_dialog import CampaignDialog
    from coastal_fusion.i18n import language,set_language

    old=language()
    set_language(code,persist=False)
    dialog=CampaignDialog()
    qtbot.addWidget(dialog)
    dialog.scenario.setText(str(Path(__file__).resolve().parents[2]/"scenarios"/"Examples"/"cartagena_evaluacion_integral.json"))
    dialog.destination.setText(str(tmp_path/"preview"))
    dialog.seeds.setText("41:42")
    dialog.profile.setCurrentIndex(dialog.profile.findData("compact"))
    dialog.keep.setText("41:baseline")
    dialog._condition()
    dialog.show()
    assert "--describe-condition" in dialog.arguments(True)
    dialog.check.click()
    qtbot.waitUntil(lambda:dialog.run.isEnabled(),timeout=30000)
    assert "Plan · 4" in dialog.log.toPlainText()
    assert not (tmp_path/"preview").exists()
    assert dialog.workers.placeholderText()==("Automático" if code=="es_ES" else "Automatic")
    set_language(old,persist=False)
