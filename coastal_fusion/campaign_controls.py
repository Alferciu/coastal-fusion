"""Scientific controls for one experiment tile. Filtering never alters checked keys."""
from dataclasses import replace
import json
from collections import defaultdict

from PySide6 import QtCore as C, QtWidgets as W
from .campaign_view import View, FAMILIES, ERRORS, STATS, LABELS, SYMBOLS, question, campaign_tile
from .experiment_data import ExperimentSpec, Interval, METRICS
from .figure_inspector import row, select, textfield
from .study_controls import Group, real, vector
from .study_lists import StudySelector, StudyCheck
from .study_models import Choice
from .study_names import dimension_label

DIMS = {"source":("Orígenes","Sources"),"scenario":("Escenarios","Scenarios"),
        "condition":("Condiciones","Conditions"),"variant":("Variantes","Variants"),
        "policy":("Políticas","Policies"),"seed":("Semillas","Seeds"),
        "execution":("Ejecuciones","Runs"),"metric":("Métricas y atributos","Metrics and attributes"),
        "object":("Referencias","References"),"track":("Trazas","Tracks"),
        "interval":("Intervalos","Intervals")}
WEIGHTS = {"seed":("Una media por semilla","One mean per seed"),
           "seed_series":("Semillas por instante","Seeds per instant"),
           "execution":("Una media por ejecución","One mean per run"),
           "publication":("Cada publicación","Each publication"),
           "observation":("Cada observación válida","Each valid observation"),
           "life":("Media de cada traza u objeto","Each track or object mean")}
MODE = {"original":("Resultados originales","Original results"),
        "sensitivity":("Sensibilidad GOSPA","GOSPA sensitivity"),
        "attribution":("Atribución por objeto","Object attribution"),
        "subset":("Reevaluación de subconjunto","Subset reassignment")}
POP = {"original":("Publicada","Published"),"track":("Por traza","By track"),"object":("Por objeto","By object")}


def _change(widget,value):
    pos=widget.findData(value)
    if pos>=0:
        widget.setCurrentIndex(pos)


def _translated(names,lang):
    return select((key,labels[lang=="en"]) for key,labels in names.items())


def _lines(hint,rows=3):
    edit=W.QPlainTextEdit()
    edit.setPlaceholderText(hint)
    edit.setFixedHeight(edit.fontMetrics().height()*(rows+1)+16)
    return edit


class Controls(W.QTabWidget):
    def __init__(self,owner,tile=None):
        super().__init__()
        self.owner=owner
        self.t=t=owner.t
        self.lang=owner.lang
        self.base=tile
        q,v=question(tile) if tile else (ExperimentSpec(),View())
        self.original=q
        self.catalogue=None
        self.setMinimumWidth(316)
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Expanding)
        self.selectors={}
        pop=W.QWidget()
        self.addTab(pop,t("Selección","Selection"))
        box=W.QVBoxLayout(pop)
        self.dimension=select((k,t(*value)) for k,value in DIMS.items() if k!="interval")
        self.stack=W.QStackedWidget()
        box.addWidget(self.dimension)
        box.addWidget(self.stack,1)
        self.dimension.currentIndexChanged.connect(self.stack.setCurrentIndex)
        for key in DIMS:
            if key=="interval":
                continue
            widget=self.selectors[key]=StudySelector(owner.lang)
            self.stack.addWidget(widget)
            widget.selectionChanged.connect(self.count)
        self.selectors["metric"].set_items(tuple(Choice(k,t(*LABELS[k]),k) for k in METRICS),frozenset(q.metrics))
        self.overview=W.QLabel()
        self.overview.setWordWrap(True)
        self.overview.setStyleSheet("color:#a7d8e6; padding:4px")
        box.addWidget(self.overview)
        _change(self.dimension,"condition")
        self.method=self.section(t("Método","Method"))
        self.mode=_translated(MODE,owner.lang)
        self.population=_translated(POP,owner.lang)
        self.weighting=_translated(WEIGHTS,owner.lang)
        for key,w in (("mode",self.mode),("population",self.population),("weighting",self.weighting)):
            _change(w,getattr(q,key))
        self.baseline=select([])
        self.relative=StudyCheck(t("Cambio relativo a la referencia","Relative to reference"))
        self.relative.setChecked(q.relative)
        self.exclude=StudyCheck(t("Excluir los objetos marcados","Exclude selected objects"))
        self.exclude.setChecked(q.exclude)
        self.confidence=textfield()
        self.confidence.setText(str(q.confidence*100))
        self.percentiles=textfield()
        self.percentiles.setText(" ".join(map(str,q.percentiles)))
        self.mode.currentIndexChanged.connect(self.update_mode)
        for names,w in ((("Análisis","Analysis"),self.mode),(("Población","Population"),self.population),
                        (("Peso","Weight"),self.weighting),(("Referencia","Reference"),self.baseline)):
            row(self.method,t(*names),w)
        self.method.addWidget(self.relative)
        self.method.addWidget(self.exclude)
        row(self.method,t("IC (%)","CI (%)"),self.confidence,t("Percentiles","Percentiles"),self.percentiles)
        self.groups={}
        group=Group(self.method,t("Agrupar por","Group by"))
        for k in ("scenario","condition","variant","policy","seed","execution","source","object"):
            option=self.groups[k]=StudyCheck(t(*DIMS[k]))
            option.setChecked(k in q.group_by)
            group.content.addWidget(option)
        self.grid=Group(self.method,t("Rejilla GOSPA","GOSPA grid"))
        self.parameters={}
        for k,label in (("cutoffs",t("Cortes (m)","Cutoffs (m)")),("orders","p"),("alphas","α")):
            item=self.parameters[k]=textfield(t("Vacío · original","Blank · original"))
            item.setText(" ".join(map(str,getattr(q,k))))
            row(self.grid.content,label,item)
        self.update_mode()
        self.method.addStretch()
        periods=self.section(t("Ventanas","Windows"))
        hint=W.QLabel(t("Una fila por ventana cerrada, en segundos. Escribe el nombre, el inicio y el fin separados por |. Vacío incluye toda la ejecución.",
                        "One closed window per line in seconds. Use name | start | end. Blank includes the whole run."))
        hint.setWordWrap(True)
        periods.addWidget(hint)
        self.intervals=_lines(t("Nombre | Inicio | Fin","Name | Start | End"),7)
        self.intervals.setPlainText("\n".join(f"{r.name} | {r.start} | {r.end}" for r in q.intervals))
        periods.addWidget(self.intervals)
        self.union=StudyCheck(t("Unión sin publicaciones repetidas","Union without duplicate publications"))
        self.union.setChecked(q.union)
        periods.addWidget(self.union)
        save=W.QPushButton(t("Guardar ventanas…","Save windows…"))
        load=W.QPushButton(t("Cargar…","Load…"))
        save.clicked.connect(lambda:self.window_file(True))
        load.clicked.connect(lambda:self.window_file(False))
        row(periods,save,load)
        periods.addStretch()
        view=self.section(t("Gráfica","Chart"))
        self.title=textfield(t("Título del panel","Panel title"))
        if tile:
            self.title.setText(tile.title)
        view.addWidget(self.title)
        self.view_fields={}
        for key,label,names in (
                ("family",("Familia","Family"),FAMILIES),("category",("Categorías","Categories"),DIMS),
                ("statistic",("Estadístico","Statistic"),STATS),("uncertainty",("Dispersión","Spread"),ERRORS)):
            field=self.view_fields[key]=_translated(names,owner.lang)
            _change(field,getattr(v,key))
            row(view,t(*label),field)
        self.view_fields["family"].currentIndexChanged.connect(self.family)
        self.options={}
        for key,text in (("horizontal",("Orientación horizontal","Horizontal layout")),
                         ("means",("Media sobre las cajas","Mean on boxes")),
                         ("summary",("Curvas agregadas","Summary curves")),
                         ("individuals",("Observaciones individuales","Individual observations")),
                         ("counts",("Tamaño de muestra","Sample size")),
                         ("values",("Etiquetas numéricas","Numeric labels")),
                         ("totals",("Totales de las pilas","Stack totals"))):
            box=self.options[key]=StudyCheck(t(*text))
            box.setChecked(getattr(v,key))
            view.addWidget(box)
        self.list_fields={}
        for key,text,default in (("spacing",("Separación (0–1)","Spacing (0–1)"),str(v.spacing)),
                                 ("highlights",("Resaltar semillas","Highlight seeds")," ".join(map(str,v.highlights))),
                                 ("columns",("Columnas","Columns")," ".join(v.columns))):
            field=self.list_fields[key]=textfield()
            field.setText(default)
            row(view,t(*text),field)
        self.symbols=textfield()
        self.symbols.setText(" ".join(v.symbols))
        self.symbols.setToolTip(" ".join(SYMBOLS))
        row(view,t("Símbolos","Symbols"),self.symbols)
        view.addWidget(W.QLabel(t("Orden de IDs y rótulos opcionales","ID order and optional labels")))
        self.order=_lines(t("Una línea por ID o ID = rótulo","One ID per line or ID = label"),5)
        names=dict(v.aliases)
        self.order.setPlainText("\n".join(k+(" = "+names[k] if k in names else "")
                                          for k in dict.fromkeys((*v.order,*names))))
        view.addWidget(self.order)
        self.family()
        view.addStretch()

    def update_mode(self):
        self.exclude.setVisible(self.mode.currentData()=="subset")
        self.population.setEnabled(self.mode.currentData()=="original")
        on=self.mode.currentData() in ("sensitivity","subset")
        self.grid.setVisible(on)
        self.grid.head.setChecked(on)

    def family(self):
        kind=self.view_fields["family"].currentData()
        for key,choices in dict(horizontal=("dot",), means=("box",), summary=("time","cut"),
                                individuals=("time","cut","box"), totals=("stack","share"),
                                counts=("bar","box","stack","share","dot"), values=("bar","dot","stack","share")).items():
            self.options[key].setVisible(kind in choices)
        self.view_fields["uncertainty"].setEnabled(kind in ("dot","time","cut"))
        self.view_fields["statistic"].setEnabled(kind in ("dot","time","cut","bar"))
        self.list_fields["columns"].setEnabled(kind=="table")
        self.list_fields["highlights"].setEnabled(kind in ("cut","time"))
        if kind=="time":
            _change(self.weighting,"seed_series")
        elif self.weighting.currentData()=="seed_series" and kind!="table":
            _change(self.weighting,"seed")
        if kind=="cut" and self.mode.currentData()!="subset":
            _change(self.mode,"sensitivity")
        if kind in ("stack","share"):
            self.selectors["metric"]._select(frozenset(("localisation","missed","false")))

    def section(self,title):
        scroll=W.QScrollArea()
        scroll.setWidgetResizable(True)
        content=W.QWidget()
        scroll.setWidget(content)
        self.addTab(scroll,title)
        return W.QVBoxLayout(content)

    def window_file(self,saving):
        from pathlib import Path
        try:
            if saving:
                periods=[(i.name,i.start,i.end) for i in self.times()]
                path,_=W.QFileDialog.getSaveFileName(self,self.t("Guardar","Save"),"windows.json","*.json",
                                                      options=W.QFileDialog.DontConfirmOverwrite)
                if path:
                    with Path(path).open("x", encoding="utf-8") as file:
                        json.dump(dict(windows=periods,union=self.union.isChecked()),file,ensure_ascii=False,allow_nan=False)
            else:
                path,_=W.QFileDialog.getOpenFileName(self,self.t("Cargar","Load"),"","*.json")
                if path:
                    raw=json.loads(Path(path).read_text(encoding="utf-8-sig"))
                    entries=[Interval(*r) for r in raw["windows"]]
                    self.intervals.setPlainText("\n".join(f"{r.name} | {r.start} | {r.end}" for r in entries))
                    self.union.setChecked(bool(raw.get("union")))
        except Exception as error:
            self.owner.message(error)

    def times(self):
        times=[]
        for line in self.intervals.toPlainText().splitlines():
            if line.strip():
                parts=line.rsplit("|",2)
                if len(parts)!=3:
                    raise ValueError(self.t("Usa Nombre | Inicio | Fin","Use Name | Start | End"))
                times.append(Interval(parts[0].strip(),real(parts[1]),real(parts[2])))
        return tuple(times)

    def install(self,catalogue):
        original=self.original
        current=self.catalogue
        self.catalogue=catalogue
        t=self.t
        selected=original.scopes
        def name(key,value):
            if key=="source":
                return catalogue.names[value]+" · "+value[:8]
            if key=="execution":
                return " · ".join(dimension_label(k,getattr(value,k),self.lang) for k in ("condition","seed","variant"))
            return dimension_label(key,value,self.lang)
        baseline=self.baseline.currentData() if current else original.baseline
        self.baseline.clear()
        self.baseline.addItem(t("Sin contraste","No comparison"),None)
        for k,widget in self.selectors.items():
            if k=="metric":
                continue
            items={"object":catalogue.objects,"track":catalogue.tracks,"execution":catalogue.scopes}.get(k)
            if items is None:
                items=tuple(dict.fromkeys(getattr(s,k) for s in catalogue.scopes))
            if k=="variant":
                for item in items:
                    if item:
                        self.baseline.addItem(name(k,item),item)
            keep=None
            if current:
                keep=widget.selected | (set(items)-widget.model.keys if widget.selected==widget.model.keys else set())
            elif k in ("track","object"):
                if original.entities and (original.population==k or k=="object" and original.mode in ("subset","attribution")):
                    keep=frozenset(original.entities)
            elif selected:
                keep=frozenset(selected) if k=="execution" else frozenset(getattr(s,k) for s in selected)
            def choice(x):
                if k=="execution":
                    return Choice(x,name(k,x),x.execution or catalogue.names[x.source],str(x.seed))
                return Choice(x,name(k,x),str(x) if x is not None and name(k,x)!=str(x) else "")
            widget.set_items(tuple(choice(x) for x in items),keep)
        if not current and selected:
            # A recipe stores the effective intersection. Do not mask changes
            # to the other dimensions behind an unnecessary run-level filter.
            runs=self.selectors["execution"]
            if set(self.selected(ignore_runs=True)) == set(selected):
                runs._select(runs.model.keys)
        _change(self.baseline,baseline)
        self.count()

    def selected(self,ignore_runs=False):
        filters=[(k,w.selected) for k,w in self.selectors.items() if k not in ("metric","track","object","execution")]
        runs=self.selectors["execution"].selected
        return tuple(s for s in self.catalogue.scopes if (ignore_runs or s in runs) and
                     all(getattr(s,k) in keys for k,keys in filters))

    def count(self):
        if not self.catalogue:
            return
        selection=self.selected()
        n=len(selection)
        total=len(self.catalogue.scopes)
        missing=self.catalogue.incomplete
        num=len(self.selectors["metric"].selected)
        metric=self.t("métrica","metric") if num==1 else self.t("métricas","metrics")
        self.overview.setText(self.t(f"{n} de {total} ejecuciones · {missing} incompletas · {num} {metric}",
                                     f"{n} of {total} runs · {missing} incomplete · {num} {metric}"))
        # Observed coverage, not an assertion that the design is factorial.
        blocks=defaultdict(set)
        for s in selection:
            if s.seed is not None and s.variant is not None:
                blocks[s.scenario,s.condition].add((s.seed,s.variant))
        holes=sum(len({x for x,y in cells})*len({y for x,y in cells})-len(cells) for cells in blocks.values())
        if holes:
            self.overview.setText(self.overview.text()+self.t(
                f"\n{holes} cruces semilla × variante sin datos en la selección.",
                f"\n{holes} seed × variant combinations absent in the selection."))
        self.overview.setToolTip(self.t(
            "Intersección de filtros y ejecuciones. Cada escenario y condición usa sus propias semillas y variantes observadas. Solo se cuentan como incompletas las declaradas.",
            "Filters intersect with runs. Each scenario and condition uses its observed seeds and variants. Only declared incomplete runs are counted."))
        for i,k in enumerate(self.selectors):
            sel=self.selectors[k]
            self.dimension.setItemText(i,f"{self.t(*DIMS[k])}   {len(sel.selected)}/{len(sel.model.keys)}")

    def value(self):
        if not self.catalogue or not self.selected():
            raise ValueError(self.t("La selección no contiene ejecuciones. Revisa los filtros.",
                                    "No runs in this selection. Check filters."))
        mode=self.mode.currentData()
        pop=self.population.currentData() if mode=="original" else "original"
        entities=()
        if mode in ("subset","attribution") or pop!="original":
            selector=self.selectors["track" if pop=="track" else "object"]
            if not selector.selected:
                raise ValueError(self.t("Selecciona miembros disponibles.","Select available members."))
            if mode=="subset" or selector.selected != selector.model.keys:
                entities=tuple(sorted(selector.selected))
        q=ExperimentSpec(scopes=self.selected(),metrics=tuple(k for k in METRICS if k in self.selectors["metric"].selected),
            intervals=self.times(),union=self.union.isChecked(),weighting=self.weighting.currentData(),
            group_by=tuple(k for k,w in self.groups.items() if w.isChecked()),baseline=self.baseline.currentData(),
            relative=self.relative.isChecked(),confidence=real(self.confidence.text())/100,
            percentiles=vector(self.percentiles),population=pop,entities=entities,mode=mode,exclude=self.exclude.isChecked(),
            **{k:vector(w) for k,w in self.parameters.items() if w.text().strip() and mode in ("sensitivity","subset")})
        order=[]
        aliases=[]
        for line in self.order.toPlainText().splitlines():
            key,sep,text=line.partition("=")
            if key.strip():
                order.append(key.strip())
                if sep and text.strip():
                    aliases.append((key.strip(),text.strip()))
        fields={k:w.currentData() if w.isEnabled() else getattr(View(),k) for k,w in self.view_fields.items()}
        view=View(**fields,order=tuple(order),aliases=tuple(aliases),symbols=tuple(self.symbols.text().split()),
                  highlights=tuple(map(int,self.list_fields["highlights"].text().split())),
                  spacing=real(self.list_fields["spacing"].text()),columns=tuple(self.list_fields["columns"].text().split()),
                  **{k:w.isChecked() if not w.isHidden() else getattr(View(),k) for k,w in self.options.items()})
        window=self.base.window if self.base else (0.,1.)
        return campaign_tile(q,view,self.title.text().strip(),window=window,base=self.base)
