"""Scientific help can be searched without a browser or an online index."""
from PySide6 import QtCore

from coastal_fusion.help_dialog import HelpDialog
from coastal_fusion.i18n import language, set_language


def test_analysis_help_search_locales_wrap_and_absence(qtbot):
    original = language()
    dialog = HelpDialog()
    qtbot.addWidget(dialog)
    dialog.resize(510, 450)
    dialog.show()
    try:
        for locale, term, absent in (("en_GB", "Compact publication states", "No matches in help"),
                                     ("es_ES", "Estados compactos por publicación", "Sin coincidencias en la ayuda")):
            set_language(locale, persist=False)
            dialog.search.setText(term)
            for _ in range(2):
                qtbot.keyClick(dialog.search, QtCore.Qt.Key.Key_Return)
                assert dialog.browser.textCursor().selectedText() == term
                assert not dialog.feedback.isVisible()
            dialog.search.setText("no_such_heading")
            dialog.next_match.click()
            assert dialog.feedback.isVisible() and dialog.feedback.text() == absent
            assert dialog.isVisible()
            text = dialog.browser.toPlainText()
            for topic in (".cfc", "WGS84", "ENU", "UTM", "CoastalFusion-data", "COASTAL_FUSION_DATA_DIR",
                          "python main.py campaign", "CoastalFusion.exe campaign"):
                assert topic in text
            for topic in ("P10–P90", "TR002", "TR003", "TR005", "6200", "mean_paired_gospa_differences_by_condition"):
                assert topic in text
            assert ("Estados conservados…" if locale == "es_ES" else "Retained states…") in text
    finally:
        set_language(original, persist=False)
        dialog.close()
