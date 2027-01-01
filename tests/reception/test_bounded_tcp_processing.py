"""Bounded-state checks on sustained real TCP input; not a UI/EXE benchmark."""
from dataclasses import asdict
import json
import os
import time

import pytest

from coastal_fusion.recording import RecordingReader
from coastal_fusion.resource_diagnostics import OwnedProcess
from tests.reception.test_available_tcp_processing import (
    commit_initial, public_input_configuration, tcp_session,
)


@pytest.mark.parametrize("temporal_mode", ["reference", "available"])
def test_three_source_retention_over_256_steps_preserves_history_and_origins(tmp_path, temporal_mode):
    config = public_input_configuration(period=1.0, confirmation_hits=3)
    config.temporal_mode = temporal_mode
    available = temporal_mode == "available"
    config.data_group_wait = .25 if available else None
    publication_age = .5 if available else 0
    first_origin = 1 if available else 0
    last_origin = first_origin + 359
    probe = OwnedProcess(os.getpid())
    samples = []
    started_wall, started_cpu = time.perf_counter(), time.process_time()
    try:
        with tcp_session(tmp_path, config, history_limit=16) as (receiver, control, sources):
            commit_initial(control, sources, detections=not available)
            for origin in range(1, last_origin + 1):
                receipt = origin - publication_age
                observations = [source.observation(receipt,
                    identity="224000001" if source.sensor.kind == "ais" else None,
                    classification="Small boat" if source.sensor.kind == "eoir" else None)
                    for source in sources]
                control.begin_step(receipt)
                for source, observation in zip(sources, observations):
                    source.send(source.codec.detection(observation))
                control.commit_step(receipt, {source.sensor.source_id: 1 for source in sources})
                if available:
                    control.begin_step(origin)
                    control.commit_step(origin)
                if origin-first_origin in {59, 119, 179, 239, 299, 359}:
                    data = receiver._coordinator.tracker._tracks["TR001"]
                    gate = receiver._coordinator.group_gate
                    samples.append(dict(origin=origin, process=probe.sample(),
                        statistics=receiver.statistics(), states=len(data.track.states),
                        metadatas=len(data.track.metadatas), hits=len(data.hit_times),
                        report_ids=len(data.report_ids),
                        pending_groups=gate.pending_group_count if gate else 0,
                        closed_groups=len(gate._closed) if gate else 0))
                    assert len(data.track.states) <= 256
                    assert len(data.track.metadatas) == len(data.track.states)
                    assert len(data.hit_times) <= 256 and len(data.report_ids) <= 256
                    assert receiver.statistics()["report_cache"] <= 16
                    assert receiver.statistics()["snapshot_cache"] <= 16
                    assert receiver.statistics()["pending_observations"] == 0
                    if gate:
                        assert gate.pending_group_count == gate.pending_report_count == 0
                        assert len(gate._closed) <= 3
            track = receiver.latest_snapshot.tracks[0]
            assert track.number == "TR001" and track.confirmed and track.distinct_hits == 360
            last_measurement = last_origin - publication_age
            assert (track.last_kinematic_at, track.position_aoi) == (last_measurement, publication_age)
            assert (track.identity_at, track.classification_at) == (last_measurement, last_measurement)
            with RecordingReader(receiver.recording_path) as reader:
                assert reader.report_count == 1080 and reader.snapshot_count == 360 + int(available)
                assert reader.snapshot(int(available)).tracks[0].number == "TR001"
                assert reader.snapshot(359 + int(available)).tracks[0].distinct_hits == 360
                assert reader.reports(limit=1, offset=0)[0].observed_at == first_origin - publication_age
                assert reader.reports(limit=1, offset=1079)[0].observed_at == last_measurement
                assert all(row.status == "incorporated" for row in reader.reports(limit=1080))
            # Prediction-only publications keep origins and hit counts intact
            # even after early history has been evicted from in-memory caches.
            for instant in (last_origin+1, last_origin+5):
                control.begin_step(instant)
                control.commit_step(instant)
            predicted = receiver.latest_snapshot.tracks[0]
            assert predicted.distinct_hits == 360 and predicted.last_kinematic_at == last_measurement
            assert predicted.position_aoi == predicted.identity_aoi == predicted.classification_aoi == 5 + publication_age
            assert receiver.statistics()["pending_observations"] == 0
        summary = dict(measurement="Source reception over actual loopback TCP; no GUI or EXE claim",
            temporal_mode=temporal_mode,
            wall_seconds=time.perf_counter()-started_wall,
            cpu_seconds=time.process_time()-started_cpu,
            report_count=1080, origins=360, sources=3, samples=samples,
            final_snapshot=asdict(predicted),
            memory_note="Resource samples are evidence, not an arbitrary memory/CPU pass threshold.")
        (tmp_path / "retention-resource-evidence.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        probe.close()

