"""Verify the development candidate's focused Console and Inspector fixes."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from . import __version__, desktop_controls, i18n
from .autonomous_reception_verification import verify_autonomous
from .live_reference_verification import verify_live_reference
from .maintenance_display_verification import verify_inspector_maintenance
from .product_window import ProductWindow
from .project_paths import configuration_directory, recordings_directory


def verify_desktop_fixes(output):
    output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle("Fusion")
    i18n.set_language("es_ES", persist=False)
    cases = {}
    with TemporaryDirectory(prefix="desktop-checks-", dir=output) as temporary:
        checks = (
            ("autonomous", verify_autonomous, "available"),
            ("autonomous_immediate", verify_autonomous, "immediate"),
            ("simulated_reference", verify_live_reference, "available"),
        )
        for name, verify, policy in checks:
            folder = Path(temporary) / name
            folder.mkdir()

            def private_settings():
                return QtCore.QSettings(str(folder / "preferences.ini"), QtCore.QSettings.Format.IniFormat)

            with patch.object(i18n, "settings", private_settings), patch.object(desktop_controls, "settings", private_settings):
                window = ProductWindow(recording_directory=folder / "recordings", reception_port=0, causal_input=True)
                try:
                    window.show()
                    app.processEvents()
                    window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
                    cases[name] = verify(window)
                finally:
                    window.close()
                    app.processEvents()
        cases["maintenance_display"] = verify_inspector_maintenance(app)

    report = {
        "version": __version__,
        "frozen": getattr(sys, "frozen", False),
        "launcher": sys.executable,
        "configuration_directory": str(configuration_directory()),
        "recordings_directory": str(recordings_directory()),
        "cases": cases,
        "passed": True,
    }
    (output / "desktop-fixes-verification.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                           encoding="utf-8")
    return report
