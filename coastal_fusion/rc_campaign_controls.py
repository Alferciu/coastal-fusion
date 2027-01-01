"""Contextual campaign editor. A draft belongs to one chart, not to the evidence."""
from math import isfinite

from PySide6 import QtCore as C, QtWidgets as W

from .rc_campaign_data import Draft, FAMILIES, KINDS, PRESETS, stamp, seconds
from .campaign_view import LABELS
from .rc_common import Fold, Checks, bi
from .rc_menu import group_combo

_DIMS = {
    "scenario": ("Escenarios", "Scenarios"), "condition": ("Condiciones", "Conditions"),
    "variant": ("Políticas temporales", "Temporal policies"), "seed": ("Semillas", "Seeds"),
    "attribute": ("Atributos", "Attributes"), "component": ("Componentes", "Components"),
    "object": ("Objetos de referencia", "Reference objects"),
}


def choose(combo, key):
    index = combo.findData(key)
    if index >= 0:
        combo.setCurrentIndex(index)


def _fill(combo, items, key=None):
    with C.QSignalBlocker(combo):
        combo.clear()
        for value,text in items:
            combo.addItem(text,value)
        if key is not None:
            choose(combo,key)


class Controls(W.QWidget):
    edited = C.Signal()

    def __init__(self):
        super().__init__()
        self.catalogue = None
        self.updating = False
        self.fmt = "mm:ss"
        self.lang = "es"
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        self.chart = Fold(bi("Gráfica","Chart"),False)
        self.data = Fold(bi("Selección de datos","Data selection"))
        self.interval = Fold(bi("Intervalo temporal","Time interval"),False)
        self.presentation = Fold(bi("Representación","Representation"),False)
        self.look = Fold(bi("Apariencia","Appearance"),False)
        for group in (self.chart,self.data,self.interval,self.presentation,self.look):
            layout.addWidget(group)
        layout.addStretch()
        self.selectors = {}
        for key,label in _DIMS.items():
            widget = self.selectors[key] = Checks(bi(*label),expanded=key not in ("seed","scenario"))
            self.data.form.addWidget(widget)
            widget.changed.connect(self._change)
        self.count = W.QLabel()
        self.count.setStyleSheet("color:#55dfc8;background:transparent")
        self.count.setWordWrap(True)
        self.count.setProperty("dynamic_text",True)
        self.data.form.addWidget(self.count)

        def field(section,widget,caption):
            widget.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
            widget.setAccessibleName(caption)
            widget.setToolTip(caption)
            if isinstance(widget,W.QComboBox):
                widget.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
                widget.currentIndexChanged.connect(self._change)
            elif isinstance(widget,W.QLineEdit):
                widget.textChanged.connect(self._change)
                widget.setPlaceholderText(caption)
            else:
                widget.toggled.connect(self._change)
            section.form.addWidget(widget)
            return widget

        self.kind = field(self.chart,W.QComboBox(),bi("Gráfica","Chart"))
        self.hint = W.QLabel()
        self.hint.setProperty("dynamic_text",True)
        self.hint.setWordWrap(True)
        self.chart.form.addWidget(self.hint)
        self.family = field(self.presentation,W.QComboBox(),bi("Representación","Representation"))
        self.uncertainty = field(self.presentation,W.QComboBox(),bi("Incertidumbre","Uncertainty"))
        self.reference = W.QLabel(bi("Política de referencia","Reference policy"))
        self.reference.setStyleSheet("font-weight:600")
        self.baseline = field(self.data,W.QComboBox(),self.reference.text())
        self.data.form.insertWidget(2,self.reference)
        self.data.form.insertWidget(3,self.baseline)
        self.pair_ci = field(self.presentation,W.QCheckBox(bi("Intervalo de confianza del 95 %","95% confidence interval")),
                             bi("Incertidumbre de la media de las diferencias.","Uncertainty of the mean difference."))
        self.baseline.setToolTip(bi(
            "Evaluada menos referencia, emparejadas por condición y semilla para cada corte.",
            "Evaluated minus reference, paired by condition and seed at each cutoff."))
        self.uncertainty.setToolTip(bi("P10–P90 · 80 % central de los resultados. IC del 95 % · incertidumbre de la media.",
                                      "P10–P90 · central 80% of results. 95% CI · uncertainty of the mean."))
        self.data.form.insertWidget(0,self.selectors["object"])
        self.original = field(self.presentation,W.QCheckBox(bi("GOSPA del conjunto completo","Full-set GOSPA")),
                              bi("Asignación original","Original assignment"))
        self.exclusion = field(self.presentation,W.QCheckBox(bi("GOSPA de la selección","Selected-set GOSPA")),
                               bi("Nueva asignación con los objetos seleccionados","Reassign selected objects"))
        self.contributions = Checks(bi("Componentes del error","Error components"),
                                    [(k,bi(*LABELS[k])) for k in ("cost","localisation","missed")],("cost",))
        self.contributions.changed.connect(self._change)
        self.data.form.insertWidget(self.data.form.count()-1,self.contributions)
        self.summary = field(self.presentation,W.QCheckBox(bi("Media","Mean")),bi("Media","Mean"))
        self.individuals = field(self.presentation,W.QCheckBox(bi("Semillas individuales","Individual seeds")),
                                 bi("Una curva por semilla","One curve per seed"))
        self.cuts = Checks(bi("Distancia de corte","Cutoff distance"))
        self.cuts.changed.connect(self._change)
        self.presentation.form.addWidget(self.cuts)
        self.extra_cut = W.QLineEdit()
        self.extra_cut.setPlaceholderText(bi("Otro corte (m)","Other cutoff (m)"))
        self.extra_cut.setAccessibleName(self.extra_cut.placeholderText())
        self.extra_cut.returnPressed.connect(self._add_cut)
        self.add_cut = W.QPushButton(bi("+ Añadir","+ Add"))
        self.add_cut.clicked.connect(self._add_cut)
        row = W.QHBoxLayout()
        row.addWidget(self.extra_cut,1)
        row.addWidget(self.add_cut)
        self.cuts.form.addLayout(row)
        self.full = W.QPushButton(bi("Intervalo completo","Full interval"))
        self.interval.form.addWidget(self.full)
        self.start = field(self.interval,W.QLineEdit(),bi("Desde","From"))
        self.end = field(self.interval,W.QLineEdit(),bi("Hasta","To"))
        self.full.clicked.connect(self.start.clear)
        self.full.clicked.connect(self.end.clear)
        self.title = field(self.look,W.QLineEdit(),bi("Título automático","Automatic title"))
        self.grid = field(self.look,W.QCheckBox(bi("Cuadrícula","Grid")),bi("Cuadrícula","Grid"))
        self.markers = field(self.look,W.QCheckBox(bi("Marcas","Markers")),bi("Marcas","Markers"))
        self.pair_values = field(self.look,W.QCheckBox(bi("Mostrar valores en la figura","Show values in figure")),
                                 bi("Rotular las diferencias medias.","Label mean differences."))
        self.symbol_label = W.QLabel(bi("Símbolo en la figura","Figure symbol"))
        self.look.form.addWidget(self.symbol_label)
        self.pair_symbol = field(self.look,W.QComboBox(),self.symbol_label.text())
        _fill(self.pair_symbol,[("",bi("Automático","Automatic")),("circle",bi("Círculo","Circle")),
                                ("square",bi("Cuadrado","Square"))])
        self.setEnabled(False)

    def set_catalogue(self, cat, lang):
        self.catalogue,self.lang = cat,lang
        self.setEnabled(True)
        _fill(self.kind,[(k,bi(*KINDS[k])) for k in cat.kinds])
        group_combo(self.kind,cat.kinds)
        _fill(self.baseline,cat.items["variant"].items())
        sel = {key:tuple(items) for key,items in cat.items.items()}
        for name in ("scenario","attribute","condition"):
            sel[name] = sel[name][:1]
        first = next((s.baseline for s in cat.scopes if s.baseline in sel["variant"]),None)
        available = tuple(dict.fromkeys(([first] if first else [])+list(sel["variant"])))
        sel["variant"] = available[:2]
        cuts = tuple(sorted({c*factor for c in cat.cutoffs for factor in (.5,.75,1,1.5,2)}))
        family = "dot" if None in sel["seed"] else "time"
        self.restore(Draft(sel,baseline=available[0],cuts=cuts,cut_options=cuts,family=family,contributions=("cost",)))

    def _set_cuts(self,options,selected):
        def label(value):
            number = str(value).removesuffix(".0")
            return (number if self.lang=="en" else number.replace(".",","))+" m"+(
                bi(" (corte original)"," (original cutoff)") if value in self.catalogue.cutoffs else "")
        self.cuts.set_items(((v,label(v)) for v in options),selected)
        self.extra_cut.clear()

    def _add_cut(self):
        try:
            value = float(self.extra_cut.text().replace(",","."))
            if not isfinite(value) or value<=0:
                raise ValueError
        except ValueError:
            self.extra_cut.selectAll()
            self.extra_cut.setFocus()
            W.QToolTip.showText(self.extra_cut.mapToGlobal(C.QPoint(0,self.extra_cut.height())),
                                bi("Introduce un corte positivo.","Enter a positive cutoff."),self.extra_cut)
            return
        self._set_cuts(sorted(set(self.cuts.model.rows)|{value}),(*self.cuts.selected(),value))
        self._change()

    def restore(self,draft):
        self.updating = True
        try:
            choose(self.kind,"subset" if draft.kind=="object" and draft.mode=="subset" else draft.kind)
            self._families(draft.family)
            self._options(draft.uncertainty)
            choose(self.baseline,draft.baseline)
            for key,sel in self.selectors.items():
                items = self.catalogue.items[key].items()
                if key=="variant" and draft.family=="paired":
                    items = [(k,v) for k,v in items if k!=draft.baseline]
                sel.set_items(items,draft.selections[key])
            self.contributions.set_selected(draft.contributions)
            self.pair_ci.setChecked(draft.uncertainty=="ci")
            self.pair_values.setChecked(draft.pair_values)
            choose(self.pair_symbol,draft.pair_symbol)
            self._set_cuts(draft.cut_options,draft.cuts)
            for name in ("title","start","end"):
                getattr(self,name).setText(getattr(draft,name))
            for name in ("summary","individuals","grid","markers","original","exclusion"):
                getattr(self,name).setChecked(getattr(draft,name))
            self._visibility()
        finally:
            self.updating = False

    def snapshot(self):
        kind = self.kind.currentData()
        return Draft({name:w.selected() for name,w in self.selectors.items()},
                     kind="object" if kind=="subset" else kind,
                     mode="subset" if kind=="subset" else "attribution",
                     family=self.family.currentData(),baseline=self.baseline.currentData(),
                     pair_values=self.pair_values.isChecked(),pair_symbol=self.pair_symbol.currentData(),
                     uncertainty=(("ci" if self.pair_ci.isChecked() and len(self.selectors["seed"].selected())>1 else "none")
                                  if self.family.currentData()=="paired" else self.uncertainty.currentData()),
                     contributions=self.contributions.selected(),
                     cuts=self.cuts.selected(),cut_options=tuple(self.cuts.model.rows),
                     **{k:getattr(self,k).text().strip() for k in ("title","start","end")},
                     **{k:getattr(self,k).isChecked() for k in ("summary","individuals","grid","markers","original","exclusion")})

    def configure(self,key):
        key = {"dot":"aoi_mean","components":"stack","gospa":"time","aoi":"aoi_mean","sensitivity":"cut"}.get(key,key)
        kind,family = PRESETS.get(key,(key,None))
        if self.kind.findData(kind)<0 or key in self.catalogue.unavailable:
            return False
        self.updating = True
        try:
            choose(self.kind,kind)
            if family=="time" and None in self.catalogue.items["seed"]:
                family = "dot"
            self._families(family)
            self._options()
            self.summary.setChecked(True)
            self.individuals.setChecked(False)
            self.original.setChecked(True)
            self.exclusion.setChecked(True)
            self.title.clear()
            self.pair_values.setChecked(False)
            choose(self.pair_symbol,"")
            if key in ("object","subset"):
                self.selectors["object"].set_selected(self.catalogue.items["object"])
                self.contributions.set_selected(("cost",))
            if key in ("paired","box","aoi_box") and (key=="paired" or len(self.selectors["seed"].selected())<2):
                self.selectors["seed"].set_selected(self.catalogue.items["seed"])
            if key=="paired":
                self.pair_ci.setChecked(True)
                choose(self.baseline,"immediate")
            self._variants()
            if key=="paired" and not self.selectors["variant"].selected():
                self.selectors["variant"].set_selected(self.selectors["variant"].model.rows)
            self._visibility()
            self.chart.setExpanded(key=="subset")
            self.data.setExpanded(True)
            self.presentation.setExpanded(family not in ("stack","box"))
            for name in ("condition","variant","object"):
                self.selectors[name].setExpanded(True)
        finally:
            self.updating = False
        self.edited.emit()
        return True

    def _variants(self):
        baseline = self.baseline.currentData() if self.family.currentData()=="paired" else None
        selector = self.selectors["variant"]
        selector.set_items(((key,name) for key,name in self.catalogue.items["variant"].items()
                            if baseline is None or key!=baseline),selector.selected())

    def set_time_format(self,fmt):
        self.fmt = fmt
        for widget,name in ((self.start,bi("Desde","From")),(self.end,bi("Hasta","To"))):
            widget.setPlaceholderText(f"{name} ({fmt})")
            with C.QSignalBlocker(widget):
                widget.setText(self.reformat(widget.text()))

    def reformat(self,text):
        if not text:
            return text
        try:
            value = seconds(text)
        except ValueError:
            return text
        candidate = stamp(value,self.fmt,self.lang)
        return candidate if seconds(candidate)==value else text

    def _families(self,key=None):
        kind = self.kind.currentData()
        keys = ["time","box","dot"]
        if kind=="components":
            keys.insert(0,"stack")
        elif kind=="sensitivity":
            keys = ["cut"]
        elif kind in ("availability","aoi"):
            keys = ["dot","time","box"]
        if kind in ("gospa","subset","sensitivity") and len(self.catalogue.items["variant"])>1:
            keys.append("paired")
        if None in self.catalogue.items["seed"]:
            keys = [k for k in keys if k not in ("time","paired")]
        _fill(self.family,[(k,bi(*FAMILIES[k])) for k in keys],key)

    def _options(self,key=None):
        family = self.family.currentData()
        options = [("none",bi("Sin intervalo","No interval"))]
        if family=="dot":
            options.append(("std",bi("Desviación típica","Standard deviation")))
        if family!="paired":
            options.append(("band",bi("Percentiles P10–P90","P10–P90 percentiles")))
        if None not in self.catalogue.items["seed"]:
            options.append(("ci",bi("IC del 95 %","95% CI")))
        _fill(self.uncertainty,options,key if key else "ci" if family=="paired" else "none")

    def _visibility(self):
        kind,family = self.kind.currentData(),self.family.currentData()
        paired = family=="paired"
        subset = kind=="subset"
        replicated = len(self.selectors["seed"].selected())>1
        self.family.setVisible(self.family.count()>1)
        i = self.family.findData("box")
        if i>=0:
            box = self.family.model().item(i)
            box.setEnabled(replicated)
            box.setToolTip("" if replicated else bi("Selecciona varias semillas.","Select multiple seeds."))
        self.selectors["variant"].header.setText(bi("Políticas comparadas","Compared policies")
                                                   if paired else bi(*_DIMS["variant"]))
        obj = self.selectors["object"]
        title = bi("Objetos incluidos en el cálculo","Objects included in calculation") if subset else bi(*_DIMS["object"])
        obj.header.setText(title)
        obj.header.setToolTip(title)
        obj.view.setAccessibleName(title)
        self.contributions.setVisible(kind=="object" and self.catalogue.states)
        self.original.setVisible(subset)
        self.exclusion.setVisible(subset)
        self.hint.setVisible(kind in ("object","subset"))
        if kind in ("object","subset"):
            self.hint.setText(bi("Selecciona los objetos de referencia que quieras incluir en la evaluación.",
                                 "Select the reference objects to include in the evaluation.") if subset
                              else bi("Se conservan las asociaciones. Solo se atribuyen los costes disponibles.",
                                      "Assignments are preserved. Only available costs are attributed."))
        for k,w in self.selectors.items():
            visible = {"attribute":kind in ("aoi","availability") or kind=="contributors" and self.catalogue.states,
                       "component":kind=="components",
                       "object":kind in ("object","subset")}.get(k,len(self.catalogue.items[k])>1)
            w.setVisible(visible and bool(w.model.rows))
        self.uncertainty.setVisible(family in ("time","dot","cut"))
        self.uncertainty.setEnabled(replicated and (self.summary.isChecked() or family not in ("time","cut")))
        if not replicated:
            choose(self.uncertainty,"none")
        self.pair_ci.setEnabled(replicated)
        self.pair_ci.setVisible(paired)
        for w in (self.summary,self.individuals,self.markers):
            w.setVisible(family in ("time","cut"))
        self.individuals.setEnabled(None not in self.catalogue.items["seed"])
        for w in (self.baseline,self.reference,self.pair_values,self.symbol_label,self.pair_symbol):
            w.setVisible(paired)
        self.cuts.setVisible(kind=="sensitivity" or (subset and paired))

    def _change(self,*_):
        if self.updating or self.catalogue is None:
            return
        self.updating = True
        try:
            if self.sender() is self.kind:
                self._families()
            if self.sender() in (self.kind,self.family):
                self._options()
                self.summary.setChecked(True)
                self.individuals.setChecked(False)
                self.pair_ci.setChecked(self.family.currentData()=="paired")
                if self.kind.currentData()=="subset" and self.family.currentData()=="paired":
                    self.cuts.set_selected(self.catalogue.cutoffs)
            if self.sender() in (self.kind,self.family,self.baseline):
                self._variants()
            if self.sender() is self.kind and self.kind.currentData() in ("object","subset"):
                self.selectors["object"].set_selected(self.catalogue.items["object"])
                self.original.setChecked(True)
                self.exclusion.setChecked(True)
            self._visibility()
        finally:
            self.updating = False
        self.edited.emit()
