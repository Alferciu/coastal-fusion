"""Capture frozen build inputs and audit the current Windows directory bundle.

This tool never builds or launches the application. Capture after source freeze,
then build into a new directory and audit against that same capture.
"""
from __future__ import annotations

import argparse
import ast
from hashlib import sha256
import gzip
import json
import marshal
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.version_support import build_identity

INVENTORY_FORMAT = "coastal-fusion-packaging-v2"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        result = sha256()
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            result.update(chunk)
    return result.hexdigest()


def contained(base: Path, relative: str) -> Path:
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Packaging paths must be relative: {relative}")
    result = (base/path).resolve()
    if not result.is_relative_to(base.resolve()) or result == base.resolve():
        raise ValueError(f"Path escapes its parent: {relative}")
    return result


def inventory() -> dict:
    value = json.loads((ROOT/"packaging-data.json").read_text(encoding="utf-8"))
    if value.get("format") != INVENTORY_FORMAT:
        raise ValueError("Unsupported packaging inventory.")
    targets = set()
    for entry in value["internal_files"]:
        source = contained(ROOT, entry["source"])
        contained(ROOT, entry["target"])
        if not source.is_file():
            raise FileNotFoundError(source)
        if Path(entry["source"]).name != Path(entry["target"]).name:
            raise ValueError("Package data must retain its original filename.")
        target = entry["target"].casefold()
        if target in targets:
            raise ValueError(f"Duplicate packaging target: {entry['target']}")
        targets.add(target)
    root_notice = contained(ROOT, value["root_notice"])
    if not root_notice.is_file():
        raise FileNotFoundError(root_notice)
    if any(target.casefold() not in targets for target in value["release_overlay_targets"]):
        raise ValueError("A release overlay is missing from the internal package inventory.")
    for relative in value["workspace_resources"]:
        resource = contained(ROOT, relative)
        if not resource.is_file():
            raise FileNotFoundError(resource)
        if resource.relative_to(ROOT).as_posix().casefold() in targets:
            raise ValueError("A shared workspace resource is also listed as bundled: " + relative)
    for name in value["protected_distributions"]:
        contained(ROOT, name)
    return value


def source_manifest(data: dict) -> dict[str, str]:
    paths = {path for folder in ("coastal_fusion", "evaluation", "sapient_msg")
             for path in (ROOT/folder).rglob("*.py")}
    paths.update(contained(ROOT, entry["source"]) for entry in data["internal_files"])
    paths.update(contained(ROOT, relative) for relative in data["workspace_resources"])
    paths.add(contained(ROOT, data["root_notice"]))
    paths.update(ROOT/name for name in (
        "main.py", "CoastalFusion.spec", "packaging-data.json", "requirements.txt",
        "requirements-dev.txt", "constraints-windows.txt",
        "scripts/build_windows.ps1", "scripts/audit_windows_package.py", "scripts/version_support.py",
    ))
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in sorted(paths)}


def protected_executables(data: dict, bundle: Path) -> dict[str, str]:
    """Hash reserved builds and adjacent bundles before and after packaging."""
    paths = set()
    for name in data["protected_distributions"]:
        folder = contained(ROOT, name)
        if bundle.is_relative_to(folder):
            raise ValueError("The candidate cannot be a protected distribution.")
        executable = contained(folder, "CoastalFusion.exe")
        if not executable.is_file():
            raise FileNotFoundError(f"Protected executable is missing: {folder}")
        paths.add(executable)
    for executable in bundle.parent.glob("*/CoastalFusion.exe"):
        if executable.parent != bundle and executable.is_file():
            paths.add(contained(ROOT, executable.relative_to(ROOT)))
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in sorted(paths)}


def package_identity(bundle: Path, identity: dict) -> tuple[dict, list[str]]:
    """Read build and Windows resource metadata without running the executable."""
    from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable

    errors = []
    metadata = {}
    if bundle.name != identity["version_directory"]:
        errors.append("Candidate folder differs from the source-derived distribution name")
    build_file = bundle/"build-info.json"
    if not build_file.is_file():
        errors.append("Missing build-info.json")
    else:
        build = json.loads(build_file.read_text(encoding="utf-8"))
        metadata["build"] = build
        for field in ("version", "version_source", "windows_version", "prerelease", "distribution_name"):
            if build.get(field) != identity[field]:
                errors.append("Build identity differs from source: "+field)
        if build.get("version_directory") != identity["version_directory"]:
            errors.append("Build identity differs from source: version_directory")
        if build.get("format") != "coastal-fusion-build-v1":
            errors.append("Unsupported build identity format")
        if build.get("executable_sha256") != digest(bundle/"CoastalFusion.exe"):
            errors.append("Executable hash differs from build-info.json")
    try:
        resource = read_version_info_from_executable(str(bundle/"CoastalFusion.exe"))
    except Exception as exc:
        # Resource inspection can fail even for an otherwise readable PE file.
        # Report the failure as audit evidence rather than losing the summary.
        errors.append("The Windows version resource could not be read: "+str(exc))
        return metadata, errors
    if resource is None:
        errors.append("The Windows version resource is missing")
        return metadata, errors
    strings = {entry.name: entry.val for group in resource.kids
               if group.name == "StringFileInfo" for table in group.kids for entry in table.kids}
    ffi = resource.ffi
    file_numeric = [ffi.fileVersionMS >> 16, ffi.fileVersionMS & 0xFFFF,
                    ffi.fileVersionLS >> 16, ffi.fileVersionLS & 0xFFFF]
    product_numeric = [ffi.productVersionMS >> 16, ffi.productVersionMS & 0xFFFF,
                       ffi.productVersionLS >> 16, ffi.productVersionLS & 0xFFFF]
    metadata["windows_resource"] = {"strings": strings, "file_numeric": file_numeric,
                                    "product_numeric": product_numeric, "flags": ffi.fileFlags}
    for name in ("FileVersion", "ProductVersion"):
        if strings.get(name) != identity["version"]:
            errors.append("The Windows resource version differs from the source: "+name)
    if file_numeric != identity["windows_version"] or product_numeric != identity["windows_version"]:
        errors.append("The technical Windows version tuple differs from the derived version")
    if bool(ffi.fileFlags & 0x02) != identity["prerelease"]:
        errors.append("The Windows prerelease flag differs from the source version")
    return metadata, errors


def package_icon(executable: Path, source: Path) -> dict:
    """Compare the compiled Explorer icon group and images with the project ICO."""
    from PyInstaller.compat import win32api
    from PyInstaller.utils.win32.icon import IconFile, LOAD_LIBRARY_AS_DATAFILE, RT_GROUP_ICON, RT_ICON

    expected = IconFile(str(source))
    handle = win32api.LoadLibraryEx(str(executable), 0, LOAD_LIBRARY_AS_DATAFILE)
    try:
        group = win32api.LoadResource(handle, RT_GROUP_ICON, 1)
        images = [win32api.LoadResource(handle, RT_ICON, index)
                  for index in range(1, len(expected.images) + 1)]
    finally:
        win32api.FreeLibrary(handle)
    return {"matches_project_icon": bool(images) and images == expected.images
            and group == expected.grp_icon_dir() + expected.grp_icondir_entries(),
            "image_count": len(images), "source": source.name}


def module_paths(manifest: dict[str, str]) -> dict[str, Path]:
    result = {}
    for relative in manifest:
        path = Path(relative)
        if path.suffix != ".py" or path.parts[0] not in {"coastal_fusion", "sapient_msg", "evaluation"}:
            continue
        parts = list(path.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        result[".".join(parts)] = ROOT/path
    return result


def reachable_modules(modules: dict[str, Path]) -> set[str]:
    """Follow explicit imports, including function-local lazy CLI imports.

    Generated protobuf modules are deliberately required by the specification.
    Other source-only modules are not forced into the bundle just to pass audit.
    """
    queue = [("main", ROOT/"main.py")]
    visited, required = set(), {name for name in modules if name.startswith("sapient_msg.")}
    queue.extend((name, modules[name]) for name in sorted(required))
    while queue:
        module, path = queue.pop()
        if module in visited:
            continue
        visited.add(module)
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            names = []
            if isinstance(node, ast.Import):
                names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = package.split(".")
                    if node.level > len(parts):
                        raise ValueError(f"Invalid relative import in {path}: {node.level}")
                    base = ".".join(parts[:len(parts)-node.level+1])
                    if node.module:
                        base += "."+node.module
                else:
                    base = node.module or ""
                names.append(base)
                names.extend(base+"."+alias.name for alias in node.names if alias.name != "*")
            for name in names:
                parts = name.split(".")
                for length in range(1, len(parts)+1):
                    candidate = ".".join(parts[:length])
                    if candidate in modules and candidate not in required:
                        required.add(candidate)
                        queue.append((candidate, modules[candidate]))
    return required


def map_preflight() -> dict:
    atlas = ROOT/"assets/maps/iberia.sqlite"
    connection = sqlite3.connect(atlas.as_uri()+"?mode=ro&immutable=1", uri=True)
    try:
        check = connection.execute("PRAGMA quick_check").fetchone()[0]
        metadata = {key: json.loads(value) for key, value in connection.execute("SELECT key,value FROM metadata")}
        parts = connection.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
    finally:
        connection.close()
    if check != "ok" or metadata.get("format") != "coastal-fusion-iberia-atlas-v1" or not parts:
        raise ValueError("The offline atlas failed its read-only integrity/format check.")
    provenance = json.loads((ROOT/"assets/maps/OSM_LISBON_SOURCE.json").read_text(encoding="utf-8"))
    supplement = ROOT/"assets/maps/lisbon_structures.geojson.gz"
    if digest(supplement) != provenance["derived_sha256"]:
        raise ValueError("The separate OSM supplement differs from its provenance hash.")
    with gzip.open(supplement, "rt", encoding="utf-8") as stream:
        features = json.load(stream)["features"]
    if len(features) != provenance["features"]:
        raise ValueError("The OSM supplement feature count differs from its provenance.")
    return {"atlas_bytes": atlas.stat().st_size, "atlas_quick_check": check,
            "atlas_parts": parts, "osm_features": len(features),
            "osm_supplement_sha256": digest(supplement), "osm_license": provenance["license"],
            "natural_earth_overview": "Already embedded in SQLite; the raw preparation input is not bundled."}


def write_new_json(path: Path, value: dict) -> None:
    # Prior capture/audit evidence is never silently replaced.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def changed_inputs(before: dict, after: dict) -> dict:
    return {"added": sorted(after.keys()-before.keys()), "removed": sorted(before.keys()-after.keys()),
            "changed": sorted(name for name in before.keys() & after.keys() if before[name] != after[name])}


def audit(bundle: Path, output: Path, manifest: dict, preserved: dict, data: dict,
          modules: dict[str, Path], required: set[str], maps: dict) -> dict:
    from PyInstaller.archive.readers import CArchiveReader
    before = json.loads((output/"inputs-before.json").read_text(encoding="utf-8"))
    old = json.loads((output/"preserved-before.json").read_text(encoding="utf-8"))
    differences = changed_inputs(before, manifest)
    errors = ["Build inputs changed after capture"] if any(differences.values()) else []
    if old != preserved:
        errors.append("A protected executable changed or disappeared")
    executable = bundle/"CoastalFusion.exe"
    identity = build_identity(ROOT)
    identity_metadata, identity_errors = package_identity(bundle, identity)
    errors.extend(identity_errors)
    try:
        identity_metadata["windows_icon"] = package_icon(executable, ROOT/"assets/app.ico")
    except Exception as exc:
        errors.append("The Windows icon resource could not be read: "+str(exc))
    else:
        if not identity_metadata["windows_icon"]["matches_project_icon"]:
            errors.append("The Windows icon resource differs from the project icon")
    archive = CArchiveReader(str(executable))
    if "pyi_rth_mplconfig" in archive.toc:
        errors.append("Unexpected Matplotlib runtime hook that creates a system temporary directory")
    pyz = archive.open_embedded_archive(next(name for name, entry in archive.toc.items() if entry[-1] == "z"))
    compiled, absent_source_only = [], []
    for module, path in sorted(modules.items()):
        if module not in pyz.toc:
            if module in required:
                errors.append("Missing reachable/generated module: "+module)
            else:
                absent_source_only.append(module)
            continue
        frozen = pyz.extract(module)
        expected = compile(path.read_bytes(), frozen.co_filename, "exec", dont_inherit=True, optimize=0)
        if frozen != expected:
            errors.append("Compiled module differs: "+module)
        compiled.append(module)
    # Namespace package entries have no source file; all their children must
    # still correspond to current generated files. Retired modules are rejected.
    stale = sorted(name for name in pyz.toc
                   if name.startswith(("coastal_fusion.", "sapient_msg.", "evaluation.")) and name not in modules
                   and not any(current.startswith(name+".") for current in modules))
    if stale:
        errors.append("Unexpected retired/local modules in archive: "+", ".join(stale))
    main_code = marshal.loads(archive.extract("main"))
    if main_code != compile((ROOT/"main.py").read_bytes(), main_code.co_filename, "exec", dont_inherit=True, optimize=0):
        errors.append("Compiled entry point differs")
    checked_data = []
    for entry in data["internal_files"]:
        source = contained(ROOT, entry["source"])
        destination = contained(bundle/"_internal", entry["target"])
        if not destination.is_file() or digest(source) != digest(destination):
            errors.append("Data file differs: "+str(destination))
        checked_data.append(destination.relative_to(bundle).as_posix())
    for relative in data["workspace_resources"]:
        if contained(bundle/"_internal", relative).exists():
            errors.append("Shared workspace data are duplicated in the package: " + relative)
    notice = contained(ROOT, data["root_notice"])
    packaged_notice = bundle / notice.name
    if not packaged_notice.is_file() or digest(notice) != digest(packaged_notice):
        errors.append("Third-party notice is missing or differs from source")
    extras = sorted(item.name for item in bundle.iterdir()
                    if item.name not in {"CoastalFusion.exe", "_internal", "build-info.json", notice.name})
    if extras:
        errors.append("Unexpected files outside the frozen runtime: "+", ".join(extras))
    for retired in ("Examples", "configs", "_internal/configs", "_internal/default_data",
                    "_internal/scenarios/Own", "_internal/scenarios/Evaluation",
                    "_internal/assets/maps/natural_earth_land_10m.geojson.gz"):
        if (bundle/retired).exists():
            errors.append("Retired/redundant package data is present: "+retired)
    if not (bundle/"_internal/third_party_licenses").is_dir():
        errors.append("Missing third-party notices")
    excluded = set(data["excluded_binary_names"])
    unwanted = [str(path.relative_to(bundle)) for path in bundle.rglob("*")
                if path.is_file() and (path.name.lower() in excluded or any(
                    word in path.name.lower() for word in ("qtwebengine", "qtpdf", "ffmpeg", "mupdf")))]
    if unwanted:
        errors.append("Excluded or unexpected Qt/media files: "+str(unwanted))
    return {"passed": not errors, "errors": errors, "input_differences": differences,
            "identity": identity, "identity_metadata": identity_metadata,
            "source_inputs": len(manifest), "reachable_and_generated_modules": sorted(required),
            "compiled_modules": compiled, "absent_source_only_modules": absent_source_only,
            "entrypoint_note": "Only imported application modules and generated schemas are required; each local module in PYZ is compared with its source as compiled code.",
            "checked_data": checked_data, "maps": maps, "bundle": str(bundle),
            "executable_sha256": digest(executable), "preserved_executables": preserved,
            "preservation_scope": "Protected and adjacent executables excluding this candidate."}


def main(argv=None) -> int:
    identity = build_identity(ROOT)
    evidence_root = (ROOT/"build"/"package-audit").resolve()
    if not evidence_root.is_relative_to(ROOT) or evidence_root == ROOT:
        raise ValueError("Package audit evidence cannot leave the workspace.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", action="store_true", help="Capture only; never builds or launches the application")
    parser.add_argument("--bundle", type=Path, default=ROOT/"build"/"candidate"/identity["version_directory"])
    parser.add_argument("--output", type=Path, default=evidence_root/identity["evidence_directory"])
    args = parser.parse_args(argv)
    output, bundle = args.output.resolve(), args.bundle.resolve()
    if not output.is_relative_to(evidence_root) or output == evidence_root:
        raise ValueError(f"Audit evidence must be in a dedicated subdirectory of {evidence_root}.")
    if not bundle.is_relative_to(ROOT) or bundle == ROOT:
        raise ValueError("The bundle must remain in the source checkout.")
    data = inventory()
    manifest = source_manifest(data)
    preserved = protected_executables(data, bundle)
    modules = module_paths(manifest)
    required = reachable_modules(modules)
    maps = map_preflight()
    output.mkdir(parents=True, exist_ok=True)
    if args.capture:
        destinations = [output/name for name in ("inputs-before.json", "preserved-before.json", "capture-summary.json")]
        if any(path.exists() for path in destinations):
            raise FileExistsError("This evidence directory already has a capture; choose a new --output.")
        summary = {"capture_only": True, "source_inputs": len(manifest), "identity": identity,
                   "reachable_and_generated_modules": sorted(required),
                   "source_only_modules": sorted(modules.keys()-required),
                   "preserved_executables": preserved,
                   "maps": maps,
                   "bundle": str(bundle), "note": "No build, executable launch or compiled-code comparison has occurred."}
        write_new_json(destinations[0], manifest)
        write_new_json(destinations[1], preserved)
        write_new_json(destinations[2], summary)
        print(json.dumps(summary, indent=2))
        return 0
    summary = audit(bundle, output, manifest, preserved, data, modules, required, maps)
    write_new_json(output/"package-audit.json", summary)
    print(json.dumps(summary, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
