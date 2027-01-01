"""Ordinary parallel campaigns preserve simulation and Analysis results."""

from contextlib import closing
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig


ROOT = Path(__file__).resolve().parents[2]
EVALUATOR = ROOT / "evaluation" / "evaluate.py"
SEEDS = (41, 42, 43)
COMBINED_SEEDS = (2, 10)
BASELINE = "baseline"
DELAY = "delivery-delay-plus-0.25s"
CONDITIONS = (BASELINE, DELAY)
CONDITION_ARGUMENTS = (BASELINE, "delivery-delay-offset=0.25")
STOP = 9
VARIANTS = ("immediate", "available-0.52", "cycles-1", "cycles-2", "cycles-5", "cycles-10")
TABLES = {"by-seed.csv", "by-variant.csv", "paired-by-seed.csv", "paired-summary.csv"}
EXECUTION_METADATA = {"execution_id", "wall_time", "received_wall_at"}


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _summary(folder):
    return _read_json(folder / "campaign-summary.json")


def _command(folder, *arguments):
    environment = {
        **os.environ,
        "COASTAL_FUSION_DATA_DIR": str(folder / "runtime"),
        "PYTHONIOENCODING": "utf-8",
    }
    return subprocess.run(
        [sys.executable, "-B", str(EVALUATOR), *map(str, arguments)],
        cwd=ROOT, env=environment, capture_output=True, encoding="utf-8", timeout=150,
    )


def _new_arguments(scenario, destination, *, seeds=("41:43",), conditions=(), cycles=()):
    arguments = [str(scenario), "--seeds", *map(str, seeds), "--capture-rate", "100", "--output", str(destination)]
    for condition in conditions:
        arguments.extend(("--condition", condition))
    if cycles:
        arguments.extend(("--cycles", *map(str, cycles)))
    return arguments


def _check_success(result):
    assert result.returncode == 0, f"{result.stderr}\n{result.stdout[-3000:]}"


@pytest.fixture(scope="module")
def scenario_path(tmp_path_factory):
    folder = tmp_path_factory.mktemp("parallel-campaign")
    blackout = [[3, 7]]
    config = ScenarioConfig(
        name="Parallel test, two vessels",
        duration=STOP,
        vessels=[
            VesselConfig(ais_enabled=False),
            VesselConfig(truth_id="vessel-2", identity="224000002", initial_state=[900, -2, 850, 0],
                         birth_time=1),
        ],
        sensors=[
            SensorConfig(name="East radar", period=.6, delay=.15, delay_jitter=.07,
                         channel_loss_probability=.08, blackout_windows=blackout),
            SensorConfig(name="West radar", east=-250, north=120, period=.8, offset=.21, delay=.31,
                         delay_jitter=.08, blackout_windows=blackout),
            SensorConfig(kind="ais", name="AIS", period=1.0, offset=.14, delay=.18,
                         blackout_windows=blackout),
            SensorConfig(kind="eoir", name="EO/IR", east=-300, north=100, period=.9, delay=.23,
                         blackout_windows=blackout),
        ],
    )
    config.tracking.confirmation_hits = 2
    scenario = folder / "scenario.json"
    config.save_scenario(scenario)
    original = scenario.read_bytes()
    yield scenario
    assert scenario.read_bytes() == original


@pytest.fixture(scope="module")
def campaign_case(scenario_path):
    serial = scenario_path.parent / "serial"
    _check_success(_command(scenario_path.parent, *_new_arguments(scenario_path, serial),
                            "--retention", "full", "--workers", "1"))
    return scenario_path, serial


@pytest.fixture(scope="module")
def combined_case(scenario_path):
    serial = scenario_path.parent / "combined-serial"
    arguments = _new_arguments(scenario_path, serial, seeds=COMBINED_SEEDS, conditions=CONDITION_ARGUMENTS)
    _check_success(_command(scenario_path.parent, *arguments, "--retention", "full", "--workers", "1"))
    return scenario_path, serial


def _without_execution_metadata(value):
    if isinstance(value, dict):
        return {key: _without_execution_metadata(item) for key, item in value.items()
                if key not in EXECUTION_METADATA}
    if isinstance(value, list):
        return [_without_execution_metadata(item) for item in value]
    return value


def _scientific_recording(path):
    """Keep simulated instants and scientific event order in a closed database."""
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        frames = db.execute(
            """SELECT t.time,t.connection_id,f.source_id,f.content,f.received_at,f.direction,f.payload
               FROM causal_tape t JOIN frames f ON t.frame_id = f.id
               WHERE t.kind = 'frame' ORDER BY t.id"""
        ).fetchall()
        assert frames
        tape = db.execute("SELECT time,kind,connection_id,frame_id,payload FROM causal_tape ORDER BY id").fetchall()
        assert tape[-1][:2] == (STOP, "end")
        # Post-capture notifications may arrive in another TCP close order.
        close_start = len(tape) - 1
        while close_start and tape[close_start - 1][:2] == (STOP, "disconnect_after_boundary"):
            close_start -= 1
        tape[close_start:-1] = sorted(tape[close_start:-1], key=lambda row: str(row[2]))

        def json_rows(query):
            return [(*row[:-1], _without_execution_metadata(json.loads(row[-1]))) for row in db.execute(query)]

        events = {}
        for variant in VARIANTS:
            rows = [
                (time, _without_execution_metadata(json.loads(data)))
                for time, data in db.execute(
                    "SELECT time,data FROM variant_events WHERE variant_id=? ORDER BY id", (variant,))
            ]
            close_start = len(rows)
            while close_start and rows[close_start - 1][0] == STOP:
                if rows[close_start - 1][1]["kind"] != "source_disconnected":
                    break
                close_start -= 1
            rows[close_start:] = sorted(rows[close_start:], key=lambda row: str(row[1]["connection_id"]))
            events[variant] = rows
        reports = json_rows(
            "SELECT variant_id,id,source_id,report_id,received_at,track_number,status,data "
            "FROM variant_reports ORDER BY variant_id,id"
        )
        assert any(report[-2] == "incorporated" for report in reports)
        return {
            "frames": frames,
            "tape": tape,
            "reference": json_rows("SELECT time,truth FROM campaign_reference ORDER BY time"),
            "reports": reports,
            "snapshots": json_rows("SELECT variant_id,id,time,data FROM variant_snapshots ORDER BY variant_id,id"),
            "events": events,
            "metrics": db.execute(
                "SELECT variant_id,time,publication,reference_present,metrics,aoi,availability "
                "FROM variant_evaluations ORDER BY variant_id,time"
            ).fetchall(),
        }


def _batch_rows(folder, *, conditions=(BASELINE,), seeds=SEEDS):
    summary = _summary(folder)
    assert summary["passed"] and summary["status"] == "completed"
    assert summary["series"]["rows"] == len(conditions) * len(seeds) * len(VARIANTS) * (STOP + 1)
    series = folder / "series.csv"
    assert sha256(series.read_bytes()).hexdigest() == summary["series"]["sha256"]
    keys = [(condition, seed) for condition in conditions for seed in seeds]
    with series.open("r", encoding="utf-8", newline="") as stream:
        actual_order = [
            (row["scenario"], row["condition"], int(row["seed"]), row["variant"], float(row["time_s"]))
            for row in csv.DictReader(stream)
        ]
    assert actual_order == [
        (summary["scenario_name"], condition, seed, variant, time)
        for condition, seed in keys for variant in VARIANTS for time in range(STOP + 1)
    ]
    assert [(run["condition"], run["seed"]) for run in summary["runs"]] == keys
    result = {}
    for run in summary["runs"]:
        assert run["capture"]["reference_samples"] == STOP + 1
        assert tuple(variant["id"] for variant in run["variants"]) == VARIANTS
        assert all(variant["publications"] == STOP + 1 for variant in run["variants"])
        result[run["condition"], run["seed"]] = run
    return result


def _check_exports(path):
    assert {file.name for file in path.glob("*.csv")} == TABLES
    assert {file.stem for file in path.glob("*.png")} == {file.stem for file in path.glob("*.pdf")}
    assert len(list(path.glob("*.pdf"))) == 6
    assert all(file.stat().st_size for file in path.iterdir() if file.is_file())


def _check_science(expected, actual):
    for key, run in actual.items():
        for field in ("frame_digest", "clock_digest", "reference_digest"):
            assert expected[key]["capture"][field] == run["capture"][field], (key, field)
        if run["recording"]:
            assert _scientific_recording(Path(run["recording"])) == _scientific_recording(
                Path(expected[key]["recording"]))


def _immediate_attempt(run):
    return next(variant["attempt"] for variant in run["variants"] if variant["id"] == "immediate")


def _check_analysis_export(destination, output, qtbot, conditions):
    from coastal_fusion.analysis_panel import AnalysisPane

    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    try:
        dialog = pane.open_batch_results(destination)
        qtbot.waitUntil(lambda: dialog.export_button.isEnabled() and dialog.means.model().rowCount() > 0,
                        timeout=15000)
        assert tuple(dialog.condition.itemData(index)[1] for index in range(dialog.condition.count())) == conditions
        dialog.export(output)
        qtbot.waitUntil(lambda: not dialog.busy, timeout=30000)
        _check_exports(output)
        for name in TABLES:
            assert (destination / "tablas-y-figuras" / name).read_bytes() == (output / name).read_bytes()
        with (output / "by-seed.csv").open("r", encoding="utf-8-sig", newline="") as stream:
            assert {row["condition"] for row in csv.DictReader(stream)} == set(conditions)
    finally:
        pane.close_batch_results()
        pane.dock_workspace.shutdown()


@pytest.mark.parametrize("workers", (None, 2), ids=("automatic", "two-workers"))
def test_parallel_cli_has_same_science_and_analysis_export(campaign_case, tmp_path, qtbot, workers):
    scenario, serial = campaign_case
    destination = tmp_path / "parallel"
    arguments = _new_arguments(scenario, destination)
    if workers is not None:
        arguments.extend(("--workers", str(workers)))
    arguments.extend(("--statistics-only", "--keep-sqlite", "41:baseline", "--keep-sqlite", "42:baseline"))
    _check_success(_command(tmp_path, *arguments))
    expected, actual = _batch_rows(serial), _batch_rows(destination)
    settings = _summary(destination)["parallel"]
    assert settings["mode"] == ("automatic" if workers is None else "manual")
    assert settings["requested_workers"] == workers
    assert 1 <= settings["peak_workers"] <= settings["max_workers"] <= len(SEEDS)
    if workers is not None:
        assert settings["peak_workers"] == workers
    assert (destination / "series.csv").read_bytes() == (serial / "series.csv").read_bytes()
    assert actual[BASELINE, 43]["recording"] is None
    assert {Path(run["recording"]).resolve() for run in actual.values() if run["recording"]} == {
        path.resolve() for path in destination.rglob("*.sqlite")
    }
    _check_science(expected, actual)
    _check_exports(destination / "tablas-y-figuras")
    if workers is None:
        _check_analysis_export(destination, tmp_path / "analysis-export", qtbot, (BASELINE,))


def test_combined_cli_uses_one_pool_and_publishes_canonical_series(combined_case, tmp_path, qtbot):
    scenario, serial = combined_case
    destination = tmp_path / "parallel-conditions"
    arguments = _new_arguments(scenario, destination, seeds=reversed(COMBINED_SEEDS),
                               conditions=reversed(CONDITION_ARGUMENTS), cycles=(10, 5, 2, 1))
    arguments.extend(("--workers", "2", "--statistics-only",
                      "--keep-sqlite", f"2:{BASELINE}", "--keep-sqlite", f"2:{DELAY}"))
    _check_success(_command(tmp_path, *arguments))
    expected = _batch_rows(serial, conditions=CONDITIONS, seeds=COMBINED_SEEDS)
    actual = _batch_rows(destination, conditions=CONDITIONS, seeds=COMBINED_SEEDS)
    settings = _summary(destination)["parallel"]
    assert settings["completed_jobs"] == 2 * len(COMBINED_SEEDS)
    assert settings["peak_workers"] == settings["requested_workers"] == 2
    assert (destination / "series.csv").read_bytes() == (serial / "series.csv").read_bytes()
    assert actual[BASELINE, 2]["capture"]["frame_digest"] != actual[DELAY, 2]["capture"]["frame_digest"]
    assert {key for key, run in actual.items() if run["recording"]} == {(BASELINE, 2), (DELAY, 2)}
    assert {Path(run["recording"]).resolve() for run in actual.values() if run["recording"]} == {
        path.resolve() for path in destination.rglob("*.sqlite")
    }
    _check_science(expected, actual)
    _check_analysis_export(destination, tmp_path / "analysis-export", qtbot, CONDITIONS)


@pytest.mark.parametrize("combined", (False, True), ids=("one-condition", "two-conditions"))
def test_interrupted_campaign_reuses_only_verified_seed(request, tmp_path, monkeypatch, combined):
    from evaluation import evaluate, parallel

    scenario, serial = request.getfixturevalue("combined_case" if combined else "campaign_case")
    destination = tmp_path / "interrupted"
    monkeypatch.setenv("COASTAL_FUSION_DATA_DIR", str(tmp_path / "runtime"))
    conditions, seeds = (CONDITIONS, COMBINED_SEEDS) if combined else ((BASELINE,), SEEDS)
    valid_key = BASELINE, seeds[0]
    corrupt_key = (DELAY, seeds[0]) if combined else (BASELINE, seeds[1])

    def interrupt_after_two(jobs, execute, plan, on_result):
        parents = destination / ".campaign-work" / "conditions"
        assert all((parents / condition).is_dir() for condition in conditions)
        assert not list(parents.glob("*/seed-*"))
        for job in list(jobs)[:2]:
            on_result(job, execute(job))
        raise KeyboardInterrupt

    with monkeypatch.context() as patched:
        patched.setattr(parallel, "run_jobs", interrupt_after_two)
        arguments = _new_arguments(scenario, destination, seeds=seeds,
                                   conditions=CONDITION_ARGUMENTS if combined else ())
        assert evaluate.main([*arguments, "--retention", "full", "--workers", "1"]) == 130
    published = destination / "campaign-summary.json"
    assert not published.exists() or not _read_json(published)["passed"]

    work = destination / ".campaign-work" / "conditions"
    valid = _read_json(work / valid_key[0] / f"seed-{valid_key[1]}" / "run.json")
    corrupt_folder = work / corrupt_key[0] / f"seed-{corrupt_key[1]}"
    corrupt = _read_json(corrupt_folder / "run.json")
    keep_recording = Path(valid["run"]["recording"])
    keep_digest = sha256(keep_recording.read_bytes()).hexdigest()
    with (corrupt_folder / corrupt["attempt"] / "series.csv").open("ab") as stream:
        stream.write(b"partial output")
    _check_success(_command(tmp_path, "--resume-batch", destination, "--workers", "2"))
    summary = _summary(destination)
    attempts = _read_json(destination / summary["execution_metadata"])["attempts"]
    assert attempts[0]["status"] == "interrupted"
    assert attempts[1]["completed_before"] == 1
    assert attempts[1]["completed_jobs"] == len(conditions) * len(seeds) - 1
    runs = _batch_rows(destination, conditions=conditions, seeds=seeds)
    assert sha256(Path(runs[valid_key]["recording"]).read_bytes()).hexdigest() == keep_digest
    assert _immediate_attempt(runs[valid_key]) == _immediate_attempt(valid["run"])
    assert _immediate_attempt(runs[corrupt_key]) != _immediate_attempt(corrupt["run"])
    assert (destination / "series.csv").read_bytes() == (serial / "series.csv").read_bytes()
    assert len(list(destination.rglob("*.sqlite"))) == len(seeds) * len(conditions)
    _check_success(_command(tmp_path, "--resume-batch", destination))
    assert _immediate_attempt(_batch_rows(destination, conditions=conditions, seeds=seeds)[valid_key]) == (
        _immediate_attempt(valid["run"])
    )


def test_export_failure_then_locked_cleanup_resume_without_repeating_work(
        scenario_path, tmp_path, monkeypatch, capsys):
    from coastal_fusion import batch_statistics
    from evaluation import batch_checkpoint, evaluate

    monkeypatch.setenv("COASTAL_FUSION_DATA_DIR", str(tmp_path / "runtime"))
    root = tmp_path / "campaign"
    args = _new_arguments(scenario_path, root, seeds=("41",))
    resume = ["--language", "es", "--resume-batch", str(root)]

    def deny_export(*args, **kwargs):
        raise PermissionError("locked export")

    with monkeypatch.context() as patch:
        patch.setattr(batch_statistics, "export_batch", deny_export)
        assert evaluate.main([*args, "--language", "es", "--retention", "full", "--workers", "1"]) == 1
    log = capsys.readouterr().err
    assert "Falló la exportación" in log and "locked export" in log and "Falló la evaluación" not in log
    checkpoint = batch_checkpoint.BatchCheckpoint(root)
    seed = checkpoint.seed_directory(BASELINE, 41)
    attempt, = seed.glob("attempt-*")
    summary = checkpoint.published()
    assert "exports" not in summary and (attempt / "series.csv").exists()
    evidence = (root / "series.csv", Path(summary["runs"][0]["recording"]), root / "batch-execution.json")
    digests = {path: sha256(path.read_bytes()).digest() for path in evidence}
    original = Path.rmdir
    calls = []

    def deny_attempt(path):
        if path == attempt:
            calls.append(path)
            error = PermissionError("locked attempt")
            error.winerror = 5
            raise error
        return original(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rmdir", deny_attempt)
        patch.setattr(batch_checkpoint, "sleep", lambda delay: None)
        assert evaluate.main(resume) == 0
    log = capsys.readouterr().err
    assert "limpieza de temporales" in log and "locked attempt" in log and "Lote completado" in log
    assert len(calls) > 1 and attempt.is_dir() and not any(attempt.iterdir())
    assert (root / checkpoint.published()["exports"] / "method.json").is_file()
    if os.name == "nt":
        # Reproduce the actual Windows read-only attribute on both emptying directories.
        for path in (attempt, seed):
            path.chmod(stat.S_IREAD)
            assert path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY
    assert evaluate.main(resume) == 0
    assert not seed.exists() and "limpieza de temporales" not in capsys.readouterr().err
    assert digests == {path: sha256(path.read_bytes()).digest() for path in evidence}
