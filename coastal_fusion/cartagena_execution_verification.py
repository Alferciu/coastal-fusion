"""Verify the Cartagena Console workflow and the prior desktop regressions."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from . import __version__, desktop_controls, i18n
from .autonomous_reception_verification import verify_autonomous
from .cartagena_tracking_verification import verify_cartagena_context
from .direct_replay_verification import verify_direct_replay
from .live_reference_verification import verify_cartagena_reference
from .maintenance_display_verification import verify_inspector_maintenance
from .product_window import ProductWindow
from .project_paths import configuration_directory, recordings_directory


def verify_cartagena(output, scenario_path):
    output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    i18n.set_language("es_ES", persist=False)
    checks = (
        ("cartagena_tracking", lambda window: verify_cartagena_context(window, scenario_path,
                                                                       snapshot_path=output / "cartagena.png")),
        ("cartagena_reference_test", lambda window: verify_cartagena_reference(window, scenario_path, test_mode=True)),
        ("cartagena_reference_normal", lambda window: verify_cartagena_reference(window, scenario_path, test_mode=False)),
        ("autonomous_reception", verify_autonomous),
    )
    results = {}
    with TemporaryDirectory(prefix="cartagena-checks-", dir=output) as temporary:
        for name, run in checks:
            folder = Path(temporary) / name
            folder.mkdir()

            def private_settings():
                return QtCore.QSettings(str(folder / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

            with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
                window = ProductWindow(recording_directory=folder / "recordings", reception_port=0, causal_input=True)
                try:
                    window.show()
                    app.processEvents()
                    results[name] = run(window)
                finally:
                    window.close()
                    app.processEvents()
        results["inspector_maintenance"] = verify_inspector_maintenance(app)
    replay = verify_direct_replay(output / "replay")
    results["direct_replay"] = [{"clock": sample["clock"], "policy": sample["policy"],
                                 "identical": sample["replay"]["identical"]} for sample in replay["cases"]]
    report = {
        "version": __version__, "frozen": getattr(sys, "frozen", False), "launcher": sys.executable,
        "configuration_directory": str(configuration_directory()), "recordings_directory": str(recordings_directory()),
        "checks": results, "passed": replay["passed"],
    }
    (output / "cartagena-verification.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                      encoding="utf-8")
    return report
