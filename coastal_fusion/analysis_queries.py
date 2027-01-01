"""One cancellable read-only query thread for Analysis, with bounded table pages."""
from collections import OrderedDict
from concurrent.futures import CancelledError
import math
import sqlite3
import threading

from PySide6 import QtCore

from .analysis_contracts import WorkControl
from .aoi_history import AoIIncorporation, reconstruct_aoi
from .recording import RecordingReader
from .recording_source import RecordingSource
from .track_identity import canonical_track_number


def recorded_incorporations(reader):
    """Read compact accepted changes, without hydrating report payloads or truth.

    Confirmation availability is reconstructed from the same public hit threshold
    and distinct kinematic observation origins as tracking. An action reporting
    an already confirmed update/EOIR association is an additional recorded proof.
    This supports existing schema3 recordings without changing their snapshots.
    """
    query = """SELECT json_extract(data,'$.incorporated_at'),track_number,
               json_extract(data,'$.kind'),json_extract(data,'$.observed_at'),
               json_extract(data,'$.association'),
               MAX(json_extract(data,'$.identity') IS NOT NULL),
               MAX(json_extract(data,'$.classification') IS NOT NULL),execution_id
               FROM reports WHERE status='incorporated' AND track_number IS NOT NULL
               AND json_extract(data,'$.incorporated_at') IS NOT NULL
               AND json_extract(data,'$.observed_at') IS NOT NULL
               AND json_extract(data,'$.association') IN
                   ('new_candidate','candidate_update','confirmed_update','attribute_update','associated')
               GROUP BY json_extract(data,'$.incorporated_at'),track_number,
                        json_extract(data,'$.kind'),json_extract(data,'$.observed_at'),
                        json_extract(data,'$.association'),execution_id
               ORDER BY json_extract(data,'$.incorporated_at'),json_extract(data,'$.observed_at'),
                        track_number,json_extract(data,'$.kind')"""
    configurations = {item['id']: item.get('configuration', {}) for item in reader.executions()}
    default = reader.configuration
    hits, rows, batch, key = {}, [], None, None
    for stamp, number, kind, origin, action, identity, classification, execution in reader.connection.execute(query):
        number = canonical_track_number(number)
        settings = configurations.get(execution, default).get('tracking', {})
        threshold = settings.get('confirmation_hits', 3)
        hit_key = (execution, number)
        count, last_origin, confirmed = hits.get(hit_key, (0, None, False))
        if kind in ('radar', 'ais') and action in ('new_candidate','candidate_update','confirmed_update'):
            if last_origin != origin:
                count += 1
                last_origin = origin
            confirmed |= count >= threshold or action == 'confirmed_update'
        elif kind == 'eoir' and action in ('attribute_update', 'associated'):
            confirmed = True
        hits[hit_key] = (count, last_origin, confirmed)
        if key != (stamp, number):
            if batch is not None:
                rows.append(AoIIncorporation(key[0], key[1], tuple(sorted(batch['origins'].items())), batch['confirmed']))
            key, batch = (stamp, number), dict(origins={}, confirmed=confirmed)
        batch['confirmed'] |= confirmed
        updates = batch['origins']
        if kind in ('radar','ais') and action in ('new_candidate','candidate_update','confirmed_update'):
            updates['last_kinematic_at'] = max(origin, updates.get('last_kinematic_at', origin))
            updates[f'last_{kind}_position_at'] = max(origin, updates.get(f'last_{kind}_position_at', origin))
        if kind == 'ais' and identity:
            updates['identity_at'] = max(origin, updates.get('identity_at', origin))
        if kind == 'eoir' and classification and action == 'attribute_update':
            updates['classification_at'] = max(origin, updates.get('classification_at', origin))
    if batch is not None:
        rows.append(AoIIncorporation(key[0], key[1], tuple(sorted(batch['origins'].items())), batch['confirmed']))
    return rows


def _fill_missing_gospa(reader, details, cancelled):
    """Evaluate older reference samples in memory, on the Analysis thread."""
    evaluators = {}
    configurations = None
    for index, row in enumerate(details):
        if cancelled():
            return
        if row["gospa"] is not None or not row["reference_available"]:
            continue
        frame = reader.snapshot(index)
        metrics = frame.metrics
        if metrics.gospa is None:
            if not frame.truth and metrics.truth_count != 0:
                continue
            from .recording_evaluation import evaluate_metrics, evaluator_for
            if configurations is None:
                configurations = {item["id"]: item["configuration"] for item in reader.executions()}
                default = reader.configuration
            execution = frame.execution_id
            if execution not in evaluators:
                evaluators[execution] = evaluator_for(configurations.get(execution, default))
            metrics = evaluate_metrics(frame, evaluators[execution])
        row.update(gospa=metrics.gospa, localisation=metrics.localisation,
                   missed=metrics.missed, false=metrics.false)


class RecordingCheck(QtCore.QThread):
    """Validate a candidate off the GUI thread without touching the displayed session."""
    progress = QtCore.Signal(int)
    stage_changed = QtCore.Signal(str)

    def __init__(self, path, variant, cursor_time):
        super().__init__()
        self.path, self.variant, self.cursor_time = path, variant, cursor_time
        self.control = WorkControl(self._progress)
        self.percent = -1
        self.stage = None
        self.source = self.reader = self.error = None

    def _progress(self, completed, total, stage):
        if self.stage != stage:
            self.stage = stage
            self.stage_changed.emit({"validate": "Checking stored publications…",
                                     "hash": "Checking file integrity…",
                                     "copy": "Reading an isolated recording copy…",
                                     "grid": "Checking recorded times…"}.get(stage, "Checking recording…"))
        percent = 100 * completed // total if total else 0
        if self.percent != percent:
            self.percent = percent
            self.progress.emit(percent)

    def run(self):
        try:
            self.source = RecordingSource(self.path, variant=self.variant, control=self.control)
            reader = self.source.reader
            self.count = self.source.count
            self.variants = reader.variants()
            self.metadata = reader.metadata
            self.has_reference = reader.has_recorded_reference
            self.index = 0
            if self.cursor_time is not None and self.count:
                if not math.isfinite(self.cursor_time):
                    raise ValueError("Invalid publication time.")
                rows, = reader.connection.execute("SELECT COUNT(*) FROM snapshots WHERE time <= ?",
                                                  (self.cursor_time,)).fetchone()
                self.index = max(0, rows - 1)
            self.control.checkpoint(self.count, self.count, "validate")
            self.reader = reader
        except Exception as error:
            if self.source is not None:
                self.source.close()
            self.error = error


class AnalysisQueries(QtCore.QThread):
    completed = QtCore.Signal(str, int, object, object)
    progress = QtCore.Signal(str, int, int)

    def __init__(self, path, parent=None, *, variant=None, immutable=False):
        super().__init__(parent)
        self.setObjectName("analysis-query")
        self.path = path
        self.variant = variant
        self.immutable = immutable
        self._condition = threading.Condition()
        self._pending = OrderedDict()
        self._active_key = self._control = None
        self._closing = False
        self._reader = None
        self._boundaries = self._gospa = None
        self._kinematic_updates = None
        self._incorporated_updates = None
        self._metric_details = None

    def request(self, kind, token, *, panel=None, **arguments):
        """One running or pending revision per panel and kind in this source."""
        with self._condition:
            if self._closing:
                return
            key = (kind, panel)
            self._cancel_running(key)
            self._pending[key] = (token, arguments)
            self._condition.notify()

    def _cancel_running(self, key):
        if self._control is not None and self._active_key == key:
            self._control.cancel()
            self._reader.connection.interrupt()

    def cancel(self, kind, *, panel=None):
        with self._condition:
            key = (kind, panel)
            self._pending.pop(key, None)
            self._cancel_running(key)

    def run(self):
        try:
            with RecordingReader(self.path, variant=self.variant, immutable=self.immutable) as reader:
                self._reader = reader
                while True:
                    with self._condition:
                        self._condition.wait_for(lambda: self._closing or bool(self._pending))
                        if self._closing:
                            break
                        key, (token, arguments) = self._pending.popitem(last=False)
                        kind, _panel = key
                        self._active_key = key
                        self._control = control = WorkControl()
                        self._token = token
                    result = message = None
                    try:
                        reader.connection.set_progress_handler(lambda: int(control.cancelled), 2000)
                        result = self.query(reader, kind, arguments)
                    except CancelledError:
                        control.cancel()
                    except (OSError, ValueError, RuntimeError, sqlite3.Error, TypeError, KeyError, IndexError) as error:
                        message = str(error)
                    finally:
                        reader.connection.set_progress_handler(None, 0)
                        with self._condition:
                            self._active_key = self._control = None
                    if not self._closing and not control.cancelled:
                        self.completed.emit(kind, token, result, message)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            if not self._closing:
                self.completed.emit("open", 0, None, str(error))
        finally:
            self._reader = None

    def query(self, reader, kind, arguments):
        control = getattr(self, "_control", None) or WorkControl()

        def cancelled():
            return self._closing or control.cancelled

        if kind == "metadata":
            return {"source_names": reader.source_names(), "tracks": reader.historical_track_numbers()}
        if kind == "comparison":
            rows = []
            for entry in reader.iter_variant_metrics():
                control.checkpoint()
                rows.append(entry)
            return rows
        if kind == "history":
            if self._boundaries is None:
                boundaries = reader.aoi_boundaries()
                incorporated = recorded_incorporations(reader) if hasattr(reader, 'connection') else None
                updates = reader.kinematic_updates() if incorporated is None else None
                details = reader.publication_metric_details()
                _fill_missing_gospa(reader, details, cancelled)
                control.checkpoint()
                gospa = [(row["time"], row["gospa"], row["execution_id"]) for row in details]
                # Commit the cache together: an interrupted query must not
                # leave a partially initialised three-series history behind.
                self._boundaries, self._gospa, self._kinematic_updates = boundaries, gospa, updates
                self._incorporated_updates = incorporated
                self._metric_details = details
            def publications():
                total = len(self._metric_details)
                percent = -1
                for index, frame in enumerate(reader.iter_publications(), start=1):
                    control.checkpoint()
                    value = 100 * index // max(1, total)
                    if value != percent and getattr(self, "_control", None) is not None:
                        percent = value
                        self.progress.emit(kind, self._token, value)
                    yield frame
            return {"ages": reconstruct_aoi(publications(), arguments.get("selected"),
                                            boundaries=self._boundaries, end_time=reader.last_time,
                                            position_updates=self._kinematic_updates,
                                            incorporated_updates=getattr(self, '_incorporated_updates', None),
                                            cancelled=cancelled),
                    "gospa": self._gospa, "metric_details": self._metric_details,
                    "selected": arguments.get("selected")}
        size, page = arguments.get("size", 200), arguments.get("page", 1)
        if kind == "reports":
            selection = {name: arguments.get(name) for name in ("track_number", "category")}
            total = reader.report_total(**selection)
            pages = max(1, (total+size-1)//size)
            page = max(1, min(page, pages))
            return {"rows": reader.reports(size, offset=(page-1)*size, **selection),
                    "page": page, "pages": pages, "total": total}
        if kind == "events":
            event_type = arguments.get("event_type")
            total = reader.event_count(event_type)
            pages = max(1, (total+size-1)//size)
            page = max(1, min(page, pages))
            return {"rows": reader.events(size, (page-1)*size, event_type), "page": page, "pages": pages, "total": total}
        if kind == "continuity":
            total = reader.continuity_total
            pages = max(1, (total+size-1)//size)
            page = max(1, min(page, pages))
            return {"rows": reader.continuity_summary(size, (page-1)*size),
                    "page": page, "pages": pages, "total": total}
        raise ValueError("Unknown Analysis query.")

    def stop(self):
        with self._condition:
            self._closing = True
            self._pending.clear()
            self._cancel_running(self._active_key)
            self._condition.notify()
        # Cancellation interrupts SQLite work and the streaming iteration.
        # This waits at recording close only, never while browsing a page.
        if self.isRunning() and not self.wait(5000):
            raise RuntimeError("The Analysis query worker did not stop.")
