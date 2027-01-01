"""An integrated publication sheet. The checked tiles alone make up the exported model."""
from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from .figure_annotations import NoteDialog, annotate, note_label
from .figure_guard import prompt, save_pending
from .figure_io import SourceUnavailable, output_paths
from .figure_map import transformed_roi
from .figure_models import Figure, Prepared, Publication, Tile, change_tile, placement
from .figure_scales import group_scales
from .figure_service import FigureService, chart_tile, materialize
from .figure_window import Proof
from .rc_common import Checks, Fold, _CheckRow, bi, control_icon
from .rc_figure_legend import customize_legend
from .rc_figure_options import edit_options, edit_series
from .study_panels import Caption

Qt = C.Qt


def _temporal(tile):
    if tile.experiment:
        from .campaign_view import decode
        return decode(tile.experiment)[1].family == "time"
    return not tile.map


def _height(figure):
    """Allow more room for category labels and cartography than for time axes."""
    cells, n, _ = placement(figure)
    heights = [54.] * n
    for (row, _, _), tile in zip(cells, figure.tiles):
        if tile.map:
            heights[row] = max(heights[row], 80.)
        elif tile.experiment:
            heights[row] = max(heights[row], 67.)
        elif tile.panel.query.metric == "schedule":
            heights[row] = max(heights[row], 182.)
        elif tile.panel.query.metric == "events":
            heights[row] = max(heights[row], 155.)
    return max(78., sum(heights) + 9.)


def _proof(control, service, figure, previous, match):
    if not match:
        return service.proof(control, figure, previous)
    from .figure_render import preview
    document = materialize(figure, service.sources, control, previous)
    grouped = group_scales(document.figure, document.data)
    document = replace(document, figure=grouped)
    return document, *preview(document, control)


class _Arrows(_CheckRow):
    """Delegate actions stay attached to the row even during filtering."""
    def paint(self, painter, opt, idx):
        row = W.QStyleOptionViewItem(opt)
        w = row.rect.height()
        row.rect = row.rect.adjusted(0, 0, -2*w, 0)
        super().paint(painter, row, idx)
        painter.save()
        for k, direction in enumerate(("up", "down")):
            area = C.QRect(row.rect.right()+1+w*k, row.rect.top(), w, w)
            if idx.row() + (1 if k else -1) in range(idx.model().rowCount()):
                control_icon(direction).paint(painter, area.adjusted(3,3,-3,-3))
        painter.restore()


class _Included(Checks):
    moveRequested = C.Signal(int, int)

    def __init__(self, translate=bi):
        super().__init__(translate("Gráficas incluidas", "Included charts"))
        self.view.setItemDelegate(_Arrows(self.view))
        self.view.viewport().installEventFilter(self)
        self.view.installEventFilter(self)
        self.view.setToolTip(translate("Reordenar con las flechas o Alt + ↑/↓.",
                                       "Reorder with the arrows or Alt + ↑/↓."))

    def eventFilter(self, obj, e):
        if obj == self.view.viewport() and e.type() == C.QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
            pt = e.position().toPoint()
            i = self.view.indexAt(pt)
            if i.isValid():
                rect = self.view.visualRect(i)
                distance = rect.right()-pt.x()
                if distance < rect.height()*2:
                    self.moveRequested.emit(i.data(Qt.UserRole), 1 if distance < rect.height() else -1)
                    return True
        if obj == self.view and e.type() == C.QEvent.KeyPress and e.modifiers() == Qt.AltModifier:
            if e.key() in (Qt.Key_Down, Qt.Key_Up) and self.view.currentIndex().isValid():
                self.moveRequested.emit(self.view.currentIndex().data(Qt.UserRole), 1 if e.key() == Qt.Key_Down else -1)
                return True
        return super().eventFilter(obj, e)


def _combo(entries=()):
    field = W.QComboBox()
    field.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
    for value, label in entries:
        field.addItem(label, value)
    return field


def _button(layout, label, slot, *, flat=True):
    b = W.QPushButton(label)
    b.setFlat(flat)
    b.setAutoDefault(False)
    b.clicked.connect(lambda: slot())
    layout.addWidget(b)
    return b


class FigurePage(W.QWidget):
    """Single model, serial source-owning worker and one revision for preview and files."""
    back = C.Signal()
    addRequested = C.Signal(str)
    t = staticmethod(bi)

    def __init__(self, jobs, parent=None, *, service=None):
        super().__init__(parent)
        self.jobs, self.service = jobs, service or FigureService(jobs.session)
        self._own_service = service is None
        self._changing = self.busy = False
        self._task = ""
        self._tiles = {}
        self._active = ()
        self._clock = None
        self._auto_height = True
        self._clean_first = self._grouping = False
        self.last_files = ()
        self.directory, self.name = Path.home(), "Coastal-Fusion"
        self.figure = self.saved = Figure()
        self.index, self.prepared = 0, None
        self.groups = {}
        self._labels = {}
        self._changing = True
        self._ui()
        self._changing = False
        self._bind_labels()
        self.jobs.progress.connect(self.progress)
        self._update_buttons()

    def _caption(self, es, en):
        text = bi(es, en)
        self._labels[text] = es, en
        return text

    def _bind_labels(self):
        """Bind only static control labels, before accepting any user-provided titles."""
        self._translations = []
        for w in self.findChildren(W.QWidget):
            for prop, flag in (("text", "dynamic_text"), ("toolTip", "dynamic_tooltip"),
                               ("placeholderText", ""), ("accessibleName", "")):
                if prop == "text" and not isinstance(w, (W.QLabel, W.QAbstractButton)):
                    continue
                label = self._labels.get(w.property(prop))
                if label:
                    self._translations.append((w, prop, label))
                    if flag:
                        w.setProperty(flag, True)
            if isinstance(w, W.QComboBox):
                w.setProperty("literal_combo_items", True)
                for i in range(w.count()):
                    if label := self._labels.get(w.itemText(i)):
                        self._translations.append((w, i, label))
        self._labels.clear()
        for field in (self.clock_info, self.included.only, self.included.empty, self.publish):
            field.setProperty("dynamic_text", True)

    def retranslate(self, language, options=None):
        """The document language and its scientific sample labels belong to the recipe."""
        for widget, prop, pair in self._translations:
            text = pair[language.startswith("en")]
            if isinstance(prop, int):
                with C.QSignalBlocker(widget):
                    widget.setItemText(prop, text)
            else:
                widget.setProperty(prop, text)
                if prop == "placeholderText":
                    widget.setProperty("translation_placeholder", text)
        if options is not None:
            self._options(options)
        self.included.only.setText(bi("Solo seleccionadas", "Selected only"))
        self.included.search.setPlaceholderText(bi("Buscar…", "Search…"))
        self.included.search.setProperty("translation_placeholder", self.included.search.placeholderText())
        self._fill()
        self.header.display(bi("Vista previa", "Preview"))
        if self._active and self.map_editor is None:
            pending = [(w, w.text()) for w in (self.title, self.heading, self.subtitle) if w.isModified()]
            self._sync()
            for field, text in pending:
                field.setText(text)
                field.setModified(True)
            if not self.busy and self.proof.figure == self.figure:
                self._summary()
        self._update_buttons()

    def _ui(self):
        bi = self._caption
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(5, 3, 5, 3)
        layout.setSpacing(4)
        head = W.QHBoxLayout()
        self.return_btn = _button(head, bi("←  Volver a las gráficas", "←  Back to charts"), self.back.emit)
        label = W.QLabel(bi("Componer y exportar", "Compose and export"))
        label.setStyleSheet("font-weight:600")
        label.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
        head.addWidget(label, 1)
        self.open_btn = _button(head, bi("Abrir figura guardada…", "Open saved figure…"), self.open_file)
        self.save_btn = _button(head, bi("Guardar configuración…", "Save configuration…"),
                                lambda: self.save(True), flat=False)
        self.save_btn.setIcon(self.style().standardIcon(W.QStyle.SP_DialogSaveButton))
        self.save_btn.setShortcut(G.QKeySequence.Save)
        self.save_btn.setProperty("dynamic_tooltip", True)
        layout.addLayout(head)
        self.split = W.QSplitter()
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        self.side = W.QWidget()
        self.side.setMinimumWidth(255)
        column = W.QVBoxLayout(self.side)
        column.setContentsMargins(0, 0, 0, 0)
        row = W.QHBoxLayout()
        row.addWidget(W.QLabel(bi("  Figura", "  Figure")), 1)
        hide = _button(row, "◧", lambda: self.show_side(False))
        hide.setToolTip(bi("Ocultar lateral", "Hide sidebar"))
        column.addLayout(row)
        self.scroll = W.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(W.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.form = W.QWidget()
        self.scroll.setWidget(self.form)
        self.inside = W.QVBoxLayout(self.form)
        self.inside.setContentsMargins(0, 0, 0, 0)
        self.inside.setSpacing(0)
        self._controls()
        self.inside.addStretch()
        column.addWidget(self.scroll, 1)
        self.map_editor = None
        self.map_actions = W.QWidget()
        line = W.QHBoxLayout(self.map_actions)
        line.setContentsMargins(2,2,2,2)
        _button(line, bi("Cancelar","Cancel"), lambda:self._close_map(False))
        _button(line, bi("Aplicar al mapa","Apply to map"), lambda:self._close_map(True))
        column.addWidget(self.map_actions)
        self.map_actions.hide()
        self.publish = _button(column, bi("Exportar PDF…", "Export PDF…"), self.save, flat=False)
        self.publish.setObjectName("primary")
        self.publish.setStyleSheet("QPushButton:enabled{background:#0d6968;border-color:#27b4a1;font-weight:600}"
                                   "QPushButton:enabled:hover{background:#16877f}")
        self.split.addWidget(self.side)

        stage = W.QWidget()
        stage.setObjectName("figureStage")
        stage.setStyleSheet("QWidget#figureStage{background:#172c3c}")
        right = W.QVBoxLayout(stage)
        right.setContentsMargins(6, 2, 6, 3)
        row = W.QHBoxLayout()
        self.reveal = _button(row, "◧", lambda: self.show_side(True))
        self.reveal.setToolTip(bi("Mostrar lateral", "Show sidebar"))
        self.reveal.hide()
        self.header = Caption("headline")
        self.header.display(bi("Vista previa", "Preview"))
        row.addWidget(self.header, 1)
        self.alerts = _button(row, bi("Avisos", "Warnings"), self.review)
        self.alerts.hide()
        self.proof = Proof(self)
        _button(row, "−", lambda: self.proof.adjust(.8)).setToolTip(bi("Reducir", "Zoom out"))
        _button(row, "+", lambda: self.proof.adjust(1.25)).setToolTip(bi("Ampliar", "Zoom in"))
        _button(row, bi("Ajustar a la ventana", "Fit to window"), lambda: self.proof.zoom(0))
        maximise = self.maximise = _button(row, "", lambda: self.show_side(self.side.isHidden()))
        maximise.setIcon(control_icon("maximize"))
        maximise.setToolTip(bi("Maximizar o restaurar vista", "Maximise or restore preview"))
        right.addLayout(row)
        right.addWidget(self.proof, 1)
        self.split.addWidget(stage)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([326, 1150])
        footer = W.QHBoxLayout()
        self.status = Caption()
        self.status.setFixedHeight(max(32, self.fontMetrics().height()+12))
        footer.addWidget(self.status, 1)
        self.cancel_btn = _button(footer, bi("Cancelar", "Cancel"), self.cancel)
        self.cancel_btn.setFixedHeight(self.status.height())
        self.cancel_btn.hide()
        layout.addLayout(footer)

    def show_side(self, show):
        self.side.setVisible(show)
        self.reveal.setVisible(not show)
        self.maximise.setIcon(control_icon("maximize" if show else "restore"))

    def _group(self, key, title, expanded=False):
        group = self.groups[key] = Fold(title, expanded)
        self.inside.addWidget(group)
        return group.form

    def _controls(self):
        bi = self._caption
        self.included = self.groups["included"] = _Included(bi)
        self.inside.addWidget(self.included)
        self.included.changed.connect(self._selection)
        self.included.moveRequested.connect(self.move)
        self.add_btn = W.QPushButton(bi("+ Añadir gráfica", "+ Add chart"))
        self.add_menu = W.QMenu(self.add_btn)
        self.add_btn.setMenu(self.add_menu)
        self.add_btn.setEnabled(False)
        self.included.form.addWidget(self.add_btn)
        self.map_btn = W.QPushButton(bi("Configurar mapa…","Map settings…"))
        self.map_btn.clicked.connect(self._open_map)
        self.included.form.addWidget(self.map_btn)
        self.map_btn.hide()
        self.boundaries = W.QCheckBox(bi("Rotular límites de intervalos", "Label interval boundaries"))
        self.boundaries.toggled.connect(self._intervals)
        self.included.form.addWidget(self.boundaries)
        self.boundaries.hide()
        box = self._group("layout", bi("Distribución", "Layout"), True)
        self.columns = _combo()
        self.columns.currentIndexChanged.connect(self._columns)
        box.addWidget(self.columns)
        self.align = W.QCheckBox(bi("Alinear áreas de trazado", "Align plot areas"))
        self.align.toggled.connect(lambda on: self._style(align_areas=on))
        box.addWidget(self.align)
        self.layout_target = _combo()
        self.layout_target.setAccessibleName(bi("Gráfica activa", "Active chart"))
        self.layout_target.currentIndexChanged.connect(self.select_proof)
        self.full_row = W.QCheckBox(bi("Ocupar fila completa", "Span full row"))
        self.full_row.toggled.connect(self._span)
        box.addWidget(self.layout_target)
        box.addWidget(self.full_row)
        box = self._group("size", bi("Tamaño", "Size"), True)
        grid = W.QGridLayout()
        box.addLayout(grid)
        self.dimensions = {}
        for j, (key, title) in enumerate((("width", bi("Ancho", "Width")), ("height", bi("Alto", "Height")))):
            grid.addWidget(W.QLabel(title), 0, j)
            field = self.dimensions[key] = W.QDoubleSpinBox()
            field.setRange(.01, 1e9)
            field.setKeyboardTracking(False)
            field.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
            field.setSuffix(" mm")
            field.setAccessibleName(title)
            field.valueChanged.connect(lambda value, k=key: self._dimension(k, value))
            grid.addWidget(field, 1, j)

        box = self._group("titles", bi("Títulos", "Titles"))
        self.letters = W.QCheckBox(bi("Numerar apartados", "Number panels"))
        self.letters.toggled.connect(lambda value: self._edit(letters=value))
        box.addWidget(self.letters)
        self.target, self.title, self.heading = _combo(), W.QLineEdit(), W.QLineEdit()
        self.target.currentIndexChanged.connect(self.select_proof)
        self.title.setPlaceholderText(bi("Título de la gráfica", "Chart title"))
        self.title.editingFinished.connect(self._title)
        self.heading.setPlaceholderText(bi("Título de la figura", "Figure title"))
        self.heading.editingFinished.connect(lambda: self._edit(title=self.heading.text().strip()))
        self.subtitle = W.QLineEdit()
        self.subtitle.setPlaceholderText(bi("Subtítulo de la figura", "Figure subtitle"))
        self.subtitle.editingFinished.connect(lambda: self._edit(subtitle=self.subtitle.text().strip()))
        for field in (W.QLabel(bi("Gráfica", "Chart")), self.target, self.title, self.heading, self.subtitle):
            box.addWidget(field)
        self.notes = _combo()
        box.addWidget(self.notes)
        line = W.QHBoxLayout()
        box.addLayout(line)
        self.add_note = _button(line, bi("Anotar…", "Annotate…"), lambda: self._note("add"))
        self.edit_note = _button(line, bi("Editar…", "Edit…"), lambda: self._note("edit"))
        self.remove_note = _button(line, bi("Quitar", "Remove"), lambda: self._note("remove"))

        box = self._group("axes", bi("Ejes y escalas", "Axes and scales"))
        self.match = W.QCheckBox(bi("Igualar escalas compatibles", "Match compatible scales"))
        self.match.toggled.connect(self._scales)
        box.addWidget(self.match)
        self.time = _combo((("ms", "mm:ss"), ("s", "s")))
        self.time.currentIndexChanged.connect(self._time)
        box.addWidget(W.QLabel(bi("Tiempo", "Time")))
        box.addWidget(self.time)
        self.clock_info = W.QLabel()
        self.clock_info.setWordWrap(True)
        self.clock_info.setStyleSheet("color:#a7c3d6")
        box.addWidget(self.clock_info)
        self.axis_target = _combo()
        self.axis_target.setAccessibleName(bi("Gráfica activa", "Active chart"))
        self.axis_target.currentIndexChanged.connect(self.select_proof)
        box.addWidget(self.axis_target)
        self.map_group, self.x_group = W.QLineEdit(), W.QLineEdit()
        self.map_group_label = W.QLabel(bi("Grupo de encuadre", "Map frame group"))
        self.x_group_label = W.QLabel(bi("Grupo temporal", "Time group"))
        for label, field in ((self.map_group_label,self.map_group), (self.x_group_label,self.x_group)):
            field.setPlaceholderText(bi("Vacío para no vincular", "Leave blank to unlink"))
            field.setAccessibleName(label.text())
            field.editingFinished.connect(self._link_active)
            box.addWidget(label)
            box.addWidget(field)

        self.advanced = _button(box, bi("Ajustes avanzados…", "Advanced settings…"), lambda: edit_options(self))

        box = self._group("legend", bi("Leyenda", "Legend"))
        self.shared = _combo(((True, bi("Compartir cuando coincidan", "Share matching legends")),
                              (False, bi("Independientes", "Independent"))))
        self.shared.currentIndexChanged.connect(lambda: self._style(shared_legend=self.shared.currentData()))
        box.addWidget(self.shared)
        self.local_legend = W.QCheckBox(bi("Mostrar en la gráfica activa", "Show in active chart"))
        self.local_legend.toggled.connect(self._toggle_legend)
        box.addWidget(self.local_legend)
        self.context = W.QCheckBox(bi("Agrupar trazas de contexto", "Group context tracks"))
        self.context.toggled.connect(self._group_traces)
        box.addWidget(self.context)
        self.legend_edit = _button(box, bi("Personalizar leyenda…", "Customize legend…"),
                                   lambda: customize_legend(self))

        box = self._group("appearance", bi("Apariencia", "Appearance"), True)
        self.theme = _combo(((False, bi("Académico · fondo blanco", "Academic · white background")),
                             (True, bi("Presentación · fondo oscuro", "Presentation · dark background"))))
        self.theme.currentIndexChanged.connect(lambda: self._style(dark=self.theme.currentData()))
        box.addWidget(self.theme)
        self.series_style = _button(box, bi("Estilo de las series…", "Series style…"),
                                    lambda: edit_series(self))

        box = self._group("typography", bi("Tipografía y filas", "Type and rows"))
        self.font_size = W.QDoubleSpinBox()
        self.font_size.setSuffix(" pt")
        self.font_size.setSingleStep(.1)
        self.row_index = _combo()
        self.row_index.currentIndexChanged.connect(self._show_weight)
        self.row_weight = W.QDoubleSpinBox()
        self.row_weight.setDecimals(3)
        self.row_weight.setSingleStep(.05)
        for field, name in ((self.font_size, bi("Tamaño de letra", "Font size")),
                            (self.row_weight, bi("Peso relativo de la fila", "Relative row weight"))):
            field.setRange(10.**-field.decimals(), 1e9)
            field.setKeyboardTracking(False)
            field.setAccessibleName(name)
            field.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
            box.addWidget(W.QLabel(name))
            if field is self.row_weight:
                box.addWidget(self.row_index)
            box.addWidget(field)
        self.font_size.valueChanged.connect(lambda size: self._style(font_size=size))
        self.row_weight.valueChanged.connect(self._weight)

        box = self._group("export", bi("Exportación", "Export"))
        box.addWidget(W.QLabel(bi("Formato", "Format")))
        self.format = _combo((("pdf", bi("PDF vectorial", "Vector PDF")), ("svg", "SVG"), ("png", "PNG"),
                              ("csv", bi("CSV · solo datos", "CSV · data only"))))
        self.format.currentIndexChanged.connect(self._formats)
        box.addWidget(self.format)
        self.csv = W.QCheckBox(bi("Incluir datos en CSV", "Include CSV data"))
        self.csv.toggled.connect(self._formats)
        self.store = W.QCheckBox(bi("Incluir JSON editable al exportar", "Include editable JSON on export"))
        self.store.setChecked(True)
        box.addWidget(self.csv)
        box.addWidget(self.store)

    def _document(self, doc):
        if isinstance(doc, Prepared):
            figure = doc.figure
            if self._clock:
                figure = replace(figure, tiles=tuple(
                    replace(t, time_format=self._clock) if _temporal(t) else t for t in figure.tiles))
            return figure, doc
        if isinstance(doc, Figure):
            return doc, None
        tiles = tuple(t if isinstance(t, Tile) else chart_tile(t, t.spec.title) for t in doc)
        if self._clock:
            tiles = tuple(replace(t, time_format=self._clock) if _temporal(t) else t for t in tiles)
        return Figure(tiles, style=Publication(shared_legend=True), language=bi("es", "en"), formats=("pdf",)), None

    def _options(self, options):
        from .rc_menu import chart_menu
        chart_menu(self.add_menu, options, self.addRequested.emit)
        self.add_btn.setEnabled(bool(self.add_menu.actions()))

    def set_document(self, doc, options=()):
        figure, previous = self._document(doc)
        if not figure.tiles:
            return False
        self._options(options)
        self._auto_height = not isinstance(doc, Figure)
        if self._auto_height and not previous:
            figure = replace(figure, height=_height(figure))
        self._reset(figure, previous)
        self._clean_first = True
        self._refresh()
        return True

    def _reset(self, figure, previous=None):
        self.jobs.cancel(self)
        self.last_files = ()
        self._grouping = False
        self.figure = self.saved = figure
        self.prepared = previous
        self._tiles = dict(enumerate(figure.tiles))
        self._active = tuple(self._tiles)
        self.index = 0
        self.included.search.clear()
        self.included.only.setChecked(False)
        self.store.setChecked(True)
        self.proof.image = self.proof.figure = None
        self.proof.canvas.clear()
        self.proof.zoom(0)
        self.alerts.hide()
        self._fill()
        self._sync()

    def append_document(self, doc):
        if not doc:
            return
        added, cache = self._document(doc)
        if not added.tiles:
            return
        if not self._tiles:
            return self.set_document(doc)
        if added.language != self.figure.language:
            self.error(bi("Usa el mismo idioma en toda la figura.", "Use the same language throughout the figure."))
            return
        if cache and self.prepared:
            base = self.prepared.figure
            self.prepared = Prepared(replace(base, tiles=base.tiles+cache.figure.tiles),
                                     self.prepared.data+cache.data)
        first = len(self._tiles)
        existing = tuple(self._tiles.values())
        for tile in added.tiles:
            if tile.x_group and any(t.x_group == tile.x_group and (
                    t.window != tile.window or _temporal(t) != _temporal(tile)) for t in existing):
                tile = replace(tile, x_group="")
            for attr in ("map_group", "y_group"):
                k = getattr(tile, attr)
                if k and any(getattr(t, attr) == k for t in existing):
                    tile = replace(tile, **{attr: f"{first}·{k}"})
            self._tiles[len(self._tiles)] = tile
        self._active += tuple(range(first, len(self._tiles)))
        self.included.search.clear()
        self.index = self._active.index(first)
        self._fill()
        self._reflow()

    def _fill(self):
        names = ((i, t.title or bi("Gráfica ", "Chart ")+str(j+1)) for j,(i,t) in enumerate(self._tiles.items()))
        self.included.set_items(names, self._active)

    def move(self, key, step):
        keys = list(self._tiles)
        i = keys.index(key)
        j = i+step
        if 0 <= j < len(keys):
            keys[i], keys[j] = keys[j], keys[i]
            self._tiles = {k:self._tiles[k] for k in keys}
            self._fill()
            self._selection()
            if key in self.included.model.keys:
                self.included.view.setCurrentIndex(self.included.model.index(self.included.model.keys.index(key)))

    def _selection(self):
        selected = self.included.selected()
        if selected == self._active:
            return
        previous = self._active[self.index] if self._active else None
        self._active = selected
        self.index = selected.index(previous) if previous in selected else 0
        self._reflow()

    def _reflow(self):
        tiles = tuple(self._tiles[k] for k in self._active)
        n = max(1, min(self.figure.columns, sum(t.span for t in tiles)))
        self.figure = replace(self.figure, tiles=tiles, columns=n)
        _, nr, nc = placement(self.figure) if tiles else ((), 0, 0)
        if nr != len(self.figure.rows) or nc != len(self.figure.widths):
            self.figure = replace(self.figure, rows=self.figure.rows if nr == len(self.figure.rows) else (),
                                  widths=self.figure.widths if nc == len(self.figure.widths) else ())
        if self._auto_height and tiles:
            self.figure = replace(self.figure, height=_height(self.figure))
        self._sync()
        self._refresh()

    def _sync(self):
        self._changing = True
        try:
            f = self.figure
            for key, field in self.dimensions.items():
                field.setValue(getattr(f, key))
            self.columns.clear()
            for n in range(1, max(f.columns, len(f.tiles))+1):
                self.columns.addItem(bi("Una columna", "One column") if n == 1
                                     else str(n)+bi(" columnas", " columns"), n)
            self.columns.setCurrentIndex(f.columns-1)
            self.align.setChecked(f.style.align_areas)
            self.letters.setChecked(f.letters)
            self.target.clear()
            self.layout_target.clear()
            self.axis_target.clear()
            for j, t in enumerate(f.tiles):
                name = t.title or bi("Gráfica ", "Chart ")+str(j+1)
                self.target.addItem(name)
                self.layout_target.addItem(name)
                self.axis_target.addItem(name)
            self._show_tile()
            self.heading.setText(f.title)
            self.subtitle.setText(f.subtitle)
            self.font_size.setValue(f.style.font_size)
            selected = max(0, self.row_index.currentIndex())
            nrows = placement(f)[1] if f.tiles else 0
            with C.QSignalBlocker(self.row_index):
                self.row_index.clear()
                for j in range(nrows):
                    self.row_index.addItem(bi("Fila ", "Row ")+str(j+1))
                self.row_index.setCurrentIndex(min(selected, nrows-1))
            self.row_index.setEnabled(nrows > 1)
            self.row_weight.setEnabled(nrows > 1)
            self._show_weight(self.row_index.currentIndex())
            self.theme.setCurrentIndex(int(f.style.dark))
            self.shared.setCurrentIndex(0 if f.style.shared_legend else 1)
            self.context.setChecked(any(t.legend_mode == "grouped" for t in f.tiles))
            self.context.setEnabled(any(not t.map and not t.experiment for t in f.tiles))
            self.match.setChecked(any(t.y_group for t in f.tiles) or self._grouping)
            modes = {t.time_format for t in f.tiles if _temporal(t)}
            self.time.setEnabled(bool(modes))
            self.time.setCurrentIndex(self.time.findData(next(iter(modes))) if len(modes) == 1 else -1)
            self.time.setPlaceholderText(bi("Según gráfica", "Per chart"))
            from .figure_plot import _CLOCK
            self.clock_info.setText(" · ".join(dict.fromkeys(bi(*_CLOCK[t.clock]) for t in f.tiles if _temporal(t))))
            while self.format.count() > 4:
                self.format.removeItem(4)
            mode = tuple(x for x in f.formats if x != "csv") or ("csv",)
            if len(mode) > 1:
                self.format.addItem(" + ".join(x.upper() for x in mode), ",".join(mode))
            self.format.setCurrentIndex(self.format.findData(",".join(mode)))
            self.csv.setChecked("csv" in f.formats)
            self.csv.setEnabled(mode != ("csv",))
            self.publish.setText(bi("Exportar ", "Export ")+" + ".join(x.upper() for x in mode)+"…")
        finally:
            self._changing = False

    def select_proof(self, index):
        if not self._changing and self.map_editor is None and 0 <= index < len(self._active):
            self.index = index
            self._changing = True
            try:
                self._show_tile()
            finally:
                self._changing = False

    def _show_tile(self):
        t = self.figure.tiles[self.index] if self._active else None
        self.map_btn.setVisible(bool(t and t.map))
        self.boundaries.setVisible(bool(t and t.panel.query.metric == "schedule"))
        self.boundaries.setChecked(bool(t and t.event_times))
        self.local_legend.setVisible(bool(t and not t.map))
        curves = bool(t and not t.map and t.panel.query.metric not in ("events", "schedule", "lifecycle"))
        if t and t.experiment:
            from .campaign_view import decode
            curves = decode(t.experiment)[1].family in ("time", "cut")
        self.legend_edit.setVisible(curves)
        self.series_style.setVisible(curves)
        self.local_legend.setChecked(bool(t and t.panel.style.legend and t.legend != "none"))
        self.local_legend.setToolTip(t.title if t else "")
        self.target.setCurrentIndex(self.index if t else -1)
        self.layout_target.setCurrentIndex(self.index if t else -1)
        self.axis_target.setCurrentIndex(self.index if t else -1)
        self.axis_target.setVisible(len(self._active) > 1)
        for field in (self.map_group_label,self.map_group):
            field.setVisible(bool(t and t.map))
        for field in (self.x_group_label,self.x_group):
            field.setVisible(bool(t and _temporal(t)))
        self.map_group.setText(t.map_group if t else "")
        self.x_group.setText(t.x_group if t else "")
        self.layout_target.setVisible(self.figure.columns > 1)
        self.full_row.setVisible(self.figure.columns > 1)
        self.full_row.setChecked(bool(t and t.span > 1 and t.span >= self.figure.columns))
        self.title.setEnabled(bool(t))
        self.title.setText(t.title if t else "")
        self.notes.clear()
        if t:
            for a in t.annotations:
                self.notes.addItem(note_label(a, self.figure.language))
        for field in (self.notes, self.edit_note, self.remove_note):
            field.setVisible(bool(self.notes.count()))
        self.add_note.setVisible(bool(t and not t.map))

    def _note(self, action):
        if self.busy or not self.prepared or self.prepared.figure != self.figure:
            return
        old = None if action == "add" else self.figure.tiles[self.index].annotations[self.notes.currentIndex()]
        note, linked = None, False
        if action != "remove":
            dialog = NoteDialog(self, self.prepared, self.index, old)
            if not dialog.exec():
                return
            note, linked = dialog.note, dialog.propagate
        self._edit(tiles=annotate(self.figure, self.index, note, old, linked).tiles)

    def _title(self):
        if self._changing or not self._active:
            return
        tiles = list(self.figure.tiles)
        tiles[self.index] = replace(tiles[self.index], title=self.title.text().strip())
        self._edit(tiles=tuple(tiles))
        self._fill()

    def _style(self, **kwargs):
        if not self._changing:
            self._edit(style=replace(self.figure.style, **kwargs))

    def _columns(self):
        if not self._changing and self.columns.currentData():
            n = self.columns.currentData()
            for key, t in self._tiles.items():
                if t.span > 1 and t.span >= self.figure.columns:
                    self._tiles[key] = replace(t, span=n)
            self.figure = replace(self.figure, columns=n)
            self._reflow()

    def _span(self, full):
        if not self._changing and self._active:
            key = self._active[self.index]
            self._tiles[key] = replace(self._tiles[key], span=self.figure.columns if full else 1)
            self._reflow()

    def _show_weight(self, index):
        with C.QSignalBlocker(self.row_weight):
            rows = self.figure.rows
            self.row_weight.setValue(rows[index] if 0 <= index < len(rows) else 1.)

    def _link_active(self):
        if self._changing or not self._active:
            return
        tile = self.figure.tiles[self.index]
        if tile.map:
            group = self.map_group.text().strip()
            if group == tile.map_group:
                return
            peer = next((t for t in self.figure.tiles if group and t.map and t.map_group == group), None)
            # Join the established frame. The source, layers and instant remain local.
            frame = replace(tile.map, roi=peer.map.roi) if peer else tile.map
            tile = replace(tile, map_group=group, map=frame)
        elif _temporal(tile):
            group = self.x_group.text().strip()
            if group == tile.x_group:
                return
            peers = [t for t in self.figure.tiles if group and t.x_group == group]
            if any(not _temporal(t) or t.window != tile.window for t in peers):
                self.x_group.setText(tile.x_group)
                self.error(bi("El grupo requiere el mismo intervalo. Elige otro nombre para separar los ejes.",
                              "Time groups require matching windows. Use another name for separate axes."))
                return
            tile = replace(tile, x_group=group)
        else:
            return
        self._edit(tiles=change_tile(self.figure, self.index, tile).tiles)

    def _weight(self, value):
        index = self.row_index.currentIndex()
        if not self._changing and index >= 0:
            weights = list(self.figure.rows or (1.,)*self.row_index.count())
            weights[index] = value
            self._edit(rows=tuple(weights))

    def _intervals(self, enabled):
        if self._changing or not self._active or not self.prepared:
            return
        from .figure_labels import event_key
        from .figure_plot_scenario import in_window
        tiles = list(self.figure.tiles)
        tile = tiles[self.index]
        events = self.prepared.data[self.index].events
        ids = tuple(sorted(event_key(e) for e in events if in_window(e, tile.window))) if enabled else None
        tiles[self.index] = replace(tile, event_times=ids, event_labels="time")
        self._edit(tiles=tuple(tiles))

    def _toggle_legend(self, enabled):
        if not self._changing and self._active:
            tiles = list(self.figure.tiles)
            tile = tiles[self.index]
            style = replace(tile.panel.style, legend=enabled)
            position = "top" if enabled and tile.legend == "none" else tile.legend
            tiles[self.index] = replace(tile, panel=replace(tile.panel, style=style), legend=position)
            self._edit(tiles=tuple(tiles))

    def _dimension(self, key, value):
        if not self._changing:
            if key == "height":
                self._auto_height = False
            self._edit(**{key:value})

    def _scales(self, on):
        if not self._changing:
            self._grouping = on
            if on:
                self._refresh()
            else:
                self._edit(tiles=tuple(replace(t, y_group="") for t in self.figure.tiles))

    def set_time_format(self, fmt):
        self._clock = "ms" if fmt in ("ms", "mm:ss", "clock") else "s"
        if self._active:
            self._edit(tiles=tuple(replace(t, time_format=self._clock) if _temporal(t) else t
                                   for t in self.figure.tiles))

    def _time(self):
        if not self._changing and self.time.currentData():
            self.set_time_format(self.time.currentData())

    def _group_traces(self, checked):
        if not self._changing:
            mode = "grouped" if checked else "auto"
            self._edit(tiles=tuple(replace(t, legend_mode=mode) if not t.map and not t.experiment else t
                                   for t in self.figure.tiles))

    def _formats(self):
        if not self._changing and self.format.currentData():
            mode = tuple(self.format.currentData().split(","))
            with C.QSignalBlocker(self.csv):
                if not self.csv.isEnabled():
                    self.csv.setChecked(False)
            self._edit(formats=mode+(() if "csv" in mode or not self.csv.isChecked() else ("csv",)))

    def _open_map(self):
        from .figure_map_editor import MapEditor
        if self.map_editor or self.busy or not self._active:
            return
        tile = self.figure.tiles[self.index]
        if not tile.map:
            return
        layer = None
        if self.prepared and self.figure == self.prepared.figure:
            layer = self.prepared.data[self.index]
        editor = MapEditor((tile.map.scope,),bi("es","en"),inline=True)
        editor.load(tile.map,layer)
        self.map_editor = editor
        self._map_scroll = self.scroll.verticalScrollBar().value()
        self.scroll.takeWidget()
        self.form.setParent(self.side)
        self.form.hide()
        self.scroll.setWidget(editor)
        editor.show()
        self.map_actions.show()
        self.publish.hide()
        self.proof.setEnabled(False)
        self._update_buttons()

    def _close_map(self,apply):
        if self.map_editor is None:
            return
        tile = self.figure.tiles[self.index]
        if apply:
            try:
                spec = self.map_editor.value()
            except ValueError as exc:
                self.message(str(exc))
                return
            tile = replace(tile,map=spec,window=(spec.time,spec.time+1.))
        self.scroll.takeWidget().deleteLater()
        self.map_editor = None
        self.scroll.setWidget(self.form)
        self.form.show()
        self.scroll.verticalScrollBar().setValue(self._map_scroll)
        self.map_actions.hide()
        self.publish.show()
        self.proof.setEnabled(True)
        self._update_buttons()
        if apply:
            self._edit(tiles=change_tile(self.figure,self.index,tile).tiles)

    def pan(self, index, dx, dy, zoom):
        tile = self.figure.tiles[index]
        if tile.map and tile.map.roi:
            roi = transformed_roi(tile.map.roi, dx, dy, zoom)
            tile = replace(tile, map=replace(tile.map, roi=roi))
            self._edit(tiles=change_tile(self.figure, index, tile).tiles)

    def _edit(self, **changes):
        if self._changing:
            return
        updated = replace(self.figure, **changes)
        if updated == self.figure:
            return
        self.figure = updated
        if "tiles" in changes:
            self._tiles.update(zip(self._active, self.figure.tiles, strict=True))
        self._sync()
        self._refresh()

    def _refresh(self):
        if self._clean_first and self.figure != self.saved:
            self._clean_first = False
        if not self._active:
            self.cancel()
            self.proof.canvas.clear()
            self.proof.image = self.proof.figure = None
            self.alerts.hide()
            self.message(bi("Selecciona al menos una gráfica.", "Select at least one chart."))
            return
        self._start("preview", self._install, _proof, self.service, self.figure, self.prepared, self._grouping)

    def _install(self, result):
        self.prepared, image, boxes = result
        self.figure = self.prepared.figure
        self._tiles.update(zip(self._active, self.figure.tiles, strict=True))
        if self._clean_first:
            self.saved = self.figure
            self._clean_first = False
        self.proof.set_page(self.prepared, image, boxes)
        self.header.display(bi("Vista previa", "Preview"))
        issues = image.text("preflight")
        self.alerts.setVisible(bool(issues))
        self.alerts.setToolTip(issues)
        self.alerts.setStyleSheet("color:#ffc86b")
        self._summary()

    def _summary(self):
        image = self.proof.image
        f = self.figure
        size = f"{f.width:g} × {f.height:g} mm"
        if f.language == "es":
            size = size.replace(".", ",")
        self.message("    |    ".join((self.theme.currentText(), size, self.format.currentText())))
        if image.text("conflicts") and self.figure.formats != ("csv",):
            self.error(image.text("conflicts").splitlines()[0])

    def _update_buttons(self):
        current = bool(self._active and self.prepared and self.proof.image and
                       self.prepared.figure == self.figure == self.proof.figure)
        ready = current and not self.busy
        blocked = current and self.proof.image.text("conflicts") and self.figure.formats != ("csv",)
        self.publish.setEnabled(ready and not blocked)
        self.form.setEnabled(self._task in ("", "preview"))
        self.open_btn.setEnabled(not self.busy and not self.map_editor)
        self.map_btn.setEnabled(not self.busy)
        self.boundaries.setEnabled(ready)
        self.legend_edit.setEnabled(ready)
        self.advanced.setEnabled(ready)
        self.series_style.setEnabled(bool(ready and getattr(self.prepared.data[self.index], "series", ())))
        if self.map_editor is not None:
            reason = bi("Aplica o cancela los cambios del mapa.", "Apply or cancel the map settings.")
        elif self._task in ("restore", "export"):
            reason = bi("Espera a que termine la operación.", "Wait for the current operation to finish.")
        elif not self._active:
            reason = bi("Incluye al menos una gráfica para guardar la figura.", "Include at least one chart to save the figure.")
        elif not current and not self.busy:
            reason = bi("Revisa la configuración y actualiza la vista previa.", "Check settings and update the preview.")
        else:
            reason = ""
        self.save_btn.setEnabled(not reason)
        self.save_btn.setToolTip(reason or bi("Guardar la figura editable en JSON (Ctrl+S).",
                                              "Save the editable figure as JSON (Ctrl+S)."))
        self.publish.setToolTip(bi("Exportar la figura en el formato elegido.", "Export the figure in the selected format."))
        self.return_btn.setEnabled(self._task in ("", "preview") and not self.map_editor)
        self.cancel_btn.setVisible(self.busy)

    def _start(self, task, callback, work, *args):
        self._task = task
        self.busy = True
        self._update_buttons()
        self._stage = {"preview": bi("Preparando vista previa…", "Preparing preview…"),
                       "restore": bi("Verificando fuentes y configuración…", "Checking sources and settings…"),
                       "export": bi("Exportando…", "Exporting…")}[task]
        self.message(self._stage)
        def done(result, error):
            self._task = ""
            self.busy = False
            if error is not None:
                if task == "preview":
                    self.header.display(bi("Vista anterior · revisa la configuración",
                                           "Previous preview · check settings"))
                self.error(error)
            else:
                callback(result)
            self._update_buttons()
            if isinstance(error, SourceUnavailable) and task == "restore":
                self._locate(error, *args)
        self.jobs.submit(self, done, work, *args)

    def progress(self, key, status):
        if key is self and self.busy:
            n, total, _ = status
            self.message(self._stage + (f"  ·  {n} / {total}" if total else ""))

    def cancel(self):
        self.jobs.cancel(self)
        self.busy, self._task = False, ""
        self._update_buttons()
        self.message(bi("Cancelación solicitada.", "Cancellation requested."))

    def error(self, error):
        self.status.setStyleSheet("color:#ffc57c")
        self.status.display(str(error))

    def message(self, text):
        self.status.setStyleSheet("")
        self.status.display(text)

    def review(self):
        if self.proof.image:
            W.QMessageBox.warning(self, bi("Revisión de la figura", "Figure review"),
                                  self.proof.image.text("preflight"))

    def open_file(self):
        path, _ = W.QFileDialog.getOpenFileName(self, bi("Abrir figura guardada", "Open saved figure"),
                                                str(self.directory), bi("Figura de Coastal Fusion (*.json)","Coastal Fusion figure (*.json)"))
        if path:
            self.restore(path)

    def restore(self, path, locations=None):
        if locations is None and not self.confirm_leave():
            return False
        path = Path(path)
        def loaded(result):
            self.directory, self.name = path.parent, path.stem+"-2"
            self._auto_height = self._clean_first = False
            self._reset(result[0].figure, result[0])
            self._install(result[:3])
        self._start("restore", loaded, self.service.restore, path, locations)
        return True

    def _locate(self, error, path, locations):
        title = bi("Localizar archivo original", "Locate original file")
        if W.QMessageBox.question(self, title, str(error)+"\n"+bi("¿Localizar ahora?", "Locate now?")) != W.QMessageBox.Yes:
            return
        if error.kind == "batch":
            filter_ = bi("Manifiesto de campaña (campaign-summary.json)","Campaign manifest (campaign-summary.json)")
        elif error.kind == "compact":
            filter_ = bi("Captura compacta (*.cfc)","Compact capture (*.cfc)")
        else:
            filter_ = bi("Grabación SQLite (*.sqlite)","SQLite recording (*.sqlite)")
        filename, _ = W.QFileDialog.getOpenFileName(self, title, str(path.parent), filter_)
        if not filename:
            return
        source = Path(filename)
        updated = dict(locations or {})
        updated[error.fingerprint] = (source.with_name("series.csv"),source) if error.kind=="batch" else source
        self.restore(path, updated)

    def save(self, only_recipe=False):
        if only_recipe:
            self._commit_fields()
            if self.busy:
                # Focusing Save may have just committed a title and started a preview.
                if self._task == "preview":
                    save_pending(self)
                return
        title = bi("Guardar configuración", "Save configuration") if only_recipe else bi("Exportar figura", "Export figure")
        types = "JSON (*.json)" if only_recipe else "Coastal Fusion ("+" ".join("*."+fmt for fmt in self.figure.formats)+")"
        file, _ = W.QFileDialog.getSaveFileName(self, title, str(self.directory/self.name),
                                                types,
                                                options=W.QFileDialog.DontConfirmOverwrite)
        if file:
            path = Path(file)
            name = path.stem if path.suffix.lower() in (".pdf", ".png", ".svg", ".csv", ".json") else path.name
            self.export_to(path.parent, name, only_recipe)

    def export_to(self, directory, name, only_recipe=False):
        self.last_files = ()
        if self.busy or not self.prepared or self.prepared.figure != self.figure or self.proof.figure != self.figure:
            self.error(bi("Espera a que se actualice la vista previa.", "Wait for the preview to update."))
            return False
        if not only_recipe and self.figure.formats != ("csv",) and self.proof.image.text("conflicts"):
            self.error(self.proof.image.text("conflicts"))
            return False
        include = self.store.isChecked() or only_recipe
        try:
            files = output_paths(self.figure, directory, name, only_recipe=only_recipe, include_recipe=include)
            existing = [p.name for p in files if p.exists()]
            if existing:
                raise ValueError(bi("Elige otro nombre. Ya existe ", "Choose another name. File exists ")+", ".join(existing))
        except (ValueError, OSError) as exc:
            self.error(exc)
            return False
        def completed(result):
            self.last_files = tuple(result)
            self.directory, self.name = Path(directory), name
            if include:
                self.saved = self.figure
            if only_recipe:
                self.store.setChecked(False)
            self.message(bi("Guardado en ", "Saved to ")+str(directory)+" · "+", ".join(p.name for p in self.last_files))
        self._start("export", completed, self.service.export, self.prepared, directory, name, only_recipe, include)
        return True

    def edited(self):
        return self.figure if self._active else None

    def _pending_fields(self):
        for field, attr in ((self.heading, "title"), (self.subtitle, "subtitle")):
            if field.isModified() and field.text().strip() != getattr(self.figure, attr):
                yield attr, field.text().strip()
        if self._active:
            tile = self.figure.tiles[self.index]
            if self.title.isModified() and self.title.text().strip() != tile.title:
                tiles = list(self.figure.tiles)
                tiles[self.index] = replace(tile, title=self.title.text().strip())
                yield "tiles", tuple(tiles)
            for field, attr in ((self.map_group, "map_group"), (self.x_group, "x_group")):
                if field.isModified() and field.text().strip() != getattr(tile, attr):
                    yield "group", field.text().strip()

    def _commit_fields(self):
        pending = dict(self._pending_fields())
        if "group" in pending:
            pending.pop("group")
            self._link_active()
        if pending:
            self._edit(**pending)
            self._fill()

    def dirty(self):
        return self.figure != self.saved or any(self._pending_fields())

    def confirm_leave(self):
        if self.map_editor is not None:
            self.show_side(True)
            self.error(bi("Aplica o cancela los cambios del mapa.", "Apply or cancel the map settings."))
            return False
        if self._task in ("restore", "export"):
            self.error(bi("Espera a que termine la operación.", "Wait for the operation to finish."))
            return False
        if not self.dirty():
            return True
        self._commit_fields()
        answer = prompt(self)
        if answer == W.QMessageBox.Save:
            return save_pending(self)
        return answer == W.QMessageBox.Discard

    def dispose(self):
        self.jobs.cancel(self)
        if self._own_service and self.jobs.pool:
            self.jobs.pool.submit(self.service.close)
