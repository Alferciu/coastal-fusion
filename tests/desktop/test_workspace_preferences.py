"""Console execution settings and independent, persistent file libraries."""

import gc
import json

from PySide6 import QtCore, QtWidgets

from coastal_fusion import i18n, scenario_catalog, scenario_editor
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.product_window import ProductWindow
from coastal_fusion.profiles import profile_directory
from tests.desktop.test_product_workflow import window


def write_profile(path, identifier, model):
    data = json.loads((profile_directory()/"garmin_gmr18_xhd3.json").read_text(encoding="utf-8"))
    data.update(id=identifier, model=model)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_file_libraries_refresh_persist_and_keep_names_and_external_paths_private(window, qtbot, tmp_path, monkeypatch):
    project_data = tmp_path / "CoastalFusion"
    scenario_root, profile_root = project_data / "scenarios", project_data / "profiles"
    scenarios, profiles, external = scenario_root / "Own", profile_root / "Profiles", tmp_path / "External"
    for directory in (scenarios, profiles, external, profiles/"radar"):
        directory.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(scenario_catalog, "data_root", lambda: project_data)
    monkeypatch.setattr(scenario_editor, "profile_directory", lambda: profile_root)
    window.catalog = window.editor.catalog = scenario_catalog.ScenarioCatalog()
    a = scenarios/"z.json"
    ScenarioConfig(name="Continuous").save_scenario(a)
    ScenarioConfig(name="Zulu").save_scenario(scenarios/"a.json")
    write_profile(profiles/"radar/nested.json", "personal-radar", "Nested radar")

    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_: str(scenarios))
    window.choose_scenario_directory()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_: str(profiles))
    window.editor.choose_profile_directory()
    assert [window.scenario_library.itemText(i) for i in (1, 2)] == ["Continuous", "Zulu"]
    window.scenario_library.activated.emit(1)
    assert window.editor.current_path == a.resolve()
    ScenarioConfig(name="Bravo").save_scenario(scenarios/"b.json")
    window.scenario_library.showPopup()
    window.scenario_library.hidePopup()
    assert [window.scenario_library.itemText(i) for i in (1, 2, 3)] == ["Bravo", "Continuous", "Zulu"]

    editor = window.editor
    editor.sensor_profile.setCurrentIndex(editor.sensor_profile.findData("personal-radar"))
    assert "Profiles\\radar\\nested.json" in editor.sensor_profile_info.toPlainText()
    write_profile(profiles/"added.json", "added-profile", "Added radar")
    editor.sensor_profile.showPopup()
    editor.sensor_profile.hidePopup()
    assert editor.sensor_profile.findData("added-profile") > 0
    write_profile(external/"other.json", "personal-radar", "External radar")
    editor.open_external_profile(external/"other.json")
    card = editor.sensor_profile_info.toPlainText()
    assert "External radar" in card and "other.json" in card and str(external) not in card
    ScenarioConfig(name="External exercise").save_scenario(external/"exercise.json")
    window.open_scenario(external/"exercise.json")
    i18n.set_language("en_GB", persist=False)
    i18n.set_language("es_ES", persist=False)
    assert window.scenario_library.findText("Continuous") > 0
    assert window.catalog.scenario_directory == scenarios
    assert editor._profile_directory == profiles

    reopened = ProductWindow(recording_directory=tmp_path/"reopened", reception_port=0)
    qtbot.addWidget(reopened)
    assert reopened.catalog.scenario_directory == scenarios
    assert reopened.editor._profile_directory == profiles
    assert reopened.editor.sensor_profile.findData("added-profile") > 0
    assert reopened.editor.sensor_profile.findText("Garmin External radar · other.json") < 0


def test_small_screen_settings_and_live_language_switch(window, qtbot):
    prior = i18n.language()
    try:
        window.console_cycle.setValue(2.5)
        window.session_name.setText("ID.0.52")
        for locale, separator, label in (("es_ES", ",", "Nombre de grabación"),
                                         ("en_GB", ".", "Recording name"),
                                         ("es_ES", ",", "Nombre de grabación")):
            i18n.set_language(locale, persist=False)
            assert window.session_name.text() == "ID.0.52"
            assert window.session_name.placeholderText() == label
            assert window.console_cycle.value() == 2.5
            assert separator in window.console_cycle.text()
        window.advanced_dialog.resize(780, 445)
        window.advanced_dialog.show()
        qtbot.waitUntil(lambda: any(w.verticalScrollBar().maximum() > 0
                        for w in window.advanced_dialog.findChildren(QtWidgets.QScrollArea)))
        assert window.advanced_dialog.height() <= 445
    finally:
        window.advanced_dialog.hide()
        i18n.set_language(prior, persist=False)


def test_cycle_preference_and_test_mode_notice(window, qtbot, tmp_path):
    assert window.console_cycle.value() == 5
    assert not window.console_settings_form.isRowVisible(window.console_cycle)
    window.console_processing.setCurrentIndex(window.console_processing.findData("reference"))
    assert window.console_settings_form.isRowVisible(window.console_cycle)
    window.console_cycle.setValue(2.5)
    assert window.receiver.desktop_cycle_interval == 2.5
    qtbot.wait(50)
    before = window.session_name.width()
    window.test_mode.setChecked(True)
    qtbot.wait(50)
    assert window.console_test_notice.isVisible()
    assert window.session_name.width() == before

    reopened = ProductWindow(recording_directory=tmp_path/"reopened", reception_port=0)
    qtbot.addWidget(reopened)
    assert reopened.console_processing.currentData() == "reference"
    assert reopened.console_cycle.value() == 2.5


def test_route_menu_survives_workspace_moves_and_language_changes(window, qtbot):
    editor = window.editor
    window.workspace_windows.detach(1)
    window.workspace_windows.windows[1].close()
    qtbot.wait(30)
    gc.collect()
    for language, label in (("en_GB", "Apply speed to entire route"), ("es_ES", "Aplicar velocidad a toda la ruta")):
        i18n.set_language(language, persist=False)
        assert editor.route_apply_speed.menu() is editor.route_speed_menu
        assert editor.route_speed_menu.actions()[0] is editor.route_apply_all_action
        assert editor.route_apply_all_action.text() == label


def test_analysis_panel_actions_survive_detach_and_restore(window):
    window.workspace_windows.detach(2)
    window.workspace_windows.windows[2].close()
    QtWidgets.QApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    window.spaces.setCurrentIndex(2)
    assert window.analysis.stack.currentWidget() is window.analysis.welcome
    assert window.analysis.open_button.isVisible() and window.analysis.campaign_open.isVisible()
    assert not window.properties_dock.toggleViewAction().isVisible()
