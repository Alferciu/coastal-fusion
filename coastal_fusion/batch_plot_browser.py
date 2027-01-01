"""Browse the batch exporter figures in place, without modifying the export."""

import re

from PySide6 import QtCore, QtGui, QtWidgets

from .i18n import register_translations, signals, tr


register_translations({
    "Batch figures": "Gráficas del lote",
    "Figure": "Figura",
    "Figure viewer": "Visor de gráficas",
    "GOSPA distribution": "Distribución de GOSPA",
    "GOSPA component costs": "Costes componentes de GOSPA",
    "Paired GOSPA differences": "Diferencias pareadas de GOSPA",
    "Mean age of information": "Antigüedad media de la información",
    "Information availability": "Disponibilidad de la información",
    "Example over time": "Ejemplo de evolución temporal",
    "{figure} · Scenario {number}": "{figure} · Escenario {number}",
    "Zoom in": "Acercar",
    "Zoom out": "Alejar",
    "Fit to window": "Ajustar a la ventana",
    "Use the mouse wheel to zoom and drag to pan.": "Usa la rueda para ampliar y arrastra para desplazarte.",
    "No figures are available for this batch.": "Este lote no contiene gráficas disponibles.",
})

_FIGURE_LABELS = {
    "gospa-distribucion": "GOSPA distribution",
    "gospa-costes": "GOSPA component costs",
    "gospa-pareado": "Paired GOSPA differences",
    "aoi-media": "Mean age of information",
    "aoi-disponibilidad": "Information availability",
    "episodio-temporal": "Example over time",
}


def load_batch_figures(analysis, results_directory=None, *, control=None, language="es"):
    """Prepare previews without writing files or trusting unverified PNGs.

    The historical directory argument remains accepted. Its filenames and
    method.json do not bind images to the loaded series or time window.
    """
    from .batch_plots import batch_figure_pngs

    return batch_figure_pngs(analysis, control=control, language=language)


def _figure_label(name):
    match = re.fullmatch(r"escenario-(\d+)-(.+)", name)
    if match is None:
        return tr(_FIGURE_LABELS.get(name, name))
    number, key = match.groups()
    return tr("{figure} · Scenario {number}", figure=tr(_FIGURE_LABELS.get(key, key)), number=int(number))


class _FigureView(QtWidgets.QGraphicsView):
    viewport_resized = QtCore.Signal()
    zoom_requested = QtCore.Signal(float)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport_resized.emit()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if not steps:
            super().wheelEvent(event)
            return
        self.zoom_requested.emit(1.25 ** steps)
        event.accept()


class BatchFigureBrowser(QtWidgets.QDialog):
    """Display one figure at a time at the chosen zoom, with pan at larger scales."""

    def __init__(self, figures, parent=None):
        super().__init__(parent)
        bounds = self.screen().availableGeometry()
        self.resize(min(1060, bounds.width() * 9 // 10), min(740, bounds.height() * 9 // 10))
        self._figures = figures
        self._follow_fit = True

        layout = QtWidgets.QVBoxLayout(self)
        selector = QtWidgets.QHBoxLayout()
        self.figure_label = QtWidgets.QLabel()
        selector.addWidget(self.figure_label)
        self.figure_selector = QtWidgets.QComboBox()
        self.figure_selector.setObjectName("batchFigureSelector")
        self.figure_label.setBuddy(self.figure_selector)
        for name in figures:
            self.figure_selector.addItem("", name)
        selector.addWidget(self.figure_selector, 1)
        layout.addLayout(selector)

        self.scene = QtWidgets.QGraphicsScene(self)
        self._image = self.scene.addPixmap(QtGui.QPixmap())
        self._image.setTransformationMode(QtCore.Qt.TransformationMode.SmoothTransformation)
        self.view = _FigureView(self.scene, self)
        self.view.setObjectName("batchFigureView")
        self.view.setDragMode(QtWidgets.QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(QtWidgets.QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.view.viewport_resized.connect(self._fit_if_needed)
        self.view.zoom_requested.connect(self._zoom)
        layout.addWidget(self.view, 1)
        self.empty = QtWidgets.QLabel()
        self.empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)

        controls = QtWidgets.QHBoxLayout()
        self.zoom_out_button = QtWidgets.QToolButton()
        self.zoom_out_button.setText("−")
        self.zoom_out_button.clicked.connect(lambda: self._zoom(.8))
        self.zoom_in_button = QtWidgets.QToolButton()
        self.zoom_in_button.setText("+")
        self.zoom_in_button.clicked.connect(lambda: self._zoom(1.25))
        self.fit_button = QtWidgets.QPushButton()
        self.fit_button.clicked.connect(self._fit)
        self.zoom_label = QtWidgets.QLabel()
        self.close_button = QtWidgets.QPushButton()
        self.close_button.clicked.connect(self.close)
        for button in (self.zoom_out_button, self.zoom_in_button, self.fit_button, self.zoom_label):
            controls.addWidget(button)
        controls.addStretch()
        controls.addWidget(self.close_button)
        layout.addLayout(controls)

        self.figure_selector.currentIndexChanged.connect(self._show_figure)
        signals.language_changed.connect(self.retranslate)
        self.retranslate()
        self._show_figure()

    @property
    def zoom_factor(self):
        return self.view.transform().m11()

    def _show_figure(self, *_):
        data = self._figures.get(self.figure_selector.currentData())
        pixmap = QtGui.QPixmap()
        loaded = data is not None and pixmap.loadFromData(data, "PNG")
        self.view.setVisible(loaded)
        self.empty.setVisible(not loaded)
        for button in (self.zoom_out_button, self.zoom_in_button, self.fit_button):
            button.setEnabled(loaded)
        self._image.setPixmap(pixmap)
        self.scene.setSceneRect(self._image.boundingRect())
        if loaded:
            self._fit()
        else:
            self.zoom_label.clear()

    def _fit_if_needed(self):
        if self._follow_fit:
            self._fit()

    def _fit(self):
        self._follow_fit = True
        hidden = QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        self.view.setHorizontalScrollBarPolicy(hidden)
        self.view.setVerticalScrollBarPolicy(hidden)
        bounds = self._image.boundingRect()
        viewport = self.view.viewport().size()
        if bounds.isEmpty() or min(viewport.width(), viewport.height()) <= 12:
            return
        scale = min((viewport.width() - 12) / bounds.width(), (viewport.height() - 12) / bounds.height())
        self._set_scale(scale)
        self.view.centerOn(self._image)

    def _zoom(self, factor):
        if self._image.pixmap().isNull():
            return
        self._follow_fit = False
        visible = QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
        self.view.setHorizontalScrollBarPolicy(visible)
        self.view.setVerticalScrollBarPolicy(visible)
        self._set_scale(max(.01, min(self.zoom_factor * factor, 8.)))

    def _set_scale(self, scale):
        self.view.setTransform(QtGui.QTransform.fromScale(scale, scale))
        self.zoom_label.setText(f"{scale:.0%}")

    def retranslate(self, *_):
        self.setWindowTitle(tr("Batch figures"))
        self.figure_label.setText(tr("Figure"))
        self.view.setAccessibleName(tr("Figure viewer"))
        self.view.setToolTip(tr("Use the mouse wheel to zoom and drag to pan."))
        self.empty.setText(tr("No figures are available for this batch."))
        self.fit_button.setText(tr("Fit to window"))
        self.close_button.setText(tr("Close"))
        for button, label in ((self.zoom_out_button, "Zoom out"), (self.zoom_in_button, "Zoom in")):
            button.setToolTip(tr(label))
            button.setAccessibleName(tr(label))
        with QtCore.QSignalBlocker(self.figure_selector):
            for index in range(self.figure_selector.count()):
                self.figure_selector.setItemText(index, _figure_label(self.figure_selector.itemData(index)))
