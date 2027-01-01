"""Verify replaceable Qt bindings and stage an unchanged audited Windows build."""

from __future__ import annotations

import argparse
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit_windows_package import contained, digest, inventory, source_manifest, write_new_json
from scripts.version_support import build_identity


QT_VERSION = "6.12.0"
QT_MODULES = {
    "PySide6": "PySide6/__init__.py",
    "PySide6.support": "PySide6/support/__init__.py",
    "PySide6.support.deprecated": "PySide6/support/deprecated.py",
    "shiboken6": "shiboken6/__init__.py",
}


def file_hashes(folder: Path) -> dict[str, str]:
    """Hash the staged files and reject links instead of following them."""
    result = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Unexpected link inside the package: {path}")
        if path.is_file():
            result[path.relative_to(folder).as_posix()] = digest(path)
    return result


def verify_external_qt_bindings(executable: Path) -> dict[str, str]:
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(executable))
    pyz = archive.open_embedded_archive(next(name for name, row in archive.toc.items() if row[-1] == "z"))
    embedded = {name for name in pyz.toc if name.split(".")[0] in {"PySide6", "shiboken6"}}
    if embedded:
        raise ValueError(f"Qt Python wrappers must be replaceable files: {sorted(embedded)}")
    internal = executable.parent / "_internal"
    actual = {path.relative_to(internal).as_posix()
              for package in ("PySide6", "shiboken6") for path in (internal / package).rglob("*.py")}
    if actual != set(QT_MODULES.values()):
        raise ValueError(f"Unexpected external Qt Python wrappers: {sorted(actual)}")
    hashes = {}
    for name, relative in QT_MODULES.items():
        wheel = distribution("shiboken6" if name == "shiboken6" else "PySide6_Essentials")
        if wheel.version != QT_VERSION:
            raise ValueError(f"Expected the original Qt {QT_VERSION} wheel, found {wheel.version}")
        packaged = digest(internal / relative)
        if packaged != digest(Path(wheel.locate_file(relative))):
            raise ValueError(f"Qt wheel wrapper differs from the packaged module {name}")
        hashes[relative] = packaged
    return hashes


def stage(output: Path, verified_audit: Path) -> dict:
    data = inventory()
    audit = json.loads(verified_audit.read_text(encoding="utf-8"))
    identity = build_identity(ROOT)
    if not audit.get("passed") or audit.get("identity") != identity:
        raise ValueError("The audit must describe a passed build of the current version.")
    captured = json.loads((verified_audit.parent / "inputs-before.json").read_text(encoding="utf-8"))
    if captured != source_manifest(data):
        raise ValueError("The source inputs have changed since the audited build.")
    original = Path(audit["bundle"]).resolve(strict=True)
    if original == ROOT or not original.is_relative_to(ROOT):
        raise ValueError("The audited bundle must be inside the project.")
    if output.is_relative_to(original) or original.is_relative_to(output):
        raise ValueError("The audited bundle and release stage must occupy separate folders.")
    base = file_hashes(original)
    if base.get("CoastalFusion.exe") != audit["executable_sha256"]:
        raise ValueError("The executable differs from its audit.")
    notice = contained(ROOT, data["root_notice"])
    if {child.name for child in original.iterdir()} != {
            "CoastalFusion.exe", "_internal", "build-info.json", notice.name}:
        raise ValueError("Unexpected entries in the validated bundle root.")
    expected_assets = {f"_internal/{entry['target']}": digest(contained(ROOT, entry["source"]))
                       for entry in data["internal_files"]}
    expected_assets[notice.name] = digest(notice)
    if any(base.get(target) != value for target, value in expected_assets.items()):
        raise ValueError("A packaged file differs from the explicit data inventory.")
    excluded = set(data["excluded_binary_names"])
    if any(Path(relative).name.lower() in excluded for relative in base):
        raise ValueError("The audited build contains excluded binaries.")
    if {path for path in base if Path(path).suffix.lower() in {".sqlite", ".db"}} != {
            "_internal/assets/maps/iberia.sqlite"}:
        raise ValueError("Unexpected database in the audited build.")

    evidence = output.parent / "staged-package.json"
    if evidence.exists():
        raise FileExistsError(evidence)
    wrappers = verify_external_qt_bindings(original / "CoastalFusion.exe")
    shutil.copytree(original, output)
    result = file_hashes(output)
    if result != base or file_hashes(original) != base:
        raise ValueError("The audited files changed during staging.")
    summary = {
        "version": identity["version"], "exact_executable_sha256": result["CoastalFusion.exe"],
        "original_unchanged": True, "qt_python_wrappers": wrappers, "file_hashes": result,
        "note": "Staged without modifying the audited package. The MSVC overlay and native verification are separate.",
    }
    write_new_json(evidence, summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-audit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(ROOT / "artifacts") or output == ROOT / "artifacts":
        raise ValueError("Stage the release inside a dedicated artifacts directory.")
    summary = stage(output, args.source_audit.resolve())
    print(json.dumps({key: value for key, value in summary.items() if key != "file_hashes"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
