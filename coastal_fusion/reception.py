"""Qt-free, persistent loopback SAPIENT reception and causal fusion service."""
from __future__ import annotations

from collections import defaultdict, deque
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_CEILING
import json
import heapq
from itertools import islice
import math
import re
from pathlib import Path
import socket
import socketserver
import threading
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

from sapient_msg.bsi_flex_335_v2_0.sapient_message_pb2 import SapientMessage

from .config import (CONSOLE_PUBLICATION_PERIOD, DEFAULT_REFERENCE_CYCLE_INTERVAL, TEMPORAL_MODES,
                     MetricConfig, TrackingConfig, SensorConfig, validate_cycle_interval)
from .domain import ReportRecord, RunResult
from .engine import _versions
from .fusion_cycle import process_pending_groups, expire_tracks, publish_fusion_snapshot, apply_gate_update
from .live_reference import ReferenceRecording
from .protocol import SapientCodec, SourceRegistry
from .project_paths import individual_recordings_directory
from .recording import RecordingStore
from .session_protocol import public_configuration, validate_ais_profiles
from .tracking import FusionTracker
from .track_identity import TrackNumberAllocator
from .transport import _finish_frame, send_payload, MAX_FRAME_BYTES, IO_TIMEOUT
from .temporal import DEFAULT_DATA_GROUP_WAIT, input_gate


MAX_CONNECTIONS = 128
MAX_PREDICTION_TAIL_CYCLES = 10000
_READ_POLL = 0.5


def _finite(value, label, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be finite.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} must be at least {minimum}.")
    return float(value)


def _causal_microsecond(value):
    """Quantize an administrative boundary without moving session time back."""
    return float(Decimal(str(value)).quantize(Decimal("0.000001"), rounding=ROUND_CEILING))


def _clock_config(public):
    epoch = datetime.fromisoformat(public["epoch"].replace("Z", "+00:00"))
    if epoch.tzinfo is None:
        raise ValueError("Reception epoch requires a UTC offset.")
    period = _finite(public["fusion_period"], "Fusion period", 1e-6)
    start = _finite(public["fusion_start"], "Fusion start", 0)
    tracking = TrackingConfig.from_dict(public["tracking"])
    for field in ("gate", "timeout", "initial_velocity_std", "eoir_gate"):
        _finite(getattr(tracking, field), field, 1e-12)
    _finite(tracking.process_noise, "Tracking noise", 0)
    tracking.validate_maintenance()
    if not isinstance(tracking.confirmation_hits, int) or tracking.confirmation_hits < 1:
        raise ValueError("Confirmation hits must be a positive integer.")
    latitude = _finite(public["origin_latitude"], "Origin latitude")
    longitude = _finite(public["origin_longitude"], "Origin longitude")
    if not -89 <= latitude <= 89 or not -180 <= longitude <= 180:
        raise ValueError("Reception geographic origin is outside supported bounds.")
    metrics = MetricConfig(**public["metrics"])
    _finite(metrics.p, "GOSPA order", 1)
    _finite(metrics.cutoff, "GOSPA cutoff", 1e-12)
    mode = public.get("temporal_mode", "reference")
    if mode not in TEMPORAL_MODES:
        raise ValueError("Temporal mode must be reference, available or immediate.")
    batch = public.get("cycle_interval")
    if batch is not None:
        batch = validate_cycle_interval(batch)
    effective_batch = (period if batch is None else batch) if mode == "reference" else None
    wait = public.get("data_group_wait")
    if wait is not None:
        wait = _finite(wait, "Data group wait", 1e-12)
    return SimpleNamespace(epoch_datetime=epoch.astimezone(timezone.utc), origin_latitude=latitude,
        origin_longitude=longitude, origin_height=_finite(public["origin_height"], "Origin height"),
        fusion_period=period, fusion_start=start, tracking=tracking, metrics=metrics,
        temporal_mode=mode, cycle_interval=effective_batch, data_group_wait=wait)


def _validated_source_contexts(public):
    if len(public["sensors"]) > 512:
        raise ValueError("Reception source capacity is 512 nodes.")
    sources = [SensorConfig.from_dict(item) for item in public["sensors"]]
    if len({source.source_id for source in sources}) != len(sources):
        raise ValueError("Reception source identifiers must be unique.")
    for source in sources:
        UUID(source.source_id)
        if source.kind not in {"radar", "ais", "eoir"}:
            raise ValueError("Reception source kind is unsupported.")
        for name in ("bearing_std_deg", "range_std_m", "position_std_m", "period", "max_range_m"):
            _finite(getattr(source, name), name, 1e-12)
    # SensorConfig defaults describe scenario editors, not missing public
    # period evidence supplied by an independently configured receiver.
    return {
        source.source_id: replace(source.context(), period=source.period if "period" in item else None)
        for source, item in zip(sources, public["sensors"])
    }


class _EventCache(deque):
    """Keep only recent events in memory, while persisting every append."""
    def __init__(self, store, limit):
        super().__init__(maxlen=limit)
        self.store = store

    def append(self, event):
        event = {**event, "execution_id": self.store.execution_id}
        self.store.write_event(event)
        super().append(event)


class _Coordinator:
    def __init__(self, settings, registry, store, limit, allocator=None, execution=None,
                 revision_changed=None):
        self.pending = []
        self.waiting = []
        self.last_processed_at = None
        self.seen_ais = {}
        self._counts = dict(received=0, admitted=0, rejected=0, dropped=0)
        self.result = SimpleNamespace(snapshots=deque(maxlen=limit), control_messages=_EventCache(store, limit))
        self.tracker = FusionTracker(settings.tracking, registry.contexts, settings.epoch_datetime,
                                     retention_limit=256, number_allocator=allocator)
        self.execution = execution
        self.local_clock_active = True
        self.store = store
        self.progress = None
        self.period, self.next_cycle = settings.fusion_period, round(settings.fusion_start, 6)
        self.limit = limit
        self._changed_records = {}
        self.temporal_mode = getattr(settings, "temporal_mode", "reference")
        self.batch_period = getattr(settings, "cycle_interval", self.period) if self.temporal_mode == "reference" else None
        self.next_batch = self.next_cycle if self.batch_period is not None else math.inf
        self.group_gate = input_gate(self.temporal_mode, getattr(settings, "data_group_wait", None), max_reports=limit)
        self.processing_revision = 0
        self._revision_changed = revision_changed
        # Publication may start later than reception and tracking.
        self.clock_time = 0.0
        self._tail_maintenance_at = None

    def _touch(self, record):
        # The shared engine marks a record before changing its decision fields.
        # Persist the completed decision at the end of this same atomic cycle.
        self._changed_records[record._recording_id] = record

    def check_budget(self, target):
        count = max(0, math.floor((target-self.next_cycle+1e-9)/self.period)+1)
        batches = (max(0, math.floor((target-self.next_batch+1e-9)/self.batch_period)+1)
                   if self.batch_period is not None else 0)
        if max(count, batches) > self.limit:
            raise ValueError("A clock step exceeds the bounded cycle budget; advance in smaller steps.")

    def align_grids(self, origin, first_time):
        """Skip unused ticks before a new execution or first live receipt."""
        def first_stamp(period):
            skipped = max(0, math.ceil((first_time-origin-1e-9)/period))
            return round(origin+skipped*period, 6)
        self.next_cycle = first_stamp(self.period)
        if self.batch_period is not None:
            self.next_batch = first_stamp(self.batch_period)

    def advance(self, target, *, maintenance=True, inclusive=True):
        if self.group_gate is not None:
            return self._advance_reception_driven(target, maintenance=maintenance, inclusive=inclusive)
        self.check_budget(target)
        published = []
        checked = False
        limit = target + (1e-9 if inclusive else -1e-9)
        while min(self.next_cycle, self.next_batch) <= limit:
            current = round(min(self.next_cycle, self.next_batch), 6)
            publication = current >= self.next_cycle-1e-9
            has_input = False
            if current >= self.next_batch-1e-9:
                self.pending = [pair for pair in self.waiting if pair[0].received_at <= current+1e-9]
                self.waiting = [pair for pair in self.waiting if pair[0].received_at > current+1e-9]
                has_input = bool(self.pending)
                process_pending_groups(self, current)
                self._persist_decisions()
                self.next_batch = round(current+self.batch_period, 6)
            checked = maintenance and abs(current-target) <= 1e-9
            # A large step can cross publications between maintenance checks.
            if has_input or checked or publication:
                waiting = (pair for pair in self.waiting if pair[0].received_at <= current+1e-9)
                expire_tracks(self, current, pending=waiting)
            if publication:
                publish_fusion_snapshot(self, current)
                published.append(self._store_frame(current))
                self.next_cycle = round(current+self.period, 6)
        if inclusive and maintenance and not checked:
            waiting = (pair for pair in self.waiting if pair[0].received_at <= target+1e-9)
            expire_tracks(self, target, pending=waiting)
        return published

    def _persist_decisions(self):
        changed = bool(self._changed_records)
        for record in self._changed_records.values():
            self.store.update_report(record)
        self._changed_records.clear()
        if changed:
            # This revision is presentation invalidation only, not another
            # measurement, hit or timestamp. The receiver lock keeps the
            # persisted decisions and their visible revision atomic.
            self.processing_revision += 1
            if self._revision_changed is not None:
                self._revision_changed()

    def _store_frame(self, current):
        frame = self.result.snapshots[-1]
        if self.execution is not None:
            frame = replace(frame, execution_id=self.execution["id"],
                            local_time=round(current-self.execution["session_offset"], 6)
                            if self.local_clock_active else None)
            self.result.snapshots[-1] = frame
        self.store.write_snapshot(frame)
        next_number = self.tracker.number_allocator.next_number
        if next_number != getattr(self.store, "_recorded_next_number", None):
            self.store.set_metadata("next_track_number", next_number)
            self.store._recorded_next_number = next_number
        return frame

    def prediction_tail_end(self, current, timeout):
        """Bound the tail using active support and pending public inputs.

        A received position can establish new support when its batch or group
        closes, even if its contribution is not yet incorporated at shutdown.
        """
        self._tail_maintenance_at = math.floor(current)+1.0
        latest = self.group_gate.latest_deadline if self.group_gate is not None else None
        active_cutoff = self.tracker.latest_drop_at()
        waiting = (self.group_gate.pending_kinematic_observations if self.group_gate is not None
                   else (observation for observation, _ in self.waiting))
        pending_cutoff = max((self.tracker.pending_drop_upper_bound(observation)
                              for observation in waiting if observation.kind in {"ais", "radar"}), default=current)
        cutoff = max(current+timeout, current if active_cutoff is None else active_cutoff)
        cutoff = max(cutoff, pending_cutoff)
        # Strict expiry is checked at the next integer second. Keep its
        # following publication even when an offline caller publishes slowly.
        target = max(math.floor(cutoff)+1.0, latest or current)
        if self.batch_period is not None and self.waiting:
            target = max(target, self.next_batch)
        periods = max(0, math.ceil((target-self.next_cycle-1e-9)/self.period))
        return round(self.next_cycle+periods*self.period, 6)

    def advance_due_tail_boundaries(self, target):
        """Use the host clock only to release due scientific boundaries."""
        published = deque(maxlen=self.limit)
        while True:
            deadline = self.group_gate.next_deadline if self.group_gate is not None else None
            due = min(self.next_cycle, self.next_batch, self._tail_maintenance_at,
                      deadline if deadline is not None else math.inf)
            if due > target+1e-9:
                return list(published)
            maintenance = due == self._tail_maintenance_at or due == deadline
            published.extend(self.advance(due, maintenance=maintenance))
            if due == self._tail_maintenance_at:
                self._tail_maintenance_at += 1

    def _advance_reception_driven(self, target, *, maintenance=True, inclusive=True):
        self.check_budget(target)
        if self.temporal_mode == "immediate":
            # Keep raw local reception instants and exact publication ties.
            # A frame just before a tick cannot trigger that tick early.
            limit = target if inclusive else math.nextafter(target, -math.inf)
        else:
            limit = target + (1e-9 if inclusive else -1e-9)
        if target < self.clock_time-1e-9:
            raise ValueError("Reception-driven processing cannot move its clock backwards.")
        arrivals = defaultdict(list)
        for pair in self.waiting:
            if pair[0].received_at <= limit:
                arrivals[pair[0].received_at].append(pair)
        self.waiting = [pair for pair in self.waiting if pair[0].received_at > limit]
        publications = set()
        stamp = self.next_cycle
        while stamp <= limit:
            publications.add(round(stamp, 6))
            stamp = round(stamp+self.period, 6)
        events = set(arrivals) | publications
        if inclusive:
            events.add(target)
        deadline = self.group_gate.next_deadline
        if deadline is not None and self.clock_time <= deadline <= limit:
            events.add(deadline)
        queue, scheduled = list(events), set(events)
        heapq.heapify(queue)
        published = []
        while queue:
            current = heapq.heappop(queue)
            if current < self.clock_time-1e-9:
                raise ValueError("Received public input precedes the active processing clock.")
            for observation, record in arrivals.get(current, ()):
                apply_gate_update(self, self.group_gate.receive(observation, record, now=current))
            self.pending = apply_gate_update(self, self.group_gate.advance(current))
            has_input = bool(self.pending)
            if has_input:
                process_pending_groups(self, current)
            if (has_input or current in arrivals or current in publications or current == deadline
                    or maintenance and current == target):
                expire_tracks(self, current)
            self._persist_decisions()
            if current in publications:
                publish_fusion_snapshot(self, current)
                published.append(self._store_frame(current))
                self.next_cycle = round(current+self.period, 6)
            self.clock_time = current
            deadline = self.group_gate.next_deadline
            if deadline is not None and current < deadline <= limit and deadline not in scheduled:
                heapq.heappush(queue, deadline)
                scheduled.add(deadline)
        return published


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = False
    block_on_close = True


def _interrupt_request(request):
    """Wake pending I/O. Only socketserver's request thread may close the socket."""
    try:
        request.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class _FrameReader:
    """Keep the per-recv deadline even if shutdown does not wake a Windows read."""
    def __init__(self, request, active):
        self.request = request
        self.active = active

    def recv(self, size):
        deadline = time.monotonic() + IO_TIMEOUT
        while self.active():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout("timed out")
            self.request.settimeout(min(_READ_POLL, remaining))
            try:
                return self.request.recv(size)
            except socket.timeout:
                continue
        raise ConnectionError("TCP request interrupted.")


class ReceptionService:
    def __init__(self, config=None, recording_path=None, history_limit=2000,
                 max_recording_bytes=None, max_session_seconds=None, *, test_mode=False,
                 pace_prediction_tail=False, desktop_temporal_mode=None,
                 desktop_cycle_interval=DEFAULT_REFERENCE_CYCLE_INTERVAL,
                 causal_input=False, data_group_wait=None, capture_only=False, recording_closed=None):
        if not isinstance(history_limit, int) or history_limit < 2:
            raise ValueError("History limit must be at least two.")
        self.history_limit = history_limit
        if not isinstance(test_mode, bool):
            raise ValueError("Test mode must be a boolean.")
        self.test_mode = test_mode
        self.causal_input = bool(causal_input)
        if capture_only and not (self.causal_input and self.test_mode):
            raise ValueError("An input-only capture requires causal simulated-clock reception.")
        self._capture_only = capture_only
        self._recording_closed = recording_closed
        self._data_group_wait = None if data_group_wait is None else round(
            _finite(data_group_wait, "Data group wait", 1e-6), 6)
        self._pace_prediction_tail = pace_prediction_tail
        if desktop_temporal_mode is not None and desktop_temporal_mode not in TEMPORAL_MODES:
            raise ValueError("Temporal mode must be reference, available or immediate.")
        self._desktop_temporal_mode = desktop_temporal_mode
        self._desktop_cycle_interval = validate_cycle_interval(desktop_cycle_interval)
        self._tail_end = None
        self._coasting_rate = 1.0
        self.clock_mode = "simulated" if test_mode else "realtime"
        if max_recording_bytes is not None and (isinstance(max_recording_bytes, bool) or
                not isinstance(max_recording_bytes, int) or max_recording_bytes <= 0):
            raise ValueError("Recording byte limit must be a positive integer or None.")
        if max_session_seconds is not None:
            _finite(max_session_seconds, "Recording wall-time limit", 1e-9)
        self.max_recording_bytes = max_recording_bytes
        self.max_session_seconds = max_session_seconds
        self._auto_realtime_epoch = not test_mode
        self._initial = public_configuration(config)
        if config is None and not test_mode:
            self._initial["epoch"] = datetime.now(timezone.utc).isoformat()
        self._path_template = None if recording_path is None else Path(recording_path).resolve()
        self._recording_started = False
        self.recording_path = None
        self.last_recording_path = None
        self._capture_state = "idle"
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self._active = False
        self._connections = {}
        self._next_connection = 1
        self._control_connections = set()
        self._states = {}
        self._servers = []
        self._server_threads = []
        self._clock_thread = None
        self._storage_thread = None
        self._stop_reason = "stopped"
        self._session_wall_started = None
        self._stopping = threading.Event()
        self._clock_wakeup = threading.Event()
        self._store = None
        self._generation = 0
        self._error = ""
        self.endpoint = self.control_endpoint = None
        self.session_id = None
        self.session_name = None
        self._execution = None
        self._execution_count = 0
        self._seen_execution_ids = set()
        self._number_allocator = TrackNumberAllocator()
        self.current_time = 0.0
        self._paused = False
        self._effective_mode = "waiting" if test_mode else "realtime"
        self._clock_owner = None
        self._step = None
        self._step_counts = defaultdict(int)
        self._sent_times = {}
        self._ais_step_profiles = {}
        self._total_frames = 0
        self._total_rejected = 0
        self._processing_revision = 0
        self._report_cache = deque(maxlen=history_limit)
        self._ingress_lock = threading.Lock()
        self._reset_causal_ingress()

    def _reset_causal_ingress(self):
        with self._ingress_lock:
            self._ingress_events = deque()
            self._wire_bindings = {}
            self._causal_connections = {}
            self._input_ordinal = 0
            self._sealed_input_at = None
            self._ingress_error = None

    def _processing_changed(self):
        self._processing_revision += 1

    @property
    def is_active(self):
        return self._active

    @property
    def desktop_temporal_mode(self):
        return self._desktop_temporal_mode

    @property
    def desktop_cycle_interval(self):
        return self._desktop_cycle_interval

    @property
    def can_change_temporal_mode(self):
        with self.lock:
            if self.causal_input:
                return not self._active
            execution_running = self._execution is not None and self._execution.get("state") == "running"
            standalone = self._execution is None and self._received_valid_message if self.session_id else False
            return not (self._active and (execution_running or self._tail_end is not None
                                          or self._clock_owner is not None or self._connections or standalone))

    def set_desktop_temporal_mode(self, mode, *, cycle_interval=None):
        if mode not in TEMPORAL_MODES:
            raise ValueError("Temporal mode must be reference, available or immediate.")
        with self.lock:
            interval = self._desktop_cycle_interval if cycle_interval is None else validate_cycle_interval(cycle_interval)
            if mode == self._desktop_temporal_mode and interval == self._desktop_cycle_interval:
                return
            if not self.can_change_temporal_mode:
                raise ValueError("Finish the active experiment before changing processing mode.")
            self._desktop_temporal_mode = mode
            self._desktop_cycle_interval = interval
            if self._active and self._execution is None:
                # A listening Console without input has no scientific context
                # or capture to replace. Keep its surveillance session ID.
                self.public_config = self._public_for_reception(self.public_config)
                self.settings.temporal_mode = mode
                self.settings.fusion_period = CONSOLE_PUBLICATION_PERIOD
                self.settings.cycle_interval = self.public_config["cycle_interval"]
                self.settings.data_group_wait = self.public_config.get("data_group_wait")
                self._store.set_metadata("configuration", self.public_config)
                self._coordinator = _Coordinator(self.settings, self.registry, self._store,
                    self.history_limit, self._number_allocator, revision_changed=self._processing_changed)

    def _public_for_reception(self, config):
        public = public_configuration(config)
        if self._desktop_temporal_mode is not None:
            public.update(temporal_mode=self._desktop_temporal_mode,
                          fusion_period=CONSOLE_PUBLICATION_PERIOD,
                          cycle_interval=self._desktop_cycle_interval if self._desktop_temporal_mode == "reference" else None)
        if public.get("temporal_mode") == "immediate":
            public.update(fusion_period=CONSOLE_PUBLICATION_PERIOD, cycle_interval=None, data_group_wait=None)
            return public
        wait = self._data_group_wait if self._data_group_wait is not None else public.get("data_group_wait")
        if public.get("temporal_mode", "reference") == "available" and wait is None:
            wait = DEFAULT_DATA_GROUP_WAIT
        if wait is not None:
            public["data_group_wait"] = round(_finite(wait, "Data group wait", 1e-6), 6)
        return public

    def prepare_test_configuration(self, config):
        """Set the local Console's public frame for the next simulated run."""
        with self.changed:
            if (not self._active or not self.causal_input or not self.test_mode
                    or self._clock_owner is not None or self._effective_mode not in {"waiting", "coasting"}):
                raise ValueError("The Console must be waiting for a simulated run.")
            public = self._public_for_reception(config)
            _clock_config(public)
            _validated_source_contexts(public)
            # Stage inputs for begin. Earlier publications and their stored
            # coordinate frame remain available while the Console waits.
            self._initial = public

    def live_reference_recording(self):
        """Read the local capture's file, clock and frame for the Simulator only."""
        with self.lock:
            if not self._active or not self.causal_input or self.recording_path is None:
                return None
            mode = self._effective_mode
            if mode not in {"realtime", "simulated"}:
                return None
            origin = (self.settings.origin_latitude, self.settings.origin_longitude, self.settings.origin_height)
            return ReferenceRecording(self.recording_path, origin, self.settings.fusion_start,
                                      self.settings.fusion_period, self._execution["id"] if mode == "simulated" else None,
                                      self._realtime_anchor if mode == "realtime" else None)

    def prepare_idle_normal_configuration(self, config):
        """Bind the local scenario only if Normal reception has no source history."""
        with self.changed:
            # Data handlers acquire the same lock before admitting their first
            # connection. A new frame cannot race with a coordinate-frame change.
            if (not self._active or not self.causal_input or self.test_mode
                    or self._effective_mode != "realtime" or self._next_connection != 1):
                return
            public = self._public_for_reception(config)
            public["epoch"] = self.public_config["epoch"]
            if public == self.public_config:
                return
            settings = _clock_config(public)
            expected = _validated_source_contexts(public)
            codec = SapientCodec(settings)
            registry = SourceRegistry(codec, expected, allow_unknown=True)
            wire_registry = SourceRegistry(codec, expected, allow_unknown=True)
            coordinator = _Coordinator(settings, registry, self._store, self.history_limit, self._number_allocator,
                                       revision_changed=self._processing_changed)
            self._store.configure_idle_causal_capture(public)
            self._initial = self.public_config = public
            self.settings, self.codec = settings, codec
            self.registry, self._wire_registry = registry, wire_registry
            self._coordinator = coordinator

    @property
    def latest_snapshot(self):
        with self.lock:
            latest = self._coordinator.result.snapshots[-1] if hasattr(self, "_coordinator") and self._coordinator.result.snapshots else None
            if latest is not None and self._execution is not None and latest.execution_id != self._execution["id"]:
                return None
            return latest

    def activate(self, host="127.0.0.1", port=50000, control_port=0, *, name=None):
        if host not in {"127.0.0.1", "localhost"}:
            raise ValueError("Reception is restricted to loopback.")
        if self._active:
            return self.endpoint
        if name:
            self.session_name = str(name).strip()
        if self.session_id is None or self._capture_state == "closed":
            self.create_session(self.session_name)
        with self.lock:
            if not self.test_mode:
                self._open_capture(self.session_name)
                if self.causal_input:
                    self._store.start_causal_capture("normal", self.public_config)
            self._active = True
        service = self
        class DataHandler(socketserver.BaseRequestHandler):
            def handle(handler):
                with service.lock:
                    if not service._active or len(service._connections) >= MAX_CONNECTIONS:
                        return
                    # A closed socket's Python object id may be reused by a
                    # different source while its old registry token remains.
                    # The existing connection sequence is stable and unique.
                    token = service._next_connection
                    generation = service._generation
                    item = {"socket": handler.request, "source_id": None,
                            "connection_id": f"C{service._next_connection:06d}"}
                    service._next_connection += 1
                    service._connections[token] = item
                    service._connection_event(item, "source_connection_open")
                reader = _FrameReader(handler.request, lambda: service._active
                                      and generation == service._generation and "closing_reason" not in item)
                handler.request.settimeout(_READ_POLL)
                reason, error = "peer_closed", ""
                try:
                    while reader.active():
                        try:
                            first = handler.request.recv(4)
                        except socket.timeout:
                            continue
                        if not first:
                            break
                        payload = _finish_frame(reader, first, MAX_FRAME_BYTES)
                        handler.request.settimeout(_READ_POLL)
                        acknowledgement = service._receive(payload, token, generation)
                        if acknowledgement is not None:
                            send_payload(handler.request, acknowledgement)
                except (OSError, ValueError, ConnectionError) as failure:
                    reason, error = "transport_error", str(failure)
                finally:
                    service._disconnected(token, generation, reason, error)
        class ControlHandler(socketserver.BaseRequestHandler):
            def handle(handler):
                with service.lock:
                    if not service._active or len(service._control_connections) >= MAX_CONNECTIONS:
                        return
                    service._control_connections.add(handler.request)
                reader = _FrameReader(handler.request, lambda: service._active)
                handler.request.settimeout(_READ_POLL)
                try:
                    while reader.active():
                        try:
                            first = handler.request.recv(4)
                        except socket.timeout:
                            continue
                        if not first:
                            break
                        request = json.loads(_finish_frame(reader, first, MAX_FRAME_BYTES).decode("utf-8"))
                        handler.request.settimeout(IO_TIMEOUT)
                        try:
                            result = service._command(request, connection=handler.request)
                            reply = {"ok": True, "result": result}
                        except Exception as error:
                            reply = {"ok": False, "error": str(error)}
                        send_payload(handler.request, json.dumps(reply, allow_nan=False).encode("utf-8"))
                        handler.request.settimeout(_READ_POLL)
                except (OSError, ValueError, ConnectionError):
                    pass
                finally:
                    with service.lock:
                        service._control_connections.discard(handler.request)
                        if handler.request is service._clock_owner:
                            service._start_coasting("control_disconnected")
                            service._clock_owner = None
        try:
            endpoints = [(port, DataHandler)]
            if not self.causal_input or self.test_mode:
                endpoints.append((control_port, ControlHandler))
            for address_port, handler in endpoints:
                server = _Server(("127.0.0.1", address_port), handler)
                self._servers.append(server)
                worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, name="reception-listener")
                self._server_threads.append(worker)
                worker.start()
            self.endpoint = self._servers[0].server_address
            self.control_endpoint = self._servers[1].server_address if len(self._servers) == 2 else None
            if self._clock_thread is None or not self._clock_thread.is_alive():
                self._clock_thread = threading.Thread(target=self._realtime_loop, name="reception-clock")
                self._clock_thread.start()
            if self.max_recording_bytes is not None or self.max_session_seconds is not None:
                self._storage_thread = threading.Thread(target=self._storage_loop, name="reception-storage-limit")
                self._storage_thread.start()
            return self.endpoint
        except Exception:
            self.stop()
            raise

    def _new_path(self, session_id):
        base = self._path_template or individual_recordings_directory()
        if base.suffix.lower() in {".sqlite", ".db"}:
            path = base
            index = 2
            while path.exists():
                path = base.with_name(base.stem+f"_{index}"+base.suffix)
                index += 1
        else:
            stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H%M")
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", self.session_name or "Surveillance")
            name = re.sub(r"\s+", "_", name).strip(" ._")[:90] or "Surveillance"
            path = base/(stamp+"_"+name+".sqlite")
            index = 2
            while path.exists():
                path = base/(stamp+"_"+name+f"_{index}.sqlite")
                index += 1
        if path.exists():
            raise ValueError("A recording already exists for this session identifier.")
        self._recording_started = True
        return path

    def set_test_mode(self, enabled):
        """Change the shared operating mode only outside active reception."""
        if not isinstance(enabled, bool):
            raise ValueError("Test mode must be a boolean.")
        if self.is_active:
            raise RuntimeError("Stop reception and the simulator before changing test mode.")
        if enabled == self.test_mode:
            return
        name = self.session_name
        self.close_session()
        self.test_mode = enabled
        self.clock_mode = "simulated" if enabled else "realtime"
        self._auto_realtime_epoch = not enabled
        self.session_name = name

    def _open_capture(self, name, *, in_memory=False):
        """Attach one progressive file to the current logical receiver context."""
        if self._store is not None and self._store.connection is not None:
            self._store.close("standby")
        original_name = self.session_name
        self.session_name = name or original_name
        path = None if in_memory else self._new_path(self.session_id)
        self.session_name = original_name
        self._store = RecordingStore(path, self.public_config, self.session_id)
        self.recording_path = self.last_recording_path = path
        self._capture_state = "recording"
        self._store.set_metadata("versions", self._session_versions)
        self._store.set_metadata("session_name", self.session_name)
        self._store.set_metadata("recording_name", name or self.session_name)
        self._store.set_metadata("created_at", datetime.now(timezone.utc).isoformat())
        self._store.set_metadata("recording_mode", "test" if self.test_mode else "normal")
        self._store.set_metadata("clock_mode", self.clock_mode)
        self._store.set_metadata("effective_clock_mode", self._effective_mode)
        self._session_wall_started = time.monotonic()
        if hasattr(self, "_coordinator"):
            self._coordinator.store = self._store
            self._coordinator.result.control_messages.store = self._store

    def _close_capture(self, state):
        """Finalize persistence without changing the reception lifecycle."""
        path = self.recording_path
        if self._store is not None:
            self._store.close(state)
        try:
            if path is not None and self._recording_closed is not None:
                # Owners may enqueue work here; this callback runs under the
                # receiver lock and must never wait for the Simulator.
                self._recording_closed(path)
        finally:
            self.recording_path = None
            self._capture_state = "closed" if not self._active else "waiting"

    def _begin(self, public, *, start_time=0.0):
        public = self._public_for_reception(public)
        start_time = _finite(start_time, "Session start", 0)
        effective_mode = "waiting" if self.test_mode else "realtime"
        settings = _clock_config(public)
        identifier = str(uuid4())
        expected_sources = _validated_source_contexts(public)
        realtime_monotonic = time.monotonic()
        realtime_offset = (datetime.now(timezone.utc)-settings.epoch_datetime).total_seconds()
        if effective_mode in {"realtime", "waiting"} and realtime_offset < 0:
            raise ValueError("The real-time epoch must not be in the future.")
        for item in list(self._connections.values()):
            self._connection_event(item, "source_disconnected", "session_reset")
        self._generation += 1
        for item in list(self._connections.values()):
            _interrupt_request(item["socket"])
        self._connections.clear()
        self._next_connection = 1
        if self._store is not None:
            self._store.close("ended")
        self.session_id = identifier
        self.recording_path = None
        self.public_config = public
        self._effective_mode = effective_mode
        self._tail_end = None
        self._coasting_rate = 1.0
        self._clock_owner = None
        self._number_allocator = TrackNumberAllocator()
        self._execution = None
        self._execution_count = 0
        self._seen_execution_ids.clear()
        self.settings = settings
        self.codec = SapientCodec(settings)
        self.registry = SourceRegistry(
            self.codec, expected_sources, allow_unknown=True,
        )
        if self.causal_input:
            self._reset_causal_ingress()
            self._wire_registry = SourceRegistry(self.codec, expected_sources, allow_unknown=True)
        self._store = RecordingStore(None, public, self.session_id)
        self._capture_state = "waiting" if self.test_mode else "ready"
        # Package metadata is constant during a session; do not repeat disk
        # lookups under the receiver lock on every presentation refresh.
        self._session_versions = _versions()
        self._store.set_metadata("versions", self._session_versions)
        self._store.set_metadata("session_name", self.session_name)
        self._store.set_metadata("created_at", datetime.now(timezone.utc).isoformat())
        self._store.set_metadata("clock_mode", self.clock_mode)
        self._store.set_metadata("effective_clock_mode", effective_mode)
        self._coordinator = _Coordinator(settings, self.registry, self._store, self.history_limit, self._number_allocator,
            revision_changed=self._processing_changed)
        self._report_cache.clear()
        self._states.clear()
        self._step_counts.clear()
        self._step, self._sent_times, self._paused = None, {}, False
        self._ais_step_profiles.clear()
        self.current_time = self._receive_time = start_time
        self._total_frames = self._total_rejected = 0
        self._received_valid_message = False
        self._error = ""
        self._stop_reason = "stopped"
        self._session_wall_started = time.monotonic()
        # Calibrate UTC epoch to monotonic time once; wall-clock adjustments
        # never silently become experimental delivery delays afterwards.
        anchor_time = realtime_monotonic if effective_mode == "realtime" else time.monotonic()
        self._realtime_anchor = anchor_time - realtime_offset
        if effective_mode == "realtime":
            self.current_time = realtime_offset
            self._coordinator.align_grids(settings.fusion_start, realtime_offset)
        elif start_time > settings.fusion_start:
            self._coordinator.align_grids(settings.fusion_start, start_time)
        self.changed.notify_all()
        return {"session_id": self.session_id, "recording_path": None, "clock_mode": self.clock_mode,
                "effective_clock_mode": effective_mode, "start_time": self.current_time}

    def create_session(self, name=None):
        """Explicitly end the old surveillance session and reset its allocator."""
        if self.session_id is not None:
            self.close_session()
        with self.changed:
            self._stopping.clear()
            self._clock_wakeup.clear()
            self.session_name = str(name).strip() if name else datetime.now().astimezone().strftime("Surveillance %Y-%m-%d %H:%M")
            if self._auto_realtime_epoch:
                self._initial["epoch"] = datetime.now(timezone.utc).isoformat()
            return self._begin(self._initial)

    def _finish_execution(self, reason="completed", local_end=None):
        if self._execution is None or self._execution.get("state") == "completed":
            return
        known = self._execution.get("last_local_time", self._execution["local_start"]) if local_end is None else local_end
        known = round(max(self._execution["local_start"], float(known)), 6)
        ended = round(known+self._execution["session_offset"], 6)
        self._execution.update(session_end=ended, local_end=known, end_time_basis="producer_end" if local_end is not None else "last_committed_step",
                               state="completed", end_reason=reason, ended_at=datetime.now(timezone.utc).isoformat())
        self._store.write_execution(self._execution)
        self._store.write_event(dict(kind="execution_ended", execution_id=self._execution["id"], time=self.current_time, reason=reason))

    def _begin_execution(self, public, identifier, start_time, rate=1.0):
        """Bind one sequential local run to a continuous surveillance timeline."""
        identifier = str(UUID(identifier)) if identifier else str(uuid4())
        if identifier == self.session_id:
            raise ValueError("Use a new execution identifier distinct from the surveillance session identifier.")
        local = _finite(start_time, "Execution local start", 0)
        rate = _finite(rate, "Execution pacing rate", 0)
        if not self.test_mode and rate != 1.0:
            raise ValueError("Normal mode runs the simulator at 1x. Enable test mode for acceleration.")
        if self.causal_input:
            # The clock owner may identify the run and its time origin. The
            # receiver supplies all scientific settings and source priors.
            clock = public or {}
            public = {**self._initial, **{key: clock[key] for key in ("epoch", "name") if key in clock}}
        public = self._public_for_reception(public)
        settings = _clock_config(public)
        expected_sources = _validated_source_contexts(public)
        if self._execution is not None and self._execution["id"] == identifier:
            if self.causal_input:
                raise ValueError("Begin a new causal execution after a clock connection is lost.")
            if self._execution.get("state") == "completed":
                raise ValueError("A completed execution cannot be restarted; begin a new execution.")
            if public != self.public_config:
                raise ValueError("An execution cannot change its public tracking configuration while reconnecting.")
            target = round(self._execution["session_offset"]+local, 6)
            if target < self.current_time-1e-6:
                # Reception coasted while this run was paused/slower. Start a
                # new mapping segment, without rewriting earlier origins.
                target = _causal_microsecond(self.current_time)
                self._execution["session_offset"] = round(target-local, 6)
                self._execution.setdefault("time_segments", []).append(dict(local_start=local, session_start=target, session_offset=self._execution["session_offset"]))
                original_epoch = datetime.fromisoformat(public["epoch"].replace("Z", "+00:00"))
                self.settings.epoch_datetime = original_epoch-timedelta(seconds=self._execution["session_offset"])
                self.codec = SapientCodec(self.settings)
                self.registry.codec = self.codec
                self._store.write_execution(self._execution)
            self._coordinator.advance(target)
            self._coordinator.local_clock_active = True
            self.current_time = self._receive_time = target
            self._effective_mode = "simulated"
            self._paused = False
            self._store.write_event(dict(kind="execution_reconnected", execution_id=identifier, time=target, local_time=local))
            if self._execution["speeds"][-1]["rate"] != rate:
                self._execution["speeds"].append(dict(local_time=local, session_time=target, rate=rate))
                self._store.write_execution(self._execution)
            return self._execution_response()
        if identifier in self._seen_execution_ids:
            raise ValueError("The execution identifier already exists; history cannot be overwritten.")
        self._finish_execution("next_execution")
        previous = getattr(self, "_coordinator", None)
        if previous is not None:
            for _, record in previous.waiting:
                record.status, record.decision_at, record.reason = "execution_ended_unprocessed", self.current_time, "Execution boundary closed its association context."
                self._store.update_report(record)
        if self.test_mode and self.recording_path is not None:
            self._store.set_metadata("end_reason", "superseded_execution")
            self._close_capture("interrupted")
        self._tail_end = None
        self._coasting_rate = 1.0
        for item in list(self._connections.values()):
            self._connection_event(item, "source_disconnected", "execution_boundary")
            _interrupt_request(item["socket"])
        self._generation += 1
        self._connections.clear()
        self._states.clear()
        if self.test_mode:
            self.public_config = public
            self._open_capture(public.get("name", "Test"))
            last, self.current_time = -1.0, 0.0
        else:
            last = previous.result.snapshots[-1].time if previous is not None and previous.result.snapshots else -1.0
        # Only exact coincident boundaries require one administrative microsecond.
        target = _causal_microsecond(max(self.current_time, round(last+0.000001, 6)))
        offset = round(target-local, 6)
        settings.epoch_datetime = settings.epoch_datetime-timedelta(seconds=offset)
        settings.fusion_start += offset
        self.public_config, self.settings = public, settings
        self.codec = SapientCodec(settings)
        self.registry = SourceRegistry(
            self.codec, expected_sources, allow_unknown=True,
        )
        if self.causal_input:
            self._reset_causal_ingress()
            self._wire_registry = SourceRegistry(self.codec, expected_sources, allow_unknown=True)
        marker = dict(id=identifier, number=self._execution_count+1, scenario_name=public.get("name", "Simulation"), seed=public.get("seed"),
            session_start=target, session_end=None, session_offset=offset, local_start=local, local_end=None,
            configuration=public, speeds=[dict(local_time=local, session_time=target, rate=float(rate))], state="running",
            created_at=datetime.now(timezone.utc).isoformat(), ended_at=None)
        marker["time_segments"] = [dict(local_start=local, session_start=target, session_offset=offset)]
        marker["last_local_time"] = local
        if self.causal_input:
            marker["causal_next_number"] = self._number_allocator.next_number
        self._execution = marker
        self._execution_count += 1
        self._seen_execution_ids.add(identifier)
        self._store.execution_id = identifier
        self._store.write_execution(marker)
        self._coordinator = _Coordinator(settings, self.registry, self._store, self.history_limit, self._number_allocator, marker,
            revision_changed=self._processing_changed)
        if previous is not None and not self.test_mode:
            self._coordinator.result.snapshots = previous.result.snapshots
        self._coordinator.align_grids(settings.fusion_start, target)
        self.current_time = self._receive_time = target
        self._effective_mode, self._paused = "simulated", False
        self._step, self._sent_times = None, {}
        self._ais_step_profiles.clear()
        self._step_counts.clear()
        self._store.write_event(dict(kind="execution_started", execution_id=identifier, number=marker["number"], time=target,
            local_time=local, previous_context_closed=previous is not None))
        if self.causal_input:
            self._store.start_causal_capture("test", self.public_config, marker=deepcopy(marker))
        return self._execution_response()

    def _execution_response(self):
        return dict(session_id=self.session_id, session_name=self.session_name, recording_path=str(self.recording_path),
            execution_id=self._execution["id"], execution_number=self._execution["number"], session_offset=self._execution["session_offset"],
            time=self.current_time, start_time=self._execution["local_start"], effective_clock_mode=self._effective_mode,
            test_mode=self.test_mode, temporal_mode=self.settings.temporal_mode, publication_period=self.settings.fusion_period,
            cycle_interval=self.settings.cycle_interval,
            desktop_processing=self._desktop_temporal_mode is not None, causal_input=self.causal_input)

    def _command(self, request, connection=None):
        action = request.get("action")
        with self.changed:
            if not self._active:
                raise RuntimeError("Reception is stopped.")
            if action == "begin":
                if self._clock_owner is not None and connection is not self._clock_owner:
                    raise ValueError("The active simulated session already has a clock owner.")
                response = self._begin_execution(request.get("public_config"), request.get("requested_session_id"),
                    request.get("start_time", 0.0), request.get("rate", 1.0))
                self._clock_owner = connection
                return response
            if request.get("session_id") != self.session_id:
                raise ValueError("Session command does not belong to the active session.")
            if connection is not self._clock_owner:
                raise ValueError("Only the session clock owner can control simulated time.")
            if action == "begin_step":
                if self._effective_mode != "simulated" or self._paused:
                    raise ValueError("Explicit steps require an unpaused simulated-clock session.")
                target = round(_finite(request["time"], "Step local time", 0)+self._execution["session_offset"], 6)
                if target < self.current_time-1e-6:
                    raise ValueError("A clock step cannot move surveillance time backwards.")
                if self._step is not None:
                    raise ValueError("The previous clock step has not been committed.")
                if not self._capture_only:
                    self._coordinator.check_budget(target)
                fields = {"action", "session_id", "time"}
                if not self.causal_input:
                    fields.update(("sent_times_by_report", "ais_metadata_by_report"))
                if request.keys() - fields:
                    raise ValueError("Unexpected step fields. The causal input transport accepts only the step clock.")
                if self.causal_input:
                    with self._ingress_lock:
                        if self._sealed_input_at is not None and target <= self._sealed_input_at:
                            raise ValueError("A committed step cannot reopen.")
                        if self._ingress_error is not None:
                            raise ValueError(self._ingress_error)
                        self._step = self._receive_time = target
                        self._step_counts.clear()
                    return {"time": target}
                offset = self._execution["session_offset"]
                sent_times = {node: {report: float(stamp)+offset for report, stamp in values.items()} for node, values in (request.get("sent_times_by_report") or {}).items()}
                ais_profiles = validate_ais_profiles(
                    request.get("ais_metadata_by_report", {}), sent_times, self.history_limit,
                )
                self._step = self._receive_time = target
                self._step_counts.clear()
                self._sent_times = sent_times
                self._ais_step_profiles = ais_profiles
                return {"time": target}
            if action == "commit_step":
                target = round(_finite(request["time"], "Commit local time", 0)+self._execution["session_offset"], 6)
                if self.causal_input:
                    return self._commit_causal_step(target, request.get("expected_counts", {}))
                if self._step is None or abs(target-self._step)>1e-6:
                    raise ValueError("Commit must match the open clock step.")
                expected = request.get("expected_counts", {})
                if any(not isinstance(count, int) or count < 0 for count in expected.values()):
                    raise ValueError("Expected frame counts must be nonnegative integers.")
                generation, deadline = self._generation, time.monotonic()+10
                while any(self._step_counts[node] < count for node, count in expected.items()):
                    if not self._active or generation != self._generation:
                        raise RuntimeError("The session stopped while waiting for complete frames.")
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Expected complete SAPIENT frames did not arrive.")
                    self.changed.wait(min(remaining, 0.1))
                frames = self._coordinator.advance(target)
                self.current_time = target
                self._execution["last_local_time"] = float(request["time"])
                self._step = None
                self._sent_times = {}
                self._ais_step_profiles.clear()
                return {"time": target, "local_time": request["time"], "session_offset": self._execution["session_offset"], "execution_id": self._execution["id"], "snapshots": [asdict(frame) for frame in frames], "statistics": self.statistics()}
            if action == "pause":
                if self._effective_mode != "simulated":
                    raise ValueError("The receiver has no active simulated execution to pause.")
                if self._step is not None:
                    raise ValueError("Commit the open clock step before pausing the simulation.")
                paused = bool(request.get("paused", True))
                if paused != self._paused:
                    self._store.write_event({"kind": "simulation_paused" if paused else "simulation_resumed",
                        "time": self.current_time, "execution_id": self._execution["id"],
                        "local_time": self._execution["last_local_time"]})
                self._paused = paused
                return {"paused": self._paused, "time": self.current_time}
            if action == "end":
                if self._step is not None:
                    raise ValueError("Commit the open clock step before ending the session.")
                if self._capture_only:
                    local = _finite(request.get("time"), "Capture end", 0)
                    if round(local + self._execution["session_offset"], 6) != self._sealed_input_at:
                        raise ValueError("The capture must end at its last committed instant.")
                    self._finish_execution("producer_ended", local)
                    self._store.write_causal_event(self.current_time, "end")
                    if self._ingress_error is not None:
                        self._error = self._ingress_error
                        self._store.set_metadata("causal_incomplete_reason", self._error)
                    self._close_capture("interrupted" if self._error else "completed")
                    self._effective_mode = "waiting"
                    self._clock_owner = None
                    return {"session_id": self.session_id, "time": self.current_time}
                self._finish_execution("producer_ended", request.get("time"))
                frames = []
                pace_tail = self._pace_prediction_tail and request.get("pace_tail") is True
                if self.test_mode or pace_tail:
                    self._coordinator.local_clock_active = False
                    if self.causal_input:
                        self._store.write_causal_event(self.current_time, "end")
                    tail_end = self._coordinator.prediction_tail_end(
                        self.current_time, self.settings.tracking.timeout)
                    tail_event = {"kind": "prediction_tail", "time": self.current_time,
                        "until": tail_end, "reference_available": False}
                    if self._coordinator.temporal_mode == "available":
                        tail_event["basis"] = "kinematic_origin_and_group_deadlines"
                    self._store.write_event(tail_event)
                    cycles = max(0, math.floor((tail_end-self._coordinator.next_cycle+1e-9)/self.settings.fusion_period)+1)
                    checks = math.floor(tail_end)-math.floor(self.current_time)
                    batches = (max(0, math.floor((tail_end-self._coordinator.next_batch+1e-9)/self.settings.cycle_interval)+1)
                               if self.settings.cycle_interval is not None else 0)
                    if self.causal_input and self._ingress_error is not None:
                        self._error = self._ingress_error
                        self._close_capture("interrupted")
                        self._effective_mode = "waiting"
                    elif max(cycles, checks, batches) > MAX_PREDICTION_TAIL_CYCLES:
                        self._error = "The prediction tail exceeds the finite cycle budget; the capture is interrupted."
                        self._store.write_event({"kind": "prediction_tail_budget", "time": self.current_time,
                            "requested_cycles": cycles, "requested_maintenance_checks": checks, "requested_batches": batches,
                            "limit": MAX_PREDICTION_TAIL_CYCLES})
                        self._close_capture("interrupted")
                        self._effective_mode = "waiting"
                    elif pace_tail:
                        self._tail_end = tail_end
                        rate = self._execution["speeds"][-1]["rate"] or 1.0
                        self._start_coasting("producer_ended", rate=rate)
                    else:
                        frames = self._advance_tail(tail_end)
                        self.current_time = tail_end
                        self._close_capture("completed")
                        self._effective_mode = "waiting"
                else:
                    self._start_coasting("producer_ended")
                self._clock_owner = None
                if self.causal_input:
                    return {"session_id": self.session_id, "time": self.current_time}
                return {"session_id": self.session_id, "time": self.current_time,
                    "snapshots": [asdict(frame) for frame in frames]}
            if action == "rate":
                rate = _finite(request.get("rate"), "Simulation rate", 0)
                if not self.test_mode and rate != 1.0:
                    raise ValueError("Normal mode permits only 1x simulation.")
                local = _finite(request.get("time", 0), "Rate local time", 0)
                item = dict(local_time=local, session_time=local+self._execution["session_offset"], rate=rate)
                self._execution["speeds"].append(item)
                self._store.write_execution(self._execution)
                self._store.write_event(dict(kind="execution_rate", execution_id=self._execution["id"], time=item["session_time"], rate=rate))
                return item
            raise ValueError("Unknown local session command.")

    def _receive(self, payload, token, generation):
        if self.causal_input:
            return self._stage_causal_frame(payload, token, generation)
        wall = time.time()
        with self.changed:
            if generation != self._generation or not self._active:
                raise ConnectionError("Connection belongs to an earlier session.")
            if self._effective_mode == "waiting" and not self.test_mode:
                self._effective_mode = "realtime"
                self._store.set_metadata("effective_clock_mode", "realtime")
            received = self._receive_time if self._effective_mode == "simulated" else self._wall_clock_time()
            acknowledgement = self._apply_frame(payload, token, self._connections, received, wall)
            if self.settings.temporal_mode == "immediate" and self._effective_mode == "realtime":
                self._clock_wakeup.set()
            return acknowledgement

    def _causal_arrival_time(self):
        if self.test_mode:
            return self._step
        instant = self._wall_clock_time()
        # Preserve the measured monotonic instant for immediate processing.
        # No two separately timestamped frames are binned into a cohort.
        return instant if self.settings.temporal_mode == "immediate" else _causal_microsecond(instant)

    def _stage_causal_frame(self, payload, token, generation):
        """Date the complete frame before any scientific work on the receiver."""
        with self._ingress_lock:
            if generation != self._generation or not self._active:
                raise ConnectionError("Connection belongs to an earlier session.")
            if self.test_mode and self._step is None:
                self._ingress_error = "A complete SAPIENT frame arrived outside an open clock step."
                raise ConnectionError(self._ingress_error)
            received = self._causal_arrival_time()
            wall = time.time()
            if len(self._ingress_events) >= self.history_limit:
                self._ingress_error = "The complete-frame ingress queue reached capacity."
                raise ConnectionError(self._ingress_error)
            item = self._connections[token]
            raw = SapientMessage()
            try:
                raw.ParseFromString(payload)
            except Exception:
                pass
            node = item.get("wire_source_id") or raw.node_id
            acknowledgement = None
            if raw.WhichOneof("content") == "registration":
                accepted = False
                try:
                    message = self.codec.parse(payload)
                    node = item.get("wire_source_id") or str(UUID(message.node_id))
                    if node != message.node_id or self._wire_bindings.get(node, token) != token:
                        raise ValueError("A source must use a single registered TCP flow.")
                    if node not in self._wire_registry.contexts and len(self._wire_registry.contexts) >= 512:
                        raise ValueError("Reception source capacity reached.")
                    self._wire_registry.handle(message, None, received)
                    self._wire_bindings[node] = token
                    item["wire_source_id"] = node
                    accepted = True
                except (ValueError, KeyError):
                    pass
                try:
                    acknowledgement = self.codec.acknowledgement(raw.node_id, accepted=accepted,
                                                                 time=received).SerializeToString()
                except ValueError:
                    pass
            self._ingress_events.append((received, node, item["connection_id"], "frame", payload, wall))
            if self.test_mode:
                self._step_counts[node] += 1
        if self.test_mode:
            with self.changed:
                self.changed.notify_all()
        elif self.settings.temporal_mode == "immediate":
            self._clock_wakeup.set()
        return acknowledgement

    def _commit_causal_step(self, target, counts):
        """Certify transport reads. The count never enters the coordinator."""
        if not isinstance(counts, dict) or any(type(count) is not int or count < 0 for count in counts.values()):
            raise ValueError("Expected complete-frame counts must be nonnegative integers.")
        if any(node != str(UUID(node)) for node in counts):
            raise ValueError("Expected complete-frame counts require canonical source UUIDs.")
        expected = {node: count for node, count in counts.items() if count}
        generation, deadline = self._generation, time.monotonic()+IO_TIMEOUT
        try:
            while True:
                if not self._active or generation != self._generation:
                    raise ConnectionError("The session stopped while waiting for complete frames.")
                with self._ingress_lock:
                    if target != self._step:
                        raise ValueError("Commit must match the open clock step.")
                    if self._ingress_error is not None:
                        raise ConnectionError(self._ingress_error)
                    actual = dict(self._step_counts)
                    if any(count > expected.get(node, 0) for node, count in actual.items()):
                        raise ConnectionError("Unexpected complete SAPIENT frames in the clock step.")
                    if actual == expected:
                        self._step = None
                        break
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Expected complete SAPIENT frames did not arrive.")
                self.changed.wait(min(remaining, 0.1))
        except (ConnectionError, TimeoutError) as error:
            with self._ingress_lock:
                self._step = None
                self._ingress_error = str(error)
            self._error = str(error)
            self._store.set_metadata("causal_incomplete_reason", str(error))
            raise
        self._advance_causal(target)
        local = round(target-self._execution["session_offset"], 6)
        self.current_time = target
        self._execution["last_local_time"] = local
        return {"time": target, "local_time": local, "session_offset": self._execution["session_offset"],
                "execution_id": self._execution["id"]}

    @staticmethod
    def _source_order(node):
        try:
            return (False, UUID(node).hex)
        except ValueError:
            return (True, node)

    def _advance_causal(self, target, *, replay=False):
        """Release complete frames and then close temporal work at each instant."""
        batches = defaultdict(list)
        with self._ingress_lock:
            if self._sealed_input_at is not None and target < self._sealed_input_at:
                raise ValueError("The complete-frame clock cannot move backwards.")
            while self._ingress_events and self._ingress_events[0][0] <= target:
                when, *event = self._ingress_events.popleft()
                batches[when].append(event)
            self._sealed_input_at = target
        for when, events in batches.items():
            if not self._capture_only and (self.test_mode or self._received_valid_message):
                self._coordinator.advance(when, maintenance=False, inclusive=False)
            if not replay:
                events.sort(key=lambda event: self._source_order(event[0]))
            for _, connection, kind, payload, wall in events:
                item = self._causal_connections.setdefault(connection, {"connection_id": connection, "source_id": None})
                if kind == "frame":
                    self._apply_frame(payload, connection, self._causal_connections, when, wall)
                else:
                    self._apply_causal_disconnect(connection, item, when, wall)
            if not self._capture_only and (self.test_mode or self._received_valid_message):
                self._coordinator.advance(when, maintenance=False)
        if (not self._capture_only and target not in batches
                and (self.test_mode or self._received_valid_message)):
            self._coordinator.advance(target, maintenance=False)
        self._store.write_causal_event(target, "boundary")

    def _apply_causal_disconnect(self, connection, item, when, wall, *, after_boundary=False):
        kind = "disconnect_after_boundary" if after_boundary else "disconnect"
        self._store.write_causal_event(when, kind, connection)
        self._connection_event(item, "source_disconnected", logical=when, wall=wall)
        state = self._states.get(item["source_id"])
        if state and state.get("connection_token") == connection:
            state.update(connected=False, disconnected_wall=wall)
        self._causal_connections.pop(connection, None)

    def _advance_tail(self, target):
        if self.causal_input:
            self._store.write_causal_event(target, "tail")
        return self._coordinator.advance_due_tail_boundaries(target)

    def initialize_replay(self, public, *, marker=None, in_memory=False):
        """Create a fresh scientific receiver without opening any TCP sockets."""
        with self.changed:
            if not self.causal_input or self.session_id is not None:
                raise RuntimeError("Causal replay requires a fresh causal receiver.")
            if self.test_mode != (marker is not None):
                raise ValueError("A simulated capture needs its original execution clock mapping.")
            self.session_name = "Causal replay"
            self._begin(public)
            self._open_capture(self.session_name, in_memory=in_memory)
            if marker is not None:
                self._execution = deepcopy(marker)
                self.settings.epoch_datetime -= timedelta(seconds=marker["session_offset"])
                self.settings.fusion_start += marker["session_offset"]
                self.codec = SapientCodec(self.settings)
                self.registry.codec = self.codec
                self._number_allocator = TrackNumberAllocator(marker["causal_next_number"])
                self._store.execution_id = marker["id"]
                self._store.write_execution(self._execution)
                self._coordinator = _Coordinator(self.settings, self.registry, self._store,
                    self.history_limit, self._number_allocator, self._execution,
                    revision_changed=self._processing_changed)
                self.current_time = marker["session_start"]
                self._coordinator.align_grids(self.settings.fusion_start, self.current_time)
                self._effective_mode = "simulated"
            else:
                self.current_time = 0.0
            self._store.start_causal_capture("test" if self.test_mode else "normal",
                                             self.public_config, marker=marker)
            return self._store

    def replay_event(self, when, kind, connection=None, payload=None, received_wall=None):
        """Consume the exact applied ingress order and clock from a capture."""
        with self.changed:
            if kind in {"frame", "disconnect"}:
                if self._sealed_input_at is not None and when <= self._sealed_input_at:
                    raise ValueError("A replayed input precedes a recorded clock boundary.")
                wall_time = time.time() if received_wall is None else received_wall
                self._ingress_events.append((when, "", connection, kind, payload, wall_time))
            elif kind == "boundary":
                self._advance_causal(when, replay=True)
                self.current_time = when
            elif kind == "disconnect_after_boundary":
                item = self._causal_connections[connection]
                self._apply_causal_disconnect(connection, item, when, time.time(), after_boundary=True)
            elif kind == "end":
                self._coordinator.local_clock_active = False
                self._coordinator.prediction_tail_end(when, self.settings.tracking.timeout)
                self._store.write_causal_event(when, "end")
            elif kind == "tail":
                self._advance_tail(when)
                self.current_time = when
            else:
                raise ValueError(f"Unknown causal replay event: {kind}")

    def _apply_frame(self, payload, token, connections, received, wall):
        """Decode and apply a complete input frame to the scientific receiver."""
        raw = SapientMessage()
        try:
            raw.ParseFromString(payload)
        except Exception:
            pass
        bound_node = connections[token]["source_id"]
        node, kind = raw.node_id or bound_node or "", raw.WhichOneof("content") or "invalid"
        self._total_frames += 1
        if kind == 'detection_report':
            self._coordinator._counts['received'] += 1
        if not self.causal_input:
            self._step_counts[node] += 1
        frame_id = self._store.write_frame(node, kind, received, wall, payload)
        if self.causal_input:
            self._input_ordinal += 1
            self._store.write_causal_event(received, "frame", connections[token]["connection_id"], frame_id=frame_id)
        if self._capture_only:
            if kind == "registration":
                connections[token]["source_id"] = node
            return None
        if node in self._states:
            self._states[node]["messages_received"] += 1
            self._states[node].update(last_received_at=received, last_received_wall=wall, last_content=kind)
        acknowledgement = None
        record = None
        duplicate_report_id = None
        try:
            message = self.codec.parse(payload)
            if kind == "registration":
                if bound_node is not None and bound_node != node:
                    raise ValueError("A TCP connection can register only one source node.")
                if node not in self._states and len(self._states) >= 512:
                    raise ValueError("Reception source capacity reached.")
                existing = self._states.get(node)
                if self.causal_input and existing and existing["connected"] and existing["connection_token"] != token:
                    raise ValueError("A source must use a single registered TCP flow.")
                if self.causal_input:
                    self.registry.handle(message, None, received)
                self._states.setdefault(node, {"source_id": node, "messages_received": 1, "messages_rejected": 0})
                state = self._states[node]
                old_token = state.get("connection_token")
                if not self.causal_input and old_token is not None and old_token != token and old_token in self._connections:
                    self._connections[old_token]["closing_reason"] = "source_reconnected"
                    _interrupt_request(self._connections[old_token]["socket"])
                connections[token]["source_id"] = node
                state.update(connected=True, registered=False, status_received=False, connection_token=token)
            elif node not in self._states or connections[token]["source_id"] != node:
                raise ValueError("Each TCP connection must register its source before sending products.")
            state = self._states[node]
            state.update(last_received_at=received, last_received_wall=wall, last_content=kind)
            report_id = raw.detection_report.report_id if kind == "detection_report" else ""
            sent = None if self.causal_input else self._sent_times.get(node, {}).get(report_id)
            observation = None if self.causal_input and kind == "registration" else self.registry.handle(message, sent, received)
            profile = None if self.causal_input else self._ais_step_profiles.get((node, report_id))
            if observation is not None and profile is not None and observation.ais_mode is None:
                observation = profile.apply(observation)
            if observation is not None and self.causal_input:
                observation = replace(observation, ingress_order=self._input_ordinal)
            if observation is not None and self.test_mode and (
                    self._capture_state != "recording" or self._tail_end is not None):
                raise ValueError("Start a local test execution before sending observations.")
            context = self.registry.contexts[node]
            if not self._received_valid_message:
                # Do not publish a fictitious history while listening to
                # an empty socket. Start at the first available message.
                if self._effective_mode == "realtime":
                    self._coordinator.align_grids(self.settings.fusion_start, received)
                self._received_valid_message = True
            self._coordinator.tracker.contexts[node] = context
            state.update(kind=context.kind, name=context.name, registered=True,
                         status_received=node in self.registry._status_received, last_error="")
            if context.kind == "radar":
                state["observation_period"] = context.period
            if kind == "registration":
                if bound_node is None:
                    self._connection_event(connections[token], "source_connected", logical=received, wall=wall)
                acknowledgement = self.codec.acknowledgement(node, time=received).SerializeToString()
                self._store.write_frame(node, "registration_ack", received, wall, acknowledgement, "receiver_to_source")
            elif observation is not None:
                record = ReportRecord(observation.report_id, node, observation.kind, observation.observed_at,
                    None, None, sent_at=sent, received_at=received,
                    effective_delay=None if sent is None else received-sent, values=observation.values,
                    identity=observation.identity, classification=observation.classification,
                    payload_bytes=len(payload), message_text=str(message),
                    ais_mode=observation.ais_mode, ais_class=observation.ais_class,
                    navigation_status=observation.navigation_status, velocity_enu=observation.velocity_enu,
                    velocity_std_enu=observation.velocity_std_enu, ais_fixed_period=observation.ais_fixed_period)
                record.execution_id = self._execution["id"] if self._execution else None
                record.observed_local_at = observation.observed_at-(self._execution["session_offset"] if self._execution else 0.0)
                record.observed_utc = raw.timestamp.ToDatetime(tzinfo=timezone.utc).isoformat()
                record.received_wall_at = wall
                if not self._store.claim_report(node, observation.report_id):
                    duplicate_report_id = observation.report_id
                    # The wire attempt is already retained in frames. Do
                    # not shadow the original logical report or its decision.
                    record = None
                    raise ValueError("Duplicate source/report identifier.")
                if len(self._coordinator.waiting) >= self.history_limit:
                    raise ValueError("Bounded pending-observation capacity reached before the next fusion cycle.")
                record.status = "pending_fusion"
                self._store.add_report(record)
                self._report_cache.append(record)
                self._coordinator.waiting.append((observation, record))
                state.update(last_detection_received_at=received, last_detection_received_wall=wall)
            event = {"time": received, "source_id": node, "kind": kind, "direction": "source_to_receiver", "payload_bytes": len(payload)}
            if kind != "detection_report":
                self._coordinator.result.control_messages.append(event)
        except (ValueError, KeyError) as error:
            self._total_rejected += 1
            if kind == 'detection_report':
                self._coordinator._counts['rejected'] += 1
            if node in self._states:
                self._states[node]["messages_rejected"] += 1
                self._states[node]["last_error"] = str(error)
            if record is not None:
                record.status, record.reason, record.decision_at = "invalid", str(error), received
                self._store.add_report(record)
                self._report_cache.append(record)
            event = {"time": received, "source_id": node,
                "kind": "duplicate_report_received" if duplicate_report_id else "rejected_message",
                "report_id": duplicate_report_id, "error": str(error), "frame_id": frame_id}
            self._store.write_event(event)
            if kind == "registration" and node:
                try:
                    acknowledgement = self.codec.acknowledgement(node, accepted=False, time=received).SerializeToString()
                except ValueError:
                    pass
        finally:
            self.changed.notify_all()
        return acknowledgement

    def _connection_event(self, item, kind, reason="", error="", *, logical=None, wall=None):
        """Technical lifecycle evidence, never a sensor loss or a metric."""
        if logical is None:
            logical = self._receive_time if self._effective_mode == "simulated" else self._wall_clock_time()
        self._store.write_event({"kind": kind, "time": logical, "wall_time": time.time() if wall is None else wall,
            "clock_mode": self.clock_mode, "source_id": item["source_id"],
            "connection_id": item["connection_id"], "reason": reason, "error": error})

    def _disconnected(self, token, generation, reason="peer_closed", error=""):
        if self.causal_input:
            self._stage_causal_disconnect(token, generation, reason)
            return
        with self.changed:
            item = self._connections.pop(token, None)
            if item and generation == self._generation:
                self._connection_event(item, "source_disconnected",
                    item.get("closing_reason", reason if self._active else "receiver_stopped"), error)
                state = self._states.get(item["source_id"])
                if state and state.get("connection_token") == token:
                    state["connected"] = False
                    state["disconnected_wall"] = time.time()
            self.changed.notify_all()

    def _stage_causal_disconnect(self, token, generation, reason):
        with self._ingress_lock:
            if generation != self._generation:
                return
            item = self._connections.pop(token, None)
            if item is None:
                return
            source = item.get("wire_source_id", "")
            if self._wire_bindings.get(source) == token:
                del self._wire_bindings[source]
            if not self._active:
                return
            if self.test_mode and self._step is None:
                # The transport may close after the last committed step.
                # There is then no new logical time at which to apply input.
                when = None
            else:
                when = self._causal_arrival_time()
                self._ingress_events.append((when, source, item["connection_id"], "disconnect", None, time.time()))
            if self.test_mode and self._effective_mode == "simulated" and reason == "transport_error":
                self._ingress_error = self._ingress_error or "A SAPIENT connection failed during the clocked capture."
        if self.test_mode:
            with self.changed:
                if when is None:
                    connection = item["connection_id"]
                    scientific = self._causal_connections.get(connection)
                    if scientific and self._store.connection is not None:
                        self._apply_causal_disconnect(connection, scientific, self.current_time, time.time(),
                                                      after_boundary=True)
                    else:
                        state = self._states.get(source)
                        if state and state.get("connection_token") == connection:
                            state.update(connected=False, disconnected_wall=time.time())
                self.changed.notify_all()
        elif self.settings.temporal_mode == "immediate":
            self._clock_wakeup.set()

    def _wall_clock_time(self, wall_time=None):
        if self._effective_mode == "coasting" and self._paused:
            return self.current_time
        wall_time = time.monotonic() if wall_time is None else wall_time
        now = (wall_time-self._realtime_anchor)*self._coasting_rate
        return min(now, self._tail_end) if self._tail_end is not None else now

    def _realtime_loop(self):
        while not self._stopping.is_set():
            self._clock_wakeup.wait(0.05)
            self._clock_wakeup.clear()
            if self._stopping.is_set():
                return
            try:
                with self.lock:
                    if (not self._active or self._paused or
                            (not self.causal_input and not self._received_valid_message and self._tail_end is None) or
                            self._effective_mode in {"simulated", "waiting", "stopped"} or self._store is None):
                        continue
                    target = self._wall_clock_time()
                    if self._tail_end is None:
                        immediate = self.settings.temporal_mode == "immediate"
                        if immediate:
                            # Seal strictly before the current clock reading.
                            # A concurrent read of that same instant is still
                            # allowed and will wake this loop again.
                            target = math.nextafter(target, -math.inf)
                        if self.causal_input:
                            if immediate:
                                with self._ingress_lock:
                                    if self._ingress_events and self._ingress_events[-1][0] > target:
                                        self._clock_wakeup.set()
                            else:
                                target = math.floor(target*1e6-1)/1e6
                            if self._sealed_input_at is not None and target <= self._sealed_input_at:
                                continue
                            self._advance_causal(target)
                        else:
                            self._coordinator.advance(target)
                            if immediate and self._coordinator.waiting:
                                self._clock_wakeup.set()
                    else:
                        # The host clock paces visibility. Maintenance and its
                        # recorded expiry times still use the same logical
                        # publication and group boundaries as a capture run.
                        self._advance_tail(target)
                    self.current_time = target
                    if self._tail_end is not None and target >= self._tail_end:
                        if self.test_mode:
                            self._close_capture("completed")
                        self._tail_end = None
                        self._effective_mode = "waiting" if self.test_mode else "realtime"
                        self._coasting_rate = 1.0
                        self._realtime_anchor = time.monotonic()-target
            except Exception as error:
                with self.lock:
                    self._error = str(error)
                    if self.causal_input and self._store is not None:
                        self._store.set_metadata("causal_incomplete_reason", str(error))
                return

    def _start_coasting(self, reason, *, rate=1.0):
        if not self._active or self._store is None:
            return
        if self.causal_input and reason == "control_disconnected":
            self._ingress_error = "The clock control connection closed before the capture completed."
            self._error = self._ingress_error
            self._store.set_metadata("causal_incomplete_reason", self._error)
            self._finish_execution("control_disconnected")
            self._close_capture("interrupted")
            self._effective_mode = "waiting"
            self._step = None
            return
        self._effective_mode = "coasting"
        self._coordinator.local_clock_active = False
        self._paused = False
        self._step = None
        self._sent_times = {}
        self._ais_step_profiles.clear()
        self._coasting_rate = rate
        self._realtime_anchor = time.monotonic()-self.current_time/rate
        self._store.set_metadata("effective_clock_mode", "coasting")
        self._store.write_event({"kind": "clock_coasting", "time": self.current_time,
                                 "reason": reason, "rate": rate})

    def set_post_run_paused(self, paused):
        """Freeze a visible maintenance tail at its last published clock sample."""
        with self.changed:
            if not self._active or self._tail_end is None or self._effective_mode != "coasting":
                return False
            paused = bool(paused)
            if paused == self._paused:
                return False
            self._paused = paused
            if not paused:
                self._realtime_anchor = time.monotonic()-self.current_time/self._coasting_rate
            self._store.write_event({"kind": "simulation_paused" if paused else "simulation_resumed",
                                     "time": self.current_time, "execution_id": self._execution["id"],
                                     "phase": "post_run"})
            self.changed.notify_all()
            return True

    def set_post_run_rate(self, rate):
        """Change the wall-clock pacing of a controlled test tail."""
        rate = _finite(rate, "Maintenance rate", minimum=1e-9)
        with self.changed:
            if (not self.test_mode or not self._active or self._tail_end is None or
                    self._effective_mode != "coasting" or rate == self._coasting_rate):
                return False
            wall_time = time.monotonic()
            logical_time = max(self.current_time, self._wall_clock_time(wall_time))
            self._coasting_rate = rate
            self._realtime_anchor = wall_time-logical_time/rate
            self._store.write_event({"kind": "maintenance_rate", "time": logical_time, "rate": rate,
                                     "execution_id": self._execution["id"], "phase": "post_run"})
            self.changed.notify_all()
            return True

    def _recording_bytes(self):
        if self.recording_path is None:
            return 0
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += Path(str(self.recording_path)+suffix).stat().st_size
            except FileNotFoundError:
                pass
        return total

    def _storage_loop(self):
        while not self._stopping.wait(.1):
            with self.lock:
                if self._store is None:
                    return
                if self.recording_path is None:
                    continue
                size = self._recording_bytes()
                elapsed = time.monotonic()-self._session_wall_started
                reason = ("Recording byte limit reached." if self.max_recording_bytes is not None and size >= self.max_recording_bytes else
                          "Recording wall-time limit reached." if self.max_session_seconds is not None and elapsed >= self.max_session_seconds else "")
                if not reason:
                    continue
                self._error = reason
                self._stop_reason = "quota_reached"
                self._store.write_event({"kind": "recording_limit", "time": self.current_time,
                    "reason": reason, "bytes": size, "wall_seconds": elapsed})
            self.stop()
            return

    def sources(self):
        with self.lock:
            now = time.time() if self._active else getattr(self, "_closed_wall_at", time.time())
            result = []
            for node, state in sorted(self._states.items()):
                context = self.registry.contexts.get(node)
                geometry = {} if context is None else {key: getattr(context, key) for key in
                    ("east", "north", "heading_deg", "bearing_std_deg", "range_std_m", "position_std_m", "fov_deg", "max_range_m")}
                result.append({**{key: value for key, value in state.items() if key != "connection_token"},
                    **geometry, "geometry_origin": "status_report" if state.get("status_received") else None,
                    "age_wall_seconds": None if state.get("last_received_wall") is None else max(0, now-state["last_received_wall"]),
                    "observation_age_wall_seconds": None if state.get("last_detection_received_wall") is None else
                        max(0, now-state["last_detection_received_wall"])})
            return result

    def statistics(self):
        with self.lock:
            coordinator = getattr(self, "_coordinator", None)
            return {"active": self.is_active, "session_id": self.session_id, "time": self.current_time,
                "session_name": self.session_name, "execution": deepcopy(self._execution), "execution_count": self._execution_count,
                "test_mode": self.test_mode, "recording_state": self._capture_state,
                "last_recording_path": str(self.last_recording_path) if self.last_recording_path else None,
                "next_track_number": self._number_allocator.next_number, "track_numbers_exhausted": self._number_allocator.exhausted,
                "clock_mode": self.clock_mode, "effective_clock_mode": self._effective_mode,
                "paused": self._paused, "coasting_rate": self._coasting_rate if self._effective_mode == "coasting" else None,
                "post_run_active": self._active and self._tail_end is not None,
                "temporal_mode": self.settings.temporal_mode if self.session_id else self._desktop_temporal_mode,
                "publication_period": (self.settings.fusion_period if self.session_id else
                                       CONSOLE_PUBLICATION_PERIOD if self._desktop_temporal_mode else None),
                "cycle_interval": (self.settings.cycle_interval if self.session_id else
                                   self._desktop_cycle_interval if self._desktop_temporal_mode == "reference" else None),
                "state": "running" if self.is_active else self._stop_reason,
                "recording_bytes": self._recording_bytes(), "max_recording_bytes": self.max_recording_bytes,
                "max_session_seconds": self.max_session_seconds,
                "frames_received": self._total_frames, "messages_rejected": self._total_rejected,
                "processing_revision": self._processing_revision,
                "connections": len(self._connections), "sources": len(self._states),
                "report_cache": len(self._report_cache), "pending_observations": (
                    len(coordinator.waiting)+(coordinator.group_gate.pending_report_count if coordinator.group_gate else 0)) if coordinator else 0,
                "snapshot_cache": len(coordinator.result.snapshots) if coordinator else 0, "history_limit": self.history_limit,
                "error": self._error, "recording_path": str(self.recording_path) if self.recording_path else None}

    def view_result(self, snapshot_limit=None, report_limit=None):
        """Detach a recent UI window without copying omitted report history."""
        for value in (snapshot_limit, report_limit):
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ValueError("View limits must be nonnegative integers or None.")

        def recent(items, limit):
            if limit is None:
                return list(items)
            return list(islice(reversed(items), limit))[::-1]

        with self.lock:
            if not hasattr(self, "_coordinator"):
                return RunResult(self.session_id or "inactive", deepcopy(getattr(self, "public_config", self._initial)),
                    state="stopped" if self.session_id or self.last_recording_path is not None or self._stop_reason == "closed" else "waiting")
            return RunResult(self.session_id, deepcopy(self.public_config),
                snapshots=recent([item for item in self._coordinator.result.snapshots if self._execution is None or item.execution_id == self._execution["id"]], snapshot_limit),
                reports=deepcopy(recent([item for item in self._report_cache if self._execution is None or item.execution_id == self._execution["id"]], report_limit)),
                control_messages=deepcopy(list(self._coordinator.result.control_messages)),
                versions=deepcopy(self._session_versions),
                state="running" if self.is_active else "stopped")

    def stop_reception(self):
        """Stop inputs, scientific time, publications and this capture."""
        with self.changed:
            active = self._active
            if not active:
                return
            if self.causal_input:
                # Freeze intake before closing the last observable instant.
                with self._ingress_lock:
                    self._active = False
                    target = self._causal_arrival_time()
                if not self.test_mode and self._store.connection is not None and not self._error:
                    self._advance_causal(target)
                    self.current_time = target
            else:
                self._active = False
                if (not self.test_mode and self.settings.temporal_mode == "immediate"
                        and self._coordinator.waiting and not self._error):
                    self.current_time = self._wall_clock_time()
                    self._coordinator.advance(self.current_time)
            self._closed_wall_at = time.time()
            self._stopping.set()
            self._clock_wakeup.set()
            self._effective_mode = "stopped"
            self._generation += 1
            if self._stop_reason != "quota_reached":
                self._stop_reason = "reception_stopped"
            for connection in list(self._control_connections):
                _interrupt_request(connection)
            for item in list(self._connections.values()):
                self._connection_event(item, "source_disconnected", "reception_stopped")
                _interrupt_request(item["socket"])
            for state in self._states.values():
                if state.get("connected") or state.get("disconnected_wall") is None:
                    state["disconnected_wall"] = self._closed_wall_at
                state["connected"] = False
            self._step, self._sent_times, self._clock_owner, self._paused = None, {}, None, False
            self._ais_step_profiles.clear()
            self._step_counts.clear()
            self.changed.notify_all()
        for server in self._servers:
            server.shutdown()
            server.server_close()
        for worker in self._server_threads:
            if worker is not threading.current_thread():
                worker.join(3)
        for worker in (self._clock_thread, self._storage_thread):
            if worker is not None and worker is not threading.current_thread():
                worker.join(3)
        with self.lock:
            self._servers.clear()
            self._server_threads.clear()
            self._connections.clear()
            self._control_connections.clear()
            self._finish_execution("interrupted" if self.test_mode else "reception_stopped")
            self._close_capture("quota_reached" if self._stop_reason == "quota_reached" else
                                "interrupted" if self.test_mode or self._error or self._ingress_error else "completed")

    def close_session(self):
        """Release the stopped session and its retained display history."""
        reason = "quota_reached" if self._stop_reason == "quota_reached" else "closed"
        self.stop_reception()
        with self.changed:
            self._stopping.set()
            self._clock_wakeup.set()
            self.changed.notify_all()
        for worker in (self._clock_thread, self._storage_thread):
            if worker is not None and worker is not threading.current_thread():
                worker.join(3)
        with self.lock:
            if self._store is not None and self._store.connection is not None:
                self._finish_execution(reason)
                self._store.close(reason)
            self._states.clear()
            self._report_cache.clear()
            self._execution = None
            self._seen_execution_ids.clear()
            self._execution_count = 0
            self._step_counts.clear()
            self._step, self._sent_times, self._clock_owner, self._paused = None, {}, None, False
            self._ais_step_profiles.clear()
            if hasattr(self, "_coordinator"):
                del self._coordinator
            self.session_id = None
            self._stop_reason = reason

    def stop(self):
        """Terminal service shutdown for CLI/tests and application ownership."""
        self.close_session()
