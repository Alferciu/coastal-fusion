"""Readable numeric input without rounding an unedited internal value."""

import math
import sys

from PySide6 import QtCore, QtGui, QtWidgets


class PrecisionDoubleSpinBox(QtWidgets.QDoubleSpinBox):
    """Keep calculation precision separate from the visible decimal count."""

    def __init__(self, parent=None, *, display_decimals=2):
        self.display_decimals = display_decimals
        super().__init__(parent)
        self.setDecimals(9)

    def textFromValue(self, value):
        if abs(value) >= 1e9:
            return self.locale().toString(value, "g", 12)
        return self.locale().toString(value, "f", getattr(self, "display_decimals", 2))

    def set_nonnegative_finite_range(self):
        """Allow finite positive doubles without a domain-specific speed cap."""
        self._finite_range = True
        self.setRange(0, sys.float_info.max)

    def sizeHint(self):
        size = super().sizeHint()
        if getattr(self, "_finite_range", False):
            size.setWidth(self.fontMetrics().horizontalAdvance("00000000.00" + self.suffix()) + 35)
        return size

    def minimumSizeHint(self):
        return self.sizeHint() if getattr(self, "_finite_range", False) else super().minimumSizeHint()

    def validate(self, text, position):
        if not getattr(self, "_finite_range", False):
            return super().validate(text, position)
        clean = self._numeric_text(text)
        value, valid = self.locale().toDouble(clean)
        if valid and math.isfinite(value) and self.minimum() <= value <= self.maximum():
            return QtGui.QValidator.State.Acceptable, text, position
        if not clean or clean.endswith(("e", "E", "+", "-", self.locale().decimalPoint())):
            return QtGui.QValidator.State.Intermediate, text, position
        return QtGui.QValidator.State.Invalid, text, position

    def _numeric_text(self, text):
        clean = text.strip()
        if self.prefix() and clean.startswith(self.prefix()):
            clean = clean[len(self.prefix()):].strip()
        if self.suffix() and clean.endswith(self.suffix().strip()):
            clean = clean[:-len(self.suffix().strip())].strip()
        return clean

    def valueFromText(self, text):
        clean = self._numeric_text(text)
        if not self.lineEdit().isModified() and clean == self.textFromValue(self.value()).strip():
            return self.value()
        if getattr(self, "_finite_range", False):
            value, valid = self.locale().toDouble(clean)
            return value if valid and math.isfinite(value) else self.value()
        return super().valueFromText(text)

    def setValue(self, value):
        super().setValue(value)
        self.lineEdit().setModified(False)


class StableScrollArea(QtWidgets.QScrollArea):
    """Keep the content width stable as an AsNeeded scrollbar appears."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.verticalScrollBar().rangeChanged.connect(self._reserve_scrollbar)
        self._reserve_scrollbar()

    def _reserve_scrollbar(self, *_):
        bar = self.verticalScrollBar()
        extent = self.style().pixelMetric(QtWidgets.QStyle.PixelMetric.PM_ScrollBarExtent)
        reserve = 0 if bar.maximum() > bar.minimum() else extent
        margins = self.viewportMargins()
        if margins.right() != reserve:
            margins.setRight(reserve)
            self.setViewportMargins(margins)
