"""Independent pure-Python simulated sources writing official SAPIENT over TCP.

The receiver owns association and tracking. This module has no Qt, tracker or
evaluation imports. Optional evaluation is a separate sink that receives the
published receiver frames and private reference, never receiver input.
"""

from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone
import heapq
import ipaddress
import itertools
import json
import math
from pathlib import Path
import socket
import select
import threading
import time
from uuid import uuid4

from .config import ScenarioConfig, VesselConfig
from .ais_profile import ais_report_profile
from .live_reference import LiveReferenceWriter
from .protocol import SapientCodec
from .simulation import ControlledWorld, ReferenceWorld, SourceSimulator
from .simulation_options import SimulationOptions
from .transport import IO_TIMEOUT, send_payload, receive_payload


SOURCE_ORDER = {"radar": 0, "ais": 1, "eoir": 2}


def _stamp(value):
    return round(float(value), 6)


def _endpoint(value):
    if isinstance(value, str):
        host, port = value.rsplit(":", 1)
    else:
        host, port = value
    if host == "localhost":
        host = "127.0.0.1"
    if not ipaddress.ip_address(host).is_loopback:
        raise ValueError("Simulator connections are limited to loopback.")
    port = int(port)
    if not 1 <= port <= 65535:
        raise ValueError("A valid receiver port is required.")
    return host, port


class SimulatorService:
    """One simulator session, paced independently of its logical event clock.

    ``rate=0`` runs unpaced for reproducible integration tests. Normal callers
    use ``start()``; tests can use ``start(background=False)`` and ``step_to``.
    Reset returns to prepared and does not start either service automatically.
    """

    def __init__(self, config: ScenarioConfig, endpoint, control_endpoint, *, continuous=False,
                 rate=1.0, clock_step=0.1, history_limit=2000, max_pending_events=100000,
                 max_vessels=1000, log_path=None, evaluation_sink=None, repeat=False,
                 causal_input=False, simulated_clock=True, reference_sink=None, stop_at=None,
                 live_reference_target=None):
        config.validate()
        self.options = SimulationOptions(continuous, rate, clock_step, history_limit, max_pending_events, max_vessels, repeat)
        self.options.validate()
        if causal_input and not simulated_clock and rate != 1.0:
            raise ValueError("Normal mode permits only 1x simulation.")
        if len(config.vessels) > max_vessels:
            raise ValueError("The simulator vessel capacity has been reached.")
        if stop_at is not None and (continuous or repeat or isinstance(stop_at, bool)
                                    or not isinstance(stop_at, (int, float)) or not math.isfinite(stop_at)
                                    or not 0 <= stop_at <= config.duration):
            raise ValueError("A capture end must be inside a finite scenario.")
        self._stop_at = None if stop_at is None else _stamp(stop_at)
        self._initial_config = deepcopy(config)
        self._config = deepcopy(config)
        self.causal_input = causal_input
        self.simulated_clock = simulated_clock
        self.endpoint = None if causal_input and endpoint is None else _endpoint(endpoint)
        self.control_endpoint = None if control_endpoint is None else _endpoint(control_endpoint)
        self.log_path = Path(log_path) if log_path else None
        self.evaluation_sink = evaluation_sink
        self.reference_sink = reference_sink
        self._live_reference_target = live_reference_target
        self._live_reference = LiveReferenceWriter() if live_reference_target is not None else None
        self._normal_reference_clock = None
        self._condition = threading.Condition(threading.RLock())
        self._thread = None
        self._state = "prepared"
        self._error = ""
        self._time = 0.0
        self._rate = float(rate)
        self._rate_revision = 0
        self._stop_requested = False
        self._pace_stop_tail = False
        self._world = None
        self._session = None
        self._last_causal_step = None
        self._connections = {}
        self._log_file = None
        self._truth = ()
        self._events = []
        self._sequence = itertools.count()
        self._source_sequences = defaultdict(int)
        self._last_receipt = defaultdict(float)
        self._records = deque(maxlen=history_limit)
        self._commands = deque(maxlen=history_limit)
        self._snapshot_times = deque(maxlen=history_limit)
        self.session_id = None
        self.execution_id = None
        self.surveillance_session_id = None
        self.session_offset = 0.0
        self._source_enabled = {}
        self._connection_state = "disconnected"
        self._connection_error = ""
        self._next_connection_attempt = 0.0
        self._attempted_begin = False
        self._connected_since = 0.0
        self._display_lock = threading.Lock()
        self._display_configuration_key = None
        self._display_configuration = None
        self._display_view = None
        self._display_committed = {"time": 0.0, "truth": (), "evaluation_count": 0}
        self._publish_display(committed=True)

    @property
    def state(self):
        with self._condition:
            return self._state

    @property
    def error(self):
        with self._condition:
            return self._error

    @property
    def running(self):
        return self.state in {"running", "paused"}

    @property
    def paused(self):
        return self.state == "paused"

    @property
    def current_time(self):
        with self._condition:
            return self._time

    @property
    def recording_path(self):
        """Local SQLite selected by the active simulated-clock receiver."""
        with self._condition:
            return self._session.recording_path if self._session is not None else None

    @property
    def configuration(self):
        with self._condition:
            return deepcopy(self._config)

    @property
    def config(self):
        return self.configuration

    @property
    def truth_snapshot(self):
        with self._condition:
            return tuple(self._truth)

    @property
    def connection_state(self):
        with self._condition:
            return self._connection_state

    @property
    def connection_error(self):
        with self._condition:
            return self._connection_error

    def presentation_view(self):
        """One atomic, detached display sample; never an input to tracking."""
        with self._condition:
            return {"time": self._time, "truth": tuple(self._truth), "configuration": deepcopy(self._config),
                    "state": self._state, "connection_state": self._connection_state,
                    "connection_error": self._connection_error}

    def display_snapshot(self):
        """Read the last committed GUI sample without the simulation condition.

        The worker never modifies a published sample or its private configuration
        copy. Only fetching its pointer uses this short, separate lock; the
        caller's mutable configuration is detached after releasing that lock.
        A busy scientific/TCP step leaves the previous complete time/truth pair
        available. Existing synchronous getters retain their original contract.
        """
        with self._display_lock:
            sample = self._display_view
        return {**sample, "configuration": deepcopy(sample["configuration"])}

    def _publish_display(self, *, committed=False):
        """Publish under the worker condition, after a complete step/transition."""
        key = (id(self._config), len(self._config.control_events))
        if key != self._display_configuration_key:
            configuration = deepcopy(self._config)
            self._display_configuration = configuration
            self._display_configuration_key = key
        if committed:
            self._display_committed = {"time": self._time, "truth": tuple(self._truth),
                "evaluation_count": 0 if self._state == "prepared" else getattr(self.evaluation_sink, "count", 0)}
        sample = {**self._display_committed, "configuration": self._display_configuration, "state": self._state,
            "error": self._error, "connection_state": self._connection_state,
            "connection_error": self._connection_error, "session_id": self.surveillance_session_id,
            "execution_id": self.execution_id, "session_offset": self.session_offset,
            "destination": self.endpoint,
            "reference_error": self._live_reference.error if self._live_reference is not None else "",
            "execution_mode": self.execution_mode, "rate": self._rate}
        with self._display_lock:
            self._display_view = sample

    def set_destination(self, endpoint, control_endpoint, *, console_processing=None):
        """Select a listening receiver without starting it or rewinding the world."""
        endpoint = None if self.causal_input and endpoint is None else _endpoint(endpoint)
        control_endpoint = None if control_endpoint is None else _endpoint(control_endpoint)
        with self._condition:
            new_console = console_processing is not None
            changed = endpoint != self.endpoint or control_endpoint != self.control_endpoint
            if (changed or new_console) and (self._session is not None or self._connections):
                if self.causal_input:
                    self._end_transport(pace_tail=True)
                    self._connection_state, self._connection_error = "waiting", ""
                else:
                    self._disconnect_transport("destination_changed")
            elif self._session is not None or self._connections:
                self._probe_transport()
            self.endpoint, self.control_endpoint = endpoint, control_endpoint
            if new_console:
                mode, cycle_interval = console_processing
                for config in (self._config, self._initial_config):
                    config.temporal_mode = mode
                    config.cycle_interval = cycle_interval if mode == "reference" else None
                # The new reception starts with its own publication times.
                self._snapshot_times.clear()
                self._display_configuration_key = None
            self._next_connection_attempt = 0.0
            self._condition.notify_all()
            self._publish_display()

    @property
    def recent_reports(self):
        with self._condition:
            return tuple(deepcopy(self._records))

    @property
    def commands(self):
        with self._condition:
            return tuple(deepcopy(self._commands))

    @property
    def pending_event_count(self):
        with self._condition:
            return len(self._events)

    def _log(self, event_type, **content):
        event = {"event": event_type, **content}
        if self.evaluation_sink is not None and hasattr(self.evaluation_sink, "log_event"):
            self.evaluation_sink.log_event(event)
        if self._log_file is not None:
            self._log_file.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
            self._log_file.flush()

    def _schedule(self, when, priority, kind, content):
        when = _stamp(when)
        if len(self._events) >= self.options.max_pending_events:
            raise RuntimeError("The simulator pending-event limit has been reached.")
        heapq.heappush(self._events, (when, priority, next(self._sequence), kind, content))
        return True

    def start(self, *, background=True):
        with self._condition:
            if self._state != "prepared":
                raise RuntimeError("Reset the simulator before starting another session.")
            self._config.validate(require_sources=True)
            self._state = "running"
            self._stop_requested = False
            self._publish_display()
            if background:
                self._thread = threading.Thread(target=self._run, name="coastal-simulator", daemon=True)
                self._thread.start()
            else:
                try:
                    self._initialize()
                except Exception as error:
                    self._failed(error)
                    raise
        return self

    def _initialize(self):
        self.execution_id = str(uuid4())
        self.session_id = self.execution_id
        self._connection_state = "waiting"
        if self.evaluation_sink is None and not self.causal_input:
            from .simulation_evaluation import SimulationEvaluator
            self.evaluation_sink = SimulationEvaluator(self._config, self.options.history_limit)
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            destination = self.log_path
            if destination.exists():
                destination = destination.with_name(destination.stem + "-" + self.session_id + destination.suffix)
            self._log_file = destination.open("x", encoding="utf-8")
        self._log("session", session_id=self.session_id, configuration=self._config.to_dict(),
                  options=asdict(self.options))
        controlled = self.options.continuous or self._config.interactive or self._config.control_events or any(
            vessel.waypoints or vessel.birth_time for vessel in self._config.vessels)
        self._world = (ControlledWorld(self._config, history_limit=self.options.history_limit)
                       if controlled else ReferenceWorld(self._config))
        self._generator = SourceSimulator(self._config, self._world)
        if self.causal_input and not self.simulated_clock:
            epoch = datetime.now(timezone.utc)
            self._wire_started_at = time.monotonic()
            self._codec = SapientCodec(replace(self._config, epoch=epoch.isoformat()))
        else:
            self._codec = SapientCodec(self._config)
        self._sources = sorted(self._config.sensors,
                               key=lambda sensor: (SOURCE_ORDER[sensor.kind], sensor.source_id))
        self._source_enabled = {sensor.source_id: sensor.enabled for sensor in self._sources}
        for sensor in self._sources:
            self._schedule(sensor.offset, 0, "generate", (sensor, 0))
        if any(sensor.kind == "ais" for sensor in self._sources):
            self._schedule(0.0, 0, "ais_poll", None)
        for event in self._config.control_events:
            if event["action"] == "source_availability":
                self._schedule(event["time"], -1, "source_availability", event)
        self._schedule(self._config.fusion_start, 3, "cycle", 0)
        self._schedule(0.0, 4, "heartbeat", 0)
        self._advance_event_time(0.0, bootstrap=True)
        self._publish_display(committed=True)

    def _generate(self, current, sensor, index):
        if self._source_enabled.get(sensor.source_id, False):
            fixed = self._generator.fixed_ais_vessels(current) if sensor.kind == "ais" else None
            generated = self._generator.generate(sensor, current, vessel_ids=fixed,
                                                 available_override=True, send_ais_profile=True)
            self._generate_products(current, sensor, generated)
        self._schedule(sensor.offset + (index + 1) * sensor.period, 0, "generate", (sensor, index + 1))

    def _vessels(self):
        if isinstance(self._world, ControlledWorld):
            return {key: motion.vessel for key, motion in self._world._motions.items()}
        return {vessel.truth_id: vessel for vessel in self._config.vessels}

    def _ais_poll(self, current, _unused):
        due, next_due = self._generator.nominal_ais_due(current)
        if due:
            receivers = [source for source in self._sources if source.kind == "ais"]
            # One nominal transmitter product reaches independent receivers.
            # The first configured AIS uncertainty is the explicit common GNSS
            # simulation assumption; receiver links retain their own losses.
            deviation = next(source.position_std_m for source in self._config.sensors if source.kind == "ais")
            for sensor in receivers:
                if self._source_enabled.get(sensor.source_id, False):
                    products = self._generator.generate(sensor, current, vessel_ids=due,
                                                        ais_shared_std_m=deviation, available_override=True,
                                                        send_ais_profile=True)
                    self._generate_products(current, sensor, products)
        self._schedule(next_due, 0, "ais_poll", None)

    def _generate_products(self, current, sensor, generated):
            requested = _stamp(self._generator.requested_delay(sensor, current))
            sent_at = _stamp(current + sensor.send_delay)
            batch = []
            for product in generated:
                self._source_sequences[sensor.source_id] += 1
                origin = self._wire_observation_at if self.causal_input and not self.simulated_clock else current
                report_id = self._codec.report_id(sensor.source_id, origin, self._source_sequences[sensor.source_id])
                observation = replace(product.observation, observed_at=origin, report_id=report_id,
                                      object_id=report_id, sent_at=sent_at)
                record = dict(report_id=report_id, source_id=sensor.source_id, kind=sensor.kind,
                              observed_at=current, scheduled_send_at=sent_at, requested_delay=requested,
                              values=observation.values, identity=observation.identity,
                              classification=observation.classification, status="generated")
                profile = ais_report_profile(observation)
                if profile is not None:
                    record["ais_profile"] = profile
                if observation.velocity_enu is not None:
                    record.update(velocity_enu=observation.velocity_enu, velocity_std_enu=observation.velocity_std_enu)
                self._records.append(record)
                if product.generation_loss:
                    record["status"] = "dropped_generation"
                    self._log("source_report", **record)
                else:
                    batch.append((observation, record, product.channel_loss))
            if batch and not self._schedule(sent_at, 1, "send", (sensor, batch, requested)):
                for _, record, _ in batch:
                    record["status"] = "pending_outside_interval"
                    self._log("source_report", **record)

    def _send(self, current, sensor, batch, requested):
        receipt = _stamp(max(current + requested, self._last_receipt[sensor.source_id]))
        for observation, record, lost in batch:
            record["sent_at"] = current
            if lost:
                record["status"] = "dropped_channel"
                self._log("source_report", **record)
                continue
            try:
                payload = self._codec.detection(observation).SerializeToString()
            except ValueError as error:
                record.update(status="invalid_source", reason=str(error))
                self._log("source_report", **record)
                continue
            record.update(effective_delay=_stamp(receipt-current), payload_bytes=len(payload), status="in_transit")
            self._last_receipt[sensor.source_id] = receipt
            if not self._schedule(receipt, 2, "deliver", (sensor.source_id, payload, record)):
                record["status"] = "pending_outside_interval"
                self._log("source_report", **record)

    def _advance_event_time(self, current, *, bootstrap=False):
        deliveries = []
        publication_tick = False
        if self.causal_input and not self.simulated_clock:
            self._wire_observation_at = _stamp(time.monotonic() - self._wire_started_at)
        while self._events and self._events[0][0] <= current + 1e-9:
            when, _, _, kind, data = heapq.heappop(self._events)
            if kind == "generate":
                self._generate(when, *data)
            elif kind == "source_availability":
                self._source_enabled[data["source_id"]] = data["available"]
                self._generator._shared_ais = sum(sensor.kind == "ais" and self._source_enabled[sensor.source_id] for sensor in self._sources) > 1
            elif kind == "ais_poll":
                self._ais_poll(when, data)
            elif kind == "send":
                self._send(when, *data)
            elif kind == "deliver":
                deliveries.append(data)
            elif kind == "cycle":
                publication_tick = True
                self._schedule(self._config.fusion_start + (data + 1)*self._config.fusion_period, 3, "cycle", data + 1)
            elif kind == "heartbeat":
                self._schedule((data + 1)*self.options.clock_step, 4, "heartbeat", data + 1)
        response = {"time": current, "snapshots": []}
        self._try_connect(current)
        fresh = []
        transport_ready = self._session is not None or (self.causal_input and not self.simulated_clock and self._connections)
        for delivery in deliveries:
            if not transport_ready or delivery[2]["observed_at"] < self._connected_since-1e-9:
                delivery[2].update(status="receiver_unavailable", reason="No receiver was available for this observation.")
                self._log("source_report", **delivery[2])
            else:
                fresh.append(delivery)
        if self.causal_input:
            if transport_ready and (fresh or self._session is not None and (publication_tick or bootstrap or not self._connections)):
                self._send_causal_step(current, fresh)
        elif self._session is not None:
            try:
                metadata = defaultdict(dict)
                for source_id, _, record in fresh:
                    metadata[source_id][record["report_id"]] = record["sent_at"]
                self._session.begin_step(current, sent_times_by_report=dict(metadata))
                expected = defaultdict(int)
                if not self._connections:
                    self._open_sources(current, expected)
                for source_id, payload, record in fresh:
                    send_payload(self._connections[source_id], payload)
                    expected[source_id] += 1
                    record.update(status="delivered", received_at=current)
                    self._log("source_report", **record)
                response = self._session.commit_step(current, dict(expected))
            except (OSError, ConnectionError, RuntimeError) as error:
                self._disconnect_transport(str(error))
                for _, _, record in fresh:
                    if record["status"] != "delivered":
                        record.update(status="receiver_unavailable", reason=str(error))
                        self._log("source_report", **record)
        self._time = current
        self._truth = self._world.at(current)
        if publication_tick and self.reference_sink is not None:
            self.reference_sink(current, self._truth)
        if self._live_reference is not None and transport_ready:
            self._record_live_reference(current)
        snapshots = response.get("snapshots", []) if isinstance(response, dict) else getattr(response, "snapshots", [])
        self._evaluate_snapshots(snapshots, current)
        if isinstance(self._world, ControlledWorld) and self.options.continuous:
            self._world.compact_controls()
        return response

    def _record_live_reference(self, current):
        target = self._live_reference_target()
        if target is None:
            return
        local_start = self._connected_since
        if self.simulated_clock:
            if self._session is None or target.execution_id != self.execution_id:
                return
            offset = self.session_offset
        else:
            if not self._connections or target.realtime_anchor is None or self._normal_reference_clock is None:
                return
            anchor_wall, anchor_local = self._normal_reference_clock
            # Normal reception publishes on its own monotonic clock. Map each
            # publication into the current 1× pacing interval. A pause can
            # leave a gap rather than advancing or freezing a saved position.
            offset = anchor_wall - anchor_local - target.realtime_anchor
            local_start = max(local_start, anchor_local)
        origin = (self._config.origin_latitude, self._config.origin_longitude, self._config.origin_height)
        self._live_reference.save(target, origin, local_start=local_start, local_end=current,
                                  offset=offset, truth_at=self._world.at)

    def finish_recorded_reference(self, path):
        """Release any writer for a closed capture after its last reference write."""
        with self._condition:
            if self._live_reference is not None and self._live_reference.path == path:
                self._live_reference.close()

    def _open_sources(self, wire_time, expected):
        for sensor in self._sources:
            connection = socket.create_connection(self.endpoint, timeout=.25)
            connection.settimeout(IO_TIMEOUT)
            if self.reference_sink is not None:
                connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._connections[sensor.source_id] = connection
            ais_velocity_enabled = sensor.kind == "ais" and (
                self.options.continuous or self._config.interactive or self._generator.nominal_ais_possible())
            registration = self._codec.registration(
                sensor, wire_time, ais_velocity=ais_velocity_enabled, ais_profile=sensor.kind == "ais")
            send_payload(connection, registration.SerializeToString())
            expected[sensor.source_id] += 1
            acknowledgement = self._codec.parse(receive_payload(connection))
            if acknowledgement.WhichOneof("content") != "registration_ack" or not acknowledgement.registration_ack.acceptance:
                raise RuntimeError("The receiver rejected source registration.")
            send_payload(connection, self._codec.status(sensor, wire_time).SerializeToString())
            expected[sensor.source_id] += 1

    def _send_causal_step(self, current, fresh):
        expected = defaultdict(int)
        confirmed_clock = self._session is not None
        try:
            if confirmed_clock:
                self._session.begin_step(current)
                if not self._connections:
                    self._open_sources(current, expected)
            for source_id, payload, _ in fresh:
                send_payload(self._connections[source_id], payload)
                if confirmed_clock:
                    expected[source_id] += 1
            if confirmed_clock:
                self._session.commit_step(current, dict(expected))
                self._last_causal_step = current
            for _, _, record in fresh:
                if confirmed_clock:
                    record.update(status="delivered", received_at=current)
                else:
                    record.update(status="sent")
                self._log("source_report", **record)
        except (OSError, RuntimeError) as error:
            self._disconnect_transport(str(error))
            for _, _, record in fresh:
                record.update(status="receiver_unavailable", reason=str(error))
                self._log("source_report", **record)
            if confirmed_clock:
                raise

    def _evaluate_snapshots(self, snapshots, available_until, *, infer_coasting=False, segment_start=0.0):
        """Attach private reference only where that run's history is available."""
        for snapshot in snapshots:
            stamp = snapshot["time"] if isinstance(snapshot, dict) else snapshot.time
            if stamp in self._snapshot_times:
                continue
            local = snapshot.get("local_time") if isinstance(snapshot, dict) else snapshot.local_time
            if local is None and infer_coasting and stamp >= segment_start-1e-9:
                local = round(stamp-self.session_offset, 6)
            if local is None or local < 0 or local > available_until+1e-9:
                self._log("evaluation_reference_unavailable", time=available_until, session_time=stamp,
                          reason="No confirmed local-time mapping inside this execution's available history.")
                continue
            try:
                truth = tuple(replace(point, time=stamp, execution_id=self.execution_id) for point in self._world.at(local))
            except (ValueError, RuntimeError) as error:
                self._log("evaluation_reference_unavailable", time=available_until, session_time=stamp, local_time=local, reason=str(error))
                continue
            self._log("reference", time=local, session_time=stamp, truth=[asdict(point) for point in truth])
            if self.evaluation_sink is not None and self.evaluation_sink is not False:
                self.evaluation_sink(snapshot, truth)
            self._snapshot_times.append(stamp)

    def _try_connect(self, current):
        if self.causal_input and not self.simulated_clock:
            if self.endpoint is None:
                self._connection_state = "waiting"
                self._connection_error = "Waiting for a receiver destination."
                return
            if self._connections:
                self._probe_transport()
            if self._connections or time.monotonic() < self._next_connection_attempt:
                return
            try:
                self._open_sources(self._wire_observation_at, defaultdict(int))
                self._connected_since = current
                self._connection_state, self._connection_error = "connected", ""
                self._log("connection", state="connected", time=current, session_id=self.execution_id)
            except (OSError, ConnectionError, RuntimeError) as error:
                self._disconnect_transport(str(error))
            return
        if self.control_endpoint is None:
            self._connection_state = "waiting"
            self._connection_error = "Waiting for a receiver destination."
            return
        if self._session is not None or time.monotonic() < self._next_connection_attempt:
            return
        from .session_protocol import SessionClient
        client = None
        try:
            client = SessionClient(self.control_endpoint, connect_timeout=.25)
            identifier = self.execution_id
            self._attempted_begin = True
            execution = client.begin(self._config, session_id=identifier, start_time=current, rate=self._rate,
                                     clock_only=self.causal_input)
            if self.causal_input and not client.causal_input:
                raise RuntimeError("This simulator requires causal test reception.")
            if not self.causal_input and (
                    execution.get("temporal_mode", self._config.temporal_mode) != self._config.temporal_mode
                    or execution.get("publication_period", self._config.fusion_period) != self._config.fusion_period
                    or execution.get("cycle_interval", self._config.processing_cycle_interval)
                    != self._config.processing_cycle_interval):
                raise RuntimeError("Console processing mode or timing differs from the simulator execution.")
            self._session = client
            self._last_causal_step = None
            self.surveillance_session_id = client.session_id
            self.session_offset = client.session_offset
            self._connected_since = current
            if not self.causal_input and self.evaluation_sink is not False and hasattr(self.evaluation_sink, "bind_session"):
                if hasattr(self.evaluation_sink, "prepare_session"):
                    self.evaluation_sink.prepare_session(self._config, asdict(self.options))
                self.evaluation_sink.bind_session(client)
                # Coasting never invents observations. Once this single producer
                # returns, its independent evaluator can attach still-available
                # reference to bounded missing cycles without changing estimates.
                from .recording import RecordingReader
                with RecordingReader(client.recording_path) as reader:
                    marker = next(item for item in reader.executions() if item["id"] == self.execution_id)
                    segment = marker.get("time_segments", [marker])[-1]
                    start = segment.get("session_start", marker["session_start"])
                    pending = reader.unevaluated_snapshots(self.execution_id, since=start, limit=self.options.history_limit)
                self._evaluate_snapshots(pending, current, infer_coasting=True, segment_start=start)
            self._connection_state, self._connection_error = "connected", ""
            self._log("connection", state="connected", time=current, session_id=identifier)
        except (OSError, ConnectionError, RuntimeError) as error:
            if client is not None:
                client.close()
            self._session = None
            self._connection_state, self._connection_error = "waiting", str(error)
            self._next_connection_attempt = time.monotonic()+.5

    def _disconnect_transport(self, reason):
        for connection in self._connections.values():
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        self._connections.clear()
        if self._session is not None:
            self._session.close()
            self._session = None
        if self.evaluation_sink is not None and hasattr(self.evaluation_sink, "finish"):
            self.evaluation_sink.finish(self._config, self._time)
        if self._live_reference is not None:
            self._live_reference.close()
        self._connection_state, self._connection_error = "waiting", reason
        self._next_connection_attempt = time.monotonic()+.5
        self._log("connection", state="waiting", time=self._time, reason=reason)
        self._publish_display()

    def step_to(self, target):
        with self._condition:
            if self._thread is not None:
                raise RuntimeError("Manual stepping is unavailable while the simulator worker is running.")
            if self._state != "running":
                raise RuntimeError("Start the simulator before advancing its clock.")
            if not isinstance(target, (int, float)) or not math.isfinite(target) or target < self._time:
                raise ValueError("The simulator clock cannot move backwards or become nonfinite.")
            if not self.options.continuous:
                target = min(target, self._execution_end)
            self._advance_to(_stamp(target))
            return self._time

    def _advance_to(self, target):
        while self._events and self._events[0][0] <= target + 1e-9:
            self._advance_event_time(self._events[0][0])
        if target > self._time + 1e-9:
            self._advance_event_time(target)
        if not self.options.continuous and self._time >= self._execution_end - 1e-9:
            self._state = "completed"
            self._publish_display(committed=True)
            self._close_session()
            if self.options.repeat and not self._stop_requested:
                self._reset_execution()
                self._state = "running"
                self._rate_revision += 1
                self._initialize()
        self._publish_display(committed=True)

    @property
    def _execution_end(self):
        return self._config.duration if self._stop_at is None else self._stop_at

    @property
    def execution_mode(self):
        return "continuous" if self.options.continuous else "repeat" if self.options.repeat else "duration"

    def set_execution_mode(self, mode):
        """Apply repetition at the next boundary; continuous mode keeps this world."""
        if mode not in {"duration", "continuous", "repeat"}:
            raise ValueError("Choose duration, continuous or repeat execution.")
        with self._condition:
            if self.running and self._time >= self._config.duration and mode != "continuous":
                raise ValueError("Stop and restart before selecting a finite duration already elapsed.")
            self.options = replace(self.options, continuous=mode == "continuous", repeat=mode == "repeat")
            self.options.validate()
            self._rate_revision += 1
            self._condition.notify_all()
            self._publish_display()

    def set_repeat(self, enabled):
        self.set_execution_mode("repeat" if enabled else "duration")

    def _run(self):
        try:
            with self._condition:
                self._initialize()
                anchor_wall = time.monotonic()
                anchor_simulated = self._time
                self._normal_reference_clock = anchor_wall, anchor_simulated
                pacing_revision = self._rate_revision
            while True:
                with self._condition:
                    while self._state == "paused" and not self._stop_requested:
                        self._condition.wait(timeout=.2 if self._session is not None or self._connections else None)
                        self._probe_transport()
                    if self._stop_requested or self._state != "running":
                        break
                    if pacing_revision != self._rate_revision:
                        anchor_wall = time.monotonic()
                        anchor_simulated = self._time
                        self._normal_reference_clock = anchor_wall, anchor_simulated
                        pacing_revision = self._rate_revision
                    target = self._events[0][0] if self._events else self._time + self.options.clock_step
                    if not self.options.continuous:
                        target = min(target, self._execution_end)
                    revision = self._rate_revision
                    deadline = anchor_wall + ((target-anchor_simulated)/self._rate if self._rate else 0)
                    while self._rate and time.monotonic() < deadline and self._state == "running" and not self._stop_requested and revision == self._rate_revision:
                        self._condition.wait(timeout=max(0.0, deadline-time.monotonic()))
                    if self._state != "running" or self._stop_requested or revision != self._rate_revision:
                        continue
                    self._advance_to(target)
            with self._condition:
                if self._state not in {"completed", "failed"}:
                    self._state = "stopped"
                self._close_session()
        except Exception as error:
            with self._condition:
                self._failed(error)

    def pause(self):
        with self._condition:
            if self._state == "running":
                self._state = "paused"
                self._rate_revision += 1
                if self._session:
                    try:
                        if self.causal_input and self._last_causal_step is not None and self._time > self._last_causal_step:
                            self._send_causal_step(self._time, ())
                        self._session.pause(True, self._time)
                    except (OSError, ConnectionError, RuntimeError) as error:
                        self._disconnect_transport(str(error))
                self._log("state", state="paused", time=self._time)
                self._condition.notify_all()
                self._publish_display()

    def resume(self):
        with self._condition:
            if self._state == "paused":
                if self._session:
                    try:
                        self._session.pause(False, self._time)
                        self.session_offset = self._session.session_offset
                        if hasattr(self.evaluation_sink, "session_offset"):
                            self.evaluation_sink.session_offset = self.session_offset
                    except (OSError, ConnectionError, RuntimeError) as error:
                        self._disconnect_transport(str(error))
                self._state = "running"
                self._rate_revision += 1
                self._log("state", state="running", time=self._time)
                self._condition.notify_all()
                self._publish_display()

    def set_rate(self, rate):
        replace(self.options, rate=rate).validate()
        with self._condition:
            realtime = (self.causal_input and not self.simulated_clock
                        or self._session is not None and not self._session.test_mode)
            if realtime and rate != 1.0:
                raise ValueError("Normal mode permits only 1x simulation.")
            self._rate = float(rate)
            self._rate_revision += 1
            if self._session is not None:
                try:
                    self._session.rate(rate, self._time)
                except (OSError, RuntimeError, ConnectionError) as error:
                    self._disconnect_transport(str(error))
            self._condition.notify_all()
            self._publish_display()

    def _probe_transport(self):
        """Notice a peer close during pause without advancing logical time."""
        connections = [self._session.connection] if self._session is not None else list(self._connections.values())
        if not connections:
            return
        try:
            readable, _, failed = select.select(connections, [], connections, 0)
            if failed or any(not connection.recv(1, socket.MSG_PEEK) for connection in readable):
                self._disconnect_transport("The receiver connection was closed.")
        except (OSError, ValueError, TypeError) as error:
            self._disconnect_transport(str(error))

    def command(self, vessel_id, action, **parameters):
        with self._condition:
            if self._state not in {"running", "paused"}:
                raise ValueError("The simulator session is not active.")
            if action != "source_availability" and not isinstance(self._world, ControlledWorld):
                raise ValueError("Interactive commands require an interactive scenario.")
            known = {vessel.truth_id for vessel in self._vessels().values()}
            if action not in {"create", "source_availability"} and vessel_id not in known:
                raise ValueError("Select an existing simulated vessel first.")
            if action == "create" and vessel_id in known:
                raise ValueError("The simulated vessel ID already exists.")
            event = {"time": _stamp(self._time + 1e-6), "issued_at": self._time,
                     "vessel_id": vessel_id, "action": action, **parameters}
            if "speed" in event:
                requested = event["speed"]
                if not isinstance(requested, (int, float)) or not math.isfinite(requested) or requested < 0:
                    raise ValueError("Control speed must be finite and nonnegative.")
                maximum = self._config.live_limits.get("max_speed", math.inf)
                if requested > maximum:
                    event.update(requested_speed=requested, speed=maximum, limited=True)
            if action == "create":
                pending_ids = {event["vessel_id"] for event in self._config.control_events if event["action"] == "create"}
                if len(known | pending_ids) >= self.options.max_vessels:
                    raise ValueError("The simulator vessel capacity has been reached.")
                vessel = VesselConfig(**event.get("vessel", {}))
                if vessel.truth_id != vessel_id:
                    raise ValueError("The new vessel configuration must use its control identifier.")
                identities = {motion.vessel.identity for motion in self._world._motions.values()}
                identities.update(event["vessel"]["identity"] for event in self._config.control_events if event["action"] == "create")
                if vessel.identity in identities:
                    raise ValueError("The simulated MMSI is already used by another vessel.")
            if action == "source_availability" and parameters.get("source_id") not in {sensor.source_id for sensor in self._config.sensors}:
                raise ValueError("Unknown simulated source.")
            candidate = deepcopy(self._config)
            if len(candidate.control_events) >= self.options.max_pending_events:
                raise RuntimeError("The simulator pending-event limit has been reached.")
            candidate.control_events.append(event)
            candidate.validate()
            self._config.control_events.append(deepcopy(event))
            if action == "source_availability":
                self._schedule(event["time"], -1, "source_availability", event)
            self._commands.append(deepcopy(event))
            self._log("command", **event)
            self._condition.notify_all()
            self._publish_display()
            return deepcopy(event)

    def availability(self, vessel_id, kind_or_node, available):
        if not isinstance(available, bool):
            raise ValueError("Source availability requires a boolean.")
        if vessel_id is None or vessel_id == "*":
            return self.set_source_availability(kind_or_node, available)
        kinds = {sensor.source_id: sensor.kind for sensor in self._config.sensors}
        if kind_or_node in SOURCE_ORDER:
            return self.command(vessel_id, "availability", kind=kind_or_node, available=bool(available))
        if kind_or_node not in kinds:
            raise ValueError("Unknown simulated source.")
        return self.command(vessel_id, "availability", kind=kinds[kind_or_node], source_id=kind_or_node, available=bool(available))

    def set_source_availability(self, kind_or_node, available):
        if not isinstance(available, bool):
            raise ValueError("Source availability requires a boolean.")
        matches = [sensor.source_id for sensor in self._config.sensors
                   if sensor.kind == kind_or_node or sensor.source_id == kind_or_node]
        if not matches:
            raise ValueError("Unknown simulated source.")
        return [self.command("*", "source_availability", source_id=source_id, available=available) for source_id in matches]

    def availability_state(self, vessel_id, kind_or_node="all"):
        """Read current product availability; None denotes mixed/unknown state.

        This is a presentation query. It never enqueues a control, advances the
        simulator clock or changes the configured source/vessel properties.
        """
        with self._condition:
            sources = [source for source in self._config.sensors
                       if kind_or_node == "all" or source.kind == kind_or_node or source.source_id == kind_or_node]
            if not sources:
                return None
            if isinstance(self._world, ControlledWorld) and vessel_id in self._world._motions:
                visible = self._world.is_observable(vessel_id, self._time)
                values = [visible and self._source_enabled.get(source.source_id, source.enabled)
                          and self._world.is_source_observable(vessel_id, source.kind, source.source_id, self._time)
                          for source in sources]
            else:
                vessel = next((item for item in self._config.vessels if item.truth_id == vessel_id), None)
                if vessel is None:
                    return None
                values = [self._source_enabled.get(source.source_id, source.enabled)
                          and getattr(vessel, source.kind + "_enabled")
                          and (source.kind != "ais" or vessel.ais_class != "none") for source in sources]
            return values[0] if all(value == values[0] for value in values) else None

    def truth_at(self, timestamp):
        with self._condition:
            return self._world.at(timestamp) if self._world is not None else ()

    def wait(self, timeout=None):
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=timeout)
            return not thread.is_alive()
        return True

    def stop(self, timeout=15, *, pace_tail=False):
        with self._condition:
            if self._state == "prepared":
                return
            if self._state in {"running", "paused"}:
                self._pace_stop_tail = bool(pace_tail)
            self._stop_requested = True
            self._condition.notify_all()
            if self._thread is None:
                if self._state not in {"completed", "failed"}:
                    self._state = "stopped"
                self._close_session()
        if not self.wait(timeout):
            raise RuntimeError("The simulator worker did not stop within its timeout.")

    def reset(self):
        self.stop()
        with self._condition:
            self._thread = None
            self._reset_execution()
            self._publish_display(committed=True)

    def _reset_execution(self):
        self._config = deepcopy(self._initial_config)
        self._state, self._error, self._time = "prepared", "", 0.0
        self._stop_requested = False
        self._pace_stop_tail = False
        self._world = None
        self._truth = ()
        self._events.clear()
        self._source_sequences.clear()
        self._last_receipt.clear()
        self._records.clear()
        self._commands.clear()
        self._snapshot_times.clear()
        self._last_causal_step = None
        self._normal_reference_clock = None
        self._sequence = itertools.count()
        self.session_id = self.execution_id = self.surveillance_session_id = None
        self.session_offset = 0.0
        self._connection_state, self._connection_error = "disconnected", ""
        self._next_connection_attempt = 0.0
        self._attempted_begin = False

    def _close_session(self):
        for when, _, _, kind, content in self._events:
            if when <= self._time+1e-9:
                continue
            records = [content[2]] if kind == "deliver" else [item[1] for item in content[1]] if kind == "send" else []
            for record in records:
                if record["status"] != "pending_outside_interval":
                    record["status"] = "pending_outside_interval"
                    self._log("source_report", **record)
        if self.evaluation_sink is not None and hasattr(self.evaluation_sink, "finish"):
            self.evaluation_sink.finish(self._config, self._time)
        # Repetition opens its next context immediately. A stop from the
        # desktop keeps the Console's maintenance visible.
        pace_tail = (self._state == "completed" and not self.options.repeat and not self._stop_requested
                     or self._state == "stopped" and self._pace_stop_tail)
        self._end_transport(pace_tail=pace_tail)
        self._connection_state = "disconnected"
        if self._log_file is not None:
            self._log("state", state=self._state, time=self._time)
            self._log_file.close()
            self._log_file = None
        self._publish_display()

    def _end_transport(self, *, pace_tail):
        if self._live_reference is not None:
            self._live_reference.close()
        if (self.causal_input and self._session is not None and self._last_causal_step is not None
                and self._time > self._last_causal_step):
            self._send_causal_step(self._time, ())
        self._close_source_streams()
        if self._session is not None:
            try:
                self._session.end(time=self._time, pace_tail=pace_tail)
            except (OSError, ConnectionError, RuntimeError):
                pass
            finally:
                self._session.close()
                self._session = None

    def _close_source_streams(self):
        """Let the local receiver record EOF before ending its capture."""
        pending = set()
        for connection in self._connections.values():
            try:
                connection.shutdown(socket.SHUT_WR)
                if self._session is not None:
                    pending.add(connection)
            except OSError:
                pass
        deadline = time.monotonic() + IO_TIMEOUT
        try:
            while pending and (remaining := deadline - time.monotonic()) > 0:
                readable, _, failed = select.select(pending, [], pending, remaining)
                # Registration replies have already been read. Readability
                # here is the data handler closing its side after the record.
                if not readable and not failed:
                    break
                pending.difference_update(readable, failed)
        except OSError:
            pass
        finally:
            for connection in self._connections.values():
                connection.close()
        self._connections.clear()

    def _failed(self, error):
        self._error = f"{type(error).__name__}: {error}"
        self._state = "failed"
        try:
            self._close_session()
        except Exception:
            pass
        self._publish_display()
