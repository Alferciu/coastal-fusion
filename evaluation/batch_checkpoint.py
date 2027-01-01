"""Durable checkpoints and a single publisher for the campaign batch CLI."""

from contextlib import closing, contextmanager
import csv
from hashlib import file_digest, sha256
import json
import math
import ntpath
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import NamedTemporaryFile
from time import sleep
from uuid import uuid4

from coastal_fusion.batch_export import SERIES_FIELDS, _encoded_csv
from .cli_text import CampaignError, CampaignRuntimeError


_HEADER = _encoded_csv((SERIES_FIELDS,))
_CONDITION_NAME = re.compile(r"[a-z][a-z0-9.+-]{0,254}")
_ATTEMPT_NAME = re.compile(r"attempt-[0-9a-f]{32}")
_RUN_TEMP_NAME = re.compile(r"\.run\.json-[0-9a-f]{32}\.tmp")
_SERIES_TEMP_NAME = re.compile(r"series-[a-z0-9_]{8}\.tmp")
_COMPACT_TEMP_NAME = re.compile(r"\.compact-[a-z0-9_]{8}\.tmp")
_SIDECARS = ("-wal", "-shm", "-journal")
_SQLITE_FILES = (".sqlite", *(".sqlite" + suffix for suffix in _SIDECARS))


class BatchBusy(CampaignRuntimeError):
    """A coordinator or worker is still writing its owned batch files."""


class CleanupPending(CampaignRuntimeError):
    """Windows prevented removal of a verified, private temporary path."""


def _owned(path):
    if path.resolve() != path:
        raise CampaignError("Unexpected linked batch path: {path}", path=path)
    return path


def _remove_temporary(path, *, directory=False):
    """Delete one checked leaf only, after validating the published batch."""
    for delay in (0, .05, .1, .2, .4):
        if delay:
            sleep(delay)
        try:
            _owned(path)
            if directory:
                # Windows can mark synced directories read-only. Repeated
                # RemoveDirectory calls alone cannot clear that attribute.
                attrs = getattr(path.lstat(), "st_file_attributes", 0)
                if (attrs & stat.FILE_ATTRIBUTE_DIRECTORY and attrs & stat.FILE_ATTRIBUTE_READONLY
                        and not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    path.chmod(stat.S_IWRITE)
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
            return
        except OSError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33, 145):
                raise
            last_error = error
    raise CleanupPending(
        "Warning · Results and exports saved. Temporary cleanup pending at {path}. "
        "Use --resume-batch to retry. {error}", path=path, error=str(last_error),
    ) from last_error


def _read_json(path):
    with _owned(path).open("r", encoding="utf-8") as file:
        return json.load(file)


def _condition_name(condition):
    if (not isinstance(condition, str) or not _CONDITION_NAME.fullmatch(condition)
            or ntpath.isreserved(condition)):
        raise CampaignError("Invalid campaign condition: {condition!r}", condition=condition)
    return condition


def _task_keys(summary):
    conditions = sorted(_condition_name(condition) for condition in summary["requested_conditions"])
    seeds = sorted(summary["requested_seeds"])
    if len(set(conditions)) != len(conditions) or len(set(seeds)) != len(seeds):
        raise ValueError("A batch plan must have unique conditions and seeds.")
    return [(condition, seed) for condition in conditions for seed in seeds]


def _ordered_variants(variants):
    from coastal_fusion.batch_export import variant_sort_key

    return sorted(variants, key=lambda variant: variant_sort_key(
        variant["policy"], variant["cycle_period"], variant["id"]))


def _write_json(path, value):
    temporary = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(_owned(path))
    finally:
        temporary.unlink(missing_ok=True)


def _plan_digest(plan):
    content = json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(content.encode("utf-8")).hexdigest()


@contextmanager
def _lock(path):
    # Keep the lock file at a stable path. Closing the handle releases it even
    # if the coordinator or worker was terminated without cleaning up.
    with _owned(path).open("a+b") as file:
        if os.name == "nt":
            import msvcrt

            try:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise BatchBusy("Another process is using {path}.", path=path) from error
        else:
            import fcntl

            try:
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise BatchBusy("Another process is using {path}.", path=path) from error
        yield


def _capture_is_sealed(path, run, variant_ids, count):
    if not path.is_file() or any(path.with_name(path.name + suffix).exists() for suffix in _SIDECARS):
        return False
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        metadata = {key: json.loads(data) for key, data in db.execute(
            "SELECT key,data FROM metadata WHERE key IN ('state','campaign_capture','causal_incomplete_reason')")}
        capture = metadata.get("campaign_capture", {})
        if (metadata.get("state") != "completed" or metadata.get("causal_incomplete_reason")
                or capture.get("seed") != run["seed"] or capture.get("effective_stop") != run["capture"]["effective_stop"]
                or any(capture.get(key) != run["capture"][key]
                       for key in ("frame_digest", "clock_digest", "reference_digest", "reference_samples"))):
            return False
        references = db.execute("SELECT COUNT(*) FROM campaign_reference").fetchone()[0]
        variants = dict(db.execute(
            "SELECT id,json_extract(data,'$.status') FROM campaign_variants"))
        evaluations = dict(db.execute(
            "SELECT variant_id, COUNT(*) FROM variant_evaluations "
            "WHERE publication=1 AND reference_present=1 AND metrics IS NOT NULL GROUP BY variant_id"))
        return (references == count and variants == dict.fromkeys(variant_ids, "completed")
                and evaluations == dict.fromkeys(variant_ids, count)
                and db.execute("PRAGMA quick_check(1)").fetchone() == ("ok",))


def _validate_series(path, run, ids, count):
    expected_rows = len(ids) * count
    series = run["series"]
    if series["verified"] is not True or series["rows"] != expected_rows:
        return False
    with _owned(path).open("rb") as file:
        if file.readline() != _HEADER:
            return False
        digest = sha256()
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
        if digest.hexdigest() != series["sha256"]:
            return False
    with path.open("r", encoding="utf-8", newline="") as file:
        rows = csv.reader(file, strict=True)
        if next(rows, []) != list(SERIES_FIELDS):
            return False
        prefix = [run["scenario"], run["condition"], str(run["seed"])]
        for variant in ids:
            for stamp in range(count):
                row = next(rows, [])
                if (len(row) != len(SERIES_FIELDS) or row[:3] != prefix or row[3] != variant
                        or float(row[8]) != stamp or row[9:11] != ["1", "1"]):
                    return False
        return next(rows, None) is None


class BatchCheckpoint:
    """Manage private worker files under one user-visible batch directory."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.work = self.folder / ".campaign-work"
        self._group_recordings = None

    @contextmanager
    def lock(self):
        _owned(self.work).mkdir(exist_ok=True)
        with _lock(self.work / "batch.lock"):
            yield

    def save_plan(self, plan):
        path = _owned(self.work / "plan.json")
        if path.exists():
            raise ValueError("This batch already has a saved execution plan.")
        _write_json(path, {**plan, "plan_sha256": _plan_digest(plan)})
        self._group_recordings = len(plan["summary"]["requested_conditions"]) > 1

    def load_plan(self):
        try:
            plan = _read_json(_owned(self.work) / "plan.json")
            # Verify the optional plan digest in addition to the required source-build check.
            if "plan_sha256" in plan and plan.pop("plan_sha256") != _plan_digest(plan):
                raise ValueError("The saved campaign plan has changed or is incomplete.")
            if plan.get("format") == 2:
                summary = plan["summary"]
                profile = summary.get("retention", "series" if summary.get("statistics_only") else "full")
                retained = plan["retained"]
                if (profile not in ("series","compact","full")
                        or (profile == "full") != (retained is None)
                        or (profile == "compact") != plan["options"].get("compact", False)
                        or sorted(retained or []) != sorted(summary.get("keep_sqlite", []))
                        or sorted(plan["seeds"]) != sorted(summary["requested_seeds"])
                        or sorted(plan["configurations"]) != sorted(summary["requested_conditions"])
                        or not _task_keys(summary)):
                    raise ValueError("Inconsistent batch retention plan.")
            return plan
        except FileNotFoundError as error:
            raise CampaignError("No resumable campaign plan was found in {folder}.", folder=self.folder) from error
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as error:
            raise ValueError("The saved campaign plan has changed or is incomplete.") from error

    def prepare_conditions(self, conditions):
        # Create shared parents under the batch lock. On Windows, concurrent
        # mkdir can change PATH_NOT_FOUND to FILE_NOT_FOUND during resolve()
        # and leave a spurious extended-path prefix on an absent seed.
        for condition in conditions:
            _owned(self.work / "conditions" / _condition_name(condition)).mkdir(parents=True, exist_ok=True)

    def seed_directory(self, condition, seed):
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise CampaignError("Invalid campaign seed: {seed!r}", seed=seed)
        return _owned(self.work / "conditions" / _condition_name(condition) / f"seed-{seed}")

    @contextmanager
    def seed_lock(self, condition, seed):
        folder = self.seed_directory(condition, seed)
        folder.parent.mkdir(parents=True, exist_ok=True)
        with _lock(folder.with_suffix(".lock")):
            yield

    def prepare_seed(self, condition, seed):
        """Create a fresh attempt while holding the seed lock."""
        folder = self.seed_directory(condition, seed)
        folder.mkdir(exist_ok=True)
        attempt = folder / f"attempt-{uuid4().hex}"
        attempt.mkdir()
        return attempt

    def _attempt(self, condition, seed, name):
        if not isinstance(name, str) or not _ATTEMPT_NAME.fullmatch(name):
            raise CampaignError("Invalid checkpoint attempt for seed {seed}.", seed=seed)
        return _owned(self.seed_directory(condition, seed) / name)

    def save_run(self, condition, seed, run, attempt):
        if (self._attempt(condition, seed, attempt.name) != attempt
                or (run["condition"], run["seed"]) != (condition, seed)):
            raise CampaignError("Invalid checkpoint for seed {seed}.", seed=seed)
        _write_json(self.seed_directory(condition, seed) / "run.json", {"attempt": attempt.name, "run": run})

    def _saved_run(self, condition, seed):
        data = _read_json(self.seed_directory(condition, seed) / "run.json")
        return data["run"], self._attempt(condition, seed, data["attempt"])

    def _final_recording(self, condition, name):
        if self._group_recordings is None:
            self._group_recordings = len(self.load_plan()["summary"]["requested_conditions"]) > 1
        folder = (self.folder / "recordings" / _condition_name(condition)
                  if self._group_recordings else self.folder)
        return _owned(folder / name)

    def _recordings(self, run, attempt):
        raw = Path(run["recording"])
        if raw.parent != attempt or raw.suffix.lower() != ".sqlite":
            raise CampaignError("Unexpected seed recording path: {path}", path=raw)
        return _owned(raw), self._final_recording(run["condition"], raw.name)

    def _compact(self, run, attempt=None, *, publish=False):
        """Check the selected attempt, including a move interrupted before the summary commit."""
        from coastal_fusion.compact_source import verify_compact_run

        condition = _condition_name(run["condition"])
        seed = run["seed"]
        self.seed_directory(condition, seed)  # validate both components before resolving paths
        final = _owned(self.folder / "compact" / condition / f"seed-{seed}.cfc")
        name = final.relative_to(self.folder).as_posix()
        item = run["compact"]
        path = final
        if attempt is not None:
            original = _owned(attempt / "states.cfc")
            if original.exists():
                if final.exists():
                    raise CampaignError("The recording destination already exists: {path}", path=final)
                path = original
        elif item.get("path") != name:
            raise ValueError("Invalid compact path in batch manifest.")
        verify_compact_run(path, run)
        if publish and path != final:
            final.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                path.rename(final)
            else:
                # Do not replace an unrelated file created concurrently.
                os.link(path, final)
                path.unlink()
        return {**item, "path": name}

    def completed_run(self, condition, seed, stop, expected_variants, keep_task, *, compact=False):
        """Return a verified checkpoint, or leave the condition and seed pending."""
        count = math.floor(stop) + 1
        expected = tuple(getattr(item, "id", item) for item in expected_variants)
        try:
            run, attempt = self._saved_run(condition, seed)
            capture = run["capture"]
            ids = tuple(variant["id"] for variant in run["variants"])
            if (run["seed"] != seed or run["condition"] != condition or run["status"] != "completed"
                    or run.get("cleanup_error") or capture["seed"] != seed or capture["state"] != "completed"
                    or capture["reference_samples"] != count or capture["effective_stop"] != stop
                    or ids != expected or any(variant["status"] != "completed" or variant["metrics"] != count
                                              for variant in run["variants"])
                    or not _validate_series(attempt / "series.csv", run,
                                            [variant["id"] for variant in _ordered_variants(run["variants"])], count)):
                return None
            retain = keep_task(condition, seed)
            if ("compact" in run) != (compact and not retain):
                return None
            if "compact" in run:
                self._compact(run, attempt)
            if retain:
                if not run["recording"]:
                    return None
                original, final = self._recordings(run, attempt)
                if not _capture_is_sealed(final if final.exists() else original, run, ids, count):
                    return None
            return run
        except (OSError, sqlite3.Error, csv.Error, KeyError, TypeError, ValueError):
            return None

    def completed(self, tasks, stop, expected_variants, keep_task, *, compact=False):
        return {(condition, seed): run for condition, seed in tasks
                if (run := self.completed_run(condition, seed, stop, expected_variants, keep_task,
                                              compact=compact)) is not None}

    def published(self):
        """Return the committed result only when its files still match that commit."""
        summary_path = self.folder / "campaign-summary.json"
        if not summary_path.exists():
            return None
        summary = _read_json(summary_path)
        if not summary.get("passed") or summary.get("status") != "completed":
            return None
        with _owned(self.folder / "series.csv").open("rb") as file:
            if file_digest(file, "sha256").hexdigest() != summary["series"]["sha256"]:
                raise ValueError("The published series differs from its manifest.")
        from coastal_fusion.compact_source import validate_retention

        validate_retention(summary)
        for run in summary["runs"]:
            if "compact" in run:
                self._compact(run)
            if run["recording"]:
                path = self._final_recording(run["condition"], Path(run["recording"]).name)
                count = run["capture"]["reference_samples"]
                ids = tuple(variant["id"] for variant in run["variants"])
                if not _capture_is_sealed(path, run, ids, count):
                    raise CampaignError("The published recording for seed {seed} is incomplete.", seed=run["seed"])
        return summary

    def publish(self, runs, summary, keep_task):
        """Stream verified series in canonical order and commit the manifest last."""
        from coastal_fusion.compact_source import validate_retention

        tasks = _task_keys(summary)
        by_task = {(run["condition"], run["seed"]): run for run in runs}
        if len(by_task) != len(runs) or set(by_task) != set(tasks):
            raise ValueError("Only one verified run per requested condition and seed can be published.")
        destination = _owned(self.folder / "series.csv")
        published_runs, row_count = [], 0
        with NamedTemporaryFile(dir=_owned(self.work), prefix="series-", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
        try:
            with temporary.open("wb") as file:
                file.write(_HEADER)
                for condition, seed in tasks:
                    run = by_task[condition, seed]
                    saved, attempt = self._saved_run(condition, seed)
                    if saved != run:
                        raise CampaignError("Seed {seed} changed after validation.", seed=seed)
                    digest = sha256()
                    with _owned(attempt / "series.csv").open("rb") as source:
                        if source.readline() != _HEADER:
                            raise CampaignError("The series header for seed {seed} changed after validation.", seed=seed)
                        while chunk := source.read(1024 * 1024):
                            digest.update(chunk)
                            file.write(chunk)
                    if digest.hexdigest() != run["series"]["sha256"]:
                        raise CampaignError("The series for seed {seed} changed after validation.", seed=seed)
                    row_count += run["series"]["rows"]
                    capture = {key: value for key, value in run["capture"].items() if key != "path"}
                    retain = keep_task(condition, seed)
                    compact = summary.get("retention") == "compact" and not retain
                    if ("compact" in run) != compact:
                        raise ValueError("Checkpoint does not meet the requested retention profile.")
                    if compact:
                        run = {**run, "compact": self._compact(run, attempt, publish=True)}
                    if retain:
                        original, final = self._recordings(run, attempt)
                        if final.exists() and original.exists():
                            raise CampaignError("The recording destination already exists: {path}", path=final)
                        if not final.exists():
                            final.parent.mkdir(parents=True, exist_ok=True)
                            original.rename(final)
                        capture["path"] = str(final)
                    published_runs.append({**run, "capture": capture, "recording": capture.get("path"),
                                           "variants": _ordered_variants(run["variants"]),
                                           **({} if retain else {"sqlite_discarded": True})})
                file.flush()
                os.fsync(file.fileno())
            with temporary.open("rb") as file:
                digest = file_digest(file, "sha256").hexdigest()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
        result = {**summary, "requested_conditions": sorted(summary["requested_conditions"]),
                  "requested_seeds": sorted(summary["requested_seeds"]), "runs": published_runs,
                  "series": {"path": destination.name, "rows": row_count, "sha256": digest, "verified": True},
                  "status": "completed", "passed": True}
        validate_retention(result)
        _write_json(self.folder / "campaign-summary.json", result)
        return result

    def cleanup(self):
        """Remove only exact, owned worker attempts after publication."""
        result = self.published()
        if result is None:
            raise ValueError("Worker checkpoints must remain until the batch has been published.")
        for condition, seed in _task_keys(result):
            with self.seed_lock(condition, seed):
                folder = self.seed_directory(condition, seed)
                if not folder.exists():
                    continue
                attempts = [self._attempt(condition, seed, path.name) for path in folder.iterdir()
                            if _ATTEMPT_NAME.fullmatch(path.name)]
                for attempt in attempts:
                    # Check each entry before removing this exact owned
                    # attempt. Leave unrelated user files untouched.
                    files = list(attempt.iterdir())
                    for path in files:
                        if (not _owned(path).is_file()
                                or not (path.name in {"series.csv", "states.cfc"}
                                        or _COMPACT_TEMP_NAME.fullmatch(path.name)
                                        or path.name.endswith(_SQLITE_FILES))):
                            raise CampaignError("Unexpected file in worker attempt: {path}", path=path)
                    for path in files:
                        _remove_temporary(path)
                    _remove_temporary(attempt, directory=True)
                _remove_temporary(folder / "run.json")
                for path in folder.iterdir():
                    if _RUN_TEMP_NAME.fullmatch(path.name):
                        _remove_temporary(path)
                if not any(folder.iterdir()):
                    _remove_temporary(folder, directory=True)
        for path in self.work.iterdir():
            if _SERIES_TEMP_NAME.fullmatch(path.name):
                _remove_temporary(path)
