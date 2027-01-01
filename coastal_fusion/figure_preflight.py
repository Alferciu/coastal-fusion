"""Proof-only diagnostics. Captured in the worker, never printed in the figure."""
from contextlib import contextmanager
from contextvars import ContextVar

_current = ContextVar("preflight", default=None)
_conflicts = ContextVar("figure_conflicts", default=None)


@contextmanager
def collect(*, conflicts=None):
    entries = {}
    token = _current.set(entries)
    failures = _conflicts.set(conflicts)
    try:
        yield entries
    finally:
        _current.reset(token)
        _conflicts.reset(failures)


def conflict(message):
    """Keep the editor usable, but never publish a known layout failure."""
    entries = _conflicts.get()
    if entries is not None:
        entries[message] = entries.get(message, 0) + 1
    elif _current.get() is None:
        raise ValueError(message)
    warn(message)


def warn(message):
    entries = _current.get()
    if entries is not None:
        entries[message] = entries.get(message, 0) + 1


def summary(entries):
    return "\n".join(f"{key} (×{count})" if count > 1 else key for key, count in entries.items())
