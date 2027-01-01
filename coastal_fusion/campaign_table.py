"""Virtual, filterable table of the same observations and reductions used by the painter."""
import csv
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtGui import QKeySequence, QShortcut

from .campaign_view import LABELS, STATS
from .campaign_controls import MODE, POP, WEIGHTS
from .figure_io import _publish
from .study_names import dimension_label

HEADERS = dict(STATS, scenario=("Escenario","Scenario"), condition=("Condición","Condition"),
               variant=("Variante","Variant"), baseline=("Referencia","Reference"), policy=("Política","Policy"),
               execution=("Ejecución","Run"), metric=("Métrica","Metric"), time=("Tiempo (s)","Time (s)"),
               unit=("Unidad","Unit"), interval=("Intervalo","Interval"), source=("Origen","Source"),
               group=("Grupo","Group"), object=("Objeto","Object"), potential=("Potencial","Potential"),
               missing=("Ausentes","Missing"), seed=("Semilla","Seed"), ci_low=("IC inferior","Lower CI"),
               ci_high=("IC superior","Upper CI"), n_seeds=("Semillas válidas","Valid seeds"),
               percentiles=("Percentiles","Percentiles"), samples=("Muestras","Samples"),
               value=("Valor","Value"), variant_value=("Evaluada","Evaluated"), baseline_value=("Referencia","Reference"),
               whisker_low=("Bigote inferior","Lower whisker"), whisker_high=("Bigote superior","Upper whisker"),
               original_c=("Corte original (m)","Original cutoff (m)"), reason=("Motivo","Reason"), c=("Corte (m)","Cutoff (m)"),
               mode=("Análisis","Analysis"), weighting=("Ponderación","Weighting"), population=("Población","Population"),
               alpha=("α","α"), direction=("Diferencia","Difference"), relative=("Relativa","Relative"),
               eligible=("Elegibles","Eligible"), selected=("Seleccionadas","Selected"), confidence=("Confianza","Confidence"),
               percentile_levels=("Niveles de percentil","Percentile levels"), outliers=("Atípicos","Outliers"),
               support_start=("Inicio del soporte (s)","Support start (s)"), support_end=("Fin del soporte (s)","Support end (s)"),
               support_sha256=("SHA-256 del soporte","Support SHA-256"), member=("Miembro","Member"))

_VALUES = dict(
    mode=MODE, population=POP, weighting=WEIGHTS,
    reason={
        "missing_reference": ("Falta la referencia", "Missing reference"),
        "missing_reference_object": ("Falta el objeto de referencia", "Missing reference object"),
        "incompatible_or_ambiguous_acquisition": ("Adquisición incompatible o ambigua", "Incompatible or ambiguous acquisition"),
        "missing_evaluated_variant": ("Falta la variante evaluada", "Missing evaluated variant"),
    },
    unit={"count": ("recuento", "count"), "fraction": ("fracción", "fraction")},
    direction={"variant-reference": ("Variante menos referencia", "Variant minus reference")},
    relative={True: ("Sí", "Yes"), False: ("No", "No")},
)


def friendly(key, value, lang, *, precise=False):
    if value is None:
        return "—"
    if key=="metric" and value in LABELS:
        return LABELS[value][lang=="en"]
    if key in _VALUES and value in _VALUES[key]:
        return _VALUES[key][value][lang=="en"]
    if key=="unit" and lang=="es":
        return value.replace(".", ",")
    if key in ("condition","policy","variant","baseline"):
        return dimension_label("variant" if key=="baseline" else key, value, lang)
    if isinstance(value,float):
        text = repr(value) if precise else f"{value:.8g}"
        return text.replace(".",",") if lang=="es" else text
    if isinstance(value, (tuple, list)):
        return " · ".join(friendly(key, v, lang, precise=precise) for v in value) or "—"
    return str(value)


class Results(C.QAbstractTableModel):
    def __init__(self, rows, lang, parent):
        super().__init__(parent)
        self.rows = rows
        self.lang = lang
        self.order = range(len(rows))
        preferred = ("condition","variant","value","mean","std","n","ci_low","ci_high","unit","seed","interval","metric","time","c",
                     "samples","potential","missing","n_seeds")
        keys = tuple(rows[0]) if rows else ()
        self.keys = tuple(k for k in preferred if k in keys)+tuple(k for k in keys if k not in preferred)

    def columnCount(self, parent=C.QModelIndex()):
        return len(self.keys)

    def rowCount(self, parent=C.QModelIndex()):
        return len(self.order)

    def headerData(self, i, orientation, role):
        if orientation==C.Qt.Horizontal and role==C.Qt.ToolTipRole:
            return self.keys[i]
        if role==C.Qt.DisplayRole and orientation==C.Qt.Horizontal:
            key=self.keys[i]
            return HEADERS.get(key,(key,key))[self.lang=="en"]

    def data(self,index,role):
        if not index.isValid() or role not in (C.Qt.DisplayRole,C.Qt.ToolTipRole):
            return None
        key=self.keys[index.column()]
        raw=self.rows[self.order[index.row()]].get(key)
        return friendly(key,raw,self.lang) if role==C.Qt.DisplayRole else str(raw)


def ordered(control,rows,keys,lang,pattern,sort,reverse):
    if not pattern and not sort:
        return range(len(rows))
    indices=[]
    for i,r in enumerate(rows):
        if i%1024==0:
            control.checkpoint(i,len(rows),"filter")
        if not pattern or any(pattern in str(r.get(k)).casefold() or pattern in friendly(k,r.get(k),lang).casefold()
                              for k in keys):
            indices.append(i)
    if sort:
        def key(i):
            value=rows[i].get(sort)
            return (0,value) if isinstance(value,(int,float)) else (1,str(value))
        indices.sort(key=key, reverse=reverse)
    return indices


def _tex(value):
    replacements = {"\\":r"\textbackslash{}", "~":r"\textasciitilde{}", "^":r"\textasciicircum{}",
                    "²":r"\ensuremath{^2}", "α":r"\ensuremath{\alpha}", "−":r"\ensuremath{-}"}
    return "".join(replacements.get(c, "\\"+c if c in "#%_{}&$" else c) for c in str(value))


def write(stream,keys,rows,indices,control=None,latex=False,delimiter=",",lang=None):
    def emit(values):
        if latex:
            stream.write(" & ".join(_tex(v if v is not None else "---") for v in values)+r" \\"+"\n")
        else:
            writer.writerow(values)
    writer=csv.writer(stream,delimiter=delimiter)
    if latex:
        stream.write("\\begin{tabular}{"+"l"*len(keys)+"}\n")
    translated = latex and lang in ("es", "en")
    emit([HEADERS.get(key,(key,key))[lang=="en"] for key in keys] if translated else keys)
    for i,j in enumerate(indices):
        if control and i%512==0:
            control.checkpoint(i,len(indices),"table")
        r=rows[j]
        emit([friendly(k,r.get(k),lang,precise=True) if translated else r.get(k) for k in keys])
    if latex:
        stream.write("\\end{tabular}\n")


def copied(control,keys,rows,indices):
    stream=StringIO()
    write(stream,keys,rows,indices,control,delimiter="\t")
    return stream.getvalue()


def export(control,path,keys,rows,indices,lang=None):
    if not keys:
        raise ValueError("Sin columnas" if lang=="es" else "No columns")
    path=Path(path)
    latex=path.suffix.lower()==".tex"
    with TemporaryDirectory(dir=path.parent) as temp:
        file=Path(temp)/path.name
        with file.open("x",encoding="utf-8" if latex else "utf-8-sig",newline="") as out:
            write(out,keys,rows,indices,control,latex,lang=lang)
        control.checkpoint()
        _publish((file,),(path,))
    return path


class Table(W.QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner=owner
        t=owner.t
        layout=W.QVBoxLayout(self)
        self.grid=W.QTableView()
        self.grid.setStyleSheet("QTableView{background:#0d1b28;alternate-background-color:#192e40;"
                                "color:#e1edf6;gridline-color:#304960;selection-background-color:#235b73}")
        self.grid.setAlternatingRowColors(True)
        self.grid.verticalHeader().hide()
        self.grid.horizontalHeader().setSectionsClickable(True)
        self.grid.horizontalHeader().setSectionsMovable(True)
        self.grid.horizontalHeader().sectionClicked.connect(self.sort)
        self.grid.horizontalHeader().setDefaultSectionSize(154)
        self.grid.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.grid.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.grid.setTextElideMode(C.Qt.ElideRight)
        bar=W.QHBoxLayout()
        layout.addLayout(bar)
        self.which=W.QComboBox()
        for pair in (("Estadísticos","Statistics"),("Observaciones","Observations"),("Exclusiones","Exclusions")):
            self.which.addItem(t(*pair))
        self.search=W.QLineEdit()
        self.search.setPlaceholderText(t("Filtrar · Intro","Filter · Enter"))
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.refresh)
        self.count=W.QLabel()
        for widget in (self.which,self.search,self.count):
            bar.addWidget(widget)
        layout.addWidget(self.grid,1)
        footer=W.QHBoxLayout()
        layout.addLayout(footer)
        self.columns=W.QLineEdit()
        self.columns.setPlaceholderText(t("Campos separados por espacios · vacío = todos","Fields separated by spaces · blank = all"))
        footer.addWidget(self.columns,1)
        for text,action in (("CSV",lambda:self.save("csv")),("LaTeX",lambda:self.save("tex")),
                            (t("Copiar","Copy"),self.copy)):
            button=W.QPushButton(text)
            button.clicked.connect(action)
            footer.addWidget(button)
        QShortcut(QKeySequence.Copy,self.grid,activated=self.copy)
        self.which.currentIndexChanged.connect(self.load)
        self.result=None

    def load(self,*args):
        if self.result is None:
            return
        rows=(self.result.rows,self.result.samples,self.result.excluded)[self.which.currentIndex()]
        old=self.grid.model()
        self.model=Results(rows,self.owner.lang,self)
        self.grid.setModel(self.model)
        if old:
            old.deleteLater()
        self.search.clear()
        self.columns.clear()
        self.columns.setToolTip(" ".join(self.model.keys))
        self.count.setText(str(len(rows)))
        self.field,self.reverse=None,False
        self.grid.horizontalHeader().setSortIndicatorShown(False)

    def sort(self,column):
        key=self.model.keys[column]
        self.reverse=not self.reverse if key==self.field else False
        self.field=key
        self.grid.horizontalHeader().setSortIndicatorShown(True)
        self.grid.horizontalHeader().setSortIndicator(column,C.Qt.DescendingOrder if self.reverse else C.Qt.AscendingOrder)
        self.refresh()

    def refresh(self):
        if not self.result:
            return
        model=self.model
        def apply(indices):
            if model is self.model:
                model.beginResetModel()
                model.order=indices
                model.endResetModel()
                self.count.setText(f"{len(indices)}/{len(model.rows)}")
        self.owner.run(ordered,apply,model.rows,model.keys,model.lang,self.search.text().strip().casefold(),
                       self.field,self.reverse)

    def fields(self):
        result=self.columns.text().split() or self.model.keys
        if not set(result)<=set(self.model.keys):
            self.owner.status.setText(self.t("Revisa las columnas.","Check columns."))
            return ()
        return result

    def t(self,*args):
        return self.owner.t(*args)

    def copy(self):
        if self.result and (keys:=self.fields()):
            subset=sorted(i.row() for i in self.grid.selectionModel().selectedRows())
            indices=[self.model.order[i] for i in subset] if subset else self.model.order
            self.owner.run(copied,W.QApplication.clipboard().setText,keys,self.model.rows,indices)

    def save(self,suffix):
        if not self.result or not (keys:=self.fields()):
            return
        name,_=W.QFileDialog.getSaveFileName(self,self.t("Exportar tabla","Export table"),"results."+suffix,
                                              f"*.{suffix}", options=W.QFileDialog.DontConfirmOverwrite)
        if name:
            path=Path(name).with_suffix("."+suffix)
            self.owner.run(export,lambda p:self.owner.message(str(p)),path,keys,self.model.rows,self.model.order,
                           self.owner.lang)
