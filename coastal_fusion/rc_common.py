"""Shared analysis controls. Filtering never changes the population of a query."""
import unicodedata
from functools import lru_cache

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from .i18n import language

Qt = C.Qt


def bi(es, en):
    return es if language().startswith("es") else en


@lru_cache(maxsize=None)
def control_icon(key):
    """Draw controls independently of installed text fonts, including at high DPI."""
    pix = G.QPixmap(72, 72)
    pix.setDevicePixelRatio(3)
    pix.fill(Qt.transparent)
    with G.QPainter(pix) as p:
        p.setRenderHint(G.QPainter.Antialiasing)
        ink = G.QColor("#dbf5fc")
        pen = G.QPen(ink, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        paths = {"up": [(5,15),(12,8),(19,15)], "down": [(5,9),(12,16),(19,9)],
                 "fold": [(5,9),(12,16),(19,9)], "expand": [(9,5),(16,12),(9,19)],
                 "edit": [(5,15),(15,5),(19,9),(9,19),(4,20),(5,15)]}
        if key in paths:
            p.drawPolyline(G.QPolygonF([C.QPointF(*pt) for pt in paths[key]]))
        elif key == "close":
            p.drawLine(6,6,18,18)
            p.drawLine(6,18,18,6)
        elif key in ("maximize","restore"):
            if key == "restore":
                p.drawRect(8,4,12,12)
                p.setBrush(G.QColor("#112738"))
                p.drawRect(4,8,12,12)
            else:
                p.drawRect(4,4,16,16)
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(ink)
            if key == "more":
                for x in (5,12,19):
                    p.drawEllipse(C.QPointF(x,12),1.85,1.85)
            elif key == "pause":
                for x in (5,14):
                    p.drawRect(x,4,5,16)
            else:
                if key in ("next","play"):
                    p.translate(24,0)
                    p.scale(-1,1)
                if key != "play":
                    p.drawRect(2,5,3,14)
                for offset in ((6,14) if key=="start" else (5 if key=="play" else 7,)):
                    end = offset+8 if key=="start" else 19
                    p.drawPolygon(G.QPolygon([C.QPoint(offset,12),C.QPoint(end,4),C.QPoint(end,20)]))
    return G.QIcon(pix)


def _normal(text):
    return ''.join(ch for ch in unicodedata.normalize("NFD", str(text).casefold())
                   if not unicodedata.combining(ch)).strip()


class _Header(W.QToolButton):
    def __init__(self, title, child=False):
        super().__init__()
        self.setText(title)
        self.setProperty("dynamic_text", True)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        self.setFixedHeight(max(self.fontMetrics().height() + 10, 29 if child else 35))
        self.setStyleSheet("QToolButton{padding:0px 2px;text-align:left;background:transparent;"
                           "border:0;font-weight:600;color:#dcebf7} QToolButton:hover{background:#1b3447}"
                           "QToolButton:focus{border:1px solid #45beac}"
                           + ("" if child else "QToolButton:checked{color:#56dec7}"))
        self.toggled.connect(lambda b:self.setIcon(control_icon("fold" if b else "expand")))
        self.setIcon(control_icon("expand"))
        self.setToolTip(title)


class Fold(W.QWidget):
    def __init__(self, title, expanded=True, parent=None, *, child=False):
        super().__init__(parent)
        self.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Maximum)
        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = _Header(title, child)
        self.head = W.QHBoxLayout()
        self.head.setContentsMargins(0,0,4,0)
        self.head.setSpacing(3)
        self.head.addWidget(self.header, 1)
        outer.addLayout(self.head)
        self.body = W.QWidget()
        self.form = W.QVBoxLayout(self.body)
        self.form.setSpacing(4 if child else 6)
        self.form.setContentsMargins(*((5, 1, 3, 3) if child else (12, 3, 12, 10)))
        outer.addWidget(self.body)
        if not child:
            line = W.QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet("background:#263e51")
            outer.addWidget(line)
        self.header.toggled.connect(self.body.setVisible)
        self.setExpanded(expanded)

    def setExpanded(self, expanded):
        self.header.setChecked(bool(expanded))
        self.body.setVisible(bool(expanded))

    def isExpanded(self):
        return self.header.isChecked()


class _Items(C.QAbstractListModel):
    def __init__(self, owner):
        super().__init__(owner)
        self.rows = {}
        self.keys = []
        self.checked = set()
        self.disabled = {}
        self.tips = {}

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.keys)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.keys):
            return None
        key = self.keys[index.row()]
        if role in (Qt.ToolTipRole, Qt.AccessibleDescriptionRole):
            tip = self.disabled.get(key) or self.tips.get(key)
            if tip:
                return tip
        if role in (Qt.DisplayRole, Qt.ToolTipRole, Qt.AccessibleTextRole):
            return self.rows[key][0]
        if role == Qt.CheckStateRole:
            return Qt.Checked if key in self.checked else Qt.Unchecked
        if role == Qt.UserRole:
            return key

    def flags(self, index):
        if not index.isValid() or self.keys[index.row()] in self.disabled:
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable

    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid() or role != Qt.CheckStateRole:
            return False
        key = self.keys[index.row()]
        checked = value in (Qt.Checked, Qt.Checked.value)
        if checked != (key in self.checked):
            self.parent().toggle(index)
        return True


class _CheckRow(W.QStyledItemDelegate):
    def sizeHint(self, option, index):
        return C.QSize(100, max(27, option.fontMetrics.height()+9))

    def editorEvent(self, event, model, option, index):
        # The list owns the whole row. Don't toggle twice on the indicator.
        return False

    def paint(self, painter, opt, idx):
        painter.save()
        if not opt.state & W.QStyle.State_Enabled:
            painter.setOpacity(.48)
        painter.setRenderHint(G.QPainter.Antialiasing)
        r = opt.rect
        if opt.state & (W.QStyle.State_MouseOver | W.QStyle.State_HasFocus):
            painter.fillRect(r,G.QColor('#1b394e'))
        checked = idx.data(Qt.CheckStateRole) == Qt.Checked
        x,y = r.left()+4,r.center().y()-7
        painter.setPen(G.QColor('#50e0c3' if checked else '#7191a9'))
        painter.setBrush(G.QColor('#50e0c3' if checked else '#0c1926'))
        painter.drawRoundedRect(C.QRectF(x,y,14,14),2.5,2.5)
        if checked:
            painter.setPen(G.QPen(G.QColor('#0d2b37'),1.8))
            painter.drawPolyline(G.QPolygonF([C.QPointF(x+3,y+7),C.QPointF(x+6,y+10),C.QPointF(x+11,y+4)]))
        painter.setPen(G.QColor('#e1edf6' if checked else '#c1d5e4'))
        text_rect = r.adjusted(27,0,-2,0)
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         opt.fontMetrics.elidedText(idx.data(),Qt.ElideRight,text_rect.width()))
        painter.restore()


class _List(W.QListView):
    def viewportEvent(self, event):
        # A disabled item does not accept selection, but its reason must remain
        # discoverable. Handle help before Qt's enabled-item delegate checks.
        if event.type() == C.QEvent.ToolTip:
            index = self.indexAt(event.pos())
            if index.isValid() and (tip := index.data(Qt.ToolTipRole)):
                W.QToolTip.showText(event.globalPos(), tip, self.viewport(), self.visualRect(index))
                event.accept()
                return True
        return super().viewportEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            if self.currentIndex().isValid():
                self.clicked.emit(self.currentIndex())
            event.accept()
        else:
            super().keyPressEvent(event)


class Checks(Fold):
    """Stable keys, a viewport-sized number of delegates, one filtered action row."""

    changed = C.Signal()

    def __init__(self, title, items=(), selected=(), expanded=True, parent=None):
        super().__init__(title, expanded, parent, child=True)
        self.counter = W.QLabel()
        self.counter.setProperty("dynamic_text", True)
        self.counter.setStyleSheet("color:#a7c3d6;font-size:12px")
        self.head.addWidget(self.counter)
        self.model = _Items(self)
        self.search = W.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(bi("Buscar…","Search…"))
        self.search.setAccessibleName(bi("Buscar en ","Search in ") + title)
        self.only = W.QCheckBox(bi("Solo seleccionadas","Selected only"))
        self.only.setProperty("dynamic_text", True)
        self.view = _List()
        self.view.setAccessibleName(title)
        self.view.setUniformItemSizes(True)
        self.view.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.view.setSelectionMode(W.QAbstractItemView.NoSelection)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setMouseTracking(True)
        self.view.setStyleSheet("QListView{background:transparent;border:0;padding:0;outline:none}")
        self.view.setModel(self.model)
        self.view.setItemDelegate(_CheckRow(self.view))
        self.view.clicked.connect(self.toggle)
        self.empty = W.QLabel()
        self.empty.setProperty("dynamic_text", True)
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setStyleSheet('color:#a6bace')
        self.empty.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Ignored)
        self.stack = W.QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.empty)
        self.stack.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        for obj in (self.search,self.only):
            self.form.addWidget(obj)
        self.actions = W.QHBoxLayout()
        self.actions.setSpacing(0)
        self.mark, self.unmark, self.invert = W.QPushButton(),W.QPushButton(),W.QPushButton()
        for b in (self.mark,self.unmark,self.invert):
            b.setAutoDefault(False)
            b.setProperty('dynamic_text',True)
            b.setProperty('dynamic_tooltip',True)
            b.setFixedHeight(25)
            b.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
            b.setStyleSheet('QPushButton{border:none;background:transparent;color:#5ee3d0;'
                            'font-size:12px;padding:0 1px;min-height:0;text-align:center}'
                            'QPushButton:disabled{color:#7991a2}'
                            'QPushButton:hover:enabled,QPushButton:focus{background:#1c394b}')
            self.actions.addWidget(b,1)
        self.form.addLayout(self.actions)
        self.form.addWidget(self.stack)
        self.view.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical{background:#0b1b2b;width:12px;margin:0}"
            "QScrollBar::handle:vertical{background:#408987;min-height:15px;border-radius:4px}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}")
        self.invert.clicked.connect(lambda:self._bulk(None))
        self.mark.clicked.connect(lambda:self._bulk(True))
        self.unmark.clicked.connect(lambda:self._bulk(False))
        self.search.textChanged.connect(self._filter)
        self.only.toggled.connect(self._filter)
        self.set_items(items,selected)

    def selected(self):
        return tuple(k for k in self.model.rows if k in self.model.checked)

    def set_items(self, items, selected=None):
        m=self.model
        new = {k:(str(name),_normal(' '.join(map(str,(k,name,*aliases)))))
               for k,name,*aliases in items}
        m.rows = new
        m.checked = set(m.checked if selected is None else selected).intersection(new).difference(m.disabled)
        self._filter()

    def set_disabled(self, reasons):
        self.model.disabled = dict(reasons)
        self.model.checked.difference_update(reasons)
        self._filter()

    def set_tips(self, tips):
        model = self.model
        model.tips = dict(tips)
        if model.rowCount():
            model.dataChanged.emit(model.index(0), model.index(model.rowCount()-1),
                                   [Qt.ToolTipRole, Qt.AccessibleDescriptionRole])

    def set_selected(self, keys):
        m=self.model
        updated=set(keys).intersection(m.rows).difference(m.disabled)
        if updated != m.checked:
            m.checked=updated
            self._filter()
            self.changed.emit()

    def _layout(self):
        rows=len(self.model.rows)
        row_height=max(27,self.view.fontMetrics().height()+9)
        capacity=max(6, int(self.window().height()*.22)//row_height)
        large=rows>capacity or self.only.isChecked() or bool(self.search.text())
        self.stack.setFixedHeight(row_height*max(1,min(capacity,rows)))
        self.search.setVisible(large)
        self.only.setVisible(large)
        self._labels()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout()

    def showEvent(self, event):
        super().showEvent(event)
        self._layout()

    def _labels(self):
        count=len(self.available)
        filtered=bool(self.search.text().strip())
        only=self.only.isChecked()
        for b,caption,full in (
                (self.mark,bi("Todas","All"),bi("Seleccionar","Select")),
                (self.unmark,bi("Ninguna","None"),bi("Desmarcar","Deselect")),
                (self.invert,bi("Invertir","Invert"),bi("Invertir selección","Invert selection"))):
            scope = bi("visibles","visible") if only or filtered else bi("en la lista","in the list")
            text = f"{full} · {count} {scope}"
            b.setText(caption)
            b.setToolTip(text)
            b.setAccessibleName(text)

    def _filter(self,*_, focus=None):
        query=_normal(self.search.text())
        m=self.model
        pos=self.view.verticalScrollBar().value()
        m.beginResetModel()
        m.keys=[k for k,(_,s) in m.rows.items() if (not query or query in s)
                and (not self.only.isChecked() or k in m.checked)]
        self.available = [k for k in m.keys if k not in m.disabled] if m.disabled else m.keys
        m.endResetModel()
        self._layout()
        self.view.verticalScrollBar().setValue(pos)
        self.empty.setText(bi('No hay elementos seleccionados','No selected items')
                           if self.only.isChecked() and not m.checked else bi('Sin coincidencias','No matches'))
        self.stack.setCurrentIndex(0 if m.keys else 1)
        if focus is not None:
            if m.keys:
                self.view.setCurrentIndex(m.index(min(len(m.keys)-1,focus)))
            else:
                self.only.setFocus()
        self._status()

    def _status(self):
        m=self.model
        summary = f'{len(m.checked)} '+bi('de','of')+f' {len(m.rows)}'
        if self.search.text().strip() or self.only.isChecked():
            summary += f' · {len(m.keys)} ' + bi('visibles','visible')
        self.counter.setText(summary)
        self.invert.setEnabled(bool(self.available))
        self.header.setAccessibleName(self.header.text()+' '+self.counter.text())
        self.mark.setEnabled(not m.checked.issuperset(self.available))
        self.unmark.setEnabled(not m.checked.isdisjoint(self.available))

    def toggle(self,index):
        if not index.isValid():
            return
        m=self.model
        if m.keys[index.row()] in m.disabled:
            return
        m.checked.symmetric_difference_update([m.keys[index.row()]])
        if self.only.isChecked():
            self._filter(focus=index.row())
        else:
            m.dataChanged.emit(index,index,[Qt.CheckStateRole])
            self._status()
        self.changed.emit()

    def _bulk(self,on):
        m=self.model
        if on is None:
            m.checked.symmetric_difference_update(self.available)
        elif on:
            m.checked.update(self.available)
        else:
            m.checked.difference_update(self.available)
        if self.only.isChecked():
            self._filter(focus=0)
        else:
            if m.keys:
                m.dataChanged.emit(m.index(0),m.index(len(m.keys)-1),[Qt.CheckStateRole])
            self._status()
        self.changed.emit()
