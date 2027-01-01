"""Current desktop workflows, with real local services where they matter."""
from copy import deepcopy
import sqlite3

import pytest
from PySide6 import QtCore

from coastal_fusion.config import ScenarioConfig
from coastal_fusion.desktop_controls import default_presentation, load_presentation, save_presentation
from coastal_fusion.domain import MetricPoint, Snapshot
from coastal_fusion.geometry import enu_to_wgs84
from coastal_fusion.geographic_formats import geographic_to_enu
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.recording import RecordingReader
from tests.recording_factory import write_current_recording


@pytest.fixture
def window(qtbot, tmp_path):
    widget = ProductWindow(recording_directory=tmp_path/'recordings', reception_port=0)
    qtbot.addWidget(widget)
    widget.timer.stop()
    widget.show()
    return widget


def small_configuration(duration=1.):
    config = ScenarioConfig(duration=duration, fusion_period=.25, truth_step=.25, interactive=True)
    config.tracking.confirmation_hits = 1
    config.tracking.timeout = .5
    for source in config.sensors:
        source.period, source.offset = .25, 0.
    return config


def set_scenario(window, config):
    window.editor.set_configuration(config)
    window._editor_changed(config)


def wait_for_completion(qtbot, window):
    qtbot.waitUntil(lambda: window.simulator.state not in {'running','paused'}, timeout=12000)
    if window.receiver.test_mode:
        qtbot.waitUntil(lambda: window.receiver.recording_path is None, timeout=12000)
    window.refresh()
    assert not window.simulator.error


def test_empty_map_starts_in_normal_mode_without_technical_clock_choice(window):
    assert not window.test_mode.isChecked()
    assert not window.editor.configuration.sensors
    assert not window.editor.configuration.vessels
    assert not hasattr(window, 'clock_mode')
    assert not hasattr(window.analysis, 'execution_selector')
    assert not window.sim_rate.isEnabled()
    assert window.sim_rate.currentData() == 1


def test_empty_draft_cannot_start_but_can_be_edited(window):
    window.guard(window.start_simulator)
    assert not window.editor.origin_confirmed
    assert not window.start_sim_button.isEnabled()
    window.editor.confirm_origin(37.58, -.983)
    window.guard(window.start_simulator)
    assert 'source' in window._last_error
    assert window.simulator is None
    assert window.editor.isEnabled()


def test_mode_change_cannot_split_an_active_capture(window):
    window.activate_reception()
    original = window.receiver.recording_path
    window.test_mode.setChecked(True)
    assert not window.test_mode.isChecked()
    assert window.receiver.recording_path == original
    assert window.receiver.is_active


def test_normal_capture_spans_simulator_stops_and_closes_at_reception_stop(window, qtbot):
    set_scenario(window, small_configuration())
    window.activate_reception()
    recording = window.receiver.recording_path
    window.start_simulator()
    wait_for_completion(qtbot, window)
    assert window.receiver.is_active
    assert window.receiver.recording_path == recording
    window.start_simulator()
    wait_for_completion(qtbot, window)
    assert window.receiver.recording_path == recording
    window.stop_reception()
    with RecordingReader(recording) as reader:
        before = reader.snapshot_count, reader.report_count
    qtbot.wait(150)
    window.refresh()
    with RecordingReader(recording) as reader:
        assert (reader.snapshot_count, reader.report_count) == before
        assert reader.metadata['recording_mode'] == 'normal'
    assert not window.receiver.is_active
    assert window.receiver.last_recording_path == recording


def test_test_mode_separates_files_and_retains_trace_numbers(window, qtbot):
    set_scenario(window, small_configuration())
    window.test_mode.setChecked(True)
    window.activate_reception()
    assert window.receiver.recording_path is None
    paths, identifiers = [], []
    for rate in (1, 10):
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(rate))
        window.start_simulator()
        wait_for_completion(qtbot, window)
        path = window.receiver.last_recording_path
        paths.append(path)
        with RecordingReader(path) as reader:
            identifiers.append({track.number for index in range(reader.snapshot_count)
                                for track in reader.snapshot(index).tracks})
            assert reader.metadata['recording_mode'] == 'test'
            assert reader.snapshot(0).time == 0
        assert window.receiver.is_active
        assert window.receiver.recording_path is None
    assert paths[0] != paths[1]
    assert identifiers == [{'TR001'}, {'TR002'}]
    window.analysis.open_recording(paths[-1])
    assert not hasattr(window.analysis, 'execution_selector')
    window.analysis.set_frame(window.analysis.frame_count-1)
    assert window.analysis.frame(window.analysis.index).tracks == ()


def test_detaching_reparents_the_same_workspaces_without_stopping_services(window, qtbot, tmp_path):
    set_scenario(window, small_configuration(30))
    frame = Snapshot(0., (), (), MetricPoint(0., None, None, None, None, None, 0, 0), 0.)
    path = write_current_recording(tmp_path/'map.sqlite', window.editor.configuration, [frame])
    window.test_mode.setChecked(True)
    window.activate_reception()
    window.start_simulator()
    service, receiver = window.simulator, window.receiver
    analysis = window.analysis
    for index, page, content in ((1, window.simulation_page, window.sim_map),
                                 (2, analysis, analysis.welcome), (2, analysis, None)):
        if content is None:
            window.spaces.setCurrentIndex(2)
            analysis.open_recording(path)
            qtbot.waitUntil(lambda: analysis.loading is None)
            assert analysis.recording.ready and analysis.recording_source.path == path
            analysis._add('map')
            current_map = analysis.recording.map_page
            content = current_map.canvas
            qtbot.waitUntil(lambda: not current_map.loading and content.scene is not None)
            assert analysis.stack.currentWidget() is current_map
        window.workspace_windows.detach(index)
        host = window.workspace_windows.windows[index]
        assert host.centralWidget() is page
        assert page.isVisible()
        assert content.isVisible() and page.isAncestorOf(content)
        assert window.spaces.currentIndex() == 0
        host.close()
        qtbot.waitUntil(lambda: index not in window.workspace_windows.windows)
        assert window.spaces.widget(index) is page
        assert page.isAncestorOf(content)
        assert window.simulator is service and window.receiver is receiver
        assert service.running and receiver.is_active


def test_storage_check_identifies_the_selected_recording_even_with_a_private_wal_copy(window, tmp_path):
    from coastal_fusion.storage_verification import _recording_ready

    frame = Snapshot(0., (), (), MetricPoint(0., None, None, None, None, None, 0, 0), 0.)
    path = write_current_recording(tmp_path/'archived.sqlite', small_configuration(), [frame])
    db = sqlite3.connect(path)
    try:
        assert db.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        db.execute('SELECT name FROM sqlite_master').fetchall()
        assert path.with_name(path.name + '-wal').exists()
        pane = window.analysis
        pane.open_recording(path)
        assert _recording_ready(pane, path)
        private = pane.reader.path
        assert private != path and not _recording_ready(pane, private)
        assert pane.frame_count == 1 and pane.frame(0).time == 0.
        pane.close_recording()
        assert not private.exists() and path.is_file()
    finally:
        db.close()


def test_runtime_creation_is_deferred_and_cannot_change_the_simulated_world(window, qtbot):
    set_scenario(window, small_configuration(30))
    window.test_mode.setChecked(True)
    window.activate_reception()
    window.start_simulator()
    window.spaces.setCurrentIndex(0)
    window.create_vessel_form()
    assert window._vessel_dialog is None
    before = window.simulator.configuration.to_dict()
    window.spaces.setCurrentIndex(1)
    window.create_vessel_form()
    assert window._vessel_dialog is None
    assert window.simulator.configuration.to_dict() == before
    window.spaces.setCurrentIndex(0)
    assert window.spaces.currentIndex() == 0


def test_console_creation_without_local_simulator_has_clear_explanation(window):
    window.spaces.setCurrentIndex(0)
    window.create_vessel_form()
    assert window._vessel_dialog is None
    assert window.statusBar().currentMessage()


def test_changing_display_units_keeps_coordinate_format_and_physical_positions(window):
    config = small_configuration()
    set_scenario(window, config)
    before = deepcopy(window.editor.configuration.to_dict())
    for unit in ('m','km','NM','m'):
        preferences = {**window.preferences,'distance_unit':unit,'coordinate_format':'WGS84'}
        window.apply_preferences(preferences)
        assert window.preferences['coordinate_format'] == 'WGS84'
    assert window.editor.configuration.to_dict() == before


def test_pan_and_zoom_do_not_relocate_objects(window):
    config = small_configuration()
    set_scenario(window, config)
    before = deepcopy(window.editor.configuration.to_dict())
    for latitude, longitude in ((37.59,-.98),(43.48,-8.25),(38.70,-9.14)):
        east,north = geographic_to_enu(latitude,longitude,window.sim_map._origin())
        window.sim_map.setRange(xRange=(east-3000,east+3000), yRange=(north-2000,north+2000), padding=0)
        restored = enu_to_wgs84(east,north,*window.sim_map._origin())
        assert restored[:2] == pytest.approx((latitude,longitude),abs=1e-8)
    assert window.editor.configuration.to_dict() == before


def test_ordinary_preferences_have_one_current_format_and_fixed_technical_values():
    values = default_presentation()
    values.update(distance_unit='km', coordinate_format='UTM', vector_seconds=1200, eoir_history_count=999)
    save_presentation(values)
    restored = load_presentation()
    assert restored['distance_unit'] == 'km'
    assert restored['coordinate_format'] == 'UTM'
    assert restored['vector_seconds'] == 60
    assert restored['eoir_history_count'] == 5


def test_current_map_has_no_online_tile_worker(window):
    for widget in (window.console_map, window.sim_map, window.analysis.map):
        assert not hasattr(widget, '_tile_loader')
        assert not hasattr(widget, '_tile_timer')
        assert widget.effective_geographic_provider == 'iberia'
