"""Opt-in desktop diagnostics. Read supplied data and write only to a new evidence folder."""
from __future__ import annotations

from dataclasses import replace
from hashlib import file_digest
import json
import os
from pathlib import Path
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import __version__, i18n, product_window
from .help_dialog import HelpDialog
from .project_paths import data_root


def _check(condition, detail):
    if not condition:
        raise RuntimeError(str(detail))


def _wait(ready, operation, timeout=600):
    end = time.monotonic() + timeout
    while not ready():
        QtWidgets.QApplication.processEvents()
        if time.monotonic() > end:
            raise TimeoutError(operation)
        time.sleep(.015)
    QtWidgets.QApplication.processEvents()


def _capture(folder, widget, name):
    for _ in range(3):
        QtWidgets.QApplication.processEvents()
    _check(widget.isVisible(), name)
    image = widget.grab()
    _check(image.save(str(folder / (name + ".png"))), name)


def _desktop(window, folder):
    _capture(folder, window, "console")
    examples = sorted((data_root() / "scenarios" / "Examples").glob("*.json"))
    _check(examples, "Missing scenario examples")
    for path in examples:
        window.open_scenario(path)
        _check(window.editor.current_path == path, path)
    _capture(folder, window, "simulator")
    help_view = HelpDialog(window)
    help_view.show()
    for locale, title in (("en_GB", "Help"), ("es_ES", "Ayuda")):
        i18n.set_language(locale)
        topics = ("Estados compactos por publicación", "Estados conservados…", "Rastros",
                  "Guardar configuración…") if locale == "es_ES" else (
            "Compact publication states", "Retained states…", "Trails", "Save configuration…")
        for term in ("6200", *topics, "TR003"):
            help_view.search.setText(term)
            help_view.find_next()
            match = help_view.browser.textCursor().selectedText()
            _check(help_view.windowTitle() == title and match.casefold() == term.casefold(),
                   f"Translated help {locale} · {term}")
        _capture(folder, help_view, "help-" + locale[:2])
    help_view.close()
    i18n.set_language("en_GB")
    i18n.settings().sync()
    i18n.set_language("es_ES", persist=False)
    i18n.restore_language()
    _check(i18n.language() == "en_GB", "Preference not restored")
    i18n.set_language("es_ES")
    window.open_campaign_dialog()
    dialog = window.campaign_dialog
    dialog.scenario.setText(str(examples[-1]))
    dialog.seeds.setText("41:42")
    dialog.conditions.setText("baseline radar-noise-scale=2")
    dialog.profile.setCurrentIndex(dialog.profile.findData("compact"))
    dialog.keep_seeds.setText("41")
    target = folder / "plan-only"
    dialog.destination.setText(str(target))
    dialog.check.click()
    _wait(lambda: dialog.check.isEnabled(), "Plan verification")
    plan = dialog.log.toPlainText()
    _check("Plan · 4 " in plan and "41" in plan and not target.exists(), plan)
    _capture(folder, dialog, "retention")
    dialog.reject()
    window._show_workspace(2)
    return dict(examples=[p.name for p in examples], plan=plan, language_restored=True)


def _recording_views(pane):
    """Exercise the packaged editors against the supplied archive without starting playback."""
    study = pane.recording.page
    result = {}

    def idle(key):
        _wait(lambda: not study.jobs.pending, key)

    for key in ("sensitivity", "subset", "lifecycle"):
        if study.unavailable(key):
            continue
        pane._add(key)
        idle(key)
        editor = study.editor
        _check(editor.family.currentData() == key, key)
        if key == "subset":
            group = editor.groups["objects"]
            result["objects"] = [row[0] for row in group.model.rows.values()]
            _check(len(group.selected()) == len(group.model.rows), "Incomplete initial selection")
            if len(group.selected()) > 1 and len(editor.scopes.selected()) == 1:
                group.set_selected(group.selected()[1:])
        if not study.apply_btn.isEnabled():
            result[key] = study.pending.value
            study.cancel_add()
            continue
        study.apply_btn.click()
        idle(key)
        panel = study.current
        _check(panel.spec.query.metric == ("events" if key == "lifecycle" else key), key)
        if key == "lifecycle":
            _check("transition" not in panel.spec.query.event_kinds, "Noisy initial selection")
            result[key] = sorted({track for track, _, _ in panel.data.life})
        else:
            result[key] = [s.label for s in panel.data.series]
    pane._add("map")
    idle("map")
    page = pane.recording.map_page
    if page.canvas.scene:
        result["map"] = dict(page.canvas.scene.objects)
        result["nominal"] = "nominal" not in page.layers.model.disabled
        _check(result["nominal"] == bool(page.canvas.scene.nominal_available), "Incorrect route availability")
    return result


def _recording(pane, folder, path, report):
    pane.open_recording(path, show_reference=True)
    _check(pane.recording_source is not None, path)
    study = pane.recording.page
    _wait(lambda: not study.jobs.pending, "Opening scientific study")
    _check(pane.stack.currentWidget() is study and pane.recording.ready, "Study did not open")
    _capture(folder, pane.window(), "recording")
    panel = next(p for p in study.panels if p.spec.query.metric == "aoi")
    study.calculate(panel, replace(panel.spec.query,mode="individual"),fit=True)
    _wait(lambda: not study.jobs.pending, "Individual ages")
    entities = sorted({s.entity for s in panel.data.series if s.entity is not None},
                      key=lambda x: x.identifier)
    _check(entities, "A recording with individual ages is needed")
    for count in sorted({1, min(2, len(entities))}):
        selected = frozenset(entities[:count])
        study.calculate(panel, replace(panel.spec.query, tracks=selected), fit=True)
        _wait(lambda: not panel.busy, "Track selection")
        _check(panel.spec.query.tracks == selected and
               {s.entity for s in panel.data.series if s.entity} == selected, panel.status)
    study.activate(panel)
    _wait(lambda: not study.jobs.pending, "Track inventory")
    _capture(folder, pane, "study")
    ids = sorted(e.identifier for e in selected)
    pane.compose()
    _wait(lambda: not study.jobs.pending, "Recording to figure")
    _check(pane.recording.figure and pane.recording.figure.prepared, "No recording preview")
    _capture(folder, pane, "recording-figure")
    report["views"] = _recording_views(pane)
    pane.close_recording()
    _check(pane.reader is None, "Recording not released")
    return ids


def _campaign(window, folder, path, key):
    pane = window.analysis
    page = pane.load_campaign([path])
    try:
        _wait(lambda: not page.jobs.pending, "Reading " + key)
        _check(page.prepared and page.catalogue and page.panels, page.status.value)
        _capture(folder, pane, key)
        size = len(page.catalogue.scopes)
        rows = sum(len(data.rows) for data in page.prepared.data)
        _check(rows and size, page.status.value)
        pane.compose()
        _wait(lambda: not page.jobs.pending, "Composing " + key)
        _check(pane.campaign.figure and pane.campaign.figure.prepared, "No campaign preview")
        _capture(folder, pane, key+"-figure")
        views = dict(runs=size, statistics=rows)
        if "subset" in page.unavailable:
            views["unavailable"] = page.unavailable["subset"]
        else:
            pane._add("subset")
            selector = page.controls.selectors["object"]
            _check(page.adding and selector.selected(), "Missing campaign selection")
            views["included"] = len(selector.selected())
            page.stop()
        return views
    finally:
        pane.close_active()


def _recipe(window, folder, path, name):
    pane = window.analysis
    composer = pane.restore_figure(path)
    try:
        _wait(lambda: not composer.busy, "Opening " + name)
        _check(composer.prepared and composer.figure.tiles, composer.status.value)
        if "csv" not in composer.figure.formats:
            composer.csv.setChecked(True)
            _wait(lambda: not composer.busy, "Including CSV")
        initial = composer.figure
        _capture(folder / "screens", composer, name)
        composer.export_to(folder, name)
        _wait(lambda: not composer.busy, "Exporting " + name)
        expected = set(initial.formats) | {"json", "csv"}
        _check({p.suffix[1:] for p in composer.last_files} == expected,
               composer.status.value)
        for file in composer.last_files:
            _check(file.stat().st_size, file)
        recipe = folder / (name + ".json")
        composer.restore(recipe)
        _wait(lambda: not composer.busy, "Reopening " + name)
        _check(composer.figure == initial and composer.prepared and composer.prepared.figure == initial
               and composer.name == name+"-2", composer.status.value)
        saved = json.loads(recipe.read_text(encoding="utf-8"))
        for ext, record in saved["files"].items():
            with recipe.with_suffix("." + ext).open("rb") as stream:
                _check(file_digest(stream, "sha256").hexdigest() == record["sha256"], ext)
        return dict(panels=len(initial.tiles), csv=saved["files"]["csv"], reopened=True)
    finally:
        pane.shutdown_unified()


def verify_analysis(args, folder):
    i18n.configure_qt_settings()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["Coastal Fusion"])
    app.setQuitOnLastWindowClosed(False)
    if app.platformName() == "offscreen" and sys.platform == "win32":
        # The headless Qt platform has no automatic Windows font discovery.
        fonts = Path(os.environ["SystemRoot"]) / "Fonts"
        for face in ("segoeui", "segoeuib", "seguisb", "seguisym"):
            QtGui.QFontDatabase.addApplicationFont(str(fonts / (face + ".ttf")))
        app.setFont(QtGui.QFont("Segoe UI", 9))
    alerts = []

    def dismiss_alert():
        active = app.activeModalWidget()
        if isinstance(active, (QtWidgets.QMessageBox, QtWidgets.QFileDialog)):
            alerts.append(active.text() if isinstance(active, QtWidgets.QMessageBox) else active.windowTitle())
            active.reject()

    guard = QtCore.QTimer(app)
    guard.timeout.connect(dismiss_alert)
    guard.start(100)
    product_window.launch_product_gui()
    window = product_window._product_window
    window.showMaximized()
    report = dict(software=__version__, frozen=bool(getattr(sys, "frozen", False)),
                  executable=sys.executable, resources=str(data_root()), cwd=str(Path.cwd()),
                  platform=app.platformName(), qt=QtCore.qVersion(), scale=window.devicePixelRatioF(),
                  search_path=sys.path, screen=window.screen().size().toTuple())
    start = time.perf_counter()
    timings = {}

    def record(key, fn, *items):
        before = time.perf_counter()
        report[key] = fn(*items)
        timings[key] = time.perf_counter() - before
        (folder / "progress.txt").write_text(key, encoding="utf-8")

    images = folder / "screens"
    images.mkdir()
    try:
        record("desktop", _desktop, window, images)
        if args.recording:
            record("tracks", _recording, window.analysis, images, args.recording.resolve(strict=True), report)
        for key in ("batch", "compact"):
            path = getattr(args, key)
            if path:
                record(key, _campaign, window, images, path.resolve(strict=True), key)
        for i, recipe in enumerate(args.recipe, 1):
            name = f"figure-{i}"
            record(name, _recipe, window, folder, recipe.resolve(strict=True), name)
    finally:
        window.close()
        app.processEvents()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
        guard.stop()
    _check(not alerts, alerts)
    _check(not window.isVisible(), "Desktop is still open")
    report.update(passed=True, seconds=time.perf_counter() - start, operations=timings)
    (folder / "result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0
