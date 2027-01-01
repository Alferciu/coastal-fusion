"""Explicit local simulation clock control, separate from the SAPIENT port.

These framed JSON commands are an application protocol, not BSI Flex messages.
They never carry vessel states or reference identities into reception.
"""
from __future__ import annotations

from dataclasses import asdict
import json
import socket
import threading

from .ais_profile import parse_ais_profile
from .config import CONSOLE_PUBLICATION_PERIOD, MetricConfig, TrackingConfig
from .transport import send_payload, receive_payload


def public_configuration(configuration=None):
    data = configuration.to_dict() if hasattr(configuration, "to_dict") else dict(configuration or {})
    defaults = {"epoch": "2026-01-01T00:00:00+00:00", "origin_latitude": 36.5,
                "origin_longitude": -6.25, "origin_height": 0.0,
                "fusion_period": 5.0, "fusion_start": 0.0}
    result = {key: data.get(key, value) for key, value in defaults.items()}
    for key, default in (("temporal_mode", "reference"), ("data_group_wait", None)):
        if key in data or data.get("temporal_mode", "reference") != "reference":
            result[key] = data.get(key, default)
    if "cycle_interval" in data:
        result["cycle_interval"] = data["cycle_interval"]
    if result.get("temporal_mode") == "immediate":
        result.update(fusion_period=CONSOLE_PUBLICATION_PERIOD, cycle_interval=None, data_group_wait=None)
    result["name"] = str(data.get("name", "Independent reception"))
    result["tracking"] = asdict(TrackingConfig.from_dict(data.get("tracking", {})))
    result["metrics"] = {**asdict(MetricConfig()), **data.get("metrics", {})}
    allowed = {"kind", "name", "node_id", "east", "north", "heading_deg", "bearing_std_deg",
               "range_std_m", "position_std_m", "fov_deg", "max_range_m", "period"}
    result["sensors"] = [{key: value for key, value in source.items() if key in allowed}
                         for source in data.get("sensors", [])]
    result["map_settings"] = {"kind": "iberia"}
    # No recursive copy of arbitrary metadata can reintroduce private reality.
    return result


def validate_ais_profiles(value, sent_reports, limit):
    """Accept profiles only for reports declared in this bounded local step."""
    if not isinstance(value, dict):
        raise ValueError("AIS report metadata must be keyed by source and report.")
    profiles = {}
    count = 0
    for node, reports in value.items():
        if node not in sent_reports or not isinstance(reports, dict):
            raise ValueError("AIS metadata is missing its declared source.")
        count += len(reports)
        if count > limit:
            raise ValueError("AIS report metadata exceeds the step capacity.")
        for report, profile in reports.items():
            if report not in sent_reports[node]:
                raise ValueError("AIS metadata is missing its declared report.")
            profiles[node, report] = parse_ais_profile(profile)
    return profiles


class SessionClient:
    def __init__(self, endpoint, timeout=15, connect_timeout=None):
        self.endpoint = tuple(endpoint)
        self.timeout = timeout
        self.connection = socket.create_connection(self.endpoint, timeout=timeout if connect_timeout is None else connect_timeout)
        self.connection.settimeout(timeout)
        self.lock = threading.Lock()
        self.session_id = None
        self.recording_path = None
        self.execution_id = None
        self.execution_number = None
        self.session_offset = 0.0
        self.test_mode = None
        self.desktop_processing = False
        self.causal_input = False

    def _call(self, action, **values):
        with self.lock:
            send_payload(self.connection, json.dumps({"action": action, "session_id": self.session_id, **values},
                                                    allow_nan=False).encode("utf-8"))
            reply = json.loads(receive_payload(self.connection).decode("utf-8"))
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "Session command failed."))
        return reply["result"]

    def begin(self, configuration=None, session_id=None, *, start_time=0.0, rate=1.0, clock_only=False):
        if clock_only:
            data = configuration.to_dict() if hasattr(configuration, "to_dict") else dict(configuration or {})
            public = {key: data[key] for key in ("epoch", "name") if key in data}
        else:
            public = public_configuration(configuration)
        response = self._call("begin", public_config=public, requested_session_id=session_id,
                              start_time=float(start_time), rate=float(rate))
        self.session_id = response["session_id"]
        self.recording_path = response["recording_path"]
        self.execution_id = response["execution_id"]
        self.execution_number = response["execution_number"]
        self.session_offset = response["session_offset"]
        self.test_mode = response["test_mode"]
        self.desktop_processing = response.get("desktop_processing", False)
        self.causal_input = response.get("causal_input", False)
        return response

    def begin_step(self, time, sent_times_by_report=None, *, ais_metadata_by_report=None):
        if self.causal_input:
            if sent_times_by_report or ais_metadata_by_report:
                raise ValueError("Causal steps accept only the receiver clock.")
            return self._call("begin_step", time=float(time))
        values = {"time": float(time), "sent_times_by_report": sent_times_by_report or {}}
        if ais_metadata_by_report:
            profiles = {}
            for (source_id, report_id), profile in ais_metadata_by_report.items():
                profiles.setdefault(source_id, {})[report_id] = profile
            values["ais_metadata_by_report"] = profiles
        return self._call("begin_step", **values)

    def commit_step(self, time, expected_counts=None):
        return self._call("commit_step", time=float(time), expected_counts=expected_counts or {})

    def pause(self, paused=True, time=None):
        response = self._call("pause", paused=bool(paused), time=time)
        if "session_offset" in response:
            self.session_offset = response["session_offset"]
        return response

    def end(self, time=None, *, pace_tail=False):
        fields = {"pace_tail": True} if pace_tail else {}
        return self._call("end", time=time, **fields)

    def rate(self, value, time):
        return self._call("rate", rate=float(value), time=float(time))

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
