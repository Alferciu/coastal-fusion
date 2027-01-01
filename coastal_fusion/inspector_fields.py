"""Wrapping Inspector field groups used by summaries and individual reports."""

from PySide6 import QtCore, QtWidgets

from .i18n import tr


def _label(text='', *, role='', selectable=False):
    label = QtWidgets.QLabel(text)
    label.setProperty('dynamic_text', True)
    label.setProperty('dynamic_tooltip', True)
    label.setProperty('inspector_role', role)
    label.setWordWrap(True)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
    label.setSizePolicy(policy)
    if selectable:
        label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class _Fields(QtWidgets.QWidget):
    """Two-column field group with stable, wrapping labels."""

    def __init__(self, *, provenance_inline=True, label_width=105):
        super().__init__()
        self.provenance_inline = provenance_inline
        self.label_width = label_width
        self.grid = QtWidgets.QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(1, 1)
        self.fields = {}
        self.keys = ()

    def show_rows(self, rows, guard, *, label_column=None):
        column_width = label_column or 0
        if self.grid.columnMinimumWidth(0) != column_width:
            self.grid.setColumnMinimumWidth(0, column_width)
            self.grid.setHorizontalSpacing(16 if column_width else 12)
        label_limit = label_column or self.label_width
        keys = tuple(row[0] for row in rows)
        if self.keys != keys:
            while self.grid.count():
                item = self.grid.takeAt(0)
                widget = item.widget()
                widget.hide()
                widget.deleteLater()
            self.fields.clear()
            for index, key in enumerate(keys):
                name = _label(role='field')
                value = _label(selectable=True)
                policy = name.sizePolicy()
                policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Preferred)
                name.setSizePolicy(policy)
                for widget in (name, value):
                    widget.installEventFilter(guard)
                self.grid.addWidget(name, index, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                self.grid.addWidget(value, index, 1, QtCore.Qt.AlignmentFlag.AlignTop)
                self.fields[key] = (name, value)
            self.keys = keys
        for key, columns, _ in rows:
            name, value = self.fields[key]
            title, text, origin, age = columns
            metadata = ' · '.join(v for v in (origin, f"{tr('Age')} {age}" if age and age != '—' else '') if v and v != '—')
            context = metadata if self.provenance_inline else ''
            displayed = ' · '.join(v for v in (text, context) if v) or '—'
            if name.text() != title or name.maximumWidth() != label_limit:
                name.setMaximumWidth(label_limit)
                name.setText(title)
                name.setMinimumWidth(min(label_limit, name.fontMetrics().horizontalAdvance(title) + 2))
            if value.text() != displayed:
                value.setText(displayed)
            help_text = getattr(title, 'exact', '')
            if not self.provenance_inline and metadata:
                help_text = '\n'.join(filter(None, (help_text, metadata)))
            exact = getattr(text, 'exact', '')
            if name.toolTip() != help_text:
                name.setToolTip(help_text)
            if value.toolTip() != (exact or help_text):
                value.setToolTip(exact or help_text)


def _section(title, *, provenance_inline=True, label_width=105):
    group = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(group)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    heading = _label(role='section')
    heading.setText(tr(title))
    layout.addWidget(heading)
    fields = _Fields(provenance_inline=provenance_inline, label_width=label_width)
    layout.addWidget(fields)
    return group, heading, fields


def _scroll(widget):
    scroll = QtWidgets.QScrollArea()
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(widget)
    return scroll
