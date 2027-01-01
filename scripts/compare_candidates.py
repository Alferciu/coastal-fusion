"""Verify two Windows candidates against identical SAPIENT/TCP inputs."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

from compare_recording_science import compare_capture, digest_file, read_capture, validate_capture


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {
    "integral": "scenarios/Examples/cartagena_evaluacion_integral.json",
    "ais-deadline": "validation/ais_receipt_boundary.json",
    "radar-sweeps": "validation/radar_sweeps.json",
}


def run(executable, configuration, output, stop):
    output.mkdir()
    result = subprocess.run(
        [str(executable), "run", str(configuration), "--output", str(output)],
        cwd=executable.parent, capture_output=True, timeout=100, check=False,
    )
    if result.returncode:
        (output / "stdout.log").write_bytes(result.stdout)
        (output / "stderr.log").write_bytes(result.stderr)
        result.check_returncode()
    path, = output.glob("*.sqlite")
    capture = read_capture(path)
    validate_capture(capture, stop)
    summary = {
        "recording": str(path),
        "recording_sha256": digest_file(path),
        "reports": len(capture["reports"]),
        "publications": len(capture["snapshots"]),
        "raw_frames": len(capture["frames"]),
        "events": dict(Counter(event.get("kind", event.get("event", "unknown"))
                               for event in capture["events"])),
    }
    return capture, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Recoverable baseline executable")
    parser.add_argument("--baseline-source", type=Path,
                        help="Directory holding the baseline source scenarios and fixtures")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    baseline = args.baseline.resolve(strict=True)
    baseline_source = (args.baseline_source or baseline.parent / "Source").resolve(strict=True)
    candidate = args.candidate.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir()
    report = {
        "baseline_sha256": digest_file(baseline),
        "candidate_sha256": digest_file(candidate),
        "comparisons": [],
    }
    for label, relative in SCENARIOS.items():
        authored = ROOT / relative
        previous = baseline_source / relative
        if digest_file(previous) != digest_file(authored):
            raise ValueError(f"Different authored input: {relative}")
        values = json.loads(authored.read_text(encoding="utf-8-sig"))
        for policy in ("available", "reference"):
            directory = output / f"{label}-{policy}"
            directory.mkdir()
            configuration = dict(values, temporal_mode=policy, fusion_period=1.0)
            path = directory / "scenario.json"
            path.write_text(json.dumps(configuration, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            stop = configuration.get("recorded_until")
            if stop is None:
                stop = configuration["duration"]
            old_capture, old_evidence = run(baseline, path, directory / "baseline", stop)
            new_capture, new_evidence = run(candidate, path, directory / "candidate", stop)
            report["comparisons"].append({
                "case": label, "policy": policy, "input_sha256": digest_file(path),
                "baseline": old_evidence, "candidate": new_evidence,
                **compare_capture(old_capture, new_capture),
            })
    report["passed"] = all(item["passed"] for item in report["comparisons"])
    (output / "comparacion-cientifica.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
