"""Keep automated UI tests independent from the user's desktop preferences."""

import pytest


@pytest.fixture
def scenario_library(tmp_path):
    from coastal_fusion.scenario_catalog import ScenarioCatalog

    catalog = ScenarioCatalog(user_root=tmp_path / "scenarios")
    catalog.ensure_directory("own")
    return catalog


@pytest.fixture(autouse=True)
def isolated_desktop_preferences(tmp_path, monkeypatch):
    from PySide6 import QtCore
    from coastal_fusion import i18n
    filename = str(tmp_path / "desktop-test.ini")
    monkeypatch.setattr(i18n, "settings", lambda: QtCore.QSettings(filename, QtCore.QSettings.Format.IniFormat))
    # Modules import the accessor explicitly, so redirect those references too.
    import sys
    for name in ("coastal_fusion.desktop_controls",):
        if name in sys.modules:
            monkeypatch.setattr(sys.modules[name], "settings", i18n.settings)
    i18n.set_language("es_ES", persist=False)
    yield
    i18n.set_language("es_ES", persist=False)
