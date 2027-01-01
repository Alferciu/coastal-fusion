"""Virtual lists for the study workspace. Filtering never edits the population."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Hashable
from dataclasses import replace
from math import isfinite
from unicodedata import combining, normalize

from PySide6 import QtCore, QtGui, QtWidgets

from .analysis_contracts import Entity, Scope
from .study_axes import SECONDS, number
from .study_drawing import band_brush, curve_pen, curve_style, draw_marker
from .study_format import format_value
from .study_models import Choice, CurveStyle, Series

Qt = QtCore.Qt
Role = Qt.ItemDataRole


def _fold(text: str) -> str:
    return "".join(c for c in normalize("NFD", text.casefold()) if not combining(c))


def _context(key: Hashable) -> str:
    scope = key.scope if isinstance(key, Entity) else key
    if not isinstance(scope, Scope):
        return str(key)
    parts = (getattr(key, "identifier", ""), scope.scenario, scope.condition, scope.seed,
             scope.variant, scope.policy, scope.execution, scope.source)
    return " · ".join(str(p) for p in parts if p is not None and p != "")


def _draw_check(p, center, checked):
    p.save()
    p.translate(center)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    p.setPen(QtGui.QPen(QtGui.QColor("#56c9ff" if checked else "#62879f"), 1.2))
    p.setBrush(QtGui.QColor("#0c1722"))
    p.drawRoundedRect(QtCore.QRectF(-7, -7, 14, 14), 2, 2)
    if checked:
        p.setPen(QtGui.QPen(QtGui.QColor("#56c9ff"), 2))
        p.drawPolyline(QtGui.QPolygon([QtCore.QPoint(-4, 0), QtCore.QPoint(-1, 3), QtCore.QPoint(4, -4)]))
    p.restore()


class StudyCheck(QtWidgets.QCheckBox):
    """Keep the Windows checkbox legible against the dark panel."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setStyleSheet("QCheckBox::indicator {width: 17px; height: 17px;}")

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        indicator = self.style().subElementRect(QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        p = QtGui.QPainter(self)
        _draw_check(p, indicator.center(), self.isChecked())
        p.end()


class _Rows(QtCore.QAbstractListModel):
    """Keep row numbers local to the current filter and identities global."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.items = ()
        self.visible = ()
        self.keys = frozenset()
        self.search_text = ()
        self.labels = ()

    def load(self, items):
        keys = frozenset(item.key for item in items)
        if len(keys) != len(items):
            raise ValueError("Duplicate study list key.")
        self.beginResetModel()
        self.items, self.keys, self.visible = items, keys, ()
        # A local identifier can occur in multiple recordings. Preserve the full
        # key in the tooltip and make even identical captions distinguishable.
        labels = Counter(item.label for item in items)
        self.labels = tuple(
            item.label if labels[item.label] == 1 else f"#{i + 1} · {item.label}"
            for i, item in enumerate(items)
        )
        self.search_text = tuple(
            _fold(" ".join((label, getattr(item, "detail", ""), getattr(item, "caption", ""),
                            getattr(item, "identifier", ""), item.group, _context(item.key))))
            for label, item in zip(self.labels, items)
        )
        self.endResetModel()

    def filter(self, text, group, allowed):
        terms = _fold(text).split()
        self.beginResetModel()
        self.visible = tuple(
            i for i, item in enumerate(self.items)
            if (not group or item.group == group)
            and (allowed is None or item.key in allowed)
            and (not terms or all(t in self.search_text[i] for t in terms))
        )
        if self.owner.legend and len(self.visible) * self.owner.fontMetrics().height() > self.owner.view.height():
            # Sort the view indices only. Keep series order, colour keys and data intact.
            def priority(i):
                item = self.items[i]
                if item.key in self.owner.highlighted:
                    return 0
                return 1 if item.kind != "individual" or item.reference else 2
            self.visible = tuple(sorted(self.visible, key=priority))
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable

    def data(self, index, role=Role.DisplayRole):
        if not index.isValid() or index.row() >= len(self.visible):
            return None
        source = self.visible[index.row()]
        item = self.items[source]
        if role in (Role.DisplayRole, Role.AccessibleTextRole):
            return self.labels[source]
        if role == Role.UserRole:
            return item.key
        if role == Role.CheckStateRole:
            return Qt.CheckState.Checked if self.owner._checked(item.key) else Qt.CheckState.Unchecked
        if role in (Role.ToolTipRole, Role.AccessibleDescriptionRole):
            return self.owner._tooltip(item)

    def setData(self, index, value, role=Role.EditRole):
        if role != Role.CheckStateRole or not index.isValid() or index.row() >= len(self.visible):
            return False
        self.owner._set_checked({index.data(Role.UserRole)}, Qt.CheckState(value) == Qt.CheckState.Checked)
        return True


class _ListView(QtWidgets.QListView):
    """Check a range in one operation, including when checked rows disappear."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.anchor = None
        self._pressed = None
        self.setModel(owner.model)
        self.setItemDelegate(_Delegate(self))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(self.SelectionMode.NoSelection)
        self.setEditTriggers(self.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(85)
        self.setStyleSheet("QListView {background: #0c1722; border: 1px solid #344e62; border-radius: 3px;}")

    def reset(self):
        self.anchor = self._pressed = None
        super().reset()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.owner.model.visible:
            p = QtGui.QPainter(self.viewport())
            p.setPen(QtGui.QColor("#9db9cb"))
            p.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter,
                       self.owner._text("Sin resultados", "No results"))
            p.end()

    def _activate(self, index, action, modifiers):
        key = index.data(Role.UserRole)
        if action == "edit":
            self.owner.editRequested.emit(key)
        elif action == "highlight":
            self.owner._highlight(key)
        else:
            row = index.row()
            if self.anchor is not None and modifiers & Qt.KeyboardModifier.ShiftModifier:
                first, last = sorted((self.anchor, row))
                model = self.owner.model
                keys = {model.items[i].key for i in model.visible[first:last + 1]}
                self.owner._set_checked(keys, self.owner._checked(model.items[model.visible[self.anchor]].key))
            else:
                self.anchor = row
                self.owner._set_checked({key}, not self.owner._checked(key))

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid() and event.button() == Qt.MouseButton.LeftButton:
            self.setCurrentIndex(index)
            self._pressed = index, self.owner._action(pos.x(), self.visualRect(index))
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if pressed and event.button() == Qt.MouseButton.LeftButton:
            index, action = pressed
            pos = event.position().toPoint()
            if self.indexAt(pos) == index and action == self.owner._action(pos.x(), self.visualRect(index)):
                self._activate(index, action, event.modifiers())
        else:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        actions = {Qt.Key.Key_Space: "check"}
        if self.owner.legend:
            actions.update({Qt.Key.Key_Return: "highlight", Qt.Key.Key_Enter: "highlight"})
            if self.owner.editable:
                actions[Qt.Key.Key_F2] = "edit"
        index = self.currentIndex()
        if index.isValid() and event.key() in actions:
            self._activate(index, actions[event.key()], event.modifiers())
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        if self.owner.legend:
            self.owner._hover(self.indexAt(event.position().toPoint()).data(Role.UserRole) or "")
        super().mouseMoveEvent(event)

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.Type.Leave and self.owner.legend:
            self.owner._hover("")
        return super().viewportEvent(event)


class _Delegate(QtWidgets.QStyledItemDelegate):
    def sizeHint(self, option, index):
        lines = 2 if self.parent().owner.two_lines else 1
        return QtCore.QSize(100, option.fontMetrics.height() * lines + 14)

    def paint(self, painter, option, index):
        owner = self.parent().owner
        source = owner.model.visible[index.row()]
        item = owner.model.items[source]
        rect = option.rect
        state = QtWidgets.QStyle.StateFlag
        hover = option.state & state.State_MouseOver or (owner.legend and item.key == owner.hover_key)
        accent = owner.legend and item.key in owner.highlighted
        painter.save()
        painter.setClipRect(rect)
        painter.fillRect(rect, QtGui.QColor("#254861" if accent else "#193347" if hover else "#0c1722"))
        if option.state & state.State_HasFocus:
            painter.setPen(QtGui.QColor("#639abc"))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        text_rect = owner._paint_controls(painter, rect, source, item)
        checked = owner._checked(item.key)
        second = owner.reading(item) if owner.legend else owner._detail(item)
        if second:
            h = option.fontMetrics.height()
            text_rect.setTop(rect.center().y() - h)
            text_rect.setHeight(h)
            painter.setPen(QtGui.QColor("#b7d4e6"))
            painter.drawText(text_rect.translated(0, h + 1), Qt.AlignmentFlag.AlignVCenter,
                             option.fontMetrics.elidedText(second, Qt.TextElideMode.ElideRight, text_rect.width()))
        if accent or (owner.legend and (item.reference or item.kind not in ("event", "individual"))):
            font = painter.font()
            font.setWeight(QtGui.QFont.Weight.DemiBold)
            painter.setFont(font)
        painter.setPen(QtGui.QColor("#f8fcff" if accent else "#daeaf6" if checked else "#9eb8ca"))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(owner.model.labels[source], Qt.TextElideMode.ElideMiddle,
                                                       text_rect.width()))
        painter.restore()

    def helpEvent(self, event, view, option, index):
        if index.isValid() and event.type() == QtCore.QEvent.Type.ToolTip:
            owner = view.owner
            help_text = owner._hint(owner._action(event.pos().x(), option.rect))
            QtWidgets.QToolTip.showText(event.globalPos(), index.data(Role.ToolTipRole) + "\n" + help_text,
                                        view.viewport(), option.rect)
            return True
        return super().helpEvent(event, view, option, index)


class _StudyList(QtWidgets.QWidget):
    legend = False
    two_lines = False
    hover_key = ""

    def __init__(self, language, parent):
        super().__init__(parent)
        self.language = language
        self.model = _Rows(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.group = QtWidgets.QComboBox()
        self.group.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.group.addItem("", "")
        self.group.hide()
        self.group.setProperty("literal_combo_items", True)
        self.only = StudyCheck()
        self.counts = QtWidgets.QLabel()
        self.counts.setStyleSheet("color: #aec8da;")
        self.counts.setWordWrap(True)
        self.view = _ListView(self)
        self.box = QtWidgets.QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(5)
        self.box.addWidget(self.search)
        filters = QtWidgets.QHBoxLayout()
        filters.addWidget(self.only)
        filters.addWidget(self.group, 1)
        self.box.addLayout(filters)
        self.buttons = QtWidgets.QHBoxLayout()
        if not self.legend:
            self.box.addLayout(self.buttons)
        self.box.addWidget(self.counts)
        self.box.addWidget(self.view, 1)
        if self.legend:
            self.box.addLayout(self.buttons)
        self.search.textChanged.connect(self._filter)
        self.group.currentIndexChanged.connect(self._filter)
        self.only.toggled.connect(self._filter)

    def _button(self, slot, layout=None):
        button = QtWidgets.QPushButton()
        button.setStyleSheet("QPushButton {padding: 4px 3px;} QPushButton:focus {border: 1px solid #66cafa;}")
        button.clicked.connect(slot)
        (layout if layout is not None else self.buttons).addWidget(button, 1)
        return button

    def _text(self, es, en):
        return es if self.language.startswith("es") else en

    def _count(self, n):
        return format_value(n, "count", self.language)

    def set_language(self, language):
        self.language = language
        self.search.setPlaceholderText(self._text("Buscar por ID o nombre…", "Search by ID or name…"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.group.setItemText(0, self._text("Todos los grupos", "All groups"))
        self.group.setAccessibleName(self._text("Filtrar por grupo", "Filter by group"))
        self._update_counts()
        self.view.viewport().update()

    def reset_filters(self):
        with QtCore.QSignalBlocker(self.search), QtCore.QSignalBlocker(self.group), QtCore.QSignalBlocker(self.only):
            self.search.clear()
            self.group.setCurrentIndex(0)
            self.only.setChecked(False)
        self._filter()

    def _load(self, items):
        self.model.load(items)
        groups = {item.group: getattr(item, "caption", "") or item.group for item in items if item.group}
        with QtCore.QSignalBlocker(self.group):
            group = self.group.currentData()
            title = self.group.itemText(0)
            self.group.clear()
            self.group.addItem(title, "")
            for key, label in sorted(groups.items(), key=lambda pair: _fold(pair[1])):
                self.group.addItem(label, key)
            self.group.setVisible(len(groups) > 1)
            self.group.setCurrentIndex(max(0, self.group.findData(group)) if len(groups) > 1 else 0)

    def _filter(self):
        selected = self.highlighted if self.legend else self.selected
        self.model.filter(self.search.text(), self.group.currentData(), selected if self.only.isChecked() else None)
        self.group.setToolTip(self.group.currentText())
        self._update_counts()

    def _update_state(self):
        if self.only.isChecked():
            row = self.view.currentIndex().row()
            scroll = self.view.verticalScrollBar().value()
            self._filter()
            if row >= 0 and self.model.visible:
                self.view.setCurrentIndex(self.model.index(min(row, len(self.model.visible) - 1)))
            self.view.verticalScrollBar().setValue(scroll)
            return
        if self.model.visible:
            self.model.dataChanged.emit(self.model.index(0), self.model.index(len(self.model.visible) - 1))
        self._update_counts()


class StudySelector(_StudyList):
    """A change to the checked keys is the only scientific selection signal."""
    selectionChanged = QtCore.Signal()
    _selected = frozenset()

    def __init__(self, language="es", parent=None):
        super().__init__(language, parent)
        self.all_button = self._button(lambda: self._select(self.model.keys))
        self.none_button = self._button(lambda: self._select(frozenset()))
        filtered = QtWidgets.QHBoxLayout()
        self.box.insertLayout(self.box.indexOf(self.counts), filtered)
        self.mark_results = self._button(lambda: self._results(True), filtered)
        self.clear_results = self._button(lambda: self._results(False), filtered)
        self.set_language(language)

    @property
    def selected(self):
        return self._selected

    def set_items(self, items: tuple[Choice, ...], selected: frozenset | None = None):
        """None requests all available keys. An empty set explicitly requests none."""
        self.shared_group = (items[0].group if items and items[0].group and
                             all(isinstance(item.key, Entity) and item.group == items[0].group
                                 and item.group == item.detail for item in items) else "")
        self.two_lines = not self.shared_group and any(item.detail for item in items)
        self._load(items)
        self._selected = self.model.keys if selected is None else self.model.keys.intersection(selected)
        self._filter()

    def set_language(self, language):
        super().set_language(language)
        self.view.setAccessibleName(self._text("Selección para el cálculo", "Selection for calculation"))
        self.only.setText(self._text("Solo marcadas", "Selected only"))
        self.all_button.setText(self._text("Todas", "All"))
        self.none_button.setText(self._text("Ninguna", "None"))
        self.mark_results.setText(self._text("Marcar resultados", "Select results"))
        self.clear_results.setText(self._text("Quitar resultados", "Deselect results"))
        for button, label in (
            (self.all_button, self._text("Marcar toda la lista", "Select the entire list")),
            (self.none_button, self._text("Quitar toda la selección", "Clear the entire selection")),
            (self.mark_results, self._text("Marcar resultados filtrados", "Select filtered results")),
            (self.clear_results, self._text("Desmarcar resultados filtrados", "Deselect filtered results")),
        ):
            button.setToolTip(label)
            button.setAccessibleName(label)

    def _select(self, keys):
        if self._selected != keys:
            self._selected = keys
            self._update_state()
            self.selectionChanged.emit()

    def _set_checked(self, keys, checked):
        self._select(self._selected | keys if checked else self._selected - keys)

    def _results(self, checked):
        self._set_checked({self.model.items[i].key for i in self.model.visible}, checked)

    def _update_counts(self):
        total, checked, shown = len(self.model.keys), len(self._selected), len(self.model.visible)
        result = self._text("resultado", "result") + ("" if shown == 1 else "s")
        selected = self._text(f"Selección {self._count(checked)}/{self._count(total)}",
                              f"{self._count(checked)} of {self._count(total)} selected")
        self.counts.setText(f"{selected} · {self._count(shown)} {result}")
        filtered = self.only.isChecked() or bool(self.search.text().strip() or self.group.currentData())
        self.mark_results.setVisible(filtered)
        self.clear_results.setVisible(filtered)
        self.all_button.setEnabled(checked != total)
        self.none_button.setEnabled(bool(checked))
        self.mark_results.setEnabled(shown > 0 and checked < total and not self.only.isChecked())
        self.clear_results.setEnabled(shown > 0 and checked > 0)

    def _checked(self, key):
        return key in self._selected

    def _action(self, x, rect):
        return "check"

    def _hint(self, action):
        return self._text("Espacio para marcar · Mayús para un intervalo",
                          "Space to toggle · Shift to check a range")

    def _tooltip(self, item):
        return "\n".join(dict.fromkeys(filter(None, (item.label, item.detail, item.group, item.identifier,
                                                      _context(item.key)))))

    def _detail(self, item):
        return item.detail if self.two_lines else ""

    def _paint_controls(self, p, rect, source, item):
        _draw_check(p, QtCore.QPoint(rect.left() + 14, rect.center().y()), self._checked(item.key))
        return rect.adjusted(29, 0, -6, 0)


class StudyLegend(_StudyList):
    """Visibility and emphasis are local presentation choices, never queries."""
    visualChanged = QtCore.Signal(object, object)
    hovered = QtCore.Signal(str)
    editRequested = QtCore.Signal(str)
    focusChanged = QtCore.Signal(bool)
    legend = True
    editable = True
    hidden = highlighted = frozenset()
    cursor_time = None
    suppressed = references = frozenset()

    def __init__(self, language="es", parent=None):
        super().__init__(language, parent)
        self.overrides = {}
        self.age_unit = "s"
        self.decimals = 2
        self.focus = StudyCheck()
        self.focus.toggled.connect(self.focusChanged)
        self.reference = QtWidgets.QPushButton()
        self.reference.clicked.connect(self._reference)
        self.reference.hide()
        self.focus.hide()
        self.box.insertWidget(self.box.indexOf(self.view), self.focus)
        self.box.insertWidget(self.box.indexOf(self.view), self.reference)
        self.clear_highlight = self._button(lambda: self._change(self.hidden, frozenset()))
        self.reset = self._button(self._reset)
        self.note = QtWidgets.QLabel()
        self.note.setStyleSheet("color: #a5bfd2;")
        self.note.setWordWrap(True)
        self.box.addWidget(self.note)
        self.set_language(language)

    def set_language(self, language):
        super().set_language(language)
        self.search.setPlaceholderText(self._text("Buscar en la leyenda…", "Search legend…"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.view.setAccessibleName(self._text("Visibilidad y resaltado", "Visibility and highlights"))
        self.only.setText(self._text("Solo resaltadas", "Highlights only"))
        self.focus.setText(self._text("Ocultar curvas de contexto", "Hide background curves"))
        self.focus.setToolTip(self._text("En la gráfica conserva las estadísticas y las individuales resaltadas.",
                                        "Keep statistics and highlighted individuals on the chart."))
        self.only.setToolTip(self._text("Filtra solo esta lista", "Filter this list only"))
        self.clear_highlight.setText(self._text("Quitar resaltado", "Clear highlights"))
        self.reset.setText(self._text("Restaurar vista", "Reset view"))
        self.reset.setToolTip(self._text("Mostrar todo y quitar filtros y resaltados",
                                         "Show everything and clear filters and highlights"))
        self.note.setText(self._text("Ocultar o resaltar series no cambia los cálculos.",
                                     "Hiding or highlighting series keeps the calculations unchanged."))

    def set_items(self, series: tuple[Series, ...], overrides: dict[str, CurveStyle]):
        self.overrides = dict(overrides)
        if series is self.model.items:
            self.view.viewport().update()
            return
        self.two_lines = any(item.kind != "event" for item in series)
        self.references = frozenset(item.key for item in series if item.reference)
        self.reference.setVisible(bool(self.references))
        self.focus.setVisible(any(item.kind == "individual" for item in series))
        self._load(series)
        self.hover_key = ""
        self._filter()

    def set_visual(self, hidden, highlighted, suppressed=frozenset(), focused=False):
        with QtCore.QSignalBlocker(self.focus):
            self.focus.setChecked(focused)
        if (hidden, highlighted, suppressed) == (self.hidden, self.highlighted, self.suppressed):
            return
        resort = highlighted != self.highlighted and len(self.model.items)*self.fontMetrics().height() > self.view.height()
        self.suppressed = suppressed
        self.hidden, self.highlighted = frozenset(hidden), frozenset(highlighted)
        if resort:
            current = self.view.currentIndex().data(Role.UserRole)
            self._filter()
            if current:
                row = next((r for r, i in enumerate(self.model.visible) if self.model.items[i].key == current), -1)
                if row >= 0:
                    self.view.setCurrentIndex(self.model.index(row))
        else:
            self._update_state()

    def set_cursor(self, t: float | None):
        # Lookup is lazy: only the rows painted in the viewport need samples.
        if self.cursor_time != t:
            self.cursor_time = t
            self.view.viewport().update()

    def set_hovered(self, key: str):
        if self.hover_key != key:
            self.hover_key = key
            self.view.viewport().update()

    def _hover(self, key):
        if self.hover_key != key:
            self.set_hovered(key)
            self.hovered.emit(key)

    def _change(self, hidden, highlighted):
        if (hidden, highlighted) != (self.hidden, self.highlighted):
            self.set_visual(hidden, highlighted, self.suppressed, self.focus.isChecked())
            self.visualChanged.emit(self.hidden, self.highlighted)

    def _reset(self):
        self.reset_filters()
        self.focus.setChecked(False)
        self._change(frozenset(), frozenset())

    def _reference(self):
        self._change(self.hidden - self.references, self.highlighted | self.references)

    def _checked(self, key):
        return key not in self.hidden and key not in self.suppressed

    def _set_checked(self, keys, checked):
        if checked and keys & self.suppressed and self.focus.isChecked():
            self.focus.setChecked(False)
        self._change(self.hidden - keys if checked else self.hidden | keys, self.highlighted)

    def _highlight(self, key):
        self._change(self.hidden, self.highlighted ^ {key})

    def _update_counts(self):
        total, shown = len(self.model.keys), len(self.model.visible)
        visible = total - len((self.hidden | self.suppressed) & self.model.keys)
        marked = len(self.highlighted & self.model.keys)
        visible_label = "visible" if visible == 1 else "visibles"
        focus_label = "resaltada" if marked == 1 else "resaltadas"
        matched, size, drawn, starred = map(self._count, (shown, total, visible, marked))
        self.counts.setText(self._text(f"{matched} de {size} · {drawn} {visible_label} · {starred} {focus_label}",
                                       f"{matched} of {size} · {drawn} visible · {starred} highlighted"))
        self.clear_highlight.setEnabled(marked > 0)
        self.reference.setText(self._text("★ Resaltar referencia grabada", "★ Highlight recorded reference"))

    def _action(self, x, rect):
        if x < rect.left() + 28:
            return "check"
        if self.editable and x > rect.right() - 24:
            return "edit"
        return "highlight"

    def _hint(self, action):
        if action == "check":
            return self._text("Mostrar u ocultar (Espacio)", "Show or hide (Space)")
        if action == "edit":
            return self._text("Editar estilo (F2)", "Edit style (F2)")
        return self._text("Activar o quitar el resaltado (Intro)", "Toggle highlight (Enter)")

    def _sample(self, item):
        if item.kind == "event" or self.cursor_time is None:
            return -1
        # A summary guide denotes a single result over the entire interval.
        if item.interval and item.x and item.x[0] <= self.cursor_time <= item.x[-1]:
            return 0
        # At a vertical jump, display the value after the update.
        i = bisect_right(item.x, self.cursor_time) - 1
        return i if i >= 0 and item.x[i] == self.cursor_time else -1

    def reading(self, item):
        if self.cursor_time is None or item.kind == "event":
            return self._detail(item)
        i = self._sample(item)
        if i < 0:
            return self._text("Sin muestra", "No sample")
        values = (item.low[i], item.high[i]) if item.kind in ("band", "ci") else (item.y[i],)
        if any(v is None or not isfinite(v) for v in values):
            return self._detail(item, compact=True)
        text = " – ".join(format_value(v, item.unit, self.language[:2], self.decimals, age_unit=self.age_unit,
                                         show_unit=j == len(values)-1) for j, v in enumerate(values))
        if item.kind != "individual" and i < len(item.details) and item.details[i].startswith("n="):
            text += "   " + item.details[i]
        return text

    def _detail(self, item, compact=False):
        unit = {"count": self._text("n.º", "count"), "fraction": "%"}.get(
            item.unit, item.unit)
        if unit == "s":
            unit = self.age_unit
        if self.cursor_time is None or item.kind == "event":
            context = item.caption if item.caption not in item.label and self.group.count() > 2 else ""
            return " · ".join(filter(None, (context, unit)))
        i = self._sample(item)
        if i < 0:
            return self._text("Sin muestra", "No sample")
        values = (item.low[i], item.high[i]) if item.kind in ("band", "ci") else (item.y[i],)
        if any(value is None or not isfinite(value) for value in values):
            missing = self._text("Sin valor", "Missing value")
            if item.kind == "individual" and i < len(item.details) and item.details[i]:
                return item.details[i] if compact else missing + " · " + item.details[i]
            return missing
        # Keep the round-trip value in the tooltip if a narrow row needs rounding.
        if item.unit == "s" and unit != "s":
            scaled = tuple(value / SECONDS[unit] for value in values)
            if any(not isfinite(y) or (x and abs(y) < 1e-308) for x, y in zip(values, scaled)):
                text = " – ".join(number(v, False, SECONDS[unit]) for v in values)
                return self._text(text.replace(".", ","), text) + " " + unit
            values = scaled
        if item.unit == "fraction":
            return " – ".join(format_value(v, item.unit, self.language[:2], exact=True) for v in values)
        text = " – ".join(map(str, values))
        return (self._text(text.replace(".", ","), text) + " " + unit).strip()

    def _tooltip(self, item):
        i = self._sample(item)
        detail = item.details[i] if 0 <= i < len(item.details) else ""
        if item.entity is not None and detail.startswith("n="):
            detail = self._text("Población · ", "Population · ") + detail
        value = self._detail(item)
        if detail and value.endswith(" · " + detail):
            detail = ""
        return "\n".join(dict.fromkeys(filter(None, (item.label, item.caption, value, detail,
                                                      item.group, item.key))))

    def _paint_controls(self, p, rect, source, item):
        checked = self._checked(item.key)
        accent = item.key in self.highlighted
        hover = item.key == self.hover_key
        style = curve_style(item, source, len(self.model.items), self.overrides.get(item.key), accent or hover)
        # Retain the actual encoding, with a legible swatch even in a dense plot.
        style = replace(style, opacity=max(.65, style.opacity) if checked else .33, size=min(14., style.size))
        p.save()
        p.translate(rect.left() + 14, rect.center().y())
        p.setPen(QtGui.QPen(QtGui.QColor("#afcddf" if checked else "#89a2b3"), 1.4))
        eye = QtGui.QPainterPath(QtCore.QPointF(-8, 0))
        eye.quadTo(0, -10, 8, 0)
        eye.quadTo(0, 10, -8, 0)
        p.drawPath(eye)
        if checked:
            p.drawEllipse(QtCore.QPointF(0, 0), 2., 2.)
        else:
            p.drawLine(-6, -6, 6, 6)
        p.translate(28, 0)
        p.setPen(curve_pen(style))
        if item.kind in ("band", "ci"):
            p.setBrush(band_brush(style, item.kind))
            p.drawRect(QtCore.QRectF(-11, -5, 22, 10))
        else:
            p.drawLine(-11, 0, 11, 0)
            draw_marker(p, QtCore.QPointF(), style)
        p.restore()
        p.save()
        p.translate(rect.right() - (35 if self.editable else 12), rect.center().y())
        color = QtGui.QColor("#ffcf62" if accent else "#87a2b8")
        p.setPen(QtGui.QPen(color, 1.3))
        if accent:
            p.setBrush(color)
        p.drawPolygon(QtGui.QPolygon([QtCore.QPoint(x, y) for x, y in (
            (0, -7), (2, -2), (7, -2), (3, 1), (4, 6), (0, 3), (-4, 6), (-3, 1), (-7, -2), (-2, -2))]))
        if not self.editable:
            p.restore()
            return rect.adjusted(59, 0, -26, 0)
        p.translate(24, 0)
        p.setPen(QtGui.QPen(QtGui.QColor("#9ebacd"), 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QtGui.QPolygon([QtCore.QPoint(x, y) for x, y in ((-6, 6), (-5, 2), (3, -6), (6, -3), (-2, 5))]))
        p.drawLine(1, -4, 4, -1)
        p.restore()
        return rect.adjusted(59, 0, -48, 0)
