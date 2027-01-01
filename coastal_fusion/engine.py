"""Discrete events, real TCP and shared incremental/batch fusion execution."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from copy import deepcopy
import heapq
from importlib.metadata import PackageNotFoundError, version
import itertools
import math
import platform
import threading
import time as wall_clock
from typing import Callable
from uuid import uuid4

from .config import CONSOLE_PUBLICATION_PERIOD, ScenarioConfig
from . import __version__
from .domain import ReportRecord, RunResult
from .evaluation import GospaEvaluator
from .protocol import SapientCodec, SourceRegistry
from .simulation import ControlledWorld, ReferenceWorld, SourceSimulator
from .tracking import FusionTracker
from .transport import LocalTcpNetwork
from .fusion_cycle import (SOURCE_ORDER, process_pending_groups,
                          expire_tracks, publish_fusion_snapshot, apply_gate_update)
from .temporal import DEFAULT_DATA_GROUP_WAIT, input_gate



class SimulationExecutionError(RuntimeError):
    def __init__(self, message: str, partial_result: RunResult):
        super().__init__(message)
        self.partial_result = partial_result


def _stamp(value: float) -> float:
    return round(float(value), 6)


def _versions() -> dict[str, str]:
    result = {"application": __version__, "python": platform.python_version(), "schema": "BSI Flex 335 v2.0"}
    for package in ("stonesoup", "numpy", "scipy", "protobuf", "grpcio-tools", "PySide6", "pyqtgraph"):
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            pass
    return result


def _execution_failed(error: Exception, result: RunResult, started: float):
    result.state = "failed"
    result.control_messages.append(dict(kind="execution_error", error=str(error)))
    result.wall_duration = wall_clock.perf_counter() - started
    raise SimulationExecutionError(str(error), result) from error


class ExperimentSession:
    """A persistent causal engine stepped by simulated, never wall, time.

    Batch calculation and interactive playback use the same event handlers,
    TCP sockets, source registry, tracker and metrics. Pausing the caller leaves
    those objects and the simulated clock unchanged.
    """

    def __init__(self, config: ScenarioConfig, progress=None, cancel_event=None):
        self.config = deepcopy(config)
        if self.config.temporal_mode == "immediate":
            self.config.fusion_period = CONSOLE_PUBLICATION_PERIOD
        self.config.validate(require_sources=True)
        if self.config.temporal_mode == "available" and self.config.data_group_wait is None:
            self.config.data_group_wait = DEFAULT_DATA_GROUP_WAIT
        self.started = wall_clock.perf_counter()
        self.result = RunResult(f"run-{uuid4().hex[:12]}", self.config.to_dict(), versions=_versions())
        self.result.interactive_events = deepcopy(self.config.control_events)
        self.progress = progress
        self.cancel_event = cancel_event or threading.Event()
        self.time = 0.0
        self.closed = False
        self.network = None
        self.events = []
        self.event_sequence = itertools.count()
        self.pending = []
        self.group_gate = input_gate(self.config.temporal_mode, self.config.data_group_wait)
        self.seen_reports = set()
        self.seen_ais = {}
        self.last_processed_at = None
        self.last_receipt = defaultdict(float)
        self.report_sequences = defaultdict(int)
        self._counts = dict(received=0, admitted=0, rejected=0, dropped=0)
        try:
            if progress:
                progress(0.0)
            if self.cancel_event.is_set():
                self.result.state = "cancelled"
                self.close()
                return
            controlled = self.config.interactive or self.config.control_events or any(
                vessel.waypoints or vessel.birth_time for vessel in self.config.vessels)
            self.world = (ControlledWorld if controlled else ReferenceWorld)(self.config, self.cancel_event)
            self.source_simulator = SourceSimulator(self.config, self.world)
            if self.cancel_event.is_set():
                self.result.state = "cancelled"
                self.close()
                return
            self.sources = sorted((sensor for sensor in self.config.sensors if sensor.enabled),
                                  key=lambda sensor: (SOURCE_ORDER[sensor.kind], sensor.source_id))
            self.encoder = SapientCodec(self.config)
            self.decoder = SapientCodec(self.config)
            self.registry = SourceRegistry(self.decoder, {sensor.source_id: sensor.context() for sensor in self.sources})
            self.evaluator = GospaEvaluator(self.config.metrics, self.config.epoch_datetime)
            for sensor in self.sources:
                count = max(0, int(math.floor((self.end_time - sensor.offset) / sensor.period)) + 1)
                for index in range(count):
                    self._schedule(sensor.offset + index * sensor.period, 0, "generate", sensor)
            count = max(0, int(math.floor((self.end_time - self.config.fusion_start) / self.config.fusion_period)) + 1)
            for index in range(count):
                self._schedule(self.config.fusion_start + index * self.config.fusion_period, 3, "cycle", None)
            if self.config.temporal_mode == "reference" and self.config.cycle_interval is not None:
                count = max(0, int(math.floor((self.end_time-self.config.fusion_start+1e-9)/self.config.cycle_interval))+1)
                for index in range(count):
                    self._schedule(self.config.fusion_start+index*self.config.cycle_interval, 3, "batch", None)
            self.ais_receivers = tuple(sensor for sensor in self.sources if sensor.kind == "ais")
            self._send_nominal_ais = bool(self.ais_receivers and self.source_simulator.nominal_ais_possible())
            if self._send_nominal_ais:
                self._schedule(0.0, 0, "ais_poll", None)
            self._schedule(0.0, 4, "temporal_tick", None)
            self.network = LocalTcpNetwork([sensor.source_id for sensor in self.sources]).__enter__()
            self._bootstrap()
            # Only received and validated public source contexts reach tracking.
            self.tracker = FusionTracker(self.config.tracking, self.registry.contexts,
                                         self.config.epoch_datetime)
        except Exception as error:
            self._fail(error)

    @property
    def done(self):
        return self.closed or self.time >= self.end_time

    @property
    def end_time(self):
        return self.config.duration if self.config.recorded_until is None else self.config.recorded_until

    def _schedule(self, time, priority, kind, data):
        heapq.heappush(self.events, (_stamp(time), priority, next(self.event_sequence), kind, data))

    def _fail(self, error):
        if self.network is not None:
            self.network.close()
        self.closed = True
        _execution_failed(error, self.result, self.started)

    def _bootstrap(self):
        for sensor in self.sources:
            registration = self.encoder.registration(
                sensor, ais_velocity=self._send_nominal_ais and sensor.kind == "ais", ais_profile=sensor.kind == "ais",
            )
            for message in (registration, self.encoder.status(sensor)):
                payload = message.SerializeToString()
                received = self.decoder.parse(self.network.transfer(sensor.source_id, payload))
                self.registry.handle(received, sent_at=0.0, received_at=0.0)
                kind = received.WhichOneof("content")
                self.result.control_messages.append(dict(
                    time=0.0, sent_at=0.0, received_at=0.0, source_id=sensor.source_id, kind=kind,
                    direction="source_to_receiver", payload_bytes=len(payload), message=str(received)))
                if kind == "registration":
                    ack = self.decoder.acknowledgement(sensor.source_id)
                    ack_payload = ack.SerializeToString()
                    accepted = self.encoder.parse(self.network.reply(sensor.source_id, ack_payload))
                    if not accepted.registration_ack.acceptance:
                        raise RuntimeError("The receiver rejected source registration.")
                    self.result.control_messages.append(dict(
                        time=0.0, sent_at=0.0, received_at=0.0, source_id=sensor.source_id,
                        kind="registration_ack", direction="receiver_to_source",
                        payload_bytes=len(ack_payload), message=str(accepted)))

    def advance_to(self, target: float) -> RunResult:
        if not isinstance(target, (int, float)) or not math.isfinite(target):
            raise ValueError("The target simulated time must be finite.")
        if target < self.time - 1e-9:
            raise ValueError("An experiment session cannot move its clock backwards.")
        if self.closed:
            return self.result
        target = _stamp(min(target, self.end_time))
        try:
            last_event_time = None
            while self.events and self.events[0][0] <= target + 1e-9:
                if self.cancel_event.is_set():
                    self.result.state = "cancelled"
                    self.close()
                    return self.result
                current = self.events[0][0]
                publish = False
                batch = False
                maintain = current == target
                while self.events and self.events[0][0] <= current+1e-9:
                    _, _, _, kind, data = heapq.heappop(self.events)
                    self.time = current
                    if kind == "generate":
                        self._generate(current, data)
                    elif kind == "ais_poll":
                        due, next_due = self.source_simulator.nominal_ais_due(current)
                        if due:
                            shared_std = next(sensor.position_std_m for sensor in self.config.sensors if sensor.kind == "ais")
                            for sensor in self.ais_receivers:
                                self._generate(current, sensor, vessel_ids=due, ais_shared_std_m=shared_std)
                        if next_due <= self.end_time + 1e-9:
                            self._schedule(next_due, 0, "ais_poll", None)
                    elif kind == "send":
                        self._send(current, data)
                    elif kind == "receive":
                        self._receive(current, data)
                        maintain = True
                    elif kind == "cycle":
                        publish = True
                    elif kind == "batch":
                        batch = True
                    elif kind == "group_deadline":
                        maintain = True
                    elif kind == "temporal_tick":
                        maintain = True
                        following = _stamp(current+0.1)
                        if following <= self.end_time:
                            self._schedule(following, 4, "temporal_tick", None)
                self._process_time(current, publish=publish, batch=batch, maintain=maintain)
                last_event_time = current
            self.time = target
            if last_event_time != target:
                self._process_time(target, maintain=True)
            self.result.wall_duration = wall_clock.perf_counter() - self.started
            return self.result
        except Exception as error:
            self._fail(error)

    def _touch(self, record):
        # Shared fusion decisions update these in-memory records in place.
        # Reception implements this hook to persist changed records to SQLite.
        pass

    def _generate(self, current, sensor, *, vessel_ids=None, ais_shared_std_m=None):
        if sensor.kind == "ais":
            ids = self.source_simulator.fixed_ais_vessels(current) if vessel_ids is None else vessel_ids
            generated = self.source_simulator.generate(sensor, current, vessel_ids=ids,
                                                       ais_shared_std_m=ais_shared_std_m, send_ais_profile=True)
        else:
            generated = self.source_simulator.generate(sensor, current)
        requested = _stamp(self.source_simulator.requested_delay(sensor, current))
        send_time = _stamp(current + sensor.send_delay)
        batch = []
        for generated_report in generated:
            self.report_sequences[sensor.source_id] += 1
            report_id = self.encoder.report_id(sensor.source_id, current, self.report_sequences[sensor.source_id])
            observation = replace(generated_report.observation, report_id=report_id,
                                  object_id=report_id, sent_at=send_time)
            record = ReportRecord(
                report_id=report_id, source_id=sensor.source_id, kind=sensor.kind, observed_at=current,
                scheduled_send_at=send_time, requested_delay=requested, values=observation.values,
                identity=observation.identity, classification=observation.classification,
                ais_mode=observation.ais_mode, ais_class=observation.ais_class,
                navigation_status=observation.navigation_status, ais_fixed_period=observation.ais_fixed_period)
            self.result.reports.append(record)
            if generated_report.generation_loss:
                record.status = "dropped_generation"
                record.reason = "Configured source loss or blackout."
                self._counts["dropped"] += 1
            else:
                batch.append((observation, record, generated_report.channel_loss))
        if batch:
            if send_time <= self.end_time:
                self._schedule(send_time, 1, "send", (sensor, batch, requested))
            else:
                for _, record, _ in batch:
                    record.status = "pending_outside_interval"
                    record.reason = "Transmission is scheduled after the evaluated interval."

    def _send(self, current, data):
        sensor, batch, requested = data
        private_frames = []
        for observation, record, channel_loss in batch:
            record.sent_at = current
            if channel_loss:
                record.status = "dropped_channel"
                record.reason = "Configured application-level channel loss."
                self._counts["dropped"] += 1
                continue
            try:
                message = self.encoder.detection(observation)
                payload = message.SerializeToString()
            except ValueError as error:
                record.status = "invalid_source"
                record.sent_at = None
                record.decision_at = current
                record.reason = f"Source message validation failed: {error}"
                self._counts["rejected"] += 1
                continue
            frame = self.network.transfer(sensor.source_id, payload)
            record.payload_bytes = len(frame)
            record.message_text = str(message)
            private_frames.append((frame, record))
            record.status = "in_transit"
        if private_frames:
            receipt = _stamp(max(current + requested, self.last_receipt[sensor.source_id]))
            self.last_receipt[sensor.source_id] = receipt
            for _, record in private_frames:
                record.effective_delay = _stamp(receipt - current)
                if receipt > self.end_time:
                    record.status = "pending_outside_interval"
                    record.reason = "Reception is scheduled after the evaluated interval."
            if receipt <= self.end_time:
                self._schedule(receipt, 2, "receive", private_frames)

    def _receive(self, current, frames):
        for frame, record in frames:
            record.received_at = current
            self._counts["received"] += 1
            try:
                message = self.decoder.parse(frame)
                observation = self.registry.handle(message, None, current)
                if observation is None:
                    raise ValueError("A detection frame did not contain an observation.")
                key = (observation.source_id, observation.report_id)
                if key in self.seen_reports:
                    raise ValueError("Duplicate source/report identifier.")
                self.seen_reports.add(key)
                if observation.kind == "ais":
                    record.ais_mode = observation.ais_mode
                    record.ais_class = observation.ais_class
                    record.navigation_status = observation.navigation_status
                    record.ais_fixed_period = observation.ais_fixed_period
                    record.velocity_enu = observation.velocity_enu
                    record.velocity_std_enu = observation.velocity_std_enu
                record.values = observation.values
                record.identity = observation.identity
                record.classification = observation.classification
                record.status = "pending_fusion"
                if self.group_gate is None:
                    self.pending.append((observation, record))
                else:
                    apply_gate_update(self, self.group_gate.receive(observation, record, now=current))
            except ValueError as error:
                record.status = "invalid"
                record.decision_at = current
                record.reason = str(error)
                self._counts["rejected"] += 1

    def _process_time(self, current, *, publish=False, batch=False, maintain=False):
        """Process available inputs, check lifetime, then publish in that order."""
        if self.group_gate is not None:
            self.pending = apply_gate_update(self, self.group_gate.advance(current))
        if self.pending and (self.group_gate is not None or batch or (publish and self.config.cycle_interval is None)):
            process_pending_groups(self, current)
            maintain = True
        if maintain or publish:
            expire_tracks(self, current, pending=self.pending)
        if publish:
            publish_fusion_snapshot(self, current, self.world.at, self.evaluator)
        deadline = self.group_gate.next_deadline if self.group_gate is not None else None
        if deadline is not None and current < deadline <= self.end_time:
            if not any(event[3] == "group_deadline" and abs(event[0]-deadline) <= 1e-9 for event in self.events):
                self._schedule(deadline, 3, "group_deadline", None)

    def close(self, state=None):
        if not self.closed:
            if self.network is not None:
                self.network.close()
            self.closed = True
        if state is not None and self.result.state != "failed":
            self.result.state = state
        self.result.configuration = self.config.to_dict()
        self.result.wall_duration = wall_clock.perf_counter() - self.started
        return self.result


def run_experiment(config: ScenarioConfig, progress: Callable[[float], None] | None = None,
                   cancel_event: threading.Event | None = None) -> RunResult:
    """Calculate all configured events using the same engine as Live sessions."""
    session = ExperimentSession(config, progress, cancel_event)
    try:
        result = session.advance_to(session.end_time)
        if progress and result.state == "completed":
            progress(1.0)
        return result
    except SimulationExecutionError:
        raise
    except Exception as error:
        session._fail(error)
    finally:
        session.close()
