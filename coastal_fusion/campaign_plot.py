"""Physical publication geometry for grouped experiments. No statistics are recomputed by Qt."""
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from math import floor, fsum, log2
import re
import json

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen

from .campaign_view import COMPONENTS, ERRORS, STATS, caption, coordinates, limits, number, question, tag
from .figure_plot import Legend, Plot, _display_unit, _ordinate
from .figure_plot_notes import Obstacles, callouts, guides, wrap
from .figure_preflight import warn
from .study_axes import pixels
from .study_models import CurveStyle


def _sort(key, order):
    def one(x):
        text = str(x)
        if text in order:
            return 0, order.index(text)
        if text in COMPONENTS:
            return 1, COMPONENTS.index(text)
        if text == "immediate" or text == "baseline":
            return 2, 0
        return 3, tuple((1,float(s)) if i % 2 else (0,s)
                        for i,s in enumerate(re.split(r"(\d+(?:\.\d+)?)",text)))
    return tuple(map(one,key))


def _slot(key):
    # Identity stays fixed when other policies are hidden or a reference is removed.
    for field in key:
        if field in COMPONENTS:
            return COMPONENTS.index(field)
        if field == "immediate":
            return 0
        if str(field).startswith("available-"):
            return 1
        if str(field).startswith("cycles-"):
            value = str(field)[7:]
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",value) and 1 <= float(value) < float("inf"):
                return 2+floor(log2(float(value)))
    return int.from_bytes(sha256(repr(key).encode()).digest()[:4],"big")


def _identity(key,view):
    if len(key)==1 and str(key[0]) in view.order:
        return view.order.index(str(key[0]))
    return _slot(key) if key else 0


def _style(ink, view, key, *, line="none"):
    slot = _identity(key,view)
    return CurveStyle(ink.palette[slot%len(ink.palette)], ink.style.line_width*9,
                      line, view.symbols[slot%len(view.symbols)], ink.style.marker_size*12, 1.)


def series_style(ink,tile,series,style):
    if series.kind in ("band","ci"):
        return style
    from .campaign_view import decode
    _, view = decode(tile.experiment)
    key = tuple(json.loads(series.group))
    slot = _identity(key,view)
    if series.kind=="individual":
        if not series.reference:
            return replace(style,opacity=min(style.opacity,.4))
        slot = 1+int.from_bytes(sha256(series.key.encode()).digest()[:4],"big")
    return replace(style,color=ink.palette[slot%len(ink.palette)],
                   line=("solid","dash","dashdot","dot")[slot%4],
                   marker=view.symbols[slot%len(view.symbols)])


def units(data, view):
    return data.unit, view.horizontal, view.family == "table"


def _range(values, zero, signed):
    values = tuple(values)
    low, high = min(values, default=0.), max(values, default=1.)
    if zero:
        low, high = min(0.,low), max(0.,high)
    pad = (high-low)*.097 or abs(low)*.08 or 1.
    return (low-pad if low < 0 or signed else max(0.,low-pad), high+pad)


def _records(data, view, spec, en=False):
    cats, lines = coordinates(data.rows, view)
    categories, legends, cells = {}, {}, {}
    for r in data.rows:
        x = tuple(r.get(k) for k in cats)
        s = tuple(r.get(k) for k in lines)
        if (x,s) in cells:
            raise ValueError("Ambiguous groups" if en else "Agrupación ambigua")
        categories[x], legends[s], cells[x,s] = r,r,r
    order = lambda k:_sort(k,view.order)
    return cats, lines, dict(sorted(categories.items(), key=lambda p: order(p[0]))), sorted(legends,key=order), legends, cells


def _stats(data, view, spec, en=False):
    if view.family in ("stack","share"):
        *_, cells = _records(data, view, spec, en)
        for cat in dict.fromkeys(x for x,_ in cells):
            group = [cells.get((cat,(k,))) for k in spec.metrics]
            if any(not r for r in group) or len({r["n"] for r in group}) != 1:
                raise ValueError("Missing common component support" if en else "Componentes sin soporte común")
            if all(r["mean"] is not None for r in group):
                yield 1. if view.family == "share" else fsum(r["mean"] for r in group)
    elif view.family == "box":
        for row in data.rows:
            yield row["min"]
            yield row["max"]
    else:
        for row in data.rows:
            yield number(row,view)
            yield from limits(row,view)


def extent(tile, data, en=True):
    spec, view = question(tile)
    if view.family in ("time","cut","table"):
        return None
    values = (v for v in _stats(data,view,spec,en) if v is not None)
    low, high = _range(values, bool(spec.baseline) or view.family in ("bar","stack","share"), bool(spec.baseline))
    if view.values or view.totals or (view.counts and len({r["n"] for r in data.rows})>1):
        high += .15*(high-low)
    return low, high


def _names(rows, keys, view, en):
    labels = {key:tag(r,keys,view,en) for key,r in rows.items()}
    if not keys:
        return labels
    if len(set(labels.values())) != len(labels):
        raise ValueError("Use unique group names" if en else "Usa nombres distintos para cada grupo")
    return labels


def _stack_groups(categories, view, en):
    """Keep each condition contiguous, even when some policies have no result."""
    variants = {v: caption("variant", v, view, en) for _,v in categories}
    available = sum(str(v).startswith("available-") for v in variants)
    short = {}
    for key,label in variants.items():
        policy, _, seconds = str(key).partition("-")
        if not en:
            seconds = seconds.replace(".", ",")
        if key == "immediate":
            label = "I"
        elif policy == "available" and seconds:
            label = "G" if available == 1 else f"G {seconds} s"
        elif policy == "cycles" and seconds:
            label = seconds+" s"
        short[key] = label
    if len(set(short.values())) < len(short):
        short = variants
    labels = {}
    groups = {}
    for i, (condition, variant) in enumerate(categories):
        start = groups[condition][0] if condition in groups else i
        groups[condition] = (start, i+1, caption("condition", condition, view, en))
        labels[condition, variant] = short[variant]
    return labels, tuple(groups.values())


class Categories:
    def __init__(self, tile, data, rect, ink, control):
        self.tile, self.outer, self.ink = tile, rect, ink
        self.inner = QRectF(rect)
        self.spec, self.view = spec, v = question(tile)
        self.unit = data.unit
        self.data = data
        self.show_x, self.x_title = True, tile.panel.style.x_label
        self.timeline, self.traces = None, []
        self.table = v.family == "table"
        self.footer = 0.
        self.legend = Legend(self)
        self.line = ink.metrics.height()
        if self.table:
            return
        computed_limits = extent(tile, data, not ink.es)
        self.limits = tile.panel.style.y_range or computed_limits
        if tile.panel.style.y_range:
            low, high = self.limits
            if v.family in ("bar", "stack", "share") and not low <= 0 <= high:
                raise ValueError(ink.tr("Las barras necesitan un eje que incluya el cero.",
                                        "Bar charts need an axis that includes zero."))
            if any(value is not None and not low <= value <= high for value in _stats(data,v,spec,not ink.es)):
                warn(ink.tr("Hay valores o intervalos fuera de los límites Y.",
                            "Some values or intervals are outside the Y range."))
        self.display = _display_unit(self.unit,tile,ink)
        cats, lines, categories, self.keys, legends, self.cells = _records(data, v, spec, not ink.es)
        self.labels = _names(categories, cats, v, not ink.es)
        self.names = _names(legends, lines, v, not ink.es)
        self.samples = defaultdict(list)
        if v.family == "box":
            for i, sample in enumerate(data.samples):
                if i%2048 == 0:
                    control.checkpoint(stage="plot")
                if sample["value"] is not None:
                    self.samples[sample["group"]].append(sample["value"])
        self.stack = v.family in ("stack","share")
        self.slots = 1 if self.stack else len(self.keys)
        self.h = v.horizontal
        self.conditions = ()
        if self.stack and not self.h and cats == ("condition","variant"):
            self.labels, self.conditions = _stack_groups(categories, v, not ink.es)
        if tile.legend != "none" and lines and tile.panel.style.legend:
            kind = "bar" if self.stack or v.family == "bar" else "point"
            self.legend.entries = [(self.names[s], _style(ink,v,s), kind) for s in self.keys]
        self.axis = tile.panel.style.y_label or ("" if v.family == "box" else STATS[v.statistic][not ink.es])
        if v.family == "dot" and v.uncertainty != "none":
            def num(x):
                return f"{x:g}".replace(".",",") if ink.es else f"{x:g}"
            self.axis += " · " + (f"{ink.tr('IC','CI')} {num(spec.confidence*100)} %" if v.uncertainty=="ci"
                                   else f"P{num(spec.percentiles[0])}–P{num(spec.percentiles[-1])}" if v.uncertainty=="band"
                                   else ERRORS[v.uncertainty][not ink.es])
        if self.display and tile.panel.style.show_unit:
            self.axis = (self.axis+" ("+self.display+")") if self.axis else self.display
        self.ns = {r["n"] for r in data.rows}
        if v.counts and len(self.ns) == 1:
            self.axis += " · n = "+str(next(iter(self.ns)))
        if spec.baseline and not tile.panel.style.y_label:
            self.axis = "Δ "+self.axis
        self.bands = len(self.labels)
        self.tick_labels = []

    def fail(self):
        raise ValueError(self.ink.tr("Falta espacio. Amplía el panel, acorta los rótulos o separa grupos en paneles.",
                                     "Increase panel size, shorten labels or split groups across panels."))

    def geometry(self, shared):
        if self.table:
            return
        box, f, line = self.inner, self.ink.metrics, self.line
        legend = self.legend
        # A paired comparison can omit its own baseline. Reuse an earlier
        # legend only if it explains every visible policy with identical ink.
        keys = {("categorical", self.unit, entry) for entry in legend.entries}
        if not self.ink.style.shared_legend or not keys.issubset(shared):
            shared.update(keys)
            legend.reserve()
            if legend.side == "top":
                box.setTop(box.top()+legend.height)
            elif legend.side == "right":
                box.setRight(box.right()-legend.width)
            elif legend.side == "bottom":
                box.setBottom(box.bottom()-legend.height)
        axis_size = box.width() if self.h else box.height()
        self.ticks = _ordinate(self.limits,min(self.ink.style.ticks,max(2,int(axis_size/(line*2)))),
                               self.unit,self.tile.panel,self.display,self.ink.es)
        width = max((f.horizontalAdvance(t) for _,t in self.ticks),default=line)
        if self.h:
            self.tick_labels = [wrap(t,f,box.width()*.22) for t in self.labels.values()]
            left = max((f.horizontalAdvance(t) for group in self.tick_labels for t in group),default=line)
            box.adjust(max(left+line*.55,width*.6),line*.15,-width*.6,-2.36*line)
        else:
            self.top_axis = bool(self.axis and (self.axis == self.display or f.horizontalAdvance(self.axis) > box.height()-line*4 or
                                                 self.tile.y_group and f.horizontalAdvance(self.axis) <= box.width()*.7))
            box.adjust(width+line*(1.63 if self.axis and not self.top_axis else .55),
                       line*(1.32 if self.top_axis else .65),-line*.12,0)
            available = box.width()/self.bands-line*.2
            self.tick_labels = [wrap(t,f,available) for t in self.labels.values()]
            lines = max(map(len,self.tick_labels))
            self.groups = [(lo,hi,wrap(name,f,box.width()*(hi-lo)/self.bands-line*.2))
                           for lo,hi,name in self.conditions]
            self.label_rows = lines = lines+max((len(g) for _,_,g in self.groups), default=0)
            box.setBottom(box.bottom()-line*(lines+.45+int(bool(self.x_title))))
            if self.view.values or self.view.totals:
                box.setTop(box.top()+line*.62)

    def check(self):
        if self.table:
            return
        box, f, line = self.inner, self.ink.metrics, self.line
        axis = box.width() if self.h else box.height()
        stride = (box.height() if self.h else box.width())/self.bands
        self.pitch = stride*(1.-self.view.spacing)/self.slots
        if (axis < line*1.6 or f.horizontalAdvance(self.axis) > (box.width() if not self.h and self.top_axis else axis) or
                self.pitch < self.ink.style.marker_size*(11 if self.view.family=="dot" else 7)):
            self.fail()
        if self.h:
            if any(len(group)*line > stride for group in self.tick_labels):
                self.fail()
        elif any(f.horizontalAdvance(t)>stride*.98 for g in self.tick_labels for t in g):
            self.fail()
        elif any(f.horizontalAdvance(t)>stride*(hi-lo)*.98 for lo,hi,g in self.groups for t in g):
            self.fail()
        if self.view.counts and len(self.ns)>1 and self.pitch < line and self.h:
            self.fail()

    def pos(self,v):
        b = self.inner
        return (b.left()+pixels(v,self.limits,b.width()) if self.h
                else b.bottom()-pixels(v,self.limits,b.height()))

    def draw(self,p,control):
        if self.table:
            self.draw_table(p)
            return
        b, ink, line, v = self.inner,self.ink,self.line,self.view
        self.legend.draw(p)
        stride = (b.height() if self.h else b.width())/self.bands
        for i,group in enumerate(self.tick_labels):
            centre = (b.top() if self.h else b.left())+(i+.5)*stride
            if i%2 and not self.conditions:
                p.fillRect(QRectF(b.left(),centre-stride/2,b.width(),stride) if self.h else
                           QRectF(centre-stride/2,b.top(),stride,b.height()),
                           QColor("#15273a" if ink.style.dark else "#f2f6f9"))
            for j,text in enumerate(group):
                if self.h:
                    ink.label(p,b.left()-.39*line,centre+(j+.5-len(group)*.5)*line,text,anchor=1)
                else:
                    ink.label(p,centre,b.bottom()+(.8+j)*line,text)
        if self.conditions:
            start = max(map(len,self.tick_labels))
            for idx,(lo,hi,group) in enumerate(self.groups):
                if idx%2:
                    p.fillRect(QRectF(b.left()+lo*stride,b.top(),(hi-lo)*stride,b.height()),
                               QColor("#15273a" if ink.style.dark else "#f2f6f9"))
                for j,text in enumerate(group):
                    ink.label(p,b.left()+(lo+hi)*stride*.5,b.bottom()+(.8+start+j)*line,text)
        if not self.h and self.x_title:
            ink.label(p,b.center().x(),b.bottom()+(self.label_rows+.85)*line,self.x_title)
        if self.h:
            ink.label(p,b.center().x(),b.bottom()+line*1.84,self.axis)
        elif self.top_axis:
            ink.label(p,b.left(),b.top()-line*.74,self.axis,anchor=0.)
        elif self.axis:
            p.save()
            p.translate(self.outer.left()+line*.5,b.center().y())
            p.rotate(-90.)
            ink.label(p,0.,0.,self.axis)
            p.restore()
        for value,text in self.ticks:
            a = self.pos(value)
            if self.tile.panel.style.grid:
                p.setPen(QPen(ink.grid,4))
                p.drawLine(QPointF(a,b.top()),QPointF(a,b.bottom())) if self.h else p.drawLine(
                    QPointF(b.left(),a),QPointF(b.right(),a))
            if self.h:
                ink.label(p,a,b.bottom()+.77*line,text,ink.rule)
            else:
                ink.label(p,b.left()-line*.22,a,text,ink.rule,anchor=1.)
        p.setPen(QPen(ink.rule,6))
        p.drawLine(b.topLeft(),b.bottomLeft())
        p.drawLine(b.bottomLeft(),b.bottomRight())
        if self.limits[0] <= 0 <= self.limits[1] and self.spec.baseline:
            at = self.pos(0.)
            p.setPen(QPen(ink.rule,10,Qt.DashLine))
            p.drawLine(QPointF(at,b.top()),QPointF(at,b.bottom())) if self.h else p.drawLine(
                QPointF(b.left(),at),QPointF(b.right(),at))
        notes = guides(p,self)
        occupied = Obstacles(b,line) if notes else None
        p.save()
        try:
            p.setClipRect(b.adjusted(-2,-2,2,2))
            self.marks(p,control,stride,occupied)
        finally:
            p.restore()
        callouts(p,self,notes,occupied)

    def fmt(self,value):
        if value is None:
            return "—"
        if isinstance(value,str):
            return value
        shown = value*(100 if self.display=="%" else 1)
        if self.unit=="s":
            shown /= {"s":1,"min":60,"h":3600,"ms":.001}[self.display]
        digits = self.tile.panel.style.decimals
        text = f"{shown:.{digits}f}"
        if value and not float(text):
            text = f"{shown:.2g}"
        return text.replace(".",",") if self.ink.es else text

    def marks(self,p,control,stride,occupied):
        b, v, ink, line = self.inner,self.view,self.ink,self.line
        for i,cat in enumerate(self.labels):
            control.checkpoint(i,len(self.labels),"plot")
            middle = (b.top() if self.h else b.left()) + stride*(i+.5)
            total = 0.
            if self.stack:
                members = [self.cells.get((cat,k)) for k in self.keys]
                if any(not r or r["mean"] is None for r in members):
                    ink.label(p,middle,b.center().y(),"—")
                    continue
                total = fsum(r["mean"] for r in members)
                if v.family=="share" and total==0:
                    ink.label(p,middle,b.center().y(),"—")
                    continue
            base = 0.
            for j,k in enumerate(self.keys):
                a = middle if self.stack else middle+(j+.5-self.slots/2)*self.pitch
                r = self.cells.get((cat,k))
                if not r or number(r,v) is None:
                    ink.label(p,b.center().x() if self.h else a,a if self.h else b.center().y(),"—",ink.rule)
                    continue
                mark = _style(ink,v,k or cat)
                color = QColor(mark.color)
                value = number(r,v)
                pos = self.pos(value)
                if v.family == "box":
                    self.box(p,r,a,mark,color)
                    pos = self.pos(r["max"])
                    value = r["median"]
                elif v.family == "dot":
                    lo,hi = limits(r,v)
                    def point(z,offset=0):
                        return QPointF(z,a+offset) if self.h else QPointF(a+offset,z)
                    if lo is not None and hi is not None:
                        p.setPen(QPen(color,mark.width))
                        p.drawLine(point(self.pos(lo)),point(self.pos(hi)))
                        for end in (lo,hi):
                            cap = min(self.pitch*.29,mark.size*.68)
                            p.drawLine(point(self.pos(end),-cap),point(self.pos(end),cap))
                    else:
                        mark = replace(mark,marker="ring") if v.uncertainty!="none" else mark
                    ink.marker(p,point(pos).x(),point(pos).y(),mark)
                    if hi is not None:
                        pos = self.pos(hi)
                else:
                    if v.family=="share":
                        value /= total
                    pos = self.pos(base+value)
                    width = self.pitch*.81
                    face = QRectF(a-width/2,min(pos,self.pos(base)),width,abs(self.pos(base)-pos))
                    p.fillRect(face,color)
                    p.setPen(QPen(ink.paper,3))
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(face)
                    if self.stack:
                        if v.values:
                            if face.height() < line or ink.metrics.horizontalAdvance(self.fmt(value))>width:
                                self.fail()
                            ink.label(p,a,face.center().y(),self.fmt(value),ink.paper)
                        base += value
                        if j < len(self.keys)-1:
                            continue
                        value = base
                if occupied:
                    occupied.items.append(QRectF((pos if self.h else a)-line*.4,
                                                 (a if self.h else pos)-line*.4,line*.8,line*.8))
                text = []
                if v.totals if self.stack else v.values:
                    text.append(self.fmt(value))
                if v.counts and len(self.ns)>1:
                    text.append(f"n={r['n']}")
                if text:
                    label = " · ".join(text)
                    w = ink.metrics.horizontalAdvance(label)
                    if self.h:
                        if self.pitch < line or pos+w+line*.5>b.right():
                            self.fail()
                        ink.label(p,pos+line*.4,a,label,anchor=0)
                    else:
                        if w>self.pitch or pos-line*1.25<b.top():
                            self.fail()
                        ink.label(p,a,pos-line*.72,label)

    def box(self,p,r,x,mark,color):
        ink, pos = self.ink,self.pos
        w = min(self.pitch*.72,self.line*2.35)
        p.setPen(QPen(color,mark.width*.8))
        for end,q in (("whisker_low","q1"),("whisker_high","q3")):
            y = pos(r[end])
            p.drawLine(QPointF(x-w*.27,y),QPointF(x+w*.27,y))
            p.drawLine(QPointF(x,y),QPointF(x,pos(r[q])))
        fill = QColor(color)
        fill.setAlphaF(ink.style.alpha)
        rect = QRectF(x-w/2,pos(r["q3"]),w,pos(r["q1"])-pos(r["q3"]))
        p.fillRect(rect,fill)
        p.setBrush(Qt.NoBrush)
        p.drawRect(rect)
        for i,val in enumerate(self.samples[r["group"]]):
            out = not r["whisker_low"] <= val <= r["whisker_high"]
            if out or self.view.individuals:
                offset = 0. if out else ((i*.61803398875)%1-.5)*w*.85
                ink.marker(p,x+offset,pos(val),replace(mark,marker="ring" if out else "circle",
                           size=mark.size*(.58 if out else .33),width=5,opacity=1 if out else .37))
        p.setPen(QPen(color,mark.width*1.6))
        p.drawLine(QPointF(x-w/2,pos(r["median"])),QPointF(x+w/2,pos(r["median"])))
        if self.view.means:
            ink.marker(p,x,pos(r["mean"]),replace(mark,size=mark.size*.77))

    def draw_table(self,p):
        ink, b, line = self.ink,self.inner,self.line
        v, rows = self.view,self.data.rows
        if (len(rows)+1)*line*1.18>b.height():
            self.fail()
        if self.tile.annotations:
            raise ValueError(ink.tr("Usa el título para anotar una tabla.", "Annotate tables via their title."))
        keys = tuple(k for k in ("condition","variant","interval","object","time","c","p","alpha","metric",
                                   "seed","policy","scenario","execution","source") if len({r.get(k) for r in rows})>1)
        names = {"ci_low":("IC inf.","CI low"), "ci_high":("IC sup.","CI high"), "unit":("Unidad","Unit")}
        self.display, self.unit = "", ""
        def cell(r,k):
            if k not in r:
                raise ValueError(ink.tr("Columna desconocida ", "Unknown column ")+k)
            val = r[k]
            if isinstance(val,(tuple,list)):
                return " / ".join(self.fmt(x) for x in val)
            return self.fmt(val) if isinstance(val,float) else str(val) if val is not None else "—"
        header = [ink.tr("Grupo","Group"),ink.tr("Unidad","Unit")]+[
            ink.tr(*names.get(k, STATS.get(k,(k,k)))) if k not in ("n","std","se") else
            {"n":"n","std":ink.tr("DT","SD"),"se":ink.tr("EE","SE")}[k] for k in v.columns]
        rows = sorted(rows,key=lambda row:_sort(tuple(row[k] for k in keys),v.order))
        grid = [header]+[[tag(r,keys or ("metric",),v,not ink.es),r["unit"]]+[cell(r,k) for k in v.columns] for r in rows]
        widths = [max(ink.metrics.horizontalAdvance(t) for t in col)+line*.65 for col in zip(*grid)]
        if sum(widths)>b.width() or len(grid)*line*1.18>b.height():
            self.fail()
        widths[0]+=b.width()-sum(widths)
        pitch = min(b.height()/len(grid),line*1.57)
        for i,row in enumerate(grid):
            if i%2==0:
                p.fillRect(QRectF(b.left(),b.top()+i*pitch,b.width(),pitch),ink.grid if not i else
                           QColor("#15273a" if ink.style.dark else "#f2f6f9"))
            x=b.left()
            for j,(t,w) in enumerate(zip(row,widths)):
                ink.label(p,x+(w-.27*line if j else .27*line), b.top()+pitch*(i+.5),t,anchor=1 if j else 0)
                x+=w


def create(tile,data,rect,ink,control):
    spec, view = question(tile)
    if view.family not in ("time","cut"):
        return Categories(tile,data,rect,ink,control)
    if view.family == "cut":
        from .figure_models import Annotation
        notes = list(tile.annotations)
        for c in sorted({r["original_c"] for r in data.rows if r.get("original_c") is not None}):
            distance = f"{c:g}".replace(".",",") if ink.es else f"{c:g}"
            notes.append(Annotation("vertical",c,text=ink.tr("Referencia","Reference")+f" · {distance} m"))
        tile = replace(tile,annotations=tuple(notes),relative=False,time_format="s")
    plot = Plot(tile,data,rect,ink,control)
    if view.family == "cut":
        plot.x_title = tile.panel.style.x_label or ink.tr("Corte c (m)","Cutoff c (m)")
    return plot
