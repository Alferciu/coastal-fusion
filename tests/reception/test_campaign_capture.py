"""Campaign acquisition preserves observation input independently of wall pacing."""

from contextlib import closing
import json
import sqlite3

import pytest

from coastal_fusion.campaign_capture import capture_campaign, capture_summary
from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.simulator import SimulatorService


def test_campaign_reception_is_rate_independent_and_has_no_tracking(tmp_path):
    scenario = ScenarioConfig(duration=2, fusion_period=5, fusion_start=.5,
        vessels=[VesselConfig(birth_time=1)],
        sensors=[SensorConfig(name="East radar", period=.5), SensorConfig(name="West radar", period=.5)])
    captures = [capture_campaign(scenario, tmp_path / f'x{rate}.sqlite', rate=rate) for rate in (1, 10)]

    for data in captures:
        assert data["state"] == "completed"
        assert data["reference_samples"] == 3
        assert data["frames"] > 4
        with closing(sqlite3.connect(data["path"])) as db:
            assert db.execute("SELECT count(*) FROM reports").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 0
            first = db.execute("SELECT truth FROM campaign_reference WHERE time=0").fetchone()
            assert json.loads(first[0]) == []
            assert db.execute("SELECT truth FROM campaign_reference WHERE time=3").fetchone() is None
            capture = json.loads(db.execute("SELECT data FROM metadata WHERE key='causal_replay'").fetchone()[0])
            assert not {'seed', 'vessels', 'duration', 'control_events'} & capture['public_config'].keys()
            assert capture['public_config']['fusion_start'] == 0
            assert capture['public_config']['fusion_period'] == 1
            assert db.execute("SELECT count(*) FROM causal_tape WHERE kind='end' AND time=2").fetchone()[0] == 1

    for key in ('frame_digest', 'reference_digest', 'clock_digest'):
        assert captures[0][key] == captures[1][key]


def test_campaign_marks_interrupted_capture_with_reference_preserved(tmp_path, monkeypatch):
    original = SimulatorService._send_causal_step

    def interrupt(self, current, fresh):
        if current >= 1:
            raise RuntimeError("Intentional incomplete test capture")
        return original(self, current, fresh)

    monkeypatch.setattr(SimulatorService, '_send_causal_step', interrupt)
    path = tmp_path / 'interrupted.sqlite'
    with pytest.raises(RuntimeError, match="Intentional incomplete test capture"):
        capture_campaign(ScenarioConfig(duration=2), path, rate=0)
    report = capture_summary(path)
    assert report['state'] == 'interrupted'
    assert 'Intentional incomplete test capture' in report['error']
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM campaign_reference").fetchone()[0] == 1


@pytest.mark.parametrize(('cutoff', 'samples'), [(0, 1), (1.25, 2)])
def test_campaign_stops_at_recorded_cutoff_without_rewriting_scenario(tmp_path, cutoff, samples):
    config = ScenarioConfig(duration=10, recorded_until=cutoff)
    path = tmp_path / 'cutoff.sqlite'
    result = capture_campaign(config, path, rate=0)
    assert result['duration'] == 10
    assert result['effective_stop'] == cutoff
    assert result['reference_samples'] == samples
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT time FROM causal_tape WHERE kind='end'").fetchone()[0] == cutoff
        original = json.loads(db.execute("SELECT data FROM metadata WHERE key='campaign_configuration'").fetchone()[0])
        assert original['duration'] == 10
        assert original['recorded_until'] == cutoff
