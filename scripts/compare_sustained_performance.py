"""Plan, then explicitly run four sequential matched desktop measurements.

Without --run this only prints the commands. Use an explicit reference source
tree and keep both trees unchanged during the four measurements. Each run
uses the visible Qt window for 300 seconds. Allow twenty minutes plus setup,
with no simultaneous tests or builds.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "scripts" / "profile_sustained.py"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan(output, baseline, baseline_label="reference", candidate_label="current"):
    runs = []
    for rate in (1, 10):
        for label, source in ((baseline_label, baseline), (candidate_label, ROOT)):
            destination = output / f"{label}-rate{rate}-300s"
            arguments = [sys.executable, "-B", str(DRIVER), "--source-root", str(source),
                         "--seconds", "300", "--rate", str(rate), "--visible", "--output", str(destination)]
            runs.append({"version": label, "rate": rate, "source": str(source),
                         "output": str(destination), "arguments": arguments,
                         "command": subprocess.list2cmdline(arguments)})
    return {"created_utc": datetime.now(timezone.utc).isoformat(),
            "status": "not_executed", "seconds_per_run": 300,
            "driver_sha256": sha256(DRIVER),
            "probe_sha256": sha256(ROOT / "coastal_fusion" / "resource_diagnostics.py"),
            "method": "Four sequential measurements of the visible Qt window running from source.",
            "runs": runs}


def extract(summary):
    measurement = summary["measurement_result"]
    first = next(row for row in summary["boundaries"] if row["label"] == "measurement_start")
    last = next(row for row in summary["boundaries"] if row["label"] == "measurement_end_paused")
    return {"status": summary["status"], "achieved_rate": measurement["achieved_rate"],
            "wall_seconds": measurement["wall_seconds"], "simulated_seconds": measurement["simulated_seconds"],
            "cpu_percent_machine": measurement["cpu_percent_machine"],
            "cpu_percent_one_core": measurement["cpu_percent_one_core"],
            "rss_start_mib": first["process"]["rss_bytes"] / 1048576,
            "rss_end_mib": last["process"]["rss_bytes"] / 1048576,
            "rss_peak_sampled_mib": measurement["rss_max_sampled_bytes"] / 1048576,
            "gui_heartbeat": measurement["event_loop_ticks"],
            "reports_in_window": last["sqlite"]["report_count"] - first["sqlite"]["report_count"],
            "cycles_in_window": last["sqlite"]["snapshot_count"] - first["sqlite"]["snapshot_count"],
            "disk_recording_mib": measurement["disk_recording_bytes"] / 1048576,
            "source_activity_every_10s": all(row["all_six_sources_active"] for row in summary["activity_10s"]),
            "checks": summary["checks"], "cleanup": summary["cleanup"],
            "errors": summary["errors"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "sustained-comparison")
    parser.add_argument("--run", action="store_true", help="Explicitly start all four sequential measurements.")
    parser.add_argument("--baseline-source", type=Path, required=True, help="Reference source tree inside the project.")
    parser.add_argument("--baseline-label", default="reference")
    parser.add_argument("--candidate-label", default="current")
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT / "artifacts"):
        parser.error("Output must stay inside the project artifacts/ directory.")
    baseline = args.baseline_source.resolve()
    if not baseline.is_relative_to(ROOT) or not (baseline/'coastal_fusion/product_window.py').is_file():
        parser.error('The reference must be a source tree inside the project directory.')
    for label in (args.baseline_label, args.candidate_label):
        if not label or len(label)>16 or not all(character.isalnum() or character in '-_' for character in label):
            parser.error('Use short alphanumeric version labels.')
    if args.baseline_label.casefold() == args.candidate_label.casefold():
        parser.error('Baseline and candidate labels must differ.')
    report = plan(output, baseline, args.baseline_label, args.candidate_label)
    if not args.run:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    output.mkdir(parents=True, exist_ok=False)
    report["status"] = "running"
    destination = output / "comparison.json"
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for run in report["runs"]:
        if sha256(DRIVER) != report["driver_sha256"]:
            raise RuntimeError("The driver changed during the matched matrix; do not compare these runs.")
        print(f"Starting {run['version']} at {run['rate']}x for 300 seconds", flush=True)
        with (output / f"{run['version']}-rate{run['rate']}.log").open("w", encoding="utf-8") as log:
            process = subprocess.run(run["arguments"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=False)
        summary_path = Path(run["output"]) / "summary.json"
        run.update(returncode=process.returncode, summary=str(summary_path))
        if summary_path.is_file():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            run["summary_sha256"] = sha256(summary_path)
            run["result"] = extract(summary) if "measurement_result" in summary else {"status": "failed_before_measurement", "errors": summary.get("errors", [])}
        if process.returncode:
            report["status"] = "failed"
            destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Stopped after failed measurement; inspect {summary_path}", flush=True)
            return process.returncode
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    comparisons = []
    required = ("configuration_input_sha256", "configuration_sha256", "driver_sha256", "resource_probe_sha256",
                "interpreter", "versions", "configured_rate", "requested_wall_seconds", "visible")
    for rate in (1, 10):
        runs = [run for run in report["runs"] if run["rate"] == rate]
        summaries = [json.loads(Path(run["summary"]).read_text(encoding="utf-8")) for run in runs]
        matches = {name: summaries[0].get(name) == summaries[1].get(name) for name in required}
        comparisons.append({"rate": rate, "matched": all(matches.values()), "comparability": matches})
    report["comparisons"] = comparisons
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    report["status"] = "passed" if all(row["matched"] for row in comparisons) else "not_comparable"
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(destination), flush=True)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
