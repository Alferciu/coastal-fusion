# -*- mode: python ; coding: utf-8 -*-
"""Self-contained Windows x64 bundle."""

from pathlib import Path
from importlib.metadata import distribution
import json
import sys

from PyInstaller.utils.hooks import collect_submodules, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable,
    VarFileInfo, VarStruct, VSVersionInfo,
)


ROOT = Path(SPECPATH).resolve()
sys.path.insert(0, str(ROOT))
from scripts.version_support import build_identity

identity = build_identity(ROOT)
windows_version = tuple(identity["windows_version"])
version_resource = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=windows_version, prodvers=windows_version,
        mask=0x3F, flags=0x02 if identity["prerelease"] else 0,
        OS=0x40004, fileType=0x1, subtype=0, date=(0, 0),
    ),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "Coastal Fusion"),
            StringStruct("FileVersion", identity["version"]),
            StringStruct("InternalName", "CoastalFusion"),
            StringStruct("OriginalFilename", "CoastalFusion.exe"),
            StringStruct("ProductName", "Coastal Fusion"),
            StringStruct("ProductVersion", identity["version"]),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)
if not (ROOT / "main.py").is_file():
    raise FileNotFoundError("The application entry point main.py is missing.")

ASSETS = ROOT / "assets"
if not (ASSETS / "app.ico").is_file():
    raise FileNotFoundError("Application icon is missing; run scripts/generate_icon.py.")
# The same explicit inventory drives the builder and its post-build audit.
# Only the explicitly listed default data are bundled.
packaging = json.loads((ROOT / "packaging-data.json").read_text(encoding="utf-8"))
if packaging.get("format") != "coastal-fusion-packaging-v2":
    raise ValueError("Unsupported packaging inventory.")
datas = []
targets = set()
for entry in packaging["internal_files"]:
    relative, target = Path(entry["source"]), Path(entry["target"])
    if any(path.is_absolute() or ".." in path.parts for path in (relative, target)):
        raise ValueError("Packaging paths must remain relative to the project.")
    source = (ROOT / relative).resolve()
    if not source.is_relative_to(ROOT) or not source.is_file():
        raise FileNotFoundError(f"Required package data is missing: {relative}")
    if source.name != target.name or target.as_posix().lower() in targets:
        raise ValueError(f"Ambiguous packaging destination: {target}")
    targets.add(target.as_posix().lower())
    datas.append((str(source), target.parent.as_posix()))
for entry in packaging["workspace_resources"]:
    relative = Path(entry)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"Workspace resource path must remain relative: {relative}")
    source = (ROOT / relative).resolve()
    if not source.is_relative_to(ROOT) or not source.is_file():
        raise FileNotFoundError(f"Required workspace data is missing: {relative}")
    if relative.as_posix().lower() in targets:
        raise ValueError(f"Workspace resource must not also be bundled: {relative}")
# The application records these versions in exported experiments. Import hooks do
# not otherwise guarantee that importlib.metadata can find frozen distributions.
runtime_distributions = (
    "stonesoup", "protobuf", "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6",
    "pyqtgraph", "numpy", "scipy", "matplotlib", "pillow", "colorama", "ordered-set",
    "pymap3d", "rtree", "ruamel.yaml", "utm", "contourpy", "cycler", "fonttools",
    "kiwisolver", "packaging", "pyparsing", "python-dateutil", "six",
)
for package_name in runtime_distributions:
    datas += copy_metadata(package_name)

# Preserve installed notices as text assets, including nested NumPy/SciPy and
# font-library notices. No build tools, compilers or unrelated executables are
# collected as data. PyInstaller's bootloader exception notice is included too.
for package_name in (*runtime_distributions, "pyinstaller"):
    installed = distribution(package_name)
    for entry in installed.files or ():
        relative = Path(str(entry))
        if not relative.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")):
            continue
        if relative.suffix.lower() in {".exe", ".dll", ".pyd", ".py", ".pyc", ".bat", ".cmd", ".ps1"}:
            continue
        source = Path(installed.locate_file(entry))
        if source.is_file():
            safe_parents = [part for part in relative.parent.parts if part not in {".", "..", "/", "\\"}]
            destination = Path("third_party_licenses", package_name, *safe_parents)
            datas.append((str(source), destination.as_posix()))
python_licence = Path(sys.base_prefix) / "LICENSE.txt"
if python_licence.is_file():
    datas.append((str(python_licence), "third_party_licenses/cpython"))
datas = sorted(set(datas))

# Generated SAPIENT files live in namespace packages, without __init__.py files.
# Collect both the discovered namespace and its explicit on-disk message modules.
sapient_modules = collect_submodules("sapient_msg")
sapient_modules += [
    ".".join(path.relative_to(ROOT).with_suffix("").parts)
    for path in (ROOT / "sapient_msg").rglob("*_pb2.py")
]
hiddenimports = sorted(set(sapient_modules + [
    "sapient_msg.proto_options_pb2",
    "coastal_fusion.current_verification",
    "coastal_fusion.resource_diagnostics",
    "stonesoup.types.state",
    "stonesoup.types.detection",
    "stonesoup.types.track",
    "stonesoup.models.measurement.linear",
    "stonesoup.models.measurement.nonlinear",
    "stonesoup.models.transition.linear",
    "matplotlib.backends.backend_agg",
    "matplotlib.backends.backend_pdf",
    "PySide6.QtSvg",
]))

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={"matplotlib": {"backends": ["Agg"]}},
    runtime_hooks=[],
    module_collection_mode={"PySide6": "py", "shiboken6": "py"},
    excludes=[
        "PyQt5", "PyQt6", "PySide2",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
        "pytest", "pytestqt",
        "plotly", "torch", "tensorflow", "IPython", "notebook",
    ],
    noarchive=False,
    optimize=0,
)
# Qt's generic plugin collection includes unused PDF and Virtual Keyboard
# plugins even though the application uses neither.
excluded_binaries = set(packaging["excluded_binary_names"])
analysis.binaries = [entry for entry in analysis.binaries
                     if Path(entry[0]).name.lower() not in excluded_binaries]
# CLI startup sets MPLCONFIGDIR before imports. The one-file Matplotlib hook
# would otherwise create an unnecessary system temporary directory each time.
analysis.scripts = [entry for entry in analysis.scripts
                    if Path(entry[1]).stem != "pyi_rth_mplconfig"]
python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="CoastalFusion",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ASSETS / "app.ico"),
    version=version_resource,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name=identity["version_directory"],
)
