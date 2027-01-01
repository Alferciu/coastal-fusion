"""Retention controls with synthetic SQLite rows and read-only previews."""
from contextlib import closing
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.batch_export import BatchSeries
from coastal_fusion.campaign_dialog import _folder
from coastal_fusion.compact_source import CompactSource, compact_paths, write_compact
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.experiment_data import ExperimentSpec, compute, has_overlap
from coastal_fusion.figure_service import FigureService
from coastal_fusion.recording_source import RecordingSource
from evaluation.batch_checkpoint import BatchCheckpoint
from evaluation.evaluate import main
from tests.analysis.test_compact_source import _fixture


def _mixed(root):
    batch = BatchCheckpoint(root)
    summary = dict(requested_conditions=["base"], requested_seeds=[7, 8], retention="compact",
                   keep_sqlite=[[7, "base"]], statistics_only=False, publication_period_s=1.,
                   cycle_phase_s=0., gospa=dict(p=2, c_m=100, alpha=2), coastal_fusion="test")

    def keep(condition, seed):
        return seed == 7

    runs = []
    with batch.lock():
        batch.save_plan(dict(summary=summary))
        for seed in summary["requested_seeds"]:
            with batch.seed_lock("base", seed):
                attempt = batch.prepare_seed("base", seed)
                path = attempt/f"saved-{seed}.sqlite"
                run, pairs = _fixture(path, seed=seed)
                run["configuration"] = ScenarioConfig(seed=seed).to_dict()
                run["series"] = BatchSeries(attempt/"series.csv").append(path, run, pairs)
                if seed == 8:
                    run["compact"] = write_compact(path, attempt/"states.cfc", "base", continuity=pairs)
                    run["recording"] = None
                batch.save_run("base", seed, run, attempt)
                verified = batch.completed_run("base", seed, 2, ("fast", "slow"), keep, compact=True)
                assert verified == run
                runs.append(verified)
        batch.publish(runs, summary, keep)
    batch.cleanup()


def test_mixed_folder_move_aggregation_and_missing_file(tmp_path):
    original = tmp_path/"original"
    original.mkdir()
    _mixed(original)
    root = original.rename(tmp_path/"Copia con ñ")
    assert len(compact_paths(root, include_recordings=True)) == 2
    with closing(FigureService(SimpleNamespace(sources=()))) as service:
        info = _folder(WorkControl(), service, root)
        assert not info.overlap and len(info.scopes) == 4
        assert {k.seed for k in info.scopes} == {7, 8}
        readers = [s._recording for s in service.sources if hasattr(s, "_recording")]
        assert _folder(WorkControl(), service, root) == info
        assert [s._recording for s in service.sources if hasattr(s, "_recording")] == readers
        for spec in (ExperimentSpec(), ExperimentSpec(mode="sensitivity", cutoffs=(20.,)),
                     ExperimentSpec(baseline="fast")):
            result = compute(service.sources, spec)
            assert len(result.rows) == (1 if spec.baseline else 2)
            assert all((r["n"], r["samples"], r["mean"]) == (2, 6, 0.) for r in result.rows)
    (root/"saved-7.sqlite").unlink()
    with pytest.raises(ValueError, match="Missing"):
        compact_paths(root, include_recordings=True)


@pytest.mark.parametrize("weighting", ["seed", "execution", "publication"])
def test_unbound_sqlite_and_its_compact_are_not_independent_seeds(tmp_path, weighting):
    db, package = tmp_path/"saved.sqlite", tmp_path/"states.cfc"
    _, pairs = _fixture(db)
    write_compact(db, package, "base", continuity=pairs)
    with RecordingSource(db, variant="fast") as original, CompactSource(package) as saved:
        both = (original, saved)
        scopes = tuple(s for src in both for s in src.info.scopes)
        assert has_overlap(both, scopes)
        assert not has_overlap(both, tuple(s for s in scopes if s == scopes[0] or s.variant == "slow"))
        with pytest.raises(ValueError, match="Repeated acquisition"):
            compute(both, ExperimentSpec(weighting=weighting))
        assert len(compute(both, ExperimentSpec(weighting=weighting, group_by=("source", "variant"))).rows) == 3


def test_change_to_retention_plan_does_not_survive_resume(tmp_path):
    batch = BatchCheckpoint(tmp_path)
    summary = dict(requested_conditions=["base"], requested_seeds=[7], retention="compact", keep_sqlite=[])
    plan = dict(format=2, summary=summary, retained=[], options=dict(compact=True), seeds=[7],
                configurations={"base": {}})
    with batch.lock():
        batch.save_plan(plan)
        assert batch.load_plan() == plan
        receipt = batch.work/"plan.json"
        saved = json.loads(receipt.read_text(encoding="utf-8"))
        saved["retained"] = saved["summary"]["keep_sqlite"] = [[7, "base"]]
        receipt.write_text(json.dumps(saved), encoding="utf-8")
        with pytest.raises(ValueError, match="changed"):
            batch.load_plan()


def test_preview_full_seed_all_conditions_exclusive_output(tmp_path):
    scenario = Path(__file__).resolve().parents[2]/"scenarios/Examples/cartagena_demonstration.json"
    output = tmp_path/"capturas"
    preview = tmp_path/"plan.json"
    argv = [str(scenario), "--seeds", "41:42", "--condition", "baseline", "--condition", "radar-noise-scale=2",
            "--output", str(output), "--retention", "compact", "--keep-sqlite-seed", "41",
            "--describe-condition", "--plan-file", str(preview)]
    assert main(argv) == 0
    data = json.loads(preview.read_text(encoding="utf-8"))
    assert len(data["requested_conditions"]) == 2
    assert data["keep_sqlite"] == [[41, c] for c in data["requested_conditions"]]
    assert not output.exists()
    before = preview.read_bytes()
    assert main(argv) == 1
    assert not output.exists() and preview.read_bytes() == before


def test_resume_preview_read_only_and_incompatible_environment(tmp_path, monkeypatch):
    from evaluation import launcher
    from evaluation.evaluate import verify_batch_environment

    provenance = dict(source_sha256="a"*64, python="test", packages={"numpy": "1"})
    monkeypatch.setattr(launcher, "provenance", lambda _: provenance)
    batch = BatchCheckpoint(tmp_path)
    summary = dict(requested_conditions=["base"], requested_seeds=[7, 8], retention="compact",
                   keep_sqlite=[[7,"base"]], source_build=provenance)
    plan = dict(format=2, summary=summary, retained=summary["keep_sqlite"], options=dict(compact=True),
                seeds=[7, 8], configurations={"base": {}}, variants=["fast"], stop=3, workers=4)
    with batch.lock():
        batch.save_plan(plan)
    before = {p.name:p.read_bytes() for p in batch.work.rglob("*") if p.is_file()}
    preview = tmp_path/"preview.json"
    assert main(["--resume-batch", str(tmp_path), "--describe-condition", "--workers", "2",
                 "--plan-file", str(preview)]) == 0
    data = json.loads(preview.read_text(encoding="utf-8"))
    assert data["workers"] == 2 and data["retention"] == "compact" and data["keep_sqlite"] == [[7, "base"]]
    assert before == {p.name:p.read_bytes() for p in batch.work.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="scientific dependencies"):
        verify_batch_environment(plan, {**provenance, "packages":{"numpy":"2"}})


def test_windowed_launcher_receipt_and_tampering(tmp_path, monkeypatch):
    from hashlib import sha256
    import sys
    from coastal_fusion import __version__
    from evaluation import launcher

    exe = tmp_path/"archivo de prueba.exe"
    exe.write_bytes(b"fixture")
    receipt = dict(format="coastal-fusion-build-v1", version=__version__, python=sys.version, git_head="test",
                   build_id="control", executable_sha256=sha256(exe.read_bytes()).hexdigest(),
                   packages={k: launcher.version(k) for k in launcher.SCIENTIFIC_PACKAGES}, source_sha256="a"*64)
    path = tmp_path/"build-info.json"
    path.write_text(json.dumps(receipt), encoding="utf-8-sig")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert launcher.provenance(None)["build_id"] == "control"
    exe.write_bytes(b"changed")
    with pytest.raises(ValueError, match="build-info"):
        launcher.provenance(None)


@pytest.mark.parametrize("language,expected", [("es_ES", "Grabaciones completas para todas las condiciones"),
                                                ("en_GB", "Full recordings for all conditions")])
def test_dialog_confirmation_cancel_before_execution(tmp_path, qtbot, monkeypatch, language, expected):
    from coastal_fusion.compact_dialog import CampaignDialog
    from coastal_fusion.i18n import language as current_language, set_language

    initial = current_language()
    try:
        set_language(language, persist=False)
        dialog = CampaignDialog()
        qtbot.addWidget(dialog)
        scenario = Path(__file__).resolve().parents[2]/"scenarios/Examples/cartagena_demonstration.json"
        dialog.scenario.setText(str(scenario))
        dialog.destination.setText(str(tmp_path/"nueva"))
        dialog.seeds.setText("41:44")
        assert dialog.profile.currentData() == "compact"
        assert dialog.keep.isEnabled() and dialog.keep_seeds.isEnabled()
        dialog.keep_seeds.setText("41:42")
        dialog._condition()
        calls, plans = [], []
        original = dialog._launch
        def guarded(preview):
            assert preview, "Never permit an actual campaign during review"
            calls.append(preview)
            original(preview)
        monkeypatch.setattr(dialog, "_launch", guarded)
        monkeypatch.setattr(dialog, "_review", lambda text: plans.append(text) or False)
        dialog.show()
        dialog.run.click()
        qtbot.waitUntil(lambda: dialog.run.isEnabled(), timeout=30000)
        assert calls == [True] and len(plans) == 1 and not (tmp_path/"nueva").exists()
        assert expected+" · 41–42" in plans[0] and "Plan · 8" in plans[0]
        assert dialog.can_close() and not dialog.running
    finally:
        set_language(initial, persist=False)
