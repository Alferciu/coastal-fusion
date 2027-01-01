"""Bind recorded states to the corresponding original (possibly tied) CSV assignment."""

from dataclasses import asdict, replace
from hashlib import sha256
import json

from .analysis_contracts import Capability, Method, Query, SourceInfo, WorkControl


def _canonical(value):
    # JSON configurations use both integral floats and integers for seconds.
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _canonical(v) for key, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_canonical(v) for v in value]
    return value


def _digest(data):
    encoded = json.dumps(_canonical(data), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def capture_signature(capture, configuration, variant):
    """Common acquisition and processing evidence. File names and wall time are irrelevant."""
    if not capture or not configuration or not variant or not variant.get("configuration"):
        return None
    keys = ("frame_digest", "clock_digest", "reference_digest")
    fingerprints = [capture.get(key) for key in keys]
    if not all(isinstance(s, str) and len(s) == 64 and
               all(ch in "0123456789abcdef" for ch in s) for s in fingerprints):
        return None
    return _digest((fingerprints, configuration, {k: variant.get(k) for k in (
        "id", "configuration", "policy", "group_wait", "cycle_period", "gospa")}))


_ALIGNMENT = Method(
    "aligned_publications", "1", "one completed run and variant with identical acquisition and configuration",
    "logical publication", "retain explicit gaps, reject incompatible grids",
    "exact agreement on IDs, counts, flags and recorded values, retain original CSV assignment",
    "one row per grid instant",
)


class AlignedSource:
    """One explicitly selected batch scope, one open recording. Neither parent is owned.

    Exhaust the iterator before committing a query. An unmatched final row or a
    revision change invalidates the entire result, just like a cancelled query.
    """

    def __init__(self, recording, batch, batch_scope):
        batch.info.require(Capability.ASSIGNMENTS)
        recording.info.require(Capability.TRACK_STATES, Capability.REFERENCE_STATES)
        if batch_scope not in batch.info.scopes or len(recording.info.scopes) != 1:
            raise ValueError("Select exactly one corresponding recording and batch variant.")
        recorded, = recording.info.scopes
        if (any(getattr(recorded, k) != getattr(batch_scope, k)
                for k in ("scenario", "seed", "variant", "policy"))
                or recorded.condition not in (None, batch_scope.condition)):
            raise ValueError("Recording and batch scopes disagree.")
        meta = recording.reader.metadata
        variant = meta.get("campaign_variant")
        signature = capture_signature(meta.get("campaign_capture"), meta.get("campaign_configuration"), variant)
        if not signature or variant.get("status") != "completed" or signature != batch.capture_signature(batch_scope):
            raise ValueError("No matching verified acquisition, clock, reference and configuration.")
        parents = (recorded.source, batch_scope.source)
        fingerprint = _digest((asdict(_ALIGNMENT), asdict(recorded), asdict(batch_scope), signature))
        self.scope = replace(recorded, source=fingerprint, condition=batch_scope.condition)
        self.info = SourceInfo("aligned", fingerprint, recording.info.version, (self.scope,),
                               recording.info.capabilities | {Capability.ASSIGNMENTS},
                               recording.info.units, parents, _ALIGNMENT)
        self.batch_scope = batch_scope
        self._recording = recording
        self._batch = batch

    def check_revision(self):
        self._recording.check_revision()
        self._batch.check_revision()

    def gospa_parameters(self, scope):
        if scope != self.scope:
            raise ValueError("Unknown aligned scope.")
        return self._batch.gospa_parameters(self.batch_scope)

    def publications(self, query=Query(), *, control=None):
        if query.scopes is not None:
            if not query.scopes:
                return
            if query.scopes != {self.scope}:
                raise ValueError("Unknown aligned scope.")
        control = control or WorkControl()
        # The CSV is grouped by seed, but need not be sorted by publication time.
        index = {}
        selected = replace(query, scopes=frozenset({self.batch_scope}))
        for saved in self._batch.publications(selected, control=control):
            if saved.time in index:
                raise ValueError("Duplicate batch time.")
            index[saved.time] = saved
        for row in self._recording.publications(replace(query, scopes=None), control=control):
            saved = index.pop(row.time, None)
            if (saved is None or saved.published != row.published or saved.confirmed != row.confirmed
                    or saved.truth_ids != row.truth_ids or dict(saved.values) != dict(row.values)):
                raise ValueError(f"Different recording and batch data at {row.time} s.")
            if saved.matches is not None:
                confirmed = {t.number for t in row.snapshot.tracks if t.confirmed}
                if any(track not in confirmed for _, track in saved.matches):
                    raise ValueError("Batch assignment refers to an unknown or unconfirmed track.")
            yield replace(row, scope=self.scope, matches=saved.matches)
        if index:
            raise ValueError("Missing recording rows.")
        self._batch.check_revision()
