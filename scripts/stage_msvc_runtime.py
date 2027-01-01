"""Overlay the audited Windows stage with byte-exact desktop x64 REDIST files."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pefile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.audit_windows_package import write_new_json
from scripts.stage_windows_release import file_hashes


REDIST_NAMES = {"msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
                "vcruntime140.dll", "vcruntime140_1.dll"}
ALIAS = re.compile(r"msvcp140-[a-f0-9]{32}\.dll")


def canonical_crt(name: str) -> str | None:
    name = name.lower()
    if name in REDIST_NAMES:
        return name
    return "msvcp140.dll" if ALIAS.fullmatch(name) else None


def runtime_layout(files, imports) -> dict[str, str]:
    """Validate the pinned x64 bundle, including the private NumPy import."""
    runtime = {"vcruntime140.dll", "vcruntime140_1.dll"}
    expected = {
        f"_internal/{folder}{dll}"
        for folder, names in (
            ("", runtime),
            ("pyside6/", REDIST_NAMES),
            ("shiboken6/", runtime | {"msvcp140.dll"}),
        )
        for dll in names
    }
    aliases = [name for name in imports if ALIAS.fullmatch(name)]
    if len(aliases) != 1 or not imports[aliases[0]] or any(
        not path.lower().startswith("_internal/numpy/") for path in imports[aliases[0]]
    ):
        raise ValueError("Expected one private MSVCP140 import used only by NumPy.")
    expected.add("_internal/numpy.libs/" + aliases[0])
    replacements = {path: canonical for path in files
                    if (canonical := canonical_crt(Path(path).name)) is not None}
    actual = {path.lower() for path in replacements}
    if (len(actual) != len(replacements) or actual != expected
            or not imports.keys() <= {Path(path).name for path in actual}):
        raise ValueError(f"Unexpected Visual C++ runtime layout: {sorted(actual ^ expected)}")
    return replacements


def licensed_crt() -> tuple[dict, Path]:
    locator = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft Visual Studio/Installer/vswhere.exe"
    result = subprocess.run([locator, "-products", "Microsoft.VisualStudio.Product.Community",
                             "-latest", "-format", "json", "-utf8"],
                            check=True, capture_output=True, timeout=15)
    (instance,) = json.loads(result.stdout)
    if not instance.get("isComplete") or not instance.get("isLaunchable"):
        raise ValueError("Visual Studio Community installation is incomplete.")
    redist = Path(instance["installationPath"]) / "VC/Redist/MSVC"
    choices = [path for path in redist.glob("*/x64/Microsoft.VC143.CRT")
               if re.fullmatch(r"\d+\.\d+\.\d+", path.parents[1].name)
               and all((path / name).is_file() for name in REDIST_NAMES)]
    crt = max(choices, key=lambda path: tuple(map(int, path.parents[1].name.split(".")))).resolve()
    if not crt.is_relative_to(redist.resolve()):
        raise ValueError("The CRT directory must resolve inside the installed REDIST tree.")
    return instance, crt


def inspect_pe(path: Path, directories: tuple[str, ...]) -> pefile.PE:
    image = pefile.PE(str(path), fast_load=True)
    image.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY[name] for name in directories])
    return image


def product_version(image: pefile.PE) -> tuple[int, int, int, int]:
    version = image.VS_FIXEDFILEINFO[0]
    return (version.ProductVersionMS >> 16, version.ProductVersionMS & 0xffff,
            version.ProductVersionLS >> 16, version.ProductVersionLS & 0xffff)


def runtime_metadata(path: Path) -> tuple[tuple[int, ...], dict[bytes | int, bytes | None]]:
    with inspect_pe(path, ("IMAGE_DIRECTORY_ENTRY_RESOURCE", "IMAGE_DIRECTORY_ENTRY_EXPORT")) as image:
        if image.FILE_HEADER.Machine != 0x8664:
            raise ValueError(f"Expected an x64 Microsoft Runtime: {path}")
        exports = {symbol.ordinal: symbol.name for symbol in image.DIRECTORY_ENTRY_EXPORT.symbols}
        exports.update((name, name) for name in list(exports.values()) if name is not None)
        return product_version(image), exports


def required_imports(package: Path) -> dict[str, dict[str, set[bytes | int]]]:
    required = defaultdict(dict)
    for file in sorted(package.rglob("*")):
        if file.suffix.lower() not in {".exe", ".dll", ".pyd"} or not file.is_file():
            continue
        with inspect_pe(file, ("IMAGE_DIRECTORY_ENTRY_IMPORT", "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT")) as image:
            for library in (*getattr(image, "DIRECTORY_ENTRY_IMPORT", ()),
                            *getattr(image, "DIRECTORY_ENTRY_DELAY_IMPORT", ())):
                name = library.dll.decode("ascii").lower()
                if canonical_crt(name):
                    key = file.relative_to(package).as_posix()
                    required[name].setdefault(key, set()).update(
                        item.name if item.name is not None else item.ordinal for item in library.imports)
    return required


def authenticode(crt: Path) -> dict:
    environment = dict(os.environ, CF_MSVCRT_SOURCE=str(crt))
    environment.pop("PSMODULEPATH", None)
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", """
$ErrorActionPreference = 'Stop'
$rows = Get-ChildItem -LiteralPath $env:CF_MSVCRT_SOURCE -File | ForEach-Object {
    $signature = Get-AuthenticodeSignature -LiteralPath $_.FullName
    [pscustomobject]@{name=$_.Name; status=$signature.Status.ToString();
                     signer=$signature.SignerCertificate.Subject}
}
ConvertTo-Json -InputObject @($rows) -Compress
"""], env=environment, check=True, capture_output=True, text=True, timeout=45,
    )
    signatures = {row["name"].lower(): row for row in json.loads(result.stdout)}
    for name in REDIST_NAMES:
        row = signatures[name]
        if row["status"] != "Valid" or "O=Microsoft Corporation" not in (row["signer"] or ""):
            raise ValueError(f"Unverified Microsoft signature for {name}")
    return signatures


def overlay(base: Path, output: Path) -> dict:
    manifest = json.loads((base.parent / "staged-package.json").read_text(encoding="utf-8"))
    hashes = file_hashes(base)
    if hashes != manifest["file_hashes"] or hashes["CoastalFusion.exe"] != manifest["exact_executable_sha256"]:
        raise ValueError("The input stage differs from the audited package.")
    evidence = output.parent / "msvc-overlay.json"
    if evidence.exists():
        raise FileExistsError(evidence)

    instance, crt = licensed_crt()
    signed = authenticode(crt)
    official_hashes = file_hashes(crt)
    official = {name: runtime_metadata(crt / name) for name in REDIST_NAMES}
    required = required_imports(base)
    replacements = runtime_layout(hashes, required)
    rows = []
    for relative, canonical in replacements.items():
        original_version, original_exports = runtime_metadata(base / relative)
        redist_version, redist_exports = official[canonical]
        if redist_version < original_version:
            raise ValueError(f"REDIST would downgrade {relative}")
        # Check every entry point needed by bundled callers, including ordinal-only
        # and delay imports. An ordinal must keep its identity across replacement.
        importers = required[Path(relative).name.lower()]
        for importer, symbols in importers.items():
            if any(symbol not in redist_exports or redist_exports[symbol] != original_exports.get(symbol)
                   for symbol in symbols):
                raise ValueError(f"Incompatible exported symbol: {importer} → {relative}")
        rows.append({"file": relative, "official_filename": canonical,
                     "old_version": ".".join(map(str, original_version)),
                     "new_version": ".".join(map(str, redist_version)),
                     "old_sha256": hashes[relative], "new_sha256": official_hashes[canonical],
                     "signature": signed[canonical], "keeps_wheel_alias": bool(ALIAS.fullmatch(Path(relative).name)),
                     "importers": {caller: len(symbols) for caller, symbols in importers.items()}})

    shutil.copytree(base, output)
    for relative, canonical in replacements.items():
        shutil.copyfile(crt / canonical, output / relative)
    result = file_hashes(output)
    expected = dict(hashes)
    expected.update({relative: official_hashes[canonical] for relative, canonical in replacements.items()})
    if result != expected or file_hashes(base) != hashes:
        raise ValueError("The replacement changed files beyond the approved DLL copies.")

    summary = {"exact_executable_sha256": result["CoastalFusion.exe"],
               "visual_studio": instance["installationName"],
               "official_redist": crt.relative_to(instance["installationPath"]).as_posix(),
               "source_unchanged": True, "runtime_files": rows, "file_hashes": result,
               "redist_terms": "https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution#visual-c-runtime-files",
               "compatibility": "https://learn.microsoft.com/cpp/porting/binary-compat-2015-2017",
               "aliases": "The wheel import names are retained. The files are byte-exact signed copies from REDIST."}
    write_new_json(evidence, summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base, output = args.base.resolve(), args.output.resolve()
    artifacts = ROOT / "artifacts"
    if not all(path.is_relative_to(artifacts) and path != artifacts for path in (base, output)):
        raise ValueError("Both stages must be contained in the project's artifacts directory.")
    if base.is_relative_to(output) or output.is_relative_to(base):
        raise ValueError("The previous stage and the new overlay must occupy separate folders.")
    summary = overlay(base, output)
    print(json.dumps({key: value for key, value in summary.items() if key != "file_hashes"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
