"""Paired batch analysis on exported publications, without replay or tracking."""

from collections import defaultdict
from concurrent.futures import CancelledError
from contextlib import contextmanager
import csv
from dataclasses import dataclass, field
from hashlib import sha256
from functools import lru_cache
from itertools import groupby
import json
import math
from pathlib import Path
from statistics import fmean, stdev
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import sleep

from scipy.stats import t as student_t

from .analysis_contracts import Capability, Publication, Query, Scope, SourceInfo, WorkControl, file_sha256
from .analysis_alignment import capture_signature
from .batch_export import variant_sort_key
from .experiment_cache import BatchIndex


_GROUP_WAIT = .52
_CYCLES = (1., 2., 5., 10.)
_GOSPA = ("gospa", "localisation", "missed", "false")
_ATTRIBUTES = {
    "position": "Posición cinemática",
    "radar_position": "Posición radar",
    "ais_position": "Posición AIS",
    "ais_identity": "Identidad AIS",
    "eoir_classification": "Clasificación EO/IR",
}
_AOI = tuple(f"aoi_{attribute}_s" for attribute in _ATTRIBUTES)
_AVAILABILITY = tuple(f"availability_{attribute}" for attribute in _ATTRIBUTES)
_NUMERIC = (*_GOSPA, *_AOI, *_AVAILABILITY)
_CONTINUITY = (
    "matched_fraction", "matched_samples", "truth_samples", "unmatched_confirmed_samples",
    "matched_segments", "id_changes", "consecutive_id_changes", "same_id_returns_after_gap",
)
_METRICS = (*_NUMERIC, *_CONTINUITY)
_REQUIRED = {
    "scenario", "condition", "seed", "variant", "policy", "group_wait_s", "cycle_s", "phase_s",
    "time_s", "publication", "reference", "confirmed_tracks", "truth_ids", "track_matches", *_NUMERIC,
}
_CYCLES_MINUS_GROUPS = "cycles - available"
_WAIT_MINUS_IMMEDIATE = "wait - immediate"
_METHOD = {
    "unit_of_analysis": "scenario / condition / seed",
    "seed_descriptives": "Arithmetic mean of available values over recorded publication instants for each metric.",
    "paired_descriptives": "Variant minus its reference within each scenario, condition and seed. "
                           "Each metric compares only the instants with values in both variants.",
    "paired_variants": "Cycle periods 1, 2, 5 and 10 s with phase zero versus a 0.52 s group window. "
                       "When recorded, immediate processing is also the reference for each waiting variant.",
    "confidence_interval": "Two-sided 95% Student t interval for the arithmetic mean across independent seeds "
                           "(or within-seed differences). A single sample has no interval.",
    "sample_standard_deviation": "Sample standard deviation (n−1) across valid seed means or paired differences. "
                                 "It is unavailable with fewer than two observations.",
    "availability": "Fraction of published instants with each recorded AoI attribute, distinct from mean AoI.",
    "continuity": "GOSPA assignment between published confirmed tracks and the same-time reference. "
                  "An evaluable unmatched instant indicates a gap. Missing reference or publication "
                  "breaks continuity and is not interpreted as a missed target.",
    "boxplot": "One observation per seed. The box spans quartiles 1 to 3, the line is the median, "
               "whiskers extend to observations within 1.5 interquartile ranges, and points beyond are shown.",
}


@dataclass(frozen=True)
class BatchAnalysis:
    seed_rows: tuple[dict, ...]
    variant_rows: tuple[dict, ...]
    paired_seed_rows: tuple[dict, ...]
    paired_rows: tuple[dict, ...]
    conditions: tuple[dict, ...]
    gospa: dict
    version: str
    examples: tuple["_BatchExample", ...] = ()
    source: "BatchSource | None" = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class _Sample:
    values: tuple[float | None, ...]
    truth: tuple[str, ...] | None
    matches: dict[str, str] | None
    confirmed: int | None
    publication: bool


@dataclass(frozen=True)
class _BatchExample:
    scenario: str
    condition: str
    seed: int
    period: float
    variants: tuple[dict, ...]
    samples: dict[str, dict[float, _Sample]]


def _number(value, field):
    if value in ("", None):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a nonnegative finite number or blank.")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{field} must be a nonnegative finite number or blank.")
    return number


def _read_ids(reference, publication, truth_json, matches_json):
    truth = json.loads(truth_json) if truth_json else None
    if reference:
        if (not isinstance(truth, list) or any(not isinstance(identifier, str) or not identifier for identifier in truth)
                or len(set(truth)) != len(truth)):
            raise ValueError("The reference must contain distinct truth identifiers.")
    elif truth is not None:
        raise ValueError("A missing reference cannot contain truth identifiers.")
    matches = json.loads(matches_json) if matches_json else None
    if publication and reference:
        if (not isinstance(matches, dict) or set(matches) - set(truth)
                or any(not isinstance(number, str) or not number for number in matches.values())
                or len(set(matches.values())) != len(matches)):
            raise ValueError("Invalid same-time assignment of confirmed tracks to reference.")
    elif matches is not None:
        raise ValueError("Assignments require both a publication and a reference.")
    return tuple(sorted(truth)) if reference else None, matches


def _sample(row, read_ids=_read_ids):
    if row["publication"] not in ("0", "1") or row["reference"] not in ("0", "1"):
        raise ValueError("Publication and reference flags must be 0 or 1.")
    publication, reference = row["publication"] == "1", row["reference"] == "1"
    # CSV cells are strings. Parse in their frozen metric order, retaining
    # blanks and checking all finite/nonnegative constraints before reduction.
    numeric = [float(row[name]) if row[name] else None for name in _NUMERIC]
    for i, value in enumerate(numeric):
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError(f"{_NUMERIC[i]} must be a nonnegative finite number or blank.")
    values = tuple(numeric)
    confirmed = _number(row["confirmed_tracks"], "confirmed_tracks")
    if confirmed is not None and confirmed != int(confirmed):
        raise ValueError("confirmed_tracks must be an integer.")
    if not publication and (confirmed is not None or any(value is not None for value in values)):
        raise ValueError("A missing publication cannot carry metrics or tracks.")
    if not reference and any(value is not None for value in values[:len(_GOSPA)]):
        raise ValueError("GOSPA requires the same-time reference.")
    for age, available in zip(values[len(_GOSPA):len(_GOSPA) + len(_AOI)], values[-len(_AVAILABILITY):]):
        if available is not None and available != float(age is not None):
            raise ValueError("An AoI value disagrees with its availability flag.")
    truth, matches = read_ids(reference, publication, row["truth_ids"], row["track_matches"])
    if matches is not None and confirmed is not None and len(matches) > confirmed:
        raise ValueError("Invalid same-time assignment of confirmed tracks to reference.")
    return _Sample(values, truth, matches, int(confirmed) if confirmed is not None else None, publication)


def _continuity(samples, period):
    counts = dict.fromkeys(_CONTINUITY, 0)
    previous, latest = {}, {}
    last_time = None
    instants = 0
    unknown_confirmed = False
    for stamp, sample in sorted(samples.items()):
        if sample.matches is None:
            continue
        if last_time is not None and not math.isclose(stamp - last_time, period, rel_tol=0, abs_tol=1e-8):
            previous, latest = {}, {}
        instants += 1
        counts["truth_samples"] += len(sample.truth)
        counts["matched_samples"] += len(sample.matches)
        if sample.confirmed is None:
            unknown_confirmed = True
        else:
            counts["unmatched_confirmed_samples"] += sample.confirmed - len(sample.matches)
        latest = {target: number for target, number in latest.items() if target in sample.truth}
        for target, number in sample.matches.items():
            earlier = latest.get(target)
            if previous.get(target) != number:
                counts["matched_segments"] += 1
            if earlier is not None and earlier != number:
                counts["id_changes"] += 1
                counts["consecutive_id_changes"] += target in previous
            if target not in previous and earlier == number:
                counts["same_id_returns_after_gap"] += 1
            latest[target] = number
        last_time, previous = stamp, sample.matches
    counts["matched_fraction"] = counts["matched_samples"] / counts["truth_samples"] if counts["truth_samples"] else None
    if unknown_confirmed:
        counts["unmatched_confirmed_samples"] = None
    return {name: (value if instants else None, instants) for name, value in counts.items()}


def _mean(values):
    valid = [value for value in values if value is not None]
    return (fmean(valid), len(valid)) if valid else (None, 0)


@lru_cache(maxsize=256)
def _critical95(size):
    return float(student_t.ppf(.975, size - 1))


def _ci(values):
    valid = [value for value in values if value is not None]
    size = len(valid)
    if not size:
        return None, None, None, None, 0
    mean = fmean(valid)
    if size == 1:
        return mean, None, None, None, size
    sample_std = stdev(valid)
    margin = _critical95(size) * sample_std / math.sqrt(size)
    return mean, sample_std, mean - margin, mean + margin, size


def _units(metric, gospa):
    if metric == "gospa":
        return "m"
    if metric in _GOSPA:
        return "m²" if gospa["p"] == 2 else f"m^{gospa['p']:g}"
    if metric in _AOI:
        return "s"
    if metric in _AVAILABILITY or metric == "matched_fraction":
        return "fraction"
    return "count"


def _gospa_parameters(data):
    p = _number(data["p"], "p")
    cutoff = _number(data.get("c_m", data.get("c")), "cutoff")
    alpha = _number(data["alpha"], "alpha")
    if p is None or p < 1 or cutoff is None or cutoff <= 0 or alpha is None or alpha <= 0:
        raise ValueError("Invalid recorded GOSPA parameters.")
    return {"p": p, "c_m": cutoff, "alpha": alpha}


def _seed_key(row):
    return row["scenario"], row["condition"], int(row["seed"])


def _variant_order(row):
    return variant_sort_key(row["policy"], row["cycle_s"], row["variant"])


def _registered_metadata(summary, *, control=None):
    gospa = _gospa_parameters(summary["gospa"])
    phase = _number(summary["cycle_phase_s"], "cycle phase")
    period = _number(summary["publication_period_s"], "publication period")
    if phase is None or not period:
        raise ValueError("Publication period and cycle phase must be recorded.")
    runs, conditions, registered = {}, {}, {}
    for index, run in enumerate(summary["runs"]):
        if control is not None and index % 128 == 0:
            control.checkpoint(index, len(summary["runs"]), "metadata")
        if any(not isinstance(run[field], str) or not run[field].strip() for field in ("scenario", "condition")):
            raise ValueError("A run requires scenario and condition identifiers.")
        if type(run["seed"]) not in (str, int):
            raise ValueError("A run requires an integer seed.")
        key = _seed_key(run)
        if key in runs:
            raise ValueError(f"Duplicated scenario/condition/seed in the summary: {key!r}.")
        proxy = run.get("condition_parameters", summary.get("condition", {}))
        conditions.setdefault(key[:2], dict(scenario=key[0], condition=key[1], parameters=proxy))
        if conditions[key[:2]]["parameters"] != proxy:
            raise ValueError("Rows of one condition disagree on their effective parameters.")
        variants, policies = {}, set()
        if run.get("status", "completed") != "completed":
            runs[key] = variants
            continue
        for meta in run.get("variants", ()):
            if meta.get("status") != "completed":
                continue
            if _gospa_parameters(meta["gospa"]) != gospa:
                raise ValueError("Variants use different GOSPA parameters.")
            wait = _number(meta["group_wait"], "group wait")
            cycle = _number(meta["cycle_period"], "cycle period")
            policy = meta["policy"]
            if not ((policy == "immediate" and wait is None and cycle is None)
                    or (policy == "available" and wait and cycle is None)
                    or (policy == "reference" and cycle and wait is None)):
                raise ValueError("Invalid recorded processing policy.")
            identifier = meta["id"]
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValueError("A variant requires an identifier.")
            temporal = policy, wait, cycle
            if identifier in variants or temporal in policies:
                raise ValueError("Duplicated temporal variant in a scenario, condition and seed.")
            policies.add(temporal)
            variants[identifier] = dict(variant=identifier, policy=policy, group_wait_s=wait, cycle_s=cycle,
                                        phase_s=phase if policy == "reference" else None)
            entry = (*key[:2], identifier)
            if registered.setdefault(entry, variants[identifier]) != variants[identifier]:
                raise ValueError("One variant changes its processing parameters across seeds.")
        runs[key] = variants
    return gospa, period, runs, tuple(conditions[key] for key in sorted(conditions))


_field_lock = Lock()
_readers = 0
_previous_limit = None


@contextmanager
def _series_fields():
    """Large JSON arrays can exceed csv's default field size. The setting is
    process-wide, so overlapping analysis readers must restore it only once.
    """
    global _readers, _previous_limit
    with _field_lock:
        if not _readers:
            _previous_limit = csv.field_size_limit(sys.maxsize)
        _readers += 1
    try:
        yield
    finally:
        with _field_lock:
            _readers -= 1
            if not _readers:
                csv.field_size_limit(_previous_limit)


class _IndexedLines:
    """Keep UTF-8 byte offsets while letting csv handle universal newlines."""

    def __init__(self, stream, offsets):
        self.stream = stream
        self.offsets = offsets
        self.position = stream.tell()
        self.previous = None

    def key(self, row):
        key = _seed_key(row)
        if key != self.previous:
            if self.offsets is not None:
                self.offsets[key] = self.start
            self.previous = key
        self.start = self.position
        return key

    def __iter__(self):
        for line in self.stream:
            self.position += len(line.encode("utf-8"))
            yield line


def _series_groups(series, runs, period, expected_rows, *, control=None, offsets=None):
    """Validate and retain one scenario/condition/seed at a time."""
    if expected_rows is not None and (type(expected_rows) is not int or expected_rows < 0):
        raise ValueError("The expected series row count must be a nonnegative integer.")
    if control is not None:
        control.checkpoint(0, expected_rows, "read")
    with series.open("r", encoding="utf-8", newline="") as stream, _series_fields():
        if stream.read(1) != "\ufeff":
            stream.seek(0)
        lines = _IndexedLines(stream, offsets)
        reader = csv.reader(lines)
        fields = next(reader, ())
        if not fields or _REQUIRED - set(fields):
            raise ValueError(f"Missing series columns: {', '.join(sorted(_REQUIRED - set(fields)))}.")
        if len(set(fields)) != len(fields):
            raise ValueError("Repeated series column name.")
        def records():
            for number, values in enumerate(reader, 1):
                if not values:
                    continue
                if len(values) != len(fields):
                    raise ValueError(f"Unexpected number of fields in series row {number}.")
                yield dict(zip(fields, values))
        lines.start = lines.position
        # A long run often repeats the identical ID and assignment JSON for
        # hundreds of ticks. Bound the decode cache and never reuse it across reads.
        read_ids = lru_cache(256)(_read_ids)
        seen = set()
        row_count = 0
        for key, group in groupby(records(), lines.key):
            if key in seen or key not in runs:
                raise ValueError(f"Repeated or unregistered series group {key!r}.")
            seen.add(key)
            metadata = runs[key]
            collected = defaultdict(dict)
            for row in group:
                row_count += 1
                if control is not None and row_count % 512 == 0:
                    control.checkpoint(row_count, expected_rows, "read")
                variant = row["variant"]
                if variant not in metadata or row["policy"] != metadata[variant]["policy"]:
                    raise ValueError(f"Unknown completed variant {variant!r} in {key!r}.")
                for field in ("group_wait_s", "cycle_s", "phase_s"):
                    if _number(row[field], field) != metadata[variant][field]:
                        raise ValueError(f"Series and configuration disagree on {field}.")
                stamp = _number(row["time_s"], "time_s")
                if stamp is None or stamp in collected[variant]:
                    raise ValueError("A variant must have one row per distinct publication instant.")
                if not math.isclose(stamp / period, round(stamp / period), rel_tol=0, abs_tol=1e-8):
                    raise ValueError("A result is outside the common publication grid.")
                collected[variant][stamp] = _sample(row, read_ids)
            if set(collected) != set(metadata):
                raise ValueError(f"The series lacks a completed variant in {key!r}.")
            if control is not None:
                control.checkpoint(row_count, expected_rows, "read")
            yield key, metadata, collected
        if any(runs[key] for key in runs.keys() - seen):
            raise ValueError("The series lacks rows for a completed run.")
        if expected_rows is not None and row_count != expected_rows:
            raise ValueError("The series row count differs from the batch summary.")


def _scalar_results(samples):
    return {metric: _mean(sample.values[index] for sample in samples.values())
            for index, metric in enumerate(_NUMERIC)}


def _paired_results(variant, baseline, period, summaries=None):
    shared = variant.keys() & baseline.keys()
    if any(variant[stamp].truth != baseline[stamp].truth for stamp in shared):
        raise ValueError("Paired variants must share the same reference at each recorded instant.")
    pairs = [(variant[t].values, baseline[t].values) for t in sorted(shared)]
    yield from ((metric, *_mean(v[index] - b[index] for v, b in pairs
                                if v[index] is not None and b[index] is not None))
                for index, metric in enumerate(_NUMERIC))
    comparable = [stamp for stamp in shared if variant[stamp].matches is not None and baseline[stamp].matches is not None]
    if summaries and len(comparable) == len(variant) == len(baseline):
        # Same exact support, reuse per-run counts (not mean differences).
        counters, control = summaries
    else:
        counters = _continuity({stamp: variant[stamp] for stamp in comparable}, period)
        control = _continuity({stamp: baseline[stamp] for stamp in comparable}, period)
    for metric, (value, count) in counters.items():
        base = control[metric][0]
        yield metric, value - base if value is not None and base is not None else None, count


def _statistics(rows, *, paired=False, control=None):
    aggregates = defaultdict(list)
    groups = ("scenario", "condition", "variant", "metric")
    if paired:
        groups += ("baseline", "direction")
    stage = "paired" if paired else "statistics"
    for index, row in enumerate(rows):
        if control is not None and index % 1024 == 0:
            control.checkpoint(stage=stage)
        key = tuple(row[name] for name in groups)
        aggregates[key].append(row)
    result = []
    for index, items in enumerate(aggregates.values()):
        if control is not None:
            control.checkpoint(index, len(aggregates), stage)
        avg, sample_std, lower, upper, size = _ci(row["difference" if paired else "value"] for row in items)
        metadata = {k: v for k, v in items[0].items() if k not in ("difference", "value", "seed", "samples")}
        result.append(dict(metadata, **({"mean_difference": avg, "n_pairs": size} if paired
                                         else {"mean": avg, "n_seeds": size}), sample_std=sample_std,
                           ci95_low=lower, ci95_high=upper))
    if control is not None:
        control.checkpoint(len(aggregates), len(aggregates), stage)
    return tuple(result)


def _file_revision(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class BatchSource:
    """Validated original columns and a private in-memory index per run."""

    def __init__(self, series, summary_path, revisions, digest, summary, offsets, runs, gospa, capabilities):
        self._paths = series, summary_path
        self._revisions = revisions
        self._offsets = offsets
        self.index = None
        self.object_ids = None
        self.incomplete = tuple(
            (*_seed_key(run), variant.get("id")) for run in summary["runs"]
            for variant in (run.get("variants") or [{}])
            if run.get("status", "completed") != "completed" or variant.get("status") != "completed")
        self._scopes = {
            (*key, variant): Scope(digest, *key, variant, config["policy"])
            for key, variants in runs.items() for variant, config in variants.items()
        }
        self.info = SourceInfo("series.csv", digest, summary.get("coastal_fusion"),
                               tuple(self._scopes.values()), frozenset(capabilities),
                               tuple((name, _units(name, gospa)) for name in _NUMERIC))
        self.gospa = dict(gospa)
        self.period = summary["publication_period_s"]
        self._metadata = {self._scopes[*key, variant]: config for key, variants in runs.items()
                          for variant, config in variants.items()}
        # Retain only the evidence needed to bind a recording to its CSV rows.
        self._captures = {}
        for run in summary["runs"]:
            key = _seed_key(run)
            if not runs[key]:
                continue
            for variant in run["variants"]:
                if variant.get("status") == "completed":
                    scope = self._scopes[*key, variant["id"]]
                    self._captures[scope] = capture_signature(run.get("capture"), run.get("configuration"), variant)

    def capture_signature(self, scope):
        return self._captures[scope]

    def gospa_parameters(self, scope):
        if scope not in self._metadata:
            raise ValueError("Unknown batch scope.")
        return dict(self.gospa)

    def variant(self, scope):
        return dict(self._metadata[scope])

    def check_revision(self):
        if self._revisions != tuple(_file_revision(path) for path in self._paths):
            raise ValueError("The batch changed during analysis. Reload the files.")

    def publications(self, query=Query(), *, control=None):
        """One seek per selected seed. Never read a full file per trace."""
        self.check_revision()
        control = control or WorkControl()
        scopes = self.info.scopes if query.scopes is None else query.scopes
        if any(scope not in self._metadata for scope in scopes):
            raise ValueError("Unknown batch scope.")
        requested = {(s.scenario, s.condition, s.seed) for s in scopes}
        keys = [key for key in self._offsets if key in requested]
        control.checkpoint(0, len(keys))
        with self._paths[0].open(encoding="utf-8-sig", newline="") as stream, _series_fields():
            fields = next(csv.reader(stream))
            for index, key in enumerate(keys, 1):
                stream.seek(self._offsets[key])
                for number, row in enumerate(csv.DictReader(stream, fieldnames=fields)):
                    if _seed_key(row) != key:
                        break
                    if number % 512 == 0:
                        control.checkpoint(index - 1, len(keys))
                    scope = self._scopes[*key, row["variant"]]
                    stamp = float(row["time_s"])
                    if not query.accepts(scope, stamp):
                        continue
                    sample = _sample(row)
                    pairs = None if sample.matches is None else tuple(sorted(sample.matches.items()))
                    yield Publication(scope, stamp, sample.publication, sample.confirmed, sample.truth, pairs,
                                      tuple(zip(_NUMERIC, sample.values, strict=True)))
                control.checkpoint(index, len(keys))
        self.check_revision()


def analyze_batch(series_path, summary_path, *, control: WorkControl | None = None):
    """Reduce recorded series per seed, then compare exactly matched seeds."""
    return _load_batch(series_path, summary_path, control=control, source_only=False)


def open_batch_source(series_path, summary_path, *, control: WorkControl | None = None):
    """Verify the same artifacts while avoiding table construction on indexed loads."""
    return _load_batch(series_path, summary_path, control=control, source_only=True)


def _load_batch(series_path, summary_path, *, control, source_only):
    if control is not None:
        control.checkpoint(stage="metadata")
    series, summary_path = Path(series_path).resolve(), Path(summary_path).resolve()
    revisions = _file_revision(series), _file_revision(summary_path)
    with summary_path.open("r", encoding="utf-8-sig") as file:
        summary = json.load(file)
    integrity = summary.get("series", {})
    expected = integrity.get("sha256")
    series_sha = file_sha256(series, control=control)
    if expected and series_sha != expected:
        raise ValueError("The series CSV differs from the recorded hash.")
    digest = sha256((series_sha + file_sha256(summary_path, control)).encode("ascii")).hexdigest()
    gospa, period, runs, conditions = _registered_metadata(summary, control=control)
    cache = BatchIndex(digest)
    args = series, summary_path, revisions, digest, summary, runs, gospa
    cached = cache.restore(args, conditions, control, source_only)
    if cached is not None:
        return cached
    with cache.writer() as writer:
        result = _reduce_batch(*args, period, conditions, cache, writer, control)
        return result.source if source_only else result


def _reduce_batch(series, summary_path, revisions, digest, summary, runs, gospa, period, conditions,
                  cache, writer, control):
    integrity = summary.get("series", {})
    ends = {_seed_key(item): _number(item["capture"]["effective_stop"], "effective_stop")
            for item in summary["runs"] if (item.get("capture") or {}).get("effective_stop") is not None}
    chosen_examples = {}
    for (scenario, condition, seed), variants in runs.items():
        if variants:
            preference = (condition != "baseline", seed, condition)
            if scenario not in chosen_examples or preference < chosen_examples[scenario]:
                chosen_examples[scenario] = preference
    seed_rows, paired_seed_rows, examples = [], [], []
    offsets, capabilities = {}, set()
    groups = _series_groups(series, runs, period, integrity.get("rows"), control=control, offsets=offsets)
    object_ids, count = set(), 0
    for (scenario, condition, seed), variants, samples in groups:
        cache.add(writer, (scenario, condition, seed), samples)
        continuity = {}
        for variant, values in samples.items():
            count += len(values)
            continuity[variant] = _continuity(values, period)
            for sample in values.values():
                if sample.truth is not None:
                    object_ids.update(sample.truth)
        context = dict(scenario=scenario, condition=condition, seed=seed, **gospa)
        stop = ends.get((scenario, condition, seed))
        if stop is not None:
            # Missing publications have explicit rows, never implicit holes.
            last_tick = math.floor(stop / period + 1e-8)
            for values in samples.values():
                if len(values) != last_tick + 1 or any(
                        round(stamp / period) != tick for tick, stamp in enumerate(sorted(values))):
                    raise ValueError("Incomplete recorded campaign grid.")
        ordered = sorted(variants.values(), key=_variant_order)
        if (condition != "baseline", seed, condition) == chosen_examples[scenario]:
            examples.append(_BatchExample(scenario, condition, seed, period, tuple(ordered), samples))
        group_baseline = next((item["variant"] for item in ordered
                               if item["policy"] == "available" and item["group_wait_s"] == _GROUP_WAIT), None)
        immediate_baseline = next((item["variant"] for item in ordered if item["policy"] == "immediate"), None)
        for config in ordered:
            if control is not None and control.cancelled:
                raise CancelledError()
            variant = config["variant"]
            values = samples[variant]
            if Capability.PUBLICATIONS not in capabilities and any(s.publication for s in values.values()):
                capabilities.add(Capability.PUBLICATIONS)
            if Capability.REFERENCE_IDS not in capabilities and any(s.truth is not None for s in values.values()):
                capabilities.add(Capability.REFERENCE_IDS)
            if Capability.ASSIGNMENTS not in capabilities and any(s.matches is not None for s in values.values()):
                capabilities.add(Capability.ASSIGNMENTS)
            current = {**context, **config}
            values_by_metric = {**_scalar_results(values), **continuity[variant]}
            if values_by_metric["gospa"][1]:
                capabilities.add(Capability.GOSPA)
            if any(values_by_metric[metric][1] for metric in _AOI):
                capabilities.add(Capability.AOI_MEANS)
            seed_rows.extend(dict(current, metric=metric, unit=_units(metric, gospa),
                                  value=value, samples=count)
                             for metric, (value, count) in values_by_metric.items())
            references = []
            if (group_baseline is not None and config["policy"] == "reference"
                    and config["cycle_s"] in _CYCLES and config["phase_s"] == 0):
                references.append((group_baseline, _CYCLES_MINUS_GROUPS))
            if immediate_baseline is not None and variant != immediate_baseline:
                references.append((immediate_baseline, _WAIT_MINUS_IMMEDIATE))
            for baseline, direction in references:
                paired_seed_rows.extend(
                    dict(current, baseline=baseline, direction=direction, metric=metric, unit=_units(metric, gospa),
                         difference=value, samples=count)
                    for metric, value, count in _paired_results(
                        values, samples[baseline], period, (continuity[variant], continuity[baseline])))
    if not seed_rows:
        raise ValueError("The batch has no completed series to analyze.")
    source = BatchSource(series, summary_path, revisions, digest, summary, offsets, runs, gospa, capabilities)
    result = BatchAnalysis(tuple(seed_rows), _statistics(seed_rows, control=control), tuple(paired_seed_rows),
                           _statistics(paired_seed_rows, paired=True, control=control), conditions, gospa,
                           summary.get("coastal_fusion", ""), tuple(examples), source)
    source.object_ids = tuple(sorted(object_ids))
    source.check_revision()
    if control:
        control.checkpoint(stage="cache")
    cache.finish(writer, result, count, control)
    if control:
        control.checkpoint(stage="cache")
    source.check_revision()
    return result


_INFO_COLUMNS = ("scenario", "condition", "variant", "policy", "group_wait_s", "cycle_s", "phase_s",
                 "metric", "unit", "p", "c_m", "alpha")
_TABLES = (
    ("by-seed.csv", "seed_rows", (*_INFO_COLUMNS, "seed", "samples", "value")),
    ("by-variant.csv", "variant_rows", (*_INFO_COLUMNS, "n_seeds", "mean", "sample_std", "ci95_low", "ci95_high")),
    ("paired-by-seed.csv", "paired_seed_rows", (*_INFO_COLUMNS, "seed", "baseline", "direction", "samples", "difference")),
    ("paired-summary.csv", "paired_rows", (*_INFO_COLUMNS, "baseline", "direction", "n_pairs", "mean_difference",
                                           "sample_std", "ci95_low", "ci95_high")),
)


def _write_table(path, rows, fields, *, control=None):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for offset in range(0, len(rows), 1024):
            if control is not None:
                control.checkpoint(offset, len(rows), "table")
            writer.writerows(rows[offset:offset + 1024])


def _publish_export(staging, destination):
    # Windows can refuse a directory rename while a newly written file is open
    # in another process. Keep the export private until the rename succeeds.
    for delay in (.05, .1, .2, .4):
        try:
            staging.rename(destination)
            return
        except OSError as error:
            if (getattr(error, "winerror", None) not in (5, 32, 33)
                    or not staging.is_dir() or destination.exists()):
                raise
            sleep(delay)
    staging.rename(destination)


def export_batch(analysis, output_directory, *, time_window=None, control: WorkControl | None = None,
                 language="es"):
    """Write the statistical tables and figures from recorded data."""
    if control is not None:
        control.checkpoint(stage="table")
    from .batch_plots import export_figures

    destination = Path(output_directory)
    if destination.exists():
        raise FileExistsError(f"Choose a new results directory: {destination}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    names = []
    with TemporaryDirectory(prefix="batch-analysis-", dir=destination.parent) as temp:
        staging = Path(temp) / "output"
        staging.mkdir()
        for filename, rows, fields in _TABLES:
            _write_table(staging / filename, getattr(analysis, rows), fields, control=control)
            names.append(filename)
        figures = export_figures(analysis, staging, time_window=time_window, control=control,
                                 language=language)
        names.extend(name for scenario in figures for name in scenario["files"])
        filename = "method.json"
        with (staging / filename).open("w", encoding="utf-8") as file:
            json.dump(dict(method=_METHOD, version=analysis.version, gospa=analysis.gospa,
                           conditions=analysis.conditions, figures=figures, figure_language=language), file,
                      indent=2, ensure_ascii=False, allow_nan=False)
            file.write("\n")
        names.append(filename)
        if control is not None:
            control.checkpoint(stage="publish")
        _publish_export(staging, destination)
    return tuple(destination / name for name in names)
