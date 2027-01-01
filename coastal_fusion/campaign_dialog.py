"""Campaign laboratory. The editor owns handles and serial jobs, each tile its own selection."""
from dataclasses import replace
from html import escape
from pathlib import Path

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from .campaign_controls import Controls, MODE, WEIGHTS
from .campaign_sources import add_sources, read_view
from .campaign_table import Table, friendly
from .campaign_view import question
from .experiment_data import describe
from .figure_models import change_tile, Prepared


def _folder(control, service, directory):
    from .compact_source import compact_paths
    folder = Path(directory)
    paths = compact_paths(folder, control=control, include_recordings=True)
    archive = folder if any(p.suffix.lower()==".sqlite" for p in paths) else None
    return add_sources(control, service, paths, archive=archive)


def _clean(control):
    from .experiment_cache import clear_cache
    control.checkpoint()
    return clear_cache()


class CampaignDialog(W.QDialog):
    def __init__(self, composer, figure, index=None):
        super().__init__(composer)
        self.composer = composer
        self.lang = composer.lang
        self.t = t = composer.t
        self.jobs = composer.jobs
        self.jobs.progress.connect(self.progress)
        self.figure = figure
        self.index = index
        self.prepared = composer.prepared
        self.busy = False
        self.image = None
        self.setWindowTitle(t("Análisis de campañas","Campaign analysis")+" · Coastal Fusion")
        self.setWindowFlags(self.windowFlags() | C.Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableSize()
        self.resize(min(1480,round(screen.width()*.96)),min(945,round(screen.height()*.93)))
        layout = W.QVBoxLayout(self)
        self.tools = bar = W.QToolBar()
        bar.setStyleSheet("QToolBar{spacing:6px; border:0; background:#152c3e; padding:4px}")
        layout.addWidget(bar)
        for label,action in [
            (t("Abrir lote…","Open batch…"),lambda:self.folder(False)),
            (t("Carpeta compacta o mixta…","Compact or mixed folder…"),lambda:self.folder(True)),
            (t("Añadir archivos…","Add files…"),self.files),
            (t("Caché…","Cache…"),self.manage)]:
            button = W.QPushButton(label)
            button.setAutoDefault(False)
            button.clicked.connect(action)
            bar.addWidget(button)
        self.binding = W.QComboBox()
        self.binding.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.binding.setMinimumContentsLength(20)
        self.binding.setToolTip(t("Lote para verificar la condición de las nuevas SQLite",
                                  "Batch used to verify the condition of new SQLite files"))
        bar.addWidget(self.binding)
        self.binding.hide()
        self.split = W.QSplitter()
        layout.addWidget(self.split,1)
        self.controls = Controls(self,figure.tiles[index] if index is not None else None)
        self.split.addWidget(self.controls)
        self.pages = W.QTabWidget()
        self.split.addWidget(self.pages)
        self.split.setSizes((388,940))
        self.split.setCollapsible(1,False)
        self.plot = W.QLabel(t("Abre un lote o añade capturas para empezar.","Open a batch or add captures to begin."))
        self.plot.setAlignment(C.Qt.AlignCenter)
        self.plot.setWordWrap(True)
        self.plot.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Ignored)
        self.plot.setStyleSheet("background:#081420; color:#bcd3de")
        self.plot.installEventFilter(self)
        self.table = Table(self)
        self.detail = W.QTextBrowser()
        self.detail.setStyleSheet("background:#101f2c; padding:12px")
        self.pages.addTab(self.plot,t("Vista del panel","Panel preview"))
        self.pages.addTab(self.table,t("Tablas","Tables"))
        self.pages.addTab(self.detail,t("Población y método","Population and method"))
        self.status = W.QLabel()
        self.status.setTextFormat(C.Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setMaximumHeight(self.fontMetrics().height()*4)
        self.status.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Preferred)
        layout.addWidget(self.status)
        footer = W.QHBoxLayout()
        layout.addLayout(footer)
        self.fit = W.QCheckBox(t("Ajustar eje X","Fit X axis"))
        self.fit.setChecked(index is None)
        family = self.controls.view_fields["family"]
        family.currentIndexChanged.connect(lambda:self.fit.setChecked(True))
        footer.addWidget(self.fit)
        self.bar = W.QProgressBar()
        self.bar.setRange(0,0)
        footer.addWidget(self.bar,1)
        footer.addStretch()
        self.stop = W.QPushButton(t("Detener","Stop"))
        self.stop.clicked.connect(self.cancel)
        self.apply = W.QPushButton(t("Aplicar al panel","Update panel") if index is not None else
                                   t("Añadir a figura","Add to figure"))
        self.apply.setObjectName("publish")
        self.apply.clicked.connect(lambda:self.calculate(True))
        self.preview = W.QPushButton(t("Calcular","Calculate"))
        self.preview.clicked.connect(lambda:self.calculate(False))
        close = W.QPushButton(t("Cerrar","Close"))
        close.clicked.connect(self.reject)
        for b in (self.stop,self.preview,self.apply,close):
            b.setAutoDefault(False)
            footer.addWidget(b)
        self.enable(True)
        if composer.service.sources:
            self.load(())

    def eventFilter(self,obj,event):
        if obj is self.plot and event.type()==C.QEvent.Resize:
            self.redraw()
        return super().eventFilter(obj,event)

    def redraw(self):
        if self.image is not None and not self.plot.size().isEmpty():
            size = self.plot.size()*self.devicePixelRatioF()
            img = self.image.scaled(size,C.Qt.KeepAspectRatio,C.Qt.SmoothTransformation)
            img.setDevicePixelRatio(self.devicePixelRatioF())
            self.plot.setPixmap(G.QPixmap.fromImage(img))

    def message(self,error):
        msg = describe(error,self.lang)
        self.status.setText(msg)
        self.status.setToolTip(msg)

    def enable(self,on):
        self.busy = not on
        for widget in (self.tools,self.split,self.preview,self.apply,self.fit):
            widget.setEnabled(on)
        for widget in (self.bar,self.stop):
            widget.setVisible(not on)

    def run(self,work,callback,*args):
        if self.busy:
            return
        self.enable(False)
        self.message(self.t("Procesando…","Processing…"))
        self.bar.setRange(0,0)
        def done(result,error):
            self.enable(True)
            self.message("")
            try:
                if error is not None:
                    self.message(error)
                else:
                    callback(result)
            except Exception as exc:
                self.message(exc)
        self.jobs.submit(self,done,work,*args)

    def progress(self,key,status):
        if self.busy and key is self:
            n,total,_ = status
            self.bar.setRange(0,1000 if total else 0)
            if total:
                self.bar.setValue(int(1000*(n or 0)/total))

    def cancel(self):
        self.jobs.cancel(self)
        self.enable(True)
        self.message(self.t("Operación cancelada.","Operation cancelled."))

    def done(self,result):
        self.jobs.cancel(self)
        self.jobs.progress.disconnect(self.progress)
        super().done(result)

    def manage(self):
        from .experiment_cache import cache_directory,cache_size
        def size(n):
            value = f"{n/2**20:.2f}"
            return self.t(value.replace(".", ","), value) + " MiB"
        try:
            title = self.t("Caché de análisis","Analysis cache")
            message = f"{cache_directory()}\n{size(cache_size())}\n\n"+self.t(
                "¿Eliminar solo los índices y cálculos guardados? Se regeneran al volver a abrir y consultar los datos.",
                "Delete stored indexes and results only? They rebuild when reopening and querying sources.")
            if W.QMessageBox.question(self,title,message,W.QMessageBox.Yes|W.QMessageBox.No,
                                      W.QMessageBox.No)==W.QMessageBox.Yes:
                self.run(_clean,lambda n:self.message(self.t("Liberados","Freed")+f" · {size(n)}"))
        except OSError as exc:
            self.message(exc)

    def folder(self,compact):
        directory = W.QFileDialog.getExistingDirectory(self,self.t("Origen de datos","Data source"))
        if directory and compact:
            self.run(_folder,self.installed,self.composer.service,directory)
        elif directory:
            self.load((directory,))

    def files(self):
        paths,_ = W.QFileDialog.getOpenFileNames(self,self.t("Capturas","Captures"),"","*.sqlite *.cfc *.csv")
        if paths:
            self.load(tuple(paths))

    def load(self,paths):
        self.run(add_sources,self.installed,self.composer.service,paths,self.binding.currentData())

    def installed(self,items):
        self.controls.install(items)
        self.binding.clear()
        self.binding.addItem(self.t("SQLite sin vincular","Unlinked SQLite"),None)
        for key in items.batches:
            self.binding.addItem("SQLite ↔ "+items.names[key],key)
        self.binding.setVisible(bool(items.batches))
        self.message(self.t("Selecciona la población, el método y la gráfica. Pulsa Calcular para actualizar.",
                            "Choose population, method and chart. Click Calculate to update."))
        if items.overlap:
            self.message("Repeated acquisition and variant. Select one representation or group by source.")
        if self.index is not None and self.image is None:
            self.calculate(False)

    def calculate(self,commit=False):
        try:
            tile = self.controls.value()
            single = replace(tile,span=1,x_group="",y_group="")
            f = replace(self.figure,tiles=(single,),columns=1,widths=(),rows=(),letters=False,
                        height=max(112.,self.figure.height/max(1,len(self.figure.tiles))),
                        title="",subtitle="")
            self.run(read_view,lambda args:self.show_result(args,tile,commit),
                     self.composer.service,f,self.prepared,self.fit.isChecked())
        except Exception as exc:
            self.message(exc)

    def show_result(self,args,tile,commit):
        self.prepared,self.image,_,error = args
        data = self.prepared.data[0]
        self.table.result = result = data.result
        self.table.load()
        tile = replace(tile,window=self.prepared.figure.tiles[0].window)
        query,view = question(tile)
        self.report(result,query)
        self.plot.clear()
        if error:
            self.plot.setText(error)
            self.message(error)
            self.pages.setCurrentWidget(self.table)
            return
        else:
            self.redraw()
            self.pages.setCurrentWidget(self.plot)
        if commit:
            tiles = list(self.figure.tiles)
            index = self.index
            if self.index is None:
                index = len(tiles)
                tiles.append(tile)
                composed = replace(self.figure,tiles=tuple(tiles),rows=(),widths=(),
                                   height=self.figure.height+(75. if index else 0.))
            else:
                composed = change_tile(self.figure,index,tile)
            previous = self.prepared
            old = self.composer.prepared
            if old and old.figure.language == previous.figure.language:
                cached = replace(previous.figure,tiles=(*old.figure.tiles,*previous.figure.tiles))
                previous = Prepared(cached,(*old.data,*previous.data))
            def commit_proof(proof):
                self.proof = proof
                self.index = index
                self.composed = proof[0].figure
                self.accept()
            self.run(self.composer.service.proof,commit_proof,composed,previous)

    def report(self,result,query):
        t = self.t
        rows = result.rows
        def counts(field):
            numbers = [r[field] for r in rows]
            a,b = min(numbers),max(numbers)
            return str(a) if a==b else f"{a}–{b}"
        summary = "   ·   ".join((f"{len(rows)} "+t("grupos","groups"),
                                 "n = "+counts("n"),t("Semillas","Seeds")+" "+counts("n_seeds"),
                                 t("Exclusiones","Exclusions")+" "+str(len(result.excluded))))
        warnings = [describe(w,self.lang) for w in result.warnings]
        self.message("  ·  ".join([summary]+warnings))
        lines = [t(*MODE[query.mode]),summary,t(*WEIGHTS[query.weighting]),
                 t("Ejecuciones seleccionadas","Selected runs")+f" · {len(query.scopes)}",
                 t("Observaciones elegibles por grupo","Eligible observations per group")+" · "+counts("potential"),
                 t("Ausentes por grupo","Missing per group")+" · "+counts("missing"),
                 t("Unidades","Units")+" · "+", ".join(sorted({friendly("unit", r["unit"], self.lang) for r in rows})),
                 t("Cada observación válida de la tabla tiene peso uno en su grupo. Los ceros cuentan. Las ausencias no se imputan.",
                   "Each valid observation in the table has weight one within its group. Zeros count. Missing values are not imputed."),
                 t("Cuantiles por interpolación lineal. Bigotes hasta la observación extrema dentro de 1,5 veces el rango intercuartílico desde cada cuartil.",
                   "Linear quantiles. Whiskers end at the most extreme observation within 1.5 interquartile ranges of either quartile.")]
        if query.weighting.startswith("seed"):
            percentage = f"{100*query.confidence:g}"
            lines.append("Student "+t(percentage.replace(".", ",")+" %", percentage+"%")+" · "+t(
                "IC puntual de la media entre semillas. No es una banda simultánea.",
                "Pointwise CI for the mean across seeds. This is not a simultaneous band."))
        if query.baseline:
            lines.append(t("Evaluada menos ","Evaluated minus ")+query.baseline+
                         t(". Menor GOSPA o AoI mejora con signo negativo. Mayor disponibilidad o cobertura mejora con signo positivo.",
                           ". Lower GOSPA or AoI improves with a negative sign. Higher availability or coverage improves with a positive sign."))
        if query.mode=="subset":
            lines.append(t("Nueva asignación sobre la cohorte fija.","New assignment on the fixed cohort."))
        self.detail.setHtml('<h2 style="color:#76ddce">'+escape(lines[0])+"</h2>"+
                            "".join("<p>"+escape(s)+"</p>" for s in lines[1:])+
                            "".join('<p style="color:#ffc86b">'+escape(s)+"</p>" for s in warnings))
