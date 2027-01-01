"""Virtual, numerically sortable views of the recorded batch statistics."""

from PySide6 import QtCore, QtWidgets

from .analysis_comparison import variant_label
from .i18n import language, tr


_METRIC_LABELS = {
    "gospa": "Total GOSPA",
    "localisation": "Localisation",
    "missed": "Omissions",
    "false": "False tracks",
    "aoi_position_s": "Position AoI",
    "aoi_radar_position_s": "Radar position AoI",
    "aoi_ais_position_s": "AIS position AoI",
    "aoi_ais_identity_s": "AIS identity AoI",
    "aoi_eoir_classification_s": "EO/IR classification AoI",
    "availability_position": "Position available",
    "availability_radar_position": "Radar position available",
    "availability_ais_position": "AIS position available",
    "availability_ais_identity": "AIS identity available",
    "availability_eoir_classification": "EO/IR classification available",
    "matched_fraction": "Matched reference fraction",
    "matched_samples": "Matched reference samples",
    "truth_samples": "Reference samples",
    "unmatched_confirmed_samples": "Unmatched confirmed samples",
    "matched_segments": "Matched segments",
    "id_changes": "Track identifier changes",
    "consecutive_id_changes": "Consecutive identifier changes",
    "same_id_returns_after_gap": "Returns with the same identifier",
}


def metric_label(key):
    return tr(_METRIC_LABELS.get(key, key))


def _variant_name(identifier):
    policy, _, seconds = identifier.partition("-")
    if identifier == "immediate":
        return variant_label({"policy": "immediate"})
    try:
        period = float(seconds)
    except ValueError:
        return identifier
    if policy == "available":
        return variant_label({"policy": "available", "group_wait": period})
    if policy == "cycles":
        return variant_label({"policy": "reference", "cycle_period": period})
    return identifier


class BatchTableModel(QtCore.QAbstractTableModel):
    """Keep the original numbers available to the sorter and tooltips."""

    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = columns
        self.rows = ()
        self.locale = QtCore.QLocale()

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = tuple(rows)
        self.locale = QtCore.QLocale("es_ES" if language() == "es_ES" else "en_GB")
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if 0 <= section < len(self.columns) and orientation == QtCore.Qt.Orientation.Horizontal:
            field, title = self.columns[section]
            if role == QtCore.Qt.ItemDataRole.DisplayRole:
                return tr(title)
            if role == QtCore.Qt.ItemDataRole.ToolTipRole and field == "sample_std":
                return tr("Dispersion across valid seeds or paired differences, in the same units as the metric.")
        return None

    def _value(self, row, field):
        if field == "interval":
            low, high = row["ci95_low"], row["ci95_high"]
            return (low, high) if low is not None and high is not None else None
        value = row[field]
        if field == "metric":
            return metric_label(value)
        if field in ("variant", "baseline"):
            return _variant_name(value)
        if field == "unit":
            return tr({"count": "Count", "fraction": "Proportion"}.get(value, value))
        return value

    def _text(self, value, precision):
        if value is None:
            return "—"
        if isinstance(value, tuple):
            low, high = (self.locale.toString(float(bound), "g", precision) for bound in value)
            return f"[{low} … {high}]"
        if isinstance(value, float):
            return self.locale.toString(value, "g", precision)
        return str(value)

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        roles = QtCore.Qt.ItemDataRole
        field = self.columns[index.column()][0]
        if role in (roles.DisplayRole, roles.ToolTipRole, roles.UserRole):
            value = self._value(self.rows[index.row()], field)
            if role == roles.UserRole:
                return value[0] if isinstance(value, tuple) else value
            return self._text(value, 15 if role == roles.ToolTipRole else 6)
        if role == roles.TextAlignmentRole and field not in ("metric", "variant", "baseline", "unit"):
            return QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        return None


def batch_table(columns, parent):
    table = QtWidgets.QTableView(parent)
    model = BatchTableModel(columns, table)
    sorted_model = QtCore.QSortFilterProxyModel(table)
    sorted_model.setSourceModel(model)
    sorted_model.setSortRole(QtCore.Qt.ItemDataRole.UserRole)
    sorted_model.setSortCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
    table.setModel(sorted_model)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    header = table.horizontalHeader()
    header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
    header.setResizeContentsPrecision(60)
    header.setStretchLastSection(True)
    table.setSortingEnabled(True)
    table.sortByColumn(-1, QtCore.Qt.SortOrder.AscendingOrder)
    return table, model
