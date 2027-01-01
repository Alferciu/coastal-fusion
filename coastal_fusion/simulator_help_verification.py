"""Verify the integrated help and prepared movement in the packaged desktop."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from . import __version__, i18n
from .analysis_reference_verification import _isolated_window
from .config import ScenarioConfig
from .help_dialog import HelpDialog, _SECTIONS
from .project_paths import data_root
from .scenario_catalog import ScenarioCatalog


def _require(condition, explanation):
    if not condition:
        raise AssertionError(explanation)


def _capture(widget, path):
    QtWidgets.QApplication.processEvents()
    _require(widget.grab().save(str(path)), f"Could not save {path.name}.")


def _inspect_help(window, output):
    result = {}
    dialog = HelpDialog(window)
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    try:
        for locale in ("es_ES", "en_GB"):
            i18n.set_language(locale, persist=False)
            dialog.resize(700, 560)
            dialog.show()
            QtWidgets.QApplication.processEvents()
            browser = dialog.browser
            doc = browser.document()
            links, glyphs, icon_placements = set(), set(), 0
            block = doc.begin()
            while block.isValid():
                iterator = block.begin()
                while not iterator.atEnd():
                    fmt = iterator.fragment().charFormat()
                    if fmt.isAnchor() and fmt.anchorHref().startswith("#"):
                        links.add(fmt.anchorHref()[1:])
                    if fmt.isImageFormat():
                        glyphs.add(fmt.toImageFormat().name())
                        icon_placements += 1
                    iterator += 1
                block = block.next()
            _require(links == {s[0] for s in _SECTIONS} and len(glyphs) == len(links)
                     and icon_placements == 2 * len(links),
                     "Each linked section needs its icon in the index and in its heading.")
            _require(browser.horizontalScrollBar().maximum() == 0, "The help overflows horizontally at a narrow width.")
            for name in glyphs:
                resource = doc.resource(QtGui.QTextDocument.ResourceType.ImageResource, QtCore.QUrl(name))
                _require(resource is not None and not resource.isNull(), f"The help icon {name} did not render.")
            text = doc.toPlainText()
            cursor = doc.find("--statistics-only")
            _require(not cursor.isNull(), "The batch command is missing.")
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.EndOfBlock, QtGui.QTextCursor.MoveMode.KeepAnchor)
            command = cursor.selectedText()
            _require("--group-wait 0.52 --cycles 1 2 5 10" in command
                     and "--keep-sqlite 41:baseline" in command
                     and "--output" in command and "evaluation\\evaluate.py" in text,
                     "The batch example changed or is no longer copyable as one command.")
            browser.verticalScrollBar().setValue(0)
            if locale == "es_ES":
                _capture(dialog, output / "Ayuda-indice.png")
            nav_positions = set()
            for section in sorted(links):
                browser.scrollToAnchor(section)
                QtWidgets.QApplication.processEvents()
                nav_positions.add(browser.verticalScrollBar().value())
            _require(len(nav_positions) >= 8, "The help index does not reach its section headings.")
            result[locale] = {"sections": sorted(links), "icons": len(glyphs), "icon_placements": icon_placements,
                              "navigable_positions": len(nav_positions),
                              "command": command, "horizontal_scrollbar": browser.horizontalScrollBar().maximum()}
            dialog.resize(900, 690)
            browser.setTextCursor(cursor)
            browser.ensureCursorVisible()
            _capture(dialog, output / f"Ayuda-lotes-{locale[:2]}.png")
    finally:
        dialog.close()
        QtWidgets.QApplication.processEvents()
    return result


def _choose_route(window, name):
    editor = window.editor
    editor.show_page("Routes")
    index = editor.route_vessel.findData(name)
    _require(index >= 0, f"The route selector omitted {name}.")
    editor.route_vessel.setCurrentIndex(index)
    editor.route_visibility.setCurrentIndex(editor.route_visibility.findData("selected"))
    QtTest.QTest.qWait(70)
    return editor


def _edit_timed_command(button, *, time, heading, output=None, add=False):
    errors = []

    def fill_dialog():
        dialog = QtWidgets.QApplication.activeModalWidget()
        try:
            _require(dialog is not None and dialog.objectName() == "timedMovementDialog",
                     "Routes did not open the timed manoeuvre form.")
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            _require(buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).text() == "Aplicar",
                     "The manoeuvre form did not localise its apply button.")
            if add:
                dialog.action.setCurrentIndex(dialog.action.findData("course"))
            dialog.time.setValue(time)
            dialog.heading.setValue(heading)
            dialog.keep_speed.setChecked(True)
            if output is not None:
                _capture(dialog, output)
            dialog.accept()
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    _require(button.isEnabled(), "A timed manoeuvre action is disabled while editing.")
    QtCore.QTimer.singleShot(100, fill_dialog)
    button.click()
    if errors:
        raise errors[0]


def _check_timed_authoring(window, output):
    editor = window.editor
    vessel = editor.get_configuration().vessels[0]
    original = editor.get_configuration().to_scenario_dict()
    _edit_timed_command(editor.manoeuvre_add, time=17.5, heading=95.0,
                        output=output / "Configurar-maniobra.png", add=True)
    programmed = editor.get_configuration()
    original_event, = programmed.control_events
    _require(original_event["action"] == "course" and original_event["vessel_id"] == vessel.truth_id
             and original_event["time"] == 17.5 and original_event["heading_deg"] == 95.0
             and "speed" not in original_event,
             "The form did not add the requested course change while keeping the speed.")
    _require(editor.manoeuvre_table.rowCount() == 1 and window.sim_map.items_by_layer.get("nominal_routes"),
             "The newly authored command did not reach the table and map.")
    editor.manoeuvre_table.setCurrentCell(0, 0)
    _edit_timed_command(editor.manoeuvre_edit, time=18.25, heading=110.0)
    changed = editor.get_configuration().to_scenario_dict()
    edit, = changed["control_events"]
    _require(edit["time"] == 18.25 and edit["heading_deg"] == 110.0,
             "Editing a scheduled command did not preserve the requested time and course.")
    editor.undo_stack.undo()
    _require(editor.get_configuration().control_events == programmed.control_events,
             "Undo did not restore the programmed command.")
    editor.undo_stack.redo()
    _require(editor.get_configuration().to_scenario_dict() == changed,
             "Redo did not reproduce the programmed command.")
    saved = editor.catalog.ensure_directory("own") / "timed-roundtrip.json"
    editor.save_scenario(saved)
    editor.open_scenario(saved)
    _require(editor.get_configuration().to_scenario_dict() == changed,
             "The timed command was not preserved after saving and reopening.")
    editor = _choose_route(window, vessel.truth_id)
    editor.manoeuvre_table.setCurrentCell(0, 0)
    _require(editor.manoeuvre_remove.isEnabled(), "The selected command cannot be removed.")
    editor.manoeuvre_remove.click()
    _require(editor.get_configuration().to_scenario_dict() == original and editor.manoeuvre_table.rowCount() == 0,
             "Removing the command did not restore free movement.")
    return {"added_at": original_event["time"], "edited_at": edit["time"], "course_deg": edit["heading_deg"],
            "uses_existing_control_event": True, "speed_preserved": True,
            "removed": True, "undo_redo_and_reopen": True}


def _check_routes(window, output, academic_paths, save_root):
    examples = data_root() / "scenarios/Examples"
    demonstration = examples / "cartagena_demonstration.json"
    window.open_scenario(demonstration)
    vessel = next(vessel for vessel in window.editor.get_configuration().vessels if len(vessel.waypoints) == 2)
    editor = _choose_route(window, vessel.truth_id)
    _require(editor.route_mode_info.text() == i18n.tr("Waypoint route") and editor.route_table.rowCount() == 2
             and editor.route_table.isVisible() and editor.route_end.currentData() == vessel.route_end,
             "The route editor did not show the stored waypoints and final action.")
    _require(bool(window.sim_map.items_by_layer.get("routes")), "The waypoint route is missing from the map.")
    _capture(window, output / "Ruta-por-puntos.png")
    editor.route_visibility.setCurrentIndex(editor.route_visibility.findData("none"))
    QtWidgets.QApplication.processEvents()
    _require(not window.sim_map.items_by_layer.get("routes"), "Hide routes did not hide the waypoint layer.")
    selected_ending = "continue" if vessel.route_end != "continue" else "stop"
    editor.route_end.setCurrentIndex(editor.route_end.findData(selected_ending))
    changed = editor.get_configuration()
    editor.undo_stack.undo()
    restored = next(item for item in editor.get_configuration().vessels if item.truth_id == vessel.truth_id)
    _require(restored.route_end == vessel.route_end, "Undo did not restore the existing route end.")
    editor.undo_stack.redo()
    _require(editor.get_configuration().to_scenario_dict() == changed.to_scenario_dict(),
             "Redo did not reproduce the intended waypoint edit.")
    editor.catalog = ScenarioCatalog(user_root=save_root)
    saved = editor.catalog.ensure_directory("own") / "route-roundtrip.json"
    editor.save_scenario(saved)
    editor.open_scenario(saved)
    _require(editor.get_configuration().to_scenario_dict() == changed.to_scenario_dict(),
             "Opening the saved scenario lost route data.")

    cases = [examples / "cartagena_evaluacion_integral.json", *academic_paths]
    programmed = []
    for path in cases:
        window.open_scenario(path)
        scenario = ScenarioConfig.load_scenario(path)
        mover = next(vessel for vessel in scenario.vessels if any(
            event["vessel_id"] == vessel.truth_id and event["action"] in {"course", "target", "stop"}
            for event in scenario.control_events))
        editor = _choose_route(window, mover.truth_id)
        moves = [event for event in scenario.control_events
                 if event["vessel_id"] == mover.truth_id and event["action"] in {"course", "target", "stop"}]
        _require(editor.route_mode_info.text() == i18n.tr("Timed manoeuvres")
                 and editor.manoeuvre_table.isVisible() and editor.manoeuvre_table.rowCount() == len(moves)
                 and not editor.route_programme_info.isVisible()
                 and not editor.route_table.isVisible() and not editor.route_end.isVisible(),
                 f"Routes did not show the compact timed programme for {path.name}.")
        _require(bool(window.sim_map.items_by_layer.get("nominal_routes")), f"The nominal preview for {path.name} is absent.")
        _require(len(window.sim_map.items_by_layer.get("routes", ())) == 0, "Timed controls appeared as waypoints.")
        heading = editor.manoeuvre_table.horizontalHeader()
        change_title = editor.manoeuvre_table.horizontalHeaderItem(1).text()
        _require(heading.sectionSize(1) >= heading.fontMetrics().horizontalAdvance(change_title) + 10,
                 "The column title for programmed changes does not fit.")
        visible = [editor.manoeuvre_table.item(row, 0).text() for row in range(len(moves))]
        _require([float(value) for value in visible] == [event["time"] for event in moves],
                 f"The displayed manoeuvre instants differ from {path.name}.")
        programmed.append({"scenario": path.name, "vessel": mover.truth_id, "visible_times": visible,
                           "events": [event["time"] for event in moves]})
        if path == cases[0]:
            _capture(window, output / "Maniobras-programadas.png")
        editor.route_visibility.setCurrentIndex(editor.route_visibility.findData("none"))
        QtWidgets.QApplication.processEvents()
        _require(not window.sim_map.items_by_layer.get("nominal_routes"), "Hide routes left the nominal preview visible.")

    window.open_scenario(examples / "fast_target_demonstration.json")
    editor = _choose_route(window, editor.get_configuration().vessels[0].truth_id)
    _require(editor.route_mode_info.text() == i18n.tr("Free movement") and editor.route_initial_info.text()
             and not editor.route_table.isVisible() and not editor.manoeuvre_table.isVisible()
             and not window.sim_map.items_by_layer.get("nominal_routes"),
             "Free movement is not distinguished from routes and timed movement.")
    _capture(window, output / "Movimiento-libre.png")
    authored = _check_timed_authoring(window, output)
    i18n.set_language("en_GB", persist=False)
    _require(editor.route_mode_info.text() == "Free movement", "The Routes mode did not update in English.")
    return {"waypoints": len(vessel.waypoints), "end": vessel.route_end,
            "undo_redo_and_reopen": True, "programmed": programmed,
            "free_initial": editor.route_initial_info.text(), "visibility": True, "authoring": authored}


def verify_simulator_help(output, *, academic_paths=()):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    paths = tuple(Path(path).resolve(strict=True) for path in academic_paths)
    hashes = {path: sha256(path.read_bytes()).hexdigest() for path in paths}
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    with TemporaryDirectory(prefix="simulator-help-", dir=output) as temp:
        folder = Path(temp)
        with _isolated_window(folder / "workspace") as window:
            help_checks = _inspect_help(window, output)
            i18n.set_language("es_ES", persist=False)
            routes = _check_routes(window, output, paths, folder / "roundtrip")
    for path, digest in hashes.items():
        _require(sha256(path.read_bytes()).hexdigest() == digest, f"Original scenario changed: {path.name}.")
    report = {"version": __version__, "frozen": getattr(sys, "frozen", False), "qt_platform": app.platformName(),
              "help": help_checks, "routes": routes,
              "academic_input_sha256": {path.name: digest for path, digest in hashes.items()}, "passed": True}
    (output / "simulator-help-verification.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                               encoding="utf-8")
    return report
