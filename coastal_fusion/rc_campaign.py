"""Campaign page of Analysis, sharing sources and jobs with the compositor."""
from dataclasses import replace
from math import ceil
from pathlib import Path
from uuid import uuid4

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from .analysis_contracts import WorkControl
from .campaign_table import Results
from .campaign_view import project, question
from .experiment_data import describe
from .rc_campaign_controls import Controls
from .rc_campaign_data import MENU, PRESETS, calculate, combine, open_campaign
from .rc_campaign_plot import Chart, Context
from .rc_common import Checks, bi, control_icon
from .study_panels import Caption, QueryProgress

Qt = C.Qt


def _button(text,hint,action=None):
    b = W.QToolButton()
    b.setText(text)
    icons = {"⌄":"fold","›":"expand","⛶":"maximize","•••":"more","×":"close"}
    if text in icons:
        b.setText("")
        b.setIcon(control_icon(icons[text]))
    elif text=="◧":
        b.setText("")
        b.setArrowType(Qt.LeftArrow)
    b.setToolTip(hint)
    b.setAccessibleName(hint)
    b.setAutoRaise(True)
    b.setStyleSheet("QToolButton{background:transparent;color:#aec4d5;padding:3px 6px;border:0}"
                   "QToolButton:hover,QToolButton:checked{background:#26435a;color:#fff}"
                   "QToolButton::menu-indicator{image:none}")
    if action:
        b.clicked.connect(action)
    return b


def _scroll(widget):
    scroll = W.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(W.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidget(widget)
    return scroll


def _column(widget,margin=0,space=0):
    layout = W.QVBoxLayout(widget)
    layout.setContentsMargins(margin,margin,margin,margin)
    layout.setSpacing(space)
    return layout


def _bar():
    widget = W.QWidget()
    layout = W.QHBoxLayout(widget)
    layout.setContentsMargins(8,1,6,1)
    layout.setSpacing(4)
    widget.setFixedHeight(max(34,widget.fontMetrics().height()+16))
    return widget


def _compute(control,service,figure,previous,draft,catalogue):
    doc = calculate(control,service,figure,previous)
    control.checkpoint()
    return Context(doc,draft,catalogue)


class _Legend(W.QWidget):
    """Hide the entire compact key if it would not fit. Series remains searchable."""
    def __init__(self,panel):
        super().__init__()
        self.panel = panel
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.rectangles = []

    def paintEvent(self,e):
        self.rectangles = []
        ctx = self.panel.ctx
        fm = self.fontMetrics()
        if self.panel.owner.series.isVisible() or sum(fm.horizontalAdvance(v)+46 for v in ctx.legend.values())>self.width():
            return
        painter = G.QPainter(self)
        x = 3
        y = self.height()//2
        for key in sorted(ctx.legend,key=lambda k:k not in ctx.stars):
            text = ctx.legend[key]
            width = fm.horizontalAdvance(text)+46
            col = G.QColor(ctx.color(key))
            painter.setOpacity(.38 if key in ctx.hidden else 1.)
            if ctx.family=="stack":
                painter.fillRect(C.QRect(x,y-6,13,13),col)
            else:
                style = (Qt.SolidLine,Qt.DashLine,Qt.DashDotLine,Qt.DotLine)[ctx.slot(key)%4]
                painter.setPen(G.QPen(col,3 if key in ctx.stars else 2,style))
                painter.drawLine(x,y,x+22,y)
                if style==Qt.SolidLine:
                    painter.setBrush(col)
                    painter.drawEllipse(C.QPoint(x+11,y),2,2)
            painter.setPen(G.QColor("#ddedf8"))
            painter.drawText(C.QRect(x+29,0,width-29,self.height()),Qt.AlignVCenter,text)
            self.rectangles.append((x,x+width,key))
            x += width
        painter.end()

    def mousePressEvent(self,event):
        ctx = self.panel.ctx
        for left,right,key in self.rectangles:
            if left<=event.position().x()<=right:
                target = ctx.stars if event.button()==Qt.RightButton else ctx.hidden
                target.symmetric_difference_update([key])
                self.panel.redraw()
                return
        self.panel.owner.toggle_series(self.panel)


class Panel(W.QWidget):
    def __init__(self,owner,ctx):
        super().__init__()
        self.owner,self.ctx,self.draft = owner,ctx,ctx.draft
        self.folded = False
        self.focused = None
        self.layout_cols = 0
        self.expanded_height = self.maximumHeight()
        layout = _column(self,0,4)
        self.header = _bar()
        self.header.setObjectName("rcPanel")
        line = self.header.layout()
        self.collapse = _button("⌄",bi("Plegar","Collapse"),self.fold)
        line.addWidget(self.collapse)
        self.name = W.QPushButton(ctx.title)
        self.name.setSizePolicy(W.QSizePolicy.MinimumExpanding,W.QSizePolicy.Fixed)
        self.name.setMinimumWidth(60)
        self.name.setToolTip(ctx.title)
        self.name.setStyleSheet("QPushButton{border:none;background:transparent;text-align:left;"
                                "font-weight:600;padding:1px 5px}")
        self.name.clicked.connect(lambda:owner.select(self))
        line.addWidget(self.name)
        self.legend = _Legend(self)
        line.addWidget(self.legend,1)
        self.series_button = _button(bi("Series","Series"),bi("Visibilidad y resaltado","Visibility and emphasis"),
                                     lambda:owner.toggle_series(self))
        line.addWidget(self.series_button)
        self.max_button = _button("⛶",bi("Maximizar o restaurar","Maximise or restore"),lambda:owner.maximise(self))
        line.addWidget(self.max_button)
        more = _button("•••",bi("Opciones","Options"))
        menu = W.QMenu(more)
        for label,action in [
            (bi("Configurar","Configure"),lambda:owner.edit_panel(self)),
            (bi("Información de la gráfica","Chart information"),lambda:owner.details(self)),
            (bi("Componer con esta gráfica","Compose with this chart"),lambda:owner.composeRequested.emit(self.ctx.document)),
            (bi("Subir","Move up"),lambda:owner.move_panel(self,-1)),
            (bi("Bajar","Move down"),lambda:owner.move_panel(self,1)),
            (bi("Quitar gráfica","Remove chart"),lambda:owner.remove(self))]:
            menu.addAction(label,action)
        def update_menu():
            configure,info,compose,up,down,remove = menu.actions()
            index = owner.panels.index(self)
            up.setEnabled(index>0 and not owner.maximised)
            down.setEnabled(index<len(owner.panels)-1 and not owner.maximised)
            for entry in (configure,info,compose,remove):
                entry.setEnabled(not owner.adding)
            compose.setEnabled(not owner.adding and self.draft==self.ctx.draft)
        menu.aboutToShow.connect(update_menu)
        more.setMenu(menu)
        more.setPopupMode(W.QToolButton.InstantPopup)
        line.addWidget(more)
        layout.addWidget(self.header)
        self.grid = W.QGridLayout()
        self.grid.setSpacing(7)
        self.grid.setContentsMargins(0,0,0,0)
        layout.addLayout(self.grid,1)
        self.blocks,self.charts = [],[]
        for i,facet in enumerate(ctx.facets):
            box = W.QWidget()
            column = _column(box)
            if facet.title!=ctx.title and facet.title:
                header = _bar()
                header.setObjectName("rcFacet")
                header.setStyleSheet("QWidget#rcFacet{background:#152c3e}")
                caption = Caption()
                caption.display(facet.title)
                caption.setStyleSheet("font-weight:600;color:#e3edf8;background:transparent")
                header.layout().addWidget(caption,1)
                if len(ctx.facets)>1:
                    header.layout().addWidget(_button("⛶",bi("Ampliar o restaurar","Expand or restore"),
                                                      lambda _,index=i:self.focus(index)))
                column.addWidget(header)
            chart = Chart(ctx,facet)
            chart.inspect.connect(lambda text:owner.reading(self,text))
            chart.hover.connect(self.cursor)
            chart.activate.connect(lambda:owner.select(self))
            column.addWidget(chart,1)
            self.charts.append(chart)
            self.blocks.append(box)
        for chart in self.charts:
            chart.peers = self.charts
        self.reflow()
        self.set_active(False)

    def set_active(self,active):
        edge = "#50dfca" if active else "#294153"
        self.header.setStyleSheet("QWidget#rcPanel{background:#172d40;border-left:3px solid "+edge+"}")

    def focus(self,index):
        self.focused = index if self.focused!=index else None
        self.reflow(True)

    def cursor(self,x):
        for plot in self.charts[0].linked:
            if plot.cursor!=x:
                plot.cursor = x
                plot.update()

    def redraw(self):
        for chart in self.charts:
            chart.invalidate()
        self.legend.update()

    def fold(self):
        self.folded = not self.folded
        self.collapse.setIcon(control_icon("expand" if self.folded else "fold"))
        self.collapse.setToolTip(bi("Desplegar","Expand") if self.folded else bi("Plegar","Collapse"))
        self.reflow(True)
        self.owner.stretch()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        available = max(60,self.width()-(self.series_button.sizeHint().width()+150))
        self.name.setMaximumWidth(min(available,self.name.fontMetrics().horizontalAdvance(self.ctx.title)+16))
        self.name.setText(self.name.fontMetrics().elidedText(self.ctx.title,Qt.ElideRight,available-14))
        self.reflow()

    def reflow(self,force=False):
        count = len(self.blocks)
        width = self.width()
        cols = 1 if count<=2 or self.focused is not None else min(ceil(count**.5),max(1,width//420))
        if self.layout_cols==cols and not force:
            return
        old = self.layout_cols
        self.layout_cols = cols
        for i in range(old):
            self.grid.setColumnStretch(i,0)
        for i in range(cols):
            self.grid.setColumnStretch(i,1)
        for i,box in enumerate(self.blocks):
            self.grid.removeWidget(box)
            visible = not self.folded and self.focused in (None,i)
            box.setVisible(visible)
            if visible:
                row,col = divmod(i if self.focused is None else 0,cols)
                self.grid.addWidget(box,row,col)
            elif box.parent() is None:
                box.setParent(self)
        self.setMaximumHeight(self.header.height() if self.folded else self.expanded_height)


class CampaignWorkspace(W.QWidget):
    ready = C.Signal()
    added = C.Signal(object)
    cancelled = C.Signal()
    failed = C.Signal(str)
    singleRecording = C.Signal(str)
    composeRequested = C.Signal(object)

    def __init__(self,jobs,service,lang="es",parent=None):
        super().__init__(parent)
        self.jobs,self.service,self.lang = jobs,service,lang
        self.catalogue,self.prepared,self.current = None,None,None
        self.panels = []
        self.pending = self.busy = self.adding = self.opening = False
        self.source_name = ""
        self.fmt = "mm:ss"
        self.maximised = None
        self.linked = False
        self.error_text = ""
        self._language = None
        self.jobs.progress.connect(self.progress)
        root = _column(self,0,3)
        self.split = W.QSplitter()
        root.addWidget(self.split,1)
        self.sidebar = W.QWidget()
        self.sidebar.setMinimumWidth(222)
        self.split.addWidget(self.sidebar)
        side = _column(self.sidebar,0,1)
        bar = _bar()
        self.config_label = W.QLabel(bi("Configuración","Settings"))
        bar.layout().addWidget(self.config_label,1)
        self.hide_button = _button("◧",bi("Ocultar lateral","Hide sidebar"),self.toggle_sidebar)
        bar.layout().addWidget(self.hide_button)
        side.addWidget(bar)
        self.controls = Controls()
        self.controls.edited.connect(self.changed)
        self.scroll = _scroll(self.controls)
        side.addWidget(self.scroll,1)
        self.notice = Caption()
        self.notice.setAlignment(Qt.AlignCenter)
        self.notice.setStyleSheet("color:#ffc270")
        self.activity = W.QStackedWidget()
        self.activity.setFixedHeight(self.fontMetrics().height()+8)
        self.progress_bar = QueryProgress()
        self.activity.addWidget(self.notice)
        self.activity.addWidget(self.progress_bar)
        side.addWidget(self.activity)
        actions = W.QHBoxLayout()
        actions.setContentsMargins(10,0,10,7)
        self.cancel = W.QPushButton(bi("Cancelar","Cancel"))
        self.cancel.clicked.connect(self.stop)
        self.cancel.setEnabled(False)
        actions.addWidget(self.cancel)
        self.apply = W.QPushButton(bi("Aplicar","Apply"))
        self.apply.setIcon(self.apply.style().standardIcon(W.QStyle.SP_DialogApplyButton))
        self.apply.setObjectName("primary")
        self.apply.setStyleSheet("QPushButton#primary{background:#0f706e;border:1px solid #26988a;"
                                "font-weight:600;min-height:23px}QPushButton#primary:hover{background:#168e82}"
                                "QPushButton#primary:disabled{background:#173340;color:#7998a8}")
        self.apply.clicked.connect(self.calculate)
        self.apply.setEnabled(False)
        height = max(self.apply.sizeHint().height(),self.cancel.sizeHint().height())
        self.apply.setFixedHeight(height)
        self.cancel.setFixedHeight(height)
        actions.addWidget(self.apply,1)
        side.addLayout(actions)
        self.center = W.QStackedWidget()
        self.center.setMinimumWidth(300)
        self.split.addWidget(self.center)
        self.board = W.QWidget()
        self.stack = _column(self.board,4,8)
        self.stack.addStretch()
        self.area = _scroll(self.board)
        self.center.addWidget(self.area)
        self.series = W.QWidget()
        self.series.setMinimumWidth(210)
        column = _column(self.series)
        bar = _bar()
        bar.layout().addWidget(W.QLabel(bi("Series","Series")),1)
        self.series_close = _button("×",bi("Cerrar","Close"),self.series.hide)
        bar.layout().addWidget(self.series_close)
        column.addWidget(bar)
        pane = W.QWidget()
        col = _column(pane)
        self.visible = Checks(bi("Mostrar","Show"))
        self.stars = Checks(bi("Resaltar","Highlight"))
        for widget in (self.visible,self.stars):
            widget.changed.connect(self.visual)
            col.addWidget(widget)
        col.addStretch()
        column.addWidget(_scroll(pane),1)
        self.split.insertWidget(1,self.series)
        self.split.setSizes((322,285,1000))
        for index in range(3):
            self.split.setStretchFactor(index,1 if index==2 else 0)
            self.split.setCollapsible(index,False)
        self.series.hide()
        self.status = Caption()
        self.status.setMargin(6)
        self.status.setStyleSheet("background:#142839;color:#cae2ee")
        self.status.setFixedHeight(max(34,self.fontMetrics().height()+14))
        root.addWidget(self.status)
        self.message(bi("Abre una campaña.","Open a campaign."))

    @property
    def options(self):
        if not self.catalogue:
            return ()
        return tuple((k,bi(*label)) for k,label in MENU.items()
                     if PRESETS[k][0] in self.catalogue.kinds or k in ("cut","subset"))

    @property
    def unavailable(self):
        return {key:bi(*v) for key,v in self.catalogue.unavailable.items()} if self.catalogue else {}

    def message(self,text):
        self.status.display(text)

    def progress(self,key,status):
        if key is self and self.busy:
            n,total,_ = status
            self.progress_bar.display(self.stage,n,total)

    def _working(self,on,text=""):
        self.busy = on
        self.controls.setEnabled(not on and bool(self.catalogue))
        self.cancel.setEnabled(on or self.adding or self.pending)
        self.stage = text
        if on:
            self.progress_bar.display(text)
        self.activity.setCurrentWidget(self.progress_bar if on else self.notice)
        self.board.setEnabled(not on)
        self.apply.setEnabled(not on and bool(self.catalogue))
        if not on and self._language:
            C.QTimer.singleShot(0,self._translate_pending)

    def _error(self,error):
        self._working(False)
        self.error_text = describe(error,self.lang)
        if self.lang=="es" and self.error_text.startswith("Inconsistent original"):
            self.error_text = "Los costes originales no concuerdan con las asociaciones registradas."
        self.message(self.error_text)
        if self.opening:
            self.opening = False
            self.failed.emit(self.error_text)

    def load(self,paths,*,archive=False):
        self.error_text = ""
        self.opening = True
        paths = tuple(paths)
        if len(paths)==1 and Path(paths[0]).suffix.casefold()==".cfc":
            message = bi("Leyendo captura compacta…","Reading compact capture…")
        elif paths and all(Path(p).suffix.casefold() in (".sqlite",".cfc") for p in paths):
            message = bi("Leyendo capturas…","Reading captures…")
        else:
            message = bi("Leyendo campaña…","Reading campaign…")
        self._working(True,message)
        self.jobs.submit(self,self._loaded,open_campaign,self.service,paths,self.lang,archive)

    def _loaded(self,cat,error):
        if error is not None:
            self._error(error)
            return
        if isinstance(cat,Path):
            self.opening = False
            self._working(False)
            self.singleRecording.emit(str(cat))
            return
        for panel in self.panels:
            self.stack.removeWidget(panel)
            panel.hide()
            panel.deleteLater()
        self.panels.clear()
        self.prepared = self.current = self.maximised = None
        self.adding = False
        self.catalogue,self.source_name = cat,str(cat.name)
        self.controls.set_catalogue(cat,self.lang)
        self.controls.set_time_format(self.fmt)
        self.series.hide()
        self._working(False)
        self.calculate()

    def changed(self):
        if self.busy or not self.catalogue:
            return
        draft = self.controls.snapshot()
        self.pending = self.adding or not self.current or draft!=self.current.ctx.draft
        self.cancel.setEnabled(self.pending and (self.adding or bool(self.current)))
        if self.current and not self.adding:
            self.current.draft = draft
        count = len(draft.scopes(self.catalogue))
        selected = draft.selections
        variants = set(selected["variant"])
        if draft.family=="paired":
            variants.add(draft.baseline)
        expected = len(selected["scenario"])*len(selected["condition"])*len(selected["seed"])*len(variants)
        support = str(count) if count>=expected else bi(f"{count} de {expected}",f"{count} of {expected}")
        label = support+" "+(bi("combinación","combination") if expected==1 else bi("combinaciones","combinations"))
        if draft.kind=="sensitivity" or draft.kind=="object" and draft.mode=="subset":
            label += bi(" con estados"," with states")
        self.controls.count.setText(label)
        try:
            draft.build(self.catalogue,self.lang,self.fmt,"preview")
        except ValueError as exc:
            self.apply.setEnabled(False)
            self.notice.display(describe(exc,self.lang))
            return
        self.apply.setEnabled(True)
        self.notice.display(bi("Cambios pendientes","Pending changes") if self.pending else "")

    def configure(self,kind):
        if not self.catalogue or self.busy:
            return False
        self.sidebar.show()
        self.center.setCurrentWidget(self.area)
        valid = self.controls.configure(kind)
        self.scroll.verticalScrollBar().setValue(0)
        self.changed()
        return valid

    def add(self,kind="gospa"):
        if self.busy or not self.catalogue:
            return
        self.adding = True
        self.cancel.setEnabled(True)
        if not self.configure(kind):
            self.stop()

    def calculate(self):
        if self.busy or not self.catalogue:
            return
        self.changed()
        if not self.apply.isEnabled():
            if self.opening:
                self._error(ValueError(self.notice.value))
            return
        draft = self.controls.snapshot()
        figure = draft.build(self.catalogue,self.lang,self.fmt,"c_"+uuid4().hex)
        self.error_text = ""
        self._working(True,bi("Calculando…","Calculating…"))
        previous = self.current.ctx.document if self.current else None
        self.jobs.submit(self,self._calculated,_compute,self.service,figure,previous,draft,self.catalogue)

    def _calculated(self,ctx,error):
        self._working(False)
        if error is not None:
            self._error(error)
            return
        was_adding = self.adding
        panel = Panel(self,ctx)
        self.maximised = None
        for item in self.panels:
            item.show()
        if self.current and not was_adding:
            old = self.current
            index = self.panels.index(old)
            self.stack.removeWidget(old)
            old.hide()
            old.deleteLater()
            self.panels[index] = panel
        else:
            index = len(self.panels)
            self.panels.append(panel)
        self.stack.insertWidget(index,panel,1)
        self.current = None if not was_adding else self.current
        self.adding = False
        self.opening = False
        self.center.setCurrentWidget(self.area)
        self.stretch()
        self.select(panel)
        self._documents()
        self.ready.emit()
        if was_adding:
            self.added.emit(ctx.document)
        self.area.ensureWidgetVisible(panel,0,0)

    def _documents(self):
        self.prepared = combine([p.ctx.document for p in self.panels],self.lang)
        self._link_panels()
        for panel in self.panels:
            panel.max_button.setEnabled(len(self.panels)>1)
            panel.max_button.setIcon(control_icon("restore" if self.maximised is panel else "maximize"))

    def set_linked(self,enabled):
        if self.linked!=enabled:
            self.linked = enabled
            self._link_panels()

    def _link_panels(self):
        # A shared inspection domain never modifies the intervals of the estimators.
        together = [p for p in self.panels if self.linked and p.ctx.family=="time"]
        groups = [together] if together else []
        groups.extend([p] for p in self.panels if p not in together)
        for panels in groups:
            charts = tuple(ch for p in panels for ch in p.charts)
            extents = [p.ctx.document.figure.tiles[0].window for p in panels if p.ctx.curves]
            domain = (min(a for a,_ in extents),max(b for _,b in extents)) if extents else None
            pinned = next((p.ctx.pinned for p in panels if p.ctx.pinned[0] is not None),(None,""))
            prior = next((p.ctx.window for p in panels if p.ctx.domain==domain and p.ctx.window!=domain),domain)
            for p in panels:
                p.ctx.domain,p.ctx.window,p.ctx.pinned = domain,prior,pinned
                for chart in p.charts:
                    if chart.linked!=charts:
                        chart.linked = charts
                        chart.cursor = pinned[0]
                        chart.invalidate()

    def stretch(self):
        self.stack.setStretch(self.stack.count()-1,0 if any(not p.folded for p in self.panels) else 1)

    def select(self,panel):
        if self.adding or self.busy or panel not in self.panels:
            return
        if panel is not self.current:
            if self.current:
                self.current.set_active(False)
            self.current = panel
            panel.set_active(True)
            self.controls.restore(panel.draft)
            self.changed()
            self.sync_series()
        self.reading(panel,"")

    def edit_panel(self,panel):
        self.select(panel)
        self.sidebar.show()
        self.scroll.verticalScrollBar().setValue(0)

    def move_panel(self,panel,delta):
        index = self.panels.index(panel)
        target = index+delta
        if 0<=target<len(self.panels):
            self.panels.pop(index)
            self.panels.insert(target,panel)
            self.stack.removeWidget(panel)
            self.stack.insertWidget(target,panel,1)
            self._documents()

    def remove(self,panel):
        if self.adding:
            return
        self.panels.remove(panel)
        self.stack.removeWidget(panel)
        panel.hide()
        panel.deleteLater()
        self.maximised = None
        for item in self.panels:
            item.show()
        if self.current is panel:
            self.current = None
            if self.panels:
                self.select(self.panels[0])
            else:
                self.series.hide()
                self.message(bi("Selecciona una gráfica y pulsa Aplicar.","Choose a chart and click Apply."))
        self._documents()
        self.stretch()

    def maximise(self,panel):
        self.maximised = None if self.maximised is panel else panel
        if panel.folded:
            panel.fold()
        self.select(panel)
        for item in self.panels:
            item.setVisible(not self.maximised or item is panel)
            item.max_button.setIcon(control_icon("restore" if self.maximised is item else "maximize"))

    def toggle_sidebar(self):
        self.sidebar.setVisible(self.sidebar.isHidden())

    def sync_series(self):
        if self.current and not self.series.isHidden():
            ctx = self.current.ctx
            items = tuple((k,label) for k,label in ctx.legend.items())
            self.visible.set_items(items,set(ctx.legend)-ctx.hidden)
            self.stars.set_items(items,ctx.stars)

    def toggle_series(self,panel):
        was_open = self.series.isVisible() and self.current is panel
        self.select(panel)
        self.series.setVisible(not was_open)
        self.sync_series()
        for item in self.panels:
            item.legend.update()

    def visual(self):
        if self.current:
            ctx = self.current.ctx
            ctx.hidden = set(ctx.legend).difference(self.visible.selected())
            ctx.stars = set(self.stars.selected())
            self.current.redraw()

    def reading(self,panel,text):
        if self.busy or self.error_text:
            return
        target = panel if text else self.current
        if target:
            self.message(text or target.ctx.population())

    def details(self,panel=None):
        panel = panel or self.current
        if not panel:
            return
        self.select(panel)
        page = W.QWidget()
        col = _column(page)
        ctx = panel.ctx
        selected = ctx.draft.selections
        interval = ctx.draft.start+" – "+ctx.draft.end if ctx.draft.start else bi("Intervalo completo","Full interval")
        n,m = len(selected["condition"]),len(selected["variant"])
        summary = W.QLabel("    ·    ".join((ctx.title,bi(f"Condiciones {n}",f"Conditions {n}"),
                           bi(f"Políticas {m}",f"Policies {m}"),interval,ctx.population())))
        summary.setWordWrap(True)
        summary.setMargin(10)
        col.addWidget(summary)
        bar = _bar()
        select = W.QComboBox()
        for tile in panel.ctx.document.figure.tiles:
            select.addItem(tile.title or ctx.title)
        select.setVisible(select.count()>1)
        bar.layout().addWidget(select,1)
        source = W.QComboBox()
        source.addItems([bi("Estadísticos","Statistics"),bi("Observaciones","Observations"),bi("Exclusiones","Exclusions")])
        bar.layout().addWidget(source)
        back = W.QPushButton(bi("Volver","Back"))
        bar.layout().addWidget(back)
        col.addWidget(bar)
        table = W.QTableView()
        table.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        table.horizontalHeader().setDefaultSectionSize(145)
        col.addWidget(table,1)
        def reset():
            data = panel.ctx.document.data[select.currentIndex()].result
            source.model().item(2).setEnabled(bool(data.excluded))
            source.model().item(2).setToolTip("" if data.excluded else bi("Sin exclusiones","No exclusions"))
            if source.currentIndex()==2 and not data.excluded:
                source.setCurrentIndex(0)
                return
            rows = (data.rows,data.samples,data.excluded)[source.currentIndex()]
            old = table.model()
            model = Results(rows,self.lang,table)
            public = {"condition","variant","metric","unit","reason","value","n","mean",
                      "median","q1","q3","std","min","max","missing","samples"}
            if ctx.spec.baseline:
                public.update(("baseline","variant_value","baseline_value"))
            if ctx.family=="time":
                public.add("time")
            elif ctx.family=="cut" or ctx.cut_axis:
                public.add("c")
            if None not in ctx.draft.selections["seed"]:
                public.add("seed")
            if ctx.view.uncertainty=="ci":
                public.update(("ci_low","ci_high"))
            if rows:
                # Samples is virtual: scanning every publication here would block the UI.
                model.keys = tuple(k for k in model.keys if k in public and
                                   (source.currentIndex()==1 or any(r.get(k) is not None for r in rows)))
            table.setModel(model)
            if old:
                old.deleteLater()
        def close():
            self.center.setCurrentWidget(self.area)
            self.center.removeWidget(page)
            page.deleteLater()
        select.currentIndexChanged.connect(reset)
        source.currentIndexChanged.connect(reset)
        back.clicked.connect(close)
        reset()
        self.center.addWidget(page)
        self.center.setCurrentWidget(page)

    def set_time_format(self,fmt):
        if fmt==self.fmt:
            return
        self.fmt = fmt
        self.controls.set_time_format(fmt)
        for panel in self.panels:
            ctx = panel.ctx
            ctx.pinned = (None,"")
            panel.cursor(None)
            ctx.format = "s" if fmt=="s" else "ms"
            for owner in (ctx,panel):
                owner.draft = replace(owner.draft,start=self.controls.reformat(owner.draft.start),
                                      end=self.controls.reformat(owner.draft.end))
            doc = ctx.document
            ctx.document = replace(doc,figure=replace(doc.figure,tiles=tuple(
                replace(t,time_format=ctx.format) for t in doc.figure.tiles)))
            panel.redraw()
        self._documents()
        if self.current:
            self.reading(self.current,"")

    def _translate_pending(self):
        if self._language and not self.busy:
            self.retranslate(self._language)

    def retranslate(self,language):
        """Relabel existing results, including edited but unapplied selections."""
        if self.busy:
            self._language = language
            return
        self._language = None
        if self.lang == language:
            return
        self.lang = language
        self.config_label.setText(bi("Configuración","Settings"))
        self.hide_button.setToolTip(bi("Ocultar lateral","Hide sidebar"))
        self.series_close.setToolTip(bi("Cerrar","Close"))
        self.apply.setText(bi("Aplicar","Apply"))
        self.cancel.setText(bi("Cancelar","Cancel"))
        for field,title in ((self.visible,bi("Mostrar","Show")),(self.stars,bi("Resaltar","Highlight"))):
            field.header.setText(title)
            field.search.setPlaceholderText(bi("Buscar…","Search…"))
            field.only.setText(bi("Solo seleccionadas","Selected only"))
        old = self.scroll.takeWidget()
        self.controls = Controls()
        self.scroll.setWidget(self.controls)
        self.controls.edited.connect(self.changed)
        old.deleteLater()
        if self.catalogue is None:
            self.message(bi("Abre una campaña.","Open a campaign."))
            return
        cat = self.catalogue = self.catalogue.translated(language)
        self.controls.set_catalogue(cat,language)
        self.controls.restore(old.snapshot())
        self.controls.set_time_format(self.fmt)
        for key in ("chart","presentation","data","interval","look"):
            getattr(self.controls,key).setExpanded(getattr(old,key).isExpanded())
        for key,sel in self.controls.selectors.items():
            saved = old.selectors[key]
            sel.setExpanded(saved.isExpanded())
            sel.search.setText(saved.search.text())
            sel.only.setChecked(saved.only.isChecked())
        self.center.setCurrentWidget(self.area)
        for index,prior in enumerate(self.panels):
            ctx = prior.ctx
            doc = ctx.document
            group = doc.figure.tiles[0].x_group or uuid4().hex
            figure = ctx.draft.build(cat,language,self.fmt,group)
            tiles = tuple(replace(t,window=saved.window,y_group=saved.y_group)
                          for t,saved in zip(figure.tiles,doc.figure.tiles,strict=True))
            # Projection only formats curves. It reuses the immutable original
            # result, including all observations, eligibility and uncertainty.
            data = tuple(project(*question(t),d.result,language,WorkControl()) if d.series else d
                         for t,d in zip(tiles,doc.data,strict=True))
            translated = replace(doc,figure=replace(figure,tiles=tiles),data=data)
            next_ctx = Context(translated,ctx.draft,cat)
            keys = dict(zip(ctx.legend,next_ctx.legend,strict=True))
            next_ctx.stars = {keys[k] for k in ctx.stars}
            next_ctx.hidden = {keys[k] for k in ctx.hidden}
            panel = Panel(self,next_ctx)
            panel.draft = prior.draft
            panel.focused = prior.focused
            panel.folded = prior.folded
            panel.collapse.setIcon(control_icon("expand" if prior.folded else "fold"))
            panel.reflow(True)
            if self.current is prior:
                self.current = panel
                panel.set_active(True)
            if self.maximised is prior:
                self.maximised = panel
            self.stack.removeWidget(prior)
            self.stack.insertWidget(index,panel,1)
            panel.setVisible(not prior.isHidden())
            self.panels[index] = panel
            prior.hide()
            prior.deleteLater()
        self._documents()
        self.changed()
        self.sync_series()
        if self.current:
            self.reading(self.current,"")

    def adjust(self):
        for p in self.panels:
            p.ctx.window = p.ctx.domain
            p.redraw()
        if self.current:
            self.area.ensureWidgetVisible(self.current)

    def stop(self):
        self.jobs.cancel(self)
        self.error_text = ""
        if self.current and not self.adding:
            self.current.draft = self.current.ctx.draft
        self.opening = False
        self.adding = False
        self._working(False)
        if self.current:
            self.controls.restore(self.current.draft)
        self.changed()
        self.message(bi("Cancelado.","Cancelled."))
        self.cancelled.emit()

    def shutdown(self):
        self.jobs.cancel(self)
        self._language = None
        self.busy = False
