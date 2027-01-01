"""GOSPA evaluation of published confirmed estimates, isolated from tracking."""

from datetime import datetime, timedelta
import math

from stonesoup.measures import Euclidean
from stonesoup.metricgenerator.ospametric import GOSPAMetric
from stonesoup.types.state import State

from .config import MetricConfig
from .domain import TrackSnapshot, TruthPoint


class GospaEvaluator:
    def __init__(self, settings: MetricConfig, epoch: datetime):
        self.settings = settings
        self.epoch = epoch
        self.metric = GOSPAMetric(
            p=settings.p,
            c=settings.cutoff,
            measure=Euclidean(mapping=[0, 2]),
        )

    def compute(
        self,
        tracks: tuple[TrackSnapshot, ...],
        truth: tuple[TruthPoint, ...],
        time: float,
    ) -> tuple[float, float, float, float]:
        # Do not disguise a wrong-time input by stamping every State with the
        # requested time. Valid producer snapshots already share this instant.
        if not math.isfinite(time) or any(
            not math.isfinite(item.time) or not math.isclose(item.time, time, rel_tol=0.0, abs_tol=1e-9)
            for item in (*tracks, *truth)
        ):
            raise ValueError("GOSPA estimates and reference must match the evaluation time.")
        timestamp = self.epoch + timedelta(seconds=float(time))
        measured_states = [State(item.state, timestamp=timestamp)
                           for item in tracks if item.confirmed]
        truth_states = [State(item.state, timestamp=timestamp) for item in truth]
        # Stone Soup requires one timestamp and rejects two empty collections.
        if not measured_states and not truth_states:
            return (0.0, 0.0, 0.0, 0.0)
        result, _ = self.metric.compute_gospa_metric(measured_states, truth_states)
        value = result.value
        return tuple(0.0 if value[key] == 0 else float(value[key]) for key in
                     ("distance", "localisation", "missed", "false"))
