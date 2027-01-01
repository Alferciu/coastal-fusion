"""The planned programme is a separate, read-only view of configuration times."""
from concurrent.futures import CancelledError
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from coastal_fusion.analysis_contracts import Entity, Scope, WorkControl
from coastal_fusion.figure_models import Figure, Prepared, Tile
from coastal_fusion.figure_plot_scenario import in_window, schedule
from coastal_fusion.figure_render import preview
from coastal_fusion.study_models import PanelSpec, StudySpec


@pytest.fixture
def plan():
    scope = Scope("original")
    query = StudySpec("schedule", frozenset({scope}))
    off = dict(time=5, action="availability", available=False, vessel_id="v", kind="radar")
    config = dict(
        duration=50, sensors=[dict(name="N", node_id="s1", blackout_windows=[[0., 4.5]],
                                   delay_windows=[dict(start=5.5, end=12., delay=2.6)]),
                              dict(name="N", node_id="s2", blackout_windows=[[3., 9.]])],
        vessels=[dict(truth_id="v", display_name="Alpha", birth_time=.25,
                      manoeuvres=[dict(time=5.3, east_velocity=1., north_velocity=2.)])],
        control_events=[off, dict(off, kind="ais"), dict(off, time=13.2, available=True),
                        dict(time=8., action="stop", vessel_id="v")])
    reader = SimpleNamespace(metadata={"campaign_configuration": config}, configuration={})
    return (SimpleNamespace(info=SimpleNamespace(scopes=(scope,)), reader=reader),), query, scope


def test_programme_preserves_bounds_per_channel_and_does_not_infer_observations(plan, qapp):
    sources, query, scope = plan
    before = json.dumps(sources[0].reader.metadata)
    data = schedule(sources, query, "es", WorkControl())
    assert len(data.events) == 8
    assert {e.lane for e in data.events} == {"N", "N (2)", "Alpha"}
    assert all(e.status == "scheduled" and e.scope == scope and not e.report_id for e in data.events)
    outages = [json.loads(e.detail) for e in data.events if e.kind == "planned_unavailable"]
    assert {(d["channel"], d["start_s"], d["end_s"]) for d in outages} == {
        ("radar", 5., 13.2), ("ais", 5., 50.)}
    assert [d["channel"] for d in outages if d.get("open_end")] == ["ais"]
    delay, = (e for e in data.events if e.kind == "planned_delay")
    assert in_window(delay, (7., 8.)) and not in_window(delay, (3., 5.))
    assert json.loads(delay.detail)["delay_s"] == 2.6
    tile = Tile(PanelSpec(query), (7., 8.), clock="simulation")
    image, _ = preview(Prepared(Figure((tile,)), (data,)), WorkControl(), 96)
    assert not image.isNull()
    assert json.dumps(sources[0].reader.metadata) == before


def test_plan_filters_source_and_unscheduled_sources_fail_explicitly(plan):
    sources, query, scope = plan
    subset = replace(query, sensors=frozenset({Entity(scope, "sensor", "s1")}), objects=frozenset(),
                     event_kinds=("planned_blackout",))
    data = schedule(sources, subset, "en", WorkControl())
    blackout, = data.events
    assert blackout.label == "Blackout" and json.loads(blackout.detail)["entity_id"] == "s1"
    with pytest.raises(ValueError, match="one run"):
        schedule(sources, replace(query, scopes=None), "en", WorkControl())
    with pytest.raises(ValueError, match="detailed"):
        schedule((), query, "en", WorkControl())
    sources[0].reader.metadata = {}
    with pytest.raises(ValueError, match="programación"):
        schedule(sources, query, "es", WorkControl())


def test_scheduled_controls_and_cancellation(plan):
    sources, query, _ = plan
    config = sources[0].reader.metadata["campaign_configuration"]
    config["control_events"] = [
        dict(action="create", time=1., vessel_id="new", vessel={"truth_id": "new"}),
        dict(action="visibility", time=5., vessel_id="new", visible=False),
        dict(action="visibility", time=8., vessel_id="new", visible=True),
        dict(action="visibility", time=11., vessel_id="v", visible=True),
        dict(action="source_availability", time=15., vessel_id="v", source_id="s2", available=False),
    ]
    sources[0].reader.metadata = {}
    sources[0].reader.configuration = config
    data = schedule(sources, query, "en", WorkControl())
    assert [(e.kind, e.time) for e in data.events if e.lane == "new"] == [
        ("planned_birth", 1.), ("planned_hidden", 5.)]
    assert any(e.kind == "planned_restore" and e.lane == "Alpha" for e in data.events)
    assert any(e.kind == "planned_unavailable" and e.lane == "N (2)" for e in data.events)
    control = WorkControl()
    control.cancel()
    with pytest.raises(CancelledError):
        schedule(sources, query, "en", control)
