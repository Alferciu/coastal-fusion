"""Collapsible, scrollable figure inspector. Editing never mutates a study panel."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets as W
from PySide6.QtGui import QColor, QFont

from .figure_annotations import note_label
from .figure_map import MapEditor
from .figure_models import change_tile
from .study_controls import Group, real
from .study_format import format_time
from .study_panels import tool

Qt = QtCore.Qt


def select(items):
    box = W.QComboBox()
    box.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    for value, label in items:
        box.addItem(label, value)
    return box


def row(layout, *items):
    line = W.QHBoxLayout()
    line.setSpacing(6)
    for item in items:
        line.addWidget(W.QLabel(item) if isinstance(item, str) else item)
    layout.addLayout(line)
    return line


def textfield(hint=""):
    edit = W.QLineEdit()
    edit.setPlaceholderText(hint)
    edit.setMinimumWidth(28)
    edit.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    return edit


class Inspector(W.QScrollArea):
    def __init__(self, owner, scopes):
        super().__init__()
        self.owner = owner
        self.t = t = owner.t
        self.scopes = scopes
        self.setWidgetResizable(True)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setMinimumWidth(303)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        content = W.QWidget()
        self.setWidget(content)
        self.box = W.QVBoxLayout(content)
        self.box.setContentsMargins(5, 5, 5, 5)
        self.box.setSpacing(7)
        self.groups = {}
        self.fields = {}
        self.checks = {}
        self._composition()
        self._dimensions()
        self._titles()
        self._axes()
        self._style()
        self._notes()
        self._maps()
        self._formats()
        self.box.addStretch(1)

    def group(self, key, title, expanded=False):
        group = self.groups[key] = Group(self.box, title)
        group.head.setChecked(expanded)
        return group.content

    def field(self, name, placeholder=""):
        self.fields[name] = field = textfield(placeholder)
        return field

    def check(self, name, label):
        self.checks[name] = check = W.QCheckBox(label)
        return check

    def _composition(self):
        t, w = self.t, self.owner
        box = self.group("composition", t("Composición", "Composition"), True)
        self.panels = W.QListWidget()
        self.panels.setAlternatingRowColors(True)
        self.panels.setTextElideMode(Qt.ElideRight)
        self.panels.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.panels.setFixedHeight(112)
        self.panels.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.panels.currentRowChanged.connect(w.select_tile)
        box.addWidget(self.panels)
        buttons = W.QHBoxLayout()
        box.addLayout(buttons)
        self.add = tool(buttons, t("+ Panel ▾", "+ Panel ▾"), t("Añadir desde el estudio", "Add from study"))
        menu = W.QMenu(self.add)
        self.add.setMenu(menu)
        self.add.setPopupMode(W.QToolButton.InstantPopup)
        menu.aboutToShow.connect(w.build_menu)
        self.map_btn = tool(buttons, t("+ Mapa", "+ Map"), t("Nueva escena", "New scene"), w.add_map)
        self.map_btn.setEnabled(bool(self.scopes))
        buttons.addStretch(1)
        for label, tip, action in (
                ("↑", t("Subir", "Move up"), lambda: w.operate("up")),
                ("↓", t("Bajar", "Move down"), lambda: w.operate("down")),
                ("⧉", t("Duplicar", "Duplicate"), lambda: w.operate("duplicate")),
                ("×", t("Quitar", "Remove"), lambda: w.operate("remove"))):
            tool(buttons, label, tip, action)
        box = self.group("layout", t("Paneles y distribución", "Panels and layout"))
        self.mode = select((("v", t("Vertical", "Vertical")), ("h", t("Horizontal", "Horizontal")),
                            ("grid", t("Cuadrícula", "Grid"))))
        row(box, self.mode, t("Columnas", "Columns"), self.field("columns"))
        self.mode.currentIndexChanged.connect(self.layout_mode)
        row(box, t("Columnas de este panel", "This panel spans"), self.field("span"))
        hint = t("Pesos separados por espacios · vacío = iguales", "Space-separated weights · blank = equal")
        label = W.QLabel(hint)
        label.setObjectName("studyHint")
        label.setWordWrap(True)
        box.addWidget(label)
        row(box, t("Filas", "Rows"), self.field("rows", "1  1  0.7"))
        row(box, t("Columnas", "Columns"), self.field("widths", "1  1"))
        row(box, t("Margen (mm)", "Margin (mm)"), self.field("margin"),
            t("Espacio", "Gap"), self.field("gap"))

    def layout_mode(self):
        for name in ("columns", "span"):
            self.fields[name].setEnabled(self.mode.currentData() == "grid")

    def _dimensions(self):
        t = self.t
        box = self.group("dimensions", t("Dimensiones", "Dimensions"), True)
        self.preset = select(((0, t("Medidas libres", "Custom dimensions")),
                              (155, t("Ancho de texto · 155 mm", "Text width · 155 mm")),
                              (85, t("Columna · 85 mm", "Column · 85 mm")),
                              (180, t("Ancho · 180 mm", "Wide · 180 mm"))))
        self.preset.activated.connect(lambda: self.set_width(self.preset.currentData()))
        box.addWidget(self.preset)
        row(box, t("Ancho", "Width"), self.field("width"), t("Alto", "Height"), self.field("height"), "mm")
        self.ratio = select(((0, t("Proporción libre", "Free aspect ratio")), (1., "1 ∶ 1"),
                             (4/3, "4 ∶ 3"), (3/2, "3 ∶ 2"), (16/9, "16 ∶ 9"), (3/4, "3 ∶ 4"), (2/3, "2 ∶ 3")))
        box.addWidget(self.ratio)
        self.ratio.activated.connect(self.resize_height)
        self.fields["width"].editingFinished.connect(self.resize_height)
        self.fields["height"].textEdited.connect(lambda: self.ratio.setCurrentIndex(0))

    def set_width(self, value):
        if value:
            self.fields["width"].setText(str(value))
            self.resize_height()

    def resize_height(self):
        try:
            width = real(self.fields["width"].text())
            self.preset.setCurrentIndex(max(0, self.preset.findData(width)))
            if self.ratio.currentData():
                self.fields["height"].setText(self.fmt(width/self.ratio.currentData()))
        except ValueError:
            pass

    def _titles(self):
        t = self.t
        box = self.group("titles", t("Títulos y etiquetas", "Titles and labels"))
        for key, name in (("title", t("Título general", "Main title")), ("subtitle", t("Subtítulo", "Subtitle")),
                          ("caption", t("Título del panel", "Panel title"))):
            row(box, name, self.field(key))
        box.addWidget(self.check("letters", t("Identificar paneles (a), (b)…", "Label panels (a), (b)…")))
        box.addWidget(self.check("provenance", t("Mostrar ejecución en la figura", "Show run in figure")))

    def _axes(self):
        t = self.t
        box = self.group("axes", t("Ejes y escalas", "Axes and scales"))
        hint = t("Usa el mismo nombre para vincular ejes. Déjalo vacío para separar. "
                 "Los límites Y se escriben en unidades originales.",
                 "Match names to link axes. Clear to unlink. Enter Y limits in original units.")
        label = W.QLabel(hint)
        label.setWordWrap(True)
        label.setObjectName("studyHint")
        box.addWidget(label)
        row(box, t("Grupo X", "X group"), self.field("x_group"), t("Grupo Y", "Y group"), self.field("y_group"))
        self.scale_actions = W.QPushButton(t("Escalas Y de la figura", "Figure Y scales"))
        menu = W.QMenu(self.scale_actions)
        self.scale_actions.setMenu(menu)
        for action, name in (("all", t("Agrupar por magnitud y unidad", "Group by quantity and unit")),
                             ("selected", t("Vincular compatibles con este panel", "Link peers of this panel")),
                             ("reset", t("Separar todos los ejes Y", "Unlink all Y axes"))):
            entry = menu.addAction(name)
            entry.triggered.connect(lambda checked=False, mode=action: self.owner.scale_groups(mode))
            if action == "selected":
                self.link_peers = entry
        box.addWidget(self.scale_actions)
        self.window_label = W.QLabel()
        self.window_row = row(box, self.window_label, self.field("start"), "–", self.field("end"))
        self.time = select(zip(("s","ms","hms","milliseconds","min","h"), ("s","mm:ss","hh:mm:ss","ms","min","h")))
        self.clock = select((("publication", t("Publicación", "Publication")), ("simulation", t("Simulación", "Simulation")),
                             ("event", t("Eventos", "Events")), ("observation", t("Observación", "Observation")),
                             ("reception", t("Recepción", "Reception")), ("incorporation", t("Incorporación", "Incorporation"))))
        self.clock_row = row(box, "X", self.clock, self.time)
        box.addWidget(self.check("relative", t("Tiempo relativo a la ventana", "Window-relative time")))
        row(box, "Y", self.field("low", t("Mín. auto", "Auto min")), "–", self.field("high", t("Máx. auto", "Auto max")))
        for key, axis in (("x_label","X"),("y_label","Y")):
            row(box, axis, self.field(key, t("Etiqueta automática", "Automatic axis label")))
        self.age = select((key, key) for key in ("s","ms","min","h"))
        row(box, t("AoI", "AoI"), self.age, self.check("percentage", t("Porcentaje", "Percent")))
        row(box, self.check("grid", t("Cuadrícula", "Grid")), self.check("show_unit", t("Unidades", "Units")))
        row(box, t("Decimales", "Decimals"), self.field("decimals"), t("Divisiones", "Ticks"), self.field("ticks"))
        box = self.group("legend", t("Leyendas", "Legends"))
        self.legend = select((("top", t("Arriba", "Above")), ("bottom", t("Abajo", "Below")),
                              ("right", t("Derecha", "Right")), ("none", t("Oculta", "Hidden"))))
        row(box, t("Posición", "Position"), self.legend)
        self.legend_mode = select((("auto", t("Automática", "Automatic")),
                                   ("individual", t("Individual", "Individual")),
                                   ("grouped", t("Agrupada", "Grouped")),
                                   ("custom", t("Personalizada", "Custom"))))
        self.legend_heading = W.QLabel(t("Entradas", "Entries"))
        row(box, self.legend_heading, self.legend_mode)
        self.custom = W.QPushButton(t("Asignar grupos de series…", "Assign series groups…"))
        self.legend_mode.currentIndexChanged.connect(self._buttons)
        self.custom.clicked.connect(self._assign)
        box.addWidget(self.custom)
        box.addWidget(self.check("shared_legend", t("Compartir si son compatibles", "Share if compatible")))
        box.addWidget(self.check("bands", t("Mostrar bandas", "Show bands")))

    def _style(self):
        t = self.t
        box = self.group("style", t("Estilo de publicación", "Publication style"), True)
        self.theme = select(((0, t("Académico · fondo blanco", "Academic · white")),
                             (1, t("Presentación · fondo oscuro", "Presentation · dark"))))
        box.addWidget(self.theme)
        self.font_box = W.QFontComboBox()
        self.font_box.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        row(box, self.font_box, self.field("font_size"), "pt")
        row(box, t("Línea", "Line"), self.field("line_width"), t("Marca", "Marker"), self.field("marker_size"), "pt")
        row(box, t("Cada n muestras", "Every n samples"), self.field("marker_every"), t("0 = auto", "0 = auto"))
        row(box, t("Opacidad de banda", "Band opacity"), self.field("alpha"))
        row(box, t("Paleta", "Palette"), self.field("palette", "#175585  #BD4A22  …"))

    def _notes(self):
        t = self.t
        box = self.group("notes", t("Anotaciones y eventos", "Annotations and events"))
        self.event_labels = select((("time", t("Instantes y contexto", "Times and context")),
                                    ("detail", t("Solo detalles", "Details only")),
                                    ("both", t("Instantes y detalles", "Times and details")),
                                    ("none", t("Sin rótulos automáticos", "No automatic labels"))))
        self.stamps = W.QPushButton(t("Elegir eventos que se rotulan…", "Choose events to label…"))
        self.stamps.clicked.connect(self._choose)
        box.addWidget(self.event_labels)
        box.addWidget(self.stamps)
        box.addWidget(self.check("separate_lanes", t("Separar grupos de carriles", "Separate lane groups")))
        self.notes = W.QListWidget()
        self.notes.setFixedHeight(93)
        self.notes.itemDoubleClicked.connect(lambda: self.owner.note("edit"))
        box.addWidget(self.notes)
        line = W.QHBoxLayout()
        box.addLayout(line)
        for label, kind in ((t("Añadir", "Add"),"add"), (t("Editar", "Edit"),"edit"), (t("Quitar", "Remove"),"remove")):
            tool(line, label, label, lambda on=False, op=kind: self.owner.note(op))

    def _buttons(self):
        tile = self.owner.figure.tiles[self.owner.index]
        family = "time"
        if tile.experiment:
            from .campaign_view import decode
            family = decode(tile.experiment)[1].family
        self.window_label.setText(self.t("Cortes (m)","Cutoffs (m)") if family=="cut" else
                                  self.t("Vista (s)","View (s)"))
        for line,show in ((self.window_row, family in ("cut","time")),(self.clock_row, family=="time")):
            for i in range(line.count()):
                line.itemAt(i).widget().setVisible(show)
        self.checks["relative"].setVisible(family=="time")
        self.fields["x_group"].setEnabled(family in ("time","cut"))
        quantitative = family!="table" and tile.panel.query.metric not in ("events","schedule")
        for name in ("y_group", "low", "high"):
            self.fields[name].setEnabled(quantitative)
        self.link_peers.setEnabled(quantitative)
        self.scale_actions.setEnabled(len(self.owner.figure.tiles)>1)
        series = getattr(self.dataset, "series", ())
        curves = tile.panel.query.metric not in ("events", "schedule") and (not tile.experiment or bool(series))
        self.custom.setVisible(curves and self.legend_mode.currentData() == "custom")
        self.custom.setEnabled(bool(series))
        self.legend_heading.setVisible(curves)
        self.legend_mode.setVisible(curves)
        self.stamps.setEnabled(bool(getattr(self.dataset, "events", ())))
        for field in (self.event_labels, self.stamps):
            field.setVisible(tile.panel.query.metric in ("schedule", "events") and not tile.experiment)
        self.checks["separate_lanes"].setVisible(tile.panel.query.metric == "schedule")

    def _assign(self):
        from .figure_labels import pick
        from .study_models import Choice
        panel = self.owner.figure.tiles[self.owner.index].panel
        groups = dict(self.legend_groups)
        choices = [Choice(s.key, s.label, s.attribute, groups.get(s.key, "")) for s in self.dataset.series
                   if s.kind == "individual" and s.key not in panel.highlighted and not s.reference]
        self.legend_groups = pick(self.owner, self.custom.text(), choices, self.legend_groups, group=True)

    def _choose(self):
        from .figure_labels import pick, event_choices
        from .figure_plot_scenario import Programme, instructions
        events = (instructions(self.dataset, self.owner.lang == "en") if isinstance(self.dataset, Programme)
                  else self.dataset.events)
        choices = event_choices(events, self.owner.lang, getattr(self.dataset, "life", ()))
        self.event_times = pick(self.owner, self.stamps.text(), choices, self.event_times)

    def _maps(self):
        t = self.t
        self.map_box = self.group("map", t("Escena cartográfica", "Map scene"), True)
        row(self.map_box, t("Grupo de encuadre", "Frame group"), self.field("map_group"))
        for name, action in (
                (t("Ajustar encuadre del grupo", "Fit group extent"), lambda: self.owner.fit_maps(True)),
                (t("Desvincular y ajustar este mapa", "Unlink and fit this map"), lambda: self.owner.fit_maps(False)),
                (t("Añadir ampliación independiente", "Add independent detail"), self.owner.detail_map)):
            btn = W.QPushButton(name)
            btn.clicked.connect(action)
            self.map_box.addWidget(btn)
        self.map_editor = None

    def _formats(self):
        t = self.t
        box = self.group("formats", t("Formatos de exportación", "Export formats"), True)
        row(box, *(self.check(k, k.upper()) for k in ("pdf","svg","png","csv")))
        self.dpi = select((n, str(n)) for n in (150,300,600))
        self.dpi.setEditable(True)
        row(box, t("Resolución PNG (ppp)", "PNG resolution (dpi)"), self.dpi)
        label = W.QLabel(t("Incluye receta JSON verificada", "Includes verified JSON recipe"))
        label.setObjectName("studyHint")
        box.addWidget(label)

    def fmt(self, x):
        if isinstance(x, str):
            return x
        return "" if x is None else format_time(x, self.owner.lang, suffix=False)

    def load(self, figure, index, data=None):
        tile = figure.tiles[index]
        self.dataset = data
        self.event_times = tile.event_times
        self.legend_groups = tile.legend_groups
        s = tile.panel.style
        mapped = bool(tile.map)
        with QtCore.QSignalBlocker(self.panels):
            self.panels.clear()
            for i, item in enumerate(figure.tiles, 1):
                fallback = self.t("Mapa", "Map") if item.map else self.t("Gráfica", "Chart")
                line = W.QListWidgetItem(f"{i:02}   {item.title or fallback}")
                line.setToolTip(line.text())
                self.panels.addItem(line)
            self.panels.setCurrentRow(index)
        mode = "grid" if any(p.span != 1 for p in figure.tiles) else (
            "v" if figure.columns == 1 else "h" if figure.columns == len(figure.tiles) else "grid")
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.layout_mode()
        low, high = s.y_range or (None, None)
        fields = dict(caption=tile.title, low=low, high=high, start=tile.window[0], end=tile.window[1],
                      palette=" ".join(figure.style.palette),
                      rows=" ".join(map(self.fmt,figure.rows)), widths=" ".join(map(self.fmt,figure.widths)))
        for key, field in self.fields.items():
            value = fields[key] if key in fields else next(getattr(obj, key) for obj in
                    (figure, tile, figure.style, s) if hasattr(obj, key))
            field.setText(self.fmt(value))
        for key, check in self.checks.items():
            value = key in figure.formats if key in ("pdf","svg","png","csv") else next(
                getattr(obj, key) for obj in (figure, tile, figure.style, s) if hasattr(obj, key))
            check.setChecked(value)
        for field, val in ((self.time,tile.time_format), (self.clock,tile.clock), (self.age,s.age_unit),
                           (self.legend_mode, tile.legend_mode), (self.event_labels, tile.event_labels),
                           (self.legend,tile.legend), (self.theme,int(figure.style.dark)), (self.preset,figure.width)):
            field.setCurrentIndex(max(0,field.findData(val)))
        self._buttons()
        # A clock caption must never imply that the samples were retimed.
        query = tile.panel.query
        allowed = {"simulation"}
        if query.metric == "events":
            allowed.add("event")
            if len(query.event_kinds) == 1:
                allowed.update(query.event_kinds)
        elif not mapped and query.metric != "schedule" and not query.evolution:
            allowed.add("publication")
        for i in range(self.clock.count()):
            self.clock.model().item(i).setEnabled(self.clock.itemData(i) in allowed)
        self.ratio.setCurrentIndex(0)
        self.font_box.setCurrentFont(QFont(figure.style.font))
        # A workstation may substitute a missing font. Never persist that
        # substitution just because another control was edited.
        self.loaded_font = self.font_box.currentFont().family()
        self.font_box.setToolTip(figure.style.font)
        self.dpi.setCurrentText(str(figure.dpi))
        self.notes.clear()
        for note in tile.annotations:
            self.notes.addItem(note_label(note, self.owner.lang))
        self.notes.setCurrentRow(0)
        for key in ("notes","axes","legend"):
            self.groups[key].setVisible(not mapped)
        self.groups["map"].setVisible(mapped)
        if mapped:
            if self.map_editor is None or self.scopes != self.owner.scopes:
                self.scopes = self.owner.scopes
                if self.map_editor:
                    self.map_editor.hide()
                    self.map_editor.deleteLater()
                self.map_editor = MapEditor(self.scopes, self.owner.lang)
                self.map_box.addWidget(self.map_editor)
            self.map_editor.load(tile.map, data if hasattr(data, "fit") else None)

    def edited(self, figure, index):
        t = self.t
        current = figure.tiles[index]
        def string(k):
            return self.fields[k].text().strip()
        def checked(k):
            return self.checks[k].isChecked()
        def number(k):
            return real(string(k))
        def weights(k):
            return tuple(map(real,string(k).split()))
        style = current.panel.style
        bound = (number("low"), number("high")) if string("low") or string("high") else None
        if bound and bound[0] >= bound[1]:
            raise ValueError(t("El máximo debe superar al mínimo.", "Maximum must be greater than minimum."))
        colors = tuple(string("palette").split())
        if not all(QColor.isValidColorName(c) for c in colors):
            raise ValueError(t("Usa colores hexadecimales separados por espacios.", "Enter space-separated hex colours."))
        font = self.font_box.currentFont().family()
        publication = replace(figure.style, font=figure.style.font if font == self.loaded_font else font,
                              font_size=number("font_size"),
                              dark=bool(self.theme.currentData()), marker_size=number("marker_size"),
                              marker_every=int(string("marker_every")), line_width=number("line_width"),
                              alpha=number("alpha"), palette=colors, ticks=int(string("ticks")),
                              shared_legend=checked("shared_legend"))
        mode = self.mode.currentData()
        columns = int(string("columns")) if mode == "grid" else (len(figure.tiles) if mode == "h" else 1)
        if mode != "grid":
            figure = replace(figure, tiles=tuple(replace(tile, span=1) for tile in figure.tiles))
        span = int(string("span")) if mode == "grid" else 1
        tile = replace(current, title=string("caption"), span=span)
        if current.map:
            scene = self.map_editor.value()
            from .figure_service import map_tile
            tile = replace(map_tile(scene, tile.title, string("map_group")), span=span)
        else:
            style = replace(style, x_label=string("x_label"), y_label=string("y_label"), y_range=bound,
                            decimals=int(string("decimals")), grid=checked("grid"), show_unit=checked("show_unit"),
                            legend=style.legend or self.legend.currentData() != "none",
                            bands=checked("bands"), age_unit=self.age.currentData())
            tile = replace(tile, window=(number("start"),number("end")), x_group=string("x_group"),
                           event_times=self.event_times, event_labels=self.event_labels.currentData(),
                           separate_lanes=checked("separate_lanes"), legend_mode=self.legend_mode.currentData(),
                           legend_groups=self.legend_groups,
                           y_group=string("y_group"), time_format=self.time.currentData(),
                           relative=checked("relative"), percentage=checked("percentage"),
                           clock=self.clock.currentData(), legend=self.legend.currentData(),
                           panel=replace(tile.panel, style=style))
        fig = change_tile(figure, index, tile)
        return replace(fig, style=publication, title=string("title"), subtitle=string("subtitle"),
                       width=number("width"), height=number("height"), gap=number("gap"), margin=number("margin"),
                       provenance=checked("provenance"), letters=checked("letters"), columns=columns,
                       rows=weights("rows"), widths=weights("widths"), dpi=int(self.dpi.currentText()),
                       formats=tuple(k for k in ("pdf","svg","png","csv") if checked(k)))
