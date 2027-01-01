"""Compare local TCP recordings with finite offline scenarios.

Pass one or more scenario JSON files. The new output directory contains
verification.json, the numerical results and, unless --offline-only was used,
the SQLite recordings for compare_recording_science.py.
"""
from copy import deepcopy
from dataclasses import asdict
import argparse
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.engine import run_experiment
from coastal_fusion.reception import ReceptionService
from coastal_fusion.recording import RecordingReader
from coastal_fusion.simulator import SimulatorService


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


EXECUTION_FIELDS = ("execution_id", "observed_local_at", "observed_utc", "received_wall_at")


def scientific_source_hashes():
    names = ("config.py", "domain.py", "engine.py", "tracking.py", "evaluation.py", "protocol.py",
             "simulation.py", "fusion_cycle.py", "reception.py", "simulator.py", "simulation_evaluation.py",
             "recording.py", "session_protocol.py", "ais_schedule.py")
    paths = [ROOT / "coastal_fusion" / name for name in names]
    paths.extend((ROOT / "sapient_msg").rglob("*.py"))
    return {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(paths)}


def _remove_metadata(row, fields, allow_execution_metadata=False):
    for name in fields:
        if name in row:
            if not allow_execution_metadata and row[name] is not None:
                raise ValueError(f"Unexpected nonempty standalone metadata: {name}={row[name]!r}")
            row.pop(name)


def normalize_snapshot(frame, allow_execution_metadata=False):
    """No time, state, covariance, metric or floating point value is rounded."""
    frame = json.loads(json.dumps(frame, allow_nan=False))
    _remove_metadata(frame, ("execution_id", "local_time"), allow_execution_metadata)
    for truth in frame["truth"]:
        _remove_metadata(truth, ("execution_id",), allow_execution_metadata)
    return frame


def normalize_report(record, allow_execution_metadata=False):
    record = json.loads(json.dumps(record, allow_nan=False))
    _remove_metadata(record, EXECUTION_FIELDS, allow_execution_metadata)
    return record


def validate_first_execution_metadata(frames, reports, marker, config):
    """The reference case is an isolated first run, with a verified zero offset."""
    if marker["session_offset"] != 0 or marker["number"] != 1:
        raise ValueError("Scientific reference requires an isolated first execution with zero session offset.")
    identifier = marker["id"]
    for frame in frames:
        if frame.execution_id != identifier:
            raise ValueError("Snapshot local/session clock mapping is inconsistent.")
        end = marker.get("session_end")
        if end is not None and frame.time > end:
            # Surveillance coasting after a producer ends has session time but
            # no running producer-local clock or private evaluation reference.
            if frame.local_time is not None or frame.truth or frame.metrics.gospa is not None:
                raise ValueError("Post-run coasting is incorrectly presented as an evaluated execution.")
        elif frame.local_time != frame.time:
            raise ValueError("Snapshot local/session clock mapping is inconsistent.")
        if any(point.execution_id != identifier or point.time != frame.time for point in frame.truth):
            raise ValueError("A reference point belongs to a different execution or time.")
    for report in reports:
        if report.execution_id != identifier or report.observed_local_at != report.observed_at:
            raise ValueError("Report local/session clock mapping is inconsistent.")
        expected_utc = config.epoch_datetime+timedelta(seconds=report.observed_local_at)
        if datetime.fromisoformat(report.observed_utc) != expected_utc:
            raise ValueError("The original UTC observation timestamp was not preserved.")
        if report.received_wall_at is None or not math.isfinite(report.received_wall_at) or report.received_wall_at <= 0:
            raise ValueError("The real receipt instant was not retained.")
    return True


def verify_references(output, configurations, *, offline_only=False):
    evidence = []
    for index, config in enumerate(configurations, start=1):
        case = f"case-{index:04d}"
        expected = run_experiment(config)
        result_path = output / (case + "-result.json")
        result_path.write_text(json.dumps(expected.to_dict(), allow_nan=False), encoding="utf-8")
        until = config.duration if config.recorded_until is None else config.recorded_until
        record = dict(case=case, name=config.name, fingerprint=expected.semantic_fingerprint(),
                      result_path=result_path.name, result_sha256=file_digest(result_path),
                      reports=len(expected.reports), snapshots=len(expected.snapshots),
                      configured_duration=config.duration, recorded_until=until)
        if offline_only:
            record["tcp_not_run"] = True
            evidence.append(record)
            continue
        receiver = ReceptionService(recording_path=output / case, test_mode=True)
        receiver.activate(port=0)
        simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0)
        try:
            simulator.start(background=False)
            simulator.step_to(until)
            simulator.stop()
            recording_path = receiver.last_recording_path
            receiver.close_session()
            with RecordingReader(recording_path) as reader:
                actual = [reader.snapshot(index) for index in range(reader.snapshot_count)]
                stored_reports = reader.reports(limit=reader.report_count)
                received = reader.reports_at(until, limit=reader.report_count)
                markers = reader.executions()
                wire = dict(reader.connection.execute("SELECT content,COUNT(*) FROM frames WHERE direction='source_to_receiver' GROUP BY content").fetchall())
            if len(markers) != 1:
                raise ValueError("Scientific reference recording contains more than one execution.")
            # Keep post-run coasting separate from the finite experiment.
            in_reference_window = [frame for frame in actual if frame.time <= until]
            after_reference_window = [frame for frame in actual if frame.time > until]
            checks = {
                "execution_metadata_valid": validate_first_execution_metadata(actual, stored_reports, markers[0], config),
                "tcp_snapshots_exact": [normalize_snapshot(asdict(frame), True) for frame in in_reference_window] ==
                    [normalize_snapshot(asdict(frame)) for frame in expected.snapshots],
                "post_run_coasting_has_no_private_reference": all(not frame.truth and frame.metrics.gospa is None for frame in after_reference_window)}
            (output / (case+"-tcp-snapshots.json")).write_text(json.dumps([asdict(frame) for frame in actual], allow_nan=False), encoding="utf-8")
            public_fields = ("report_id", "source_id", "kind", "observed_at", "sent_at", "received_at", "values",
                             "identity", "classification", "payload_bytes", "message_text")
            decision_fields = ("report_id", "status", "association", "track_number", "incorporated_at", "decision_at", "reason")
            def extract(rows, fields):
                return sorted(({key: row[key] for key in fields} for row in rows), key=lambda row: (row["report_id"], row.get("source_id", "")))
            tcp_reports = [normalize_report(asdict(row), True) for row in received]
            offline_reports = [normalize_report(asdict(row)) for row in expected.reports]
            checks["tcp_public_products_exact"] = extract(tcp_reports, public_fields) == extract(offline_reports, public_fields)
            checks["tcp_association_decisions_exact"] = extract(tcp_reports, decision_fields) == extract(offline_reports, decision_fields)
            record.update(all_checks_passed=all(checks.values()), checks=checks, wire_source_frames=wire,
                recording_path=recording_path.relative_to(output).as_posix(),
                recording_sha256=file_digest(recording_path), execution=markers[0],
                tcp_total_snapshots=len(actual), tcp_reference_window_snapshots=len(in_reference_window),
                decision_cutoff=until,
                later_decisions=[dict(report_id=report.report_id, decision_at=report.decision_at,
                    status=report.status, track_number=report.track_number) for report in stored_reports
                    if report.decision_at is not None and report.decision_at > until],
                post_run_coasting_snapshots=[dict(time=frame.time, local_time=frame.local_time,
                    has_reference=bool(frame.truth), gospa=frame.metrics.gospa) for frame in after_reference_window],
                comparison_window=dict(start=0, end=until, reason="Report decisions are compared at the recording cutoff. Later decisions and publications are retained separately."),
                tcp_normalization="Validated execution identity/local-origin/real-receipt metadata only; first run offset is exactly zero. No floating point value is rounded.")
            evidence.append(record)
            (output / (case+"-comparison.json")).write_text(json.dumps(record, indent=2)+"\n", encoding="utf-8")
            if not all(checks.values()):
                raise AssertionError(f"TCP comparison failed for {case}: {checks}")
        finally:
            simulator.stop()
            receiver.stop()
    return evidence


def verify_seeds():
    evidence = []
    fixed_reference = ScenarioConfig()
    fixed_reference.vessels[0].initial_state = [1250., -3., 600., 2.]
    fixed_reference.sensors[0].east = 100.
    for name, original in (("default", ScenarioConfig()), ("fixed_reference_layout", fixed_reference)):
        original.duration, original.recorded_until = 12, None
        fixed_layout = (asdict(original)["vessels"], asdict(original)["sensors"])
        first, repeated = run_experiment(original), run_experiment(deepcopy(original))
        changed = deepcopy(original)
        changed.seed += 1
        other = run_experiment(changed)
        first_values, other_values = [row.values for row in first.reports], [row.values for row in other.reports]
        checks = dict(same_seed_identical=first.semantic_fingerprint() == repeated.semantic_fingerprint(),
            different_seed_changes_products=first_values != other_values,
            deterministic_truth_unchanged=[frame.truth for frame in first.snapshots] == [frame.truth for frame in other.snapshots],
            fixed_layout_unchanged=fixed_layout == (asdict(changed)["vessels"], asdict(changed)["sensors"]))
        evidence.append(dict(case=name, seeds=[original.seed, changed.seed], duration=12,
            report_count=len(first.reports), differing_measurements=sum(a != b for a,b in zip(first_values, other_values)),
            same_seed_fingerprint=first.semantic_fingerprint(), changed_seed_fingerprint=other.semantic_fingerprint(),
            product_values_sha256=[digest(first_values), digest(other_values)], checks=checks))
        if not all(checks.values()):
            raise AssertionError(f"Seed comparison failed for {name}: {checks}")
    silent = ScenarioConfig(duration=6)
    for vessel in silent.vessels:
        vessel.radar_enabled = vessel.ais_enabled = vessel.eoir_enabled = False
    first = run_experiment(silent)
    silent.seed += 1
    second = run_experiment(silent)
    checks = dict(no_observable_products=first.reports == second.reports == [], deterministic_snapshots_identical=first.snapshots == second.snapshots)
    evidence.append(dict(case="deterministic_motion_no_observable_sensor_products", seeds=[42, 43], checks=checks,
        same_seed_fingerprint=first.semantic_fingerprint(), changed_seed_fingerprint=second.semantic_fingerprint()))
    if not all(checks.values()):
        raise AssertionError(f"Unexpected observations or motion in the silent scenario: {checks}")
    return evidence


def verify(output, configurations, *, offline_only=False, skip_seeds=False):
    if not configurations:
        raise ValueError("At least one scenario is required.")
    output.mkdir(parents=True, exist_ok=False)
    source_before = scientific_source_hashes()
    record = dict(references=verify_references(output, configurations, offline_only=offline_only))
    if not skip_seeds:
        record["seeds"] = verify_seeds()
    if source_before != scientific_source_hashes():
        raise RuntimeError("Scientific source changed while the verification was running.")
    record["scientific_source_sha256"] = source_before
    destination = output / "verification.json"
    destination.write_text(json.dumps(record, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenarios", type=Path, nargs="+", help="Scenario JSON files")
    parser.add_argument("--output", type=Path, default=ROOT / "build/tcp-reference", help="New directory for results")
    parser.add_argument("--offline-only", action="store_true", help="Omit TCP recordings and TCP comparisons")
    parser.add_argument("--skip-seeds", action="store_true", help="Omit the independent seed checks")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    verify(output, [ScenarioConfig.load(path) for path in args.scenarios],
           offline_only=args.offline_only, skip_seeds=args.skip_seeds)
    print(output / "verification.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
