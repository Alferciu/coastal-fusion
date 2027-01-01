"""External editable scenarios, one demonstration and local recordings."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from . import i18n
from .config import ScenarioConfig
from .project_paths import data_root, recordings_directory, require_within, scenario_directory


@dataclass(frozen=True)
class CatalogEntry:
    name: str
    path: Path


class LibraryComboBox(QtWidgets.QComboBox):
    """Refresh dynamic file lists before opening and preserve literal names."""

    opening = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("literal_combo_items", True)

    def showPopup(self):
        self.opening.emit()
        super().showPopup()


class ScenarioCatalog:
    """Locate files without creating user folders until explicitly requested."""

    def __init__(self, user_root=None):
        project = data_root()
        self.user_root = Path(user_root).resolve() if user_root is not None else scenario_directory()
        self.bundled_root = self.user_root if user_root is not None else require_within("scenarios", project)
        self.own_dir = require_within("Own", self.user_root)
        self.recordings_dir = self.user_root / "Recordings" if user_root is not None else recordings_directory()
        self.demonstration_path = require_within("scenarios/Examples/cartagena_demonstration.json", project)

    def ensure_directory(self, category: str) -> Path:
        folder = {"own": self.own_dir, "recordings": self.recordings_dir}[category]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def list_own(self) -> list[CatalogEntry]:
        """Discover valid current-format scenarios without creating folders."""
        return self._list(self.own_dir.glob("*.json"))

    @property
    def scenario_directory(self) -> Path:
        value = i18n.settings().value("scenarioDirectory", "")
        if value:
            path = Path(value).resolve()
            if self._in_library(path) and path.is_dir():
                return path
        return self.user_root

    @property
    def open_directory(self) -> Path:
        selected = self.scenario_directory
        return selected if selected.is_dir() else self.bundled_root

    def set_scenario_directory(self, path) -> None:
        path = Path(path).resolve()
        if not self._in_library(path):
            raise ValueError(f"Choose a path inside {self.user_root} or {self.bundled_root}.")
        i18n.settings().setValue("scenarioDirectory", str(path))

    def save_path(self, path) -> Path:
        return require_within(path, self.user_root)

    def list_library(self) -> list[CatalogEntry]:
        directory = self.scenario_directory
        roots = dict.fromkeys((directory, self.bundled_root)) if directory == self.user_root else (directory,)
        paths = (path for root in roots for path in root.rglob("*.json")
                 if path.relative_to(root).parts[0].casefold() != "historical")
        return self._list(paths)

    def _in_library(self, path):
        return path.is_relative_to(self.user_root) or path.is_relative_to(self.bundled_root)

    def _list(self, paths) -> list[CatalogEntry]:
        entries = []
        for path in paths:
            try:
                path = path.resolve()
                if not self._in_library(path):
                    continue
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and "sensors" in data and "vessels" in data:
                    config = ScenarioConfig.from_dict(ScenarioConfig.scenario_fields(data))
                    entries.append(CatalogEntry(config.name or path.stem, path.resolve()))
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return sorted(entries, key=lambda entry: (entry.name.casefold(), str(entry.path).casefold()))

    def recent(self) -> list[Path]:
        values = i18n.settings().value("files/recent_scenarios", [])
        if isinstance(values, str):
            values = [values]
        paths = [Path(value).resolve() for value in values or []]
        return [path for path in paths if path.is_file()]

    def add_recent(self, path) -> None:
        resolved = Path(path).resolve()
        values = [resolved, *(item for item in self.recent() if item != resolved)][:12]
        i18n.settings().setValue("files/recent_scenarios", [str(item) for item in values])

