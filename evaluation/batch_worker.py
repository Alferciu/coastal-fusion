"""Run one native, independently checkpointed campaign seed."""

from pathlib import Path
import sqlite3
from types import SimpleNamespace

from coastal_fusion.batch_export import BatchSeries
from coastal_fusion.config import ScenarioConfig

from .batch_checkpoint import BatchCheckpoint
from .cli_text import display_error


def check_configuration(configuration):
    """Dry worker check. Never acquire inputs, open a batch or generate publications."""
    import os
    import sys
    from coastal_fusion import __version__
    from coastal_fusion.compact_source import SCHEMA
    from .evaluate import configure_runtime

    configure_runtime()
    scenario = ScenarioConfig.from_dict(configuration)
    scenario.validate(require_sources=True)
    return dict(pid=os.getpid(), executable=sys.executable, version=__version__, compact=SCHEMA,
                seed=scenario.seed, frozen=bool(getattr(sys, "frozen", False)))


def execute_seed(job):
    from .evaluate import configure_runtime, run_campaign

    configure_runtime()
    batch = BatchCheckpoint(Path(job["folder"]))
    seed = job["seed"]
    condition = job["condition"]
    language = job.get("language", "en")

    def keep_task(identifier, number):
        return identifier == condition and number == seed and job["retain"]

    try:
        with batch.seed_lock(condition, seed):
            existing = batch.completed_run(condition, seed, job["stop"], job["variants"], keep_task,
                                           compact=job["options"].get("compact", False))
            if existing is not None:
                return existing
            attempt = batch.prepare_seed(condition, seed)
            series = BatchSeries(attempt / "series.csv")
            args = SimpleNamespace(
                **job["options"], seeds=[seed], pilot=False, baseline=None, capture_only=False,
                retry_variant=None, keep_sqlite={(seed, condition)} if job["retain"] else set(), language=language,
            )

            def checkpoint(progress):
                run = progress[0]
                run["condition_parameters"] = job["condition_parameters"]
                batch.save_run(condition, seed, run, attempt)

            run, = run_campaign(
                args, ScenarioConfig.from_dict(job["configuration"]),
                attempt, condition, export=series, checkpoint=checkpoint,
            )
            if run["status"] == "interrupted":
                raise KeyboardInterrupt
            if run["status"] == "completed":
                series.verify()
            return run
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        return {"seed": seed, "condition": condition, "status": "failed", "error": str(error),
                "display_error": display_error(language, error)}
