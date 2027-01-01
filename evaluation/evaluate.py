"""Capture SAPIENT once, then evaluate Coastal Fusion policies headlessly."""

from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from dataclasses import asdict, replace
from functools import partial
from hashlib import sha256
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from statistics import fmean
import sys
from time import perf_counter
from types import SimpleNamespace
from unicodedata import normalize


SOURCE = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(SOURCE))

from coastal_fusion.project_paths import BATCH_EXPORT_DIRECTORY, batch_directory, configure_runtime

import coastal_fusion
from coastal_fusion.batch_export import BatchSeries, GOSPA_FIELDS, variant_sort_key
from coastal_fusion.config import MetricConfig, ScenarioConfig, validate_cycle_interval
from coastal_fusion.evaluation import GospaEvaluator
from coastal_fusion.recording import RecordingReader, snapshot_from_dict
from coastal_fusion.temporal import DEFAULT_DATA_GROUP_WAIT
from evaluation.cli_text import (
    CampaignError, CampaignParser, CampaignRuntimeError, display_error, message, selected_language,
)
from stonesoup.types.state import State


AOI_FIELDS = ("radar_position", "ais_position", "ais_identity", "eoir_classification")
CONTROL_FIELDS = {
    "radar_noise_scale": "Radar bearing_std_deg and range_std_m, including registered uncertainty",
    "channel_loss_scale": "Sensor channel_loss_probability, excluding generation losses and blackouts",
    "delivery_delay_scale": "Sensor delay, delay_jitter and delay_windows[].delay, excluding send_delay",
    "delivery_delay_offset": "Seconds added to sensor delay and delay_windows[].delay, excluding jitter and send_delay",
    "delivery_jitter_scale": "Sensor delay_jitter amplitude only, excluding nominal delay and programmed delays",
}


def parse_arguments(argv=None):
    language = selected_language(argv)
    text = partial(message, language)
    labels = {
        "scenario": "ESCENARIO", "SEED|FIRST:LAST": "SEMILLA|PRIMERA:ÚLTIMA",
        "SECONDS": "SEGUNDOS", "DIRECTORY": "CARPETA", "SEED:CONDITION": "SEMILLA:CONDICIÓN",
        "START:END": "INICIO:FIN", "baseline|CONTROL=VALUE": "baseline|CONTROL=VALOR",
    }

    def add(group, *names, metavar=None, help, **options):
        if metavar is not None:
            options["metavar"] = labels.get(metavar, metavar) if language == "es" else metavar
        group.add_argument(*names, help=text(help), **options)

    parser = CampaignParser(language, description=text(__doc__))
    add(parser, "scenario", type=Path, nargs="?", metavar="scenario",
        help="Scenario JSON. Required for a new capture.")
    add(parser, "--seeds", nargs="+", default=None, metavar="SEED|FIRST:LAST",
        help="Seeds and inclusive ascending ranges. Defaults to the scenario seed.")
    add(parser, "--cycles", type=float, nargs="+", default=[1, 2, 5, 10], metavar="SECONDS",
        help="Cycle periods. Immediate and available groups run once per seed. Default: 1 2 5 10.")
    add(parser, "--group-wait", type=float, metavar="SECONDS",
        help=text("Receiver-side wait for available groups. Default: {wait:g}. "
                  "Resume reuses the recorded wait when available.", wait=DEFAULT_DATA_GROUP_WAIT))
    add(parser, "--capture-rate", type=float, default=10, metavar="FACTOR",
        help="Pacing factor of the simulated capture. Default: 10.")
    add(parser, "--workers", type=int, metavar="N",
        help="Set the number of concurrent workers. Use 1 for serial execution. Default: automatic.")
    add(parser, "--language", choices=("en", "es"), default="en",
        help="Language of help and console messages. Default: en.")
    destinations = parser.add_mutually_exclusive_group()
    add(destinations, "--output", type=Path, metavar="DIRECTORY",
        help="New batch directory. Relative paths start at the working directory.")
    add(destinations, "--recordings", type=Path, metavar="DIRECTORY",
        help="New batch directory. Relative paths start at the default batch directory.")
    mode = parser.add_mutually_exclusive_group()
    add(mode, "--pilot", action="store_true", help="Compare one seed at 1x and 10x, then replay the 10x capture.")
    add(mode, "--capture-only", action="store_true", help="Capture inputs and reference without replaying variants.")
    add(mode, "--resume", type=Path, metavar="SQLITE",
        help="Process variants from an existing capture without running the Simulator again.")
    add(mode, "--resume-batch", type=Path, metavar="DIRECTORY",
        help="Continue a batch in its original directory using its recorded settings and verified checkpoints.")
    retention = parser.add_mutually_exclusive_group()
    add(retention, "--retention", choices=("full", "series", "compact"),
        help="Retention for a new batch: compact publication states (default), full SQLite, or series only.")
    add(retention, "--statistics-only", action="store_true",
        help="Keep the series and batch summary. Discard verified unselected SQLite files.")
    add(parser, "--keep-sqlite", action="append", default=[], metavar="SEED:CONDITION",
        help="Keep full SQLite instead of series or compact for a selected run, e.g. 41:baseline. Repeatable.")
    add(parser, "--keep-sqlite-seed", action="append", default=[], metavar="SEED|FIRST:LAST",
        help="Keep a full SQLite for every condition of the selected seed or seed range. Repeatable.")
    add(parser, "--baseline", type=Path, metavar="SQLITE",
        help="Reuse a matching completed 1x control capture in --pilot.")
    add(parser, "--retry-variant", metavar="ID", help="With --resume, retry only this stored variant.")
    add(parser, "--window", action="append", default=[], metavar="START:END",
        help="Also summarise this inclusive interval in simulated seconds. Repeat for more windows.")
    add(parser, "--describe-condition", action="store_true",
        help="Print the effective condition and run settings without creating a capture.")
    add(parser, "--plan-file", type=Path, metavar="JSON",
        help="Save a preview to a new JSON file. Requires --describe-condition.")
    add(parser, "--check-workers", action="store_true",
        help="Test worker startup without capturing data. Requires --describe-condition.")
    add(parser, "--condition", action="append", default=[], metavar="baseline|CONTROL=VALUE",
        help="Add an input condition to the batch. Repeat for each condition, e.g. baseline or radar-noise-scale=2.")
    controls = parser.add_mutually_exclusive_group()
    for name, description in CONTROL_FIELDS.items():
        add(controls, "--" + name.replace("_", "-"), type=float,
            metavar="SECONDS" if name == "delivery_delay_offset" else "FACTOR", help=description)
    args = parser.parse_args(argv)
    try:
        if (args.check_workers or args.plan_file is not None) and not args.describe_condition:
            raise ValueError("Use --describe-condition to check workers or save a plan preview.")
        if args.scenario is None and args.resume is None and args.resume_batch is None:
            raise ValueError("Provide a scenario JSON for a new capture or use --resume-batch DIRECTORY.")
        if args.scenario is not None and args.resume is not None:
            raise ValueError("Resume uses the scenario stored in the recording.")
        if args.workers is not None and args.workers < 1:
            raise ValueError("Workers must be a positive integer.")
        if args.workers is not None and (args.pilot or args.capture_only or args.resume is not None):
            raise ValueError("Workers apply to full batches, including --resume-batch.")
        if args.resume_batch is not None and (
            args.scenario is not None or args.output is not None or args.recordings is not None
            or args.seeds is not None or args.group_wait is not None or args.cycles != [1, 2, 5, 10]
            or args.capture_rate != 10 or args.statistics_only or args.keep_sqlite or args.retention
            or args.window or args.keep_sqlite_seed or args.baseline is not None or args.condition
            or args.retry_variant is not None or any(getattr(args, field) is not None for field in CONTROL_FIELDS)
        ):
            raise ValueError("Resume a batch with its recorded settings; only --workers can be overridden.")
        if args.condition and any(getattr(args, field) is not None for field in CONTROL_FIELDS):
            raise ValueError("Use repeated --condition options or a single-condition control.")
        if args.condition and (args.pilot or args.capture_only or args.resume is not None):
            raise ValueError("--condition applies to full batches or previews, not single-capture modes.")
        args.cycles = [validate_cycle_interval(cycle) for cycle in args.cycles]
        if len(set(args.cycles)) != len(args.cycles):
            raise ValueError("Cycle periods must be distinct.")
        args.seeds = None if args.seeds is None else parse_seeds(args.seeds)
        if args.group_wait is None and args.resume is None:
            args.group_wait = DEFAULT_DATA_GROUP_WAIT
        if not math.isfinite(args.capture_rate) or args.capture_rate <= 0:
            raise ValueError("Capture rate must be positive and finite.")
        if args.group_wait is not None and (
                not math.isfinite(args.group_wait) or not .001 <= args.group_wait <= 60
                or round(args.group_wait, 6) != args.group_wait):
            raise ValueError("Group wait must be between 0.001 and 60 seconds with at most six decimals.")
        if args.pilot and (args.capture_rate != 10 or args.seeds is not None and len(args.seeds) != 1):
            raise ValueError("The pilot uses one seed and compares 1x with 10x.")
        if args.baseline is not None and not args.pilot:
            raise ValueError("--baseline is valid only with --pilot.")
        if args.retry_variant is not None and args.resume is None:
            raise ValueError("--retry-variant requires --resume.")
        if args.describe_condition and args.resume is not None:
            raise ValueError("A condition preview requires a scenario and its control, not a stored capture.")
        if args.resume is not None and (args.output is not None or args.recordings is not None or args.seeds is not None or
                                        any(getattr(args, field) is not None for field in CONTROL_FIELDS)):
            raise ValueError("Resume uses an existing capture and its stored seed and input conditions.")
        if args.retention and (args.pilot or args.capture_only or args.resume is not None):
            raise ValueError("Retention profiles apply only to new full batches.")
        # A compact package needs an evaluated batch. Resuming a batch uses its saved plan.
        new_batch = not (args.pilot or args.capture_only or args.resume is not None or args.resume_batch is not None)
        if args.retention is None:
            args.retention = "series" if args.statistics_only else ("compact" if new_batch else "full")
        # Existing batch-plan field means full SQLite retention is selective.
        args.statistics_only = args.retention != "full"
        if args.statistics_only and (args.resume is not None or args.capture_only):
            raise ValueError("Statistics-only requires a new capture with variant processing.")
        if (args.keep_sqlite or args.keep_sqlite_seed) and not args.statistics_only:
            raise ValueError("SQLite selection requires series or compact retention.")
        args.keep_sqlite_seed = parse_seeds(args.keep_sqlite_seed) if args.keep_sqlite_seed else []
        args.keep_sqlite = [parse_retained_run(value) for value in args.keep_sqlite]
        if len(set(args.keep_sqlite)) != len(args.keep_sqlite):
            raise ValueError("SQLite selections must be distinct.")
        args.window = [parse_window(interval) for interval in args.window]
        if len(set(args.window)) != len(args.window):
            raise ValueError("Evaluation windows must be distinct.")
        for field in CONTROL_FIELDS:
            validate_control_factor(field, getattr(args, field))
        args.condition = [parse_condition(value) for value in args.condition]
    except ValueError as error:
        parser.error(display_error(language, error))
    return args


def validate_control_factor(field, factor):
    if factor is not None and (
        not math.isfinite(factor) or factor < 0 or (field == "radar_noise_scale" and factor == 0)
    ):
        raise CampaignError("Invalid value for --{option}: {factor}.", option=field.replace("_", "-"),
                            factor=factor)


def parse_condition(token):
    if token == "baseline":
        return None, None
    name, separator, value = token.partition("=")
    field = name.replace("-", "_")
    if not separator or field not in CONTROL_FIELDS or name != field.replace("_", "-"):
        raise CampaignError("Invalid condition {token!r}. Use baseline or CONTROL=VALUE.", token=token)
    try:
        factor = float(value)
    except ValueError as error:
        raise CampaignError("Invalid condition {token!r}. Use baseline or CONTROL=VALUE.", token=token) from error
    validate_control_factor(field, factor)
    return field, factor


def parse_seeds(tokens):
    from evaluation.parallel import _available_memory_bytes

    seeds = []
    available = _available_memory_bytes()
    for token in tokens:
        endpoints = token.split(":")
        if len(endpoints) > 2:
            raise CampaignError("Invalid seed or range: {token}.", token=token)
        try:
            first, last = int(endpoints[0]), int(endpoints[-1])
        except ValueError as error:
            raise CampaignError("Invalid seed or range: {token}.", token=token) from error
        if not 0 <= first <= last < 2**32:
            raise ValueError("Seeds must be in [0, 2**32 - 1] and ranges must ascend.")
        # A Python list of integers plus the temporary set used for uniqueness.
        if available and (len(seeds) + last - first + 1) * 128 > available:
            raise ValueError("Not enough available memory to expand the seed list.")
        seeds.extend(range(first, last + 1))
    if len(set(seeds)) != len(seeds):
        raise ValueError("Seeds must be distinct.")
    return seeds


def parse_window(interval):
    try:
        start, end = (float(value) for value in interval.split(":"))
    except ValueError as error:
        raise CampaignError("Invalid evaluation window: {interval}.", interval=interval) from error
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
        raise ValueError("Evaluation windows must have finite nonnegative endpoints in ascending order.")
    return start, end


def parse_retained_run(value):
    seed, separator, condition = value.partition(":")
    if not separator or not seed.isascii() or not seed.isdecimal() or not condition or ":" in condition:
        raise ValueError("SQLite selection must use SEED:CONDITION, e.g. 41:baseline.")
    return int(seed), condition


def apply_control(configuration, args):
    for control in CONTROL_FIELDS:
        factor = getattr(args, control)
        if factor is not None:
            break
    else:
        return None

    sensors = []
    for sensor in configuration.sensors:
        if control == "radar_noise_scale" and sensor.kind == "radar":
            sensor = replace(sensor, bearing_std_deg=sensor.bearing_std_deg * factor,
                             range_std_m=sensor.range_std_m * factor)
        elif control == "channel_loss_scale":
            sensor = replace(sensor, channel_loss_probability=sensor.channel_loss_probability * factor)
        elif control == "delivery_delay_scale":
            sensor = replace(sensor, delay=sensor.delay * factor, delay_jitter=sensor.delay_jitter * factor,
                             delay_windows=[dict(window, delay=window["delay"] * factor)
                                            for window in sensor.delay_windows])
        elif control == "delivery_delay_offset":
            sensor = replace(sensor, delay=sensor.delay + factor,
                             delay_windows=[dict(window, delay=window["delay"] + factor)
                                            for window in sensor.delay_windows])
        elif control == "delivery_jitter_scale":
            sensor = replace(sensor, delay_jitter=sensor.delay_jitter * factor)
        sensors.append(sensor)

    identity = 0 if control == "delivery_delay_offset" else 1
    if factor != identity and not any(first != second and first.enabled
                                     for first, second in zip(configuration.sensors, sensors)):
        raise CampaignError("{control} did not change any configured enabled sensor.", control=control)
    configuration.sensors = sensors
    configuration.validate(require_sources=True)
    return {"control": control, "factor": None if control == "delivery_delay_offset" else factor,
            "offset_s": factor if control == "delivery_delay_offset" else None,
            "fields": CONTROL_FIELDS[control]}


def describe_condition(configuration, control):
    fields = ("node_id", "name", "kind", "enabled", "bearing_std_deg", "range_std_m", "position_std_m",
              "delay", "delay_jitter", "delay_windows", "send_delay", "loss_probability",
              "channel_loss_probability")
    if control and control["control"] == "delivery_delay_offset":
        identifier = f"delivery-delay-plus-{control['offset_s']:g}s"
    elif control:
        name = control["control"].removesuffix("_scale").replace("_", "-")
        factor = control["factor"]
        identifier = f"{name}-x{int(factor) if factor.is_integer() else factor}"
    else:
        identifier = "baseline"
    sensors = configuration.to_dict()["sensors"]
    return {"id": identifier, **(control or {"control": None, "factor": None, "offset_s": None, "fields": None}),
            "sensors": [{key: sensor[key] for key in fields if key in sensor} for sensor in sensors]}


def configure_conditions(configuration, args):
    if not args.condition:
        control = apply_control(configuration, args)
        configuration.validate(require_sources=True)
        return [(configuration, describe_condition(configuration, control))]

    conditions = {}
    for field, factor in args.condition:
        effective = deepcopy(configuration)
        controls = dict.fromkeys(CONTROL_FIELDS)
        if field is not None:
            controls[field] = factor
        control = apply_control(effective, SimpleNamespace(**controls))
        effective.validate(require_sources=True)
        description = describe_condition(effective, control)
        identifier = description["id"]
        if identifier in conditions:
            raise CampaignError("Condition requested more than once: {condition}.", condition=identifier)
        conditions[identifier] = effective, description
    return [conditions[identifier] for identifier in sorted(conditions)]


def update_digest(digest, value):
    digest.update(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    digest.update(b"\n")


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def aoi_values(track, sensor_kinds):
    ages = {"ais_identity": track.identity_aoi, "eoir_classification": track.classification_aoi}
    latest = {}
    for source_id, origin in track.kinematic_source_origins:
        kind = sensor_kinds[source_id]
        latest[kind] = max(origin, latest.get(kind, origin))
    for kind in ("radar", "ais"):
        if kind in latest:
            ages[f"{kind}_position"] = track.time - latest[kind]
    return {key: value for key, value in ages.items() if value is not None}


def observe_aoi(samples, track, sensor_kinds):
    for field, aoi in aoi_values(track, sensor_kinds).items():
        if aoi < -1e-9:
            raise CampaignError("Future observation used for {field} at {time} s.", field=field, time=track.time)
        samples[field].append(aoi)


def aoi_summary(samples, denominator):
    return {field: {"available_samples": len(samples[field]), "total_samples": denominator,
                    "availability": ratio(len(samples[field]), denominator),
                    "mean_when_available_s": fmean(samples[field]) if samples[field] else None}
            for field in AOI_FIELDS}


def evaluate_recording(connection, configuration, evaluator, start_time, stop_time, *, matches=None):
    sensor_kinds = {sensor.source_id: sensor.kind for sensor in configuration.sensors}
    states, truth_counts = Counter(), Counter()
    public_aoi, target_aoi = defaultdict(list), defaultdict(list)
    metric_values = {name: [] for name in GOSPA_FIELDS}
    continuity = defaultdict(Counter)
    previous, last_matched = {}, {}
    truth_hash = sha256()
    samples = confirmed_samples = 0
    first_time = last_time = None
    query = ("SELECT s.time,s.data,e.truth,e.metrics FROM snapshots s "
             "LEFT JOIN evaluations e ON e.time=s.time WHERE s.time BETWEEN ? AND ? ORDER BY s.time")
    for time, data, truth_json, metrics_json in connection.execute(query, (start_time, stop_time)):
        if truth_json is None or metrics_json is None:
            if matches is not None:
                previous = {}
                continue
            raise CampaignError("No independent truth evaluation for the publication at {time} s.", time=time)
        frame_data = json.loads(data)
        frame_data.update(truth=json.loads(truth_json), metrics=json.loads(metrics_json))
        frame = snapshot_from_dict(frame_data)
        if frame.local_time != time or any(point.time != time for point in frame.truth):
            raise CampaignError("Publication and reference were not evaluated at the same time: {time} s.", time=time)
        comparable_truth = [{key: value for key, value in point.items() if key != "execution_id"}
                            for point in sorted(frame_data["truth"], key=lambda point: point["truth_id"])]
        update_digest(truth_hash, [time, comparable_truth])
        first_time = time if first_time is None else first_time
        last_time = time
        samples += 1
        for name in GOSPA_FIELDS:
            value = getattr(frame.metrics, name)
            if value is not None:
                metric_values[name].append(value)
        states.update(track.status for track in frame.tracks)
        tracks = [track for track in frame.tracks if track.confirmed]
        confirmed_samples += len(tracks)
        for track in tracks:
            observe_aoi(public_aoi, track, sensor_kinds)

        assignments = {}
        if tracks and frame.truth:
            timestamp = configuration.timestamp(time)
            _, assigned = evaluator.metric.compute_gospa_metric(
                [State(track.state, timestamp=timestamp) for track in tracks],
                [State(point.state, timestamp=timestamp) for point in frame.truth])
            assignments = {point.truth_id: tracks[index] for point, index in zip(frame.truth, assigned) if index >= 0}

        for point in frame.truth:
            target = point.truth_id
            truth_counts[target] += 1
            track = assignments.get(target)
            history = continuity[target]
            if track is None:
                continue
            observe_aoi(target_aoi, track, sensor_kinds)
            history["matched_publications"] += 1
            history.setdefault("first_match_s", time)
            if track.number != previous.get(target):
                history["matched_segments"] += 1
            if target in last_matched and track.number != last_matched[target]:
                history["id_changes"] += 1
                if target in previous:
                    history["consecutive_id_changes"] += 1
            if target not in previous and last_matched.get(target) == track.number:
                history["same_id_returns_after_gap"] += 1
            if track.identity is not None and point.identity and track.identity != point.identity:
                history["communicated_identity_conflicts"] += 1
            last_matched[target] = track.number
        previous = {target: track.number for target, track in assignments.items()}
        if matches is not None:
            matches[time] = previous

    first_index = math.ceil(start_time - configuration.fusion_start - 1e-9)
    last_index = math.floor(stop_time - configuration.fusion_start + 1e-9)
    expected_samples = max(0, last_index - first_index + 1)
    if matches is None and (samples == 0 or samples != expected_samples or
                            abs(first_time - (configuration.fusion_start + first_index)) > 1e-9):
        raise CampaignError("Incomplete evaluation grid: {samples} publications, expected {expected}.",
                            samples=samples, expected=expected_samples)
    total_truth_samples = sum(truth_counts.values())
    matched = sum(history["matched_publications"] for history in continuity.values())
    targets = {target: {"truth_publications": count, "matched_publications": continuity[target]["matched_publications"],
                        **dict(continuity[target])} for target, count in sorted(truth_counts.items())}
    return {
        "publications": {"count": samples, "first_s": first_time, "last_s": last_time,
                         "truth_and_time_sha256": truth_hash.hexdigest()},
        "mean_gospa": {name: fmean(values) if values else None for name, values in metric_values.items()},
        "aoi": {"confirmed_tracks": aoi_summary(public_aoi, confirmed_samples),
                "matched_truth": aoi_summary(target_aoi, total_truth_samples)},
        "states_at_publication": dict(states),
        "continuity": {"truth_samples": total_truth_samples, "matched_samples": matched,
                       "matched_fraction": ratio(matched, total_truth_samples),
                       "unmatched_confirmed_samples": confirmed_samples - matched, "targets": targets},
    }


def capture_stop(configuration):
    stop = configuration.recorded_until if configuration.recorded_until is not None else configuration.duration
    return round(stop, 6)


def stored_capture(path):
    from coastal_fusion.campaign_capture import capture_summary

    with RecordingReader(path) as reader:
        metadata = reader.metadata
    details = metadata.get("campaign_capture")
    config = metadata.get("campaign_configuration")
    if metadata.get("state") != "completed" or metadata.get("causal_incomplete_reason") or not details or not config:
        raise ValueError("Resume requires a completed campaign capture.")
    return ScenarioConfig.from_dict(config), capture_summary(path)


def process_capture(path, configuration, args, *, continuity=None):
    from coastal_fusion.campaign_store import campaign_variants, process_variant, variant_by_id

    stop = capture_stop(configuration)
    if any(start < 0 or end > stop for start, end in args.window):
        raise CampaignError("An evaluation window is outside the common grid (0 to {stop:g} s).", stop=stop)
    if args.retry_variant:
        variants = (variant_by_id(path, args.retry_variant),)
    else:
        wait = args.group_wait
        if wait is None:
            with RecordingReader(path, variant=False) as reader:
                wait = next((row["group_wait"] for row in reader.variants()
                             if row["policy"] == "available"), DEFAULT_DATA_GROUP_WAIT)
        variants = campaign_variants(wait, args.cycles)
    evaluator = GospaEvaluator(configuration.metrics, configuration.epoch_datetime)
    language = getattr(args, "language", "en")
    results = []
    for variant in variants:
        label = variant.label
        if language == "es":
            label = {
                "immediate": lambda: message(language, "Immediate"),
                "available": lambda: message(language, "Available groups · {period:g} s",
                                             period=variant.group_wait),
                "reference": lambda: message(language, "Cycles · {period:g} s", period=variant.cycle_period),
            }[variant.policy]()
        print(message(language, "Seed {seed} · {detail}", seed=configuration.seed, detail=label),
              file=sys.stderr, flush=True)
        outcome = process_variant(path, variant, force=args.retry_variant is not None)
        if outcome["status"] == "completed":
            begin = perf_counter()
            with RecordingReader(path, variant=variant.id) as reader:
                connection = reader.connection
                outcome["report_status_counts"] = dict(connection.execute("SELECT status,COUNT(*) FROM reports GROUP BY status"))
                outcome["drops"] = connection.execute("SELECT COUNT(*) FROM events WHERE json_extract(data,'$.kind')='track_expired'").fetchone()[0]
                matches = None if continuity is None else continuity.setdefault(variant.id, {})
                outcome["analysis"] = evaluate_recording(connection, configuration, evaluator, 0, stop,
                                                         matches=matches)
                if args.window:
                    outcome["windows"] = [{"start_s": start, "end_s": end,
                                           **evaluate_recording(connection, configuration, evaluator, start, end)}
                                          for start, end in args.window]
            outcome["summary_seconds"] = perf_counter() - begin
        results.append(outcome)
    return results


def compare_capture_pacing(baseline, paced, stop):
    checks = {key: baseline[key] == paced[key] for key in
              ("frames", "frame_digest", "clock_digest", "reference_samples", "reference_digest")}
    checks["complete_reference_grid"] = paced["reference_samples"] == math.floor(stop) + 1
    theoretical = stop / 10
    active = paced["active_seconds"]
    return {"passed": all(checks.values()), "checks": checks, "baseline": baseline,
            "capture_10x_theoretical_seconds": theoretical,
            "capture_10x_active_overhead_seconds": None if active is None else active - theoretical}


def workload_totals(variants):
    return {"replay_seconds": sum(row.get("replay_seconds", 0) for row in variants),
            "evaluation_seconds": sum(row.get("evaluation_seconds", 0) + row.get("summary_seconds", 0) for row in variants)}


def seal_sqlite(path):
    """Consolidate committed pages so the closed recording travels as one file."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=15)) as db:
        busy, _, _ = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy or db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise CampaignRuntimeError("Close recording readers before finalizing {path}.", path=path)


def new_recording_folder(args):
    if args.output is not None:
        folder = args.output.resolve()
    else:
        name = args.recordings or datetime.now(timezone.utc).strftime("campaign-%Y%m%d-%H%M%S-%f")
        folder = (batch_directory() / name).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    return folder


def recording_name(folder, scenario, seed, *, control=False):
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S-%fZ")
    ascii_name = normalize("NFKD", scenario).encode("ascii", "ignore").decode("ascii")
    label = re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-")[:72] or "scenario"
    suffix = "_control-1x" if control else ""
    return folder / f"{date}_{label}_seed-{seed}{suffix}.sqlite"


def run_campaign(args, configuration, folder, condition, *, export=None, checkpoint=None):
    from coastal_fusion.campaign_capture import capture_campaign, capture_summary

    seeds = [configuration.seed] if args.seeds is None else args.seeds
    stop = capture_stop(configuration)
    language = getattr(args, "language", "en")
    runs = []
    for seed in seeds:
        def log(detail):
            print(message(language, "Seed {seed} · {detail}", seed=seed, detail=detail),
                  file=sys.stderr, flush=True)

        started = perf_counter()
        settings = replace(configuration, seed=seed)
        path = recording_name(folder, settings.name, seed)
        run = {"scenario": settings.name, "condition": condition, "seed": seed, "configuration": settings.to_dict(),
               "status": "running", "recording": str(path), "capture": None, "pilot": None, "variants": []}
        baseline_path = None
        baseline = None
        capture_started = started
        interrupted = False
        try:
            if args.pilot:
                if args.baseline is not None:
                    baseline_path = args.baseline.resolve()
                    original_config, baseline = stored_capture(baseline_path)
                    if original_config.to_dict() != settings.to_dict() or baseline["requested_rate"] != 1:
                        raise ValueError("The 1x control must have the same seed and effective scenario.")
                else:
                    baseline_path = recording_name(folder, settings.name, seed, control=True)
                    log(message(language, "capture {rate:g}x", rate=1))
                    baseline = capture_campaign(settings, baseline_path, rate=1)
            capture_started = perf_counter()
            log(message(language, "capture {rate:g}x", rate=args.capture_rate))
            run["capture"] = capture_campaign(settings, path, rate=args.capture_rate)
            pilot = compare_capture_pacing(baseline, run["capture"], stop) if baseline is not None else None
            run["pilot"] = pilot
            continuity = {} if export is not None else None
            if not args.capture_only and (pilot is None or pilot["passed"]):
                run["variants"] = process_capture(path, settings, args, continuity=continuity)
            seal_sqlite(path)
            if (pilot is None or pilot["passed"]) and all(variant["status"] == "completed" for variant in run["variants"]):
                if export is not None:
                    run["series"] = export.append(path, run, continuity)
                    if getattr(args, "compact", False) and (seed, condition) not in args.keep_sqlite:
                        from coastal_fusion.compact_source import write_compact

                        log(message(language, "Saving and verifying compact evidence"))
                        before = perf_counter()
                        run["compact"] = write_compact(path, path.parent / "states.cfc", condition,
                                                       continuity=continuity)
                        run["compact"]["seconds"] = perf_counter() - before
                run["status"] = "completed"
            else:
                run["status"] = "failed"
        except (OSError, RuntimeError, sqlite3.Error, ValueError, KeyboardInterrupt) as error:
            interrupted = isinstance(error, KeyboardInterrupt)
            run.update(status="interrupted" if interrupted else "failed", error=str(error) or type(error).__name__)
            log(display_error(language, error))
            if run["capture"] is None and path.is_file():
                try:
                    run["capture"] = capture_summary(path)
                except (OSError, ValueError, sqlite3.Error, KeyError):
                    pass
        finished = perf_counter()
        if run["pilot"] is not None:
            run["pilot"]["total_seconds_including_control"] = (
                finished - started + (baseline["capture_seconds"] if args.baseline is not None else 0))
        if run["status"] != "completed" and baseline_path is not None and baseline_path.is_file():
            run["control_recording"] = str(baseline_path)
        run["recording"] = str(path) if path.is_file() else None
        run.update(total_seconds=finished - capture_started, **workload_totals(run["variants"]))
        runs.append(run)
        if checkpoint is not None:
            checkpoint(runs)
        if run["status"] == "completed":
            try:
                if baseline_path is not None and args.baseline is None:
                    seal_sqlite(baseline_path)
                    baseline_path.unlink()
                    run["pilot"]["baseline"].pop("path", None)
                if export is not None and (seed, condition) not in args.keep_sqlite:
                    path.unlink()
                    run["recording"] = None
                    run["capture"].pop("path", None)
                    run["sqlite_discarded"] = True
            except (OSError, RuntimeError, sqlite3.Error) as error:
                run["cleanup_error"] = str(error)
                log(display_error(language, error))
            if checkpoint is not None:
                checkpoint(runs)
        if interrupted:
            break
    return runs


def campaign_differences(runs, baseline_policy="available"):
    grouped = defaultdict(list)
    compared_policies = {"available": {"reference"}, "immediate": {"available", "reference"}}[baseline_policy]
    for run in runs:
        completed = [v for v in run["variants"] if v["status"] == "completed"]
        baseline = next((v for v in completed if v["policy"] == baseline_policy), None)
        if baseline is None:
            continue
        for variant in completed:
            if variant["policy"] not in compared_policies:
                continue
            if variant["analysis"]["publications"] != baseline["analysis"]["publications"]:
                raise ValueError("The variants did not use an equal reference and evaluation grid.")
            # Keep the direction of the existing JSON field for earlier consumers.
            first, second = (baseline, variant) if baseline_policy == "available" else (variant, baseline)
            grouped[variant["id"]].append({field: first["analysis"]["mean_gospa"][field] -
                                           second["analysis"]["mean_gospa"][field] for field in GOSPA_FIELDS})
    return {variant: {field: fmean(row[field] for row in rows) for field in GOSPA_FIELDS}
            for variant, rows in grouped.items()}


def batch_plan(args, conditions, summary, seeds, stop):
    from coastal_fusion.campaign_store import campaign_variants

    cycles = sorted(args.cycles)
    return {
        "format": 2,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "configurations": {description["id"]: configuration.to_dict()
                           for configuration, description in conditions},
        "seeds": seeds,
        "stop": stop,
        "variants": [variant.id for variant in campaign_variants(args.group_wait, cycles)],
        "retained": [list(selection) for selection in sorted(args.keep_sqlite)] if args.statistics_only else None,
        "workers": args.workers,
        "options": {"capture_rate": args.capture_rate, "group_wait": args.group_wait,
                    "cycles": cycles, "window": args.window, "compact": args.retention == "compact"},
    }


def verify_batch_environment(plan, provenance):
    from evaluation.launcher import SCIENTIFIC_PACKAGES

    if plan.get("format") != 2:
        raise ValueError("This evaluation tool cannot resume the batch format.")
    original = plan["summary"]["source_build"]

    def dependencies(build):
        return {name.casefold(): value for name, value in build["packages"].items()
                if name.casefold() in SCIENTIFIC_PACKAGES}

    if (original["source_sha256"], original["python"], dependencies(original)) != (
        provenance["source_sha256"], provenance["python"], dependencies(provenance),
    ):
        raise ValueError("Resume with the source build and scientific dependencies recorded for this batch.")


class BatchExportFailure(RuntimeError):
    """The batch was published, but its derived tables or figures were not finalized."""


def export_batch_results(folder, summary):
    from coastal_fusion.batch_statistics import analyze_batch, export_batch

    destination = folder / BATCH_EXPORT_DIRECTORY
    try:
        if not destination.exists():
            result = analyze_batch(folder / "series.csv", folder / "campaign-summary.json")
            export_batch(result, destination)
        if not (destination / "method.json").is_file():
            raise CampaignError("The batch export directory is incomplete: {path}.", path=destination)
        summary["exports"] = BATCH_EXPORT_DIRECTORY
        write_summary(folder / "campaign-summary.json", summary)
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        raise BatchExportFailure(str(error)) from error


def cleanup_batch(batch, language):
    from evaluation.batch_checkpoint import CleanupPending

    try:
        batch.cleanup()
    except CleanupPending as warning:
        print(display_error(language, warning), file=sys.stderr, flush=True)


def evaluate_batch(folder, plan, workers, provenance, started, *, resume=False, language="en"):
    from evaluation import parallel
    from evaluation.batch_checkpoint import BatchCheckpoint
    from evaluation.batch_worker import execute_seed

    batch = BatchCheckpoint(folder)
    if resume:
        plan = batch.load_plan()
        verify_batch_environment(plan, provenance)
    with batch.lock():
        if not resume:
            batch.save_plan(plan)
        published = batch.published()
        if published is not None:
            export_batch_results(folder, published)
            cleanup_batch(batch, language)
            return published

        seeds = plan["seeds"]
        conditions = plan["summary"]["requested_conditions"]
        descriptions = {item["id"]: item for item in plan["summary"]["conditions"]}
        tasks = [(condition, seed) for seed in seeds for condition in conditions]
        retained = {tuple(selection) for selection in (plan["retained"] or ())}

        def keep_task(condition, seed):
            return plan["retained"] is None or (seed, condition) in retained

        stop, variants = plan["stop"], plan["variants"]
        compact = plan["options"].get("compact", False)
        if compact != (plan["summary"].get("retention") == "compact"):
            raise ValueError("Inconsistent batch retention plan.")
        batch.prepare_conditions(conditions)
        completed = batch.completed(tasks, stop, variants, keep_task, compact=compact)
        pending = [task for task in tasks if task not in completed]
        schedule = parallel.worker_plan(len(pending), plan["workers"] if workers is None else workers)
        execution = folder / "batch-execution.json"
        attempts = json.loads(execution.read_text(encoding="utf-8"))["attempts"] if execution.is_file() else []
        prior_elapsed = sum(row["elapsed_seconds"] for row in attempts)
        attempt = {
            **schedule,
            "started_utc": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "completed_before": len(completed),
            "verified": len(completed),
            "errors": {},
        }
        attempts.append(attempt)
        displayed_errors = {}

        def persist_execution():
            attempt["elapsed_seconds"] = perf_counter() - started
            write_summary(execution, {"attempts": attempts})

        def on_result(job, result):
            condition, seed = job["condition"], job["seed"]
            key = f"{condition}:{seed}"
            if result["status"] == "completed":
                verified = batch.completed_run(condition, seed, stop, variants, keep_task, compact=compact)
                if verified is not None:
                    completed[condition, seed] = verified
                    attempt["verified"] = len(completed)
                    print(message(language, "Verified {n}/{total} · {condition} · seed {seed}",
                                  n=len(completed), total=len(tasks), condition=condition, seed=seed),
                          file=sys.stderr, flush=True)
                else:
                    attempt["errors"][key] = "Incomplete or invalid seed checkpoint."
            else:
                attempt["errors"][key] = result.get("error", result["status"])
                if "display_error" in result:
                    displayed_errors[key] = result["display_error"]
            persist_execution()

        jobs = [
            {"folder": str(folder), "seed": seed, "condition": condition, "stop": stop,
             "variants": variants, "retain": keep_task(condition, seed), "options": plan["options"],
             "configuration": plan["configurations"][condition], "condition_parameters": descriptions[condition],
             "language": language}
            for condition, seed in pending
        ]
        persist_execution()
        if jobs:
            print(message(language, "Batch · {pending} pending condition/seed combination(s) · {workers} initial worker(s)",
                          pending=len(pending), workers=schedule["initial_workers"]),
                  file=sys.stderr, flush=True)
            try:
                stop_file = os.environ.get("COASTAL_FUSION_PAUSE_FILE")
                options = {"stop_requested": Path(stop_file).is_file} if stop_file else {}
                attempt.update(parallel.run_jobs(jobs, execute_seed, schedule, on_result, **options))
            except BaseException as error:
                attempt.update(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed")
                persist_execution()
                raise
        if len(completed) != len(tasks):
            attempt["status"] = "incomplete"
            persist_execution()
            details = []
            for key, reason in sorted(attempt["errors"].items()):
                condition, seed = key.split(":")
                details.append(message(language, "{condition} / seed {seed} · {detail}",
                                       condition=condition, seed=seed,
                                       detail=displayed_errors.get(key, message(language, reason))))
            raise CampaignError(
                '{verified}/{total} condition/seed combinations verified. Use --resume-batch "{folder}" to continue. {details}',
                verified=len(completed), total=len(tasks), folder=folder, details=" ".join(details),
            )

        runs_by_condition = {
            condition: [completed[condition, seed] for seed in seeds] for condition in conditions
        }
        runs = [run for condition_runs in runs_by_condition.values() for run in condition_runs]
        attempt["status"] = "completed"
        persist_execution()
        summary = {
            **plan["summary"],
            "status": "completed", "passed": True, "wall_seconds": prior_elapsed + perf_counter() - started,
            "capture_rate": plan["options"]["capture_rate"],
            "cycle_periods_s": plan["options"]["cycles"],
            "group_wait_s": plan["options"]["group_wait"],
            "evaluation_windows": plan["options"]["window"],
            "parallel": attempt,
            "execution_metadata": execution.name,
        }
        for field, policy in (("mean_paired_gospa_differences", "available"),
                              ("mean_paired_gospa_differences_from_immediate", "immediate")):
            if len(conditions) == 1:
                summary[field] = campaign_differences(runs, policy)
            else:
                summary[f"{field}_by_condition"] = {
                    condition: campaign_differences(condition_runs, policy)
                    for condition, condition_runs in runs_by_condition.items()
                }
        completed_summary = batch.publish(runs, summary, keep_task)
        export_batch_results(folder, completed_summary)
        persist_execution()
        completed_summary.update(parallel=attempt, wall_seconds=prior_elapsed + perf_counter() - started)
        write_summary(folder / "campaign-summary.json", completed_summary)
        cleanup_batch(batch, language)
        return completed_summary


def preview_plan(args, plan, configuration):
    """Keep dry runs separate from batch execution, including a resume preview."""
    if args.check_workers:
        from evaluation.launcher import check_workers
        plan["worker_check"] = check_workers(configuration)
    text = json.dumps(plan, ensure_ascii=args.plan_file is None, indent=2, allow_nan=False)
    if args.plan_file is not None:
        with args.plan_file.open("x", encoding="utf-8") as file:
            file.write(text + "\n")
    else:
        print(text)
    return 0


def main(argv=None):
    args = parse_arguments(argv)
    language = args.language
    try:
        if not args.describe_condition:
            configure_runtime()
        started = perf_counter()
        export = None
        summary_path = None
        summary = {"coastal_fusion": coastal_fusion.__version__, "python": sys.version.split()[0],
                   "stone_soup": version("stonesoup"), "publication_period_s": 1.0, "cycle_phase_s": 0.0,
                   "continuity_basis": "GOSPA same-time positional matches within the cutoff",
                   "aoi_basis": "Mean age over confirmed tracks with the attribute at the publication; availability is separate"}
        if not args.describe_condition or args.check_workers or args.resume_batch or getattr(sys, "frozen", False):
            from evaluation.launcher import provenance
            summary["source_build"] = provenance(SOURCE)
        if args.resume_batch is not None:
            if args.describe_condition:
                from evaluation.batch_checkpoint import BatchCheckpoint
                saved = BatchCheckpoint(args.resume_batch).load_plan()
                verify_batch_environment(saved, summary["source_build"])
                preview = {**saved["summary"], "variants": saved["variants"], "duration_s": saved["stop"],
                           "workers": args.workers or saved["workers"], **saved["options"]}
                return preview_plan(args, preview, next(iter(saved["configurations"].values())))
            result = evaluate_batch(args.resume_batch.resolve(), None, args.workers,
                                    summary["source_build"], started, resume=True, language=language)
            print(message(language, "Batch completed · {count} condition/seed combinations verified.",
                          count=len(result["runs"])),
                  file=sys.stderr)
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0
        if args.resume is not None:
            path = args.resume.resolve()
            config, capture = stored_capture(path)
            variants = process_capture(path, config, args)
            seal_sqlite(path)
            runs = [{"seed": config.seed, "status": "completed" if all(row["status"] == "completed" for row in variants)
                     else "failed", "recording": str(path), "capture": capture, "pilot": None,
                     "variants": variants, **workload_totals(variants)}]
        else:
            config = replace(ScenarioConfig.load_scenario(args.scenario), fusion_start=0, fusion_period=1, truth_step=1,
                             metrics=MetricConfig(), interactive=False, temporal_mode="reference",
                             cycle_interval=1, data_group_wait=None)
            seeds = [config.seed] if args.seeds is None else args.seeds
            conditions = configure_conditions(config, args)
            descriptions = [description for _, description in conditions]
            condition_ids = [description["id"] for description in descriptions]
            args.keep_sqlite.extend((seed, name) for seed in args.keep_sqlite_seed for name in condition_ids)
            if len(set(args.keep_sqlite)) != len(args.keep_sqlite):
                raise ValueError("SQLite selections must be distinct.")
            selected = set(seeds)
            if any(seed not in selected or name not in condition_ids for seed, name in args.keep_sqlite):
                raise CampaignError("SQLite selections must match a requested condition and seed.")
            stop = capture_stop(config)
            if any(end > stop for _, end in args.window):
                raise CampaignError("An evaluation window is outside the common grid (0 to {stop:g} s).", stop=stop)
            summary.update(scenario=str(args.scenario.resolve()), scenario_name=config.name,
                           scenario_sha256=sha256(args.scenario.read_bytes()).hexdigest(),
                           conditions=descriptions, requested_conditions=condition_ids,
                           requested_seeds=sorted(seeds), statistics_only=args.retention == "series",
                           retention=args.retention, keep_sqlite=args.keep_sqlite,
                           gospa={"p": config.metrics.p, "c_m": config.metrics.cutoff, "alpha": 2})
            if len(descriptions) == 1:
                condition = descriptions[0]
                control = {key: condition[key] for key in ("control", "factor", "offset_s", "fields")}
                summary.update(condition=condition, control=control if condition["control"] else None)
            if args.describe_condition:
                from coastal_fusion.campaign_store import campaign_variants

                cycles = sorted(args.cycles)
                variants = sorted(campaign_variants(args.group_wait, cycles),
                                  key=lambda row: variant_sort_key(row.policy, row.cycle_period, row.id))
                preview = {**summary, "duration_s": stop, "group_wait_s": args.group_wait,
                           "cycle_periods_s": cycles, "capture_rate": args.capture_rate, "workers": args.workers,
                           "variants": [asdict(variant) for variant in variants]}
                return preview_plan(args, preview, conditions[0][0].to_dict())
            folder = new_recording_folder(args)
            if not args.pilot and not args.capture_only:
                result = evaluate_batch(folder, batch_plan(args, conditions, summary, sorted(seeds), stop), args.workers,
                                        summary["source_build"], started, language=language)
                print(message(language, "Batch completed · {count} condition/seed combinations verified.",
                              count=len(result["runs"])),
                      file=sys.stderr)
                print(json.dumps(result, indent=2, allow_nan=False))
                return 0
            summary_path = folder / "campaign-summary.json"
            if args.statistics_only:
                export = BatchSeries(folder / "series.csv")

            def checkpoint(progress):
                # The verified series and its matching configuration must
                # survive before the corresponding owned capture is removed.
                data = {**summary, "series": export.summary(), "runs": progress, "status": "running",
                        "passed": False, "wall_seconds": perf_counter() - started}
                write_summary(summary_path, data)

            runs = run_campaign(args, config, folder, condition["id"], export=export,
                                checkpoint=checkpoint if export is not None else None)
        passed = len(runs) == (1 if args.resume is not None else len(seeds)) and all(
            run["status"] == "completed" and not run.get("cleanup_error") for run in runs)
        if export is not None:
            export.verify()
            summary["series"] = export.summary()
        else:
            summary["mean_paired_gospa_differences"] = campaign_differences(runs)
            summary["mean_paired_gospa_differences_from_immediate"] = campaign_differences(runs, "immediate")
        summary.update(gospa={"p": config.metrics.p, "c_m": config.metrics.cutoff, "alpha": 2},
                       status="completed" if passed else "failed", passed=passed, wall_seconds=perf_counter() - started,
                       runs=runs)
        serialized = json.dumps(summary, indent=2, allow_nan=False)
        if summary_path is not None:
            write_summary(summary_path, summary)
        print(serialized)
        return 0 if passed else 1
    except KeyboardInterrupt:
        print(message(language, "Evaluation interrupted. Use --resume-batch with the same batch directory to continue a full batch."),
              file=sys.stderr)
        return 130
    except BatchExportFailure as error:
        print(message(language, "Batch published. Export failed. Use --resume-batch to retry. {error}",
                      error=display_error(language, error.__cause__)), file=sys.stderr)
        return 1
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(message(language, "Evaluation failed: {error}", error=display_error(language, error)),
              file=sys.stderr)
        return 1


def write_summary(path, content):
    from evaluation.batch_checkpoint import _write_json
    _write_json(path, content)


if __name__ == "__main__":
    raise SystemExit(main())
