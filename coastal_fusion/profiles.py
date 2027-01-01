"""Validated external commercial sensor profiles with explicit modelling assumptions."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
import math
from pathlib import Path, PureWindowsPath
import re
from uuid import uuid4

from .config import ScenarioConfig, SensorConfig
from .project_paths import data_root, require_within

PROFILE_FIELDS = {"period", "max_range_m", "fov_deg", "bearing_std_deg", "range_std_m", "position_std_m",
                  "classification_accuracy", "classification_confidence"}


def profile_directory():
    """Return the external library, editable without a rebuild."""
    return require_within("profiles", data_root())


@dataclass(frozen=True)
class SensorProfile:
    data: dict
    path: Path

    @classmethod
    def load(cls, path):
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("schema_version") != 1:
            raise ValueError("Sensor profile schema_version must be 1.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,79}", data.get("id", "")):
            raise ValueError("Invalid sensor profile identifier.")
        if data.get("kind") not in {"radar", "ais", "eoir"}:
            raise ValueError("Invalid sensor profile category.")
        if not all(isinstance(data.get(key), str) and data[key].strip() for key in ("manufacturer", "model")):
            raise ValueError("Profile manufacturer and model are required.")
        if not isinstance(data.get("sources"), list) or not data["sources"]:
            raise ValueError("A commercial profile needs a technical source.")
        for source in data["sources"]:
            if not isinstance(source, dict) or not all(isinstance(source.get(key), str) and source[key]
                    for key in ("title", "url", "accessed")) or not source["url"].startswith("https://"):
                raise ValueError("Each profile source needs its title, HTTPS URL and access date.")
        verified = data.get("verified_parameters", {})
        assumptions = data.get("simulation_assumptions", {})
        if not isinstance(verified, dict) or not isinstance(assumptions, dict) or verified.keys() & assumptions.keys():
            raise ValueError("Verified values and simulation assumptions must be separate.")
        for key, record in {**verified, **assumptions}.items():
            if key not in PROFILE_FIELDS or not isinstance(record, dict):
                raise ValueError("Unsupported sensor profile parameter.")
            value = record.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("Profile values must be finite numbers.")
            if key in verified:
                if not isinstance(record.get("source"), int) or not 0 <= record["source"] < len(data["sources"]) or not record.get("meaning"):
                    raise ValueError("Verified parameters need source index and meaning.")
            elif not isinstance(record.get("reason"), str) or not record["reason"]:
                raise ValueError("Simulation assumptions need an explicit reason.")
        profile = cls(deepcopy(data), path.resolve())
        ScenarioConfig(sensors=[profile.new_sensor()]).validate()
        return profile

    @property
    def identifier(self):
        return self.data["id"]

    @property
    def label(self):
        return f"{self.data['manufacturer']} {self.data['model']}"

    @property
    def origin(self):
        return "Bundled profile" if self.path.is_relative_to(profile_directory().resolve()) else "Personal profile"

    def display_path(self, home):
        """Display a relative library path or just an external file's name."""
        home = Path(home).resolve()
        if not self.path.is_relative_to(home):
            return self.path.name
        name = "Profiles" if home == profile_directory().resolve() else home.name
        return str(PureWindowsPath(name, self.path.relative_to(home)))

    def new_sensor(self):
        values = {key: record["value"] for group in ("verified_parameters", "simulation_assumptions")
                  for key, record in self.data.get(group, {}).items()}
        return SensorConfig(kind=self.data["kind"], name=self.label, node_id=str(uuid4()),
                            profile_id=self.identifier, **values)


def discover_profiles(directory=None, *, user_directory=None):
    profiles, errors, seen = [], [], set()
    directories = [Path(directory) if directory is not None else profile_directory()]
    if user_directory is not None:
        directories = [profile_directory(), Path(user_directory)]
    directories = list(dict.fromkeys(path.resolve() for path in directories))
    for path in [file for directory in directories for file in sorted(directory.rglob("*.json"))]:
        try:
            profile = SensorProfile.load(path)
            if profile.identifier in seen:
                raise ValueError("Duplicate sensor profile identifier.")
            seen.add(profile.identifier)
            profiles.append(profile)
        except (OSError, ValueError, TypeError, KeyError) as error:
            errors.append(f"{path.name}: {error}")
    profiles.sort(key=lambda profile: (profile.label.casefold(), profile.path.name.casefold()))
    return profiles, errors
