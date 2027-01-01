"""One workspace for playback, recording analysis, completed campaigns and publication."""
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from .analysis_panel import AnalysisPane
from .figure_models import Tile
from .figure_service import FigureService
from .project_paths import batch_directory
from .rc_common import bi, control_icon
from .rc_menu import ChartOptions, chart_menu
from .study_format import clock_time, format_time
from .study_jobs import StudyJobs
from .study_models import PanelSpec, StudySpec

Qt = C.Qt


@dataclass(eq=False)
class _Source:
    jobs: StudyJobs
    service: FigureService
    paths: tuple
    page: W.QWidget = None
    figure: W.QWidget = None
    map_page: W.QWidget = None
    ready: bool = False
    archive: bool = False
    return_to: W.QWidget = None
    candidate: object = None
    view: W.QWidget = None
    tables: bool = False
    reference: bool = False
    name: str = ""
    filters: tuple = ()
    refresh_due: bool = False
    load_error: str = ""
    restore: tuple = ()


class _Stack(W.QStackedWidget):
    def minimumSizeHint(self):
        return C.QSize(320,180)

    def sizeHint(self):
        return C.QSize(1000,620)


class _Preview(W.QWidget):
    """Keep the original publication in view while a campaign panel is set up."""
    image = None

    def paintEvent(self,event):
        if self.image is None or self.image.isNull():
            return
        size = self.image.size().scaled(self.size()-C.QSize(24,24),Qt.KeepAspectRatio)
        rect = C.QRect(C.QPoint(),size)
        rect.moveCenter(self.rect().center())
        with G.QPainter(self) as painter:
            painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
            painter.drawImage(rect,self.image)


class _Rate(W.QComboBox):
    """Draw the entire closed field, including the chevron, on one surface."""

    def paintEvent(self,event):
        painter = G.QPainter(self)
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(G.QColor("#64d8c6" if self.hasFocus() else "#375269"))
        painter.setBrush(G.QColor("#0c1722"))
        painter.drawRoundedRect(C.QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),4,4)
        painter.setPen(G.QColor("#dcebf7"))
        painter.drawText(self.rect().adjusted(9,0,-18,0),Qt.AlignLeft|Qt.AlignVCenter,self.currentText())
        x,y = self.width()-14,self.height()/2
        painter.setPen(G.QPen(G.QColor("#adc3d6"),1.4))
        painter.drawPolyline(G.QPolygonF([C.QPointF(x-4,y-2),C.QPointF(x,y+2),C.QPointF(x+4,y-2)]))
        painter.end()


class UnifiedAnalysis(AnalysisPane):
    """The existing recording inspector owns the transport and publication reader."""

    inspectionChanged = C.Signal(str, str)

    def __init__(self,preferences,parent=None):
        super().__init__(preferences,parent,embedded=True)
        self.sources = []
        self.loading = None
        self.previous_source = None
        self.evaluation_pending = lambda path: False
        self._checking_path = None
        self._written_during_check = False
        self._queued_opens = []
        self._after_write = None
        self._open_timer = C.QTimer(self)
        self._open_timer.setSingleShot(True)
        self._open_timer.timeout.connect(self._drain_opens)
        self.active = self.recording = self.campaign = self.standalone = None
        self.adding = False
        self.clock = "mm:ss"
        self.linked = True
        self.lang = bi("es","en")
        self.root = W.QVBoxLayout(self)
        self.root.setContentsMargins(0,0,0,0)
        self.root.setSpacing(2)
        self.top, row = self._row()
        self.open_button.setParent(self.top)
        row.addWidget(self.open_button)
        self.compact_open = self._button(row,self.open_compact_dialog)
        self.campaign_open = self._button(row)
        self.campaign_menu = W.QMenu(self.campaign_open)
        self.campaign_menu.aboutToShow.connect(self._campaign_choices)
        self.campaign_open.setMenu(self.campaign_menu)
        self.restore_button = self._button(row,self.open_figure_recipe)
        self.add = self._button(row)
        self.add_menu = W.QMenu(self.add)
        self.add.setMenu(self.add_menu)
        self.add_menu.aboutToShow.connect(self._fill_add)
        self.publish = self._button(row,self.compose)
        self.publish.setStyleSheet("QPushButton:enabled{background:#0d6968;border-color:#27b4a1;font-weight:600}"
                                   "QPushButton:hover{background:#16877f}")
        self.add.setStyleSheet("QPushButton:enabled{background:#15393e;color:#73ead4;border-color:#267c73}")
        row.addStretch()
        self.fit_button = self._button(row,self.adjust_view)
        self.settings = self._button(row)
        self.settings_menu = W.QMenu(self.settings)
        self.settings_menu.aboutToShow.connect(self._fill_settings)
        self.settings.setMenu(self.settings_menu)
        self.source_row, row = self._row()
        self.source = W.QComboBox()
        self.source.setMinimumContentsLength(6)
        self.source.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source.setProperty("literal_combo_items",True)
        self.source.activated.connect(self._select_source)
        row.addWidget(self.source,1)
        self.close_button = self._button(row,self.close_active)
        self.back_to_charts = self._button(row,lambda:self._show(self.active))
        self.table_button = self._button(row)
        self.table_button.setCheckable(True)
        self.table_button.toggled.connect(self._tables)
        self.transport, play = self._row()
        self.transport.setStyleSheet("QPushButton{background:transparent;border:none;font-size:15px;padding:2px;}"
                                    "QPushButton:hover{background:#1c3b50} QPushButton:disabled{color:#596f81}"
                                    "QComboBox{padding:3px 6px}")
        old = self.rate
        self.rate = _Rate()
        for i in range(old.count()):
            self.rate.addItem(old.itemText(i),old.itemData(i))
        self.rate.setCurrentIndex(old.currentIndex())
        self.rate.setProperty("literal_combo_items",True)
        self.rate.currentIndexChanged.connect(self._rate_changed)
        old.deleteLater()
        for b in (self.restart_button,self.previous_button,self.play_button,self.next_button,self.rate):
            b.setParent(self.transport)
            play.addWidget(b)
            if b is not self.rate:
                b.setFixedWidth(30)
                b.setProperty('dynamic_text',True)
                b.setProperty('dynamic_tooltip',True)
        self.rate.setFixedWidth(76)
        self.now,self.end = W.QLabel(),W.QLabel()
        self.now.setStyleSheet("color:#51e2c5;font-weight:600")
        for w in (self.now,self.slider,self.end):
            w.setParent(self.transport)
            w.setProperty("dynamic_text",True)
            play.addWidget(w,1 if w is self.slider else 0)
        self.stack = _Stack()
        self.splitter = W.QSplitter(Qt.Vertical)
        self.splitter.addWidget(self.stack)
        self.tables = W.QWidget()
        layout = W.QVBoxLayout(self.tables)
        layout.setContentsMargins(6,0,6,3)
        info = W.QHBoxLayout()
        info.addWidget(self.variant_controls)
        info.addWidget(self.query_status,1)
        layout.addLayout(info)
        layout.addWidget(self.tabs)
        self.tabs.widget(0).layout().addWidget(self.label)
        self.splitter.addWidget(self.tables)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setStretchFactor(0,1)
        self.splitter.setSizes([650,300])
        self.root.addWidget(self.splitter,1)
        self.welcome = W.QWidget()
        empty = W.QHBoxLayout(self.welcome)
        empty.setContentsMargins(5,2,5,2)
        self.hint = W.QLabel()
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setWordWrap(True)
        self.hint.setProperty('dynamic_text',True)
        self.hint.setStyleSheet("color:#b9cddd;margin:4px")
        empty.addWidget(self.hint)
        self.stack.addWidget(self.welcome)
        self.frame_changed.connect(self._publication)
        self.retranslate_ui()

    def _row(self):
        block = W.QWidget()
        row = W.QHBoxLayout(block)
        row.setContentsMargins(9,4,9,4)
        row.setSpacing(6)
        self.root.addWidget(block)
        block.setStyleSheet("QPushButton{padding:5px 8px} QPushButton::menu-indicator{width:0}")
        return block,row

    def _button(self,row,callback=None):
        button = W.QPushButton()
        button.setProperty("dynamic_text",True)
        if callback:
            button.clicked.connect(lambda:callback())
        row.addWidget(button)
        return button

    def _texts(self):
        self.campaign_open.setText(bi("Abrir campaña…","Open campaign…"))
        self.publish.setText(bi("Componer y exportar…","Compose and export…"))
        self.back_to_charts.setText(bi("← Gráficas","← Charts"))
        self.fit_button.setText(bi("Ajustar","Fit"))
        self.settings.setText(bi("Configuración  ▾","Settings  ▾"))
        self.hint.setText(bi("Abre una grabación, una captura compacta, una campaña o una figura guardada.",
                             "Open a recording, compact capture, campaign or saved figure."))
        self.table_button.setText(bi("Tablas","Tables"))
        self.close_button.setText(bi("Cerrar fuente","Close source"))
        self.restore_button.setText(bi("Abrir figura guardada…","Open saved figure…"))
        self.rate.setToolTip(bi("Velocidad de reproducción","Playback speed"))
        for i in range(self.rate.count()):
            value = f"{self.rate.itemData(i):g}×"
            self.rate.setItemText(i, value.replace('.',bi(',','.')))
        self.refresh_controls()

    def refresh_controls(self):
        if not hasattr(self,"transport"):
            return
        for button,icon,title in (
            (self.restart_button,"start",bi("Volver al inicio","Back to start")),
            (self.previous_button,"previous",bi("Publicación anterior","Previous publication")),
            (self.play_button,"pause" if self._playing else "play",
             bi("Pausar","Pause") if self._playing else bi("Reproducir","Play")),
            (self.next_button,"next",bi("Publicación siguiente","Next publication"))):
            button.setText("")
            if button.property("iconKey") != icon:
                button.setIcon(control_icon(icon))
                button.setIconSize(C.QSize(20,20))
                button.setProperty("iconKey",icon)
            button.setToolTip(title)
            button.setAccessibleName(title)
            button.setEnabled(bool(self.frame_count))
        self.previous_button.setEnabled(self.index>0 and not self._playing)
        self.next_button.setEnabled(self.index+1<self.frame_count and not self._playing)
        self.play_button.setEnabled(self.frame_count>1)
        self.slider.setEnabled(self.frame_count>1)

    def _format(self,time):
        return (clock_time if self.clock=="mm:ss" else format_time)(time,self.lang)

    def _publication(self,frame,*_):
        self.now.setText(self._format(frame.time))
        self.end.setText(self._format(self.frame(self.frame_count-1).time))
        ctx = self.recording
        if ctx and ctx.ready:
            ctx.page.pin(frame.time)
            if ctx.map_page and self.stack.currentWidget() is ctx.map_page:
                ctx.map_page.seek(frame.time)

    def seek_time(self,sec):
        if not self.frame_count:
            return
        self.stop_playback()
        lo,hi = 0,self.frame_count
        while lo < hi:
            mid = (lo+hi)//2
            if self.frame(mid).time <= sec:
                lo = mid+1
            else:
                hi = mid
        if max(0,lo-1) != self.index:
            self.set_frame(max(0,lo-1))
        else:
            self._publication(self.frame(self.index))

    def _context(self,paths):
        jobs = StudyJobs(self)
        return _Source(jobs,FigureService(jobs.session),tuple(paths))

    def _tables(self, visible):
        if self.active and self.active is self.recording:
            self.active.tables = visible
            self.tables.setVisible(visible)

    def _select_source(self,index):
        self._cancel_open()
        self._resume(self.source.itemData(index))

    def _resume(self,ctx):
        if self.loading and self.loading is not ctx:
            self._release(self.loading,approved=True,shutdown=True)
        self._show(ctx,ctx.view if ctx else None)
        if ctx and ctx.refresh_due:
            self._open_timer.start(0)

    def _filters(self):
        return (self.track_filter.text(),self.report_category.currentIndex(),self.event_filter.currentIndex(),
                self.tabs.currentIndex(),self.aoi_track.currentData())

    def _unbind(self):
        if not self.recording:
            return
        ctx = self.recording
        ctx.candidate.index = self.index
        ctx.reference = self.truth_check.isChecked()
        ctx.filters = self._filters()
        # Keep each verified source alive until explicitly closed. Only the
        # active recording owns the shared transport and paged query worker.
        self.recording_source = None
        self.close_reader()
        self.reader = self.recording = None
        self._frame_count = self.index = 0
        self.report_filter_timer.stop()
        self._query_tokens.clear()
        self._frame_cache.clear()
        self._known_track_first_seen.clear()
        self._source_names.clear()
        self._set_query_status()
        self.map.reset_session()
        for table in (self.reports,self.events,self.continuity):
            table.fill([],[])
        for bar in (self.report_pages,self.event_pages,self.continuity_pages):
            bar.update_page(1,1,0,0)
        with C.QSignalBlocker(self.slider):
            self.slider.setRange(0,0)

    def _bind(self,ctx):
        self.recording = ctx
        candidate = ctx.candidate
        self._campaign_variants = candidate.variants
        self._show_variant_choices(candidate.reader.variant)
        self.variant_controls.setVisible(len(candidate.variants)>1)
        track,category,event,tab,_ = ctx.filters or ("",0,0,0,None)
        for control,value in ((self.report_category,category),(self.event_filter,event),(self.tabs,tab)):
            with C.QSignalBlocker(control):
                control.setCurrentIndex(value)
        with C.QSignalBlocker(self.track_filter):
            self.track_filter.setText(track)
        super()._open_reader(candidate,show_reference=ctx.reference)

    def _populate_tracks(self,identifiers):
        super()._populate_tracks(identifiers)
        if self.recording and self.recording.filters:
            selected = self.recording.filters[-1]
            self.aoi_track.setCurrentIndex(max(0,self.aoi_track.findData(selected)))

    def _show(self,ctx,widget=None):
        if self.active is not ctx:
            self.stop_playback()
            self._unbind()
            self.active = ctx
            self.campaign = None
            if ctx and ctx.candidate:
                self._bind(ctx)
            elif ctx and ctx.page:
                self.campaign = ctx
        page = widget or (ctx.page if ctx else None) or self.welcome
        fig = bool(ctx and page is ctx.figure)
        if ctx and not fig and not self.adding:
            ctx.view = page
        play = bool(ctx and ctx is self.recording and not fig)
        if not play:
            self.stop_playback()
        self.stack.setCurrentWidget(page)
        self.top.setVisible(not fig and not self.adding)
        self.source_row.setVisible(bool(ctx and not fig and not self.adding and (ctx.ready or ctx.candidate)))
        self.transport.setVisible(play and self.frame_count>0)
        self.back_to_charts.setVisible(play and page is not ctx.page and ctx.ready)
        self.table_button.setVisible(play)
        with C.QSignalBlocker(self.table_button):
            self.table_button.setChecked(bool(play and ctx.tables))
        self.tables.setVisible(bool(play and ctx.tables and not self.adding))
        ready = bool(ctx and ctx.ready)
        self.add.setEnabled(ready)
        self.publish.setEnabled(ready)
        self.fit_button.setVisible(ready)
        self.settings.setEnabled(ready or bool(self.standalone))
        for button in (self.compact_open,self.campaign_open,self.restore_button):
            button.setEnabled(not self.loading)
        self.source.clear()
        items = self.sources
        if ctx and ctx.candidate and ctx not in items:
            items = [*items,ctx]
        for item in items:
            self.source.addItem(self._source_label(item),item)
            paths = "\n".join(map(str,item.paths))
            self.source.setItemData(self.source.count()-1,paths,Qt.ToolTipRole)
            if item is ctx:
                self.source.setCurrentIndex(self.source.count()-1)
                self.source.setToolTip(paths)
        if play and ctx.map_page and page is ctx.map_page and not self.adding:
            page.seek(self.frame(self.index).time)
            self.inspectionChanged.emit(*page.selection)
        else:
            self.inspectionChanged.emit("","")
        self._compact_toolbar()

    def _source_label(self,item):
        path = item.paths[0]
        name = item.name or path.stem
        if item.candidate:
            tag = bi("Grabación","Recording")
        elif len(item.paths)==1 and path.suffix.casefold()==".cfc":
            tag = bi("Captura compacta","Compact capture")
            fields = item.page.catalogue.items
            seed = bi("Semilla ","Seed ")+", ".join(fields["seed"].values())
            name = " · ".join((name,*fields["condition"].values(),seed))
        elif all(p.suffix.casefold() in (".sqlite",".cfc") for p in item.paths):
            tag = bi("Comparación de capturas","Capture comparison")
        else:
            tag = bi("Campaña","Campaign")+" · "+(
                bi("Estados conservados","Retained states") if item.archive else
                bi("Resultados agregados","Aggregate results"))
        if any(other is not item and other.name==item.name and other.archive==item.archive
               and other.paths[0].suffix.casefold()==path.suffix.casefold() for other in self.sources):
            name += " · " + path.parent.name + "/" + path.stem
        return tag+" · "+name

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,"hint"):
            self._compact_toolbar()

    def _compact_toolbar(self):
        buttons = (
                (self.open_button,bi("Grabación…","Recording…"),bi("Abrir grabación…","Open recording…")),
                (self.compact_open,bi("Compacta…","Compact…"),bi("Abrir captura compacta…","Open compact capture…")),
                (self.campaign_open,bi("Campaña…","Campaign…"),bi("Abrir campaña…","Open campaign…")),
                (self.restore_button,bi("Figura…","Figure…"),bi("Abrir figura guardada…","Open saved figure…")),
                (self.add,bi("+ Gráfica","+ Chart"),bi("+ Gráfica  ▾","+ Chart  ▾")),
                (self.publish,bi("Componer…","Compose…"),bi("Componer y exportar…","Compose and export…")),
                (self.settings,bi("Ajustes ▾","Options ▾"),bi("Configuración  ▾","Settings  ▾")))
        # Use the actual UI font. Keep the compact minimum even while the long
        # labels are visible so that resizing can cross the breakpoint.
        required = sum(b.fontMetrics().horizontalAdvance(label)+28 for b,_,label in buttons)
        compact = self.width() < required + self.fit_button.sizeHint().width() + 32
        for button,short,long in buttons:
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(short)+18)
            button.setText(short if compact else long)
            button.setAccessibleName(long)
            button.setToolTip(long)

    def _check_recording(self,*args,**kwargs):
        try:
            return super()._check_recording(*args,**kwargs)
        finally:
            # The validation dialog runs a nested Qt loop. A queued request
            # must run after the outer call has installed (or rejected) its reader.
            if self._queued_opens or self.recording and self.recording.refresh_due:
                self._open_timer.start(0)

    def evaluation_finished(self,path,count):
        """Apply a local write only to its own source, never to a later selection."""
        path = Path(path).resolve()
        if path == self._checking_path and count:
            self._written_during_check = True
        if self._after_write and self._after_write[0] == path:
            self._queued_opens.insert(0,self._after_write)
            self._after_write = None
            self._drain_opens()
            return
        for ctx in (self.loading,*self.sources):
            if not ctx or not ctx.candidate or ctx.paths != (path,):
                continue
            if count:
                ctx.refresh_due = True
                self._drain_opens()
            elif ctx.load_error:
                self._rollback(ctx,ctx.load_error)
            break

    def _drain_opens(self):
        if self._opening or self._checking_path:
            return
        ctx = self.recording
        if self._queued_opens:
            path,cursor,reference = self._queued_opens.pop(0)
            try:
                self._request_recording(path,cursor,reference)
            except (OSError,ValueError,RuntimeError) as error:
                W.QMessageBox.warning(self,bi("No se pudo abrir la fuente","Could not open source"),str(error))
        elif ctx and ctx.refresh_due:
            ctx.refresh_due = False
            cursor = self.frame(self.index).time if self.frame_count else None
            try:
                self._request_recording(ctx.paths[0],cursor,self.truth_check.isChecked(),refresh=ctx)
            except (OSError,ValueError,RuntimeError) as error:
                if self.loading is ctx:
                    self._rollback(ctx,str(error))
                else:
                    self.status_message.emit(str(error))

    def open_recording(self,path,*,cursor_time=None,show_reference=False):
        path = Path(path).resolve()
        if self._opening or self._checking_path or self._queued_opens:
            self._queued_opens.append((path,cursor_time,show_reference))
            return
        self._request_recording(path,cursor_time,show_reference)

    def _request_recording(self,path,cursor_time,show_reference,refresh=None):
        self._checking_path = path
        self._written_during_check = False
        try:
            self._open_recording(path,cursor_time,show_reference,refresh)
        finally:
            self._checking_path = None
            if self._queued_opens or self.recording and self.recording.refresh_due:
                self._open_timer.start(0)
            elif self.loading and self.loading.load_error:
                self._rollback(self.loading,self.loading.load_error)

    def _open_recording(self,path,cursor_time,show_reference,refresh):
        stale = next((item for item in (self.loading,*self.sources)
                      if item and item.candidate and item.paths == (path,)),None)
        if stale and not stale.load_error:
            try:
                stale.candidate.source.check_revision()
            except (ValueError,OSError):
                pass
            else:
                stale.refresh_due = False
                self._after_write = None
                self._resume(stale)
                if cursor_time is not None:
                    self.seek_time(cursor_time)
                if show_reference:
                    self.truth_check.setChecked(True)
                return
        variant = refresh.candidate.reader.variant if refresh else None
        try:
            candidate = self._check_recording(path,cursor_time,variant)
            if candidate and self._written_during_check:
                try:
                    candidate.source.check_revision()
                except (ValueError,OSError) as exc:
                    candidate.source.close()
                    raise ValueError(str(exc)) from exc
        except ValueError:
            # Only retry a scan raced by our own evaluation. External writes
            # still go through the ordinary revision guard and warning.
            if self.evaluation_pending(path):
                self._after_write = (path,cursor_time,show_reference)
                return
            if not self._written_during_check:
                raise
            candidate = self._check_recording(path,cursor_time,variant)
        if candidate is None:
            if refresh and self.recording is refresh:
                # The local write already invalidated this reader. Cancelling
                # its replacement must return to a valid source, not stale data.
                self._release(refresh)
            elif stale and stale.load_error:
                self._rollback(stale)
            return
        if not candidate.count:
            candidate.source.close()
            raise ValueError(bi("La grabación no contiene publicaciones.","The recording contains no publications."))
        if refresh and self.recording is not refresh:
            candidate.source.close()
            return
        # A bad path or cancelled check must not displace a valid pending source.
        # Only after validation can the previous worker safely be retired.
        previous = self.previous_source if self.loading else self.active
        tables,filters,restore = False,(),()
        if refresh and candidate.metadata.get("session_id")==refresh.candidate.metadata.get("session_id"):
            tables,filters = refresh.tables,self._filters()
            restore = self._save_views(refresh)
        # Replace without briefly binding a different ready source. Keep a
        # fallback for a subsequent validation error, not for successful swaps.
        if stale and (stale is self.loading or stale in self.sources) and not self._release(stale,shutdown=True):
            candidate.source.close()
            return
        if self.loading:
            self._release(self.loading,approved=True,shutdown=True)
        if previous is stale and stale is not None:
            previous = self.sources[-1] if self.sources else None
        if not refresh:
            self._after_write = None
        from .rc_study import StudyPage
        ctx = self._context((path,))
        ctx.reference = show_reference
        ctx.tables,ctx.filters,ctx.restore = tables,filters,restore
        ctx.candidate = candidate
        ctx.name = candidate.metadata.get("recording_name") or candidate.config.name or path.stem
        ctx.page = StudyPage(ctx.jobs,ctx.service,self.lang,self.stack)
        ctx.page.composeRequested.connect(self.compose)
        ctx.page.requestPublication.connect(self.seek_time)
        ctx.page.appendRequested.connect(self._append)
        self._begin(ctx,previous)
        ctx.page.open_recording(candidate.source)

    def _open_reader(self,candidate,*,show_reference=False):
        # Variant change. Keep the study, its panels and the map camera.
        ctx = self.active
        ctx.candidate = candidate
        ctx.reference = show_reference
        ctx.filters = ("",self.report_category.currentIndex(),self.event_filter.currentIndex(),
                       self.tabs.currentIndex(),None)
        self._bind(ctx)
        if ctx.map_page and ctx.map_page.spec.scope.variant != candidate.reader.variant:
            ctx.map_page.use_variant(candidate.reader.variant)

    def _begin(self,ctx,previous=None):
        self.previous_source = self.active or previous
        self.loading = ctx
        self.stack.addWidget(ctx.page)
        ctx.page.ready.connect(lambda:self._loaded(ctx))
        ctx.page.failed.connect(lambda reason:self._rollback(ctx,reason))
        self._show(ctx)

    def _rollback(self,ctx,reason="",path=None):
        if self.loading is not ctx:
            return
        if reason and ctx.candidate and (ctx.refresh_due or self._checking_path == ctx.paths[0]
                                         or self.evaluation_pending(ctx.paths[0])):
            # The worker may see a changed fingerprint before the desktop
            # observes its own finished write. Keep the reader until notification.
            ctx.load_error = reason
            return
        self._release(ctx,approved=True)
        if path:
            try:
                self.open_recording(path)
            except (OSError,ValueError,RuntimeError) as error:
                reason = str(error)
        if reason:
            W.QMessageBox.warning(self,bi("No se pudo abrir la fuente","Could not open source"),reason)

    def _loaded(self,ctx):
        if self.loading is not ctx:
            return
        self.loading = self.previous_source = None
        self.sources.append(ctx)
        ctx.ready = True
        ctx.page.set_linked(self.linked)
        if ctx is self.recording:
            if self.clock=="s":
                ctx.page.set_time_format("seconds")
            if self.frame_count:
                self._publication(self.frame(self.index))
        elif ctx is self.campaign:
            ctx.name = getattr(ctx.page,"source_name","") or ctx.paths[0].stem
            ctx.page.set_time_format(self.clock)
        if self.active is ctx:
            self._show(ctx,self.stack.currentWidget())
            if ctx.restore:
                self._restore_views(ctx)

    def _save_views(self,ctx):
        if not ctx.ready:
            return ctx.restore
        page = ctx.page
        panels = [(p.spec,p is page.current,p.folded,getattr(p,"markers",False),getattr(p,"shade",False),
                   p.chart.time_range if p.entries else None)
                  for p in page.panels]
        m = ctx.map_page
        view = (m.spec,m.selection,ctx.view is m) if m else None
        return panels,page.left.isHidden(),page.series_btn.isChecked(),view,ctx.candidate.source.info.fingerprint

    def _restore_views(self,ctx):
        # A local evaluation changes the file fingerprint. Rebind only matching
        # dimensions and identifiers. Never copy old series, samples or handles.
        panels,hidden,series,view,previous = ctx.restore
        ctx.restore = ()
        page = ctx.page
        def rebind(scope):
            return replace(scope,source=ctx.candidate.source.info.fingerprint)
        def rekey(key):
            # Study keys include repr(Scope), also inside repr(Entity).
            return key.replace(f"Scope(source={previous!r},",f"Scope(source={ctx.candidate.source.info.fingerprint!r},")
        if panels:
            restored = []
            for panel in tuple(page.panels):
                if panel.spec.query.metric!="gospa" or any(p[0].query.metric=="gospa" for p in panels):
                    page.remove(panel)
            for spec,current,folded,markers,shade,span in panels:
                query = spec.query
                scopes = None if query.scopes is None else frozenset(map(rebind,query.scopes))
                if scopes is not None and not scopes.issubset(page.scopes):
                    continue
                entities = {name:frozenset(replace(e,scope=rebind(e.scope)) for e in getattr(query,name))
                            for name in ("tracks","sensors","objects") if getattr(query,name) is not None}
                query = replace(query,scopes=scopes,**entities)
                template = replace(spec,query=query,hidden=frozenset(map(rekey,spec.hidden)),
                                   highlighted=frozenset(map(rekey,spec.highlighted)),
                                   overrides=tuple((rekey(k),v) for k,v in spec.overrides))
                panel = page.add(query,template=template,activate=current or not page.current)
                panel.markers,panel.shade = markers,shade
                restored.append((panel,template,span))
                if folded:
                    panel.fold()
            # Each calculation installs styles and fits linked axes. Restore
            # the saved view once, after all of those serial jobs have run.
            def finish_views(_,error):
                if error:
                    return
                for panel,template,span in restored:
                    if panel not in page.panels or panel.busy or panel.spec.query != template.query:
                        continue
                    if span and panel.entries:
                        page.navigate(panel,*span)
                    styles = dict(panel.spec.overrides)
                    styles.update((k,v) for k,v in template.overrides if k in panel.by_key)
                    if styles != dict(panel.spec.overrides):
                        panel.spec = replace(panel.spec,overrides=tuple(styles.items()))
                        panel.refresh_style()
                page._legend()
            ctx.jobs.submit("restore-views",finish_views,lambda control:control.checkpoint())
        page.series_btn.setChecked(series)
        page.left.setHidden(hidden)
        if view and rebind(view[0].scope) in page.scopes:
            spec,selection,visible = view
            self._add("map")
            m = ctx.map_page
            m.spec = replace(spec,scope=rebind(spec.scope),time=self.frame(self.index).time)
            m._scope = m.spec.scope
            m.canvas.selection = selection
            m.revert()
            m.refresh()
            if not visible:
                self._show(ctx)

    def _campaign_choices(self):
        menu = self.campaign_menu
        menu.clear()
        menu.setToolTipsVisible(True)
        menu.addAction(bi("Resultados agregados…","Aggregate results…"),self.open_campaign_analysis).setToolTip(
            bi("Selecciona campaign-summary.json para leer las series de todas las ejecuciones.",
               "Select campaign-summary.json to read the series of all runs."))
        menu.addAction(bi("Estados conservados…","Retained states…"),
                       lambda:self.open_campaign_analysis(archive=True)).setToolTip(
            bi("Selecciona campaign-summary.json para analizar solo las ejecuciones con estados SQLite o CFC.",
               "Select campaign-summary.json to analyse only runs with SQLite or CFC states."))
        menu.addSeparator()
        menu.addAction(bi("Comparar capturas…","Compare captures…"),self._choose_files).setToolTip(
            bi("Selecciona grabaciones SQLite o capturas compactas CFC.",
               "Select SQLite recordings or CFC compact captures."))

    def open_compact_dialog(self):
        path,_ = W.QFileDialog.getOpenFileName(self,bi("Abrir captura compacta","Open compact capture"),
            str(batch_directory()),bi("Captura compacta (*.cfc)","Compact capture (*.cfc)"))
        if path:
            self.load_campaign((path,))

    def open_campaign_analysis(self,*,archive=False):
        filter_ = bi("Manifiesto de campaña (campaign-summary.json)","Campaign manifest (campaign-summary.json)")
        if archive:
            path,_ = W.QFileDialog.getOpenFileName(self,bi("Abrir estados conservados","Open retained states"),
                                                   str(batch_directory()),filter_)
            if path:
                self.load_campaign((path,),archive=True)
        else:
            paths,_ = W.QFileDialog.getOpenFileNames(self,bi("Abrir resultados agregados","Open aggregate results"),
                                                     str(batch_directory()),filter_)
            if paths:
                self.load_campaign(paths)

    def load_campaign(self,paths,*,archive=False):
        from .rc_campaign import CampaignWorkspace
        from .rc_campaign_data import campaign_inputs
        paths = campaign_inputs(paths)
        if not paths:
            return
        self._cancel_open()
        if self.loading:
            self._release(self.loading,approved=True)
        for item in self.sources:
            if not item.candidate and set(item.paths)==set(paths) and item.archive==archive:
                self._resume(item)
                return item.page
        ctx = self._context(paths)
        ctx.archive = archive
        ctx.page = CampaignWorkspace(ctx.jobs,ctx.service,self.lang,self.stack)
        ctx.page.added.connect(self._append)
        ctx.page.composeRequested.connect(self._compose)
        ctx.page.cancelled.connect(lambda:self._rollback(ctx) if not ctx.ready else self._append(()))
        ctx.page.singleRecording.connect(lambda path:self._rollback(ctx,path=path))
        self._begin(ctx)
        ctx.page.load(paths,archive=archive)
        return ctx.page

    def open_batch_results(self,path):
        return self.load_campaign((path,))

    def _choose_files(self):
        paths,_ = W.QFileDialog.getOpenFileNames(self,bi("Comparar capturas","Compare captures"),
            str(batch_directory()),bi("Grabaciones y capturas (*.sqlite *.cfc)","Recordings and captures (*.sqlite *.cfc)"))
        if paths:
            self.load_campaign(paths)

    def _options(self,ctx=None):
        ctx = ctx or self.active
        if not ctx or not ctx.ready:
            return ()
        if ctx.candidate:
            from .rc_map import scenario_unavailable
            pairs = ctx.page.options()
            reasons = {k:ctx.page.unavailable(k) for k,_ in pairs}
            for key in ("nominal","schedule"):
                reasons[key] = scenario_unavailable(ctx.candidate.reader,key,self.lang,
                                                    next(iter(ctx.page.scopes)).execution)
            return ChartOptions((*pairs,("map",bi("Mapa de análisis","Analysis map")),
                    ("nominal",bi("Rutas nominales","Nominal routes")),
                    ("schedule",bi("Programa del escenario","Scenario schedule"))),reasons)
        return ChartOptions(ctx.page.options,ctx.page.unavailable)

    def _fill_add(self):
        chart_menu(self.add_menu,self._options(),self._add)

    def _fill_settings(self):
        menu = self.settings_menu
        menu.clear()
        ctx = self.active
        if ctx and ctx.ready:
            group = G.QActionGroup(menu)
            for key,caption in (("mm:ss",bi("Tiempo (mm:ss)","Time (mm:ss)")),("s",bi("Tiempo (s)","Time (s)"))):
                action = menu.addAction(caption)
                group.addAction(action)
                action.setCheckable(True)
                action.setChecked(self.clock == key)
                action.triggered.connect(lambda _,k=key:self.set_clock(k))
            menu._clock_group = group
            link = menu.addAction(bi("Vincular ejes temporales","Link time axes"))
            link.setCheckable(True)
            link.setChecked(self.linked)
            link.triggered.connect(self._link)
            menu.addAction(bi("Mostrar u ocultar lateral","Toggle side panel"),self._toggle_panel)
            menu.addSeparator()
        if ctx and ctx is self.recording:
            if self.frame_count:
                menu.addAction(bi("Exportar tablas…","Export tables…"),self.export_dialog)
        if ctx and ctx.figure:
            menu.addAction(bi("Retomar composición","Resume composition"),lambda:self._show(ctx,ctx.figure))
        menu.addSeparator()
        if self.standalone:
            menu.addAction(bi("Figura recuperada","Restored figure"),
                           lambda:self._show(self.standalone,self.standalone.figure))

    def set_clock(self,fmt):
        self.clock = fmt
        for ctx in self.sources:
            if ctx and ctx.ready:
                if ctx.candidate:
                    ctx.page.set_time_format("clock" if fmt=="mm:ss" else "seconds")
                    if ctx is self.recording and self.frame_count:
                        self._publication(self.frame(self.index))
                else:
                    ctx.page.set_time_format(fmt)

    def _link(self,enabled):
        self.linked = enabled
        for ctx in self.sources:
            ctx.page.set_linked(enabled)

    def _toggle_panel(self):
        ctx = self.active
        if ctx is self.campaign:
            ctx.page.toggle_sidebar()
        elif self.stack.currentWidget() is ctx.map_page:
            side = ctx.map_page.sidebar
            side.setVisible(not side.isVisible())
        else:
            ctx.page.toggle_config()

    def _map_scope(self,ctx,scope):
        if ctx is self.recording:
            index = self.variant_selector.findData(scope.variant)
            if index >= 0:
                self.variant_selector.setCurrentIndex(index)

    def _map_selection(self,ctx,kind,identifier):
        if ctx is self.recording and self.stack.currentWidget() is ctx.map_page and not self.adding:
            self.inspectionChanged.emit(kind,identifier)

    def adjust_view(self):
        ctx,w = self.active,self.stack.currentWidget()
        if not ctx or not ctx.ready or w is ctx.figure:
            return
        if w is ctx.map_page:
            w.reframe(None)
        elif ctx is self.campaign:
            ctx.page.adjust()
        else:
            ctx.page.fit()

    def _add(self,key,adding=False):
        ctx = self.active
        if not ctx or not ctx.ready:
            return
        self.adding = adding
        if ctx is self.campaign:
            self._show(ctx)
            ctx.page.add(key)
            if adding and ctx.page.adding:
                self._preview_add(ctx)
            elif adding:
                self._append(())
        elif key in ("map","nominal"):
            from .rc_map import MapPage
            if ctx.map_page is None:
                ctx.map_page = MapPage(ctx.jobs,ctx.page.scopes,self.frame(self.index).time,self.lang)
                ctx.map_page.use_variant(self.reader.variant)
                self.stack.addWidget(ctx.map_page)
                ctx.map_page.accepted.connect(self._append)
                ctx.map_page.scopeChanged.connect(lambda scope:self._map_scope(ctx,scope))
                ctx.map_page.selected.connect(lambda k,i:self._map_selection(ctx,k,i))
            ctx.map_page.for_figure(adding)
            self._show(ctx,ctx.map_page)
            if key=="nominal":
                ctx.map_page.show_nominal()
        elif key=="schedule":
            window = (self.frame(0).time,self.frame(self.frame_count-1).time)
            spec = StudySpec("schedule",frozenset((next(iter(ctx.page.scopes)),)))
            doc = (Tile(PanelSpec(spec,linked=False),window,bi("Programa del escenario","Scenario schedule"),
                        clock="simulation"),)
            if adding:
                self._append(doc)
            else:
                self._compose(doc)
        else:
            self._show(ctx)
            ctx.page.add_metric(key,for_figure=adding)

    def _preview_add(self,ctx):
        page = ctx.page
        page.config_label.setText(bi("Añadir a la figura","Add to figure"))
        page.apply.setText(bi("Añadir a la figura","Add to figure"))
        page.hide_button.setEnabled(False)
        if not hasattr(page,"figure_view"):
            page.figure_view = _Preview()
            page.center.addWidget(page.figure_view)
        page.figure_view.image = ctx.figure.proof.image
        page.center.setCurrentWidget(page.figure_view)
        page.figure_view.update()

    def _figure(self,ctx):
        from .rc_figure import FigurePage
        if ctx.figure is None:
            ctx.figure = FigurePage(ctx.jobs,self.stack,service=ctx.service)
            self.stack.addWidget(ctx.figure)
            ctx.figure.back.connect(lambda:self._back(ctx))
            ctx.figure.addRequested.connect(lambda key:self._add(key,True))
        return ctx.figure

    def _back(self,ctx):
        if ctx is self.standalone:
            self._resume(self.sources[-1] if self.sources else None)
        else:
            self._show(ctx,ctx.return_to if ctx.return_to is not ctx.figure else ctx.page)

    def _append(self,doc):
        if self.adding:
            self.adding = False
            ctx = self.active
            if ctx.map_page:
                ctx.map_page.for_figure(False)
            if ctx is self.campaign:
                page = ctx.page
                page.apply.setText(bi("Aplicar","Apply"))
                page.config_label.setText(bi("Configuración","Settings"))
                page.hide_button.setEnabled(True)
                page.center.setCurrentWidget(page.area)
                if hasattr(page,"figure_view"):
                    page.figure_view.image = None
            self._show(ctx,ctx.figure)
            if doc:
                ctx.figure.append_document(doc)

    def compose(self,panel=None):
        ctx = self.active
        if not ctx or not ctx.ready:
            return
        try:
            if ctx is self.campaign:
                if ctx.page.pending or ctx.page.busy or not ctx.page.prepared:
                    raise ValueError(bi("Aplica la selección y espera al resultado.",
                                        "Apply the selection and wait for the result."))
                doc = ctx.page.prepared
            elif self.stack.currentWidget() is ctx.map_page:
                doc = ctx.map_page.document()
            else:
                doc = ctx.page.document(panel)
            self._compose(doc)
        except ValueError as exc:
            W.QMessageBox.information(self,bi("Componer","Compose"),str(exc))

    def _compose(self,doc):
        ctx = self.active
        if ctx.figure and not ctx.figure.confirm_leave():
            return
        editor = self._figure(ctx)
        ctx.return_to = self.stack.currentWidget()
        editor.set_time_format(self.clock)
        if editor.set_document(doc,self._options()):
            self._show(ctx,editor)

    def open_figure_recipe(self):
        path,_ = W.QFileDialog.getOpenFileName(self,bi("Abrir figura guardada","Open saved figure"),
                                               "",bi("Figura de Coastal Fusion (*.json)","Coastal Fusion figure (*.json)"))
        if path:
            self.restore_figure(path)

    def restore_figure(self,path):
        ctx = self.active
        if not ctx:
            self.standalone = ctx = self.standalone or self._context(())
        editor = self._figure(ctx)
        if editor.restore(path):
            editor._options(self._options(ctx))
            if self.stack.currentWidget() is not editor:
                ctx.return_to = self.stack.currentWidget()
            self._show(ctx,editor)
        return editor

    def close_recording(self,*,keep_campaign=False):
        if keep_campaign:
            previous = self.recording
            self._unbind()
            previous.candidate.source.close()
            return True
        self._cancel_open()
        return self._release(self.recording)

    def close_active(self):
        self._cancel_open()
        return self._release(self.active)

    def _cancel_open(self):
        self._open_timer.stop()
        self._queued_opens.clear()
        self._after_write = None
        if self._opening:
            self._opening.control.cancel()

    def _release(self,ctx,*,approved=False,shutdown=False):
        if not ctx:
            return True
        if ctx.figure:
            if not approved and not ctx.figure.confirm_leave():
                return False
            ctx.figure.dispose()
        if ctx in self.sources:
            self.sources.remove(ctx)
        resume = self.previous_source if ctx is self.loading else (self.sources[-1] if self.sources else None)
        if ctx is self.loading:
            self.loading = self.previous_source = None
        active = self.active is ctx
        if active:
            self._unbind()
            self.active = self.campaign = None
            self.adding = False
        if ctx.candidate:
            ctx.page.close()
            ctx.candidate.source.close()
        elif ctx.page:
            ctx.page.shutdown()
        else:
            self.standalone = None
        if ctx.jobs.pool:
            ctx.jobs.pool.submit(ctx.service.close)
            ctx.jobs.shutdown()
        for obj in (ctx.page,ctx.map_page,ctx.figure):
            if obj:
                self.stack.removeWidget(obj)
                obj.deleteLater()
        ctx.jobs.deleteLater()
        if active and not shutdown:
            self._resume(resume)
        return True

    def confirm_close_studies(self):
        for ctx in (*self.sources,self.standalone):
            if ctx and ctx.figure and not ctx.figure.confirm_leave():
                return False
        return super().confirm_close_studies()

    def shutdown_unified(self):
        self._cancel_open()
        for ctx in (self.loading,*self.sources,self.standalone):
            self._release(ctx,approved=True,shutdown=True)
        self._show(None)

    def closeEvent(self,event):
        if not self.confirm_close_studies():
            event.ignore()
            return
        self.shutdown_unified()
        super().closeEvent(event)

    def retranslate_ui(self,*_):
        super().retranslate_ui()
        if not hasattr(self,"hint"):
            return
        current = bi("es","en")
        if self.lang != current:
            self.lang = current
            for ctx in (*self.sources,self.loading,self.standalone):
                if ctx and hasattr(ctx.page,"retranslate"):
                    ctx.page.retranslate(current)
                if ctx and ctx.figure:
                    ctx.figure.retranslate(current,self._options(ctx))
                if ctx and ctx.map_page:
                    ctx.map_page.retranslate(current)
            if self.frame_count:
                self._publication(self.frame(self.index))
        self._texts()
        self._show(self.active,self.stack.currentWidget())
