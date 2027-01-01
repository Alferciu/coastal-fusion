"""Public AIS report metadata outside the BSI Flex measurement fields."""

from dataclasses import dataclass, replace
import json
import math
from sys import float_info

from .ais_cadence import AIS_CLASSES, AIS_NAVIGATION_STATUSES
from .domain import Observation


CAPABILITY_CATEGORY = "coastal-fusion"
CAPABILITY_TYPE = "ais-report-profile"
CAPABILITY_VERSION = "1"
_WIRE_PREFIX = f"{CAPABILITY_CATEGORY}/{CAPABILITY_TYPE}/{CAPABILITY_VERSION} "
_MAX_PROFILE_LENGTH = 512


@dataclass(frozen=True)
class AisReportProfile:
    mode: str
    equipment_class: str | None = None
    navigation_status: str | None = None
    fixed_period: float | None = None

    def apply(self, observation: Observation) -> Observation:
        if observation.kind != "ais":
            raise ValueError("AIS metadata requires an AIS report.")
        return replace(
            observation, ais_mode=self.mode, ais_class=self.equipment_class,
            navigation_status=self.navigation_status, ais_fixed_period=self.fixed_period,
        )


def parse_ais_profile(profile) -> AisReportProfile:
    if not isinstance(profile, dict):
        raise ValueError("Invalid AIS report profile.")
    mode = profile.get("mode")
    if mode == "fixed" and profile.keys() <= {"mode", "period_seconds"}:
        period = profile.get("period_seconds")
        if period is None:
            return AisReportProfile("fixed")
        if (type(period) in (int, float) and 0 < period <= float_info.max
                and math.isfinite(period)):
            return AisReportProfile("fixed", fixed_period=float(period))
    if mode == "nominal" and profile.keys() <= {"mode", "equipment_class", "navigation_status"}:
        equipment = profile.get("equipment_class")
        navigation = profile.get("navigation_status")
        if equipment in AIS_CLASSES and (navigation is None or (
                equipment == "A" and isinstance(navigation, str) and navigation in AIS_NAVIGATION_STATUSES)):
            return AisReportProfile("nominal", equipment, navigation)
    raise ValueError("Invalid AIS report profile.")


def ais_report_profile(observation: Observation) -> dict | None:
    if observation.kind != "ais" or observation.ais_mode is None:
        return None
    if observation.ais_mode == "fixed":
        profile = {"mode": "fixed"}
        if observation.ais_fixed_period is not None:
            profile["period_seconds"] = observation.ais_fixed_period
    else:
        profile = {"mode": observation.ais_mode, "equipment_class": observation.ais_class}
        if observation.navigation_status is not None:
            profile["navigation_status"] = observation.navigation_status
    parse_ais_profile(profile)
    return profile


def encode_ais_profile(observation: Observation) -> str | None:
    profile = ais_report_profile(observation)
    if profile is None:
        return None
    return _WIRE_PREFIX + json.dumps(profile, separators=(",", ":"), allow_nan=False)


def decode_ais_profile(additional_information: str) -> AisReportProfile | None:
    """Optional metadata must not invalidate an otherwise valid measurement."""
    if len(additional_information) > _MAX_PROFILE_LENGTH or not additional_information.startswith(_WIRE_PREFIX):
        return None
    try:
        return parse_ais_profile(json.loads(additional_information[len(_WIRE_PREFIX):]))
    except (ValueError, RecursionError):
        return None
