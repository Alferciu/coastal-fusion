"""User-visible scenario editing transactions, independent from fusion state."""
from copy import deepcopy

from PySide6 import QtCore, QtWidgets
import pytest

from coastal_fusion.config import ScenarioConfig, VesselConfig
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.scenario_editor import ScenarioEditor
from coastal_fusion.timed_movement_dialog import TimedMovementDialog


@pytest.fixture
def editor(qtbot):
    view = ScenarioEditor()
    view.set_presentation({"distance_unit": "m", "speed_unit": "m/s"})
    view.resize(650, 1000)
    qtbot.addWidget(view)
    view.show()
    qtbot.wait(20)
    yield view


def button(view, key):
    return next(widget for widget in view.findChildren(QtWidgets.QPushButton) if widget.text() == tr(key))




def test_seed_is_visible_and_never_redistributes_objects(editor, monkeypatch):
    before = editor.configuration
    monkeypatch.setattr("secrets.randbits", lambda count: 123456789)
    editor.generate_seed()
    assert editor.seed.isVisible() and editor.seed.value() == 123456789
    assert editor.configuration.origin_latitude == before.origin_latitude
    assert editor.configuration.vessels == before.vessels and editor.configuration.sensors == before.sensors
    assert editor.seed_status.text() and editor.configuration.seed == 123456789


def test_waypoint_columns_are_stable_with_or_without_rows_and_keep_precise_values(editor):
    assert editor.route_table.columnCount() == 4
    header = [editor.route_table.horizontalHeaderItem(i).text() for i in range(4)]
    editor.add_waypoint(1234.567890123, 987.654321098)
    assert [editor.route_table.horizontalHeaderItem(i).text() for i in range(4)] == header
    assert editor.route_table.item(0, 0).text() == "1"
    assert not editor.route_table.item(0, 0).flags() & QtCore.Qt.ItemFlag.ItemIsEditable
    assert editor.configuration.vessels[0].waypoints[0]["east"] == 1234.567890123
    editor.route_table.item(0, 3).setText("4")
    assert editor.configuration.vessels[0].waypoints[0]["speed"] == 4


def test_port_route_editor_explains_timed_programme_and_replacement_requires_choice(editor):
    config = ScenarioConfig()
    config.vessels[0].manoeuvres = [{"time": 3, "east_velocity": 1, "north_velocity": 2}]
    editor.set_configuration(config)
    assert editor._selected_vessel().manoeuvres
    assert editor.route_mode_info.text() == tr("Timed manoeuvres")
    assert editor.manoeuvre_table.rowCount() == len(config.vessels[0].manoeuvres)
    assert editor.manoeuvre_table.isVisible() is False  # Another tab is selected.
    before = editor.configuration.to_dict()
    assert not editor.begin_route_drawing(manoeuvre_policy="cancel")
    assert editor.configuration.to_dict() == before
    assert editor.begin_route_drawing(manoeuvre_policy="replace")
    editor.handle_map_click(500, 200)
    editor.handle_map_click(900, 300)
    assert editor.configuration.to_dict() == before
    assert editor.finish_route_drawing()
    assert not editor.configuration.vessels[0].manoeuvres
    assert len(editor.configuration.vessels[0].waypoints) == 2


def test_routes_inspect_programmed_waypoint_and_free_movement(editor):
    guided = VesselConfig(truth_id="guided", birth_time=5, manoeuvres=[
        {"time": 8, "east_velocity": 2, "north_velocity": 0}
    ])
    waypoint = VesselConfig(truth_id="waypoint", identity="224000002", route_end="repeat",
                            waypoints=[{"east": 100, "north": 200, "speed": 3.25}])
    free = VesselConfig(truth_id="free", identity="224000003", initial_state=[0, 0, 0, 3])
    config = ScenarioConfig(duration=20, vessels=[guided, waypoint, free], control_events=[
        {"action": "stop", "vessel_id": "guided", "time": 14},
        {"action": "course", "vessel_id": "guided", "time": 8, "heading_deg": 45, "speed": 4.5},
        {"action": "target", "vessel_id": "guided", "time": 9, "east": 21, "north": 73},
        {"action": "course", "vessel_id": "guided", "time": 21, "heading_deg": 270},
        {"action": "availability", "vessel_id": "guided", "time": 8, "kind": "ais", "available": False},
    ])
    editor.set_configuration(config)
    baseline = editor.configuration
    editor.show_page("Routes")
    editor.resize(440, 720)

    def row(index):
        return [editor.manoeuvre_table.item(index, col).text() for col in range(4)]

    assert editor.route_mode_info.text() == "Maniobras temporizadas"
    assert "Entra a los 5 s" in editor.route_initial_info.text()
    assert editor.manoeuvre_table.isVisible() and not editor.route_table.isVisible()
    assert row(0) == ["8", "Fijar velocidad y rumbo", "2.00", "90.0°"]
    assert row(1) == ["8", "Fijar rumbo", "4.50", "45.0°"]
    assert row(2) == ["9", "Ir al punto", "Auto", "—"]
    assert "E 21.00 m · N 73.00 m" in editor.manoeuvre_table.item(2, 1).toolTip()
    assert row(3) == ["14", tr("Stop"), "0.00", "—"]
    assert row(4) == ["21", "Fijar rumbo", "Mantener", "270.0°"]
    assert "después del final" in editor.manoeuvre_table.item(4, 1).toolTip()
    assert editor.manoeuvre_table.rowCount() == 5
    assert not editor.manoeuvre_table.item(0, 0).flags() & QtCore.Qt.ItemFlag.ItemIsEditable

    set_language("en_GB", persist=False)
    editor.set_presentation({"distance_unit": "m", "speed_unit": "kt"})
    assert editor.route_mode_info.text() == "Timed manoeuvres"
    assert row(4) == ["21", "Set course", "Keep", "270.0°"]
    assert editor.manoeuvre_table.horizontalHeaderItem(2).text() == "Speed (kt)"
    assert row(1)[2] == "8.75"

    editor.route_vessel.setCurrentIndex(1)
    assert editor.route_mode_info.text() == "Waypoint route"
    assert editor.route_table.isVisible() and not editor.manoeuvre_table.isVisible()
    assert editor.route_table.item(0, 3).data(QtCore.Qt.ItemDataRole.UserRole) == 3.25
    assert editor.route_end.currentData() == "repeat" and editor.route_end.isVisible()
    editor.route_vessel.setCurrentIndex(2)
    assert editor.route_mode_info.text() == "Free movement"
    assert editor.route_initial_info.text() == "Initial motion · 5.83 kt · course 0.0°"
    assert not any(widget.isVisible() for widget in (editor.manoeuvre_table, editor.route_table, editor.route_end))
    assert editor.configuration == baseline and not editor.is_modified


def test_waypoint_edit_and_history_keep_guided_commands(editor, scenario_library):
    config = ScenarioConfig()
    config.control_events = [{"action": "course", "vessel_id": config.vessels[0].truth_id,
                              "time": 18, "heading_deg": 90}]
    editor.catalog = scenario_library
    editor.set_configuration(config)
    editor.show_page("Routes")
    assert editor.route_mode_info.text() == tr("Timed manoeuvres")
    assert editor.add_waypoint(100, 200) is not False
    assert editor.route_mode_info.text() == tr("Waypoints and timed manoeuvres")
    assert editor.manoeuvre_table.isVisible() and editor.route_table.isVisible()
    assert editor.configuration.control_events == config.control_events
    assert editor.undo() and not editor.configuration.vessels[0].waypoints
    assert editor.configuration.control_events == config.control_events
    assert editor.redo() and editor.configuration.vessels[0].waypoints
    destination = scenario_library.own_dir / "guided-waypoint.json"
    editor.save_scenario(destination)
    reopened = editor.open_scenario(destination)
    assert reopened.control_events == config.control_events
    assert reopened.vessels[0].waypoints == editor.configuration.vessels[0].waypoints


def _submit_manoeuvre(operation, setup, *, cancel=False):
    errors = []

    def finish_form():
        dialog = QtWidgets.QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, TimedMovementDialog)
            setup(dialog)
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()
            return
        dialog.reject() if cancel else dialog.accept()

    QtCore.QTimer.singleShot(0, finish_form)
    result = operation()
    if errors:
        raise errors[0]
    return result


def _select_manoeuvre_time(editor, time):
    row = next(row for row in range(editor.manoeuvre_table.rowCount())
               if editor.manoeuvre_table.item(row, 0).text() == f"{time:g}")
    editor.manoeuvre_table.setCurrentCell(row, 0)


def test_routes_author_all_motion_types_then_edit_remove_undo_and_save(editor, scenario_library):
    config = ScenarioConfig()
    target_id = config.vessels[0].truth_id
    config.vessels.append(VesselConfig(truth_id="other", identity="224000002"))
    independent = [
        {"action": "visibility", "vessel_id": target_id, "time": 8, "visible": False},
        {"action": "course", "vessel_id": "other", "time": 10, "heading_deg": 20},
    ]
    config.control_events = deepcopy(independent)
    editor.catalog = scenario_library
    editor.set_configuration(config)
    editor.show_page("Routes")
    assert editor.manoeuvre_add.isEnabled()

    def course(dialog):
        assert dialog.action.currentData() == "course"
        dialog.time.setValue(12.125)
        dialog.heading.setValue(87)

    def target(dialog):
        dialog.action.setCurrentIndex(dialog.action.findData("target"))
        dialog.time.setValue(13)
        dialog.east.setValue(350.25)
        dialog.north.setValue(-60)
        dialog.keep_speed.setChecked(False)
        dialog.speed.setValue(2.4)
        dialog.stop_on_arrival.setChecked(False)

    def stop(dialog):
        dialog.action.setCurrentIndex(dialog.action.findData("stop"))
        dialog.time.setValue(14)

    def direct(dialog):
        dialog.action.setCurrentIndex(dialog.action.findData("velocity"))
        dialog.time.setValue(3)
        dialog.speed.setValue(4)
        dialog.heading.setValue(180)

    assert _submit_manoeuvre(editor.add_manoeuvre, course)
    assert _submit_manoeuvre(editor.add_manoeuvre, target)
    assert _submit_manoeuvre(editor.add_manoeuvre, stop)
    assert _submit_manoeuvre(editor.add_manoeuvre, direct)
    snapshot = editor.configuration
    assert snapshot.control_events == independent + [
        {"action": "course", "vessel_id": target_id, "time": 12.125, "heading_deg": 87},
        {"action": "target", "vessel_id": target_id, "time": 13, "east": 350.25, "north": -60,
         "speed": 2.4, "stop_on_arrival": False},
        {"action": "stop", "vessel_id": target_id, "time": 14},
    ]
    assert snapshot.vessels[0].manoeuvres[0]["north_velocity"] == pytest.approx(-4)
    assert snapshot.vessels[0].manoeuvres[0]["east_velocity"] == pytest.approx(0)
    assert editor.manoeuvre_table.rowCount() == 4 and editor.undo_stack.count() == 4
    assert [editor.manoeuvre_table.item(row, 0).text() for row in range(4)] == ["3", "12.125", "13", "14"]

    def move_course(dialog):
        assert dialog.action.currentData() == "course" and not dialog.action.isEnabled()
        dialog.time.setValue(9)
        dialog.keep_speed.setChecked(False)
        dialog.speed.setValue(7)

    _select_manoeuvre_time(editor, 12.125)
    assert editor.manoeuvre_edit.isEnabled() and editor.manoeuvre_remove.isEnabled()
    assert _submit_manoeuvre(editor.edit_manoeuvre, move_course, cancel=True) is False
    assert editor.configuration == snapshot and editor.undo_stack.count() == 4
    assert _submit_manoeuvre(editor.edit_manoeuvre, move_course)
    assert editor.manoeuvre_table.item(editor.manoeuvre_table.currentRow(), 0).text() == "9"
    edited = editor.configuration
    assert edited.control_events[2]["speed"] == 7
    assert edited.control_events[:2] == independent
    assert editor.undo() and editor.configuration == snapshot
    assert editor.redo() and editor.configuration == edited
    _select_manoeuvre_time(editor, 13)
    assert editor.remove_manoeuvre()
    assert editor.configuration.control_events == edited.control_events[:3] + edited.control_events[4:]
    assert editor.undo() and editor.configuration == edited

    path = scenario_library.own_dir / "timed-editor.json"
    editor.save_scenario(path)
    assert editor.open_scenario(path) == edited and not editor.is_modified


def test_timed_edit_preserves_exact_unedited_values_and_runtime_lock(editor):
    config = ScenarioConfig()
    initially = {"east_velocity": 2.123456789123456, "north_velocity": -6.123456789123456,
                 "time": 10.123456789123456, "note": "from file"}
    config.vessels[0].manoeuvres.append(initially)
    config.control_events = [
        {"vessel_id": config.vessels[0].truth_id, "action": "course", "time": 14.123456789123456,
         "heading_deg": -78.123456789123456, "speed": 2.065432198765432, "note": {"source": "file"}},
    ]
    editor.set_configuration(config)
    editor.set_presentation({"distance_unit": "NM", "speed_unit": "kt"})
    editor.show_page("Routes")
    original = editor.configuration
    editor.manoeuvre_table.setCurrentCell(0, 0)
    assert _submit_manoeuvre(editor.edit_manoeuvre, lambda form: form.time.setValue(15))
    assert editor.configuration.vessels[0].manoeuvres == [{**initially, "time": 15}]
    editor.manoeuvre_table.setCurrentCell(0, 0)
    assert _submit_manoeuvre(editor.edit_manoeuvre, lambda form: form.time.setValue(16))
    assert editor.configuration.control_events == [{**original.control_events[0], "time": 16}]
    saved = editor.configuration

    for state in ("running", "paused"):
        editor.set_execution_state(state)
        assert not any(action.isEnabled() for action in (editor.manoeuvre_add, editor.manoeuvre_edit, editor.manoeuvre_remove))
        assert not editor.add_manoeuvre() and not editor.edit_manoeuvre() and not editor.remove_manoeuvre()
        assert editor.configuration == saved
    editor.set_execution_state("prepared")
    assert editor.manoeuvre_add.isEnabled()


def test_waypoint_vessel_offers_guided_commands_and_disables_direct_velocity(editor):
    config = ScenarioConfig()
    config.vessels[0].waypoints = [{"east": 100, "north": 200, "speed": 5}]
    editor.set_configuration(config)
    editor.show_page("Routes")

    def add_guided(dialog):
        index = dialog.action.findData("velocity")
        assert not dialog.action.model().item(index).isEnabled()
        dialog.time.setValue(17)
        dialog.heading.setValue(75)

    assert _submit_manoeuvre(editor.add_manoeuvre, add_guided)
    assert editor.configuration.vessels[0].waypoints == config.vessels[0].waypoints
    assert editor.configuration.control_events[0]["heading_deg"] == 75
    assert editor.route_mode_info.text() == tr("Waypoints and timed manoeuvres")


def test_visible_route_tool_uses_confirm_cancel_and_can_continue_existing_route(editor, qtbot):
    editor.add_waypoint(100, 200)
    before = deepcopy(editor.configuration.vessels[0].waypoints)
    editor.tabs.setCurrentIndex(3)
    assert editor.route_operation.currentData() == "replace"
    editor.route_operation.setCurrentIndex(editor.route_operation.findData("continue"))
    qtbot.mouseClick(button(editor, "Draw route"), QtCore.Qt.MouseButton.LeftButton)
    editor.handle_map_click(500, 200)
    editor.handle_map_click(800, 200)
    assert editor.configuration.vessels[0].waypoints == before
    editor.handle_route_cursor(1000, 200)
    assert editor._route_draft["cursor"] == (1000.0, 200.0)
    assert editor.finish_route_drawing()
    assert len(editor.configuration.vessels[0].waypoints) == 3
    saved = editor.configuration.to_dict()
    editor.begin_route_drawing(operation="replace")
    editor.handle_map_click(10, 20)
    editor.cancel_drawing()
    assert editor.configuration.to_dict() == saved


def test_freehand_slider_previews_counts_without_destructive_commit(editor):
    before = editor.configuration.to_dict()
    editor.request_freehand_route()
    editor.handle_freehand_route([(0, 0), (10, .1), (30, 0), (50, 0), (50, 50)])
    assert editor.route_tolerance_slider.minimum() == 0
    assert not editor.route_tolerance.isVisible()
    assert "5" in editor.route_simplification_info.text()
    editor.route_tolerance_slider.setValue(0)
    assert len(editor._route_preview["points"]) == 5
    assert editor.configuration.to_dict() == before
    editor.cancel_route_preview()
    assert editor.configuration.to_dict() == before






def test_selecting_a_sensor_preserves_explicit_route_tool_and_page(editor):
    modes = []
    editor.map_mode_requested.connect(modes.append)
    editor.tabs.setCurrentIndex(3)
    editor.request_freehand_route()
    assert modes[-1] == "route_freehand"
    editor.select_object("sensor", editor.configuration.sensors[0].source_id)
    assert modes[-1] == "route_freehand" and editor._pending_action[0] == "freehand_route"
    assert editor.tabs.currentIndex() == editor.page_index("Routes")


def test_personal_profile_folder_and_refresh_do_not_modify_existing_sensors(editor, tmp_path):
    import json
    from coastal_fusion.profiles import profile_directory
    before = editor.configuration.to_dict()
    editor.reload_sensor_profiles(tmp_path)
    assert not editor._profiles
    data = json.loads((profile_directory()/"garmin_gmr18_xhd3.json").read_text())
    data["id"], data["model"] = "personal-radar", "Personal radar example"
    path = tmp_path/"personal.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not editor.reload_sensor_profiles()
    assert len(editor._profiles) == 1
    editor.sensor_profile.setCurrentIndex(editor.sensor_profile.findData("personal-radar"))
    assert f"{tmp_path.name}\\personal.json" in editor.sensor_profile_info.toPlainText()
    assert str(path) not in editor.sensor_profile_info.toPlainText()
    assert tr("Personal profile") in editor.sensor_profile_info.toPlainText()
    assert editor.configuration.to_dict() == before
