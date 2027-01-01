"""SQLite recording fixtures."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.recording import EvaluationWriter, RecordingReader, RecordingStore, SCHEMA_VERSION
from coastal_fusion.track_identity import canonical_track_number


def write_current_recording(path, configuration, snapshots=(), reports=(), events=(), *,
                            session_id="test-session", name="Test recording", executions=(), mode="test"):
    """Store exact fixture values through the production SQLite writers.

    Public frames contain no private reference or GOSPA. Evaluation rows retain
    the original truth and metric values without rounding or recomputation.
    Inputs are copied because the writer assigns each report its database key.
    """
    destination = Path(path)
    if destination.exists():
        raise FileExistsError(destination)
    config = configuration.to_dict() if isinstance(configuration, ScenarioConfig) else deepcopy(configuration)
    frames, products = tuple(snapshots), deepcopy(tuple(reports))
    for frame in frames:
        for track in frame.tracks:
            canonical_track_number(track.number)
    for report in products:
        canonical_track_number(report.track_number)
    store = RecordingStore(destination, config, session_id)
    evaluator = EvaluationWriter(destination)
    try:
        store.set_metadata("recording_name", name)
        store.set_metadata("created_at", "2026-11-09T12:00:00+01:00")
        store.set_metadata("recording_mode", mode)
        for marker in executions:
            store.write_execution(deepcopy(marker))
        for report in products:
            store.add_report(report)
        for frame in frames:
            public_metrics = replace(frame.metrics, gospa=None, localisation=None, missed=None,
                                     false=None, truth_count=None)
            store.write_snapshot(replace(frame, truth=(), metrics=public_metrics))
            if frame.truth or frame.metrics.gospa is not None:
                evaluator.update_evaluation(frame.time, frame.truth, frame.metrics)
        for event in events:
            store.write_event(deepcopy(event))
    finally:
        evaluator.close()
        store.close("completed")
    with RecordingReader(destination) as reader:
        assert reader.metadata["schema_version"] == SCHEMA_VERSION == 3
        assert reader.snapshot_count == len(frames)
        assert reader.report_count == len(products)
    return destination


def write_result(path, result):
    return write_current_recording(path, result.configuration, result.snapshots, result.reports,
                                   result.control_messages, session_id=result.run_id)
