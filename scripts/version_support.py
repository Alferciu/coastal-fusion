"""Read the one application version without importing the application.

The Windows numeric tuple is a PE resource requirement, not a second public
version. All user-visible version strings retain the complete prerelease label.
"""
from __future__ import annotations

import argparse
import ast
from hashlib import file_digest, sha256
from importlib.metadata import distributions
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


def build_identity(project_root: Path) -> dict:
    source = project_root / "coastal_fusion" / "__init__.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"), filename=str(source))
    assignments = [node for node in tree.body if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == "__version__"
                           for target in node.targets)]
    if len(assignments) != 1:
        raise ValueError("Expected one literal __version__ assignment.")
    value = assignments[0].value
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        raise ValueError("__version__ must be a string literal.")
    version = value.value
    match = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(dev|rc)\.(0|[1-9]\d*))?", version)
    if match is None:
        raise ValueError("Expected major.minor.patch, optionally followed by -dev.N or -rc.N.")
    major, minor, patch, stage, iteration = match.groups()
    numeric = [int(major), int(minor), int(patch), int(iteration or 0)]
    if any(component > 65535 for component in numeric):
        raise ValueError("The version exceeds the four unsigned 16-bit Windows resource fields.")
    prerelease = iteration is not None
    return {"version": version, "distribution_name": f"CoastalFusion-{version}",
            "version_directory": version if prerelease else f"v{version}",
            "windows_version": numeric, "prerelease": prerelease,
            "evidence_directory": f"{stage}.{iteration}" if prerelease else version,
            "version_source": "coastal_fusion/__init__.py"}


def _source_files(project_root: Path) -> dict[str, Path]:
    directories = ("assets", "coastal_fusion", "evaluation", "profiles", "proto", "sapient_msg",
                   "scenarios/Examples", "scripts", "validation")
    entry_points = ("main.py", "run_app.bat", "CoastalFusion.spec", "packaging-data.json",
                    "requirements.txt", "requirements-dev.txt", "constraints-windows.txt")
    workspace = project_root.parent
    files = [project_root / name for name in entry_points if (project_root / name).is_file()]
    for folder in directories:
        files.extend(path for path in (project_root / folder).rglob("*")
                     if path.is_file() and "__pycache__" not in path.parts and path.suffix not in {".pyc", ".pyo"})
    inputs = {}
    for path in sorted(files):
        relative = path.relative_to(workspace).as_posix()
        if path.resolve(strict=True) != path:
            raise ValueError(f"Source input resolves outside its recorded path: {relative}")
        inputs[relative] = path
    return inputs


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _source_provenance(project_root: Path, inputs: dict[str, Path]) -> tuple[dict, dict[str, str]]:
    files = {relative: _digest(path) for relative, path in inputs.items()}
    repository_files = {path.relative_to(project_root).as_posix(): files[relative] for relative, path in inputs.items()}
    content = json.dumps(repository_files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    try:
        head = subprocess.run(
            ["git", "-C", str(project_root), "rev-parse", "HEAD"], capture_output=True,
            text=True, timeout=5, check=False,
        )
        commit = head.stdout.strip() if head.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        commit = None
    packages = {dist.metadata["Name"]: dist.version for dist in distributions() if dist.metadata.get("Name")}
    return {
        "source_sha256": sha256(content).hexdigest(),
        "git_head": commit,
        "python": sys.version,
        "platform": platform.platform(),
        "packages": dict(sorted(packages.items())),
    }, files


def source_provenance(project_root: Path) -> dict:
    """Fingerprint current inputs, including uncommitted code and evaluation scripts."""
    project_root = project_root.resolve(strict=True)
    return _source_provenance(project_root, _source_files(project_root))[0]


def freeze_source(project_root: Path, destination: Path) -> dict:
    """Store the exact current inputs independently of the Git working tree."""
    workspace = project_root.parent
    output = (workspace / destination).resolve()
    if not output.is_relative_to(workspace) or output.suffix.lower() != ".zip":
        raise ValueError("Use a new ZIP path inside the workspace.")
    if output.exists():
        raise FileExistsError(output)
    inputs = _source_files(project_root)
    provenance, digests = _source_provenance(project_root, inputs)
    metadata = {**build_identity(project_root), **provenance, "files": digests}
    partial = output.with_suffix(".partial.zip")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(partial, "x", ZIP_DEFLATED, compresslevel=3) as archive:
        for relative, path in inputs.items():
            archive.write(path, relative)
        archive.writestr("source-info.json", json.dumps(metadata, ensure_ascii=False, indent=2))
    with ZipFile(partial) as archive:
        for relative, expected in digests.items():
            with archive.open(relative) as reader:
                if file_digest(reader, "sha256").hexdigest() != expected:
                    raise ValueError(f"Source input changed during snapshot: {relative}")
    partial.rename(output)
    return {**provenance, "archive": str(output), "archive_sha256": _digest(output), "file_count": len(inputs)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--provenance", action="store_true", help="Include the source and dependency fingerprints.")
    mode.add_argument("--freeze-source", type=Path, metavar="ZIP", help="Write an exact source snapshot for an experiment.")
    args = parser.parse_args(argv)
    project = args.project_root.resolve()
    if args.freeze_source is not None:
        print(json.dumps(freeze_source(project, args.freeze_source)))
    else:
        identity = build_identity(project)
        if args.provenance:
            identity.update(source_provenance(project))
        print(json.dumps(identity))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
