"""Modeless publication editor for the native scientific workspace."""
from dataclasses import replace
from pathlib import Path
from PySide6 import QtCore, QtGui, QtWidgets as W

from .figure_annotations import NoteDialog, annotate
from .figure_inspector import Inspector
from .figure_io import SourceUnavailable, output_paths
from .figure_map import MapSpec, drag_roi, transformed_roi
from .figure_models import Figure, Prepared, Tile, UNITS_MM, change_tile, validate
from .figure_service import FigureService, chart_tile, map_tile
from .study_controls import METRICS
from .study_models import PanelSpec, StudySpec, scope_choices
from .study_panels import STYLE, Caption, tool

Qt = QtCore.Qt


class Proof(W.QScrollArea):
    """The preview is the printed sheet. Its zoom is independent of every map ROI."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.image = self.figure = self.start = None
        self.canvas = W.QLabel()
        self.canvas.setCursor(Qt.ArrowCursor)
        self.canvas.installEventFilter(self)
        self.setWidget(self.canvas)
        self.setAlignment(Qt.AlignCenter)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setMinimumSize(120, 110)
        self.factor = 0.
        self.boxes = ()

    def set_page(self, prepared, image, boxes):
        self.start = None
        self.canvas.setCursor(Qt.ArrowCursor)
        self.figure = prepared.figure
        self.image, self.boxes = image, boxes
        self.refresh()

    def zoom(self, value):
        self.factor = value
        self.refresh()

    def adjust(self, step):
        if self.image is not None:
            self.zoom((self.factor or self.canvas.width()/self.actual_width()) * step)

    def actual_width(self):
        return self.figure.width*self.logicalDpiX()/25.4

    def refresh(self):
        if self.image is None:
            return
        area = self.viewport().size()
        width = self.factor*self.actual_width() if self.factor else min(
            area.width()-14, (area.height()-14)*self.figure.width/self.figure.height)
        # Magnification beyond input resolution never allocates a huge pixmap.
        size = self.image.size().scaled(round(max(1, width)), 16777215, Qt.KeepAspectRatio)
        self.canvas.resize(size)
        self.canvas.setScaledContents(True)
        self.canvas.setPixmap(QtGui.QPixmap.fromImage(self.image))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "factor") and not self.factor:
            self.refresh()

    def eventFilter(self, obj, e):
        if obj != getattr(self, "canvas", None) or self.image is None or self.owner.busy:
            return False
        types = QtCore.QEvent.Type
        if e.type() not in (types.MouseButtonPress, types.MouseButtonRelease, types.Wheel):
            return False
        if self.figure is not self.owner.figure and self.figure != self.owner.figure:
            return False
        point = e.position()*float(self.figure.width*UNITS_MM/max(1,self.canvas.width()))
        if e.type() == types.MouseButtonRelease and self.start:
            index, origin = self.start
            self.start = None
            self.canvas.setCursor(Qt.ArrowCursor)
            delta = point-origin
            if delta.manhattanLength() > 8:
                rect = self.boxes[index]
                roi = self.figure.tiles[index].map.roi
                offset = drag_roi(roi, rect, self.figure.style, delta.x(), delta.y())
                self.owner.pan(index, *offset, 1.)
                return True
        for index, rect in enumerate(self.boxes):
            if not rect.contains(point):
                continue
            if e.type() == types.MouseButtonPress and e.button() == Qt.LeftButton:
                if self.figure.tiles[index].map:
                    self.canvas.setCursor(Qt.ClosedHandCursor)
                    self.start = index, point
                if index != self.owner.index:
                    self.owner.select_proof(index)
                return True
            if e.type() == types.Wheel and self.figure.tiles[index].map:
                self.owner.pan(index, 0., 0., 1.25 if e.angleDelta().y()>0 else .8)
                return True
        return False


class Composer(W.QMainWindow):
    def select_proof(self, index):
        self.inspector.panels.setCurrentRow(index)

    def __init__(self, study, panels):
        super().__init__(study, Qt.Window)
        self.setWindowIcon(study.windowIcon())
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.study, self.lang = study, study.lang
        self.jobs = study.jobs
        self.service = FigureService(self.jobs.session)
        self.jobs.progress.connect(self.progress)
        self.scopes = tuple(s for info in study.infos if info.kind != "series.csv" for s in info.scopes)
        t = self.t
        self.setWindowTitle(t("Componer y exportar", "Compose and export")+" · Coastal Fusion")
        self.setStyleSheet(STYLE+"""
            QListWidget {background:#0d1b28;alternate-background-color:#132535;border:1px solid #345266}
            QListWidget::item {padding:5px 6px}
            QListWidget::item:selected {background:#224a64;color:#f4fffe;border-left:3px solid #65dacd}
            QWidget#stage {background:#081420}
            QPushButton#publish {background:#14736d;color:white;font-weight:600;padding:7px 12px}
            QPushButton#publish:hover {background:#24857b}
            QPushButton#publish:disabled {background:#183442;color:#93acbf}
        """)
        self.index = 0
        self.figure = self.prepared = None
        self.busy = self.closing = False
        self.disposal_approved = self._asking = False
        self.operation = ""
        self.last_files = ()
        self.name = "Coastal-Fusion"
        self.directory = Path.home()
        self.previous = []
        self.following = []
        self._ui()
        available = self.screen().availableGeometry().size()
        self.resize(min(1480, int(available.width()*.96)), min(980, int(available.height()*.93)))
        tiles = tuple(self.chart(p) for p in panels)
        initial = Figure(tiles, height=max(86.,len(tiles)*46.), language=self.lang, letters=len(tiles)>1)
        self.saved = initial
        if tiles:
            self.prepared = Prepared(initial,tuple(p.data for p in panels))
            self.show_figure(initial)
        else:
            self.figure = initial
            self._busy(False)

    def t(self, es, en):
        return en if self.lang == "en" else es

    def chart(self, panel):
        result = chart_tile(panel, panel.spec.title or self.t(*METRICS[panel.spec.query.metric]))
        if result.panel.query.scopes is None:
            query = replace(result.panel.query, scopes=frozenset(self.study.scopes))
            result = replace(result, panel=replace(result.panel, query=query))
        return result

    def _ui(self):
        t = self.t
        bar = W.QToolBar()
        bar.setMovable(False)
        bar.setStyleSheet("QToolBar {background:#152c3e; spacing:6px; padding:6px; border:0}")
        self.addToolBar(bar)
        self.side = tool(bar,t("Figura","Figure"),t("Mostrar u ocultar el editor","Toggle editor"),
                         lambda on:self.inspector.setVisible(on),checked=True)
        self.open_btn = tool(bar,t("Abrir receta…","Open recipe…"),t("Regenerar desde fuentes originales",
                             "Rebuild from original sources"),lambda:self.open_file())
        self.campaign_btn = tool(bar,t("Campaña…","Campaign…"),
                                 t("Editar o añadir un panel de campaña","Edit or add a campaign panel"),
                                 lambda:self.campaign())
        self.save_btn = tool(bar,t("Guardar receta…","Save recipe…"),t("Solo JSON","JSON only"),
                             lambda:self.save(True))
        self.undo = tool(bar,"↶",t("Deshacer","Undo"),lambda:self.history(False))
        self.redo = tool(bar,"↷",t("Rehacer","Redo"),lambda:self.history(True))
        spacer = W.QWidget()
        spacer.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Preferred)
        bar.addWidget(spacer)
        self.publish = W.QPushButton(t("Exportar figura y datos…","Export figure and data…"))
        self.publish.setObjectName("publish")
        self.publish.clicked.connect(lambda:self.save(False))
        bar.addWidget(self.publish)
        body = W.QWidget()
        layout = W.QVBoxLayout(body)
        layout.setContentsMargins(6,5,6,5)
        self.setCentralWidget(body)
        self.split = W.QSplitter()
        layout.addWidget(self.split,1)
        self.split.setChildrenCollapsible(False)
        self.inspector = Inspector(self,self.scopes)
        self.split.addWidget(self.inspector)
        stage = W.QWidget()
        stage.setObjectName("stage")
        right = W.QVBoxLayout(stage)
        right.setContentsMargins(8,3,8,7)
        header = W.QHBoxLayout()
        self.header = Caption("headline")
        header.addWidget(self.header,1)
        self.alerts = tool(header, t("Avisos", "Warnings"), "", self.review)
        self.alerts.hide()
        self.proof = Proof(self)
        tool(header,t("Ajustar","Fit"),t("Página completa","Fit entire page"),lambda:self.proof.zoom(0))
        tool(header,"100 %",t("Tamaño lógico","Logical size"),lambda:self.proof.zoom(1))
        tool(header,"−",t("Reducir","Zoom out"),lambda:self.proof.adjust(.8))
        tool(header,"+",t("Ampliar","Zoom in"),lambda:self.proof.adjust(1.25))
        tool(header,"□",t("Maximizar o restaurar vista","Maximise or restore preview"),self.side.click)
        right.addLayout(header)
        right.addWidget(self.proof,1)
        self.split.addWidget(stage)
        self.split.setStretchFactor(1,1)
        self.split.setSizes([342,950])
        bottom = W.QHBoxLayout()
        layout.addLayout(bottom)
        self.apply_btn = W.QPushButton(t("Actualizar vista previa","Update preview"))
        self.apply_btn.setObjectName("primary")
        self.apply_btn.clicked.connect(self.apply)
        bottom.addWidget(self.apply_btn)
        self.status = Caption()
        bottom.addWidget(self.status,1)
        self.bar = W.QProgressBar()
        self.bar.setMaximumWidth(130)
        self.bar.setTextVisible(False)
        bottom.addWidget(self.bar)
        self.cancel_btn = tool(bottom,t("Cancelar","Cancel"),t("Interrumpir tarea","Cancel job"), self.cancel)

    def error(self, error):
        self.status.setStyleSheet("color:#ffc57c")
        detail = str(error)
        if detail.startswith(("could not convert string to float", "invalid literal for int")):
            detail = self.t("Revisa los campos numéricos. Usa cifras enteras para divisiones, marcas y ppp.",
                            "Check numeric fields. Enter whole numbers for ticks, marker intervals and dpi.")
        self.status.display(detail or self.t("Revisa los valores.","Check input values."))

    def message(self, text):
        self.status.setStyleSheet("")
        self.status.display(text)

    def review(self, *_):
        issues = self.proof.image.text("preflight") if self.proof.image else ""
        if issues:
            dialog = W.QMessageBox(self)
            dialog.setWindowTitle(self.t("Revisión de la figura", "Figure review"))
            dialog.setIcon(W.QMessageBox.Warning)
            dialog.setText(self.t("Revisa la figura al tamaño de publicación.",
                                  "Check the figure at its publication size."))
            dialog.setDetailedText(issues)
            dialog.setInformativeText(issues.splitlines()[0])
            dialog.exec()

    def _busy(self, on, operation=""):
        self.busy, self.operation = on, operation
        for widget in (self.inspector,self.publish,self.apply_btn,self.save_btn):
            widget.setEnabled(not on and bool(self.figure.tiles))
        self.open_btn.setEnabled(not on)
        self.campaign_btn.setEnabled(not on)
        self.undo.setEnabled(not on and bool(self.previous))
        self.redo.setEnabled(not on and bool(self.following))
        self.cancel_btn.setVisible(on)
        self.bar.setVisible(on)
        if on:
            self.bar.setRange(0,0)
            self.message(operation)

    def progress(self, key, status):
        if key is self and self.busy:
            done, total, stage = status
            if total:
                self.bar.setRange(0,1000)
                self.bar.setValue(int(1000*done/total))
            else:
                self.bar.setRange(0,0)
            self.message(self.operation + ("  ·  "+str(done)+" / "+str(total) if total else ""))

    def cancel(self):
        self.jobs.cancel(self)
        self._busy(False)
        self.message(self.t("Cancelación solicitada. Comprueba el destino si el guardado ya había terminado.",
                            "Cancellation requested. Check the destination if saving had already completed."))

    def _start(self, message, work, callback, *args):
        self._busy(True,message)
        def done(result,error):
            if self.closing:
                return
            self._busy(False)
            if error is not None:
                self.error(error)
            callback(result,error)
        self.jobs.submit(self,done,work,*args)

    def _sync(self):
        tile = self.figure.tiles[self.index]
        data = None
        if self.prepared:
            for t,d in zip(self.prepared.figure.tiles,self.prepared.data):
                if not tile.map and not t.map and t.panel.query == tile.panel.query and t.experiment == tile.experiment:
                    data = d
                    break
                if tile.map and t.map and t.map.scope == tile.map.scope and t.map.time == tile.map.time:
                    data = d
                    if t.map == tile.map:
                        break
        self.inspector.load(self.figure,self.index,data)

    def _installed(self,result,error):
        if error is not None:
            self.header.display(self.t("Vista anterior · revisa la configuración",
                                       "Previous preview · check settings"))
            return
        self.prepared,image,rects = result
        self.figure = self.prepared.figure
        self._sync()
        self.proof.set_page(self.prepared,image,rects)
        issues = image.text("preflight")
        self.alerts.setVisible(bool(issues))
        self.alerts.setText(self.t("Avisos", "Warnings")+" · "+str(len(issues.splitlines())))
        self.alerts.setToolTip(issues)
        self.alerts.setStyleSheet("color:#ffc86b")
        fig = self.figure
        self.header.display(self.t("Vista previa","Preview")+f"  ·  {fig.width:g} × {fig.height:g} mm")
        msg = self.t("Vista aplicada   ·   Ajusta los controles y pulsa Actualizar vista previa.",
                     "Preview applied   ·   Edit the settings and click Update preview.")
        alerts = [d.note[self.lang=="en"] for d in self.prepared.data if hasattr(d,"fit") and any(d.note)]
        if fig.tiles[self.index].map:
            msg = self.t("Arrastra el mapa para desplazarlo. Usa la rueda para acercar o alejar.",
                         "Drag the map to pan. Use the wheel to zoom.")
        self.message("  ·  ".join(dict.fromkeys(alerts)) or msg)
        self._busy(False)

    def show_figure(self, figure, index=0, remember=True, callback=None):
        if self.figure and self.figure.tiles and remember and self.figure != figure:
            self.previous.append((self.figure,self.index))
            self.following.clear()
        self.figure, self.index = figure,index
        self._sync()
        def installed(result,error):
            self._installed(result,error)
            if callback and not error:
                callback()
        self._start(self.t("Preparando vista previa…","Preparing preview…"),
                    self.service.proof,installed,figure,self.prepared)

    def edited(self):
        try:
            figure = self.inspector.edited(self.figure,self.index)
            validate(figure)
            return figure
        except (ValueError,TypeError,OverflowError) as error:
            self.error(error)
            return None

    def apply(self):
        figure = self.edited()
        if figure:
            self.show_figure(figure,self.index)

    def scale_groups(self, mode):
        from .figure_scales import group_scales
        figure = self.edited()
        if not figure or self.busy:
            return
        if mode == "reset":
            result = replace(figure, tiles=tuple(replace(t, y_group="") for t in figure.tiles))
        else:
            current = self.prepared
            def queries(fig):
                return [(t.experiment, t.panel.query, bool(t.map)) for t in fig.tiles]
            if not current or queries(current.figure) != queries(figure):
                self.message(self.t("Actualiza primero la vista previa.", "Update the preview first."))
                return
            result = group_scales(figure, current.data, self.index if mode=="selected" else None)
            if mode=="selected" and not result.tiles[self.index].y_group or (
                    mode=="all" and not any(t.y_group for t in result.tiles)):
                self.message(self.t("No hay otros paneles con magnitud, unidad y orientación compatibles.",
                                    "No other panel matches the quantity, unit and orientation."))
                return
        self.show_figure(result, self.index)

    def history(self, forward):
        stack, reverse = (self.following,self.previous) if forward else (self.previous,self.following)
        if stack:
            reverse.append((self.figure,self.index))
            self.show_figure(*stack.pop(),remember=False)

    def select_tile(self,index):
        if index < 0 or index == self.index or self.busy:
            return
        figure = self.edited()
        if not figure:
            with QtCore.QSignalBlocker(self.inspector.panels):
                self.inspector.panels.setCurrentRow(self.index)
        elif figure != self.figure:
            self.show_figure(figure,index)
        else:
            self.index = index
            self._sync()

    def campaign(self,append=False):
        from .campaign_dialog import CampaignDialog
        fig = self.edited() if self.figure.tiles else self.figure
        if not fig or self.busy:
            return
        editing = not append and fig.tiles and fig.tiles[self.index].experiment
        dialog = CampaignDialog(self,fig,self.index if editing else None)
        if dialog.exec() == W.QDialog.Accepted:
            if self.figure.tiles and self.figure != dialog.composed:
                self.previous.append((self.figure,self.index))
                self.following.clear()
            self.index = dialog.index
            self._installed(dialog.proof,None)
            self._busy(False)
        dialog.deleteLater()

    def build_menu(self):
        menu = self.inspector.add.menu()
        menu.clear()
        menu.addAction(self.t("Panel de campaña…","Campaign panel…"),lambda:self.campaign(True))
        for i,panel in enumerate(self.study.panels,1):
            action = menu.addAction(f"{i:02}   "+panel.caption.value,lambda on=False,p=panel:self.append_panel(p))
            action.setEnabled(bool(panel.entries and not panel.busy))
        menu.addSeparator()
        if self.scopes:
            menu.addAction(self.t("Programa del escenario…","Scenario schedule…"), self.add_schedule)
        menu.addAction(self.t("Incorporar otra receta…","Append another recipe…"),lambda:self.open_file(True))

    def add_schedule(self):
        fig = self.edited()
        if not fig or not self.scopes:
            return
        title = self.t("Programa del escenario", "Scenario schedule")
        labels = [item.label for item in scope_choices(self.scopes, self.lang)]
        label, ok = W.QInputDialog.getItem(self, title, self.t("Ejecución", "Run"), labels, 0, False)
        if ok:
            query = StudySpec("schedule", frozenset((self.scopes[labels.index(label)],)))
            window = next((p.window for p in fig.tiles if not p.map), fig.tiles[self.index].window)
            tile = Tile(PanelSpec(query, linked=False), window, title, clock="simulation")
            self._reflow(fig, (*fig.tiles, tile), len(fig.tiles))

    def _reflow(self, figure, tiles, index):
        horizontal = figure.columns == len(figure.tiles) and figure.columns > 1
        columns = len(tiles) if horizontal else min(figure.columns,sum(t.span for t in tiles))
        self.show_figure(replace(figure,tiles=tuple(tiles),rows=(),widths=(),columns=columns),index)

    def append_panel(self,panel):
        fig = self.edited()
        if fig:
            tile = self.chart(panel)
            if tile.x_group and any(p.x_group == tile.x_group and p.window != tile.window for p in fig.tiles):
                tile = replace(tile,x_group="")
            self._reflow(fig, (*fig.tiles,tile),len(fig.tiles))

    def operate(self,op):
        fig = self.edited()
        if not fig:
            return
        i = self.index
        tiles = list(fig.tiles)
        if op == "remove":
            if len(tiles) == 1:
                self.error(self.t("Añade otro panel antes de quitar el último.","Add another panel before removing the last."))
                return
            tiles.pop(i)
            i = min(i,len(tiles)-1)
        elif op == "duplicate":
            tiles.insert(i+1,tiles[i])
            i += 1
        else:
            j = i+(1 if op=="down" else -1)
            if not 0 <= j < len(tiles):
                return
            tiles[i],tiles[j] = tiles[j],tiles[i]
            i = j
            if len({tile.span for tile in tiles}) == 1:
                return self.show_figure(replace(fig,tiles=tuple(tiles)),i)
        self._reflow(fig,tiles,i)

    def add_map(self):
        fig = self.edited()
        if not fig or not self.scopes:
            return
        active = fig.tiles[self.index]
        scope = next((sc for sc in self.scopes if sc in (active.panel.query.scopes or ())),self.scopes[0])
        stamp = self.study._pinned
        if stamp is None:
            stamp = active.map.time if active.map else max(0., active.window[0])
        spec = MapSpec(scope,stamp)
        tile = map_tile(spec,self.t("Mapa","Map"))
        self.inspector.groups["map"].head.setChecked(True)
        self._reflow(fig,(*fig.tiles,tile),len(fig.tiles))
        self.inspector.ensureWidgetVisible(self.inspector.groups["map"].head)

    def fit_maps(self, group=True):
        from .figure_map import FIT_LAYERS
        fig = self.edited()
        if fig:
            item = fig.tiles[self.index]
            def fit(tile):
                layers = tile.map.fit_layers if tile.map.fit_layers is not None else FIT_LAYERS
                return replace(tile, map=replace(tile.map, roi=None, fit_layers=layers),
                               map_group=tile.map_group if group else "")
            tiles = tuple(fit(peer) if i == self.index or (group and item.map_group
                          and peer.map and peer.map_group == item.map_group) else peer
                          for i, peer in enumerate(fig.tiles))
            self.show_figure(replace(fig, tiles=tiles), self.index)

    def detail_map(self):
        """Create an independent inset, leaving the overview and any linked peers intact."""
        fig = self.edited()
        if fig:
            tile = fig.tiles[self.index]
            roi = transformed_roi(tile.map.roi, zoom=2) if tile.map.roi else None
            detail = replace(tile, title=self.t("Detalle", "Detail"), map_group="",
                             map=replace(tile.map, roi=roi, pins=()))
            i = self.index+1
            self._reflow(fig, (*fig.tiles[:i], detail, *fig.tiles[i:]), i)

    def pan(self,index,dx,dy,zoom):
        fig = self.edited()
        if fig:
            tile = fig.tiles[index]
            if tile.map and tile.map.roi:
                roi = transformed_roi(tile.map.roi,dx,dy,zoom)
                item = replace(tile,map=replace(tile.map,roi=roi))
                self.show_figure(change_tile(fig,index,item),index)

    def note(self,op):
        fig = self.edited()
        if not fig:
            return
        if not self.prepared or self.prepared.figure != fig or self.proof.figure != fig:
            self.show_figure(fig,self.index,callback=lambda:self.note(op))
            return
        k = self.inspector.notes.currentRow()
        if op != "add" and k < 0:
            return
        previous = None if op == "add" else fig.tiles[self.index].annotations[k]
        note = None
        linked = False
        if op != "remove":
            dialog = NoteDialog(self,self.prepared,self.index,previous)
            if not dialog.exec():
                return
            note,linked = dialog.note,dialog.propagate
        self.show_figure(annotate(fig,self.index,note,previous,linked),self.index)

    def open_file(self, append=False):
        filename,_ = W.QFileDialog.getOpenFileName(self,self.t("Abrir receta","Open recipe"),
                                                  str(self.directory),"Coastal Fusion (*.json)")
        if not filename:
            return
        current = self.edited() if append else None
        if not append or current:
            self.restore(Path(filename),current)

    def restore(self,path,append=None,locations=None):
        if append is None and locations is None and not self.confirm_leave():
            return
        def restored(result,error):
            if isinstance(error,SourceUnavailable):
                title = self.t("Localizar archivo original","Locate original file")
                if W.QMessageBox.question(self,title,str(error)+"\n"+
                        self.t("¿Localizar ahora?","Locate now?")) != W.QMessageBox.Yes:
                    return
                files = []
                for pattern in (("*.csv","*.json") if error.kind=="batch" else ("*.sqlite *.db *.cfc",)):
                    filename,_ = W.QFileDialog.getOpenFileName(self,title,str(path.parent),f"Datos ({pattern});;*")
                    if not filename:
                        return
                    files.append(Path(filename))
                updated = dict(locations or {})
                updated[error.fingerprint] = tuple(files) if len(files)>1 else files[0]
                self.restore(path,append,updated)
            elif result:
                if append and self.figure.tiles:
                    self.previous.append((self.figure,self.index))
                elif not append:
                    self.previous.clear()
                    self.saved = result[0].figure
                self.following.clear()
                self.directory = path.parent
                self.name = path.stem+"-2"
                self.index = len(append.tiles) if append else 0
                self.scopes = result[-1]
                self.inspector.map_btn.setEnabled(bool(self.scopes))
                self._installed(result[:-1],None)
                self.message(self.t("Receta, fuentes y series verificadas.","Recipe, sources and series verified."))
        self._start(self.t("Verificando receta y fuentes…","Verifying recipe and sources…"),
                    self.service.restore,restored,path,locations,append)

    def save(self,only_recipe=False):
        figure = self.edited()
        if not figure:
            return
        if not self.prepared or self.prepared.figure != figure or self.proof.figure != figure:
            self.show_figure(figure,self.index,callback=lambda:self.destination(only_recipe))
        else:
            self.destination(only_recipe)

    def destination(self,only_recipe):
        t = self.t
        if not only_recipe and self.proof.image.text("preflight"):
            dialog = W.QMessageBox(self)
            dialog.setWindowTitle(t("Revisión de la figura", "Figure review"))
            dialog.setIcon(W.QMessageBox.Warning)
            dialog.setText(t("Hay avisos de composición. ¿Exportar la figura igualmente?",
                             "Composition warnings. Export the figure anyway?"))
            dialog.setInformativeText(self.proof.image.text("preflight").splitlines()[0])
            dialog.setDetailedText(self.proof.image.text("preflight"))
            dialog.setStandardButtons(W.QMessageBox.Yes | W.QMessageBox.Cancel)
            dialog.setDefaultButton(W.QMessageBox.Cancel)
            if dialog.exec() != W.QMessageBox.Yes:
                return
        dialog = W.QFileDialog(self,t("Destino y nombre común","Folder and base name"),str(self.directory))
        dialog.setAcceptMode(W.QFileDialog.AcceptSave)
        dialog.setOption(W.QFileDialog.DontConfirmOverwrite)
        dialog.selectFile(self.name)
        if dialog.exec():
            selected = Path(dialog.selectedFiles()[0])
            self.directory = selected.parent
            self.name = selected.stem if selected.suffix.lower() in (".pdf",".png",".svg",".csv",".json") else selected.name
            self.export_to(self.directory,self.name,only_recipe)

    def export_to(self,directory,name,only_recipe=False):
        self.last_files = ()
        if not self.prepared or self.prepared.figure != self.figure or self.proof.figure != self.figure:
            self.error(self.t("Actualiza primero la vista previa.","Update the preview first."))
            return
        document = self.prepared
        try:
            files = output_paths(document.figure,directory,name,only_recipe=only_recipe)
            existing = [str(file.name) for file in files if file.exists()]
            if existing:
                raise ValueError(self.t("Elige otro nombre. Ya existe ","Choose another name. File exists ")+
                                 ", ".join(existing))
        except (ValueError,OSError) as exc:
            self.error(exc)
            return
        def completed(result,error):
            if error is None:
                self.last_files = tuple(result)
                self.saved = document.figure
                self.message(self.t("Guardado en ","Saved to ")+str(directory)+" · "+
                             ", ".join(p.name for p in self.last_files))
        self._start(self.t("Exportando…","Exporting…"),self.service.export,completed,document,directory,name,only_recipe)

    def dirty(self):
        if not self.figure.tiles:
            return False
        try:
            return self.inspector.edited(self.figure, self.index) != self.saved
        except (ValueError, TypeError, OverflowError):
            return True  # Invalid pending text is still an edit.

    def confirm_leave(self):
        if self.disposal_approved or self.closing or not self.dirty():
            return True
        if self._asking:
            return False
        from .figure_guard import prompt, save_pending
        self._asking = True
        try:
            self.raise_()
            answer = prompt(self)
            if answer == W.QMessageBox.Save:
                return save_pending(self)
            return answer == W.QMessageBox.Discard
        finally:
            self._asking = False

    def closeEvent(self,event):
        if not self.confirm_leave():
            event.ignore()
            return
        self.closing = True
        self.jobs.cancel(self)
        if self.jobs.pool:
            self.jobs.pool.submit(self.service.close)
        if self.study.composer is self:
            self.study.composer = None
        super().closeEvent(event)
