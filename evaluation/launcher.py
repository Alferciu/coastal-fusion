"""Windowed Windows entry and provenance of the native campaign coordinator."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from hashlib import file_digest
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import sys

from coastal_fusion import __version__


SCIENTIFIC_PACKAGES = ("numpy", "scipy", "stonesoup", "pymap3d", "protobuf", "utm")


def provenance(source):
    """Use the verified build receipt for a bundle, not a hash of an empty source tree."""
    if not getattr(sys, "frozen", False):
        from scripts.version_support import source_provenance
        return source_provenance(source)
    executable = Path(sys.executable).resolve()
    try:
        info = json.loads((executable.parent / "build-info.json").read_text(encoding="utf-8-sig"))
        with executable.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        packages = {name.casefold(): value for name, value in info["packages"].items()}
        if (info["format"] != "coastal-fusion-build-v1" or info["version"] != __version__
                or info["executable_sha256"] != digest or info["python"] != sys.version
                or not re.fullmatch("[0-9a-f]{64}", info["source_sha256"])
                or any(packages[name] != version(name) for name in SCIENTIFIC_PACKAGES)):
            raise ValueError
        return {key: info[key] for key in ("source_sha256", "git_head", "python",
                                          "build_id", "executable_sha256")} | {
            "platform": platform.platform(),
            "packages": {name: packages[name] for name in SCIENTIFIC_PACKAGES},
        }
    except (OSError, KeyError, TypeError, ValueError, ImportError, AttributeError) as error:
        raise ValueError("Check build-info.json, the executable and its scientific dependencies.") from error


def check_workers(configuration):
    """Exercise the normal spawn scheduler on read-only validation tasks."""
    from .batch_worker import check_configuration
    from .parallel import run_jobs, worker_plan

    checks = []
    plan = worker_plan(2, 2)
    result = run_jobs([configuration, configuration], check_configuration, plan,
                      lambda _, report: checks.append(report))
    parent = os.getpid()
    if (len(checks) != 2 or any(item["pid"] == parent or item["version"] != __version__
                                or item["executable"] != sys.executable for item in checks)):
        raise RuntimeError("The campaign worker check failed.")
    return dict(parent=parent, checks=checks, workers=result["worker_processes"])


def launch(argv):
    """PyInstaller's windowed bootloader may not provide console streams."""
    from .evaluate import main

    with ExitStack() as stack:
        if sys.stdout is None:
            stack.enter_context(redirect_stdout(stack.enter_context(open(os.devnull, "w", encoding="utf-8"))))
        log = os.environ.get("COASTAL_FUSION_CAMPAIGN_LOG")
        if log or sys.stderr is None:
            stream = stack.enter_context(open(log or os.devnull, "x" if log else "w",
                                              encoding="utf-8", buffering=1))
            stack.enter_context(redirect_stderr(stream))
        return main(argv)
