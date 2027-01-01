"""Controlled GNN/EKF diagnostics; no truth or MMSI is used for association."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
from stonesoup.types.detection import Detection

from coastal_fusion import engine
from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.tracking import FusionTracker


def configuration(behaviour: str, ais_enabled: bool) -> ScenarioConfig:
    config = ScenarioConfig(name=f"{behaviour} / {'radar + AIS' if ais_enabled else 'radar'}", duration=150, fusion_period=5)
    config.interactive = True
    config.sensors = [source for source in config.sensors if source.kind == "radar" or (ais_enabled and source.kind == "ais")]
    for source in config.sensors:
        source.period, source.offset = 5, 0
    speed = 20 if behaviour == "fast_reverse_180" else 5
    config.vessels[0].initial_state = [1000, speed, 500, 0]
    if behaviour == "moderate_turn":
        config.control_events = [dict(time=40, vessel_id="vessel-1", action="course", heading_deg=120, speed=speed)]
    elif behaviour == "smooth_turn":
        config.control_events = [dict(time=40 + index, vessel_id="vessel-1", action="course",
                                      heading_deg=90 + index, speed=speed) for index in range(61)]
    elif behaviour == "sharp_turn":
        config.control_events = [dict(time=40, vessel_id="vessel-1", action="course", heading_deg=180, speed=speed)]
    elif behaviour in {"reverse_180", "fast_reverse_180"}:
        config.control_events = [dict(time=40, vessel_id="vessel-1", action="course", heading_deg=270, speed=speed)]
    elif behaviour in {"circle", "tight_circle"}:
        turn_per_second = 3 if behaviour == "circle" else 15
        config.control_events = [dict(time=30 + index, vessel_id="vessel-1", action="course",
                                      heading_deg=(90 + index * turn_per_second) % 360, speed=speed)
                                 for index in range(121)]
    elif behaviour == "stop_start":
        config.control_events = [dict(time=40, vessel_id="vessel-1", action="stop"),
                                 dict(time=70, vessel_id="vessel-1", action="course", heading_deg=90, speed=speed)]
    elif behaviour in {"short_outage", "long_outage"}:
        end = 52 if behaviour == "short_outage" else 85
        config.control_events = [dict(time=40, vessel_id="vessel-1", action="visibility", visible=False),
                                 dict(time=end, vessel_id="vessel-1", action="visibility", visible=True)]
    elif behaviour == "close_vessels":
        config.vessels.append(VesselConfig(truth_id="vessel-2", initial_state=[1000, 5, 525, 0], identity="224000002"))
    config.validate()
    return config


def diagnose(config: ScenarioConfig):
    diagnostics = []

    class AuditedTracker(FusionTracker):
        def process_group(self, observations, cycle_time):
            rows = []
            for observation in observations:
                context = self.contexts[observation.source_id]
                model = self._measurement_model(context)
                timestamp = self._timestamp(observation.observed_at)
                detection = Detection(observation.values, timestamp=timestamp, measurement_model=model)
                alternatives = []
                for number, data in sorted(self._tracks.items()):
                    predicted = self.predictor.predict(data.track, timestamp=timestamp)
                    measured = self.updater.predict_measurement(predicted, measurement_model=model)
                    innovation = np.asarray(detection.state_vector - measured.state_vector, dtype=float).ravel()
                    covariance = np.asarray(measured.covar)
                    recomputed_distance = math.sqrt(max(0.0, float(innovation @ np.linalg.solve(covariance, innovation))))
                    alternatives.append(dict(number=number, distance=float(self.measure(measured, detection)),
                        recomputed_distance=recomputed_distance,
                        covariance_min_eigenvalue=float(np.linalg.eigvalsh(covariance).min()),
                        internal_origin=self._seconds(data.track.timestamp),
                        innovation=innovation.tolist(), innovation_covariance=covariance.tolist(),
                        predicted_covariance_diagonal=np.diag(predicted.covar).tolist(),
                        kinematic_origin=data.last_kinematic_at, age_at_observation=observation.observed_at-data.last_kinematic_at))
                nearest = min(alternatives, key=lambda item: item["distance"]) if alternatives else None
                rows.append(dict(report_id=observation.report_id, source=observation.kind,
                    origin=observation.observed_at, cycle=cycle_time, gate=self.settings.gate,
                    nearest=nearest, all_distances={item["number"]:item["distance"] for item in alternatives},
                    covariance_or_distance_issues=[item for item in alternatives if item["covariance_min_eigenvalue"] <= 0
                                                   or not math.isclose(item["distance"], item["recomputed_distance"], rel_tol=1e-9, abs_tol=1e-9)],
                    internal_clock_after_observation=[item for item in alternatives if item["internal_origin"] > observation.observed_at]))
            decisions = super().process_group(observations, cycle_time)
            for row in rows:
                action, number, reason = decisions[row["report_id"]]
                row.update(action=action, number=number, reason=reason,
                           assigned_distance=row["all_distances"].get(number),
                           compatible_tracks=[identifier for identifier, distance in row["all_distances"].items()
                                              if distance < row["gate"]])
                diagnostics.append(row)
            return decisions

    original = engine.FusionTracker
    engine.FusionTracker = AuditedTracker
    try:
        result = engine.run_experiment(config)
    finally:
        engine.FusionTracker = original
    initiated = [row for row in diagnostics if row["action"] == "new_candidate"]
    unexpected = [row for row in initiated if row["origin"] > 0]
    summary = dict(name=config.name, state=result.state,
        created_numbers=sorted({report.track_number for report in result.reports if report.association=="new_candidate"}),
        final_numbers=[track.number for track in result.snapshots[-1].tracks],
        max_concurrent_tracks=max(len(frame.tracks) for frame in result.snapshots),
        max_confirmed_tracks=max(sum(track.confirmed for track in frame.tracks) for frame in result.snapshots),
        final_gospa=result.snapshots[-1].metrics.gospa,
        expiry=[event for event in result.control_messages if event["kind"]=="track_expired"],
        later_initiations=unexpected,
        # This is a diagnostic flag, not automatically an association error:
        # in a multi-observation group the compatible track may be allocated to
        # another report by the global assignment.
        initiated_with_compatible_track=[row for row in initiated if row["compatible_tracks"]],
        updates_outside_gate=[row for row in diagnostics if row["action"] in {"candidate_update", "confirmed_update"}
                              and (row["assigned_distance"] is None or row["assigned_distance"] >= row["gate"])],
        covariance_or_distance_issues=[row for row in diagnostics if row["covariance_or_distance_issues"]],
        internal_clock_order_issues=[row for row in diagnostics if row["internal_clock_after_observation"]],
        confirmation_times={track.number: min(frame.time for frame in result.snapshots
                                              if any(item.number == track.number and item.confirmed for item in frame.tracks))
                            for frame in result.snapshots for track in frame.tracks if track.confirmed},
        fingerprint=result.semantic_fingerprint(), configuration=config.to_dict())
    return summary, diagnostics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/tracking-diagnostics")
    arguments = parser.parse_args()
    arguments.output.mkdir(parents=True, exist_ok=True)
    summaries = []
    for behaviour in ("straight", "moderate_turn", "smooth_turn", "sharp_turn", "reverse_180", "fast_reverse_180",
                      "circle", "tight_circle", "stop_start", "short_outage", "long_outage", "close_vessels"):
        for ais_enabled in (False, True):
            config = configuration(behaviour, ais_enabled)
            summary, diagnostics = diagnose(config)
            suffix = "radar_ais" if ais_enabled else "radar"
            (arguments.output / f"{behaviour}_{suffix}.json").write_text(
                json.dumps(dict(summary=summary, diagnostics=diagnostics), indent=2), encoding="utf-8")
            summaries.append(summary)
            print(config.name, summary["created_numbers"], "final", summary["final_numbers"], flush=True)
    (arguments.output / "summary.json").write_text(json.dumps(summaries, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
