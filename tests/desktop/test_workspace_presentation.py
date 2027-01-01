"""Regressions found by native packaged-app interaction, not filter changes."""
from copy import deepcopy

import pytest
from PySide6 import QtWidgets

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.product_window import ProductWindow


@pytest.fixture
def product(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path / "recordings", reception_port=0)
    qtbot.addWidget(window)
    window.resize(1400, 1000)
    window.show()
    yield window


def test_restored_status_bar_keeps_the_resize_grip_and_uniform_background(product):
    status = product.statusBar()
    grip = status.findChild(QtWidgets.QSizeGrip)
    assert status.isSizeGripEnabled() and grip is not None and grip.isVisible()
    image = status.grab().toImage()
    background = image.pixel(10, image.height() // 2)
    assert all(image.pixel(x, y) == background
               for x in range(image.width() - 64, image.width())
               for y in range(image.height()))


def assert_camera_matches_target(view, target):
    view_box = view.getViewBox()
    assert view_box.targetRect() == target
    state = view.camera_state()
    center = target.center()
    assert state["center"] == pytest.approx((center.x(), center.y()))
    # With equal axis scales, the same world bounds fill a different number
    # of pixels when the axis or dock layout changes size.
    viewport = view_box.rect()
    expected_scale = max(target.width() / viewport.width(), target.height() / viewport.height())
    assert state["meters_per_pixel"] == pytest.approx(expected_scale)


def test_first_public_context_fits_once_and_preserves_manual_camera_across_captures(product, qtbot, monkeypatch):
    from coastal_fusion.config import VesselConfig
    config = ScenarioConfig(duration=30, fusion_period=.25, truth_step=.25, map_settings={"kind": "iberia"})
    config.tracking.confirmation_hits = 1
    config.vessels.extend([
        VesselConfig(truth_id="second", identity="224000002", initial_state=[2000, 2, 900, 1]),
        VesselConfig(truth_id="third", identity="224000003", initial_state=[2800, 2, 1400, 1]),
    ])
    for sensor in config.sensors:
        sensor.period, sensor.offset = .25, 0
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.current_time >= .3, timeout=5000)
    product.spaces.setCurrentIndex(0)
    product.console_map.setRange(xRange=(-2300, 4200), yRange=(-550, 2050), padding=0)
    fits = []
    original = product.console_map.auto_fit
    def fit():
        fits.append(product.console_map.effective_geographic_provider)
        original()
    monkeypatch.setattr(product.console_map, "auto_fit", fit)
    product.activate_reception()
    qtbot.waitUntil(lambda: product.receiver.latest_snapshot is not None
                   and len(product.receiver.latest_snapshot.tracks) >= 3, timeout=10000)
    product.pause_simulator()
    qtbot.waitUntil(lambda: product.simulator.paused)
    product.refresh()
    ranges = product.console_map.getViewBox().viewRange()
    for track in product.receiver.latest_snapshot.tracks:
        assert ranges[0][0] <= track.state[0] <= ranges[0][1]
        assert ranges[1][0] <= track.state[2] <= ranges[1][1]
    assert fits == ["iberia"]
    product.console_map.setRange(xRange=(100, 900), yRange=(250, 650), padding=0)
    qtbot.wait(60)
    manual = product.console_map.getViewBox().targetRect()
    product.refresh()
    assert_camera_matches_target(product.console_map, manual)
    old_session = product.receiver.session_id
    old_path = product.receiver.recording_path
    retained_numbers = {track.number for track in product.receiver.latest_snapshot.tracks}
    product.stop_reception()
    assert product.receiver.session_id == old_session
    assert product.receiver.last_recording_path == old_path
    assert {track.number for track in product.receiver.latest_snapshot.tracks} == retained_numbers
    product.activate_reception()
    assert product.receiver.session_id != old_session
    assert product.receiver.recording_path != old_path
    product.pause_simulator()
    qtbot.waitUntil(lambda: len(product.receiver.sources()) == 3, timeout=10000)
    product.refresh()
    assert fits == ["iberia"]
    assert_camera_matches_target(product.console_map, manual)
    product.stop_simulator()
    product.stop_reception()
    # New source geometry, rather than another fictional map kind, is a new spatial context.
    configuration = deepcopy(product.editor.configuration)
    configuration.sensors[0].east += 400
    product.editor.set_configuration(configuration)
    product._editor_changed(configuration)
    product.activate_reception()
    product.start_simulator()
    qtbot.waitUntil(lambda: product.receiver.latest_snapshot is not None
                   and bool(product.receiver.latest_snapshot.tracks)
                   and len(product.receiver.sources()) == 3, timeout=10000)
    product.refresh()
    assert fits == ["iberia", "iberia"]


def test_stop_returns_to_editable_initial_scene_without_altering_the_stopped_world(product, qtbot):
    configuration = ScenarioConfig(duration=120)
    initial = deepcopy(configuration.to_dict())
    product.editor.set_configuration(configuration)
    product._editor_changed(configuration)
    product.spaces.setCurrentIndex(1)
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.current_time >= 3, timeout=5000)
    product.stop_simulator()
    final = product.simulator.presentation_view()
    product.refresh()
    assert product.sim_map._editing_enabled
    assert product.editor.isEnabled()
    assert not product.sim_map._live_truth_available
    assert product.sim_map._presentation_time == 0
    assert product.sim_map._point_batches["truth"][0][:2] == (
        configuration.vessels[0].initial_state[0], configuration.vessels[0].initial_state[2])
    assert product.editor.configuration.to_dict() == initial
    product._last_sim_key = None
    product.refresh()
    assert not product.sim_map._live_truth_available
    assert product.simulator.presentation_view()['time'] == final['time']
    product.editor.select_object("sensor", configuration.sensors[1].source_id)
    product.refresh()
    assert product.sim_map._editing_enabled
    assert product.sim_map._presentation_time == 0
    assert not product.sim_map._live_truth_available
    assert "00:00.000" in product.sim_status.text()
    assert product.sim_map._point_batches["truth"][0][:2] == (
        configuration.vessels[0].initial_state[0], configuration.vessels[0].initial_state[2])
    assert product.editor.configuration.to_dict() == initial
    product.start_simulator()
    qtbot.waitUntil(lambda: product.simulator.current_time >= 2, timeout=5000)
    product.stop_simulator()
    product.reset_simulator()
    assert product.sim_map._presentation_time == 0
    assert product.sim_map._editing_enabled
    assert not product.sim_map._live_truth_available
    assert product.editor.configuration.to_dict() == initial


def test_new_capture_does_not_show_previous_publication_or_report_selection(product):
    from tests.desktop.test_original_measurement_inspector import message_record

    product.spaces.setCurrentIndex(1)
    product.console_publication.setText("Old publication")
    product.console_publication.setToolTip("105.0 s")
    product.console_publication.show()
    previous_report, _ = message_record("radar", (.5, 1200.))
    product.selected_report_id = previous_report.report_id
    token = ("report", previous_report.report_id)
    entry = product._report_entry(previous_report, {previous_report.source_id: "Old radar"}, 10.)
    product._present_inspector_report(entry, token)
    assert product.properties.token == token
    assert product.properties.report_detail.original_fields.fields["range"][1].text() == "1200.0 m"
    product.activate_reception()
    product.refresh_properties()
    assert product.properties.token is None and not product.properties.empty.isHidden()
    assert product.properties.report_detail.isHidden()
    product.spaces.setCurrentIndex(0)
    product.refresh()
    assert product.console_publication.text() == ""
    assert product.console_publication.toolTip() == ""
    assert product.console_publication.isHidden()
    assert product.selected_report_id is None
    if product.receiver.latest_snapshot is not None:
        assert product.receiver.latest_snapshot.tracks == ()


def test_reference_checkbox_preserves_offline_map_title_and_recorded_result(product, tmp_path):
    from coastal_fusion.i18n import tr
    from tests.maps.test_map_view import experiment
    from tests.recording_factory import write_result
    configuration, result = experiment()
    configuration.map_settings["kind"] = "iberia"
    result.configuration = configuration.to_dict()
    path = write_result(tmp_path/"map-title.sqlite", result)
    product.analysis.open_recording(path)
    product.analysis.set_frame(1)
    title = tr('Local map · WGS84')
    assert product.analysis.map.plotItem.titleLabel.text == title
    product.analysis.truth_check.setEnabled(True)
    before = repr(product.analysis.frame(1))
    for checked in (True, False, True):
        product.analysis.truth_check.setChecked(checked)
        assert product.analysis.map.plotItem.titleLabel.text == title
        assert repr(product.analysis.frame(1)) == before
