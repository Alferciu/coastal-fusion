"""Independent availability/origin oracles for asynchronous Analysis histories."""
from copy import deepcopy
import math
from types import SimpleNamespace

import pytest

from coastal_fusion.aoi_history import AoIIncorporation, reconstruct_aoi
from coastal_fusion.analysis_queries import AnalysisQueries, recorded_incorporations
from coastal_fusion.domain import ReportRecord
from coastal_fusion.plot_readout import age_at
from coastal_fusion.recording import RecordingReader, RecordingStore


def track(time, origin, *, number="TR001", confirmed=True, identity=None, classification=None):
    return dict(number=number, confirmed=confirmed, last_kinematic_at=origin,
        position_aoi=time-origin, identity_at=identity,
        identity_aoi=None if identity is None else time-identity,
        classification_at=classification,
        classification_aoi=None if classification is None else time-classification)


def frame(time, *tracks):
    return dict(time=time, tracks=list(tracks))


def incorporation(time, origin, *, number="TR001", kind="radar", identity=False,
                  classification=False, confirmed=True):
    fields = {}
    if kind in ("radar", "ais"):
        fields.update(last_kinematic_at=origin, **{f"last_{kind}_position_at":origin})
    if identity:
        fields["identity_at"] = origin
    if classification:
        fields["classification_at"] = origin
    return AoIIncorporation(time, number, tuple(fields.items()), confirmed)


def test_each_origin_becomes_available_at_its_own_incorporation_between_publications():
    frames=[frame(65., track(65., 60., identity=60., classification=50.)),
            frame(75., track(75., 70., identity=70., classification=70.))]
    original=deepcopy(frames)
    events=[incorporation(65.,60.,kind="ais",identity=True),
            incorporation(65.,50.,kind="eoir",classification=True),
            incorporation(70.453765,70.),
            incorporation(70.58477,70.,kind="eoir",classification=True),
            incorporation(70.775831,70.,kind="ais",identity=True)]
    history=reconstruct_aoi(frames,"TR001",incorporated_updates=events,end_time=75.)
    assert age_at(history.evolution["radar_position_aoi"],70.4) is None
    assert age_at(history.evolution["identity_aoi"],70.6)==pytest.approx(10.6)
    assert age_at(history.evolution["classification_aoi"],70.6)==pytest.approx(.6)
    for field in ("position_aoi","radar_position_aoi","ais_position_aoi","identity_aoi","classification_aoi"):
        assert age_at(history.evolution[field],71.)==1.
    assert history.publication["position_aoi"]==([65.,75.],[5.,5.])
    assert history.publication["classification_aoi"]==([65.,75.],[15.,5.])
    assert frames==original


def test_incorporation_jump_is_right_continuous_and_reception_does_not_rejuvenate():
    events=[incorporation(0.,0.),incorporation(6.,4.,kind="ais",identity=True)]
    history=reconstruct_aoi([frame(0.,track(0.,0.)),frame(10.,track(10.,4.,identity=4.))],
                            "TR001",incorporated_updates=events,end_time=12.)
    assert age_at(history.evolution["position_aoi"],5.999)==pytest.approx(5.999)
    assert age_at(history.evolution["position_aoi"],6.)==2.
    assert age_at(history.evolution["identity_aoi"],5.999) is None
    assert age_at(history.evolution["identity_aoi"],6.)==2.
    assert age_at(history.evolution["radar_position_aoi"],12.)==12.
    assert history.availability["identity_aoi"]==(6.,)


def test_prediction_publications_and_same_old_origin_do_not_refresh_other_attributes():
    events=[incorporation(1.,0.,kind="ais",identity=True),
            incorporation(3.,2.,kind="eoir",classification=True),
            incorporation(5.,1.,kind="radar"),
            incorporation(7.,0.,kind="ais",identity=True)]
    history=reconstruct_aoi([frame(1.,track(1.,0.,identity=0.)),
            frame(10.,track(10.,1.,identity=0.,classification=2.))],
            "TR001",incorporated_updates=events,end_time=12.)
    assert age_at(history.evolution["position_aoi"],8.)==7.
    assert age_at(history.evolution["identity_aoi"],8.)==8.
    assert age_at(history.evolution["classification_aoi"],8.)==6.
    assert age_at(history.evolution["radar_position_aoi"],8.)==7.


def test_global_mean_changes_on_actual_confirmation_and_excludes_candidate_until_then():
    events=[incorporation(1.,0.,confirmed=False),
            incorporation(4.,3.,confirmed=True),
            incorporation(6.,5.,number="TR002",kind="ais",identity=True)]
    history=reconstruct_aoi([frame(0.),frame(5.,track(5.,3.)),
            frame(10.,track(10.,3.),track(10.,5.,number="TR002",identity=5.))],
            incorporated_updates=events,end_time=10.)
    assert age_at(history.evolution["position_aoi"],3.9) is None
    assert age_at(history.evolution["position_aoi"],4.)==1.
    assert age_at(history.evolution["position_aoi"],6.)==2.
    assert age_at(history.evolution["identity_aoi"],6.)==1.
    individual=reconstruct_aoi([frame(0.),frame(5.,track(5.,3.))],"TR001",
            incorporated_updates=events,end_time=5.)
    assert age_at(individual.evolution["position_aoi"],1.)==1.


def test_real_drop_and_execution_boundary_stop_every_source_without_using_future_state():
    events=[incorporation(0.,0.,kind="ais",identity=True),
            incorporation(10.,10.)]
    history=reconstruct_aoi([frame(0.,track(0.,0.,identity=0.)),
            frame(10.,track(10.,10.))],"TR001",boundaries=[(4.,"TR001"),(10.,None)],
            incorporated_updates=events,end_time=12.)
    assert age_at(history.evolution["position_aoi"],3.)==3.
    assert age_at(history.evolution["position_aoi"],4.) is None
    assert age_at(history.evolution["position_aoi"],9.999) is None
    assert age_at(history.evolution["position_aoi"],10.)==0.
    assert age_at(history.evolution["ais_position_aoi"],11.) is None
    assert age_at(history.evolution["identity_aoi"],11.) is None


@pytest.mark.parametrize("updates",[
    [incorporation(5.,6.)],
    [incorporation(5.,4.),incorporation(3.,2.)],
])
def test_impossible_or_unordered_availability_fails(updates):
    with pytest.raises(ValueError):
        reconstruct_aoi([frame(0.)],"TR001",incorporated_updates=updates,end_time=10.)


def test_update_after_last_publication_without_explicit_end_keeps_ordered_extent():
    history=reconstruct_aoi([frame(0.,track(0.,0.)),frame(5.,track(5.,0.))],
        "TR001",incorporated_updates=[incorporation(0.,0.),incorporation(8.,7.)])
    xs,ys=history.evolution["position_aoi"]
    assert xs==sorted(xs) and xs[-1]==8.
    assert age_at((xs,ys),8.)==1.


def test_cancelled_history_does_not_consume_a_large_incorporation_stream():
    consumed=[]
    def events():
        for value in range(10000):
            consumed.append(value)
            yield incorporation(float(value),float(value))
    history=reconstruct_aoi([frame(0.)],incorporated_updates=events(),cancelled=lambda:True)
    assert consumed==[0]
    assert history.evolution['position_aoi']==([],[])


def report(identifier, kind, origin, incorporation_time, *, action="candidate_update",
           status="incorporated", number="TR001", identity=None, classification=None):
    return ReportRecord(identifier,kind,kind,origin,None,None,received_at=incorporation_time-.1,
        incorporated_at=incorporation_time,status=status,association=action,
        track_number=number,identity=identity,classification=classification)


def test_compact_query_uses_actual_actions_distinct_origins_and_public_confirmation(tmp_path):
    path=tmp_path/"ledger.sqlite"
    store=RecordingStore(path,{"tracking":{"confirmation_hits":3}},"availability")
    try:
        for row in [report("r0","radar",0.,1.,action="new_candidate"),
            report("a0","ais",0.,1.,identity="224000001"),
            report("r2","radar",2.,3.),report("r3","radar",3.,4.),
            report("class","eoir",3.,4.,action="attribute_update",classification="Small boat"),
            report("dup","ais",9.,9.,action="duplicate",status="duplicate",identity="X"),
            report("bad","ais",9.,9.,status="rejected_out_of_sequence",identity="Y"),
            report("ambiguous","eoir",9.,9.,action="ambiguous",number=None,classification="Buoy"),
            report("associated","eoir",9.,9.,action="associated",classification=None)]:
            store.add_report(row)
    finally:store.close()
    with RecordingReader(path) as reader:
        events=recorded_incorporations(reader)
    assert all(not item.confirmed for item in events if item.time<4.)
    assert all(item.confirmed for item in events if item.time==4.)
    assert not any(item.time==9. and item.origins for item in events)
    history=reconstruct_aoi([frame(0.),frame(5.,track(5.,3.,identity=0.,classification=3.))],
        incorporated_updates=events,end_time=10.)
    assert age_at(history.evolution["position_aoi"],3.9) is None
    assert age_at(history.evolution["position_aoi"],4.)==1.
    assert age_at(history.evolution["identity_aoi"],9.)==9.
    assert age_at(history.evolution["classification_aoi"],9.)==6.


def test_identity_only_evidence_does_not_renew_position(tmp_path):
    path=tmp_path/"attributes.sqlite"
    store=RecordingStore(path,{"tracking":{"confirmation_hits":1}},"availability")
    try:
        store.add_report(report("position","radar",0.,1.,action="new_candidate"))
        store.add_report(report("identity","ais",4.,5.,action="attribute_update",identity="M"))
    finally:store.close()
    with RecordingReader(path) as reader:events=recorded_incorporations(reader)
    history=reconstruct_aoi([frame(1.,track(1.,0.)),frame(10.,track(10.,0.,identity=4.))],
        "TR001",incorporated_updates=events,end_time=10.)
    assert age_at(history.evolution["position_aoi"],6.)==6.
    assert age_at(history.evolution["identity_aoi"],6.)==2.
    assert age_at(history.evolution["ais_position_aoi"],6.) is None


def test_analysis_query_caches_ledger_and_never_loads_payload_reports(tmp_path,monkeypatch):
    path=tmp_path/"compact.sqlite"
    store=RecordingStore(path,{"tracking":{"confirmation_hits":1}},"availability")
    try:
        for value in range(1000):
            store.add_report(report(str(value),"radar",float(value),float(value)+.5,
                action="new_candidate" if value==0 else "confirmed_update"))
    finally:store.close()
    calls=[]
    import coastal_fusion.analysis_queries as queries
    original=queries.recorded_incorporations
    monkeypatch.setattr(queries,"recorded_incorporations",lambda reader:calls.append(1) or original(reader))
    monkeypatch.setattr(RecordingReader,"reports",lambda *args,**kwargs:pytest.fail("Full reports loaded"))
    with RecordingReader(path) as reader:
        # No publications is a valid recording prefix. The query still caches
        # accepted origins without loading source protobuf strings.
        worker=SimpleNamespace(_boundaries=None,_gospa=None,_kinematic_updates=None,_closing=False)
        for selected in (None,"TR001","TR002"):
            AnalysisQueries.query(worker,reader,"history",{"selected":selected})
    assert calls==[1]


def test_aoi_snap_includes_real_incorporation_and_cleans_cached_times(qtbot):
    from coastal_fusion.analysis_panel import AnalysisPane
    from tests.analysis.test_metric_cursor import load_history,hover
    import json
    pane=AnalysisPane({"distance_unit":"NM","speed_unit":"kt","coordinate_format":"WGS84"})
    qtbot.addWidget(pane);pane.resize(1400,900);pane.show()
    metrics=load_history(pane)
    ages=reconstruct_aoi([frame(0.,track(0.,0.)),frame(10.,track(10.,4.,identity=4.)),
                          frame(20.)],incorporated_updates=[incorporation(0.,0.),
                          incorporation(6.,4.,kind="ais",identity=True)],end_time=20.)
    pane._show_history(dict(selected=None,ages=ages,metric_details=metrics,
                           gospa=[(row['time'],row['gospa'],'run') for row in metrics]))
    assert pane._aoi_snap_times==[0.,6.,10.]
    pane.aoi_snap.setChecked(True)
    hover(pane,pane.aoi_plot,6.01)
    assert pane.hover_cursors[pane.aoi_plot].value()==6.
    values=json.loads(pane.plot_readouts[pane.aoi_plot].toolTip())
    assert values['ais_position_aoi']==2. and values['identity_aoi']==2.
    assert values['radar_position_aoi']==6.
    pane.close_recording()
    assert pane._aoi_incorporation_times=={} and pane._aoi_snap_times==[]
    pane.dock_workspace.shutdown()
