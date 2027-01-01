"""Legend options for the active chart of a publication."""
from dataclasses import replace

from PySide6 import QtCore as C, QtWidgets as W

from .figure_plot import aoi_pairs
from .rc_common import bi

Qt = C.Qt


class _Entries(C.QAbstractTableModel):
    """Edit a transaction by stable series key, even while filtering the rows."""

    def __init__(self, tile, series, lang):
        super().__init__()
        self.tile = tile
        self.series = series
        self.pairs = aoi_pairs(tile, series, lang)
        self.aliases = dict(tile.legend_aliases)
        self.groups = dict(tile.legend_groups)
        self.hidden = set(tile.legend_hidden)
        self.rows = []
        self.headers = (bi("Serie", "Series"), bi("Nombre visible", "Display name"),
                        bi("Grupo", "Group"), bi("Mostrar", "Show"))

    def change_mode(self, mode):
        self.beginResetModel()
        self.mode = mode
        paired = self.pairs if mode == "paired" else {}
        curves = {k for k, _ in paired.values()}
        self.rows = [(s, paired[s.key][1] if s.key in paired else s.label)
                     for s in self.series if s.key not in curves]
        self.endResetModel()

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=C.QModelIndex()):
        return len(self.headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]

    def _can_group(self, s):
        return (self.mode == "custom" and s.kind == "individual" and not s.reference
                and s.key not in self.tile.panel.highlighted)

    def flags(self, index):
        flags = super().flags(index)
        if not index.isValid():
            return flags
        s = self.rows[index.row()][0]
        if index.column() == 3:
            return flags | Qt.ItemIsUserCheckable
        if index.column() == 1 or index.column() == 2 and self._can_group(s):
            return flags | Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        s, label = self.rows[index.row()]
        col = index.column()
        if col == 3 and role == Qt.CheckStateRole:
            return Qt.Unchecked if s.key in self.hidden else Qt.Checked
        if role == Qt.ToolTipRole:
            return s.label
        if role in (Qt.DisplayRole, Qt.EditRole):
            if col == 0:
                return label
            if col == 1:
                return self.aliases.get(s.key, "")
            if col == 2:
                return self.groups.get(s.key, "") if self._can_group(s) else "—"

    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid():
            return False
        key = self.rows[index.row()][0].key
        if role == Qt.CheckStateRole and index.column() == 3:
            if value in (Qt.Checked, Qt.Checked.value):
                self.hidden.discard(key)
            else:
                self.hidden.add(key)
        elif role == Qt.EditRole and self.flags(index) & Qt.ItemIsEditable:
            target = self.aliases if index.column() == 1 else self.groups
            if value.strip():
                target[key] = value.strip()
            else:
                target.pop(key, None)
        else:
            return False
        self.dataChanged.emit(index, index)
        return True


class LegendDialog(W.QDialog):
    def __init__(self, parent, tile, data, language):
        super().__init__(parent)
        self.setWindowTitle(bi("Personalizar leyenda", "Customize legend"))
        self.resize(800, 420)
        panel = tile.panel
        series = [s for s in data.series if s.key not in panel.hidden
                  and (panel.style.bands or s.kind not in ("band", "ci"))
                  and (not panel.context_only or s.kind != "individual" or s.key in panel.highlighted)]
        self.entries = _Entries(tile, series, language)
        layout = W.QVBoxLayout(self)
        top = W.QHBoxLayout()
        layout.addLayout(top)
        top.addWidget(W.QLabel(bi("Modo", "Mode")))
        self.mode = W.QComboBox()
        for key, name in (("auto", bi("Automática", "Automatic")),
                          ("individual", bi("Individual", "Individual")),
                          ("paired", bi("Por atributo de AoI", "By AoI attribute")),
                          ("grouped", bi("Agrupada", "Grouped")),
                          ("custom", bi("Personalizada", "Custom"))):
            if key != "paired" or self.entries.pairs or tile.legend_mode == key:
                self.mode.addItem(name, key)
        self.mode.setCurrentIndex(self.mode.findData(tile.legend_mode))
        top.addWidget(self.mode)
        self.search = W.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(bi("Buscar serie o nombre…", "Search series or name…"))
        top.addWidget(self.search, 1)
        self.hint = W.QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.proxy = C.QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.entries)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.search.textChanged.connect(self.proxy.setFilterFixedString)
        self.table = W.QTableView()
        self.table.setModel(self.proxy)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, W.QHeaderView.Stretch)
        head.resizeSection(1, 200)
        head.resizeSection(2, 160)
        head.resizeSection(3, 92)
        layout.addWidget(self.table)
        tip = W.QLabel(bi("Doble clic para editar. Un nombre vacío conserva el original. Desmarcar solo oculta la entrada.",
                          "Double-click to edit. A blank name keeps the original. Unchecking only hides the entry."))
        tip.setWordWrap(True)
        layout.addWidget(tip)
        buttons = W.QDialogButtonBox()
        self.reset = buttons.addButton(bi("Restablecer", "Reset"), W.QDialogButtonBox.ResetRole)
        self.reset.clicked.connect(self._reset)
        buttons.addButton(bi("Cancelar", "Cancel"), W.QDialogButtonBox.RejectRole)
        buttons.addButton(bi("Aceptar", "OK"), W.QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.mode.currentIndexChanged.connect(self._update)
        self._update()

    def _update(self):
        mode = self.mode.currentData()
        self.entries.change_mode(mode)
        self.table.setColumnHidden(2, mode != "custom")
        self.hint.setText({
            "paired": bi("Un marcador y una línea por pareja de la misma traza, atributo y ejecución. Las medias van aparte.",
                         "One marker and line per matching track, attribute and run. Means remain separate."),
            "grouped": bi("Las trazas de contexto comparten nombre y estilo. Usa Individual para nombrarlas por separado.",
                          "Context tracks share a name and style. Choose Individual to name them separately."),
            "custom": bi("Escribe el mismo grupo para compartir nombre y estilo. El grupo prevalece sobre el nombre individual.",
                         "Use the same group to share a name and style. A group overrides the individual name."),
            "auto": bi("Si falta espacio, las trazas de contexto pueden agruparse.",
                       "Context tracks may be grouped if space is limited."),
        }.get(mode, bi("Una entrada por serie.", "One entry per series.")))

    def _reset(self):
        self.entries.aliases.clear()
        self.entries.groups.clear()
        self.entries.hidden.clear()
        self.search.clear()
        self.mode.setCurrentIndex(0)
        self._update()

    def result_tile(self):
        e = self.entries
        return replace(e.tile, legend_mode=e.mode, legend_aliases=tuple(e.aliases.items()),
                       legend_groups=tuple(e.groups.items()), legend_hidden=tuple(sorted(e.hidden)))


def customize_legend(owner):
    if owner.busy or not owner.prepared or owner.prepared.figure != owner.figure:
        return
    tiles = list(owner.figure.tiles)
    i = owner.index
    dialog = LegendDialog(owner, tiles[i], owner.prepared.data[i], owner.figure.language)
    if dialog.exec():
        tiles[i] = dialog.result_tile()
        owner._edit(tiles=tuple(tiles))
