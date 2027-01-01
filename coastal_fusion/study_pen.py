"""Transactional editing of individual and grouped study series styles."""
from dataclasses import replace

from PySide6 import QtCore, QtGui, QtWidgets as W

from .study_drawing import PALETTE, band_brush, curve_pen, curve_style, draw_marker
from .study_lists import StudySelector
from .study_models import Choice, CurveStyle, Series


_AUTO = CurveStyle(opacity=-1.)
_LINES = (
    ("auto", "Automática", "Automatic"), ("solid", "Continua", "Solid"),
    ("dash", "Discontinua", "Dashed"), ("dot", "Punteada", "Dotted"),
    ("dashdot", "Raya y punto", "Dash and dot"),
)
_MARKERS = (
    ("auto", "Automático", "Automatic"), ("none", "Sin marcador", "No marker"),
    ("circle", "Círculo", "Circle"), ("square", "Cuadrado", "Square"),
    ("diamond", "Rombo", "Diamond"), ("triangle", "Triángulo", "Triangle"),
    ("ring", "Aro", "Ring"), ("open_diamond", "Rombo vacío", "Open diamond"),
    ("open_square", "Cuadrado vacío", "Open square"), ("cross", "Cruz", "Cross"),
)


class _StyleNumber(W.QDoubleSpinBox):
    """Draw the native stepper controls with sufficient contrast on dark fields."""
    def paintEvent(self, event):
        super().paintEvent(event)
        option = W.QStyleOptionSpinBox()
        self.initStyleOption(option)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        for control, sign in ((W.QStyle.SubControl.SC_SpinBoxUp, 1),
                              (W.QStyle.SubControl.SC_SpinBoxDown, -1)):
            rect = self.style().subControlRect(W.QStyle.ComplexControl.CC_SpinBox, option, control, self)
            p.fillRect(rect, QtGui.QColor("#213b51"))
            p.setPen(QtGui.QPen(QtGui.QColor("#c2d7e5" if self.isEnabled() else "#7c98ad"), 1.4))
            c = rect.center()
            p.drawPolyline(QtGui.QPolygon([c + QtCore.QPoint(x, y * sign)
                                           for x, y in ((-3, 1), (0, -2), (3, 1))]))
        p.end()


class _Swatch(W.QWidget):
    """Preview one actual encoding, including event glyphs and band borders."""
    series = None

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor("#0c1722"))
        if self.series:
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            p.translate(0, self.height() / 2)
            p.setPen(curve_pen(self.style_value))
            if self.series.kind in ("band", "ci"):
                p.setBrush(band_brush(self.style_value, self.series.kind))
                p.drawRect(20, -9, self.width() - 40, 18)
            else:
                p.drawLine(20, 0, self.width() - 20, 0)
                for fraction in (.2, .5, .8):
                    draw_marker(p, QtCore.QPointF(self.width() * fraction, 0), self.style_value)
        p.end()


class CurveDialog(W.QDialog):
    def __init__(self, parent, language, series, overrides, key=""):
        super().__init__(parent)
        self.en = language.startswith("en")
        self.series = {item.key: item for item in series}
        self.working = dict(overrides)
        t = self._text
        self.setWindowTitle(t("Estilo de las series", "Series style"))
        self.resize(650, 440)
        layout = W.QGridLayout(self)
        layout.setHorizontalSpacing(14)
        self.selector = StudySelector(language)
        self.selector.view.setAccessibleName(t("Series para editar", "Series to edit"))
        choices = tuple(Choice(s.key, s.label, s.caption or s.group, s.caption or s.group, s.group) for s in series)
        initial = key if key in self.series else next(iter(self.series), "")
        self.selector.set_items(choices, frozenset({initial}))
        if initial:
            row = tuple(self.series).index(initial)
            self.selector.view.setCurrentIndex(self.selector.model.index(row))
        layout.addWidget(self.selector, 0, 0)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 1)
        self.controls = W.QWidget()
        layout.addWidget(self.controls, 0, 1)
        box = W.QVBoxLayout(self.controls)
        box.setContentsMargins(0, 0, 0, 0)
        self.title = W.QLabel()
        self.title.setObjectName("studySection")
        self.title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.title.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Preferred)
        box.addWidget(self.title)
        self.sample = _Swatch()
        self.sample.setFixedHeight(46)
        box.addWidget(self.sample)

        colors = W.QHBoxLayout()
        colors.setSpacing(4)
        for color in PALETTE:
            tile = W.QToolButton()
            tile.setToolTip(color)
            tile.setAccessibleName(color)
            tile.setFixedSize(21, 21)
            tile.setStyleSheet(
                f"QToolButton {{background: {color}; border: 2px solid #111e2b; border-radius: 4px;}}"
                "QToolButton:hover, QToolButton:focus {border: 2px solid #ffffff;}")
            tile.clicked.connect(lambda _, c=color: self._set("color", c))
            colors.addWidget(tile)
        box.addLayout(colors)
        form = W.QFormLayout()
        form.setFieldGrowthPolicy(W.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        box.addLayout(form)
        color_row = W.QHBoxLayout()
        self.color = W.QPushButton()
        self.color.clicked.connect(self._choose_color)
        color_row.addWidget(self.color, 1)
        auto = W.QPushButton("Auto")
        auto.clicked.connect(lambda: self._set("color", ""))
        color_row.addWidget(auto)
        form.addRow(t("Color", "Colour"), color_row)
        self.combos = {}
        self.numbers = {}
        for field, label, options in (("line", t("Línea", "Line"), _LINES),
                                      ("marker", t("Marcador", "Marker"), _MARKERS)):
            combo = W.QComboBox()
            combo.setProperty("literal_combo_items", True)
            combo.addItem(t("Varios", "Mixed"), None)
            combo.model().item(0).setEnabled(False)
            for name, es, en in options:
                combo.addItem(t(es, en), name)
            form.addRow(label, combo)
            combo.currentIndexChanged.connect(lambda _, k=field, c=combo: self._set(k, c.currentData()))
            self.combos[field] = combo
        for field, label, maximum, step in (
            ("width", t("Grosor (px)", "Width (px)"), 12., .25),
            ("size", t("Tamaño (px)", "Size (px)"), 24., 1.),
            ("opacity", t("Opacidad (%)", "Opacity (%)"), 100., 1.),
        ):
            spin = _StyleNumber()
            spin.setDecimals(0 if field == "opacity" else 2)
            spin.setLocale(QtCore.QLocale("en_GB" if self.en else "es_ES"))
            spin.setRange(0, maximum)
            spin.setSpecialValueText("Auto")
            spin.setSingleStep(step)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(lambda value, k=field: self._number(k, value))
            form.addRow(label, spin)
            self.numbers[field] = spin
        self.restore = W.QPushButton(t("Restaurar las series marcadas", "Reset checked series"))
        self.restore.clicked.connect(self._restore)
        box.addWidget(self.restore)
        box.addStretch(1)
        note = W.QLabel(t("Cada ajuste afecta a las series marcadas en ese momento. "
                          "Aceptar guarda todos los cambios.",
                          "Each edit affects the series checked at that time. OK saves all changes."))
        note.setStyleSheet("color: #aec8da;")
        note.setWordWrap(True)
        layout.addWidget(note, 1, 0, 1, 2)
        buttons = W.QDialogButtonBox()
        ok = buttons.addButton(t("Aceptar", "OK"), W.QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setObjectName("primary")
        buttons.addButton(t("Cancelar", "Cancel"), W.QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons, 2, 0, 1, 2)
        for button in self.findChildren(W.QPushButton):
            button.setAutoDefault(False)
        ok.setDefault(True)
        self.selector.selectionChanged.connect(self._sync)
        self._sync()

    def _text(self, es, en):
        return en if self.en else es

    def _choose_color(self):
        color = W.QColorDialog.getColor(QtGui.QColor(self.sample.style_value.color), self,
                                        self._text("Color de la serie", "Series colour"))
        if color.isValid():
            self._set("color", color.name())

    def _number(self, field, value):
        if value < 0:  # Mixed placeholder, never a property value.
            self._sync()
            return
        if field == "opacity":
            value = value / 100 if value else -1.
        self._set(field, value)

    def _set(self, field, value):
        # A bulk edit changes just this property. In particular it must not
        # propagate the colour or marker of the first series to its siblings.
        for key in self.selector.selected:
            series = self.series[key]
            if field == "line" and (series.kind == "event" or not series.connect):
                continue
            if field in ("size", "marker") and series.kind in ("band", "ci"):
                continue
            if field == "marker" and value == "none" and (series.kind == "event" or not series.connect):
                continue
            updated = replace(self.working.get(key, _AUTO), **{field: value})
            if updated == _AUTO:
                self.working.pop(key, None)
            else:
                self.working[key] = updated
        self._sync()

    def _restore(self):
        for key in self.selector.selected:
            self.working.pop(key, None)
        self._sync()

    def _sync(self):
        selected = self.selector.selected
        self.controls.setEnabled(bool(selected))
        if not selected:
            self.title.setText(self._text("Marca una serie para editarla", "Check a series to edit it"))
            self.sample.series = None
            self.sample.update()
            return
        styles = [self.working.get(k, _AUTO) for k in selected]

        def common(field):
            values = {getattr(style, field) for style in styles}
            return values.pop() if len(values) == 1 else None

        group = [s for s in self.series.values() if s.key in selected]
        first = self.sample.series = group[0]
        self.sample.style_value = curve_style(first, 0, len(self.series), self.working.get(first.key))
        self.sample.update()
        self._title()
        self.title.setToolTip(first.label)
        marker = any(s.kind not in ("band", "ci") for s in group)
        self.combos["marker"].setEnabled(marker)
        self.numbers["size"].setEnabled(marker)
        self.combos["line"].setEnabled(any(s.connect and s.kind != "event" for s in group))
        self.combos["marker"].model().item(2).setEnabled(any(
            s.connect and s.kind not in ("event", "ci", "band") for s in group))
        color = common("color")
        self.color.setText(self._text("Varios", "Mixed") if color is None else color or self._text("Elegir…", "Choose…"))
        for field, combo in self.combos.items():
            with QtCore.QSignalBlocker(combo):
                combo.setCurrentIndex(max(0, combo.findData(common(field))))
        for field, spin in self.numbers.items():
            value = common(field)
            with QtCore.QSignalBlocker(spin):
                spin.setMinimum(-spin.singleStep() if value is None else 0.)
                spin.setSpecialValueText(self._text("Varios", "Mixed") if value is None else "Auto")
                if field == "opacity" and value is not None:
                    value = max(0., value * 100.)
                spin.setValue(value if value is not None else spin.minimum())

    def _title(self):
        if self.sample.series:
            label = self._text("Muestra · ", "Preview · ") + self.sample.series.label
            self.title.setText(self.title.fontMetrics().elidedText(
                label, QtCore.Qt.TextElideMode.ElideMiddle, max(80, self.title.width() - 12)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._title()


def edit_curves(parent, language, series: tuple[Series, ...], overrides: dict[str, CurveStyle],
                key: str = "") -> dict[str, CurveStyle] | None:
    dialog = CurveDialog(parent, language, series, overrides, key)
    try:
        return dialog.working if dialog.exec() == W.QDialog.DialogCode.Accepted else None
    finally:
        dialog.deleteLater()
