"""Cadence activity, publication and display clocks are separate contracts."""
from dataclasses import replace

from PySide6 import QtCore
import pytest

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.domain import ReportRecord
from coastal_fusion.engine import run_experiment
from coastal_fusion.i18n import tr
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.session_protocol import SessionClient
from tests.reception.test_reception_service import Source, wait_for
from tests.maps.test_map_gesture_regressions import scene, widget


def published_projection():
    config,result,frame=scene()
    config.temporal_mode="available"
    track=replace(frame.tracks[0],confirmed=True,time=5.,last_kinematic_at=0.,predicted=True,
        maintenance=dict(expected_until=7.,lost_at=12.,drop_at=25.,maximum_update_interval=5.))
    frame=replace(frame,time=5.,tracks=(track,))
    result.snapshots=[frame]
    return config,result,frame,track


@pytest.mark.parametrize("publication_period",[1.,5.])
def test_projection_within_public_cadence_uses_normal_confirmed_symbol(widget,publication_period):
    config,result,frame,track=published_projection()
    config.fusion_period=publication_period
    before=result.semantic_fingerprint()
    widget.set_track_status_policy()
    widget.update_scene(frame,result,config)
    widget.set_clock_time(6.)
    widget.refresh()
    assert widget.display_track_status(track)=="Updated"
    assert tr("Prediction") not in widget._track_label(track)
    assert not widget.items_by_layer.get("prediction_state")
    assert widget.items_by_layer.get("confirmed")
    widget.set_clock_time(8.)
    assert widget.display_track_status(track)=="Prediction"
    assert widget.items_by_layer.get("prediction_state")
    widget.set_clock_time(12.)
    assert widget.display_track_status(track)=="LOST"
    assert track.predicted and result.semantic_fingerprint()==before


def test_inspector_and_map_share_activity_not_mathematical_predicted_flag(qtbot,tmp_path):
    config, result, frame, track = published_projection()
    track = replace(track, identity='224000001', identity_source='AIS', identity_at=1.,
        classification='Small boat', classification_source='EO/IR', classification_at=3.)
    frame = replace(frame, tracks=(track,))
    result.snapshots = [frame]
    window = ProductWindow(recording_directory=tmp_path, reception_port=0)
    qtbot.addWidget(window)
    try:
        window.console_map.set_track_status_policy()
        window.console_map.update_scene(frame, result, config)
        window.console_map.set_clock_time(6.)
        window._select_track(track.number)
        panel = window.properties
        estimate, attributes = panel.summary_fields.fields, panel.attribute_fields.fields
        assert panel.status.text() == tr('Updated')
        assert panel.status.toolTip() == tr(
            'Updated means an expected radar or AIS contribution is still within its window. The estimate can be projected and its age still increases.')
        assert estimate['last_observation'][1].text() == tr(
            '{time} · {age} ago', time='00:00.000', age='00:05.000')
        assert attributes['identity'][1].text() == '224000001'
        assert attributes['identity'][1].toolTip().endswith(f'AIS · {tr("Age")} 00:04.000')
        assert attributes['classification'][1].text() == tr('Small boat')
        assert attributes['classification'][1].toolTip().endswith(f'EO/IR · {tr("Age")} 00:02.000')
        assert 'predicted' not in estimate
        panel.open_technical_details()
        advanced = panel.technical_fields._paths()
        assert advanced[('publication',)].text(1)
        assert advanced[('predicted',)].text(1) == tr('Yes')
        assert advanced[('maintenance',)].childCount() == 4
        assert advanced[('maintenance', 'next_phase')].text(1) == tr(
            '{phase} · {time} · {seconds} s left', phase=tr('Prediction'), time='00:07.000', seconds=2)
        panel.technical_dialog.close()
        assert track.predicted
        window.console_map.set_clock_time(12.)
        window.refresh_properties()
        assert panel.status.text() == tr('LOST')
        assert estimate['last_observation'][1].text().endswith('00:05.000')
        assert attributes['identity'][1].toolTip().endswith('00:04.000')
    finally:
        window.close()


def test_current_label_waits_for_a_publication_with_processed_measurements(widget):
    config, result, frame, track = published_projection()
    track = replace(track, kinematic_supports={"radar": {
        "name": "Radar", "kind": "radar", "observed_at": 0.0, "period": 2.5,
        "expected_until": 7.0, "lost_at": 12.0, "drop_at": 25.0,
    }})
    frame = replace(frame, tracks=(track,))
    result.snapshots = [frame]
    widget.set_track_status_policy()
    widget.update_scene(frame, result, config)
    widget.set_clock_time(8.0)
    assert widget.display_track_status(track) == "Updated"

    next_track = replace(track, time=10.0, status="coasting")
    next_frame = replace(frame, time=10.0, tracks=(next_track,))
    result.snapshots.append(next_frame)
    widget.update_scene(next_frame, result, config)
    widget.set_clock_time(10.0)
    assert widget.display_track_status(next_track) == "Prediction"


def test_old_available_capture_uses_recorded_origin_with_unified_thresholds(widget):
    config,result,frame,track=published_projection()
    track=replace(track,maintenance=None)
    frame=replace(frame,tracks=(track,))
    result.snapshots=[frame]
    result.reports=[ReportRecord("old-radar",config.sensors[0].source_id,"radar",0.,0.,0.,
        received_at=.5,incorporated_at=.5,decision_at=.5,status="incorporated",
        association="confirmed_update",track_number=track.number)]
    widget.set_track_status_policy()
    widget.update_scene(frame,result,config)
    widget.set_clock_time(5.)
    assert widget.display_track_status(track)=="Updated"
    assert not widget.items_by_layer.get("prediction_state")
    assert track.maintenance is None and track.last_kinematic_at==0.


def test_one_second_publications_do_not_quantize_received_measurements(widget):
    config=ScenarioConfig(duration=12.,fusion_period=1.,temporal_mode="available")
    config.sensors=config.sensors[:1]
    config.sensors[0].delay=.5
    config.tracking.confirmation_hits=1
    result=run_experiment(config)
    assert [frame.time for frame in result.snapshots]==list(range(13))
    records=[r for r in result.reports if r.status=="incorporated"]
    assert records and all(r.incorporated_at==pytest.approx(r.received_at+.52) for r in records)
    assert records[0].incorporated_at==pytest.approx(1.02)
    widget.set_track_status_policy()
    for frame in result.snapshots:
        if not frame.tracks:continue
        widget.update_scene(frame,result,config)
        widget.set_clock_time(frame.time)
        assert widget.display_track_status(frame.tracks[0])=="Updated"
        assert not widget.items_by_layer.get("prediction_state")


def test_gui_resolves_post_receipt_decision_without_new_publication_and_advances_silence(qtbot,tmp_path):
    config=ScenarioConfig(duration=5,temporal_mode="available",fusion_period=5.,data_group_wait=.25)
    config.sensors=config.sensors[:1]
    window=ProductWindow(recording_directory=tmp_path,reception_port=0)
    qtbot.addWidget(window)
    window.test_mode.setChecked(True)
    window.activate_reception()
    source=None
    try:
        with SessionClient(window.receiver.control_endpoint) as control:
            control.begin(config)
            control.begin_step(0)
            source=Source(window.receiver,config)
            control.commit_step(0,{source.sensor.source_id:2})
            observation=source.observation(0)
            control.begin_step(.5)
            source.send(source.codec.detection(observation))
            wait_for(lambda:window.receiver.statistics()["frames_received"]==3)
            window.refresh()
            assert window.console_map.result.reports[-1].status=="pending_fusion"
            before=window.receiver.statistics()["frames_received"]
            control.commit_step(.5,{source.sensor.source_id:1})
            control.begin_step(.75)
            control.commit_step(.75)
            assert window.receiver.latest_snapshot.time==0
            assert window.receiver.statistics()["frames_received"]==before
            window.refresh()
            assert window.console_map.result.reports[-1].status=="incorporated"
            assert window.console_map.result.reports[-1].incorporated_at==.75
            control.begin_step(.875)
            control.commit_step(.875)
            window.refresh()
            assert window.console_map.presentation_now==.875
            assert window.receiver.latest_snapshot.time==0
    finally:
        if source:source.close()
        window.close()
