"""Small shared Qt table and public-configuration display helpers."""
from copy import deepcopy
from PySide6 import QtWidgets
from .config import ScenarioConfig
from .i18n import tr


def _table(headers):
    table = QtWidgets.QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels([tr(name) for name in headers])
    table.setProperty("header_keys", headers)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _fill_table(table, rows):
    table.setRowCount(len(rows))
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            text = "—" if value is None else str(value)
            item = table.item(row, column)
            if item is None:
                table.setItem(row, column, QtWidgets.QTableWidgetItem(text))
            elif item.text() != text:
                item.setText(text)


def _public_config(content):
    """Hydrate the public display model, including a source-free waiting view."""
    if isinstance(content, ScenarioConfig):
        return deepcopy(content)
    data = deepcopy(content or {})
    data.setdefault("vessels", [])
    data.setdefault("sensors", [])
    return ScenarioConfig.from_dict(data)


def _button(text, slot):
    widget = QtWidgets.QPushButton(text)
    widget.clicked.connect(slot)
    return widget
