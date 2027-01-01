"""Repeat and compare verified TCP scenarios, preserving their source files.

Use --reference with the output directory from compare_tcp_science.py.
The default mode checks the input files and prints a plan. --run starts local
TCP simulations in a new directory and compares complete SQLite captures,
offline results, and any seed checks included in the reference.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]


def digest_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest_value(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def exact_equal(first, second):
    return digest_value(first) == digest_value(second)


def without_capture_identity(frame):
    """Remove only execution UUIDs; preserve local time and every numerical field."""
    value = deepcopy(frame)
    value.pop("execution_id", None)
    for point in value.get("truth", ()):
        point.pop("execution_id", None)
    return value


def without_report_wall_metadata(report):
    """Keep observed UTC/local times, received/incorporated times and raw text."""
    value = deepcopy(report)
    value.pop("execution_id", None)
    value.pop("received_wall_at", None)
    return value


def scientific_result(result):
    """Full offline result with a short, explicit non-scientific identity whitelist.

    No track IDs, configuration/defaults, versions, numerical values, status,
    decisions, message text or event fields are renamed, rounded or discarded.
    """
    value = deepcopy(result)
    value.pop("run_id", None)
    value.pop("wall_duration", None)
    value["snapshots"] = [without_capture_identity(frame) for frame in value["snapshots"]]
    value["reports"] = [without_report_wall_metadata(report) for report in value["reports"]]
    return value


def first_differences(first, second, path="", limit=12):
    """Describe exact differences, never coerce a failed comparison to equality."""
    rows = []

    def walk(left, right, location):
        if len(rows) >= limit:
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left)|set(right)):
                if key not in left or key not in right:
                    rows.append({"path": location+"/"+key, "reason": "missing_key",
                                 "in_reference": key in left, "in_current": key in right})
                else:
                    walk(left[key], right[key], location+"/"+key)
                if len(rows) >= limit:
                    break
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                rows.append({"path": location, "reason": "length", "reference": len(left), "current": len(right)})
            for index, (a, b) in enumerate(zip(left, right)):
                walk(a, b, location+f"/{index}")
                if len(rows) >= limit:
                    break
        elif not exact_equal(left, right):
            rows.append({"path": location, "reason": "value", "reference": left, "current": right})
    walk(first, second, path)
    return rows


def input_path(folder, name):
    path = (folder / name).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError(f"Expected a file inside the reference directory: {name}")
    return path


def plan(folder):
    manifest = input_path(folder, "verification.json")
    verification = json.loads(manifest.read_text(encoding="utf-8"))
    references = []
    if not verification["references"]:
        raise ValueError("No reference cases found.")
    for row in verification["references"]:
        if row.get("all_checks_passed") is not True:
            raise ValueError("A verified TCP recording is required for every case.")
        for kind in ("recording", "result"):
            path = input_path(folder, row[kind + "_path"])
            if digest_file(path) != row[kind + "_sha256"]:
                raise ValueError(f"Reference differs from its manifest: {path.name}")
            if kind == "recording":
                require_closed_capture(path)
        references.append({key: row[key] for key in ("case", "recording_path", "recording_sha256",
            "result_path", "result_sha256", "recorded_until", "reports", "tcp_total_snapshots")})
    return {"status": "not_executed", "prepared_utc": datetime.now(timezone.utc).isoformat(),
            "references": references, "verification_sha256": digest_file(manifest),
            "seed_checks": "seeds" in verification,
            "comparison_scope": ["Offline scientific results including configuration and versions",
                "Raw SAPIENT bytes and FIFO order per source and direction",
                "Logical reports, final decisions and publications including the post-run tail",
                "Session clocks, UTC observation times, reference points and evaluation metrics",
                "Scientific events including lifecycle changes"],
            "excluded_only": ["Generated run, session and execution IDs",
                "Wall duration and real receipt metadata", "Cross-source arrival interleaving",
                "Connection events with OS metadata, reported separately"]}


def require_closed_capture(path):
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("A nonempty WAL prevents safe immutable comparison of this capture.")


def read_capture(path):
    """Read a closed capture without SQLite writing SHM or replaying a WAL."""
    require_closed_capture(path)
    connection = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro&immutable=1", uri=True)
    try:
        metadata = {key: json.loads(value) for key, value in connection.execute("SELECT key,data FROM metadata")}
        snapshots = []
        for timestamp, raw, reference, metric in connection.execute(
                "SELECT s.time,s.data,e.truth,e.metrics FROM snapshots s LEFT JOIN evaluations e ON s.time=e.time ORDER BY s.id"):
            frame = json.loads(raw)
            if reference is not None:
                frame["truth"], frame["metrics"] = json.loads(reference), json.loads(metric)
            snapshots.append(frame)
        reports = [json.loads(raw) for (raw,) in connection.execute("SELECT data FROM reports ORDER BY id")]
        executions = [json.loads(raw) for (raw,) in connection.execute("SELECT data FROM executions ORDER BY number")]
        frames = [{"source_id": source, "content": content, "received_at": received,
                   "direction": direction, "payload_hex": bytes(payload).hex(), "execution_id": execution}
                  for source, content, received, direction, payload, execution in connection.execute(
                      "SELECT source_id,content,received_at,direction,payload,execution_id FROM frames ORDER BY id")]
        events = [json.loads(raw) for (raw,) in connection.execute("SELECT data FROM events ORDER BY id")]
        return dict(metadata=metadata, snapshots=snapshots, reports=reports, executions=executions, frames=frames, events=events)
    finally:
        connection.close()


def validate_capture(capture, until):
    from datetime import timedelta
    if len(capture["executions"]) != 1:
        raise ValueError("Expected one isolated execution; no multi-execution mapping is normalized away.")
    execution = capture["executions"][0]
    if execution["session_offset"] != 0 or execution["number"] != 1 or execution["local_end"] != until:
        raise ValueError("The comparison requires identical first-execution zero-offset mapping and stop time.")
    identifier = execution["id"]
    epoch = datetime.fromisoformat(execution["configuration"]["epoch"].replace("Z", "+00:00"))
    for frame in capture["snapshots"]:
        if frame["execution_id"] != identifier:
            raise ValueError("Snapshot execution identity is inconsistent.")
        if frame["time"] <= until:
            if frame["local_time"] != frame["time"]:
                raise ValueError("Local/session publication times differ inside the reference execution.")
        elif frame["local_time"] is not None or frame["truth"] or frame["metrics"]["gospa"] is not None:
            raise ValueError("The post-run tail incorrectly has private reference, GOSPA or producer-local time.")
        if any(point["time"] != frame["time"] or point["execution_id"] != identifier for point in frame["truth"]):
            raise ValueError("Reference time or execution differs from its publication.")
    for row in capture["reports"]:
        if row["execution_id"] != identifier or row["observed_local_at"] != row["observed_at"]:
            raise ValueError("Original local observation time was changed.")
        if datetime.fromisoformat(row["observed_utc"]) != epoch+timedelta(seconds=row["observed_at"]):
            raise ValueError("Original observation UTC was changed.")
    if any(frame["execution_id"] != identifier for frame in capture["frames"]):
        raise ValueError("A raw frame belongs to an unexpected execution.")


def matching_reports(capture):
    rows = [without_report_wall_metadata(row) for row in capture["reports"]]
    keys = [(row["source_id"], row["report_id"]) for row in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("Unexpected duplicate logical report key in comparison input.")
    return sorted(rows, key=lambda row: (row["source_id"], row["report_id"]))


def wire_content(capture):
    rows = [{key: value for key, value in row.items() if key != "execution_id"} for row in capture["frames"]]
    fifo = defaultdict(list)
    for row in rows:
        fifo[(row["source_id"], row["direction"])].append(row)
    grouped = [{"source_id": source, "direction": direction, "frames": fifo[(source, direction)]}
               for source, direction in sorted(fifo)]
    multiset = sorted(rows, key=lambda row: (row["source_id"], row["direction"], row["received_at"], row["content"], row["payload_hex"]))
    return multiset, grouped


def event_content(capture):
    scientific, technical = [], []
    for event in capture["events"]:
        if event.get("kind") not in {"source_connection_open", "source_connected", "source_disconnected"} and event.get("event") != "connection":
            value = deepcopy(event)
            for field in ("execution_id", "session_id", "surveillance_session_id"):
                value.pop(field, None)
            for point in value.get("truth", ()):
                point.pop("execution_id", None)
            scientific.append(value)
        else:
            technical.append(event)
    # Simultaneous independent source receipt interleaving is not a scientific
    # ordering. Match whole unchanged event dictionaries without dropping fields.
    scientific.sort(key=lambda row: json.dumps(row, sort_keys=True, separators=(",", ":")))
    inventory = defaultdict(int)
    for event in technical:
        inventory[str(event.get("kind", event.get("event", "unknown")))] += 1
    return scientific, dict(inventory), technical


def compare_capture(base, current):
    base_wire, base_fifo = wire_content(base)
    new_wire, new_fifo = wire_content(current)
    base_events, base_technical, base_technical_rows = event_content(base)
    new_events, new_technical, new_technical_rows = event_content(current)
    comparisons = {
        "execution_configuration_exact": (base["executions"][0]["configuration"], current["executions"][0]["configuration"]),
        "all_logical_report_fields_exact": (matching_reports(base), matching_reports(current)),
        "all_published_snapshots_including_tail_exact": ([without_capture_identity(row) for row in base["snapshots"]],
                                                       [without_capture_identity(row) for row in current["snapshots"]]),
        "complete_raw_frame_multiset_exact": (base_wire, new_wire),
        "per_source_tcp_fifo_exact": (base_fifo, new_fifo),
        "scientific_events_exact": (base_events, new_events),
    }
    checks = {name: exact_equal(first, second) for name, (first, second) in comparisons.items()}
    differences = {name: first_differences(first, second) for name, (first, second) in comparisons.items() if not checks[name]}
    return dict(checks=checks, differences=differences, passed=all(checks.values()),
                technical_events=dict(reference_inventory=base_technical, current_inventory=new_technical,
                    exact_raw_rows_equal=base_technical_rows == new_technical_rows,
                    note="Retained separately; OS connection metadata is not normalized into scientific equality."))


def read_result(folder, row):
    return json.loads(input_path(folder, row["result_path"]).read_text(encoding="utf-8"))


def compare_case(reference, before, current, after):
    if before["recorded_until"] != after["recorded_until"]:
        raise ValueError("Reference and current recording have different end times.")
    base = read_capture(input_path(reference, before["recording_path"]))
    replay = read_capture(input_path(current, after["recording_path"]))
    validate_capture(base, before["recorded_until"])
    validate_capture(replay, after["recorded_until"])
    result = compare_capture(base, replay)
    first, second = scientific_result(read_result(reference, before)), scientific_result(read_result(current, after))
    key = "offline_scientific_result_exact"
    result["checks"][key] = exact_equal(first, second)
    if not result["checks"][key]:
        result["differences"][key] = first_differences(first, second)
        result["passed"] = False
    result.update(case=before["case"], reference_recording=before["recording_path"],
                  current_recording=after["recording_path"], reference_reports=len(base["reports"]),
                  current_reports=len(replay["reports"]), reference_publications=len(base["snapshots"]),
                  current_publications=len(replay["snapshots"]))
    return result


def compare(reference, output, input_plan):
    sys.path.insert(0, str(ROOT))
    from coastal_fusion.config import ScenarioConfig
    from scripts.compare_tcp_science import verify

    configurations = []
    for row in input_plan["references"]:
        raw_config = read_result(reference, row)["configuration"]
        config = ScenarioConfig.from_dict(raw_config)
        if not exact_equal(config.to_dict(), raw_config):
            raise ValueError("Configuration fields changed while loading " + row["case"])
        configurations.append(config)

    current = output / "current"
    verification = verify(current, configurations, skip_seeds=not input_plan["seed_checks"])
    cases = [compare_case(reference, before, current, after)
             for before, after in zip(input_plan["references"], verification["references"], strict=True)]
    checks = dict(recordings_exact=all(row["passed"] for row in cases))
    if input_plan["seed_checks"]:
        baseline = json.loads((reference / "verification.json").read_text(encoding="utf-8"))
        checks["seed_checks_exact"] = exact_equal(baseline["seeds"], verification["seeds"])
    return dict(references=cases, checks=checks, passed=all(checks.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True, help="Verified TCP results directory")
    parser.add_argument("--output", type=Path, default=ROOT / "build/recording-check",
                        help="New directory for the repeated run and comparison")
    parser.add_argument("--run", action="store_true", help="Repeat the cases and write the comparison")
    args = parser.parse_args(argv)
    reference = args.reference.resolve()
    output = args.output.resolve()
    if output.is_relative_to(reference):
        parser.error("Choose an output directory outside the reference folder.")
    input_plan = plan(reference)
    if not args.run:
        print(json.dumps(input_plan, ensure_ascii=False, indent=2))
        return 0
    output.mkdir(parents=True, exist_ok=False)
    report = dict(input_plan, status="running")
    destination = output / "verification.json"
    try:
        report.update(compare(reference, output, input_plan))
        report["status"] = "passed" if report["passed"] else "differences_found"
        updated = plan(reference)
        report["inputs_unchanged"] = updated["verification_sha256"] == input_plan["verification_sha256"]
        if not report["inputs_unchanged"]:
            report.update(status="inputs_changed", passed=False)
    except Exception as error:
        report.update(status="failed", passed=False, error=str(error))
        print(error, file=sys.stderr)
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(dict(status=report["status"], passed=report["passed"], report=str(destination)), indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
