"""One chart catalogue shared by the Analysis toolbar and the figure editor."""
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from .rc_common import bi


def _groups():
    return (
        ("GOSPA", ("gospa", "time", "box", "components", "stack", "mean", "paired",
                   "omitted_count", "omissions", "false_count", "false_tracks", "sensitivity", "cut")),
        (bi("Edad de la información (AoI)", "Age of information (AoI)"),
         ("aoi", "aoi_time", "aoi_box", "aoi_mean", "availability", "contributors")),
        (bi("Análisis por objeto", "Object analysis"),
         ("attribution", "object", "subset", "residual", "identity_changes")),
        (bi("Cronología", "Timeline"), ("events", "lifecycle")),
        (bi("Mapa y escenario", "Map and scenario"), ("map", "nominal", "schedule")),
    )


class _Families(W.QStyledItemDelegate):
    """Paint space between families without introducing pseudo-items into the model."""

    def __init__(self, combo, starts):
        super().__init__(combo)
        self.starts = starts

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), option.fontMetrics.height() + 8) +
                       (8 if index.row() in self.starts else 0))
        return size

    def paint(self, painter, option, index):
        if index.row() in self.starts:
            r = option.rect
            painter.save()
            painter.setPen(G.QPen(G.QColor("#547d87"), 1, C.Qt.PenStyle.DashLine))
            painter.drawLine(r.left()+6, r.top()+3, r.right()-6, r.top()+3)
            painter.restore()
            option = W.QStyleOptionViewItem(option)
            option.rect = r.adjusted(0, 8, 0, 0)
        super().paint(painter, option, index)


def group_combo(combo, keys):
    families = {key: i for i, (_, group) in enumerate(_groups()) for key in group}
    codes = [families.get(k) for k in keys]
    starts = {i for i in range(1, len(codes)) if codes[i] != codes[i-1]}
    previous = combo.itemDelegate()
    combo.setItemDelegate(_Families(combo, starts))
    if isinstance(previous, _Families):
        previous.deleteLater()
    view = combo.view()
    if isinstance(view, W.QListView):
        view.setUniformItemSizes(False)
    combo.setMaxVisibleItems(max(1, len(codes)))
    width = max((combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count())), default=0)
    view.setMinimumWidth(min(width + 44, combo.screen().availableGeometry().width()))


class _Category(W.QMenu):
    def event(self, event):
        if event.type() == C.QEvent.Type.ToolTip:
            action = self.actionAt(event.pos())
            if action and not action.isEnabled() and action.toolTip():
                W.QToolTip.showText(event.globalPos(), action.toolTip(), self, self.actionGeometry(action))
                return True
        return super().event(event)


class ChartOptions(tuple):
    def __new__(cls, pairs, reasons):
        obj = super().__new__(cls, pairs)
        obj.reasons = reasons
        return obj


def chart_menu(menu, options, activate):
    for action in menu.actions():
        if action.menu():
            action.menu().deleteLater()
    menu.clear()
    menu.setToolTipsVisible(True)
    labels = dict(options)

    def add(parent, key):
        action = parent.addAction(labels.pop(key))
        action.setData(key)
        action.setProperty("literal_action_text", True)
        reason = getattr(options, "reasons", {}).get(key)
        if reason:
            action.setEnabled(False)
            action.setToolTip(reason)
            action.setStatusTip(reason)
        else:
            action.triggered.connect(lambda checked=False: activate(key))

    for name, keys in _groups():
        if not any(k in labels for k in keys):
            continue
        category = _Category(name, menu)
        category.setToolTipsVisible(True)
        menu.addMenu(category)
        for key in keys:
            if key in labels:
                add(category, key)
    for key in tuple(labels):
        add(menu, key)
