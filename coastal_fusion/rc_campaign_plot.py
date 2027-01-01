"""Responsive campaign facets. All inspection uses original observations.

A chart can have several export panels. Categorical panels sharing an
abscissa are grouped for inspection. Curve panels share both transforms.
The cursor paints over a cached, device-scale drawing, never over a layout.
"""
from bisect import bisect_left,bisect_right
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, isfinite, inf
import json

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from .campaign_view import LABELS, limits, question
from .rc_campaign_data import PALETTE, stamp
from .rc_common import bi
from .study_axes import ticks

Qt = C.Qt
Point, Rect = C.QPointF,C.QRectF
_MUTED = "#a3b8c9"
_FG = "#dfebf7"
_GRID = "#20384b"
_INK = "#0c1926"
_PENS = (Qt.SolidLine,Qt.DashLine,Qt.DashDotLine,Qt.DotLine)
_COMPONENTS = ("#53b9e9","#ffbd60","#d695ed")


def tint(color,alpha=255):
    c = G.QColor(color)
    c.setAlpha(alpha)
    return c


def _text(painter,rect,text,color=_MUTED,align=Qt.AlignCenter):
    painter.setPen(tint(color))
    painter.drawText(rect,align,str(text))


def _line(painter,a,b,color,width=1,style=Qt.SolidLine):
    painter.setPen(G.QPen(tint(color),width,style))
    painter.drawLine(Point(*a),Point(*b))


def _runs(series, x, y, window=None):
    """Retain first/last and extrema per column, closing runs at every gap."""
    block,buffer = [],[]
    column = None
    def flush():
        if len(buffer)>4:
            ids = {0,len(buffer)-1}
            for k in range(1,len(buffer[0])):
                ids.add(min(range(len(buffer)),key=lambda i:buffer[i][k]))
                ids.add(max(range(len(buffer)),key=lambda i:buffer[i][k]))
            block.extend(buffer[i] for i in sorted(ids))
        else:
            block.extend(buffer)
        buffer.clear()
    arrays = (series.low,series.high) if series.low else (series.y,)
    a = max(0,bisect_left(series.x,window[0])-1) if window else 0
    b = min(len(series.x),bisect_right(series.x,window[1])+1) if window else len(series.x)
    for i in range(a,b):
        time = series.x[i]
        values = [array[i] for array in arrays]
        if any(v is None or not isfinite(v) for v in values):
            flush()
            if block:
                yield block
                block = []
            continue
        sx = x(time)
        if int(sx)!=column:
            flush()
            column = int(sx)
        buffer.append((sx,*(y(v) for v in values)))
    flush()
    if block:
        yield block


@dataclass(frozen=True)
class Facet:
    title: str
    tables: tuple
    # Export separates conditions for boxes/stacks. In the interactive
    # inspector they are adjacent categories in one shared plotting area.


class Context:
    def __init__(self,document,draft,catalogue):
        self.document,self.draft = document,draft
        self.lang = document.figure.language
        self.spec,self.view = question(document.figure.tiles[0])
        self.window = document.figure.tiles[0].window
        self.domain = self.window
        self.pinned = (None,"")
        self.labels = catalogue.items
        self.variants = [k for k in self.labels["variant"] if k in draft.selections["variant"] and
                         (self.spec.baseline is None or k!=self.spec.baseline)]
        self.order = list(self.labels["variant"])
        self.conditions = list(draft.selections["condition"])
        # A paired sensitivity panel already represents one condition.
        # Keep each cutoff as a distinct row in the interactive chart too.
        self.cut_axis = self.view.category=="c" and self.view.family=="dot"
        self.categories = self.spec.cutoffs if self.cut_axis else self.conditions
        aliases = dict(self.view.aliases)
        self.category_labels = ({x:aliases.get(str(x),f"{x:g} m") for x in self.categories}
                                if self.cut_axis else self.labels["condition"])
        self.series = {}
        self.legend,self.hidden,self.stars = {},set(),set()
        self.family = self.view.family
        self.format = document.figure.tiles[0].time_format
        self.unit = "%" if document.data[0].unit=="fraction" else document.data[0].unit
        if self.unit=="count":
            self.unit = bi("recuento","count")
        self.factor = 100 if self.unit=="%" else 1
        self.title = document.figure.title or document.figure.tiles[0].title
        if self.view.uncertainty!="none":
            self.title += "  ·  "+{
                "ci":bi("IC del 95 %","95% CI"),"std":bi("Desviación típica","Standard deviation"),
                "band":"P10–P90"}[self.view.uncertainty]
        self.curves = self.family in ("time","cut")
        self.horizontal = self.view.horizontal or (self.family=="dot" and len(self.conditions)==1)
        self.facets = []
        self.rows,self.outliers = {},defaultdict(list)
        self.smallest = inf
        self.expected = len(draft.selections["seed"])
        self.missing = 0
        low,high = inf,-inf
        ranges = {}
        def add(value):
            nonlocal low, high
            if value is not None and isfinite(value):
                low,high = min(low,value),max(high,value)
        grouped = defaultdict(list)
        for t,d in zip(document.figure.tiles,document.data,strict=True):
            low,high = ranges.get(t.y_group,(inf,-inf))
            if self.family=="stack":
                grouped[d.rows[0]["scenario"]].append(d)
            else:
                self.facets.append(Facet(t.title,(d,)))
            policies = {r["variant"] for r in d.rows}
            rows = {}
            totals = defaultdict(float)
            self.missing += len(d.result.excluded)
            for r in d.rows:
                self.smallest = min(self.smallest,r["n"])
                rows[r["c" if self.cut_axis else "condition"],r["variant"],r["metric"]] = r
                if self.family=="stack":
                    if r["mean"] is not None:
                        totals[(r["condition"],r["variant"])] += r["mean"]
                elif self.family=="box":
                    add(r["min"])
                    add(r["max"])
                elif not self.curves:
                    add(r["mean"])
                    for bound in limits(r,self.view):
                        add(bound)
            self.rows[id(d)] = rows
            for total in totals.values():
                add(total)
            if self.family=="box":
                groups = {r["group"]:r for r in d.rows if r["outliers"]}
                if groups:
                    for sample in d.samples:
                        row = groups.get(sample["group"])
                        v = sample["value"]
                        if row is not None and v is not None and not row["whisker_low"]<=v<=row["whisker_high"]:
                            self.outliers[id(row)].append((sample["seed"],v))
            for s in d.series:
                key = next(iter(policies)) if len(policies)==1 else next(
                    (v for v in json.loads(s.group) if v in policies),None)
                name = self.labels["variant"].get(key,s.label)
                ident = key
                if s.kind=="individual":
                    ident = (key,s.label)
                    name = s.label if len(policies)>1 else name+" · "+s.label
                self.series[id(s)] = (ident,key)
                self.legend[ident] = name
                for array in (s.y,s.low,s.high):
                    for value in array:
                        add(value)
            ranges[t.y_group] = (low,high)
        for scenario,tables in grouped.items():
            self.facets.append(Facet(self.title if len(grouped)==1 else self.labels["scenario"][scenario],tuple(tables)))
        if self.family=="stack":
            self.legend = {k:LABELS[k][self.lang=="en"] for k in self.spec.metrics}
        elif not self.curves:
            self.legend = {k:self.labels["variant"][k] for k in self.variants}
        self.legend = dict(sorted(self.legend.items(),key=lambda item:self.slot(item[0])))
        self.empty = all(lo>hi for lo,hi in ranges.values())
        self.bounds = {id(d):self._range(*ranges[t.y_group]) for t,d in
                       zip(document.figure.tiles,document.data,strict=True)}

    def _range(self,low,high):
        if low>high:
            low,high = 0.,1.
        if self.spec.baseline or self.family=="stack":
            low,high = min(low,0.),max(high,0.)
        pad = (high-low)*.09 or abs(high)*.1 or 1.
        if self.family=="stack":
            pad = max(pad,(high-low)*.17)
        floor = max(0.,low-pad) if low>=0 and not self.spec.baseline else low-pad
        if self.unit=="%" and 0<=low<=high<=1:
            return floor,min(1.,high+pad)
        return floor,high+pad

    def slot(self,key):
        if self.family=="stack":
            return list(self.labels["component"]).index(key)
        if isinstance(key,tuple):
            key = key[0]
        return self.order.index(key) if key in self.order else 0

    def color(self,key):
        colors = _COMPONENTS if self.family=="stack" else PALETTE
        return colors[self.slot(key)%len(colors)]

    def number(self,value,sign=False):
        if value is None:
            return "—"
        v = value*self.factor
        if round(v,2)==0:
            v = 0.
        text = f"{v:+.2f}" if sign else f"{v:.2f}"
        return text.replace(".",",") if self.lang=="es" else text

    def population(self):
        if self.empty:
            return bi("Sin datos válidos","No valid data")
        if self.spec.weighting=="execution":
            return bi("Una observación por ejecución","One observation per run")
        if self.spec.baseline:
            msg = bi("Evaluada menos referencia · negativo indica menor GOSPA · pares válidos",
                     "Evaluated minus reference · negative means lower GOSPA · valid pairs")
        elif self.family=="time":
            a,b = (stamp(x,self.format,self.lang) for x in self.window)
            msg = f"{a} – {b}    ·    "+bi("Semillas por instante","Seeds per instant")
        elif self.family=="box":
            msg = bi("Medias por semilla · línea central de mediana","Seed means · median centre line")
        elif self.draft.kind=="availability":
            msg = bi("Porcentaje de publicaciones con dato por semilla","Publications with data per seed (%)")
        else:
            msg = bi("Media entre semillas","Mean across seeds")
        if self.smallest<self.expected:
            msg += bi(f"    ·    mínimo {self.smallest} de {self.expected}",f"    ·    minimum {self.smallest} of {self.expected}")
        else:
            msg += f"    ·    {self.expected}"
            if self.family!="time" and not self.spec.baseline:
                msg += " "+(bi("semilla","seed") if self.expected==1 else bi("semillas","seeds"))
        if self.missing:
            msg += f"    ·    {self.missing} "+(bi("exclusión","exclusion") if self.missing==1 else bi("exclusiones","exclusions"))
        return msg


class Chart(W.QWidget):
    inspect = C.Signal(str)
    hover = C.Signal(object)
    activate = C.Signal()

    def __init__(self,context,facet):
        super().__init__()
        self.ctx,self.facet = context,facet
        self.bounds = context.bounds[id(facet.tables[0])]
        self.setMouseTracking(True)
        self.layer,self.cursor = None,None
        self.anchor = None
        self.dragging = False
        self.readout = (None,"")
        self.linked = (self,)
        self.area = Rect()
        self.hits = []
        minimum = self.fontMetrics().height()+8
        rows = len(context.variants)*len(context.categories) if context.horizontal else 0
        self.setMinimumSize(250,max(193,rows*minimum+76))
        self.setSizePolicy(W.QSizePolicy.Expanding,W.QSizePolicy.Expanding)

    def invalidate(self):
        self.layer = None
        self.update()

    def resizeEvent(self,e):
        self.layer = None
        super().resizeEvent(e)

    def mousePressEvent(self,e):
        self.activate.emit()
        if self.ctx.curves and e.button()==Qt.LeftButton and self.area.contains(e.position()):
            self.anchor = (e.position().x(),self.ctx.window)
            self.dragging = False

    def mouseReleaseEvent(self,event):
        if self.anchor is not None and event.button()==Qt.LeftButton:
            self.anchor = None
            self.unsetCursor()
            if not self.dragging and self.area.contains(event.position()):
                self.mouseMoveEvent(event)
                for chart in self.linked:
                    chart.ctx.pinned = self.readout
            self.dragging = False

    def _frame(self,left,span):
        low,high = self.ctx.domain
        span = min(span,high-low)
        left = max(low,min(left,high-span))
        if left+span<=left:
            return
        for chart in self.linked:
            chart.ctx.window = (left,left+span)
            chart.invalidate()

    def mouseDoubleClickEvent(self,event):
        if self.ctx.curves and event.button()==Qt.LeftButton:
            self.anchor = None
            self.unsetCursor()
            start,end = self.ctx.domain
            self._frame(start,end-start)
            self.leaveEvent(event)

    def wheelEvent(self,event):
        ticks = event.angleDelta().y()
        if not self.ctx.curves or not self.area.contains(event.position()) or not ticks:
            event.ignore()
            return
        left,right = self.ctx.window
        frac = (event.position().x()-self.area.left())/self.area.width()
        span = (right-left)*(.8 if ticks>0 else 1.25)
        self._frame(left+(right-left-span)*frac,span)
        self.mouseMoveEvent(event)
        event.accept()

    def leaveEvent(self,event):
        self.hover.emit(self.ctx.pinned[0])
        self.inspect.emit(self.ctx.pinned[1])

    def mouseMoveEvent(self,event):
        pt = event.position()
        c = self.ctx
        if self.anchor is not None:
            x,(left,right) = self.anchor
            if self.dragging or abs(x-pt.x())>=W.QApplication.startDragDistance():
                self.dragging = True
                self.setCursor(Qt.ClosedHandCursor)
                self._frame(left+(x-pt.x())*(right-left)/self.area.width(),right-left)
                self.leaveEvent(event)
                return
        if not self.area.contains(pt):
            self.leaveEvent(event)
            return
        if not c.curves:
            if self.hits:
                x,y,text = min(self.hits,key=lambda h:(h[0]-pt.x())**2+(h[1]-pt.y())**2)
                self.inspect.emit(text if abs(x-pt.x())<36 or c.horizontal and abs(y-pt.y())<16 else "")
            return
        left,right = c.window
        scale = (right-left)/self.area.width()
        target = left+(pt.x()-self.area.left())*scale
        best = None
        for s in self.facet.tables[0].series:
            key,_ = c.series[id(s)]
            if key in c.hidden or s.low:
                continue
            j = bisect_left(s.x,target)
            nearest = min((abs(s.x[i]-target) for i in (j-1,j) if 0<=i<len(s.x)),default=inf)
            for i in (j-1,j):
                if i<0 or i>=len(s.x) or s.y[i] is None:
                    continue
                gap = abs(s.x[i]-target)
                # Never substitute a neighbouring publication for a gap.
                if gap>min(nearest,8*scale):
                    continue
                distance = (gap/scale)**2+(pt.y()-self._y(s.y[i]))**2
                rank = (distance,key not in c.stars,gap)
                if best is None or rank<best[0]:
                    best = (rank,s,i,key)
        value = bi("Sin muestra cercana","No nearby sample")
        if best:
            _,s,i,key = best
            target = s.x[i]
            value = c.legend[key]+"    ·    "+c.number(s.y[i])+" "+c.unit
            if s.kind!="individual":
                n = int(s.details[i].split("=")[1].split("/")[0])
                if n<c.expected:
                    value += f"    ·    n = {n}/{c.expected}"
        mark = stamp(target,c.format,c.lang) if c.family=="time" else "c = "+c.number(target)+" m"
        self.readout = target,f"{mark}    ·    {self.facet.title}    ·    {value}"
        self.hover.emit(target)
        self.inspect.emit(self.readout[1])

    def _x(self,t):
        l,r = self.ctx.window
        return self.area.left()+(t-l)/(r-l)*self.area.width()

    def _y(self,v):
        b,t = self.bounds
        return self.area.bottom()-(v-b)/(t-b)*self.area.height()

    def _horizontal(self,v):
        b,t = self.bounds
        return self.area.left()+(v-b)/(t-b)*self.area.width()

    def paintEvent(self,event):
        scale = self.devicePixelRatioF()
        if self.layer is None or self.layer.devicePixelRatioF()!=scale:
            self.layer = G.QPixmap(self.size()*scale)
            self.layer.setDevicePixelRatio(scale)
            self.layer.fill(tint(_INK))
            layer = G.QPainter(self.layer)
            try:
                self._draw(layer)
            finally:
                layer.end()
        p = G.QPainter(self)
        p.drawPixmap(0,0,self.layer)
        if self.cursor is not None and self.ctx.curves and self.ctx.window[0]<=self.cursor<=self.ctx.window[1]:
            x = self._x(self.cursor)
            _line(p,(x,self.area.top()),(x,self.area.bottom()),"#e5edf5",1,Qt.DashLine)
        p.end()

    def _draw(self,p):
        c = self.ctx
        self.hits = []
        fm = self.fontMetrics()
        h = fm.height()
        sp = c.lang=="es"
        values = list(ticks(*self.bounds,max(3,self.width()//96 if c.horizontal else self.height()//55),
                            sp,unit=c.unit))
        axes = {(peer.bounds,peer.ctx.unit,max(3,peer.height()//55)) for peer in self.linked}
        left = max(55,14+max((fm.horizontalAdvance(v) for bounds,unit,count in axes
                             for _,v in ticks(*bounds,count,sp,unit=unit)),default=0))
        right = 31
        if c.horizontal:
            names = c.category_labels if c.cut_axis or len(c.categories)>1 else c.legend
            left = min(self.width()*.4,26+max((fm.horizontalAdvance(v) for v in names.values()),default=0))
            right = min(165,self.width()*.26) if not c.spec.baseline else 38
        top = h+10
        # Grid layouts distribute integer remainder pixels unevenly. Leave those
        # pixels in the right/bottom margin instead of stretching linked axes.
        w = min((peer.width() for peer in getattr(self,"peers",()) if peer.isVisible()),default=self.width())
        height = min((peer.height() for peer in getattr(self,"peers",()) if peer.isVisible()),default=self.height())
        a = self.area = Rect(left,top,max(1,w-left-right),max(1,height-top-2*h-18))
        if not c.horizontal:
            _text(p,Rect(0,1,left-6,h+4),c.unit,_FG,Qt.AlignRight|Qt.AlignVCenter)
        for val,label in values:
            if c.horizontal:
                x = self._horizontal(val)
                if c.draft.grid or not val:
                    _line(p,(x,a.top()),(x,a.bottom()),_GRID if val else "#8497aa")
                _text(p,Rect(x-40,a.bottom()+3,80,h),label)
            else:
                y = self._y(val)
                if c.draft.grid:
                    _line(p,(a.left(),y),(a.right(),y),_GRID)
                _text(p,Rect(0,y-h*.5,left-8,h),label,_MUTED,Qt.AlignRight|Qt.AlignVCenter)
        if c.curves:
            clock = c.format!="s" and c.family=="time"
            for t,label in ticks(*c.window,max(2,int(a.width()/88)),sp,clock=clock):
                x = self._x(t)
                if c.draft.grid:
                    _line(p,(x,a.top()),(x,a.bottom()),_GRID)
                _text(p,Rect(x-48,a.bottom()+3,96,h),label)
            caption = bi("Tiempo","Time")+" ("+("mm:ss" if clock else "s")+")" if c.family=="time" else bi("Corte c (m)","Cutoff c (m)")
            _text(p,Rect(left,self.height()-h-6,a.width(),h),caption)
            if c.family=="cut":
                for original in {r["original_c"] for r in self.facet.tables[0].rows}:
                    x = self._x(original)
                    if not a.left()<=x<=a.right():
                        continue
                    _line(p,(x,a.top()),(x,a.bottom()),"#7399ac",1.3,Qt.DashLine)
                    label = x+6 if x+126<a.right() else x-126
                    _text(p,Rect(label,a.top(),120,h),bi("Corte original","Original cutoff"),
                          _MUTED,Qt.AlignLeft|Qt.AlignVCenter)
            self._curves(p)
        elif c.horizontal:
            self._dots(p)
        else:
            self._categories(p)
        if c.empty:
            _text(p,a,bi("Sin datos válidos","No valid data"),_FG)

    def _curves(self,p):
        c = self.ctx
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setClipRect(self.area.adjusted(-4,-4,4,4))
        def key(s):
            return c.series[id(s)][0]
        for s in sorted(self.facet.tables[0].series,key=lambda s:(not s.low,key(s) in c.stars,s.kind!="individual")):
            name = key(s)
            if name in c.hidden:
                continue
            strong = name in c.stars
            dim = c.stars and not strong
            color = c.color(name)
            pen = G.QPen(tint(color,65 if dim or s.kind=="individual" and not strong else 255),
                         3 if strong else 1 if s.kind=="individual" else 1.8,_PENS[c.slot(name)%4])
            for block in _runs(s,self._x,self._y,c.window):
                if s.low:
                    p.setPen(Qt.NoPen)
                    p.setBrush(tint(color,25 if dim else 52))
                    p.drawPolygon(G.QPolygonF([Point(x,l) for x,l,u in block]+[Point(x,u) for x,l,u in reversed(block)]))
                    continue
                p.setBrush(Qt.NoBrush)
                p.setPen(pen)
                p.drawPolyline(G.QPolygonF([Point(x,y) for x,y in block]))
                if len(block)==1 or c.family=="cut" or c.draft.markers and len(block)*9<self.area.width():
                    p.setPen(Qt.NoPen)
                    p.setBrush(pen.color())
                    for x,y in block:
                        p.drawEllipse(Point(x,y),2.6,2.6)
            if c.family=="cut":
                for t,v in zip(s.x,s.y):
                    if v is not None and t in {r["original_c"] for r in self.facet.tables[0].rows}:
                        p.setPen(G.QPen(tint(color),1.6))
                        p.setBrush(Qt.NoBrush)
                        p.drawEllipse(Point(self._x(t),self._y(v)),5,5)
        p.setClipping(False)

    def _dots(self,p):
        c,a = self.ctx,self.area
        data = self.facet.tables[0]
        h = self.fontMetrics().height()
        many = c.cut_axis or len(c.categories)>1
        dy = a.height()/max(1,len(c.variants)*len(c.categories))
        p.setRenderHint(G.QPainter.Antialiasing)
        labels = c.category_labels if many else c.legend
        for i,k in enumerate(c.categories if many else c.variants):
            step = dy*(len(c.variants) if many else 1)
            y = a.top()+(i+.5)*step
            _text(p,Rect(3,y-h,a.left()-14,2*h),self.fontMetrics().elidedText(labels[k],Qt.ElideRight,int(a.left()-16)),
                  _FG,Qt.AlignRight|Qt.AlignVCenter)
            if many and i:
                _line(p,(a.left(),y-.5*step),(a.right(),y-.5*step),_GRID)
        rows = ((cond,k) for cond in c.categories for k in c.variants)
        for j,(cond,k) in enumerate(rows):
            if k in c.hidden:
                continue
            row = self.rows_or_none(data,cond,k,data.rows[0]["metric"])
            y = a.top()+(j+.5)*dy
            label = c.legend[k]
            if not row or row["mean"] is None:
                _text(p,Rect(a.left(),y-h,a.width(),2*h),"—")
                continue
            p.setOpacity(.28 if c.stars and k not in c.stars else 1.)
            color = c.color(k)
            v = row["mean"]
            x = self._horizontal(v)
            lo,hi = limits(row,c.view)
            if lo is not None and hi is not None:
                u,w = self._horizontal(lo),self._horizontal(hi)
                _line(p,(u,y),(w,y),color,2)
                for q in (u,w):
                    _line(p,(q,y-6),(q,y+6),color,2)
            else:
                u,w = x,x
            p.setPen(Qt.NoPen)
            p.setBrush(tint(color))
            if c.view.symbols==("square",):
                p.drawRect(Rect(x-4,y-4,8,8))
            else:
                p.drawEllipse(Point(x,y),4.4,4.4)
            number = c.number(v,bool(c.spec.baseline))
            text = number
            if c.spec.baseline:
                x0 = w+10 if w+80<a.right() else u-74
                rect = Rect(x0,y-h,66,2*h)
            else:
                if c.view.uncertainty=="std":
                    text += " ± "+c.number(row["std"])
                rect = Rect(a.right()+4,y-h,self.width()-a.right()-5,2*h)
            _text(p,rect,text,_FG)
            if many:
                label = c.category_labels[cond]+"    ·    "+label
            detail = f"{label}    ·    {text} {c.unit}"
            if lo is not None and c.view.uncertainty!="std":
                detail += f"    ·    [{c.number(lo)}, {c.number(hi)}]"
            if row["n"]<c.expected:
                detail += f"    ·    n = {row['n']}/{c.expected}"
            self.hits.append((x,y,detail))
            p.setOpacity(1.)
        caption = bi("Diferencia de GOSPA medio","Difference in mean GOSPA") if c.spec.baseline else bi("Media","Mean")
        _text(p,Rect(a.left(),self.height()-h-6,a.width(),h),f"{caption} ({c.unit})")

    def _categories(self,p):
        c,a = self.ctx,self.area
        h = self.fontMetrics().height()
        p.setRenderHint(G.QPainter.Antialiasing)
        dx = a.width()/max(1,len(c.conditions))
        step = dx*.82/max(1,len(c.variants))
        width = min(step*.78,64)
        for i,cond in enumerate(c.conditions):
            table = next((d for d in self.facet.tables if any(r["condition"]==cond for r in d.rows)),None)
            center = a.left()+(i+.5)*dx
            if table is None:
                continue
            if i:
                _line(p,(center-dx*.5,a.top()),(center-dx*.5,a.bottom()),"#294658",1,Qt.DashLine)
            lbl = c.labels["condition"][cond]
            _text(p,Rect(center-dx*.5,a.bottom()+3,dx,2*h+9),lbl,_FG,Qt.AlignCenter|Qt.TextWordWrap)
            for j,k in enumerate(c.variants):
                x = center+(j-(len(c.variants)-1)*.5)*step
                variant = c.labels["variant"][k]
                total = 0.
                available = False
                metrics = c.spec.metrics if c.family=="stack" else (table.rows[0]["metric"],)
                for metric in metrics:
                    row = self.rows_or_none(table,cond,k,metric)
                    if row is None or row["mean"] is None:
                        continue
                    ident = metric if c.family=="stack" else k
                    value = row["mean"]
                    y = self._y(value)
                    if ident in c.hidden:
                        if c.family=="stack":
                            total += value
                        continue
                    available = True
                    color = c.color(ident)
                    p.setOpacity(.3 if c.stars and ident not in c.stars else 1.)
                    detail = f"{lbl}    ·    {variant}    ·    "
                    if c.family=="stack":
                        bottom = self._y(total)
                        total += value
                        y = self._y(total)
                        p.fillRect(Rect(x-width*.5,y,width,bottom-y),tint(color))
                        detail += c.legend[metric]+"    ·    "+c.number(value)
                        y = (bottom+y)*.5
                    elif c.family=="box":
                        l,r = x-width*.5,x+width*.5
                        low,hi = self._y(row["whisker_low"]),self._y(row["whisker_high"])
                        _line(p,(x,low),(x,hi),color,1.3)
                        for cap in (low,hi):
                            _line(p,(x-width*.3,cap),(x+width*.3,cap),color,1.3)
                        top = self._y(row["q3"])
                        p.setBrush(tint(color,55))
                        p.drawRect(Rect(l,top,width,self._y(row["q1"])-top))
                        y = self._y(row["median"])
                        _line(p,(l,y),(r,y),color,2.4)
                        for seed,v in c.outliers[id(row)]:
                            p.drawEllipse(Point(x,self._y(v)),2.3,2.3)
                            self.hits.append((x,self._y(v),detail+bi("Semilla ","Seed ")+f"{seed} · {c.number(v)} {c.unit}"))
                        detail += bi("Mediana ","Median ")+c.number(row["median"])
                        detail += "    ·    Q1–Q3    "+c.number(row["q1"])+" – "+c.number(row["q3"])
                    else:
                        lo,hi = limits(row,c.view)
                        if lo is not None:
                            _line(p,(x,self._y(lo)),(x,self._y(hi)),color,2)
                            for v in (lo,hi):
                                _line(p,(x-5,self._y(v)),(x+5,self._y(v)),color,2)
                        p.setBrush(tint(color))
                        p.setPen(Qt.NoPen)
                        p.drawEllipse(Point(x,y),4,4)
                        detail += c.number(value)
                        if lo is not None and hi is not None:
                            detail += f"    ·    [{c.number(lo)} – {c.number(hi)}]"
                    if row["n"]<c.expected:
                        detail += f" {c.unit}    ·    n = {row['n']}/{c.expected}"
                    else:
                        detail += " "+c.unit
                    self.hits.append((x,y,detail))
                    p.setOpacity(1.)
                if c.family=="stack" and available:
                    name = variant
                    if str(k).startswith("available-"):
                        multiple = sum(str(v).startswith("available-") for v in c.variants)>1
                        name = "G "+variant.split("(")[-1].rstrip(")") if multiple else bi("Grupos","Groups")
                        if not multiple and self.fontMetrics().horizontalAdvance(name)+2>step:
                            name = "G"
                    elif str(k).startswith("cycles-"):
                        name = (str(k)[7:]+" s").replace(".","," if c.lang=="es" else ".")
                    elif k=="immediate":
                        name = "I"
                    short = self.fontMetrics().elidedText(name,Qt.ElideRight,max(1,int(step)-2))
                    _text(p,Rect(x-step*.5,self._y(total)-h-4,step,h),short,_FG)

    def rows_or_none(self,table,condition,variant,metric):
        return self.ctx.rows[id(table)].get((condition,variant,metric))
