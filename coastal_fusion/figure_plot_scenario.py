"""Configuration-only programme. Planned intervals never imply recorded detections."""
from collections import defaultdict
from dataclasses import dataclass, replace
from heapq import heappop, heappush
import json
from math import atan2, degrees, hypot, isclose, isfinite

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen

from .study_axes import pixels
from .study_format import format_time
from .figure_labels import event_key
from .figure_plot_notes import wrap
from .study_drawing import curve_pen
from .study_metrics import source_reader
from .study_models import CurveStyle, Event, PanelData


# Each entry has a distinct glyph or stroke in monochrome as well as a colour.
_TYPES = {
    "planned_blackout": ("Interrupción", "Blackout", 4, "solid", "none"),
    "planned_delay": ("Retardo", "Delay", 1, "solid", "none"),
    "planned_unavailable": ("Sin servicio", "Unavailable", 0, "dash", "none"),
    "planned_hidden": ("Ocultación", "Hidden", 9, "dot", "none"),
    "planned_birth": ("Aparición", "Appearance", 3, "none", "triangle"),
    "planned_move": ("Maniobra", "Manoeuvre", 7, "none", "diamond"),
    "planned_stop": ("Parada", "Stop", 5, "none", "square"),
    "planned_restore": ("Restablecimiento", "Restoration", 2, "none", "ring"),
    "planned_course": ("Rumbo", "Course", 9, "none", "circle"),
    "planned_speed": ("Velocidad", "Speed", 7, "none", "open_square"),
    "planned_both": ("Rumbo y velocidad", "Course and speed", 7, "none", "diamond"),
    "planned_resume": ("Reanudación", "Resumption", 3, "none", "arrow"),
    "planned_waypoint": ("Destino", "Target", 1, "none", "open_diamond"),
    "planned_disappear": ("Desaparición", "Disappearance", 9, "dot", "cross"),
    "planned_return": ("Reaparición", "Reappearance", 3, "none", "ring"),
}
_NAMES = {"eoir": "EO/IR", "radar": "Radar", "ais": "AIS"}


@dataclass(frozen=True, slots=True)
class Programme(PanelData):
    """Keep instructions intact. Initial velocities only refine the displayed classification."""
    initial: tuple = ()


def schedule(sources, query, language, control):
    """Read the recorded plan only. Keep the original bounds even when zoomed."""
    en = language.startswith("en")
    if len(query.scopes or ()) != 1:
        raise ValueError("Select one run." if en else "Selecciona una ejecución.")
    scope, = query.scopes
    reader = next((source_reader(s) for s in sources if scope in s.info.scopes), None)
    if reader is None:
        raise ValueError("Select a detailed recording." if en else "Selecciona una grabación detallada.")
    from .figure_map_data import recorded_plan
    config = recorded_plan(reader, "schedule", scope.execution)
    if not config:
        raise ValueError("Missing scenario plan." if en else "Falta la programación del escenario.")
    end = config["duration"]
    events, labels = defaultdict(list), {}
    initial = {}
    taken = set()

    def register(key, name):
        if key not in labels:
            index, candidate = 1, name
            while candidate in taken:
                index += 1
                candidate = f"{name} ({index})"
            labels[key] = candidate
            taken.add(candidate)

    def put(key, kind, start, stop=None, **fields):
        if query.event_kinds and kind not in query.event_kinds:
            return
        if not isfinite(start) or (stop is not None and (not isfinite(stop) or start > stop)):
            raise ValueError("Invalid planned interval." if en else "Intervalo programado inválido.")
        if len(events[key]) % 256 == 0:
            control.checkpoint(stage="schedule")
        register(key, key[1])
        fields.update(entity_kind=key[0], entity_id=key[1], start_s=start, end_s=stop)
        detail = json.dumps(fields, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        events[key].append(Event(start, labels[key], _TYPES[kind][en], kind, detail,
                                 scope=scope, status="scheduled"))

    for s in config.get("sensors", ()):
        key = "sensor", s.get("node_id") or s.get("source_id") or s["name"]
        register(key, s["name"])
        for i, (start, stop) in enumerate(s.get("blackout_windows", ())):
            put(key, "planned_blackout", start, stop, index=i)
        for i, win in enumerate(s.get("delay_windows", ())):
            put(key, "planned_delay", win["start"], win["end"], delay_s=win["delay"], index=i)

    def vessel(item, birth, create=False):
        key = "object", item["truth_id"]
        register(key, item.get("display_name") or key[1])
        if item.get("initial_state"):
            _, east, _, north = item["initial_state"]
            initial[key] = (degrees(atan2(east, north)) % 360, hypot(east, north))
        if birth > 0 or create:
            put(key, "planned_birth", birth)
        for i, move in enumerate(item.get("manoeuvres", ())):
            put(key, "planned_move", move["time"], manoeuvre=move, index=i)

    for item in config.get("vessels", ()):
        vessel(item, item.get("birth_time", 0))

    # Pair only like-for-like availability switches. Two radar nodes may be
    # unavailable over different windows, even for the same vessel.
    holds = {}
    controls = config.get("control_events", ())
    for index, c in sorted(enumerate(controls), key=lambda x: x[1]["time"]):
        control.checkpoint(stage="schedule")
        action, t = c["action"], c["time"]
        if action == "create":
            vessel(c["vessel"], t, True)
            continue
        key = ("sensor", c["source_id"]) if action == "source_availability" else ("object", c["vessel_id"])
        if action in ("availability", "source_availability", "visibility"):
            channel = c.get("kind", "")
            code = key, action, channel, c.get("source_id")
            prior = holds.pop(code, None)
            if prior:
                put(key, *prior[:2], t, control=prior[2], until_control=c, channel=channel)
            if not c.get("visible", c.get("available")):
                kind = "planned_hidden" if action == "visibility" else "planned_unavailable"
                holds[code] = (kind, t, c)
            elif not prior:
                put(key, "planned_restore", t, control=c, channel=channel)
        elif action in ("course", "target", "stop"):
            put(key, "planned_stop" if action == "stop" else "planned_move", t, control=c, index=index)
        else:
            raise ValueError("Unsupported planned event." if en else "Evento programado desconocido.")
    for (key, _, channel, _), (kind, start, c) in holds.items():
        # No invented restoration when the programme ends with a channel off.
        put(key, kind, start, max(start, end), control=c, channel=channel, open_end=True)

    def selected(key):
        ids = query.sensors if key[0] == "sensor" else query.objects
        return ids is None or any(e.scope == scope and e.identifier == key[1] for e in ids)

    rows = tuple(e for key in labels if selected(key) for e in sorted(events[key], key=lambda v: v.time))
    return Programme(events=rows, description="Scenario schedule" if en else "Programación del escenario",
                     note="" if rows else ("No timed instructions." if en else "Sin instrucciones temporizadas."),
                     initial=tuple(initial.items()))


def in_window(event, window):
    stop = json.loads(event.detail)["end_s"]
    return event.time <= window[1] and (event.time if stop is None else stop) >= window[0]


def _motion(info):
    move = info.get("manoeuvre")
    if move:
        e, n = move["east_velocity"], move["north_velocity"]
        return degrees(atan2(e, n)) % 360, hypot(e, n)
    control = info.get("control", {})
    return control.get("heading_deg"), control.get("speed")


def _change(kind, info, previous):
    """Classify nominal instructions only. Never infer velocities from observations."""
    if kind == "planned_stop":
        return kind, (None, 0)
    if kind != "planned_move":
        return kind, previous
    heading, speed = _motion(info)
    last, rate = previous
    if speed == 0:
        return "planned_stop", (None, 0)
    if rate == 0 and speed is not None and speed > 0:
        kind = "planned_resume"
    elif info.get("control", {}).get("action") == "target":
        kind = "planned_waypoint"
    elif heading is not None:
        if speed is None or rate is not None and isclose(speed, rate):
            kind = "planned_course"
        elif last is not None and isclose(heading % 360, last % 360, abs_tol=1e-10):
            kind = "planned_speed"
        else:
            kind = "planned_both"
    return kind, (heading, speed if speed is not None else rate)


def instructions(data, en):
    """Shared by the event selector and the renderer. A visibility end is an explicit order."""
    previous = dict(getattr(data, "initial", ()))
    for event in data.events:
        info = json.loads(event.detail)
        key = info["entity_kind"], info["entity_id"]
        kind, previous[key] = _change(event.kind, info, previous.get(key, (None, None)))
        if kind == "planned_hidden":
            kind = "planned_disappear"
        if kind == "planned_restore" and info.get("control", {}).get("action") == "visibility":
            kind = "planned_return"
        yield replace(event, kind=kind, label=_TYPES[kind][en])
        if kind == "planned_disappear" and info.get("until_control", {}).get("visible"):
            t = info["end_s"]
            info.update(start_s=t, end_s=None, control=info.pop("until_control"))
            detail = json.dumps(info, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            yield replace(event, time=t, kind="planned_return", label=_TYPES["planned_return"][en],
                          detail=detail)


def projected(data, tile, ink):
    """Group and classify display rows. The raw scheduled events stay in the CSV."""
    parts = defaultdict(list)
    for event in instructions(data, not ink.es):
        if not in_window(event, tile.window):
            continue
        sensor = json.loads(event.detail)["entity_kind"] == "sensor"
        kind = event.kind
        group = (1 if kind == "planned_delay" else 0) if sensor else (
            2 if kind == "planned_unavailable" else 3)
        name = event.lane
        if tile.separate_lanes:
            if group == 2:
                name += ink.tr(" · canales", " · channels")
            elif group == 1:
                name += ink.tr(" · entrega", " · delivery")
        else:
            group = 0
        parts[group].append(replace(event, lane=name))
    return tuple((group, event) for group in sorted(parts) for event in parts[group])


def styles(ink, labels):
    result = {}
    for kind, (_, _, color, line, marker) in _TYPES.items():
        if kind in labels:
            width = 8. if kind == "planned_blackout" else 4. if line != "none" else 2.
            style = CurveStyle(ink.palette[color % len(ink.palette)], width, line, marker, 10.)
            result[kind] = ink._physical(style, style.color, None, 1.)
    return result


def _rails(plot, events):
    box, window, ink = plot.inner, plot.tile.window, plot.ink
    fm = ink.metrics
    grouped = defaultdict(list)
    for i, event in enumerate(events):
        info = json.loads(event.detail)
        # Simultaneous outages across different modalities share one labelled
        # bar. Every individual channel stays available as a separate CSV row.
        merge = event.kind == "planned_unavailable" and not info["control"].get("source_id")
        selected = plot.event_keys is not None and event_key(event) in plot.event_keys
        key = (event.kind, event.time, info["end_s"], None if merge else i, selected)
        grouped[key].append(info)
    marks = []
    for (kind, start, end, _, selected), fields in grouped.items():
        x1 = box.left()+pixels(max(window[0], start), window, box.width())
        x2 = x1 if end is None else box.left()+pixels(min(window[1], end), window, box.width())
        style = plot.events[kind]
        if kind == "planned_disappear" and start < window[0]:
            style = replace(style, marker="none")
        tag = ""
        info = fields[0]
        mode = plot.tile.event_labels
        auto = plot.event_keys is None
        if mode != "none" and (auto or selected):
            detail = ""
            if "delay_s" in info:
                detail = format_time(info["delay_s"], ink.es)
            elif info.get("channel"):
                detail = " / ".join(_NAMES.get(d["channel"], d["channel"]) for d in fields)
            elif mode in ("detail", "both"):
                course, speed = _motion(info)
                labels = []
                if course is not None:
                    labels.append(f"{course:.4f}".rstrip("0").rstrip(".")+"°")
                if speed is not None:
                    labels.append(f"{speed:.4f}".rstrip("0").rstrip(".")+" m/s")
                detail = " · ".join(labels)
                if ink.es:
                    detail = detail.replace(".", ",")
                if not detail and mode == "detail":
                    detail = _TYPES[kind][not ink.es]
            stamp = ""
            if mode != "detail" and (selected or end is None or kind == "planned_disappear"):
                stamp = format_time(start, ink.es)
                if end is not None and not info.get("open_end") and kind != "planned_disappear":
                    stamp = format_time(start, ink.es, suffix=False)+"–"+format_time(end, ink.es)
            tag = " · ".join(filter(None, (stamp, detail)))
        pad = style.size*.65 if end is None else 0
        left, right = x1-pad, x2+pad
        label = 0.
        if tag:
            width = fm.horizontalAdvance(tag)
            room = max(box.right()-right-28, left-box.left()-28)
            if width > room and right-left <= width+48:
                # Break only at existing spaces. Additional lines are charged
                # to this rail below, keeping the event at its actual time.
                lines = wrap(tag, fm, room)
                width = max(map(fm.horizontalAdvance, lines))
                tag = "\n".join(lines)
            if right+width+28 <= box.right():
                label = right+22
                right = label+width
            elif left-width-28 >= box.left():
                label = left-width-22
                left = label
            elif right-left > width+48:
                label = (left+right-width)/2
            else:
                raise ValueError(ink.tr("Amplía la cronología para sus etiquetas.",
                                        "Widen the programme for its labels."))
        marks.append((left, right, x1, x2, style, tag, label))
    rails, occupied = [], []
    for mark in sorted(marks, key=lambda a: a[0]):
        if occupied and occupied[0][0]+15 <= mark[0]:
            index = heappop(occupied)[1]
        else:
            index = len(rails)
            rails.append([])
        rails[index].append(mark)
        heappush(occupied, (mark[1], index))
    return rails


def paint_schedule(p, plot, occupied):
    """Draw timed commands and clipped windows without stretching short events."""
    box, ink, fm = plot.inner, plot.ink, plot.ink.metrics
    rails = {lane: _rails(plot, events) for lane, events in plot.timeline.lanes.items()}
    pitch = max(fm.height(), max(style.size*1.35 for style in plot.events.values()))
    def lines(row):
        return max(mark[5].count("\n")+1 for mark in row)
    sizes = {lane: max(pitch*sum(map(lines, rows)), fm.height()*len(plot.lane_names[lane]))+16
             for lane, rows in rails.items()}
    extra = (box.height()-sum(sizes.values()))/len(rails)
    if extra < 0:
        raise ValueError(ink.tr("Aumenta la altura de la programación o acorta la ventana.",
                                "Increase the programme height or narrow the time window."))
    top = box.top()
    before = None
    for lane, rows in rails.items():
        group = plot.lane_groups[lane]
        if before is not None and group != before:
            p.setPen(QPen(ink.rule, 6))
            p.drawLine(QPointF(plot.outer.left(), top), QPointF(box.right(), top))
        before = group
        height = sizes[lane]+extra
        names = plot.lane_names[lane]
        for j, text in enumerate(names):
            y = top + height/2 + fm.height()*(j-(len(names)-1)/2)
            ink.label(p, box.left()-fm.height()*.48, y, text, anchor=1.)
        step = height/sum(map(lines, rows))
        y0 = top
        for row in rows:
            y = y0+lines(row)*step*.5
            y0 += lines(row)*step
            for left, right, start, end, style, tag, label in row:
                if style.line != "none":
                    pen = curve_pen(style)
                    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                    p.setPen(pen)
                    if start != end:
                        p.drawLine(QPointF(start, y), QPointF(end, y))
                    if start == end or tag or style.line in ("dash", "dot"):
                        p.setPen(QPen(QColor(style.color), 5))
                        for x in (start, end):
                            p.drawLine(QPointF(x, y-style.width), QPointF(x, y+style.width))
                if style.marker != "none" and style.line == "none":
                    ink.marker(p, (start+end)/2, y, style)
                if style.marker == "cross" and style.line != "none":
                    ink.marker(p, start, y, style)
                if tag:
                    if start < label < end:
                        p.fillRect(QRectF(label-10, y-pitch/2, fm.horizontalAdvance(tag)+20, pitch), ink.paper)
                    parts = tag.splitlines()
                    for j, part in enumerate(parts):
                        ink.label(p, label, y+(j-(len(parts)-1)/2)*fm.height(), part, QColor(style.color), anchor=0.)
                if occupied is not None:
                    occupied.items.append(QRectF(left, y-pitch*lines(row)/2, right-left, pitch*lines(row)))
        top += height
        p.setPen(QPen(ink.grid, 4))
        p.drawLine(QPointF(plot.outer.left(), top), QPointF(box.right(), top))
