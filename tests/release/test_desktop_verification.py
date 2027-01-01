"""The packaged-candidate harness also runs as one isolated Qt regression."""

from tests.paths import PROJECT_ROOT
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from coastal_fusion.recording import RecordingReader


ROOT = PROJECT_ROOT


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Owned Windows thread/socket diagnostics are Windows-specific.")


@pytest.fixture(scope="module")
def current_verification(tmp_path_factory):
    """Run the same native verifier as the executable, once for both contracts."""
    tmp_path = tmp_path_factory.mktemp("desktop-verification")
    output = tmp_path / "verification"
    # F5 is a native window shortcut: the offscreen plugin does not provide
    # the activation/focus contract used by this Windows-only harness.
    # Use the native Qt platform and isolated data directories.
    environment = dict(os.environ, QT_QPA_PLATFORM="windows",
                       COASTAL_FUSION_DATA_DIR=str(tmp_path / "data"),
                       COASTAL_FUSION_CACHE_DIR=str(tmp_path / "cache"),
                       MPLCONFIGDIR=str(tmp_path / "matplotlib"))
    log = tmp_path / "verification-process.log"
    # A Windows venv launcher can own another Python process. File-backed
    # streams cannot leave communicate() waiting on a descendant's pipe.
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "main.py"), "verify-current", "--output", str(output)],
            cwd=ROOT, env=environment, stdout=stream, stderr=stream, text=True,
        )
        try:
            process.wait(timeout=90)
        except subprocess.TimeoutExpired:
            # Emergency termination is an explicit failed test, never evidence
            # of successful shutdown. Target only this owned child process tree.
            cleanup = subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, timeout=10, check=False)
            (tmp_path / "verification-forced-cleanup.txt").write_text(cleanup.stdout, encoding="utf-8")
            process.wait(timeout=10)
            pytest.fail(f"Owned verification subprocess timed out; emergency cleanup was required. "
                        f"Report: {output}; log: {log}")
    diagnostics = log.read_text(encoding="utf-8", errors="replace")
    assert (output / "verification.json").is_file(), diagnostics
    report = json.loads((output / "verification.json").read_text(encoding="utf-8"))
    assert process.returncode == 0 and report["passed"], diagnostics
    assert report["qt_platform"] == "windows"
    assert report["errors"] == []
    assert len(report["checks"]) >= 60
    assert all(row["passed"] for row in report["checks"])
    return report


def test_current_verification_covers_desktop_workflows_and_closes_an_isolated_qt_process(current_verification):
    report = current_verification
    covered = {row["check"] for row in report["checks"]}
    assert {
        "Empty reception creates no scientific cycles or advancing logical clock",
        "Stopping empty reception freezes time and releases its owned sockets and workers",
        "The packaged external Cartagena demonstration has six vessels and three sources",
        "Legend preference hides every map legend and persists",
        "All three sensor coverage outlines exist before a drag or selection",
        "One map placement creates exactly one stationary vessel and closes the form",
        "Escape cancels prepared vessel placement without adding another object",
        "Console annotations support four shapes through Qt map input",
        "Simulator annotations support four shapes through Qt map input",
        "Annotations do not alter scientific configuration or submit sensor observations",
    }.issubset(covered)
    assert report["cleanup"] == {"threads": [], "sockets": [], "timers": []}
    assert all(Path(path).is_file() for path in report["captures"])
    with RecordingReader(report["recordings"][0]) as reader:
        assert reader.snapshot_count == reader.report_count == 0
    for path in report["recordings"][1:]:
        with RecordingReader(path) as reader:
            assert reader.snapshot_count > 0 and reader.report_count > 0


def test_current_verification_exercises_active_analysis_and_refresh(current_verification):
    checks = {row["check"]: row for row in current_verification["checks"]}
    reloaded = checks["Automatic GOSPA reload preserves the publication and displays the saved result"]
    assert reloaded["written"] > 0 and reloaded["publication"] == 1.
    assert reloaded["displayed"] == reloaded["expected"] is not None
    opened = checks["Consecutive recording opens display only the requested study and track catalogue"]
    assert Path(opened["source"]) == Path(current_verification["recordings"][3]).resolve()
    assert opened["tracks"] == ["TR002"]
    aoi = checks["Four independent AoI attributes are available in the active study"]
    assert aoi["attributes"] == ["ais_identity", "ais_position", "eoir_classification", "radar_position"]
    assert {
        "Pending reference opens before the initial study completes",
        "Historical AoI retains an expired canonical track and distinguishes reconstruction",
        "GOSPA connector preserves recorded valid values and missing-reference gaps",
        "Free chart cursor between publications never invents a sample",
        "AoI snaps to a nearby publication without altering stored ages",
        "GOSPA component plots align time while preserving independent cost scales",
        "Component wheel zooms all linked time axes together",
        "Recorded reference shows only the selected publication positions",
        "Recorded map resamples trails without changing their endpoints",
        "Packaged AoI uses incorporation availability between publications and preserves published points",
        "Closing joins the read-only Analysis query worker",
        "Closing releases study readers and evaluation jobs",
    }.issubset(checks)

