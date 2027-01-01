"""Read session summaries and permanently remove selected closed recordings."""
from pathlib import Path
import os

from .project_paths import recordings_directory, require_within
from .recording import RecordingReader


def _sidecars(path):
    return tuple(path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal"))


def recording_size(path):
    path = Path(path)
    return sum(p.stat().st_size for p in (path, *_sidecars(path)) if p.is_file())


def list_recordings(directory):
    rows, errors = [], []
    directory = Path(directory).resolve()
    paths = (path for path in directory.rglob("*.sqlite") if path.resolve().is_relative_to(directory))
    for path in sorted(paths, key=lambda p:p.stat().st_mtime, reverse=True):
        try:
            with RecordingReader(path) as reader:
                metadata = reader.metadata
                rows.append({"path":path.resolve(), "session_id":metadata["session_id"],
                    "session_name":metadata.get("session_name") or path.stem,
                    "execution_count":len(reader.executions()),
                    "state":metadata.get("state", "unknown"), "bytes":recording_size(path),
                    "reports":reader.report_count, "snapshots":reader.snapshot_count,
                    "reference":reader.has_recorded_reference})
        except Exception as error:
            errors.append(f"{path.name}: {error}")
    return rows, errors


def delete_recordings(paths, directory, *, protected=()):
    """Validate the entire selection before deleting any recording files."""
    directory = require_within(directory, recordings_directory())
    protected = {Path(path).resolve() for path in protected if path}
    sessions = [_validated_recording_files(path, directory, protected)
                for path in dict.fromkeys(Path(path).resolve() for path in paths)]
    for path, sidecars in sessions:
        # A concurrent reader may have reopened the database since validation.
        # Let deletion of the database fail before touching its WAL or journal.
        path.unlink()
        for sidecar in sidecars:
            sidecar.unlink(missing_ok=True)


def _validated_recording_files(path, directory, protected):
    if not path.is_relative_to(directory) or path.suffix.lower() != ".sqlite":
        raise ValueError("Choose a session inside the configured recording directory.")
    if path in protected:
        raise ValueError("Stop reception and close this recording in Analysis before removing it.")
    sidecars = _sidecars(path)
    if any(p.resolve() != p for p in sidecars):
        raise ValueError("Recording files cannot point to another location.")
    with RecordingReader(path):
        pass
    if os.name == "nt":
        for file in (path, *sidecars):
            if file.is_file():
                _ensure_closed_on_windows(file)
    return path, sidecars


def _ensure_closed_on_windows(path):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise OSError("The recording is open in another process; no file was removed.")
    kernel.CloseHandle(handle)
