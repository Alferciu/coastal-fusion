"""Optional simulator-side evaluation; private truth never enters reception."""

from collections import deque
from copy import deepcopy
from dataclasses import asdict, replace

from .evaluation import GospaEvaluator
from .recording import EvaluationWriter, snapshot_from_dict


class SimulationEvaluator:
    """Evaluate every published cycle and append results through a separate DB connection."""

    def __init__(self, configuration, history_limit=2000):
        self.configuration = deepcopy(configuration)
        self.evaluator = GospaEvaluator(configuration.metrics, configuration.epoch_datetime)
        self.writer = None
        self.count = 0
        self.dropped_count = 0
        self.recent = deque(maxlen=history_limit)
        self.options = {}
        self.execution_id = None
        self.session_offset = 0.0
        self._desktop_processing = False

    def prepare_session(self, configuration, options):
        """Keep private reproduction metadata outside the receiver input."""
        self.configuration = deepcopy(configuration)
        self.options = deepcopy(options)

    def bind_session(self, session):
        if self.writer is not None:
            self.writer.close()
        self.writer = EvaluationWriter(session.recording_path)
        if self.execution_id != session.execution_id:
            self.count = 0
            self.dropped_count = 0
            self.recent.clear()
        self.execution_id = session.execution_id
        self.session_offset = session.session_offset
        self._desktop_processing = bool(getattr(session, "desktop_processing", False))
        config = self._recorded_configuration(self.configuration)
        self.writer.set_metadata("simulation_configuration", config)
        self.writer.set_metadata("simulation_options", self.options)
        self.writer.set_metadata("evaluation_origin", "independent_simulator_reference")
        self.writer.update_execution(self.execution_id, configuration=config, seed=self.configuration.seed, options=self.options)

    def _recorded_configuration(self, configuration):
        data = configuration.to_dict()
        if self._desktop_processing:
            data.update(temporal_mode=configuration.temporal_mode, fusion_period=configuration.fusion_period,
                        cycle_interval=configuration.processing_cycle_interval)
        return data

    def __call__(self, snapshot, truth):
        frame = snapshot_from_dict(snapshot) if isinstance(snapshot, dict) else snapshot
        distance, location, missed, false = self.evaluator.compute(frame.tracks, truth, frame.time)
        metrics = replace(frame.metrics, gospa=distance, localisation=location, missed=missed,
                          false=false, truth_count=len(truth), dropped_count=self.dropped_count)
        evaluated = replace(frame, truth=tuple(truth), metrics=metrics)
        self.recent.append(evaluated)
        self.count += 1
        if self.writer is not None:
            self.writer.update_evaluation(frame.time, truth, asdict(metrics))
        return evaluated

    def log_event(self, event):
        if event.get("event") == "source_report" and event.get("status") in {"dropped_generation", "dropped_channel"}:
            self.dropped_count += 1
        if self.writer is not None:
            row = dict(event)
            if isinstance(row.get("time"), (int, float)):
                row["local_time"] = row["time"]
                row["time"] += self.session_offset
            row["execution_id"] = self.execution_id
            self.writer.write_event(row)

    def finish(self, configuration, current_time):
        if self.writer is not None:
            config = self._recorded_configuration(configuration)
            self.writer.set_metadata("simulation_configuration", config)
            self.writer.set_metadata("simulation_stopped_at", current_time)
            self.writer.update_execution(self.execution_id, configuration=config, seed=configuration.seed)
            self.writer.close()
            self.writer = None
