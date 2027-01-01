"""Locate bundled resources and the writable data of this installation."""

import os
from pathlib import Path
import sys

BATCH_EXPORT_DIRECTORY = "tablas-y-figuras"


def _installation_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _shared_directory() -> Path | None:
    """A source checkout may opt into an existing sibling data directory."""
    if getattr(sys, "frozen", False) or os.environ.get("COASTAL_FUSION_DATA_DIR"):
        return None
    root = _installation_directory()
    marker = root / ".coastal-workspace"
    if not marker.is_file():
        return None
    name = marker.read_text(encoding="utf-8-sig").strip()
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("Expected a sibling directory name in .coastal-workspace.")
    directory = (root.parent / name).resolve()
    if directory.parent != root.parent or directory == root or not directory.is_dir():
        raise ValueError("The shared data directory is unavailable.")
    return directory


def workspace_root() -> Path:
    """Return the local project root for maintenance and verification tools."""
    shared = _shared_directory()
    return shared.parent if shared is not None else _installation_directory()


def _user_data_directory() -> Path:
    override = os.environ.get("COASTAL_FUSION_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return _shared_directory() or _installation_directory() / "CoastalFusion-data"


def require_within(path, root: Path) -> Path:
    """Resolve relative choices against their project folder and reject escapes."""
    root = root.resolve()
    try:
        resolved = (root / Path(path)).resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError("The selected path is not a valid project path.") from error
    if not resolved.is_relative_to(root):
        raise ValueError(f"Choose a path inside {root}.")
    return resolved


def data_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS).resolve()
    return _installation_directory()


def scenario_directory() -> Path:
    if os.environ.get("COASTAL_FUSION_DATA_DIR") or getattr(sys, "frozen", False):
        return _user_data_directory() / "scenarios"
    return data_root() / "scenarios"


def recordings_directory() -> Path:
    return require_within("recordings", _user_data_directory())


def individual_recordings_directory() -> Path:
    return require_within("Individuales", recordings_directory())


def batch_directory() -> Path:
    return require_within("Lotes", recordings_directory())


def configuration_directory() -> Path:
    name = "Configuracion" if _shared_directory() is not None else "configuration"
    return require_within(name, _user_data_directory())


def preferred_directory(value, fallback: Path, root: Path | None = None) -> Path:
    """Use a stored directory only when it remains inside its allowed root."""
    if value:
        try:
            resolved = require_within(value, workspace_root() if root is None else root)
            if resolved.is_dir():
                return resolved
        except ValueError:
            pass
    return fallback


def configure_runtime() -> None:
    """Keep optional Matplotlib caches with the application's local data."""
    os.environ["MPLCONFIGDIR"] = str(require_within("matplotlib", configuration_directory()))
