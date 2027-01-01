"""A view on the study's recorded publications, shared by playback and composition."""
from dataclasses import replace

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from .figure_map import MapSpec, LAYERS, MISSING_PLAN, PAIR_HELP, read_map, drag_roi, transformed_roi, paint_map
from .figure_models import Publication
from .figure_service import map_tile
from .rc_common import bi, Checks, Fold
from .study_format import clock_time
from .study_models import scope_choices, StudySpec


def _missing(key, lang):
    en = lang.startswith("en")
    if key == "nominal":
        return MISSING_PLAN[en]
    return ("La grabación no incluye instrucciones temporizadas del escenario.",
            "The recording does not include scheduled scenario instructions.")[en]


def scenario_unavailable(reader, key, lang, execution=None):
    from .figure_map_data import recorded_plan
    if reader is not None and recorded_plan(reader, key, execution):
        return ""
    return _missing(key, lang)


class Canvas(W.QWidget):
    frameChanged = C.Signal(object)
    picked = C.Signal(str, str)
    scale = .15
    style = Publication(dark=True)

    def __init__(self):
        super().__init__()
        self.start = self.scene = self.spec = None
        self.targets = []
        self.selection = ("", "")
        self.setCursor(C.Qt.OpenHandCursor)
        self.setMinimumSize(120, 110)

    def area(self):
        return C.QRectF(0, 0, self.width()/self.scale, self.height()/self.scale)

    def paintEvent(self, event):
        p = G.QPainter(self)
        self.targets.clear()
        try:
            p.fillRect(self.rect(), G.QColor("#0c1824"))
            if self.scene:
                p.setRenderHint(G.QPainter.Antialiasing)
                p.scale(self.scale, self.scale)
                if self.area().width() < 50*self.style.font_size or self.area().height() < 40*self.style.font_size:
                    return
                paint_map(p, self.area(), self.spec, self.scene, self.style, bi("es","en"), targets=self.targets)
                for target, point, box in self.targets:
                    if target == self.selection and box is None:
                        p.setPen(G.QPen(G.QColor("#fed467"), 2/self.scale))
                        p.setBrush(C.Qt.NoBrush)
                        p.drawEllipse(point, 11/self.scale, 11/self.scale)
                        break
        finally:
            p.end()

    def move_frame(self, **kw):
        if self.scene:
            self.frameChanged.emit(transformed_roi(self.spec.roi or self.scene.fit, **kw))

    def wheelEvent(self, event):
        if event.angleDelta().y():
            self.move_frame(zoom=1.25 if event.angleDelta().y()>0 else .8)
            event.accept()

    def mousePressEvent(self, event):
        if self.scene and event.button() == C.Qt.LeftButton:
            self.start = event.position()
            self.setCursor(C.Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        if self.start is not None:
            self.setCursor(C.Qt.OpenHandCursor)
            delta = event.position()-self.start
            self.start = None
            if self.scene and delta.manhattanLength() >= W.QApplication.startDragDistance():
                dx,dy = drag_roi(self.spec.roi or self.scene.fit, self.area(), self.style,
                                 delta.x()/self.scale, delta.y()/self.scale)
                self.move_frame(dx=dx,dy=dy)
            elif self.scene:
                # Hit-test actual painted markers and labels. Successive clicks on
                # coincident symbols allow both the estimate and reference to be read.
                cursor = event.position()/self.scale
                hits = []
                for key, point, box in self.targets:
                    dist = C.QLineF(cursor, point).length()*self.scale
                    if box is None and dist <= 10 or box is not None and box.contains(cursor):
                        hits.append((dist, key[0] != "track", key))
                choices = list(dict.fromkeys(key for _, _, key in sorted(hits)))
                i = choices.index(self.selection)+1 if self.selection in choices else 0
                self.picked.emit(*(choices[i % len(choices)] if choices else ("", "")))


class MapPage(W.QWidget):
    accepted = C.Signal(object)
    selected = C.Signal(str, str)
    scopeChanged = C.Signal(object)

    def __init__(self, jobs, scopes, time, lang):
        super().__init__()
        self.jobs, self.time, self.lang = jobs,time,lang
        self.pending = self.loading = False
        self.key = "recorded-map"
        self.canvas = Canvas()
        self.canvas.frameChanged.connect(self.reframe)
        self.canvas.picked.connect(self.select)
        self._scope = None
        self._nominal_requested = False
        self.split = W.QSplitter()
        self.sidebar = W.QWidget()
        self.sidebar.setMinimumWidth(204)
        self.split.addWidget(self.sidebar)
        self.split.addWidget(self.canvas)
        self.split.setStretchFactor(1,1)
        self.split.setCollapsible(1,False)
        self.split.setSizes([310,1050])
        main = W.QVBoxLayout(self)
        main.setContentsMargins(0,0,0,0)
        main.addWidget(self.split)
        self.status = W.QLabel()
        self.status.setFixedHeight(31)
        self.status.setMargin(6)
        self.status.setProperty("dynamic_text",True)
        self.status.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        main.addWidget(self.status)
        left = W.QVBoxLayout(self.sidebar)
        left.setContentsMargins(6,5,6,6)
        self.policy = W.QComboBox()
        self.policy.setProperty("literal_combo_items",True)
        self.policy.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        for choice in scope_choices(scopes,lang,metadata=jobs.session.metadata):
            self.policy.addItem(choice.label,choice.key)
        left.addWidget(self.policy)
        self.policy.setVisible(self.policy.count()>1)
        scroll = W.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(W.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(C.Qt.ScrollBarAlwaysOff)
        form = W.QWidget()
        scroll.setWidget(form)
        left.addWidget(scroll)
        body = W.QVBoxLayout(form)
        body.setContentsMargins(0,0,0,0)
        self.spec = MapSpec(self.policy.currentData(),time)
        self.layers = Checks(bi("Capas","Layers"),[(k,v[lang=="en"]) for k,v in LAYERS.items()],
                             self.spec.layers)
        self.layers.set_tips({"pairs":PAIR_HELP[lang.startswith("en")]})
        self._capabilities(None)
        self.tracks = Checks(bi("Trazas","Tracks"),expanded=False)
        self.objects = Checks(bi("Objetos","Objects"),expanded=False)
        history = self.history = Fold(bi("Rastros","Trails"),False)
        self.labels = []
        self.inputs = {}
        for name,label in (("duration",bi("Duración","Duration")),("interval",bi("Paso","Interval")),
                           ("vector_seconds",bi("Vectores","Vectors")),
                           ("observation_window",bi("Observaciones","Observations"))):
            line = W.QHBoxLayout()
            self.labels.append(W.QLabel(label))
            line.addWidget(self.labels[-1])
            spin = W.QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(.001 if name=="interval" else 0,1e15)
            spin.setValue(getattr(self.spec,name))
            spin.setSuffix(" s")
            spin.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
            spin.valueChanged.connect(self.dirty)
            line.addWidget(spin,1)
            history.form.addLayout(line)
            self.inputs[name] = spin
        for group in (self.layers,self.tracks,self.objects):
            body.addWidget(group)
            group.changed.connect(self.dirty)
        body.addWidget(history)
        body.addStretch()
        self.policy.currentIndexChanged.connect(self.dirty)
        self.apply = W.QPushButton(bi("Aplicar","Apply"))
        self.apply.clicked.connect(self.calculate)
        self.apply.setStyleSheet("background:#106c69;padding:5px")
        buttons = W.QHBoxLayout()
        self.reset = W.QPushButton(bi("Cancelar","Cancel"))
        self.reset.clicked.connect(self.revert)
        for button in (self.reset, self.apply):
            button.setMinimumHeight(34)
            button.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
            buttons.addWidget(button, 1)
        left.addLayout(buttons)
        self.reset.setEnabled(False)
        line = W.QHBoxLayout()
        self.insert = W.QPushButton(bi("Añadir","Add"))
        self.cancel = W.QPushButton(bi("Cancelar","Cancel"))
        self.insert.clicked.connect(lambda:self.accepted.emit(self.document()))
        self.cancel.clicked.connect(lambda:self.accepted.emit(()))
        line.addWidget(self.cancel)
        line.addWidget(self.insert)
        left.addLayout(line)
        self.for_figure(False)
        self.refresh()

    @property
    def selection(self):
        return self.canvas.selection

    def select(self, kind, identifier):
        if self.loading and kind:
            return
        self.canvas.selection = kind, identifier
        self.canvas.update()
        self.selected.emit(kind, identifier)

    def _capabilities(self, scene):
        reasons = {}
        if scene is None or not scene.nominal_available:
            reasons["nominal"] = _missing("nominal", self.lang)
        if scene is not None and scene.origin is None:
            reasons["atlas"] = bi("Falta el origen geográfico.", "The geographic origin is missing.")
        if self.layers.model.disabled != reasons:
            self.layers.set_disabled(reasons)

    def show_nominal(self):
        if self.loading:
            self._nominal_requested = True
        elif self.canvas.scene and self.canvas.scene.nominal_available and "nominal" not in self.spec.layers:
            self.layers.set_selected((*self.layers.selected(), "nominal"))
            self.calculate()

    def revert(self):
        with C.QSignalBlocker(self.policy):
            self.policy.setCurrentIndex(next(i for i in range(self.policy.count())
                                             if self.policy.itemData(i) == self.spec.scope))
        for name, spin in self.inputs.items():
            with C.QSignalBlocker(spin):
                spin.setValue(getattr(self.spec, name))
        self.layers.set_selected(self.spec.layers)
        self.pending = False
        self.reset.setEnabled(False)
        self.apply.setText(bi("Aplicar","Apply"))
        if not self.loading and self.canvas.scene:
            self.finished(self.canvas.scene, None)

    def for_figure(self, adding):
        self.reset.setVisible(not adding)
        for b in (self.cancel,self.insert):
            b.setVisible(adding)

    def retranslate(self,lang):
        self.lang = lang
        scopes = [self.policy.itemData(i) for i in range(self.policy.count())]
        for i,choice in enumerate(scope_choices(scopes,lang,metadata=self.jobs.session.metadata)):
            self.policy.setItemText(i,choice.label)
        for group,caption in ((self.layers,bi("Capas","Layers")),(self.tracks,bi("Trazas","Tracks")),
                              (self.objects,bi("Objetos","Objects"))):
            group.header.setText(caption)
            group.header.setToolTip(caption)
            group.search.setPlaceholderText(bi("Buscar…","Search…"))
            group.only.setText(bi("Solo seleccionadas","Selected only"))
            group._filter()
        self.layers.set_items([(k,v[lang=="en"]) for k,v in LAYERS.items()])
        self.layers.set_tips({"pairs":PAIR_HELP[lang.startswith("en")]})
        self._capabilities(self.canvas.scene)
        self.history.header.setText(bi("Rastros","Trails"))
        for label,text in zip(self.labels,[bi("Duración","Duration"),bi("Paso","Interval"),
                                          bi("Vectores","Vectors"),bi("Observaciones","Observations")]):
            label.setText(text)
        self.insert.setText(bi("Añadir","Add"))
        self.cancel.setText(bi("Cancelar","Cancel"))
        self.reset.setText(bi("Cancelar","Cancel"))
        self.apply.setText(bi("Aplicar","Apply")+("  •" if self.pending else ""))
        if not self.loading and self.canvas.scene:
            self.finished(self.canvas.scene,None)

    def dirty(self,*_):
        self.pending = True
        self.reset.setEnabled(True)
        self.insert.setEnabled(False)
        self.apply.setText(bi("Aplicar  •","Apply  •"))

    def use_variant(self, variant):
        if self.spec.scope.variant == variant:
            return
        # Table changes must not apply uncommitted layer edits.
        for index in range(self.policy.count()):
            scope = self.policy.itemData(index)
            if scope.variant == variant and scope.execution == self.spec.scope.execution:
                with C.QSignalBlocker(self.policy):
                    self.policy.setCurrentIndex(index)
                self.spec = replace(self.spec, scope=scope, tracks=None, objects=None)
                self.refresh()
                return

    def calculate(self):
        def selection(group):
            return None if len(group.selected()) == len(group.model.rows) else group.selected()
        scope = self.policy.currentData()
        tracks, objects = selection(self.tracks), selection(self.objects)
        if scope != self.spec.scope:
            tracks = objects = None
        reframe = (scope, tracks, objects) != (self.spec.scope, self.spec.tracks, self.spec.objects)
        self.spec = replace(self.spec,scope=scope,tracks=tracks,
                            objects=objects,layers=self.layers.selected(),roi=None if reframe else self.spec.roi,
                            **{k:v.value() for k,v in self.inputs.items()})
        self.pending = False
        self.reset.setEnabled(False)
        self.apply.setText(bi("Aplicar","Apply"))
        self.refresh()

    def reframe(self,roi):
        self.spec = replace(self.spec,roi=roi)
        self.refresh()

    def seek(self,time):
        if time != self.spec.time:
            self.spec = replace(self.spec,time=time)
            self.refresh()

    def refresh(self):
        self.loading = True
        self.insert.setEnabled(False)
        self.status.setText(bi("Consultando posiciones…","Reading positions…"))
        self.jobs.submit(self.key,self.finished,self._read,self.spec)

    def _read(self,control,spec):
        sources = tuple(s for s in self.jobs.session.sources if spec.scope in s.info.scopes)
        for source in sources:
            source.check_revision()
        catalogue = self.jobs.session.query(control,StudySpec(scopes=frozenset((spec.scope,))),
                                            self.lang,catalogue=True)
        scene = read_map(sources,spec,control)
        # A track may have left the visible time window. Keep the scope's full
        # inventory available and preserve a selection across seeks.
        tracks = set(scene.tracks).union(item.identifier for item in catalogue["tracks"])
        objects = {item.identifier:item.label for item in catalogue["objects"]}
        objects.update(scene.objects)
        return replace(scene,tracks=tuple(sorted(tracks)),objects=tuple(sorted(objects.items())))

    def finished(self,scene,error):
        self.loading = False
        if error:
            self._nominal_requested = False
            if self.canvas.spec is not None:
                self.spec = self.canvas.spec
                self.dirty()
            self.select("", "")
            self.status.setText(str(error))
            self.status.setToolTip(str(error))
            return
        self.canvas.scene = scene
        self.canvas.spec = self.spec
        self.canvas.targets.clear()
        self.canvas.update()
        self._capabilities(scene)
        if self._nominal_requested:
            self._nominal_requested = False
            self.show_nominal()
            if self.loading:
                return
        changed = self._scope != self.spec.scope
        if changed:
            self._scope = self.spec.scope
            self.scopeChanged.emit(self._scope)
        if self.selection[0]:
            present = not changed and any(row["drawn"] and "x" in row and
                       (row["kind"],row["entity"]) == self.selection for row in scene.rows)
            self.select(*(self.selection if present else ("", "")))
        for group,items,chosen in ((self.tracks,[(t,t) for t in scene.tracks],self.spec.tracks),
                                   (self.objects,scene.objects,self.spec.objects)):
            group.setVisible(bool(items))
            if not self.pending:
                group.set_items(items,[k for k,_ in items] if chosen is None else chosen)
        self.insert.setEnabled(not self.pending)
        text = "   ·   ".join(filter(None,(clock_time(self.spec.time,self.lang),
                              scene.note[self.lang=="en"],
                              bi("Clic para inspeccionar · Rueda para ampliar · Arrastra para desplazar",
                                 "Click to inspect · Scroll to zoom · Drag to pan"))))
        self.status.setText(text)
        self.status.setToolTip(text)

    def document(self):
        if self.pending or self.loading or not self.canvas.scene:
            raise ValueError(bi("Aplica la selección y espera al mapa.","Apply the selection and wait for the map."))
        return (map_tile(self.spec,clock_time(self.spec.time,self.lang)),)
