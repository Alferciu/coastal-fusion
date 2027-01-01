"""Batch and incremental processing of identical inputs."""
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.engine import ExperimentSession, run_experiment


def test_same_noisy_inputs_and_timeline_give_equal_batch_and_incremental_results():
    config = ScenarioConfig(duration=3, fusion_period=.5, truth_step=.1, interactive=True)
    config.tracking.confirmation_hits = 2
    config.tracking.timeout = 1.5
    for sensor in config.sensors:
        sensor.period = .5
        sensor.offset = 0
    config.vessels[0].process_noise = .4
    batch = run_experiment(config)
    session = ExperimentSession(config)
    try:
        for moment in (0, .13, .57, 1.11, 1.9, 2.45, 3):
            session.advance_to(moment)
    finally:
        session.close()
    assert batch.semantic_fingerprint() == session.result.semantic_fingerprint()
