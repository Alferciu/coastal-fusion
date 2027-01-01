"""Compare deterministic scientific fixtures with a local Git revision."""

import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
# Use each checkout's own core, test inputs and canonical comparison functions.
_CHECK = """
import json
from coastal_fusion.engine import run_experiment
from scripts.compare_recording_science import scientific_result, digest_value
from tests.scientific_cases import load_case, CASE_FILENAMES
rows = {}
for filename in CASE_FILENAMES:
    result = scientific_result(run_experiment(load_case(filename)).to_dict())
    version = result['versions'].pop('application')
    rows[filename] = dict(sha256=digest_value(result), publications=len(result['snapshots']),
                          reports=len(result['reports']))
print(json.dumps(dict(application=version, cases=rows)))
"""


def check(root):
    return json.loads(subprocess.check_output([sys.executable, "-B", "-c", _CHECK], cwd=root))


def compare(revision):
    commit = subprocess.check_output([
        "git", "rev-parse", "--verify", "--end-of-options", revision+"^{commit}",
    ], cwd=ROOT, text=True).strip()
    archive = subprocess.check_output([
        "git", "archive", "--format=zip", commit, "coastal_fusion", "sapient_msg",
        "tests", "scripts/compare_recording_science.py",
    ], cwd=ROOT)
    with tempfile.TemporaryDirectory() as temp:
        with zipfile.ZipFile(io.BytesIO(archive)) as files:
            files.extractall(temp)
        reference = check(temp)
    candidate = check(ROOT)
    return dict(commit=commit, reference=reference, candidate=candidate,
                passed=bool(reference["cases"]) and reference["cases"] == candidate["cases"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", help="Trusted local Git revision to execute")
    report = compare(parser.parse_args().reference)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["passed"] else 1)
