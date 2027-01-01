"""One serial queue per study. Workers never touch Qt widgets."""
from collections import OrderedDict
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from time import monotonic, sleep

from PySide6 import QtCore

from .analysis_contracts import WorkControl
from .recording_source import RecordingSource
from .study_events import timeline
from .study_names import variant_metadata


class StudySession:
    """Own checked recording handles until close. Borrow a validated CSV index."""

    def __init__(self):
        self.stack = ExitStack()
        self.sources = ()
        self.metadata = {}
        self._catalogues = OrderedDict()

    def close(self):
        self.stack.close()
        self.sources = ()
        self.metadata = {}
        self._catalogues.clear()

    def open(self, control, path=None, variant=None, batch=None, fingerprint=None):
        with ExitStack() as stack:
            if batch is not None:
                batch.check_revision()
                sources = [batch]
            else:
                first = stack.enter_context(RecordingSource(path, variant=variant, control=control))
                sources = [first]
                for key, status in first.variant_statuses:
                    if status == "completed" and key != first.reader.variant:
                        sources.append(stack.enter_context(RecordingSource(path, variant=key, control=control)))
                for source in sources:
                    source.check_revision()
                    if source.info.fingerprint != (fingerprint or first.info.fingerprint):
                        raise ValueError("The recording changed during analysis. Reload the files.")
            metadata = variant_metadata(sources)
            control.checkpoint()
            self.close()
            self.stack = stack.pop_all()
            self.sources = tuple(sources)
            self.metadata = metadata
        return tuple(s.info for s in sources)

    def query(self, control, spec, language, *, catalogue=False):
        from .study_data import compute, inventory

        sources = tuple(s for s in self.sources if spec.scopes is None or
                        not spec.scopes.isdisjoint(s.info.scopes))
        scopes = frozenset(k for s in sources for k in s.info.scopes) if spec.scopes is None else spec.scopes
        control.checkpoint()
        with ExitStack() as stack:
            for source in sources:
                source.check_revision()
                if hasattr(source, "reader"):
                    handler = source.reader.connection.set_progress_handler
                    handler(lambda: int(control.cancelled), 5000)
                    stack.callback(handler, None, 0)
            if catalogue or (spec.metric == "subset" and spec.mode == "individual"):
                # A scope inventory is independent of metric, interval and
                # language. Eviction affects reuse only, never the population.
                if scopes not in self._catalogues:
                    items = inventory(sources, scopes, control)
                    control.checkpoint()
                    self._catalogues[scopes] = items
                    if len(self._catalogues) > 4:
                        self._catalogues.popitem(last=False)
                self._catalogues.move_to_end(scopes)
                result = self._catalogues[scopes]
                if not catalogue:
                    result = compute(sources, spec, language, control, objects=result["objects"])
            else:
                operation = timeline if spec.metric == "events" else compute
                result = operation(sources, spec, language, control)
            for source in sources:
                source.check_revision()
        control.checkpoint()
        return result


@dataclass
class _Job:
    control: WorkControl
    callback: object
    future: object = None
    status: tuple = (0, None, "")
    updated: float = 0.
    yielded: float = 0.

    def notify(self, n, total, stage):
        now = monotonic()
        # A long CPU-bound projection competes with the Python paint handlers
        # for the GIL. Let the event loop run at cooperative checkpoints.
        if now - self.yielded >= .012:
            sleep(.001)
            self.yielded = now
        if now - self.updated >= .08:
            self.updated = now
            self.status = n, total, stage


class StudyJobs(QtCore.QObject):
    """Only the current revision for each request slot can reach the UI."""

    progress = QtCore.Signal(object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.session = StudySession()
        self.pending = {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="study")
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(75)
        self.timer.timeout.connect(self.poll)
        parent.destroyed.connect(self.shutdown)

    def submit(self, key, callback, work, *args, **kwargs):
        self.cancel(key)
        job = _Job(None, callback)
        job.control = WorkControl(job.notify)
        self.pending[key] = job
        job.future = self.pool.submit(work, job.control, *args, **kwargs)
        self.timer.start()

    def cancel(self, key):
        previous = self.pending.pop(key, None)
        if previous:
            previous.control.cancel()
            previous.future.cancel()

    def poll(self):
        for key, job in tuple(self.pending.items()):
            if self.pending.get(key) is not job:
                continue
            if not job.future.done():
                self.progress.emit(key, job.status)
                continue
            del self.pending[key]
            try:
                result = job.future.result()
            except CancelledError:
                continue
            except Exception as error:
                job.callback(None, error)
            else:
                job.callback(result, None)
        # A failed callback may close this study and run a modal dialog,
        # delivering deleteLater() for both the owner and its child timer.
        if self.pool is not None and not self.pending:
            self.timer.stop()

    def shutdown(self):
        if self.pool is None:
            return
        self.timer.stop()
        for key in tuple(self.pending):
            self.cancel(key)
        try:
            self.pool.submit(self.session.close)
        except RuntimeError:
            # At interpreter exit the pool may already have joined its thread.
            self.pool.shutdown(wait=True)
            self.session.close()
        self.pool.shutdown(wait=False)
        self.pool = None
