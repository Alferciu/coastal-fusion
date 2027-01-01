"""Production Qt shell tools use the same editor and independent local services."""
from copy import deepcopy
import json

from PySide6 import QtCore, QtGui, QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.i18n import tr
from coastal_fusion.product_window import ProductWindow
from tests.scientific_cases import load_case


@pytest.fixture
def product(qtbot, tmp_path):
    window = ProductWindow(recording_directory=tmp_path/"recordings", reception_port=0)
    qtbot.addWidget(window)
    window.resize(1400, 950)
    config = ScenarioConfig()
    window.editor.set_configuration(config)
    window._editor_changed(config)
    window.sim_map.setRange(xRange=(-500, 2500), yRange=(-500, 2000), padding=0)
    window.show()
    qtbot.wait(40)
    yield window
    window.close()
    qtbot.wait(20)


def pixel(map_widget, east, north):
    return map_widget.mapFromScene(map_widget.getViewBox().mapViewToScene(QtCore.QPointF(east, north)))


def start_paused_session(product, qtbot, *, wait_for_reports=False):
    config = ScenarioConfig(duration=120, fusion_period=1, truth_step=1)
    config.vessels.append(VesselConfig(truth_id="second-private-id", identity="999000002", initial_state=[1800, 2, 300, 1]))
    for sensor in config.sensors:
        sensor.period, sensor.offset = 1, 0
    product.editor.set_configuration(config)
    product._editor_changed(config)
    product.test_mode.setChecked(True)
    product.sim_rate.setCurrentIndex(product.sim_rate.findData(10))
    product.activate_reception()
    product.start_simulator()
    if wait_for_reports:
        qtbot.waitUntil(lambda: product.receiver.latest_snapshot is not None and product.receiver.latest_snapshot.time >= 2
                        and any(record.received_at is not None for record in product.receiver.view_result().reports),
                        timeout=10000)
    product.pause_simulator()
    qtbot.waitUntil(lambda: product.simulator.paused, timeout=5000)
    product.refresh()
    return config


def test_idle_form_map_click_creates_one_visible_simulated_vessel_without_filter_trace(product, qtbot):
    product.spaces.setCurrentIndex(1)
    before = product.editor.configuration
    product.create_vessel_form()
    form = product._vessel_dialog
    form.identity.setText("999123456")
    form.display_name.setText("Harbour tender")
    form.speed.setValue(0)
    qtbot.mouseClick(form.pick_button, QtCore.Qt.MouseButton.LeftButton)
    assert form.awaiting_position and product.sim_map.interaction_mode == "place_vessel_form"
    qtbot.wait(20)
    qtbot.mouseClick(product.sim_map.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pixel(product.sim_map, 1400, 800))
    qtbot.waitUntil(lambda: product._vessel_dialog is None, timeout=1000)
    after = product.editor.configuration
    assert len(after.vessels) == len(before.vessels)+1
    created = next(v for v in after.vessels if v.identity == "999123456")
    assert created.display_name == "Harbour tender" and created.initial_state[0] == pytest.approx(1400, abs=10)
    assert ("vessel", created.truth_id) in [hit for _, hit in product.sim_map._hits]
    assert product.sim_map.snapshot is None and product.receiver.latest_snapshot is None
    assert product.spaces.currentIndex() == 1


def test_f5_opens_the_creation_form_and_escape_restores_neutral_map(product, qtbot):
    action = next(action for action in product.findChildren(QtGui.QAction) if action.shortcut().toString() == "F5")
    before = product.editor.configuration.to_dict()
    action.trigger()
    assert product.spaces.currentIndex() == 0 and product.sim_map.interaction_mode == "select"
    assert product._vessel_dialog is None
    assert not action.isVisible()
    product.spaces.setCurrentIndex(1)
    action.trigger()
    assert product.spaces.currentIndex() == 1
    form = product._vessel_dialog
    assert form is not None and form.isVisible()
    form.pick_button.click()
    assert form.awaiting_position and product.sim_map.interaction_mode == "place_vessel_form"
    qtbot.keyClick(product.sim_map, QtCore.Qt.Key.Key_Escape)
    assert product._vessel_dialog is None
    assert product.sim_map.interaction_mode == "select"
    assert product.sim_map.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    assert product.editor.configuration.to_dict() == before


def test_form_creation_after_stop_survives_the_next_timer_refresh(product, qtbot):
    start_paused_session(product, qtbot)
    product.stop_simulator()
    before = len(product.editor.configuration.vessels)
    product.spaces.setCurrentIndex(1)
    product.create_vessel_form()
    form = product._vessel_dialog
    form.identity.setText("999123987")
    form.speed.setValue(0)
    qtbot.mouseClick(form.pick_button, QtCore.Qt.MouseButton.LeftButton)
    qtbot.wait(20)
    qtbot.mouseClick(product.sim_map.viewport(), QtCore.Qt.MouseButton.LeftButton,
                    pos=pixel(product.sim_map, 1400, 800))
    qtbot.waitUntil(lambda: product._vessel_dialog is None, timeout=1000)
    qtbot.wait(350)
    product.refresh()
    created = next(v for v in product.editor.configuration.vessels if v.identity == "999123987")
    assert len(product.sim_map.configuration.vessels) == before+1
    assert ("vessel", created.truth_id) in [hit for _, hit in product.sim_map._hits]
    assert product.receiver.is_active


def test_duplicate_mmsi_is_rejected_before_map_placement_and_submission(product, qtbot):
    product.spaces.setCurrentIndex(1)
    before = product.editor.configuration.to_dict()
    product.create_vessel_form()
    form = product._vessel_dialog
    form.identity.setText(product.editor.configuration.vessels[0].identity)
    qtbot.mouseClick(form.pick_button, QtCore.Qt.MouseButton.LeftButton)
    assert not form.awaiting_position and form.isVisible() and form.error_label.text()
    assert product.sim_map.interaction_mode == "select"
    qtbot.mouseClick(form.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok), QtCore.Qt.MouseButton.LeftButton)
    assert product._vessel_dialog is form and form.error_label.text()
    assert product.editor.configuration.to_dict() == before and product.receiver.latest_snapshot is None


def test_aliases_and_custom_names_match_across_editor_and_maps(product):
    config = load_case('04_multiple_vessels.json')
    config.vessels = config.vessels[:2]
    config.vessels[0].display_name = "Copy"
    product.editor.set_configuration(config)
    product._editor_changed(config)
    first = config.vessels[0]
    for map_widget in (product.sim_map, product.console_map, product.analysis.map):
        assert map_widget.display_vessel_identifier(first.truth_id) == "Copy"
    assert product.editor.vessel_list.item(0).text().startswith("Copy")
    product.editor.vessel_name.setText("New name")
    product.editor._vessel_changed()
    assert product.editor.vessel_list.item(0).text().startswith('New name')
    assert product.sim_map.display_vessel_identifier(first.truth_id) == 'New name'
    assert product.sim_map.display_track_identifier("TR007") == "TR007"
    assert [v.truth_id for v in product.editor.configuration.vessels] == [v.truth_id for v in config.vessels]


def test_simulator_places_editor_and_map_in_the_same_splitter(product):
    splitter = product.editor.parentWidget()
    assert isinstance(splitter, QtWidgets.QSplitter)
    assert splitter.count() == 2
    assert splitter.widget(0) is product.editor
    assert splitter.widget(1) is product.sim_map


def test_active_scenario_load_and_initial_objects_are_guarded(product, qtbot, tmp_path):
    start_paused_session(product, qtbot)
    before = product.editor.configuration.to_dict()
    path = tmp_path/'current-input.json'
    product.editor.configuration.save(path)
    with pytest.raises(ValueError, match="Stop the simulator"):
        product.open_scenario(path)
    assert not hasattr(product, 'random_scenario') and not hasattr(product, 'harbour_scenario')
    product.editor.add_vessel()
    product.editor.apply_group_translation([("vessel", product.editor.configuration.vessels[0].truth_id)], 100, 100)
    assert product.editor.configuration.to_dict() == before
    assert not product.editor._editing_enabled and not product.sim_map._editing_enabled
    assert not product.advanced._editing_enabled
    product.stop_simulator()
    assert product.editor._editing_enabled and product.sim_map._editing_enabled
    # Stop immediately restores the initial scenario while reception continues.
    product.editor.select_object("sensor", product.editor.configuration.sensors[1].source_id)
    assert product.sim_map._editing_enabled
    assert product.sim_map._presentation_time == 0


def test_pending_advanced_json_locks_editor_and_start_without_changing_applied_data(product):
    product.activate_reception()
    before = product.editor.configuration.to_dict()
    draft = deepcopy(before)
    draft["duration"] = before["duration"]+1
    product.advanced.json_editor.setPlainText(json.dumps(draft))
    assert product.advanced.has_pending_json
    assert not product.editor._editing_enabled and not product.sim_map._editing_enabled
    product.editor.add_vessel()
    assert product.editor.configuration.to_dict() == before
    with pytest.raises(ValueError, match="advanced JSON draft"):
        product.start_simulator()
    assert product.simulator is None
    product.advanced.discard_pending_json()
    product.refresh()
    assert not product.advanced.has_pending_json and product.editor._editing_enabled
    assert product.editor.configuration.to_dict() == before


def test_selected_report_properties_survive_a_new_real_tcp_fusion_snapshot(product, qtbot):
    start_paused_session(product, qtbot, wait_for_reports=True)
    result = product.receiver.view_result()
    report = next(record for record in result.reports if record.received_at is not None)
    product.spaces.setCurrentIndex(0)
    product.console_map.choose_object("report", report.report_id)
    inspector = product.properties
    qtbot.waitUntil(lambda: not inspector.report_detail.isHidden(), timeout=2000)
    assert product.selected_report_id == report.report_id
    assert inspector.token == ('report', report.report_id)
    assert inspector.report_detail.raw_message == report.message_text
    previous_time = product.receiver.latest_snapshot.time
    product.pause_simulator()  # Continue through the same production control.
    qtbot.waitUntil(lambda: product.receiver.latest_snapshot.time > previous_time+1, timeout=5000)
    product.pause_simulator()
    product.refresh()
    assert product.selected_report_id == report.report_id
    assert inspector.token == ('report', report.report_id)
    assert inspector.report_detail.raw_message == report.message_text
    product._select_track(product.receiver.latest_snapshot.tracks[0].number)
    assert product.selected_report_id is None
