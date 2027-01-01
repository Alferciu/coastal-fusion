"""Exercise maintenance cutoffs on logical receipt time over actual TCP."""

from dataclasses import replace
import math

import pytest

from coastal_fusion.config import ScenarioConfig, SensorConfig, VesselConfig
from coastal_fusion.protocol import SapientCodec
from coastal_fusion.recording import RecordingReader
from coastal_fusion.reception import ReceptionService
from coastal_fusion.simulator import SimulatorService
from tests.reception.test_available_tcp_processing import (
    commit_initial, public_input_configuration, tcp_session,
)


def send_at(control, source, observation, *, sent, received):
    control.begin_step(received, sent_times_by_report={source.sensor.source_id: {observation.report_id: sent}})
    source.send(source.codec.detection(observation))
    control.commit_step(received, {source.sensor.source_id: 1})


def advance(control, time):
    control.begin_step(time)
    return control.commit_step(time)


@pytest.mark.parametrize(("policy", "cycle", "blocked"), [
    ("reference", 2.5, False), ("reference", 5., False),
    ("available", None, False), ("available", None, True),
])
@pytest.mark.parametrize(("receipt", "keep_number"), [(38.33, True), (38.48, True), (38.481, False)])
def test_decimal_radar_deadline_uses_receipt_even_if_group_or_cycle_incorporates_later(
        tmp_path, policy, cycle, blocked, receipt, keep_number):
    config = public_input_configuration(period=1., kinds=("radar", "eoir") if blocked else ("radar",))
    config.sensors[0].period = 5.
    config.temporal_mode, config.cycle_interval = policy, cycle
    if policy == "available":
        config.data_group_wait = .25
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, sources):
        radar = sources[0]
        commit_initial(control, sources, detections=False)
        first = radar.observation(13.48, sequence=1)
        send_at(control, radar, first, sent=13.52, received=13.67)
        advance(control, 20.)
        assert receiver.latest_snapshot.tracks[0].maintenance["drop_at"] == pytest.approx(38.48)
        second = radar.observation(37.91, sequence=2)
        send_at(control, radar, second, sent=38.12, received=receipt)
        if blocked:
            # An actually received earlier origin closes later than the radar's
            # own window. An EO/IR report cannot supply kinematic support.
            eoir = sources[1]
            angle = eoir.observation(37.17, classification="Small boat")
            send_at(control, eoir, angle, sent=37.3, received=38.49)
        else:
            advance(control, 38.49)
        with RecordingReader(receiver.recording_path) as reader:
            pending = reader.report(second.report_id)
            assert pending.status == "pending_fusion" and pending.incorporated_at is None
        old = receiver._coordinator.tracker._tracks.get("TR001")
        assert (old is not None) == keep_number
        if old is not None:
            assert old.last_kinematic_at == 13.48

        advance(control, 42.)
        with RecordingReader(receiver.recording_path) as reader:
            renewed = reader.report(second.report_id)
            expirations = [event for event in reader.events()
                           if event["kind"] == "track_expired" and event["track_number"] == "TR001"]
        assert renewed.status == "incorporated"
        assert renewed.track_number == ("TR001" if keep_number else "TR002")
        assert renewed.observed_at == 37.91
        assert renewed.sent_at == 38.12
        assert renewed.received_at == receipt
        incorporation = 40. if policy == "reference" else 38.74 if blocked else receipt + .25
        assert renewed.incorporated_at == pytest.approx(incorporation)
        assert bool(expirations) != keep_number
        if expirations:
            assert expirations[0]["time"] == receipt
        assert receiver.latest_snapshot.tracks[0].position_aoi == pytest.approx(4.09)


@pytest.mark.parametrize(("policy", "cycle"), [("available", None), ("reference", 5.)])
def test_sparse_public_clock_checks_expiry_before_crossed_publications(tmp_path, policy, cycle):
    config = public_input_configuration(period=1., kinds=("radar",))
    config.sensors[0].period = 5.
    config.temporal_mode, config.cycle_interval = policy, cycle
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, (radar,)):
        commit_initial(control, (radar,), detections=False)
        first = radar.observation(13.48, sequence=1)
        send_at(control, radar, first, sent=13.52, received=13.67)
        advance(control, 20.)
        following = radar.observation(37.91, sequence=2)
        # Cross D=38.48 and several publications before completing this frame.
        send_at(control, radar, following, sent=38.12, received=45.05)
        advance(control, 50.)
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.snapshot(38).tracks[0].number == "TR001"
            assert all(not reader.snapshot(time).tracks for time in range(39, 46))
            assert reader.report(following.report_id).track_number == "TR002"
            assert reader.snapshot(50).tracks[0].position_aoi == pytest.approx(12.09)
            expired = [event for event in reader.events() if event["kind"] == "track_expired"]
            assert [(event["track_number"], event["time"]) for event in expired] == [("TR001", 39.)]


@pytest.mark.parametrize("period", [2.5, 4., 5.])
@pytest.mark.parametrize(("policy", "cycle"), [("available", None), ("reference", 2.5)])
def test_radar_states_and_terminal_marker_follow_sweeps_not_cycle(tmp_path, policy, cycle, period):
    config = public_input_configuration(period=1., kinds=("radar",))
    config.sensors[0].period = period
    config.temporal_mode, config.cycle_interval = policy, cycle
    origin = 13.48
    with tcp_session(tmp_path, config, history_limit=100) as (receiver, control, (radar,)):
        commit_initial(control, (radar,), detections=False)
        first = radar.observation(origin, sequence=1)
        send_at(control, radar, first, sent=13.52, received=13.67)
        expected, lost, drop = (origin + count * period for count in (3, 4, 5))
        advance(control, math.ceil(drop)+1)
        with RecordingReader(receiver.recording_path) as reader:
            track, = reader.snapshot(math.floor(expected)).tracks
            assert track.maintenance == pytest.approx({"expected_until": expected, "lost_at": lost, "drop_at": drop})
            assert track.status == "confirmed"
            assert reader.snapshot(math.ceil(expected)).tracks[0].status == "coasting"
            assert reader.snapshot(math.ceil(lost)).tracks[0].status == "lost"
            assert reader.snapshot(math.floor(drop)).tracks[0].status == "lost"
            assert not reader.snapshot(math.ceil(drop)).tracks
            mark, = (event for event in reader.events() if event["kind"] == "track_expired")
            assert mark["visual_lifetime_s"] == 5.


@pytest.mark.parametrize(("policy", "cycle"), [("available", None), ("reference", 2.5)])
def test_other_radar_keeps_track_updated_when_a_shorter_period_radar_stops(tmp_path, policy, cycle):
    config = public_input_configuration(period=1., kinds=("radar",), confirmation_hits=3)
    config.sensors[0].period = 2.5
    config.sensors.append(SensorConfig(kind="radar", name="Second radar", period=4., offset=.51))
    config.temporal_mode, config.cycle_interval = policy, cycle
    with tcp_session(tmp_path, config, history_limit=100) as (receiver, control, (early, late)):
        commit_initial(control, (early, late), detections=False)
        observations = [(early, .38)] + [(late, stamp + .51) for stamp in (0, 4, 8, 12, 16, 20)]
        for index, (radar, stamp) in enumerate(observations, start=1):
            observation = radar.observation(stamp, sequence=index)
            send_at(control, radar, observation, sent=stamp, received=stamp)
        advance(control, 41.)
        with RecordingReader(receiver.recording_path) as reader:
            assert reader.snapshot(12).tracks[0].confirmed
            for time in (13, 16, 21, 22, 23):
                track, = reader.snapshot(time).tracks
                assert track.confirmed and track.number == "TR001" and track.status != "lost"
            track, = reader.snapshot(23).tracks
            assert track.number == "TR001" and track.last_kinematic_at == 20.51
            assert dict(track.kinematic_source_origins) == {early.sensor.source_id: .38, late.sensor.source_id: 20.51}
            assert track.maintenance["drop_at"] == pytest.approx(40.51)
            assert not reader.snapshot(41).tracks
            mark, = (event for event in reader.events() if event["kind"] == "track_expired")
            assert mark["track_number"] == "TR001" and mark["visual_lifetime_s"] == 5.


def ais_scenario(policy, interval, *, delays, lost, duration, speed=2.1, birth=13., send_delay=0.,
                 fixed_period=None):
    return ScenarioConfig(duration=duration, fusion_period=1., temporal_mode=policy,
                          cycle_interval=interval,
                          sensors=[SensorConfig(kind="ais", name="AIS boundary",
                                     period=fixed_period or 5., offset=birth if fixed_period else .19,
                                     send_delay=send_delay, delay=.1, position_std_m=2.,
                                     delay_windows=[{"start": t, "end": t, "delay": d-send_delay} for t, d in delays],
                                     blackout_windows=[[t, t] for t in lost])],
                          vessels=[VesselConfig(truth_id="ais-boundary", birth_time=birth,
                                     ais_class="fixed" if fixed_period else "B_CS",
                                     initial_state=[1000., speed, 500., 0.])])


def run_tcp(config, path, confirmation_hits=1):
    config.tracking.confirmation_hits = confirmation_hits
    receiver = ReceptionService(test_mode=True, recording_path=path)
    receiver.activate(port=0)
    simulator = SimulatorService(config, receiver.endpoint, receiver.control_endpoint, rate=0, clock_step=1.)
    try:
        simulator.start(background=False)
        simulator.step_to(config.duration)
        assert not simulator.error and not simulator.connection_error and not receiver.statistics()["error"]
        return receiver.last_recording_path
    finally:
        simulator.stop()
        receiver.stop()


@pytest.mark.parametrize(("policy", "interval"), [("available", None), ("reference", 5.)])
@pytest.mark.parametrize("delay", [.48, 1.087, 1.241])
def test_native_ais_after_one_loss_sustains_the_same_track(tmp_path, policy, interval, delay):
    config = ais_scenario(policy, interval, delays=[(73., delay)], lost=[43.], duration=77., send_delay=.12)
    path = run_tcp(config, tmp_path)
    with RecordingReader(path) as reader:
        first, following = reader.reports(limit=20)
        assert first.observed_at == 13.
        assert following.observed_at == 73.
        assert following.sent_at == pytest.approx(73.12)
        assert following.received_at == pytest.approx(73.+delay)
        assert following.incorporated_at == pytest.approx(73.+delay+.52 if policy == "available" else 75.)
        assert first.track_number == following.track_number == "TR001"
        assert reader.snapshot(16).tracks[0].maintenance["drop_at"] == pytest.approx(113.)
        for time, status in [(43, "confirmed"), (44, "coasting"), (73, "coasting")]:
            frame = reader.snapshot(time)
            assert frame.metrics.confirmed_count == 1 and frame.metrics.gospa is not None
            assert frame.tracks[0].status == status and frame.tracks[0].position_aoi == time-13.


@pytest.mark.parametrize(("policy", "interval"), [("available", None), ("reference", 7.), ("immediate", None)])
@pytest.mark.parametrize(("period", "window", "delay", "retained"), [
    (2., 10., 2., True), (2., 10., 2.001, False),
    (5., 10., 5., True), (5., 10., 5.001, False),
    (30., 10., 9.999, True), (30., 10., 10., True), (30., 10., 10.001, False),
    (30., 4., 4., True), (30., 4., 4.001, False),
])
def test_ais_after_two_losses_uses_the_inclusive_lost_receipt_limit(
        tmp_path, policy, interval, period, window, delay, retained):
    origin, sent_delay = 13., .5
    expected, lost_at = origin + period, origin + 3 * period
    deadline = lost_at + min(period, window)
    received = lost_at + delay
    if policy == "immediate":
        incorporation = received
    elif policy == "available":
        incorporation = received + .52
    else:
        incorporation = math.ceil(received / interval) * interval
    duration = math.ceil(incorporation) + 1.
    lost_periods = [expected, origin + 2 * period]
    fixed_period = period if period < 30. else None
    config = ais_scenario(policy, interval, delays=[(lost_at, delay)], lost=lost_periods,
                          duration=duration, send_delay=sent_delay, fixed_period=fixed_period)
    if fixed_period is not None:
        # Isolate the delayed third opportunity from later nominal transmissions.
        config.sensors[0].blackout_windows.append([origin + 4 * period, duration])
    config.tracking.ais_lost_max_seconds = window
    with RecordingReader(run_tcp(config, tmp_path)) as reader:
        first, following = reader.reports(limit=20)
        assert [first.observed_at, following.observed_at] == [origin, lost_at]
        assert [first.track_number, following.track_number] == ["TR001", "TR001" if retained else "TR002"]
        assert following.sent_at == pytest.approx(lost_at + sent_delay)
        assert following.received_at == pytest.approx(received)
        assert following.incorporated_at == pytest.approx(incorporation)
        assert reader.snapshot(int(expected)).tracks[0].status == "confirmed"
        assert reader.snapshot(int(expected + 1)).tracks[0].status == "coasting"
        lost_track, = reader.snapshot(int(lost_at)).tracks
        assert lost_track.status == "lost" and lost_track.predicted
        assert lost_track.position_aoi == lost_at - origin
        assert lost_track.maintenance == {"expected_until": expected, "lost_at": lost_at, "drop_at": deadline}
        if deadline + 1. < incorporation:
            waiting = reader.snapshot(int(deadline + 1.)).tracks
            assert bool(waiting) is retained
            if waiting:
                # Its original measurement still supplies the state while the new report waits.
                assert waiting[0].number == "TR001" and waiting[0].position_aoi == deadline + 1. - origin
        expirations = [event for event in reader.events(limit=reader.event_count())
                       if event.get("kind") == "track_expired" and event["track_number"] == "TR001"
                       and event["time"] <= config.duration]
        assert bool(expirations) != retained


def test_complete_ais_received_at_the_new_deadline_can_wait_for_an_earlier_available_group(
        tmp_path, monkeypatch):
    registration = SapientCodec.registration

    def advertise_fixed_profile(codec, sensor, now=0):
        return registration(codec, sensor, now, ais_profile=True)

    monkeypatch.setattr(SapientCodec, "registration", advertise_fixed_profile)
    config = public_input_configuration(period=1., kinds=("ais", "eoir"))
    config.temporal_mode = "available"
    config.data_group_wait = 1.25
    with tcp_session(tmp_path, config, history_limit=128) as (receiver, control, (ais, eoir)):
        commit_initial(control, (ais, eoir), detections=False)
        first = replace(ais.observation(13., sequence=1, identity="224000001"),
                        ais_mode="fixed", ais_fixed_period=30.)
        send_at(control, ais, first, sent=13.1, received=13.2)
        advance(control, 100.)
        returned = replace(ais.observation(103., sequence=3, identity="224000001"),
                           ais_mode="fixed", ais_fixed_period=30.)
        send_at(control, ais, returned, sent=103.5, received=113.)
        angle = eoir.observation(102.9, classification="Small boat")
        send_at(control, eoir, angle, sent=103.1, received=113.25)
        advance(control, 114.)
        with RecordingReader(receiver.recording_path) as reader:
            waiting = reader.report(returned.report_id)
            assert waiting.status == "pending_fusion" and waiting.incorporated_at is None
            previous, = reader.snapshot(114).tracks
            assert previous.number == "TR001" and previous.status == "lost" and previous.position_aoi == 101.
        advance(control, 115.)
        with RecordingReader(receiver.recording_path) as reader:
            recovered = reader.report(returned.report_id)
            assert (recovered.received_at, recovered.incorporated_at, recovered.track_number) == (113., 114.5, "TR001")
            current, = reader.snapshot(115).tracks
            assert current.number == "TR001" and current.position_aoi == 12.


@pytest.mark.parametrize(("policy", "interval"), [("available", None), ("reference", 5.)])
def test_ais_180_prediction_tail_outlasts_producer_and_finishes_after_drop(tmp_path, policy, interval):
    # In reference mode the first AIS is still awaiting the 5 s cycle at end.
    config = ais_scenario(policy, interval, delays=[], lost=[], duration=4., speed=0., birth=0.)
    with RecordingReader(run_tcp(config, tmp_path)) as reader:
        report, = reader.reports(limit=20)
        assert report.observed_at == 0.
        assert reader.snapshot(181).tracks[0].status == "coasting"
        assert reader.snapshot(360).tracks[0].status == "coasting"
        assert reader.snapshot(539).tracks[0].status == "coasting"
        assert reader.snapshot(540).tracks[0].status == "lost"
        assert reader.snapshot(550).tracks[0].maintenance["drop_at"] == 550.
        assert not reader.snapshot(551).tracks
        assert reader.times()[-1] == 551.


@pytest.mark.parametrize(("policy", "interval"), [("available", None), ("reference", 5.)])
@pytest.mark.parametrize(("delay", "track_number"), [(10., "TR001"), (10.001, "TR002")])
def test_ais_two_lost_180_second_reports_respect_the_550_second_default_horizon(
        tmp_path, policy, interval, delay, track_number):
    config = ais_scenario(policy, interval, delays=[(553., delay)], lost=[193., 373.], duration=567., speed=0.)
    with RecordingReader(run_tcp(config, tmp_path)) as reader:
        first, following = reader.reports(limit=20)
        assert [first.observed_at, following.observed_at] == [13., 553.]
        assert reader.snapshot(552).tracks[0].maintenance["drop_at"] == 563.
        assert following.received_at == 553.+delay and following.track_number == track_number
