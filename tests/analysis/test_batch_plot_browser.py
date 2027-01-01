"""Preview the current batch without relying on or changing historical exports."""

from PySide6 import QtCore, QtGui

from coastal_fusion import i18n
from coastal_fusion.batch_plot_browser import BatchFigureBrowser, load_batch_figures
from coastal_fusion.batch_statistics import analyze_batch
from tests.batch_statistics_factory import write_example_batch


def _image(width, height):
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtGui.QColor("white"))
    buffer = QtCore.QBuffer()
    assert buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data())


def test_preview_does_not_trust_a_valid_png_from_a_different_batch(tmp_path):
    series, summary = write_example_batch(tmp_path / "input", include_immediate=True)
    analysis = analyze_batch(series, summary)
    folder = tmp_path / "results"
    folder.mkdir()
    existing = folder / "gospa-distribucion.png"
    original = _image(128, 128)
    existing.write_bytes(original)

    figures = load_batch_figures(analysis, folder)
    assert list(figures) == ["gospa-distribucion", "gospa-costes", "gospa-pareado",
                             "aoi-media", "aoi-disponibilidad", "episodio-temporal"]
    assert figures["gospa-distribucion"] != original
    assert existing.read_bytes() == original
    assert sorted(folder.iterdir()) == [existing]
    assert all(not QtGui.QImage.fromData(image, "PNG").isNull() for image in figures.values())


def test_batch_figure_browser_scales_and_reopens_in_both_languages(qtbot):
    first, second = "gospa-distribucion", "episodio-temporal"
    browser = BatchFigureBrowser({first: _image(2400, 1300), second: _image(1300, 2000)})
    qtbot.addWidget(browser)
    browser.resize(860, 680)
    browser.show()
    qtbot.waitExposed(browser)
    assert browser.windowTitle() == "Gráficas del lote"
    assert browser.figure_selector.currentText() == "Distribución de GOSPA"
    assert browser.figure_selector.currentData() == first
    fitted = browser.zoom_factor
    assert 0 < fitted < 1

    for _ in range(5):
        browser.zoom_in_button.click()
    assert browser.zoom_factor > fitted
    assert browser.view.horizontalScrollBar().maximum() > 0
    assert browser.view.verticalScrollBar().maximum() > 0
    browser.zoom_out_button.click()
    assert browser.zoom_factor < fitted * 1.25 ** 5
    browser.fit_button.click()
    assert browser.zoom_factor == fitted
    assert not browser.view.horizontalScrollBar().isVisible()
    assert not browser.view.verticalScrollBar().isVisible()

    browser.figure_selector.setCurrentIndex(1)
    assert browser.scene.sceneRect().size() == QtCore.QSizeF(1300, 2000)
    assert browser.figure_selector.currentData() == second
    portrait_scale = browser.zoom_factor
    browser.resize(660, 480)
    qtbot.waitUntil(lambda: browser.zoom_factor < portrait_scale)

    i18n.set_language("en_GB", persist=False)
    assert browser.windowTitle() == "Batch figures"
    assert browser.figure_selector.currentText() == "Example over time"
    assert browser.zoom_in_button.toolTip() == "Zoom in"
    browser.close_button.click()
    assert not browser.isVisible()
    browser.show()
    assert browser.figure_selector.currentData() == second and browser.view.isVisible()
