"""Interactive ENU situation map, presentation tools and cartographic layers.

Nothing in this widget changes a filter state. Prepared editing tools emit
requests for the controller; map labels and measurements are presentation only.
"""

from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from bisect import bisect_left, bisect_right, insort
from functools import lru_cache
from html import escape
import math
import sqlite3
import time

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg
from pyqtgraph.graphicsItems.ScatterPlotItem import Symbols

from .offline_atlas import OfflineAtlas, IBERIA_BOUNDS, display_lines
from .desktop_controls import default_presentation
from .geographic_formats import display_coordinate_format, format_position, geographic_to_enu
from .geometry import enu_to_wgs84
from .i18n import language, register_translations, tr
from .map_credits import attribution_html
from .presentation import report_at_time
from .maintenance import maintenance_deadlines, maintenance_phase
from .edit_helpers import PresentationAliases, editable_positions
from .scenario_motion_preview import nominal_paths
from .presentation_units import (course_degrees, format_course, format_eta, format_speed,
                                 format_distance as display_distance, DISTANCE_FACTORS)


_AGE_LABEL_PHASES = ("Prediction", "LOST", "coasting", "lost")


def _clip_history_around_marker(vertices, center, pixel_size, radius):
    """Keep drawn segments outside a marker, including past crossings."""
    clipped = []
    gap = (math.nan, math.nan)
    east_scale, north_scale = pixel_size
    radius_squared = radius * radius
    for first, last in zip(vertices, vertices[1:]):
        if math.isnan(first[0]) or math.isnan(last[0]):
            if clipped and not math.isnan(clipped[-1][0]):
                clipped.append(gap)
            continue
        x, y = (first[0] - center[0]) / east_scale, (first[1] - center[1]) / north_scale
        dx, dy = (last[0] - first[0]) / east_scale, (last[1] - first[1]) / north_scale
        length_squared = dx * dx + dy * dy
        if not length_squared:
            continue
        # Solve the circle intersection for this segment in screen pixels.
        dot = x * dx + y * dy
        discriminant = dot * dot - length_squared * (x * x + y * y - radius_squared)
        if discriminant > 0:
            offset = math.sqrt(discriminant)
            enter = (-dot - offset) / length_squared
            leave = (-dot + offset) / length_squared
            if enter < 1 and leave > 0:
                if enter > 0:
                    if not clipped or clipped[-1] != first:
                        clipped.append(first)
                    clipped.append((first[0] + enter * dx * east_scale, first[1] + enter * dy * north_scale))
                if clipped and not math.isnan(clipped[-1][0]):
                    clipped.append(gap)
                if leave < 1:
                    clipped.extend(((first[0] + leave * dx * east_scale, first[1] + leave * dy * north_scale), last))
                continue
        if not clipped or clipped[-1] != first:
            clipped.append(first)
        clipped.append(last)
    return clipped


def _trajectory_vertices(points, interval):
    """Sample recorded positions by time, keeping endpoints at every break."""
    vertices = []
    previous_bucket = None
    for index, (stamp, state) in enumerate(points):
        if state is None:
            vertices.append((math.nan, math.nan))
            previous_bucket = None
            continue
        bucket = math.floor(stamp / interval)
        end = index + 1 == len(points) or points[index + 1][1] is None
        if interval == 1 or bucket != previous_bucket or end:
            vertices.append((state[0], state[2]))
        previous_bucket = bucket
    return vertices


register_translations({
    "Activity uses the age of the last valid position update. Projecting a state to the publication time does not change that age.":
        "El estado depende de la antigüedad de la última actualización válida de posición. Proyectar un estado al instante de publicación no cambia su antigüedad.",
    "Sensors": "Sensores", "Reports": "Informes", "Report states": "Estados de informes",
    "Simulated reference": "Referencia simulada", "Reference": "Referencia", "Vessel": "Embarcación",
    "Local map · WGS84": "Mapa local · WGS84",
    "Sensor sector · Drag: preview · Release: apply · Esc: cancel": "Sector del sensor · Arrastrar: previsualizar · Soltar: aplicar · Esc: cancelar",
    "Edit velocity · Middle: drag · Right: apply · Esc: cancel · Arrow = {seconds:g} s of travel": "Editar velocidad · Central: arrastrar · Derecho: aplicar · Esc: cancelar · Flecha = {seconds:g} s de recorrido",
    "Drag to change field of view; Alt+drag rotates the selected sensor. Escape cancels the preview.": "Arrastra para cambiar la apertura; Alt+arrastrar orienta el sensor seleccionado. Escape cancela la previsualización.",
    "Route preview · Confirm in Routes · Esc: cancel": "Previsualización de ruta · Confirmar en Rutas · Esc: cancelar",
    "Nominal trajectory": "Trayectoria nominal",
    "Programmed motion without noise from {start:g} to {end:g} s.": "Movimiento programado sin ruido de {start:g} a {end:g} s.",
    "Map legend": "Leyenda del mapa",
    "Show map legend": "Mostrar leyenda del mapa",
    "Hide map legend": "Ocultar leyenda del mapa",
    "Open map legend": "Abrir leyenda del mapa",
    "Show legend on the map": "Mostrar leyenda en el mapa",
    "Associated reports: {count}. Double-click the track to inspect them.":
        "Informes asociados: {count}. Doble clic en la traza para consultarlos.",
    "Last measurement: {age}": "Última medida: {age}",
    'Measure · Middle: start · Right: confirm · Esc: cancel': 'Medir · Central: inicio · Derecho: confirmar · Esc: cancelar',
    'Left: points · Right/Enter: finish · Esc: cancel': 'Izquierdo: puntos · Derecho/Intro: terminar · Esc: cancelar',
    'Select origin · Click the map · Esc: cancel': 'Seleccionar origen · Haz clic en el mapa · Esc: cancelar',
    'Click to place · Esc: cancel': 'Haz clic para colocar · Esc: cancelar',
    'Scenario origin': 'Origen del escenario',
    "Maritime atlas · offline map":"Atlas marítimo · mapa local", "Offline map unavailable":"Mapa local no disponible",
    "Vessel vector · Middle: drag · Right: create · Esc: cancel · Arrow = {seconds:g} s of travel":
        "Vector inicial · Central: arrastrar · Derecho: crear · Esc: cancelar · Flecha = {seconds:g} s de recorrido",
    "Set a positive velocity-vector horizon in Preferences before drawing a vessel.":
        "Configura en Preferencias un horizonte de vector de velocidad mayor que cero antes de dibujar una embarcación.",
    "Magenta boats: simulated reference":"Embarcaciones magenta: referencia simulada",
    "Display context; not a nautical chart or navigation aid.":"Contexto visual; no es una carta náutica ni una ayuda a la navegación.",
    "Outside the packaged Iberian area.":"Fuera del área ibérica incluida.",
    "Visible detail limit reached; zoom in for the remaining features.":"Límite de detalle visible alcanzado; amplía la zona para ver los elementos restantes.",
    "Dashed outlines mark port-facility limits, not navigable water.":
        "Los contornos discontinuos delimitan instalaciones portuarias; no representan agua navegable.",

    "Associated": "Asociada", "Tracks": "Trazas",
    "Prediction · LOST · DROP": "Predicción · LOST · DROP",
    "Magenta boats: simulated reference": "Embarcaciones magenta: referencia simulada",
    "East": "Este", "North": "Norte",
    "Radar": "Radar", "AIS": "AIS", "EO/IR": "EO/IR",
    "Pending": "Pendiente", "Unassociated": "Sin asociación", "Candidate": "Candidata",
    "Confirmed": "Confirmada", "Initiator": "Iniciadora", "Rejected": "Rechazada",
    "Invalid": "Inválida", "Repeated report": "Informe repetido", "Prediction": "Predicción",
    "True bearing": "Acimut verdadero", "Distance": "Distancia", "Reference object": "Objeto simulado",
    "Simulated vessel": "Embarcación simulada", "Select object": "Seleccionar objeto",
    "No selection": "Sin selección", "Track": "Traza", "Report": "Informe",
    "Sensor": "Sensor", "Waypoint": "Punto de paso", "Live control": "Control Live",
    "The ray is shortened to the estimated track area. EO/IR measures azimuth only.":
        "El rayo termina cerca de la traza estimada. EO/IR solo mide el acimut.",
    "Direction marker. EO/IR measures azimuth only.":
        "Marca de dirección. EO/IR solo mide el acimut.",
    "Reported azimuth: {angle:.2f}°": "Acimut comunicado: {angle:.2f}°",
    "Velocity extrapolation": "Extrapolación de velocidad", "Communicated MMSI": "MMSI comunicado",
    "EO/IR class": "Clase EO/IR", "Position AoI": "AoI de posición",
    "Small boat": "Embarcación pequeña",
    "Large ship": "Buque grande", "Sources": "Fuentes", "Speed": "Velocidad",
    "Course": "Rumbo", "Position": "Posición", "No classification": "Sin clasificación",
    "Measure distance and bearing": "Medir distancia y acimut", "Create simulated vessel": "Crear embarcación simulada",
    "Auto fit": "Ajustar vista", "Remove measurement": "Eliminar medida",
    "Direct travel at constant speed, independent of the current course.":
        "Desplazamiento directo a velocidad constante, independiente del rumbo actual.",
    "Middle click: start. Move: preview. Right: confirm. Escape: cancel.":
        "Clic central: inicio. Mover: previsualizar. Derecho: confirmar. Escape: cancelar.",
    "Speed limited": "Velocidad limitada", "ETA": "ETA", "Reverse bearing": "Acimut inverso",
    "Selected report": "Informe seleccionado",
    "Selected report shown for inspection outside the active filters/history.":
        "Informe seleccionado mostrado para inspección fuera de los filtros o historial activos.",
    "EO/IR: triangle = sensor; ray = angular observation. Red X = invalid or out-of-sequence report; select it to inspect the reason.":
        "EO/IR: triángulo = sensor; rayo = observación angular. X roja = informe inválido o fuera de secuencia; selecciónalo para consultar el motivo.",
    "Annotation": "Anotación", "Remove annotation": "Eliminar anotación",
    "Additional objects are available in the inspector.": "Los demás objetos están disponibles en el inspector.",
    "Radius": "Radio",
    "Remove selected objects": "Eliminar objetos seleccionados",
    "Updated": "Actualizada", "LOST": "LOST", "DROP": "DROP",
    "Historical DROP mark; last published position at {time:g} s. This mark is not an active track or an evaluation input.":
        "Marca histórica DROP; última posición publicada a {time:g} s. Esta marca no es una traza activa ni una entrada de evaluación.",
    "Display policy only: LOST starts at {lost:g} s of kinematic age; the filter timeout of {timeout:g} s takes precedence. Requested display cycles cannot extend a filter track.":
        "Política solo visual: LOST empieza a los {lost:g} s de antigüedad cinemática; prevalece la caducidad del filtro de {timeout:g} s. Los ciclos visuales solicitados no prolongan una traza del filtro.",
})


SOURCE_COLORS = {"radar": "#42b7f5", "ais": "#52dfbd", "eoir": "#ffbc70"}
SOURCE_SYMBOLS = {"radar": "+", "ais": "s", "eoir": "t1"}
TRACK_GREEN = "#63dfbd"
TRACK_PREDICTION = "#bca0f2"
TRACK_LOST = "#f49a69"
TRACK_DROP = "#8b9eac"
PREDICTION_INNER_SCALE = .76
TRACK_CIRCLE_PEN_WIDTH = 1.7
STATUS_STYLES = {
    "pending": ("#97a9ba", "o", False), "unassociated": ("#d8e4ee", "o", False),
    "candidate": ("#ffd166", "d", False), "confirmed": ("#65e4bd", "o", True),
    "initiator": ("#ffd166", "star", False), "rejected": ("#ff6f7b", "x", False),
    "invalid": ("#ff6f7b", "x", False), "duplicate": ("#bda5df", "s", False),
}
DEFAULT_PREFERENCES = default_presentation()
MAP_CONTROL_SIZE = 24
LEGEND_WIDTH = 430
LEGEND_STYLE = "background: rgba(9,20,29,220); color: #d7e3ec; padding: 5px; font-size: 11px;"
MAP_CONTROL_STYLE = """
QToolButton { color: #d7e3ec; background: #172c3b; border: 1px solid #38596e; border-radius: 3px; padding: 0; }
QToolButton:checked { color: #f0f7fb; background: #345d76; border-color: #8bc3e2; }
QToolButton:hover, QToolButton:focus { border-color: #b4dcef; }
"""


def track_appearance(confirmed, *, predicted=False, lost=False):
    """Map-only appearance; confirmation remains an independent scientific flag."""
    return ("o", TRACK_LOST if lost else TRACK_PREDICTION if predicted else TRACK_GREEN,
            bool(confirmed) and not predicted and not lost, bool(predicted) and not lost)


@lru_cache(maxsize=64)
def _prediction_ring(diameter):
    """Four 64° arcs around a common centre with even 26° gaps."""
    radius = diameter / 2
    bounds = QtCore.QRectF(-radius, -radius, diameter, diameter)
    path = QtGui.QPainterPath()
    for center in (0, 90, 180, 270):
        path.arcMoveTo(bounds, center - 32)
        path.arcTo(bounds, center - 32, 64)
    return path


def _prediction_pen(width):
    pen = QtGui.QPen(QtGui.QColor(TRACK_PREDICTION))
    pen.setWidthF(width)
    pen.setCapStyle(QtCore.Qt.PenCapStyle.FlatCap)
    return pen


class _PredictionRingItem(QtWidgets.QGraphicsPathItem):
    def __init__(self):
        super().__init__()
        self.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        self.setPen(_prediction_pen(TRACK_CIRCLE_PEN_WIDTH))

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        super().paint(painter, option, widget)
        painter.restore()


class _MapLegend(QtWidgets.QLabel):
    """Aligned symbol/text cells painted with the same paths as the map."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._groups = []
        self._reference = None
        self._layout_cache = None
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

    def set_entries(self, groups, reference=None):
        display_groups = [*groups, reference] if reference else groups
        if self._groups != display_groups or self._reference != reference:
            self._groups = display_groups
            self._reference = reference
            self._layout_cache = None
            self.setText("<br>".join(heading + ": " + "; ".join(entry[3] for entry in entries)
                                       for heading, entries in display_groups))
            self.updateGeometry()
            self.update()

    @staticmethod
    def _wrapped_lines(text, metrics, width):
        """Wrap a label within its cell, including an unusually narrow column."""
        width = max(1, width)
        lines, current = [], ""
        for word in text.split():
            combined = (current + " " + word).strip()
            if metrics.horizontalAdvance(combined) <= width:
                current = combined
                continue
            if current:
                lines.append(current)
                current = ""
            for character in word:
                if current and metrics.horizontalAdvance(current + character) > width:
                    lines.append(current)
                    current = ""
                current += character
        if current:
            lines.append(current)
        return lines or [""]

    def _grid_cells(self):
        width = min(LEGEND_WIDTH, self.maximumWidth())
        key = (width, self.font().toString(), self.logicalDpiX(), self.devicePixelRatioF(), tr("Reference"))
        if self._layout_cache is not None and self._layout_cache[0] == key:
            return self._layout_cache[1]
        metrics = self.fontMetrics()
        bold = self.font()
        bold.setBold(True)
        heading_metrics = QtGui.QFontMetrics(bold)
        groups = self._groups
        reference = self._reference
        available = max(1, width - 10)
        heading_width = max(heading_metrics.horizontalAdvance(heading + ":")
                            for heading in [tr("Reference"), *(name for name, _ in groups)])
        # Normal words set the preferred cell width. Long labels can occupy
        # several lines without changing the shared column positions.
        preferred = max((34 + metrics.horizontalAdvance(word)
                         for _, entries in (groups[:-1] if reference else groups) for *_, label in entries
                         for word in label.split()), default=80)
        inline_heading = available >= heading_width + 12 + 2 * preferred
        body_left = 5 + heading_width + 12 if inline_heading else 5
        body_width = max(1, width - 5 - body_left)
        columns = min(3, max(1, int(body_width // preferred)))
        cell_width = body_width / columns
        cells = []
        y = 5
        for group_index, (heading, entries) in enumerate(groups):
            # The single reference entry can use all body columns. Its width
            # never affects the shared cells of sensors, reports and tracks.
            is_reference = reference is not None and group_index == len(groups)-1
            symbol_space = 24
            group_columns = 1 if is_reference else columns
            group_heading_width = heading_width
            group_inline = inline_heading
            if is_reference:
                label_width = metrics.horizontalAdvance(entries[0][3]) + symbol_space
                if not inline_heading or label_width > body_width:
                    group_heading_width = heading_metrics.horizontalAdvance(heading + ":")
                group_inline = group_heading_width + 12 + label_width <= available
            group_left = 5 + group_heading_width + 12 if group_inline else 5
            group_cell_width = max(1, width - group_left - 5) if is_reference else cell_width
            heading_lines = self._wrapped_lines(heading + ":", heading_metrics,
                                                group_heading_width if group_inline else available)
            heading_height = len(heading_lines) * metrics.height() + 5
            cells.append({"rect": QtCore.QRectF(5, y, group_heading_width if group_inline else available,
                                                heading_height),
                          "style": None, "text": heading + ":", "lines": heading_lines})
            row_y = y if group_inline else y + heading_height
            counts = [min(group_columns, len(entries) - start) for start in range(0, len(entries), group_columns)]
            # Balance a final singleton into a final pair of complete cells.
            # This keeps the last two track states aligned, without placing
            # terminal-state text outside the ordinary grid.
            if len(entries) > 3 and len(counts) > 1 and counts[-1] == 1 and counts[-2] > 1:
                counts[-2] -= 1
                counts[-1] += 1
            start = 0
            for count in counts:
                row = []
                for column, (symbol, color, filled, label) in enumerate(entries[start:start + count]):
                    lines = self._wrapped_lines(label, metrics, max(1, group_cell_width - symbol_space))
                    row.append({"rect": QtCore.QRectF(group_left + column * group_cell_width, row_y,
                                                       group_cell_width, 0),
                                "style": (symbol, color, filled), "text": label, "lines": lines,
                                "text_indent": 20})
                height = max((len(cell["lines"]) * metrics.height() + 5 for cell in row), default=0)
                for cell in row:
                    cell["rect"].setHeight(height)
                cells.extend(row)
                row_y += height
                start += count
            y = max(y + heading_height, row_y) + 2
        result = cells, y + 2
        self._layout_cache = key, result
        return result

    def sizeHint(self):
        return QtCore.QSize(min(LEGEND_WIDTH, self.maximumWidth()), self._grid_cells()[1])

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QtGui.QColor(9, 20, 29, 230))
        metrics = self.fontMetrics()
        for cell in self._grid_cells()[0]:
            x, y = cell["rect"].x(), cell["rect"].y()
            style = cell["style"]
            font = self.font()
            font.setBold(style is None)
            painter.setFont(font)
            painter.setPen(QtGui.QColor("#d7e3ec"))
            for line_number, text in enumerate(cell["lines"]):
                painter.drawText(QtCore.QPointF(x + cell.get("text_indent", 0),
                    y + line_number * metrics.height() + metrics.ascent()), text)
            if style:
                symbol, color, filled = style
                painter.save()
                painter.translate(x + 8, y + metrics.height() / 2)
                painter.setPen(pg.mkPen(color, width=1.3))
                painter.setBrush(pg.mkBrush(color) if filled else QtCore.Qt.BrushStyle.NoBrush)
                if symbol == "ray":
                    painter.setPen(pg.mkPen(color, width=1.3, style=QtCore.Qt.PenStyle.DotLine))
                    painter.drawLine(QtCore.QPointF(-7, 0), QtCore.QPointF(7, 0))
                else:
                    painter.scale(11, 11)
                    painter.setPen(pg.mkPen(color, width=.12, cosmetic=False))
                    if symbol == "prediction":
                        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                        inner = PREDICTION_INNER_SCALE
                        painter.drawEllipse(QtCore.QRectF(-inner/2, -inner/2, inner, inner))
                        painter.setPen(_prediction_pen(.12))
                        painter.drawPath(_prediction_ring(1))
                    else:
                        painter.drawPath(Symbols[symbol])
                painter.restore()
        painter.end()


def observation_category(projected: dict) -> str:
    status, association = projected["status"], projected["association"]
    if status == "duplicate":
        return "duplicate"
    if status in {"invalid", "invalid_source"}:
        return "invalid"
    if status == "rejected_out_of_sequence":
        return "rejected"
    return {"new_candidate": "initiator", "candidate_update": "candidate",
            "confirmed_update": "confirmed", "attribute_update": "confirmed",
            "associated": "confirmed", "unassociated": "unassociated",
            "ambiguous": "unassociated"}.get(association, "pending")


def distance_bearing(start, end) -> tuple[float, float]:
    east, north = end[0] - start[0], end[1] - start[1]
    distance = math.hypot(east, north)
    return distance, 0.0 if distance == 0 else math.degrees(math.atan2(east, north)) % 360


def format_distance(metres: float, units="m") -> str:
    factor = {"m": 1.0, "km": 1000.0, "NM": 1852.0}.get(units, 1.0)
    return f"{metres / factor:.2f} {units}"


class _PolygonItem(QtWidgets.QGraphicsPathItem):
    def __init__(self, points, fill, outline):
        super().__init__()
        self.update_geometry(points, fill, outline)

    def update_geometry(self, points, fill, outline):
        path = QtGui.QPainterPath()
        if points:
            path.moveTo(*points[0])
            for point in points[1:]:
                path.lineTo(*point)
            path.closeSubpath()
        self.setPath(path)
        self.setBrush(pg.mkBrush(fill))
        self.setPen(pg.mkPen(outline, width=1.2))


class _GeographicPolygonItem(QtWidgets.QGraphicsPathItem):
    def __init__(self, rings):
        super().__init__()
        path = QtGui.QPainterPath()
        path.setFillRule(QtCore.Qt.FillRule.OddEvenFill)
        for ring in rings:
            if len(ring) < 3:
                continue
            path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(float(e), float(n)) for e, n in ring]))
            path.closeSubpath()
        self.setPath(path)
        self.setBrush(pg.mkBrush("#263b3c"))
        self.setPen(pg.mkPen("#688c88", width=1.1))


class _MapViewBox(pg.ViewBox):
    """Reserve middle drags for an active tool; all other map panning is normal."""
    owner = None

    def mouseDragEvent(self, event, axis=None):
        # Native viewport handling owns right click/pan and editor selection.
        # Never let a right drag fall through to ViewBox's default zoom.
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            event.accept()
            return
        if self.owner is not None and self.owner._tool_drag(event):
            return
        if self.owner is not None and self.owner._editor_drag(event):
            return
        super().mouseDragEvent(event, axis=axis)


class _MapPointerEvent:
    """Small adapter for one captured native viewport gesture."""
    def __init__(self, button, scene, start_scene, modifiers, start=False, finish=False):
        self._button, self._scene, self._start_scene = button, scene, start_scene
        self._modifiers, self._start, self._finish = modifiers, start, finish

    def button(self): return self._button
    def scenePos(self): return self._scene
    def buttonDownScenePos(self, *_): return self._start_scene
    def modifiers(self): return self._modifiers
    def isStart(self): return self._start
    def isFinish(self): return self._finish
    def accept(self): pass


class _MapScatter(pg.ScatterPlotItem):
    """Keep pyqtgraph's ViewBox tooltips quiet during mouse tools/dragging."""
    def __init__(self, owner):
        self.map_widget = owner
        super().__init__()

    def hoverEvent(self, event):
        if not self.map_widget.automatic_tooltips_enabled:
            self.map_widget._clear_hover_text()
            return
        super().hoverEvent(event)


class _DraggableLabel(pg.TextItem):
    def __init__(self, text, number, widget, color):
        super().__init__(text, color=color, anchor=(0, 0.5), fill=pg.mkBrush("#0c1a25dd"),
                         border=pg.mkPen("#294453"))
        self.number, self.map_widget = number, widget
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.LeftButton)
        self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        self._start = None

    def mouseClickEvent(self, event):
        # The scene's click dispatcher resolves this label's registered owner.
        # Accepting reserves the click from overlapping report/symbol items.
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.map_widget.interaction_mode == "select":
            event.accept()
        else:
            event.ignore()

    def mouseDragEvent(self, event):
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            event.ignore()
            return
        event.accept()
        if event.isStart():
            self._start = self.pos()
            self.map_widget._dragging_object = ("label", self.number)
            self.map_widget._clear_hover_text()
        if self._start is None:
            return
        view = self.map_widget.getViewBox()
        delta = view.mapSceneToView(event.scenePos()) - view.mapSceneToView(event.buttonDownScenePos())
        self.setPos(self._start + delta)
        if event.isFinish():
            track = self.map_widget._track(self.number)
            if track is not None:
                anchor = view.mapViewToScene(QtCore.QPointF(track.state[0], track.state[2]))
                label = view.mapViewToScene(self.pos())
                self.map_widget.preferences["label_offsets"][self.number] = [label.x() - anchor.x(), label.y() - anchor.y()]
                self.map_widget.presentation_changed.emit(deepcopy(self.map_widget.preferences))
            self._start = None
            self.map_widget._dragging_object = None
            self.map_widget.refresh()


class MapWidget(pg.PlotWidget):
    track_selected = QtCore.Signal(str)
    track_reports_requested = QtCore.Signal(str)
    report_selected = QtCore.Signal(str)
    coordinate_changed = QtCore.Signal(str)
    map_clicked = QtCore.Signal(float, float)
    object_dragged = QtCore.Signal(str, str, float, float)
    object_moved = QtCore.Signal(str, str, float, float)
    vessel_selected = QtCore.Signal(str)
    sensor_selected = QtCore.Signal(str)
    measurement_changed = QtCore.Signal(list)
    presentation_changed = QtCore.Signal(dict)
    legend_visibility_changed = QtCore.Signal(bool)
    measurement_selected = QtCore.Signal(str)
    annotation_selected = QtCore.Signal(str)
    annotation_delete_requested = QtCore.Signal(str)
    annotation_finish_requested = QtCore.Signal()
    annotation_cancel_requested = QtCore.Signal()
    annotation_cursor_moved = QtCore.Signal(float, float)
    editable_selection_changed = QtCore.Signal(list)
    editable_move_requested = QtCore.Signal(list, float, float)
    editable_delete_requested = QtCore.Signal(list)
    sensor_orientation_requested = QtCore.Signal(str, float)
    sensor_fov_requested = QtCore.Signal(str, float)
    route_drawn = QtCore.Signal(list)
    route_cancel_requested = QtCore.Signal()
    route_cursor_moved = QtCore.Signal(float, float)
    route_finish_requested = QtCore.Signal()
    tool_instruction_changed = QtCore.Signal(str)
    origin_cancel_requested = QtCore.Signal()
    vessel_vector_confirmed = QtCore.Signal(float, float, float, float)
    vessel_creation_cancelled = QtCore.Signal()
    placement_cancel_requested = QtCore.Signal()

    def __init__(self, parent=None):
        view_box = _MapViewBox()
        super().__init__(parent=parent, background="#0b1721", viewBox=view_box)
        view_box.owner = self
        self.setMenuEnabled(False)
        view_box.setMenuEnabled(False)
        # The built-in "A" means autoscale rather than attribution. Map
        # framing remains available via Home and the map context menu.
        self.getPlotItem().hideButtons()
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setObjectName("operationalMap")
        self.preferences = deepcopy(DEFAULT_PREFERENCES)
        self.snapshot = self.result = self.configuration = None
        self.frame_index = -1
        self.selected_track = self.selected_report = None
        self.selected_sensor = None
        self.live_truth = ()
        self._live_truth_available = False
        self._reference_visibility = None
        self.interaction_mode = "select"
        self.items_by_layer = {}
        self._map_items = self.items_by_layer
        self._item_pool = {}
        self._pool_used = set()
        self._pool_counters = {}
        self._point_batches = {}
        self._line_batches = {}
        self._style_cache = {}
        self._hits = []
        self._segment_hits = []
        self._label_hits = []
        self._area_hits = []
        self._selectable_report_ids = set()
        self._ray_tooltips = {}
        self._report_tooltip_cache = {}
        self._hovered_ray = None
        self._reusable_targets = []
        self._occupied_labels = []
        self._measurement_start = None
        self._measurement_preview = None
        self._vessel_vector_start = self._vessel_vector_end = None
        self._vector_edit_anchor = None
        self.selected_measurement = None
        self.selected_annotation = None
        self._annotation_preview = None
        self._visual_annotations = []
        self._route_visibility = "all"
        self._route_vessel_id = None
        self._editable_selection = []
        self._editor_gesture = None
        self._freehand_points = []
        self._route_preview = []
        self._route_cursor = None
        self._route_visible_ids = set()
        self._nominal_paths = None
        self._simulator_context = False
        self._pointer_gesture = None
        self.drag_threshold_pixels = 6
        self._released_drag_timer = QtCore.QTimer(self)
        self._released_drag_timer.setSingleShot(True)
        self._released_drag_timer.timeout.connect(self._flush_released_drag)
        self._display_aliases = False
        self._aliases = PresentationAliases()
        self._track_status_policy = None
        self._visual_last_tracks = {}
        self._visual_drops = {}
        self._visual_last_time = None
        self._visual_run_id = None
        self._console_reception_active = None
        self._console_drop_deadlines = {}
        self._console_pause_started = None
        self._console_paused_total = 0.
        self._console_reports_completed = False
        self._console_report_anchor = None
        self._console_report_clock_advances = False
        self._console_report_rate = 1.0
        self._console_report_next_expiry = None
        self._console_report_run_key = None
        self._editing_enabled = None
        self._presentation_time = None
        self._received_coverage_ids = set()
        self._show_received_coverage = False
        self._origin_marker = None
        self._index_result = None
        self._indexed_report_length = 0
        self._reports_by_id = {}
        self._reception_keys = []
        self._report_key_by_id = {}
        self._history_by_track = {}
        self._history_active = set()
        self._indexed_snapshot_length = 0
        self._background_signature = None
        self._background_pool_keys = set()
        self.measurements = []
        self._next_measurement = 1
        self._picker = None
        self._closing = False
        self._drawing = False
        self._dragging_object = None
        self._batch_depth = 0
        self._refresh_pending = False
        self._atlas = None
        self._atlas_projection_key = None
        self._atlas_projected = []
        self._atlas_display_lines = []
        self._presentation_timer = QtCore.QTimer(self)
        self._presentation_timer.setSingleShot(True)
        self._presentation_timer.timeout.connect(self.refresh)
        self._pending_camera = None
        self._camera_restore_geometry = None
        self._camera_restore_attempts = 0
        self._camera_restore_timer = QtCore.QTimer(self)
        self._camera_restore_timer.setSingleShot(True)
        self._camera_restore_timer.setInterval(25)
        self._camera_restore_timer.timeout.connect(self._settle_camera_restore)
        self.setAspectLocked(True)
        self.getAxis("bottom").enableAutoSIPrefix(False)
        self.getAxis("left").enableAutoSIPrefix(False)
        self.showGrid(x=True, y=True, alpha=0.17)
        self.enableAutoRange(x=False, y=False)
        self.setXRange(-500, 2500)
        self.setYRange(-500, 2000)
        self.getViewBox().sigRangeChanged.connect(self._view_changed)
        self.getViewBox().sigRangeChangedManually.connect(self._cancel_camera_restore)
        self.getViewBox().sigResized.connect(self._camera_layout_changed)
        self.scene().sigMouseClicked.connect(self._scene_clicked)
        self.scene().sigMouseMoved.connect(self._mouse_moved)
        self._attribution = QtWidgets.QLabel(self)
        self._attribution.setStyleSheet("background: rgba(9,20,29,200); color: #e4edf3; padding: 2px; font-size: 11px;")
        self._attribution.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self._attribution.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextBrowserInteraction)
        self._attribution.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.NoContextMenu)
        self._attribution.setOpenExternalLinks(True)
        self._attribution_natural_width = 0
        self._attribution_size_key = None
        self._legend = _MapLegend(self)
        self._legend.setStyleSheet(LEGEND_STYLE)
        self._legend.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._legend.setMaximumWidth(LEGEND_WIDTH)
        self._legend_fits = False
        self._legend_popup = None
        self._auto_fit_button = self._overlay_button("A", "mapAutoFit")
        self._auto_fit_button.clicked.connect(self.auto_fit)
        self._legend_button = self._overlay_button("L", "mapLegendToggle")
        self._legend_button.setCheckable(True)
        self._legend_button.clicked.connect(self._legend_clicked)
        for target in (self, self.viewport(), self.scene(), self._legend, self._attribution):
            target.installEventFilter(self)
        self.retranslate()

    def _overlay_button(self, text, name):
        button = QtWidgets.QToolButton(self)
        button.setText(text)
        button.setObjectName(name)
        button.setFixedSize(MAP_CONTROL_SIZE, MAP_CONTROL_SIZE)
        button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
        button.setStyleSheet(MAP_CONTROL_STYLE)
        return button

    def retranslate(self):
        if self._picker is not None:
            self._picker.close()
        self._update_axis_units()
        self._refresh_legend()
        self._auto_fit_button.setAccessibleName(tr("Auto fit"))
        self._auto_fit_button.setToolTip(tr("Auto fit"))
        self.refresh()

    def _update_legend_visibility(self):
        wanted = self.preferences["show_legend"]
        self._legend_button.setVisible(not self._simulator_context)
        self._legend_button.setChecked(wanted)
        label = ("Open map legend" if not self._legend_fits
                 else "Hide map legend" if wanted else "Show map legend")
        self._legend_button.setAccessibleName(tr(label))
        self._legend_button.setToolTip(tr(label))
        self._legend.setVisible(not self._simulator_context and self._legend_fits
                                and wanted and bool(self._legend._groups))
        if self._legend_popup is not None:
            self._legend_popup_preference.setText(tr("Show legend on the map"))
            with QtCore.QSignalBlocker(self._legend_popup_preference):
                self._legend_popup_preference.setChecked(wanted)
            if self._simulator_context or self._legend_fits:
                self._legend_popup.hide()

    def _set_legend_preference(self, checked):
        if checked != self.preferences["show_legend"]:
            self.set_preferences({"show_legend": checked})
            self.legend_visibility_changed.emit(checked)

    def _legend_clicked(self, checked):
        if self._legend_fits:
            self._set_legend_preference(checked)
            return
        self._legend_button.setChecked(self.preferences["show_legend"])
        if self._legend_popup is None:
            self._legend_popup = QtWidgets.QMenu(self)
            content = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(content)
            self._legend_popup_view = _MapLegend(content)
            self._legend_popup_view.setStyleSheet(LEGEND_STYLE)
            layout.addWidget(self._legend_popup_view)
            self._legend_popup_preference = QtWidgets.QCheckBox(content)
            self._legend_popup_preference.toggled.connect(self._set_legend_preference)
            layout.addWidget(self._legend_popup_preference)
            action = QtWidgets.QWidgetAction(self._legend_popup)
            action.setDefaultWidget(content)
            self._legend_popup.addAction(action)
        screen_width = self.screen().availableGeometry().width()
        self._legend_popup_view.setMaximumWidth(max(110, min(LEGEND_WIDTH, screen_width-40)))
        self._refresh_legend()
        self._update_legend_visibility()
        self._legend_popup.setTitle(tr("Map legend"))
        self._legend_popup.setAccessibleName(tr("Map legend"))
        anchor = self._legend_button.mapToGlobal(QtCore.QPoint(0, -self._legend_popup.sizeHint().height()))
        self._legend_popup.popup(anchor)

    def _update_axis_units(self):
        unit = self.preferences["distance_unit"]
        technical = self.preferences.get('coordinate_format') == 'ENU'
        for position, label in (("bottom", "East"), ("left", "North")):
            self.getAxis(position).setScale(1/DISTANCE_FACTORS[unit])
            self.setLabel(position, tr(label), units=unit)
            self.showAxis(position, show=technical)

    def _refresh_legend(self):
        groups = []
        if self._layer("sensors"):
            entries = [(symbol, SOURCE_COLORS[kind], True, tr(title))
                       for kind, symbol, title in (("radar", "t", "Radar"), ("ais", "s", "AIS"), ("eoir", "t1", "EO/IR"))
                       if self._layer(kind)]
            if entries:
                groups.append((tr("Sensors"), entries))
        if self._layer("observations"):
            entries = [("ray" if kind == "eoir" else SOURCE_SYMBOLS[kind], SOURCE_COLORS[kind], True, tr(title))
                       for kind, title in (("radar", "Radar"), ("ais", "AIS"), ("eoir", "EO/IR"))
                       if self._layer(kind) and kind in (self.preferences.get("source_filters") or SOURCE_SYMBOLS)]
            if entries:
                groups.append((tr("Reports"), entries))
        if self._layer("tracks"):
            entries = []
            for layer, confirmed, predicted, label in (
                    ("candidates", False, False, "Candidate"),
                    ("confirmed", True, False, "Updated"),
                    ("predictions", True, True, "Prediction")):
                if self._layer(layer):
                    symbol, color, filled, secondary = track_appearance(confirmed, predicted=predicted)
                    entries.append(("prediction" if secondary else symbol, color, filled, tr(label)))
            if self._track_status_policy is not None:
                symbol, color, filled, _ = track_appearance(True, lost=True)
                entries.extend(((symbol, color, filled, tr("LOST")),
                                ("x", TRACK_DROP, False, tr("DROP"))))
            if entries:
                groups.append((tr("Tracks"), entries))
        reference = None
        if self._editing_enabled or self._reference_visible():
            reference = (tr("Reference"), [("t", "#f1a1ce", False, tr("Vessel"))])
        self._legend.set_entries(groups, reference)
        if self._legend_popup is not None:
            self._legend_popup_view.set_entries(groups, reference)

    def set_preferences(self, values):
        previous = deepcopy(self.preferences)
        values = deepcopy(values)
        if "measurement_units" in values and "distance_unit" not in values:
            values["distance_unit"] = values["measurement_units"]
        if "distance_unit" in values:
            values["measurement_units"] = values["distance_unit"]
        if "layers" in values:
            self.preferences["layers"].update(values.pop("layers"))
        self.preferences.update(values)
        self.preferences["coordinate_format"] = display_coordinate_format(self.preferences["coordinate_format"])
        if (self.preferences['distance_unit'], self.preferences['coordinate_format']) != (previous['distance_unit'], previous['coordinate_format']):
            self._update_axis_units()
        if not self.preferences.get("status_filters"):
            self.preferences["status_filters"] = list(STATUS_STYLES)
        if not self.preferences.get("source_filters"):
            self.preferences["source_filters"] = ["radar", "ais", "eoir"]
        self.preferences["vector_seconds"] = max(0.0, min(3600.0, float(self.preferences["vector_seconds"])))
        self.preferences["symbol_size"] = max(3.0, min(40.0, float(self.preferences["symbol_size"])))
        if self.interaction_mode == 'create_vessel_vector' and self.preferences['vector_seconds'] <= 0:
            self.cancel_active_tool()
        if self.preferences != previous:
            if self.preferences.get("evaluation_mode") != previous.get("evaluation_mode"):
                self.retranslate()
            else:
                self.refresh()

    def set_interaction_mode(self, mode):
        if mode == 'create_vessel_vector':
            if not self._editing_enabled or not self._simulator_context:
                raise ValueError('Vessel-vector creation is available only in the stopped simulator editor.')
            if self.preferences['vector_seconds'] <= 0:
                raise ValueError(tr('Set a positive velocity-vector horizon in Preferences before drawing a vessel.'))
        if mode == self.interaction_mode:
            self._apply_interaction_cursor()
            return
        self._cancel_drag_locks()
        self._clear_hover_text()
        self.interaction_mode = mode
        self._measurement_start = None
        self._measurement_preview = None
        self._vessel_vector_start = self._vessel_vector_end = None
        self._vector_edit_anchor = None
        self._apply_interaction_cursor()
        self.refresh()
        self.tool_instruction_changed.emit(self.tool_instruction)
        if mode == "select":
            # GraphicsView restores its pre-click cursor after a tool callback.
            QtCore.QTimer.singleShot(0, self._apply_interaction_cursor)

    @property
    def tool_instruction(self):
        if self._editor_gesture and self._editor_gesture["kind"] in {"sensor_heading", "sensor_fov"}:
            return tr("Sensor sector · Drag: preview · Release: apply · Esc: cancel")
        mode = self.interaction_mode
        if mode in {"select", "editor", "edit"} and self._route_preview:
            return tr("Route preview · Confirm in Routes · Esc: cancel")
        if mode == 'create_vessel_vector':
            if self._vector_edit_anchor is not None:
                return tr("Edit velocity · Middle: drag · Right: apply · Esc: cancel · Arrow = {seconds:g} s of travel", seconds=self.preferences['vector_seconds'])
            return tr('Vessel vector · Middle: drag · Right: create · Esc: cancel · Arrow = {seconds:g} s of travel',
                      seconds=self.preferences['vector_seconds'])
        if mode == 'measure':
            return tr('Measure · Middle: start · Right: confirm · Esc: cancel')
        if mode.startswith('annotation_'):
            kind = mode.removeprefix('annotation_').capitalize()
            return tr(kind)+' · '+tr('Left: points · Right/Enter: finish · Esc: cancel')
        if mode in {'route_draw', 'route_freehand'}:
            return tr('Route')+' · '+tr('Left: points · Right/Enter: finish · Esc: cancel')
        if mode == 'select_origin':
            return tr('Select origin · Click the map · Esc: cancel')
        if mode not in {'select', 'editor', 'edit'}:
            return tr('Click to place · Esc: cancel')
        return ''

    def set_vector_edit_anchor(self, east, north):
        """Reuse the creation gesture while fixing an existing vessel position."""
        if self.interaction_mode != "create_vessel_vector" or not self._editing_enabled:
            raise ValueError("Arm the stopped simulator vector tool before fixing its anchor.")
        point = (float(east), float(north))
        if not all(math.isfinite(value) for value in point):
            raise ValueError("The vector anchor must be finite.")
        self._vector_edit_anchor = point
        self._vessel_vector_start = self._vessel_vector_end = point
        self.tool_instruction_changed.emit(self.tool_instruction)
        self.refresh()

    def set_received_coverage(self, visible, source_ids=None):
        """Display only coverage explicitly decoded from received StatusReports."""
        self._show_received_coverage = bool(visible)
        if source_ids is not None:
            self._received_coverage_ids = set(source_ids)
        self.refresh()

    def set_origin_marker(self, point=None):
        self._origin_marker = None if point is None else tuple(point)
        self.refresh()

    def _apply_interaction_cursor(self):
        shape = QtCore.Qt.CursorShape.ArrowCursor if self.interaction_mode in {"select", "editor", "edit"} else QtCore.Qt.CursorShape.CrossCursor
        self.setCursor(shape)
        self.viewport().setCursor(shape)
        self.getViewBox().setCursor(shape)
        for item in self._item_pool.values():
            self._apply_item_cursor(item)

    def _apply_item_cursor(self, item):
        if getattr(item, "_map_cursor_mode", None) == self.interaction_mode:
            return
        for current in (item, *item.childItems()):
            if not hasattr(current, "_map_normal_cursor"):
                current._map_normal_cursor = current.cursor() if current.hasCursor() else None
            if self.interaction_mode in {"select", "editor", "edit"}:
                if current._map_normal_cursor is None:
                    current.unsetCursor()
                else:
                    current.setCursor(current._map_normal_cursor)
            else:
                current.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        item._map_cursor_mode = self.interaction_mode

    def set_editing_enabled(self, enabled):
        if self._editing_enabled != bool(enabled):
            self._editing_enabled = bool(enabled)
            if not self._editing_enabled:
                self._editable_selection = []
                self.selected_sensor = None
                self._editor_gesture = None
                if self.interaction_mode == 'create_vessel_vector':
                    self.cancel_active_tool()
            self.refresh()

    def set_display_aliases(self, enabled=True, aliases=None):
        if aliases is not None:
            self._aliases = aliases
        self._display_aliases = bool(enabled)
        self.refresh()

    def display_track_identifier(self, identifier):
        # Trace identity is canonical in the tracker, recording and interface.
        return identifier

    def display_vessel_identifier(self, identifier):
        vessel = next((v for v in self.configuration.vessels if v.truth_id == identifier), None) if self.configuration else None
        name = str(getattr(vessel, "display_name", None) or "").strip()
        return name or (self._aliases.vessel(identifier) if self._display_aliases else identifier)

    def set_reference_visibility(self, visible):
        """Explicit reference overlay control, independent of simulator editing.

        ``None`` restores the ordinary map preference policy. Editing the
        simulator still shows its private objects, independently of this layer.
        """
        value = None if visible is None else bool(visible)
        if value != self._reference_visibility:
            self._reference_visibility = value
            self.refresh()

    def set_simulator_context(self, enabled=True):
        """Adapt presentation to the simulator without changing reference availability."""
        if self._simulator_context != bool(enabled):
            self._simulator_context = bool(enabled)
            self.retranslate()

    def set_track_status_policy(self, prediction_cycles=3, lost_cycles=1, drop_seconds=5, lost_seconds=None):
        """Opt-in UI states. This method cannot alter the tracker or its timeout."""
        if prediction_cycles is None:
            self._track_status_policy = None
            self._visual_last_tracks.clear()
            self._visual_drops.clear()
            self._console_drop_deadlines.clear()
            self.refresh()
            return
        if (not isinstance(prediction_cycles, int) or isinstance(prediction_cycles, bool) or prediction_cycles < 0
                or not isinstance(lost_cycles, int) or isinstance(lost_cycles, bool) or lost_cycles < 1
                or not math.isfinite(drop_seconds) or drop_seconds < 0
                or lost_seconds is not None and (not math.isfinite(lost_seconds) or lost_seconds < 0)):
            raise ValueError("Track display cycles must be non-negative integers, with at least one LOST cycle and non-negative DROP duration.")
        policy = {"prediction_cycles": prediction_cycles, "lost_cycles": lost_cycles, "drop_seconds": float(drop_seconds),
                  "lost_seconds": None if lost_seconds is None else float(lost_seconds)}
        if policy == self._track_status_policy:
            return
        previous_duration = self._track_status_policy['drop_seconds'] if self._track_status_policy else policy['drop_seconds']
        self._track_status_policy = policy
        for number, (track, dropped, _, recorded_duration) in self._visual_drops.items():
            if recorded_duration is None:
                self._visual_drops[number] = (track, dropped, dropped+policy["drop_seconds"], None)
                if number in self._console_drop_deadlines:
                    self._console_drop_deadlines[number] += policy["drop_seconds"]-previous_duration
        self._update_visual_tracks()
        self.refresh()

    def _track_policy_thresholds(self):
        # Display thresholds use seconds, independent of the publication interval.
        period = 5.0
        timeout = self.configuration.tracking.timeout if self.configuration else 25.0
        policy = self._track_status_policy
        # A longer requested LOST phase may start earlier, never extend filter life.
        reserve = (policy["lost_cycles"]-1)*period if policy["lost_seconds"] is None else max(0.0, policy["lost_seconds"]-period)
        latest_start = max(0.0 if policy["lost_seconds"] is None else period, timeout-reserve)
        return period, timeout, min((policy["prediction_cycles"]+1)*period, latest_start)

    def track_status_policy_description(self):
        if self._track_status_policy is None:
            return ""
        return tr("Activity uses the age of the last valid position update. Projecting a state to the publication time does not change that age.")

    def display_track_status(self, track, now=None):
        if self._track_status_policy is None:
            return track.status
        if not track.confirmed:
            return "Candidate"
        clock = self.presentation_now if now is None else float(now)
        deadlines = self._maintenance_for_track(track)
        if deadlines is not None:
            # Use the published phase for current captures. Between frames the
            # display clock can advance before measurements have been resolved.
            if now is None and track.kinematic_supports:
                clock = track.time
            return {"updated": "Updated", "prediction": "Prediction", "lost": "LOST",
                    "candidate": "Candidate"}[maintenance_phase(deadlines, clock, track.confirmed)]
        age = max(0.0, clock-track.last_kinematic_at)
        period, _, lost = self._track_policy_thresholds()
        if self._track_status_policy["lost_seconds"] != 0 and age >= lost-1e-9:
            return "LOST"
        return "Updated" if age < period-1e-9 else "Prediction"

    def _maintenance_for_track(self, track):
        deadlines = getattr(track, "maintenance", None)
        if deadlines is None and self.configuration and self.configuration.temporal_mode == "available":
            # Early available recordings have an origin but no stored deadlines.
            # Reconstruct their display from that origin and the shared policy.
            return maintenance_deadlines(track.last_kinematic_at, self.configuration.tracking.timeout)
        return deadlines

    def _update_visual_tracks(self, drop_sources=()):
        if self._track_status_policy is None or self.snapshot is None:
            return
        time = self.snapshot.time
        run_id = (getattr(self.result, "run_id", None), getattr(self.snapshot, "execution_id", None))
        rewound = self._visual_last_time is not None and time < self._visual_last_time-1e-9
        changed_execution = run_id != self._visual_run_id
        if rewound or changed_execution:
            self._visual_last_tracks.clear()
            self._visual_drops.clear()
            self._console_drop_deadlines.clear()
        current = {track.number: track for track in self.snapshot.tracks}
        if self._visual_last_time is None or time != self._visual_last_time or run_id != self._visual_run_id:
            _, timeout, _ = self._track_policy_thresholds()
            period = self.configuration.fusion_period if self.configuration else 5.0
            start = self.configuration.fusion_start if self.configuration else 0.0
            previous = dict(self._visual_last_tracks)
            if self.result is not None and (self._visual_last_time is None or rewound or changed_execution
                                            or time-self._visual_last_time > period+1e-9):
                # Bounded history hydration makes a replay seek use the last published
                # position, without rescanning a complete recording or using future frames.
                frames = self.result.snapshots
                end = min(self.frame_index+1 if self.frame_index >= 0 else len(frames), len(frames))
                count = min(200, max(2, math.ceil((timeout+self._track_status_policy["drop_seconds"])/period)+2))
                for index in range(max(0, end-count), end):
                    prior = frames[index]
                    if (prior.time <= time+1e-9 and
                            getattr(prior, "execution_id", None) == getattr(self.snapshot, "execution_id", None)):
                        for track in prior.tracks:
                            if track.confirmed and (track.number not in previous or previous[track.number].time < track.time):
                                previous[track.number] = track
                previous = dict(sorted(previous.items(), key=lambda item: item[1].time)[-200:])
            for track in drop_sources:
                if track.number not in previous or previous[track.number].time < track.time:
                    previous[track.number] = track
            expiry_events = {}
            for event in getattr(self.result, "control_messages", ()):
                if (event.get("kind") != "track_expired" or
                        event.get("execution_id", run_id[1]) != run_id[1]):
                    continue
                number = event["track_number"]
                track = previous.get(number)
                if track and track.time <= event["time"] <= time+1e-9:
                    existing = expiry_events.get(number)
                    if existing is None or event["time"] < existing["time"]:
                        expiry_events[number] = event
            for number, track in previous.items():
                if number not in current and track.confirmed:
                    # Preserve the event clock independently of replay seeks and publication intervals.
                    event = expiry_events.get(number)
                    deadline = getattr(track, "maintenance", None)
                    expiry_cycle = (event["time"] if event else deadline["drop_at"] if deadline else
                                    start+(math.floor((track.last_kinematic_at+timeout-start)/period+1e-9)+1)*period)
                    if expiry_cycle > time+1e-9:
                        continue
                    dropped_at = max(track.time, expiry_cycle)
                    recorded_duration = event.get("visual_lifetime_s") if event else None
                    duration = self._track_status_policy["drop_seconds"] if recorded_duration is None else recorded_duration
                    self._visual_drops[number] = (track, dropped_at, dropped_at+duration, recorded_duration)
            self._visual_last_tracks = dict(list(current.items())[-200:])
            self._visual_last_time, self._visual_run_id = time, run_id
        for number in current:
            self._visual_drops.pop(number, None)
            self._console_drop_deadlines.pop(number, None)
        self._prune_visual_drops()

    def _prune_visual_drops(self):
        clock = self.presentation_now
        wall = self._console_visual_now()
        if self._console_reception_active is not None:
            for number, record in self._visual_drops.items():
                self._console_drop_deadlines.setdefault(number, wall+max(0., record[2]-clock))
        self._visual_drops = {number: record for number, record in self._visual_drops.items()
                             if clock < record[2]-1e-9 and
                             (self._console_reception_active is None or wall < self._console_drop_deadlines[number]-1e-9)}
        if len(self._visual_drops) > 200:
            self._visual_drops = dict(sorted(self._visual_drops.items(), key=lambda item: item[1][1])[-200:])
        self._console_drop_deadlines = {number: deadline for number, deadline in self._console_drop_deadlines.items()
                                       if number in self._visual_drops}

    def _console_visual_now(self):
        now = self._console_pause_started if self._console_pause_started is not None else time.monotonic()
        return now-self._console_paused_total

    def _schedule_console_drop_expiry(self):
        if self._console_reception_active is not None and self._console_pause_started is None:
            deadlines = list(self._console_drop_deadlines.values())
            if (self._console_reports_completed and not self._console_report_clock_advances
                    and self._console_report_next_expiry is not None):
                # Refresh the fade at least once per logical second while
                # the receiver is waiting and supplies no display updates.
                deadlines.append(min(self._console_report_next_expiry,
                                     self._console_visual_now()+1./self._console_report_rate))
            if not deadlines:
                return
            remaining = min(deadlines)-self._console_visual_now()
            self._presentation_timer.start(min(2_147_483_647, max(1, math.ceil(remaining*1000))))

    def _observation_display_now(self):
        """Recent-report lifetime only; reception and scientific time are intact."""
        if (not self._console_reports_completed or self._console_report_clock_advances
                or self._console_report_anchor is None):
            return self.presentation_now
        logical, visual = self._console_report_anchor
        return max(self.presentation_now, logical+(self._console_visual_now()-visual)*self._console_report_rate)

    def set_console_reception_active(self, active, *, paused=False, completed=False,
                                     clock_advancing=False, rate=None, clock_time=None):
        """Coordinate only Console display lifetimes, including a frozen tail.

        This is a display deadline, not a second simulation clock. Other layers,
        track state, metrics and replay continue to use their scientific times.
        The live clock ages observations while maintenance or reception advances.
        Once it stops, continue the same visual time budget from its final tick
        at the last rate. Analysis has its own selected recorded instant.
        """
        active = bool(active)
        paused = bool(paused)
        completed = bool(completed)
        clock_advancing = bool(completed and clock_advancing)
        rate = float(rate) if rate else self._console_report_rate
        if (active == self._console_reception_active and paused == (self._console_pause_started is not None)
                and completed == self._console_reports_completed
                and clock_advancing == self._console_report_clock_advances and rate == self._console_report_rate):
            return
        visual_time = self._observation_display_now()
        now = time.monotonic()
        if paused and self._console_pause_started is None:
            self._console_pause_started = now
        elif not paused and self._console_pause_started is not None:
            self._console_paused_total += now-self._console_pause_started
            self._console_pause_started = None
        self._console_reception_active = active
        if not completed or clock_advancing:
            self._console_report_anchor = None
        elif self._console_report_anchor is None or rate != self._console_report_rate:
            if clock_time is not None:
                visual_time = max(visual_time, clock_time)
            self._console_report_anchor = (visual_time, self._console_visual_now())
        self._console_reports_completed = completed
        self._console_report_clock_advances = clock_advancing
        self._console_report_rate = rate
        self.refresh()

    def dropped_track_marks(self):
        """Immutable snapshots retained solely for drawing, never returned as active tracks."""
        self._prune_visual_drops()
        return tuple(record[:3] for record in self._visual_drops.values())

    def set_route_visibility(self, mode, vessel_id=""):
        if mode not in {"all", "selected", "none"}:
            raise ValueError("Route visibility must be all, selected or none.")
        self._route_visibility, self._route_vessel_id = mode, vessel_id or None
        self.refresh()

    def set_route_visibility_selection(self, policy):
        mode = policy.get("mode", "selected")
        if mode not in {"all", "selected", "custom", "none"}:
            raise ValueError("Route visibility must be all, selected, custom or none.")
        self._route_visibility = mode
        self._route_vessel_id = policy.get("selected")
        self._route_visible_ids = set(policy.get("visible_ids", ()))
        self.refresh()

    def set_route_preview(self, points, cursor=None):
        self._route_preview = [tuple(point) for point in points]
        self._route_cursor = tuple(cursor) if cursor is not None else None
        self.refresh()
        self.tool_instruction_changed.emit(self.tool_instruction)

    def clear_route_preview(self):
        self._route_preview = []
        self._route_cursor = None
        self.refresh()
        self.tool_instruction_changed.emit(self.tool_instruction)

    def set_editable_selection(self, selection):
        available = editable_positions(self.configuration) if self.configuration else {}
        values = sorted({tuple(value) for value in selection} & available.keys())
        sensor = next((identifier for kind, identifier in values if kind == "sensor"), None)
        if values != self._editable_selection or sensor != getattr(self, "selected_sensor", None):
            self._editable_selection = values
            self.selected_sensor = sensor
            self.refresh()

    def _select_editable(self, values, additive=False):
        selected = set(self._editable_selection) if additive else set()
        for value in values:
            key = tuple(value)
            if additive and key in selected:
                selected.remove(key)
            else:
                selected.add(key)
        self.set_editable_selection(selected)
        self.editable_selection_changed.emit(list(self._editable_selection))

    def _editor_drag(self, event):
        """Rectangle select and group translation apply only to simulator objects."""
        if not self._editing_enabled or self.configuration is None or event.button() != QtCore.Qt.MouseButton.LeftButton:
            return False
        if self.interaction_mode not in {"select", "edit", "editor"}:
            return False
        view = self.getViewBox()
        if event.isStart():
            start_scene = event.buttonDownScenePos()
            start = view.mapSceneToView(start_scene)
            sensor = self._sector_sensor()
            sector_kind = None
            if sensor is not None:
                if event.modifiers() & QtCore.Qt.KeyboardModifier.AltModifier:
                    sector_kind = "sensor_heading"
                elif any(math.hypot(view.mapViewToScene(QtCore.QPointF(*point)).x()-start_scene.x(),
                                    view.mapViewToScene(QtCore.QPointF(*point)).y()-start_scene.y()) <= 10
                         for point in self._sector_handles(sensor)):
                    sector_kind = "sensor_fov"
            if sector_kind:
                self._editor_gesture = {"kind": sector_kind, "sensor": sensor.source_id,
                    "start": (start.x(), start.y()), "current": (start.x(), start.y()),
                    "heading": sensor.heading_deg, "fov": sensor.fov_deg}
                self.tool_instruction_changed.emit(self.tool_instruction)
            else:
                self._start_editor_move(start_scene, start, event.modifiers())
        if self._editor_gesture is None:
            return False
        point = view.mapSceneToView(event.scenePos())
        self._editor_gesture["current"] = (point.x(), point.y())
        gesture = self._editor_gesture
        if gesture["kind"] in {"sensor_heading", "sensor_fov"}:
            sensor = next((item for item in self.configuration.sensors if item.source_id == gesture["sensor"]), None)
            if sensor is not None:
                distance, heading = distance_bearing((sensor.east, sensor.north), gesture["current"])
                if distance > max(view.viewPixelSize()) * 2:
                    if gesture["kind"] == "sensor_heading":
                        gesture["heading"] = heading
                    else:
                        separation = abs((heading - sensor.heading_deg + 180) % 360 - 180)
                        gesture["fov"] = max(.001, min(360.0, 2 * separation))
        event.accept()
        if event.isFinish():
            gesture, self._editor_gesture = self._editor_gesture, None
            start, end = gesture["start"], gesture["current"]
            if gesture["kind"] == "sensor_heading":
                self.sensor_orientation_requested.emit(gesture["sensor"], gesture["heading"])
            elif gesture["kind"] == "sensor_fov":
                self.sensor_fov_requested.emit(gesture["sensor"], gesture["fov"])
            elif gesture["kind"] == "rectangle":
                area = QtCore.QRectF(QtCore.QPointF(*start), QtCore.QPointF(*end)).normalized()
                values = [key for key, value in editable_positions(self.configuration).items()
                          if area.contains(QtCore.QPointF(*value)) and (key[0] != "waypoint" or self._route_visible(key[1].rsplit(":", 1)[0]))]
                self._select_editable(values, gesture["additive"])
            elif self._editable_selection:
                self.editable_move_requested.emit(list(self._editable_selection), end[0]-start[0], end[1]-start[1])
            self.tool_instruction_changed.emit(self.tool_instruction)
        self.refresh()
        return True

    def _start_editor_move(self, start_scene, start, modifiers):
        """Ordinary selection/translation is separate from sector transactions."""
        hits = [(distance, hit) for distance, hit in self._nearby(start_scene, 10, selection=True)
                if hit in editable_positions(self.configuration)]
        hit = hits[0][1] if hits else None
        if hit is not None:
            if hit not in self._editable_selection:
                self._select_editable([hit])
            self._editor_gesture = {"kind": "move", "start": (start.x(), start.y()), "current": (start.x(), start.y())}
        else:
            self._editor_gesture = {"kind": "rectangle", "start": (start.x(), start.y()), "current": (start.x(), start.y()),
                                    "additive": bool(modifiers & QtCore.Qt.KeyboardModifier.ControlModifier)}

    def _sector_sensor(self):
        if not self._editing_enabled or not self._simulator_context or self.configuration is None or len(self._editable_selection) != 1:
            return None
        kind, identifier = self._editable_selection[0]
        if kind != "sensor" or not self._layer("sensors") or not self._layer("coverage"):
            return None
        return next((item for item in self.configuration.sensors
                     if item.source_id == identifier and item.enabled and item.kind in {"radar", "eoir"} and self._layer(item.kind)), None)

    def _sector_geometry(self, sensor):
        gesture = self._editor_gesture
        if gesture and gesture.get("sensor") == sensor.source_id:
            return gesture["heading"], gesture["fov"]
        return sensor.heading_deg, sensor.fov_deg

    def _sector_handles(self, sensor):
        heading, fov = self._sector_geometry(sensor)
        east, north = self._editable_display_position("sensor", sensor.source_id,
                                                     (sensor.east, sensor.north))
        radius = min(sensor.max_range_m, max(self.getViewBox().viewPixelSize()) * 85)
        return [(east + radius * math.sin(math.radians(angle)),
                 north + radius * math.cos(math.radians(angle)))
                for angle in (heading - fov / 2, heading + fov / 2)]

    def _editable_display_position(self, kind, identifier, point):
        gesture = self._editor_gesture
        selected = (kind, identifier) in self._editable_selection
        if kind == "waypoint":
            selected = selected or ("vessel", identifier.rsplit(":", 1)[0]) in self._editable_selection
        if (self._simulator_context and gesture and gesture["kind"] == "move"
                and selected):
            return (point[0]+gesture["current"][0]-gesture["start"][0],
                    point[1]+gesture["current"][1]-gesture["start"][1])
        return point

    def _route_visible(self, vessel_id):
        return (self._route_visibility == "all" or self._route_visibility == "selected" and vessel_id == self._route_vessel_id
                or self._route_visibility == "custom" and vessel_id in self._route_visible_ids)

    def set_clock_time(self, time):
        value = None if time is None else float(time)
        if value != self._presentation_time:
            self._presentation_time = value
            self.refresh()

    @property
    def presentation_now(self):
        return self._presentation_time if self._presentation_time is not None else self.snapshot.time if self.snapshot else 0.0

    def note_report_updates(self, records):
        """Index only changed received reports; called by the controller's UI cache."""
        for report in records:
            previous = self._report_key_by_id.get(report.report_id)
            current = None if report.received_at is None else (report.received_at, report.observed_at, report.report_id)
            if previous != current:
                if previous is not None:
                    position = bisect_left(self._reception_keys, previous)
                    if position < len(self._reception_keys) and self._reception_keys[position] == previous:
                        self._reception_keys.pop(position)
                if current is not None:
                    if not self._reception_keys or current >= self._reception_keys[-1]:
                        self._reception_keys.append(current)
                    else:
                        insort(self._reception_keys, current)
                    self._report_key_by_id[report.report_id] = current
            self._reports_by_id[report.report_id] = report

    def _update_history_indexes(self):
        if self.result is not self._index_result:
            self._index_result = self.result
            self._indexed_report_length = self._indexed_snapshot_length = 0
            self._reports_by_id.clear()
            self._report_tooltip_cache.clear()
            self._reception_keys.clear()
            self._report_key_by_id.clear()
            self._history_by_track.clear()
            self._history_active.clear()
        if self.result is None:
            return
        reports = self.result.reports
        if len(reports) > self._indexed_report_length:
            self.note_report_updates(reports[self._indexed_report_length:])
            self._indexed_report_length = len(reports)
        frames = self.result.snapshots
        for frame in frames[self._indexed_snapshot_length:]:
            execution = getattr(frame, "execution_id", None)
            current = {(execution, track.number) for track in frame.tracks}
            for key in self._history_active-current:
                self._history_by_track.setdefault(key, []).append((frame.time, None))
            for track in frame.tracks:
                self._history_by_track.setdefault((execution, track.number), []).append((frame.time, track.state))
            self._history_active = current
        self._indexed_snapshot_length = len(frames)

    def set_live_truth(self, truth):
        available = truth is not None
        truth = tuple(truth) if available else ()
        if truth == self.live_truth and available == self._live_truth_available:
            return
        changed_points = truth != self.live_truth
        self.live_truth = truth
        self._live_truth_available = available
        if changed_points or self.snapshot is not None and self.snapshot.truth:
            self.refresh()

    def set_visual_reference(self, truth, *, presented_at=None):
        """Update an available evaluation overlay without redrawing tracking.

        The caller supplies an already committed reference at its displayed
        instant. This method does not predict a world, advance the map's
        scientific clock or modify a recorded publication. An empty tuple
        explicitly hides the current reference; None retains recorded fallback.
        """
        available = truth is not None
        points = tuple(truth) if available else ()
        stamp = None if presented_at is None else float(presented_at)
        if stamp is not None and not math.isfinite(stamp):
            raise ValueError("The displayed reference time must be finite.")
        self.reference_presented_at = stamp
        if points == self.live_truth and available == self._live_truth_available:
            return
        self.live_truth, self._live_truth_available = points, available
        if (self._closing or self._editing_enabled or self._batch_depth or self._drawing
                or self._dragging_object is not None or self._refresh_pending
                or not self.items_by_layer):
            self.refresh()
            return
        self._drawing = True
        try:
            # Reference glyphs have their own pooled layer. Keep source reports,
            # estimated tracks, coverage, historical records and the camera.
            self.items_by_layer.pop("truth", None)
            self._pool_used.difference_update(key for key in self._item_pool if key[0] == "truth")
            self._pool_counters = {key: value for key, value in self._pool_counters.items()
                                   if key[0] != "truth"}
            self._point_batches.pop("truth", None)
            self._hits[:] = [hit for hit in self._hits if hit[1][0] != "vessel"]
            if self._reference_visible():
                rendered = points if available else self.snapshot.truth if self.snapshot is not None else ()
                self._draw_reference_points(rendered, editing=False, live=available)
            self._flush_primitives(only_layers={"truth"})
            for key, item in self._item_pool.items():
                if key[0] == "truth" and key not in self._pool_used:
                    item.setVisible(False)
        finally:
            self._drawing = False
            if self._refresh_pending and not self._batch_depth:
                self._presentation_timer.start(0)

    def _reference_visible(self):
        return (bool(self.preferences.get("evaluation_mode") or self._layer("truth"))
                if self._reference_visibility is None else self._reference_visibility)

    def reset_session(self, clear_measurements=True):
        """Clear session-local tools without deleting configured annotations/maps.

        Attached graphics are pooled rather than clearing/detaching the scene.
        Old target handles are reusable and read their current object identity.
        """
        with self.batch_update():
            self._cancel_camera_restore()
            if self._picker is not None:
                self._picker.close()
            self._presentation_timer.stop()
            self._cancel_drag_locks()
            self._measurement_start = self._measurement_preview = None
            self._vessel_vector_start = self._vessel_vector_end = None
            self._console_drop_deadlines.clear()
            self._console_pause_started = None
            self._console_paused_total = 0.
            self._console_reports_completed = False
            self._console_report_anchor = None
            self._console_report_clock_advances = False
            self._console_report_rate = 1.0
            self._console_report_next_expiry = self._console_report_run_key = None
            self._hovered_ray = None
            QtWidgets.QToolTip.hideText()
            self.selected_track = self.selected_report = self.selected_measurement = self.selected_annotation = None
            self._annotation_preview = None
            self._editor_gesture = None
            self._freehand_points = self._route_preview = []
            self._editable_selection = []
            self._visual_last_tracks.clear()
            self._visual_drops.clear()
            self._visual_last_time = self._visual_run_id = None
            self.live_truth = ()
            self._live_truth_available = False
            self._presentation_time = None
            self.interaction_mode = "select"
            self._apply_interaction_cursor()
            self._editing_enabled = False
            self.snapshot = self.result = None
            self.frame_index = -1
            self._index_result = None
            self._indexed_report_length = self._indexed_snapshot_length = 0
            self._reports_by_id.clear()
            self._reception_keys.clear()
            self._report_key_by_id.clear()
            self._history_by_track.clear()
            self._history_active.clear()
            if clear_measurements:
                self.measurements.clear()
                self._next_measurement = 1
                self.measurement_changed.emit([])
            for key in list(self._item_pool):
                if key[:2] == ("edit_handles", "target"):
                    target = self._item_pool.pop(key)
                    target.setVisible(False)
                    target.moving = False
                    target._object_kind = target._object_identifier = None
                    self._reusable_targets.append(target)
            self._refresh_pending = False
            self.refresh()

    def set_selected_track(self, number):
        number = number or None
        if number == self.selected_track:
            return
        self.selected_track = number
        self.refresh()

    def set_selected_report(self, report_id):
        report_id = report_id or None
        if report_id == self.selected_report:
            return
        self.selected_report = report_id
        self.refresh()

    def update_scene(self, snapshot, result, config, frame_index=-1, *, drop_sources=()):
        changed_origin = self.configuration is not None and config is not None and self._origin() != (
            config.origin_latitude, config.origin_longitude, config.origin_height)
        run_key = (getattr(result, "run_id", None), getattr(snapshot, "execution_id", None))
        if self._console_report_run_key is not None and run_key != self._console_report_run_key:
            self._console_reports_completed = False
            self._console_report_anchor = None
            self._console_report_clock_advances = False
            self._console_report_rate = 1.0
            self._console_report_next_expiry = None
        self._console_report_run_key = run_key
        self._nominal_paths = None
        self.snapshot, self.result, self.configuration = snapshot, result, config
        if self._display_aliases and config is not None:
            for vessel in config.vessels:
                self._aliases.vessel(vessel.truth_id)
        self.frame_index = frame_index
        if changed_origin:
            self._atlas_projection_key = None
            self._background_signature = None
        if result is not self._index_result:
            self._report_tooltip_cache.clear()
        self._update_history_indexes()
        self._update_visual_tracks(drop_sources)
        self.refresh()

    def _origin(self):
        if self.configuration is None:
            return (37.6, -0.98, 0.0)
        return (self.configuration.origin_latitude, self.configuration.origin_longitude, self.configuration.origin_height)

    def _layer(self, name):
        return self.preferences["layers"].get(name, True)

    def _geography_kind(self):
        return "iberia"

    @property
    def effective_geographic_provider(self):
        return self._geography_kind()

    @property
    def automatic_tooltips_enabled(self):
        return self.interaction_mode == "select" and self._dragging_object is None

    def _clear_hover_text(self):
        self._hovered_ray = None
        self.getViewBox().setToolTip("")
        QtWidgets.QToolTip.hideText()

    def eventFilter(self, watched, event):
        if watched is self and event.type() in (QtCore.QEvent.Type.DevicePixelRatioChange,
                                                 QtCore.QEvent.Type.FontChange,
                                                 QtCore.QEvent.Type.StyleChange):
            self._position_overlays()
        if watched is self.viewport() and self._native_pointer_event(event):
            return True
        if event.type() in {QtCore.QEvent.Type.MouseButtonRelease, QtCore.QEvent.Type.GraphicsSceneMouseRelease}:
            # A release outside a movable graphics item can miss its finished
            # signal. Flush once after Qt has delivered that release normally.
            if self._dragging_object is not None or self._refresh_pending:
                self._released_drag_timer.start(0)
        if event.type() in {QtCore.QEvent.Type.ToolTip, QtCore.QEvent.Type.GraphicsSceneHelp} and not self.automatic_tooltips_enabled:
            self._clear_hover_text()
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def _native_pointer_event(self, event):
        """Own a gesture from its first press, independently of scene hover.

        The six-pixel threshold is shared by selection and right-button pan.
        A pan consumes its release, so it cannot also issue a navigation order.
        """
        kind = event.type()
        if kind == QtCore.QEvent.Type.MouseButtonPress:
            button = event.button()
            vector = (button == QtCore.Qt.MouseButton.MiddleButton
                      and self.interaction_mode == 'create_vessel_vector' and self._editing_enabled)
            editor = (button == QtCore.Qt.MouseButton.LeftButton and self._editing_enabled
                      and self.interaction_mode in {"select", "edit", "editor"})
            if button != QtCore.Qt.MouseButton.RightButton and not editor and not vector:
                return False
            scene = self.mapToScene(event.position().toPoint())
            if not self.getViewBox().sceneBoundingRect().contains(scene):
                return False
            self.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
            self._clear_hover_text()
            self._pointer_gesture = {"button": button, "start_pixel": event.position(),
                "start_scene": scene, "modifiers": event.modifiers(), "dragged": False,
                "ranges": deepcopy(self.getViewBox().viewRange()),
                "scale": self.getViewBox().viewPixelSize()}
            if vector:
                point = self.getViewBox().mapSceneToView(scene)
                self._vessel_vector_start = self._vector_edit_anchor or (point.x(), point.y())
                self._vessel_vector_end = (point.x(), point.y())
                self.refresh()
            event.accept()
            return True
        gesture = self._pointer_gesture
        if gesture is None or kind not in {QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.MouseButtonRelease}:
            return False
        if kind == QtCore.QEvent.Type.MouseButtonRelease and event.button() != gesture["button"]:
            return False
        delta = event.position()-gesture["start_pixel"]
        finished = kind == QtCore.QEvent.Type.MouseButtonRelease
        starting = not gesture["dragged"] and math.hypot(delta.x(), delta.y()) >= self.drag_threshold_pixels
        gesture["dragged"] = gesture["dragged"] or starting
        scene = self.mapToScene(event.position().toPoint())
        if gesture['button'] == QtCore.Qt.MouseButton.MiddleButton and self.interaction_mode == 'create_vessel_vector':
            point = self.getViewBox().mapSceneToView(scene)
            self._vessel_vector_end = (point.x(), point.y())
            self.refresh()
        elif gesture["dragged"]:
            if gesture["button"] == QtCore.Qt.MouseButton.RightButton:
                x, y = gesture["ranges"]
                sx, sy = gesture["scale"]
                self.setRange(xRange=(x[0]-delta.x()*sx, x[1]-delta.x()*sx),
                              yRange=(y[0]+delta.y()*sy, y[1]+delta.y()*sy), padding=0)
                self.getViewBox().sigRangeChangedManually.emit(self.getViewBox().state["mouseEnabled"])
            else:
                self._editor_drag(_MapPointerEvent(gesture["button"], scene, gesture["start_scene"],
                    gesture["modifiers"], start=starting, finish=finished))
        elif finished:
            self._scene_clicked(_MapPointerEvent(gesture["button"], scene, gesture["start_scene"], gesture["modifiers"]))
        if finished:
            self._pointer_gesture = None
        event.accept()
        return True

    def _flush_released_drag(self):
        if QtWidgets.QApplication.mouseButtons() & QtCore.Qt.MouseButton.LeftButton:
            return
        self._dragging_object = None
        if self._refresh_pending:
            self.refresh()

    def _track(self, number):
        return next((track for track in self.snapshot.tracks if track.number == number), None) if self.snapshot else None

    def _pooled(self, layer, kind, factory, z=None, key=None, *, ignore_bounds=False):
        """Keep scene items attached and reuse them instead of disconnecting.

        Frame updates must not clear and detach a pyqtgraph scene while a Live
        worker is emitting. Stable handles and labels retain their callbacks;
        other primitives reuse their layer's maximum visible item slots.
        """
        if key is None:
            counter_key = (layer, kind)
            key = self._pool_counters.get(counter_key, 0)
            self._pool_counters[counter_key] = key + 1
        pool_key = (layer, kind, key)
        item = self._item_pool.get(pool_key)
        if item is None:
            item = factory()
            self._item_pool[pool_key] = item
            if item.scene() is not self.scene():
                self.addItem(item, ignoreBounds=ignore_bounds)
        self._pool_used.add(pool_key)
        if z is not None:
            item.setZValue(z)
        item.setVisible(True)
        self._apply_item_cursor(item)
        self.items_by_layer.setdefault(layer, []).append(item)
        return item

    def _line(self, layer, points, color, width=1.0, style=None):
        if not points:
            return None
        rgba = color.rgba() if isinstance(color, QtGui.QColor) else QtGui.QColor(color).rgba()
        style_code = style.value if style is not None else QtCore.Qt.PenStyle.SolidLine.value
        key = (layer, rgba, float(width), style_code)
        self._line_batches.setdefault(key, []).append(tuple((float(p[0]), float(p[1])) for p in points))
        return None

    def _point(self, layer, point, symbol, color, size=None, filled=True, hit=None, tooltip="", outline=None):
        size = self.preferences["symbol_size"] if size is None else size
        rgba = color.rgba() if isinstance(color, QtGui.QColor) else QtGui.QColor(color).rgba()
        outline_rgba = rgba if outline is None else QtGui.QColor(outline).rgba()
        signature = (float(point[0]), float(point[1]), symbol, float(size), rgba, outline_rgba, bool(filled), tooltip)
        self._point_batches.setdefault(layer, []).append(signature)
        if hit:
            self._hits.append((point, hit))
        return None

    def _flush_primitives(self, only_layers=None):
        """One scatter per layer and one curve per style, not per observation."""
        for layer, points in self._point_batches.items():
            if only_layers is not None and layer not in only_layers:
                continue
            z = (45 if layer == 'report_selection' else 42 if layer == 'truth' else
                 38 if layer in {'confirmed', 'candidates', 'predictions'} else 30)
            item = self._pooled(layer, "scatter_batch", lambda: _MapScatter(self), z)
            item.setZValue(z)
            self.items_by_layer[layer].insert(0, self.items_by_layer[layer].pop())
            signature = tuple(points)
            hoverable = self.automatic_tooltips_enabled
            if getattr(item, "_point_signature", None) != signature or getattr(item, "_hover_enabled", None) != hoverable:
                spots = []
                for east, north, symbol, size, rgba, outline, filled, tooltip in points:
                    pen_width = 1.0 if layer in {'radar', 'ais'} else 1.7
                    style_key = (rgba, outline, filled, pen_width)
                    if style_key not in self._style_cache:
                        self._style_cache[style_key] = (pg.mkPen(QtGui.QColor.fromRgba(outline), width=pen_width),
                            pg.mkBrush(QtGui.QColor.fromRgba(rgba) if filled else QtGui.QColor(0, 0, 0, 0)))
                    pen, brush = self._style_cache[style_key]
                    spots.append({"pos": (east, north), "symbol": symbol, "size": size,
                                  "pen": pen, "brush": brush, "data": tooltip})
                item.setData(spots=spots, hoverable=hoverable,
                             tip=(lambda x, y, data: data or "") if hoverable else None)
                item._hover_enabled = hoverable
                item._point_signature = signature
        for (layer, rgba, width, style), lines in self._line_batches.items():
            if only_layers is not None and layer not in only_layers:
                continue
            key = (rgba, width, style)
            z = 32 if layer == 'eoir' and width > 1 else 10
            item = self._pooled(layer, "curve_batch", pg.PlotCurveItem, z, key=key)
            self.items_by_layer[layer].insert(0, self.items_by_layer[layer].pop())
            signature = tuple(lines)
            if getattr(item, "_line_signature", None) != signature:
                x, y = [], []
                for index, points in enumerate(lines):
                    if index:
                        x.append(math.nan); y.append(math.nan)
                    x.extend(point[0] for point in points)
                    y.extend(point[1] for point in points)
                pen = pg.mkPen(QtGui.QColor.fromRgba(rgba), width=width, style=QtCore.Qt.PenStyle(style))
                item.setData(x, y, pen=pen, connect="finite")
                item._line_signature = signature

    def _label(self, layer, point, text, color="#c7d7e0", anchor=(0, 1)):
        label = self._pooled(layer, "text", pg.TextItem, 40)
        if getattr(label, "_display_text", None) != text:
            label.setText(text)
            label._display_text = text
        signature = (QtGui.QColor(color).rgba(), tuple(anchor), tuple(point))
        if getattr(label, "_label_signature", None) != signature:
            label.setColor(color)
            label.setAnchor(anchor)
            label.setPos(*point)
            label._label_signature = signature
        return label

    def _polygon(self, layer, points, fill, outline, z):
        item = self._pooled(layer, "polygon", lambda: _PolygonItem([], fill, outline), z)
        signature = (tuple(tuple(point) for point in points), QtGui.QColor(fill).rgba(), QtGui.QColor(outline).rgba())
        if getattr(item, "_geometry_signature", None) != signature:
            item.update_geometry(points, fill, outline)
            item._geometry_signature = signature
        return item

    def _draw_background(self):
        """Project only the visible offline vectors; reuse their Qt items."""
        muted = self.preferences.get("map_style") == "muted"
        sea, land, coast = ("#15242c", "#303d41", "#829b96") if muted else ("#0b1721", "#263b3c", "#86aaa1")
        if getattr(self, "_background_color", None) != sea:
            self.setBackground(sea)
            self._background_color = sea
        title = tr("Local map · WGS84")
        if getattr(self, "_background_title", None) != title:
            self.setTitle(title, color="#9fb5c5", size="11pt")
            self._background_title = title
        technical_grid = self._layer('grid') and self.preferences.get('coordinate_format') == 'ENU'
        self.showGrid(x=technical_grid, y=technical_grid, alpha=0.17)
        ranges = self.getViewBox().viewRange()
        origin = self._origin()
        pixels = max(1., self.getViewBox().rect().width())
        resolution = max(.1, (ranges[0][1]-ranges[0][0])/pixels)
        xs = [*ranges[0], sum(ranges[0])/2]
        ys = [*ranges[1], sum(ranges[1])/2]
        if ranges[0][0] <= 0 <= ranges[0][1]: xs.append(0.)
        if ranges[1][0] <= 0 <= ranges[1][1]: ys.append(0.)
        corners = [enu_to_wgs84(x, y, *origin) for x in xs for y in ys]
        bounds = (min(p[1] for p in corners), min(p[0] for p in corners),
                  max(p[1] for p in corners), max(p[0] for p in corners))
        signature = (tuple(round(v, 6) for v in bounds), round(resolution, 2), origin,
                     muted, self._layer("coast"), self._layer("geographic_labels"), language())
        if signature == self._background_signature:
            for key in self._background_pool_keys:
                item = self._item_pool.get(key)
                if item is not None:
                    item.show()
                    self._pool_used.add(key)
                    self.items_by_layer.setdefault(key[0], []).append(item)
            return
        used_before = set(self._pool_used)
        if self._layer("coast"):
            try:
                if self._atlas is None:
                    self._atlas = OfflineAtlas()
                view = self._atlas.query(bounds, resolution)
                projection_key = (signature[0], view.lod, origin)
                if projection_key != self._atlas_projection_key:
                    self._atlas_projected = []
                    for feature in view.features:
                        rings = feature.get("rings") or [feature.get("points", [])]
                        projected = []
                        for points in rings:
                            if len(points) < 2:
                                continue
                            array = np.asarray(points, dtype=float)
                            east, north = geographic_to_enu(array[:,1], array[:,0], origin)
                            projected.append(np.column_stack((east, north)))
                        self._atlas_projected.append((feature, projected))
                    self._atlas_display_lines = display_lines(
                        {'kind': feature['kind'], 'points': points}
                        for feature, rings in self._atlas_projected if feature['kind'] != 'land' for points in rings)
                    self._atlas_projection_key = projection_key
                batches = {}
                labelled = set()
                for feature, rings in self._atlas_projected:
                    if not rings:
                        continue
                    if feature["kind"] == "land":
                        item = self._pooled("coast", "atlas_land", lambda: _GeographicPolygonItem(rings), -50, key=feature["id"])
                        if getattr(item, "_atlas_key", None) != projection_key:
                            item.setPath(_GeographicPolygonItem(rings).path())
                            item._atlas_key = projection_key
                        item.setBrush(pg.mkBrush(land))
                        item.setPen(pg.mkPen(None))
                    name = feature.get("name")
                    if name and name not in labelled and feature["kind"] == "port" and self._layer("geographic_labels") and len(labelled) < 18:
                        center = np.mean(rings[0], axis=0)
                        self._label("geographic_labels", tuple(center), name, "#a9bebb")
                        labelled.add(name)
                for kind, points in self._atlas_display_lines:
                    batch = batches.setdefault(kind, ([], []))
                    batch[0].extend(point[0] for point in points); batch[0].append(float('nan'))
                    batch[1].extend(point[1] for point in points); batch[1].append(float('nan'))
                for kind, (x,y) in batches.items():
                    item = self._pooled("coast", "atlas_lines", pg.PlotCurveItem, -40, key=kind)
                    item.setPen(pg.mkPen({"coast":coast,"structure":"#c0d2cd","port":"#60888d"}.get(kind,coast),
                        width=.8 if kind == 'port' else 1.1,
                        style=QtCore.Qt.PenStyle.DashLine if kind == 'port' else QtCore.Qt.PenStyle.SolidLine))
                    item.setData(x=x, y=y, connect="finite")
                osm_visible = any(feature["source"] == "osm_lisbon" and rings
                                  for feature, rings in self._atlas_projected)
                self._attribution.setText(attribution_html(osm_visible=osm_visible))
                self._attribution.setToolTip("\n".join(tr(note) for note in view.detail_notes))
                self._attribution.show()
            except (OSError, ValueError, sqlite3.Error) as error:
                self._attribution.setText(escape(tr("Offline map unavailable") + ": " + str(error)))
                self._attribution.setToolTip("")
                self._attribution.show()
        else:
            self._attribution.hide()
        self._background_signature = signature
        self._background_pool_keys = self._pool_used-used_before

    def _draw_sensors(self):
        if self.configuration is None:
            return
        stacks = {}
        for sensor in sorted(self.configuration.sensors, key=lambda item: (item.kind, item.name, item.source_id)):
            if not sensor.enabled:
                continue
            point = self._editable_display_position("sensor", sensor.source_id, (sensor.east, sensor.north))
            color = SOURCE_COLORS[sensor.kind]
            if self._layer("sensors") and self._layer(sensor.kind):
                self._point("sensors", point, {"radar": "t", "ais": "s", "eoir": "t1"}[sensor.kind], color,
                            size=self.preferences["symbol_size"] + 2, hit=("sensor", sensor.source_id),
                            tooltip=f"{tr('Sensor')}: {sensor.name}\n{sensor.kind.upper()}\n"+
                            format_position(*point, self._origin(), self.preferences["coordinate_format"], self.preferences["distance_unit"]))
                key = tuple(round(value, 3) for value in point)
                level = stacks.get(key, 0)
                stacks[key] = level + 1
                self._label("sensors", point, sensor.name, color, anchor=(0, 1.0 + level * 1.2))
                scene = self.getViewBox().mapViewToScene(QtCore.QPointF(*point))
                self._occupied_labels.append(QtCore.QRectF(scene.x(), scene.y() - (level + 1) * 22,
                                                          max(75, len(sensor.name) * 7), 22))
                if self.interaction_mode in {"move_sensor", "edit", "editor"}:
                    self._draggable("sensor", sensor.source_id, point, color)
            selected = (("sensor", sensor.source_id) in self._editable_selection or sensor.source_id == getattr(self,"selected_sensor",None))
            received = self._show_received_coverage and sensor.source_id in self._received_coverage_ids
            prepared = bool(self._editing_enabled) or self._simulator_context
            heading_deg, fov_deg = self._sector_geometry(sensor)
            if (prepared or received) and self._layer("sensors") and self._layer("coverage") and self._layer(sensor.kind):
                angles = np.linspace(heading_deg - fov_deg / 2,
                                     heading_deg + fov_deg / 2, 80)
                edge = [(point[0] + sensor.max_range_m * math.sin(math.radians(a)),
                         point[1] + sensor.max_range_m * math.cos(math.radians(a))) for a in angles]
                points = edge if fov_deg >= 360 else [point, *edge, point]
                fill = QtGui.QColor(color); fill.setAlpha(22 if selected and self._editing_enabled else 0)
                self._polygon("coverage", points, fill, "transparent", 5)
                self._line("coverage", [*points, points[0]], color, style=QtCore.Qt.PenStyle.DashLine)
            if (self._editing_enabled and self._layer("sensors") and self._layer(sensor.kind)
                    and sensor.kind in {"radar", "eoir"} and ("sensor", sensor.source_id) in self._editable_selection):
                heading = math.radians(heading_deg)
                end = (point[0]+sensor.max_range_m*math.sin(heading), point[1]+sensor.max_range_m*math.cos(heading))
                self._line("sensor_orientation", [point, end], color, style=QtCore.Qt.PenStyle.DashLine)
                if self._layer("coverage") and self._sector_sensor() is sensor:
                    for handle in self._sector_handles(sensor):
                        self._line("sensor_orientation", [point, handle], color, style=QtCore.Qt.PenStyle.DotLine)
                        self._point("sector_handles", handle, "s", "#ffffff", size=9, filled=False,
                                    tooltip=tr("Drag to change field of view; Alt+drag rotates the selected sensor. Escape cancels the preview."))

    def _visible_reports(self):
        self._console_report_next_expiry = None
        if self.result is None:
            return []
        now = self.presentation_now
        display_now = self._observation_display_now()
        history = max(0.0, float(self.preferences["observation_history_seconds"]))
        count = max(1, int(self.preferences["observation_history_count"]))
        grouped = {}
        eoir_count = 0
        eoir_limit = max(1, int(self.preferences.get("eoir_history_count", 5)))
        self._update_history_indexes()
        start = bisect_right(self._reception_keys, (display_now-history, math.inf, chr(0x10ffff)))
        end = bisect_right(self._reception_keys, (now+1e-8, math.inf, chr(0x10ffff)))
        for _, _, identifier in reversed(self._reception_keys[start:end]):
            report = self._reports_by_id[identifier]
            if len(grouped.get(report.source_id, ())) >= count:
                continue
            if (self.preferences["source_filters"] and report.kind not in self.preferences["source_filters"]) or not self._layer(report.kind):
                continue
            if report.kind == "eoir" and eoir_count >= eoir_limit:
                continue
            projected = report_at_time(report, now)
            category = observation_category(projected)
            if self.preferences["status_filters"] and category not in self.preferences["status_filters"]:
                continue
            if report.kind == "eoir":
                if eoir_count >= eoir_limit:
                    continue
                eoir_count += 1
            grouped.setdefault(report.source_id, []).append((report, projected, category))
        visible = [item for group in grouped.values() for item in reversed(group)]
        if visible and self._console_reports_completed and not self._console_report_clock_advances:
            remaining = min(report.received_at+history-display_now for report, _, _ in visible)
            self._console_report_next_expiry = self._console_visual_now()+max(0., remaining)/self._console_report_rate
        return visible

    def _eoir_ray(self, sensor, report, visible):
        """Keep received azimuth and derive only the line's graphical extent."""
        angle = visible["values"][0]
        east, north = math.cos(angle), math.sin(angle)
        length = 0.0
        number, incorporated = visible["track_number"], visible["incorporated_at"]
        if number is not None and incorporated is not None:
            key = (report.execution_id, number)
            points = self._history_by_track.get(key, ())
            index = bisect_right(points, (incorporated+1e-8,))
            if index:
                stamp, state = points[index-1]
                elapsed = max(0.0, incorporated-stamp)
            elif points and points[0][0] <= min(self.presentation_now, incorporated+self.configuration.fusion_period)+1e-8:
                # A new track may not have been published at incorporation yet.
                stamp, state = points[0]
                elapsed = 0.0
            else:
                state = None
            if state is not None:
                x, vx, y, vy = state
                length = (x+elapsed*vx-sensor.east)*east + (y+elapsed*vy-sensor.north)*north

        anchored = math.isfinite(length) and length > 0.0
        if not anchored:
            # A screen-size direction mark stays legible when zoom changes.
            x_per_pixel, y_per_pixel = self.getViewBox().viewPixelSize()
            if min(x_per_pixel, y_per_pixel) > 0:
                length = 38.0/math.hypot(east/x_per_pixel, north/y_per_pixel)
            else:
                length = 1.0
        return (sensor.east+length*east, sensor.north+length*north), anchored

    def _draw_observations(self):
        self._console_report_next_expiry = None
        if self.configuration is None:
            return
        visible = self._visible_reports() if self._layer("observations") else []
        ordinary_ids = {item[0].report_id for item in visible}
        selected_record = self._reports_by_id.get(self.selected_report)
        if (selected_record is not None and selected_record.report_id not in ordinary_ids
                and self._console_reception_active is None
                and self._layer("observations") and self._layer(selected_record.kind)):
            projected = report_at_time(selected_record, self.presentation_now)
            if projected["received_at"] is not None and projected["values"]:
                if selected_record.kind == "eoir":
                    eoir_limit = max(1, int(self.preferences.get("eoir_history_count", 5)))
                    rays = sorted((item for item in visible if item[0].kind == "eoir"),
                                  key=lambda item: (item[0].received_at, item[0].observed_at))
                    remove = {item[0].report_id for item in rays[:max(0, len(rays)-eoir_limit+1)]}
                    visible = [item for item in visible if item[0].report_id not in remove]
                visible.append((selected_record, projected, observation_category(projected)))
        contexts = {sensor.source_id: sensor for sensor in self.configuration.sensors}
        latest = {}
        for record, _, _ in visible:
            key = (record.received_at, record.observed_at, record.report_id)
            if record.source_id not in latest or key > latest[record.source_id][0]:
                latest[record.source_id] = (key, record.report_id)
        self._selectable_report_ids = {value[1] for value in latest.values()}
        self._selectable_report_ids.update(record.report_id for record, _, _ in visible if record.kind == "eoir")
        if self.selected_report:
            self._selectable_report_ids.add(self.selected_report)
        # Tooltips are invariant between received decisions. Keep only the
        # currently drawable reports; this cache never owns archived records.
        visible_ids = {record.report_id for record, _, _ in visible}
        self._report_tooltip_cache = {identifier: value for identifier, value in self._report_tooltip_cache.items()
                                      if identifier in visible_ids}
        labels = {key: tr(key) for key in ("Observation", "Reception", "Incorporation")}
        current_language = language()
        for report, projected, category in visible:
            sensor = contexts.get(report.source_id)
            values = projected["values"]
            if sensor is None or not values:
                continue
            source_color = QtGui.QColor(SOURCE_COLORS[report.kind])
            age = max(0, self._observation_display_now() - report.received_at)
            interval = max(1.0, float(self.preferences["observation_history_seconds"]))
            opacity = round(max(0.18, 1.0 - 0.8 * age / interval)*16)/16
            selected = report.report_id == self.selected_report
            source_color.setAlphaF(1.0 if selected and self._console_reception_active is None else opacity)
            tooltip_signature = (current_language, sensor.name, category, report.observed_at,
                report.received_at, projected["incorporated_at"], projected["reason"])
            cached = self._report_tooltip_cache.get(report.report_id)
            if cached is None or cached[0] != tooltip_signature:
                tooltip = f"{sensor.name} · {tr(category.capitalize())}\n"
                tooltip += f"{labels['Observation']} {report.observed_at:g} s · {labels['Reception']} {report.received_at:g} s"
                if projected["incorporated_at"] is not None:
                    tooltip += f"\n{labels['Incorporation']} {projected['incorporated_at']} s"
                if projected["reason"]:
                    tooltip += f"\n{tr(projected['reason'])}"
                self._report_tooltip_cache[report.report_id] = (tooltip_signature, tooltip)
            else:
                tooltip = cached[1]
            if selected and report.report_id not in ordinary_ids:
                tooltip += "\n"+tr("Selected report shown for inspection outside the active filters/history.")
            if report.kind == "ais" and len(values) >= 2:
                point = values[:2]
            elif report.kind == "radar" and len(values) >= 2:
                angle, distance = values[:2]
                point = (sensor.east + distance * math.cos(angle), sensor.north + distance * math.sin(angle))
            elif report.kind == "eoir":
                angle = values[0]
                end, anchored = self._eoir_ray(sensor, report, projected)
                self._line("eoir", [(sensor.east, sensor.north), end], source_color,
                           width=2 if selected else .8,
                           style=QtCore.Qt.PenStyle.DotLine if anchored else QtCore.Qt.PenStyle.DashLine)
                tooltip += "\n"+tr("Reported azimuth: {angle:.2f}°", angle=(90-math.degrees(angle)) % 360)
                tooltip += "\n" + tr("The ray is shortened to the estimated track area. EO/IR measures azimuth only."
                                     if anchored else "Direction marker. EO/IR measures azimuth only.")
                self._segment_hits.append(((sensor.east, sensor.north), end, ("report", report.report_id)))
                self._ray_tooltips[report.report_id] = tooltip
                if selected:
                    self._label("selected_report", (sensor.east, sensor.north),
                        f"{tr('Selected report')}\n{tr('Observation')} {report.observed_at:g} s", "#ffffff")
                continue
            else:
                continue
            size = self.preferences["symbol_size"]+2 if selected else max(5.0, self.preferences['symbol_size']*.8)
            self._point(report.kind, point, SOURCE_SYMBOLS[report.kind], source_color,
                                size=size, filled=True, hit=("report", report.report_id), tooltip=tooltip)
            if selected:
                self._point("report_selection", point, "o", "#ffffff",
                            size=size+5, filled=False)
                self._label("selected_report", point,
                    f"{tr('Selected report')}\n{tr('Observation')} {report.observed_at:g} s", "#ffffff")

    def _track_label(self, track, status=None):
        fields = self.preferences["label_fields"]
        status = self.display_track_status(track) if status is None else status
        show_age = track.confirmed and status in _AGE_LABEL_PHASES
        age = max(0.0, track.time - track.last_kinematic_at)
        east, ve, north, vn = track.state
        speed, course = math.hypot(ve, vn), course_degrees(ve, vn)
        lines = []
        if "number" in fields:
            if self._track_status_policy is None and status not in {"Prediction", "LOST"}:
                # Fallback for standalone maps without the operational status policy.
                status = "Updated" if track.confirmed else "Candidate"
                if track.predicted:
                    status = "Prediction"
            label = tr(status)
            if not track.confirmed and status != "Candidate":
                label = tr("Candidate")+" · "+label
            lines.append(self.display_track_identifier(track.number) + " · " + label)
        motion = []
        if "speed" in fields:
            motion.append(format_speed(speed, self.preferences["speed_unit"]))
        if "course" in fields:
            motion.append(format_course(course))
        if motion:
            lines.append(" · ".join(motion))
        if "position" in fields:
            lines.append(format_position(east, north, self._origin(), self.preferences["coordinate_format"], self.preferences["distance_unit"]))
        if "identity" in fields and track.identity:
            lines.append(f"MMSI {track.identity}")
        if "classification" in fields and track.classification:
            lines.append(tr(track.classification))
        if "sources" in fields and self.configuration is not None:
            names = {sensor.source_id: sensor.name for sensor in self.configuration.sensors}
            lines.append(" / ".join(names.get(source, source[:8]) for source in track.source_ids))
        if show_age:
            lines.append(tr("Last measurement: {age}", age=format_eta(math.floor(age))))
        elif "aoi" in fields:
            lines.append(f"AoI {age:.1f} s")
        return "\n".join(lines)

    def _draw_track_velocity(self, state, horizon, clearance, pixel_size, color):
        east, ve, north, vn = state
        east_per_pixel, north_per_pixel = pixel_size
        dx = ve * horizon / east_per_pixel
        dy = vn * horizon / north_per_pixel
        length = math.hypot(dx, dy)
        if length <= clearance:
            return
        ux, uy = dx / length, dy / length
        first = (east + ux * clearance * east_per_pixel, north + uy * clearance * north_per_pixel)
        end = (east + ve * horizon, north + vn * horizon)
        self._line("velocity", [first, end], color, width=1.1, style=QtCore.Qt.PenStyle.DashLine)
        head = min(length * .25, 8., (length - clearance) * .75)
        base_x, base_y = end[0] - ux * head * east_per_pixel, end[1] - uy * head * north_per_pixel
        side_x, side_y = uy * head * .45 * east_per_pixel, ux * head * .45 * north_per_pixel
        self._line("velocity_heads", [(base_x - side_x, base_y + side_y), end,
                                      (base_x + side_x, base_y - side_y)], color, width=1.1)

    def _draw_tracks(self):
        if self.snapshot is None or not self._layer("tracks"):
            return
        view = self.getViewBox()
        label_area = view.sceneBoundingRect().adjusted(4, 4, -4, -4)
        occupied = list(self._occupied_labels)
        # QWidget overlays are painted above every scene item. Their translucent
        # backgrounds must be reserved just like other labels, otherwise one
        # line of a track label can look inexplicably darker than another.
        for overlay in (self._legend, self._attribution, self._auto_fit_button, self._legend_button):
            if overlay.isVisible():
                occupied.append(self.mapToScene(overlay.geometry()).boundingRect().adjusted(-4, -4, 4, 4))
        history_seconds = max(0, float(self.preferences["track_history_seconds"]))
        history_count = max(1, int(self.preferences["track_history_count"]))
        history_interval = self.preferences["track_history_interval"]
        horizon = self.preferences["vector_seconds"] if self._layer("velocity") else 0.
        pixel_size = view.viewPixelSize()
        visible_tracks = []
        for track in self.snapshot.tracks:
            status = self.display_track_status(track)
            predicted_display = status == "Prediction" if self._track_status_policy is not None else track.predicted
            # Keep the existing layer switch for overdue/LOST tracks while a
            # normal mathematical projection stays in the confirmed layer.
            layer = "predictions" if predicted_display or status == "LOST" and track.predicted else "confirmed" if track.confirmed else "candidates"
            if self._layer(layer):
                visible_tracks.append((track, status, predicted_display, layer))
        markers = []
        if any(track.confirmed and status in _AGE_LABEL_PHASES for track, status, _, _ in visible_tracks):
            for track, _, _, _ in visible_tracks:
                marker = view.mapViewToScene(QtCore.QPointF(track.state[0], track.state[2]))
                radius = (self.preferences["symbol_size"] + (7 if track.number == self.selected_track else 3)) / 2 + 2
                markers.append(QtCore.QRectF(marker.x() - radius, marker.y() - radius, 2 * radius, 2 * radius))
        for track, status, predicted_display, layer in visible_tracks:
            point = (track.state[0], track.state[2])
            selected = track.number == self.selected_track
            lost = status == "LOST"
            symbol, color, filled, predicted = track_appearance(track.confirmed,
                predicted=predicted_display, lost=lost)
            size = self.preferences["symbol_size"] + (7 if selected else 3)
            # Include the outline and cosmetic line stroke, in screen pixels.
            clearance = (size + TRACK_CIRCLE_PEN_WIDTH + 1.1) / 2
            if self._layer("history") and self.result:
                points = self._history_by_track.get((getattr(self.snapshot, "execution_id", None), track.number), [])
                lower = bisect_left(points, (self.presentation_now-history_seconds,))
                upper = bisect_right(points, (self.snapshot.time+1e-8,))
                visible = points[max(lower, upper-history_count):upper]
                vertices = _trajectory_vertices(visible, history_interval)
                if not filled and all(pixel_size):
                    # A small rear gap separates a slow track's trail from the
                    # dashed future vector even when both share one bearing.
                    vertices = _clip_history_around_marker(vertices, point, pixel_size, clearance + 3)
                trail_color = QtGui.QColor(color)
                trail_color.setAlphaF(.48)
                self._line("history", vertices, trail_color, width=1.0)
            if horizon > 0 and all(pixel_size):
                self._draw_track_velocity(track.state, horizon, clearance, pixel_size, color)
            label_text = self._track_label(track, status)
            self._point(layer, point, symbol, color,
                size=size * PREDICTION_INNER_SCALE if predicted else size, filled=filled,
                outline="#ffffff" if selected else color, hit=("track", track.number),
                tooltip=label_text+"\n"+tr("Associated reports: {count}. Double-click the track to inspect them.", count=len(track.report_ids))+
                    (f"\n{self.track_status_policy_description()}" if self._track_status_policy else ""))
            if predicted:
                ring = self._pooled("prediction_state", "segmented_ring", _PredictionRingItem,
                                    37, ignore_bounds=True)
                if getattr(ring, "_diameter", None) != size:
                    ring.setPath(_prediction_ring(size))
                    ring._diameter = size
                ring.setPos(*point)
            if label_text and view.viewRect().contains(QtCore.QPointF(*point)):
                label = self._pooled("labels", "draggable_text",
                    lambda: _DraggableLabel(label_text, track.number, self, color), 50)
                label.number = track.number
                if getattr(label, "_display_text", None) != label_text:
                    label.setText(label_text)
                    label._display_text = label_text
                anchor = view.mapViewToScene(QtCore.QPointF(*point))
                offset = self.preferences["label_offsets"].get(track.number)
                if offset is None:
                    bounds = label.textItem.boundingRect()
                    width, height = bounds.width(), bounds.height()
                    offsets = [(16, -40), (16, 12), (-width - 16, -40), (-width - 16, 12), (16, -95)]
                    blockers = occupied + markers
                    if markers:
                        rows = math.ceil(label_area.height() / (height + 8))
                        offsets.extend((dx, dy) for row in range(1, rows + 1)
                                       for dy in (12 + row * (height + 8), -40 - row * (height + 8))
                                       for dx in (16, -width - 16))
                    else:
                        offsets.extend((16, 12+row*(height+8)) for row in range(1, len(occupied)+8))
                    for dx, dy in offsets:
                        candidate = QtCore.QRectF(anchor.x() + dx, anchor.y() + dy - height / 2, width, height)
                        if label_area.contains(candidate) and not any(candidate.intersects(other) for other in blockers):
                            offset = [dx, dy]
                            occupied.append(candidate)
                            break
                    if offset is None:
                        # A compact or resized dock may have no room for the
                        # preferred offsets. Keep automatic text inside its
                        # plotting area; manually dragged offsets remain exact.
                        fallback = None
                        for dx, dy in offsets:
                            left = min(max(label_area.left(), anchor.x()+dx), max(label_area.left(), label_area.right()-width))
                            top = min(max(label_area.top(), anchor.y()+dy-height/2), max(label_area.top(), label_area.bottom()-height))
                            candidate = QtCore.QRectF(left, top, width, height)
                            clamped = [left-anchor.x(), top+height/2-anchor.y()]
                            fallback = fallback or (clamped, candidate)
                            if (not markers or label_area.contains(candidate)) and not any(
                                    candidate.intersects(other) for other in blockers):
                                fallback = clamped, candidate
                                break
                        else:
                            if markers:
                                # Keep the symbol, hover readout and selection
                                # when there is no space for an automatic box.
                                label.setVisible(False)
                                self.items_by_layer["labels"].pop()
                                continue
                        offset, candidate = fallback
                        occupied.append(candidate)
                scene_position = anchor + QtCore.QPointF(*offset)
                label_position = view.mapSceneToView(scene_position)
                leader_length = math.hypot(*offset)
                if leader_length > clearance:
                    start = view.mapSceneToView(anchor + QtCore.QPointF(*offset) * (clearance / leader_length))
                    self._line("labels", [(start.x(), start.y()), (label_position.x(), label_position.y())],
                               "#506c7d", width=0.6)
                # Reuse visible label slots across retired track numbers. The
                # drag handler reads this current number; offsets remain keyed
                # by track in presentation preferences for faithful replay.
                signature = (QtGui.QColor(color).rgba(), label_position.x(), label_position.y())
                if getattr(label, "_label_signature", None) != signature:
                    label.setColor(color)
                    label.setPos(label_position)
                    label._label_signature = signature
                self._label_hits.append((label, ("track", track.number)))

    def _draggable(self, kind, identifier, point, color):
        if self._simulator_context:
            # The simulator uses direct ViewBox drags and the selected-object
            # preview. Avoid a second TargetItem intercepting the same gesture.
            return
        def create_target():
            if self._reusable_targets:
                return self._reusable_targets.pop()
            target = pg.TargetItem(pos=point, size=14, symbol="s", movable=True)
            target.sigPositionChangeFinished.connect(lambda item: self._object_finished(item._object_kind, item._object_identifier, item))
            target.sigPositionChanged.connect(lambda item: self._object_changing(item._object_kind, item._object_identifier, item))
            return target

        target = self._pooled("edit_handles", "target", create_target, 60, key=(kind, identifier))
        target._object_kind, target._object_identifier = kind, identifier
        target.setPen(pg.mkPen(color, width=2))
        target.setBrush(pg.mkBrush(0, 0, 0, 0))
        with QtCore.QSignalBlocker(target):
            target.setPos(point)

    def _object_changing(self, kind, identifier, item):
        if not kind or not identifier:
            return
        if QtWidgets.QApplication.mouseButtons() & QtCore.Qt.MouseButton.LeftButton:
            self._dragging_object = (kind, identifier)
            self._clear_hover_text()

    def _object_finished(self, kind, identifier, item):
        if not kind or not identifier or not self._editing_enabled:
            return
        self._dragging_object = None
        point = item.pos()
        if self._editing_enabled and (kind, identifier) in self._editable_selection and len(self._editable_selection) > 1:
            origin = editable_positions(self.configuration).get((kind, identifier))
            if origin is not None:
                self.editable_move_requested.emit(list(self._editable_selection), point.x()-origin[0], point.y()-origin[1])
                self.refresh()
                return
        self.object_dragged.emit(kind, identifier, point.x(), point.y())
        self.object_moved.emit(kind, identifier, point.x(), point.y())
        self.refresh()

    def _draw_reference(self):
        if self.configuration is None:
            return
        editing = self._editing_enabled if self._editing_enabled is not None else self.interaction_mode in {"edit", "editor", "move_sensor", "move_vessel", "waypoint", "add_waypoint"}
        live = self._live_truth_available
        truth_visible = self._reference_visible()
        if editing:
            points = self.configuration.vessels
        elif live and truth_visible:
            points = self.live_truth
        elif self.snapshot is not None and truth_visible:
            points = self.snapshot.truth
        else:
            points = []
        self._draw_reference_points(points, editing=editing, live=live)
        if editing:
            for vessel in self.configuration.vessels:
                if not self._route_visible(vessel.truth_id):
                    continue
                route = getattr(vessel, "waypoints", [])
                if route:
                    points = [self._editable_display_position("vessel", vessel.truth_id, (vessel.initial_state[0], vessel.initial_state[2])),
                              *[self._editable_display_position("waypoint", f"{vessel.truth_id}:{index}", (item["east"], item["north"]))
                                for index, item in enumerate(route)]]
                    self._line("routes", points, "#d6a0cf", style=QtCore.Qt.PenStyle.DashLine)
                    for index, waypoint in enumerate(route):
                        point = self._editable_display_position("waypoint", f"{vessel.truth_id}:{index}", (waypoint["east"], waypoint["north"]))
                        self._point("routes", point, "d", "#d6a0cf", size=8,
                                    hit=("waypoint", f"{vessel.truth_id}:{index}"))
                        self._label("routes", point, f"{index + 1} · {format_speed(waypoint['speed'], self.preferences['speed_unit'])}", "#d6a0cf")
                        self._draggable("waypoint", f"{vessel.truth_id}:{index}", point, "#d6a0cf")
            for identifier, path in self._visible_nominal_paths():
                vertices = [(point.state[0], point.state[2]) for point in path]
                if not vertices or all(position == vertices[0] for position in vertices):
                    continue
                color = "#74caca"
                self._line("nominal_routes", vertices, color, width=1.5, style=QtCore.Qt.PenStyle.DashLine)
                label = self._label(
                    "nominal_routes", vertices[-1],
                    f"{tr('Nominal trajectory')} · {self.display_vessel_identifier(identifier)}", color,
                )
                label.setToolTip(tr("Programmed motion without noise from {start:g} to {end:g} s.",
                                    start=path[0].time, end=path[-1].time))

    def _visible_nominal_paths(self):
        if not self._simulator_context or self.configuration is None or self._route_visibility == "none":
            return ()
        if self._nominal_paths is None:
            try:
                self._nominal_paths = nominal_paths(self.configuration)
            except (ArithmeticError, KeyError, TypeError, ValueError):
                # The editor may be between valid configurations. Leave its
                # object positions and editable routes available in that case.
                self._nominal_paths = {}
        return tuple((identifier, path) for identifier, path in self._nominal_paths.items()
                     if self._route_visible(identifier))

    def _draw_reference_points(self, points, *, editing, live):
        for vessel in points:
            state = vessel.state if hasattr(vessel, "state") else vessel.initial_state
            point = self._editable_display_position("vessel", vessel.truth_id, (state[0], state[2])) if editing else (state[0], state[2])
            identifier = vessel.truth_id
            recorded = not editing and not self._simulator_context
            self._point("truth", point, "t", "#eb9bcf" if recorded else "#f1a1ce" if live else "#fe7899",
                        size=16, filled=False,
                        hit=("vessel", identifier), tooltip=f"{tr('Simulated vessel')}: {self.display_vessel_identifier(identifier)}")
            self._label("truth", point, self.display_vessel_identifier(identifier), "#f1a1ce", anchor=(1, -0.1))
            if editing:
                self._draggable("vessel", identifier, point, "#f1a1ce")

    def _draw_annotations(self):
        if not self._layer("annotations"):
            return
        for item in [*getattr(self.configuration, "annotations", []), *self._visual_annotations]:
            points = item.get("points", [])
            if not points:
                continue
            identifier = item.get("id", "")
            points = [self._editable_display_position("annotation", identifier, point) for point in points]
            selected = identifier == self.selected_annotation
            color = "#ffffff" if selected else item.get("color", "#b4c6d4")
            hit = ("annotation", identifier)
            rendered = list(points)
            if item.get("kind") == "circle":
                radius = float(item.get("radius_m", 0))
                rendered = [(points[0][0]+radius*math.cos(index*math.tau/64),
                             points[0][1]+radius*math.sin(index*math.tau/64)) for index in range(64)]
                fill = QtGui.QColor(color)
                fill.setAlpha(25)
                polygon = self._polygon("annotations", rendered, fill, color, 5)
                if identifier:
                    self._area_hits.append((polygon.path(), hit))
            if item.get("kind") == "polygon":
                fill = QtGui.QColor(color)
                fill.setAlpha(30)
                polygon = self._polygon("annotations", points, fill, color, 5)
                if identifier:
                    self._area_hits.append((polygon.path(), hit))
            elif item.get("kind") == "line":
                self._line("annotations", points, color, width=3 if selected else 1.3)
            elif item.get("kind") != "circle":
                self._point("annotations", points[0], "+", color, size=14 if selected else 10, hit=hit if identifier else None)
            if identifier:
                segments = list(zip(rendered, rendered[1:]))
                if item.get("kind") in {"polygon", "circle"} and len(rendered)>2:
                    segments.append((rendered[-1], rendered[0]))
                self._segment_hits.extend((first, last, hit) for first, last in segments)
            if item.get("label"):
                label = self._label("annotations", points[0], item["label"], color)
                if identifier:
                    self._label_hits.append((label, hit))

    def set_selected_annotation(self, identifier):
        self.selected_annotation = identifier or None
        if self.selected_annotation:
            self.set_selected_measurement(None)
        self.refresh()

    def set_visual_annotations(self, annotations):
        """Set visual overlays without changing a scenario or receiver data."""
        self._visual_annotations = deepcopy(annotations)
        self.refresh()

    def set_annotation_preview(self, kind, points, cursor=None, radius_m=None):
        self._annotation_preview = {"kind": kind, "points": [tuple(point) for point in points],
                                    "cursor": tuple(cursor) if cursor is not None else None,
                                    "radius_m": radius_m}
        self.refresh()

    def clear_annotation_preview(self):
        if self._annotation_preview is not None:
            self._annotation_preview = None
            self.refresh()

    def _resolve_endpoint(self, endpoint):
        if endpoint["kind"] == "track":
            track = self._track(endpoint["id"])
            return None if track is None else (track.state[0], track.state[2])
        if endpoint["kind"] == "sensor" and self.configuration:
            sensor = next((sensor for sensor in self.configuration.sensors if sensor.source_id == endpoint["id"]), None)
            return None if sensor is None else (sensor.east, sensor.north)
        return tuple(endpoint["point"])

    def measurement_values(self):
        output = []
        for measure in self.measurements:
            start, end = self._resolve_endpoint(measure["start"]), self._resolve_endpoint(measure["end"])
            if start is None or end is None:
                output.append({**measure, "available": False})
            else:
                distance, bearing = distance_bearing(start, end)
                track_ends = [endpoint for endpoint in (measure["start"], measure["end"]) if endpoint["kind"] == "track"]
                eta = None
                if len(track_ends) == 1:
                    track = self._track(track_ends[0]["id"])
                    speed = math.hypot(track.state[1], track.state[3]) if track else 0.0
                    if speed >= 0.05:
                        eta = distance/speed
                output.append({**measure, "available": True, "start_position": start,
                               "end_position": end, "distance_m": distance,
                               "bearing_deg": bearing if distance > 1e-9 else None,
                               "reverse_bearing_deg": (bearing+180)%360 if distance > 1e-9 else None,
                               "eta_seconds": eta, "eta_applicable": len(track_ends)==1,
                               "eta_assumption": "Direct travel at constant speed, independent of the current course."})
        return output

    def _draw_measurements(self):
        if not self._layer("measurements"):
            return
        for measure in self.measurement_values():
            if not measure["available"]:
                continue
            start, end = measure["start_position"], measure["end_position"]
            selected = measure["id"] == self.selected_measurement
            self._line("measurements", [start, end], "#ffffff" if selected else "#e3df9d", width=2.5 if selected else 1.4,
                       style=QtCore.Qt.PenStyle.DashDotLine)
            self._segment_hits.append((start, end, ("measurement", measure["id"])))
            for point in (start, end):
                self._point("measurements", point, "+", "#e3df9d", size=9, hit=("measurement", measure["id"]))
            middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
            lines = [measure["id"]+" · "+display_distance(measure["distance_m"], self.preferences["distance_unit"]),
                     format_course(measure["bearing_deg"]), format_course(measure["reverse_bearing_deg"])]
            if measure["eta_applicable"]:
                lines.append("ETA "+format_eta(measure["eta_seconds"]))
            label = self._label("measurements", middle, "\n".join(lines), "#e3df9d")
            label.setToolTip(tr(measure["eta_assumption"])+"\n"+
                format_position(*start, self._origin(), self.preferences["coordinate_format"], self.preferences["distance_unit"])+"\n"+
                format_position(*end, self._origin(), self.preferences["coordinate_format"], self.preferences["distance_unit"]))
            self._hits.append((middle, ("measurement", measure["id"])))
            self._label_hits.append((label, ("measurement", measure["id"])))
        if self._measurement_start:
            point = self._resolve_endpoint(self._measurement_start)
            if point:
                self._point("measurements", point, "+", "#ffffff", size=16)

    def remove_measurement(self, identifier):
        self.measurements = [item for item in self.measurements if item["id"] != identifier]
        if self.selected_measurement == identifier:
            self.selected_measurement = None
        self.measurement_changed.emit(deepcopy(self.measurements))
        self.refresh()

    def clear_measurements(self):
        self.measurements.clear()
        self._measurement_start = None
        self._measurement_preview = None
        self.selected_measurement = None
        self.measurement_changed.emit([])
        self.refresh()

    def add_measurement(self, start, end):
        self.measurements.append({"id": f"M{self._next_measurement}", "start": deepcopy(start), "end": deepcopy(end)})
        self._next_measurement += 1
        self.measurement_changed.emit(deepcopy(self.measurements))
        self.refresh()
        return self.measurements[-1]["id"]

    def _endpoint(self, point, hits):
        for _, hit in hits:
            if hit[0] in {"track", "sensor"}:
                return {"kind": hit[0], "id": hit[1]}
        return {"kind": "point", "point": [point.x(), point.y()]}

    def _nearby(self, scene_position, radius=12, selection=False):
        view = self.getViewBox()
        hits = []
        for point, hit in self._hits:
            if selection and hit[0] == "report" and hit[1] not in self._selectable_report_ids:
                continue
            scene = view.mapViewToScene(QtCore.QPointF(*point))
            distance = math.hypot(scene.x() - scene_position.x(), scene.y() - scene_position.y())
            if distance <= radius:
                hits.append((distance, hit))
        for start, end, hit in self._segment_hits:
            if selection and hit[0] == "report" and hit[1] not in self._selectable_report_ids:
                continue
            first, last = view.mapViewToScene(QtCore.QPointF(*start)), view.mapViewToScene(QtCore.QPointF(*end))
            dx, dy = last.x()-first.x(), last.y()-first.y()
            squared = dx*dx+dy*dy
            fraction = max(0, min(1, ((scene_position.x()-first.x())*dx+(scene_position.y()-first.y())*dy)/squared)) if squared else 0
            distance = math.hypot(scene_position.x()-first.x()-fraction*dx, scene_position.y()-first.y()-fraction*dy)
            if distance <= radius:
                hits.append((distance, hit))
        for label, hit in self._label_hits:
            if label.isVisible() and label.sceneBoundingRect().contains(scene_position):
                hits.append((0, hit))
        point = view.mapSceneToView(scene_position)
        for path, hit in self._area_hits:
            if path.contains(point):
                hits.append((radius/2, hit))
        return sorted(hits, key=lambda item: (item[0], item[1]))

    def _selection_candidates(self, scene_position):
        # Text has an exact owning track, even with coincident track symbols.
        for label, hit in reversed(self._label_hits):
            if hit[0] == "track" and label.isVisible() and label.sceneBoundingRect().contains(scene_position):
                return [hit]
        hits = self._nearby(scene_position, 12, selection=True)
        tracks = [(distance, hit) for distance, hit in hits if hit[0] == "track"
                  and distance <= max(6, self.preferences["symbol_size"]*.65)]
        reports = [(distance, hit) for distance, hit in hits if hit[0] == "report"]
        if tracks and (not reports or reports[0][0]+2 >= tracks[0][0]):
            hits = tracks
        elif reports and reports[0][0]<=5:
            hits = [item for item in reports if item[0]<=reports[0][0]+2]
        return list(dict.fromkeys(hit for _, hit in hits))

    def choose_object(self, kind, identifier):
        if kind in {"track", "drop"}:
            self.set_selected_measurement(None)
            self.selected_annotation = None
            self.selected_track = identifier
            self.track_selected.emit(identifier)
        elif kind == "report":
            self.selected_report = identifier
            self.report_selected.emit(identifier)
        elif kind == "vessel":
            self.vessel_selected.emit(identifier)
        elif kind == "sensor":
            self.selected_track = self.selected_report = None
            self.sensor_selected.emit(identifier)
        elif kind == "measurement":
            self.selected_annotation = None
            self.set_selected_measurement(identifier)
        elif kind == "annotation":
            self.set_selected_annotation(identifier)
            self.annotation_selected.emit(identifier)
        self.refresh()

    def set_selected_measurement(self, identifier):
        if identifier != self.selected_measurement:
            self.selected_measurement = identifier
            self.measurement_selected.emit(identifier or "")
            self.refresh()

    def cancel_active_tool(self):
        creation_cancelled = self.interaction_mode in {'create_vessel_vector', 'place_vessel_form'}
        if self.interaction_mode in {'place_sensor', 'place_vessel'}:
            self.placement_cancel_requested.emit()
        if self.interaction_mode == 'select_origin':
            self.interaction_mode = 'select'
            self.origin_cancel_requested.emit()
        if self._route_preview or self._freehand_points or self.interaction_mode in {"route_draw", "route_freehand"}:
            self.route_cancel_requested.emit()
        self._route_preview = self._freehand_points = []
        self._route_cursor = None
        self._editor_gesture = None
        if self._annotation_preview is not None or self.interaction_mode.startswith("annotation_"):
            self.annotation_cancel_requested.emit()
        self._measurement_start = self._measurement_preview = None
        self._vessel_vector_start = self._vessel_vector_end = None
        self._cancel_drag_locks()
        self.clear_annotation_preview()
        self.set_selected_measurement(None)
        self.selected_annotation = None
        self._clear_hover_text()
        if self.interaction_mode != "select":
            self.set_interaction_mode("select")
        else:
            self._apply_interaction_cursor()
            self.refresh()
        if creation_cancelled:
            self.vessel_creation_cancelled.emit()
        self.tool_instruction_changed.emit(self.tool_instruction)

    def _cancel_drag_locks(self):
        self._pointer_gesture = None
        self._dragging_object = None
        for key, item in self._item_pool.items():
            if key[1] == "draggable_text":
                item._start = None
            elif key[:2] == ("edit_handles", "target"):
                item.moving = False

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.cancel_active_tool()
            event.accept()
            return
        if event.key() in {QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Return} and self._annotation_preview is not None:
            self.annotation_finish_requested.emit()
            event.accept()
            return
        if event.key() in {QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Return} and self.interaction_mode == "route_draw":
            self.route_finish_requested.emit()
            event.accept()
            return
        if event.key() == QtCore.Qt.Key.Key_Delete:
            if self._annotation_preview is not None or self.interaction_mode in {"route_draw", "route_freehand", 'create_vessel_vector', 'place_vessel_form'}:
                event.accept()
                return
            if self.selected_measurement:
                self.remove_measurement(self.selected_measurement)
                event.accept()
                return
            if self._editing_enabled and len(self._editable_selection) > 1:
                self.editable_delete_requested.emit(list(self._editable_selection))
                event.accept()
                return
            if self.selected_annotation and (self._editing_enabled or any(item["id"] == self.selected_annotation for item in self._visual_annotations)):
                self.annotation_delete_requested.emit(self.selected_annotation)
                self.selected_annotation = None
                self.refresh()
                event.accept()
                return
            if self._editing_enabled and self._editable_selection:
                self.editable_delete_requested.emit(list(self._editable_selection))
                event.accept()
                return
        super().keyPressEvent(event)

    def _tool_drag(self, event):
        if self.interaction_mode == "route_freehand" and self._editing_enabled and event.button() == QtCore.Qt.MouseButton.LeftButton:
            view = self.getViewBox()
            if event.isStart():
                start = view.mapSceneToView(event.buttonDownScenePos())
                self._freehand_points = [(start.x(), start.y())]
            point = view.mapSceneToView(event.scenePos())
            current = (point.x(), point.y())
            if not self._freehand_points or math.dist(self._freehand_points[-1], current) >= max(view.viewPixelSize())*2:
                self._freehand_points.append(current)
            if event.isFinish():
                if not self._freehand_points or current != self._freehand_points[-1]:
                    self._freehand_points.append(current)
                points, self._freehand_points = list(self._freehand_points), []
                self.route_drawn.emit(points)
                self.set_interaction_mode("select")
            event.accept()
            self.refresh()
            return True
        return False

    def _draw_tool_preview(self):
        if self.interaction_mode == 'create_vessel_vector' and self._vessel_vector_start is not None:
            start, end = self._vessel_vector_start, self._vessel_vector_end
            distance, heading = distance_bearing(start, end)
            speed = distance/self.preferences['vector_seconds']
            self._point('tool_preview', start, 'o', '#f4eeac', size=7)
            self._line('tool_preview', [start, end], '#f4eeac', width=2)
            if distance:
                head = min(distance*.25, max(self.getViewBox().viewPixelSize())*9)
                east, north = (end[0]-start[0])/distance, (end[1]-start[1])/distance
                self._line('tool_preview', [(end[0]-head*east-head*.45*north, end[1]-head*north+head*.45*east),
                    end, (end[0]-head*east+head*.45*north, end[1]-head*north-head*.45*east)], '#f4eeac', width=2)
            self._label('tool_preview', end, format_speed(speed, self.preferences['speed_unit'])+' · '+
                format_course(heading if distance else None), '#f4eeac')
        preview = self._annotation_preview
        if preview and preview["points"]:
            points, cursor, kind = list(preview["points"]), preview["cursor"], preview["kind"]
            color = "#f4eeac"
            if kind == "circle":
                radius = preview["radius_m"]
                if radius is None and cursor is not None:
                    radius = math.hypot(cursor[0]-points[0][0], cursor[1]-points[0][1])
                radius = max(0, float(radius or 0))
                circle = [(points[0][0]+radius*math.cos(index*math.tau/64),
                           points[0][1]+radius*math.sin(index*math.tau/64)) for index in range(64)]
                fill = QtGui.QColor(color)
                fill.setAlpha(30)
                self._polygon("annotation_preview", circle, fill, color, 15)
                self._label("annotation_preview", cursor or points[0],
                            tr("Radius")+" · "+display_distance(radius, self.preferences["distance_unit"]), color)
            else:
                provisional = points+([cursor] if cursor is not None else [])
                self._line("annotation_preview", provisional, color, width=2,
                           style=QtCore.Qt.PenStyle.DashLine)
                if kind == "polygon" and len(provisional)>=3:
                    fill = QtGui.QColor(color)
                    fill.setAlpha(25)
                    self._polygon("annotation_preview", provisional, fill, color, 15)
            for point in points:
                self._point("annotation_preview", point, "o", color, size=7)
        if self.interaction_mode == "measure" and self._measurement_start is not None:
            start = self._resolve_endpoint(self._measurement_start)
            end = self._resolve_endpoint(self._measurement_preview) if self._measurement_preview else None
            if start and end:
                distance, bearing = distance_bearing(start, end)
                self._line("tool_preview", [start, end], "#f4eeac", width=1.5,
                           style=QtCore.Qt.PenStyle.DashLine)
                self._label("tool_preview", end, display_distance(distance, self.preferences["distance_unit"])+
                            "\n"+format_course(bearing if distance else None), "#f4eeac")

    def _context_menu(self, scene_position):
        menu = QtWidgets.QMenu(self)
        if self.tool_instruction:
            menu.addAction(tr('Cancel measurement' if self.interaction_mode == 'measure' else 'Cancel active tool'), self.cancel_active_tool)
        menu.addAction(tr("Auto fit"), self.auto_fit)
        menu.addAction(tr("Measure distance and bearing"), lambda: self.set_interaction_mode("measure"))
        for _, hit in self._nearby(scene_position, 18):
            if hit[0] == "measurement":
                menu.addAction(tr("Remove measurement")+" "+hit[1], lambda identifier=hit[1]: self.remove_measurement(identifier))
                break
        if self._editing_enabled:
            if self._editable_selection:
                menu.addAction(tr("Remove selected objects"), lambda: self.editable_delete_requested.emit(list(self._editable_selection)))
        visual_ids = {item["id"] for item in self._visual_annotations}
        for _, hit in self._nearby(scene_position, 12, selection=True):
            if hit[0] == "annotation" and (self._editing_enabled or hit[1] in visual_ids):
                menu.addAction(tr("Remove annotation"),
                               lambda identifier=hit[1]: self.annotation_delete_requested.emit(identifier))
                break
        self._show_picker(menu)

    def _show_picker(self, menu):
        if self._picker is not None:
            self._picker.close()
        self._picker = menu
        menu.aboutToHide.connect(menu.deleteLater)
        menu.destroyed.connect(lambda: setattr(self, "_picker", None) if self._picker is menu else None)
        menu.popup(QtGui.QCursor.pos())

    def _scene_clicked(self, event):
        if not self.getViewBox().sceneBoundingRect().contains(event.scenePos()):
            return
        point = self.getViewBox().mapSceneToView(event.scenePos())
        hits = self._nearby(event.scenePos(), 18, selection=True)
        candidates = self._selection_candidates(event.scenePos()) if self.interaction_mode == "select" else []
        if self.interaction_mode == 'create_vessel_vector':
            if self._editing_enabled:
                if event.button() == QtCore.Qt.MouseButton.MiddleButton:
                    self._vessel_vector_start = self._vector_edit_anchor or (point.x(), point.y())
                    self._vessel_vector_end = (point.x(), point.y())
                elif event.button() == QtCore.Qt.MouseButton.RightButton and self._vessel_vector_start is not None:
                    start, end = self._vessel_vector_start, self._vessel_vector_end
                    distance, heading = distance_bearing(start, end)
                    values = (*start, distance/self.preferences['vector_seconds'], heading)
                    self.set_interaction_mode('select')
                    self.vessel_vector_confirmed.emit(*values)
            event.accept()
            self.refresh()
            return
        if (self._editing_enabled and self.interaction_mode in {"select", "edit", "editor"}
                and event.button() == QtCore.Qt.MouseButton.LeftButton
                and event.modifiers() & QtCore.Qt.KeyboardModifier.AltModifier):
            editable = editable_positions(self.configuration) if self.configuration else {}
            if any(hit in editable for _, hit in hits):
                event.accept()
                return
            if len(self._editable_selection) == 1 and self._editable_selection[0][0] == "sensor":
                identifier = self._editable_selection[0][1]
                sensor = next((sensor for sensor in self.configuration.sensors if sensor.source_id == identifier), None)
                if sensor is not None and sensor.kind in {"radar", "eoir"} and self._layer("sensors") and self._layer(sensor.kind):
                    distance, heading = distance_bearing((sensor.east, sensor.north), (point.x(), point.y()))
                    if distance:
                        self.sensor_orientation_requested.emit(identifier, heading)
                    event.accept()
                    return
        if self.interaction_mode == 'select_origin':
            if event.button() == QtCore.Qt.MouseButton.LeftButton:
                self.map_clicked.emit(point.x(), point.y())
            event.accept()
            return
        if self.interaction_mode.startswith("annotation_"):
            if event.button() == QtCore.Qt.MouseButton.LeftButton:
                if getattr(event, "double", lambda: False)() and self.interaction_mode == "annotation_polygon":
                    self.annotation_finish_requested.emit()
                else:
                    self.map_clicked.emit(point.x(), point.y())
            elif (event.button() == QtCore.Qt.MouseButton.RightButton and
                    self.interaction_mode in {"annotation_line", "annotation_polygon", "annotation_circle"}):
                self.annotation_finish_requested.emit()
            event.accept()
            return
        if self.interaction_mode == "route_draw":
            if event.button() == QtCore.Qt.MouseButton.LeftButton:
                if getattr(event, "double", lambda: False)():
                    self.route_finish_requested.emit()
                else:
                    self.map_clicked.emit(point.x(), point.y())
            elif event.button() == QtCore.Qt.MouseButton.RightButton:
                self.route_finish_requested.emit()
            event.accept()
            return
        if self.interaction_mode == "measure":
            if event.button() == QtCore.Qt.MouseButton.MiddleButton:
                self._measurement_start = self._endpoint(point, hits)
                self._measurement_preview = self._measurement_start
            elif event.button() == QtCore.Qt.MouseButton.RightButton and self._measurement_start is not None:
                start = self._measurement_start
                end = self._endpoint(point, hits)
                self._measurement_start = self._measurement_preview = None
                self.add_measurement(start, end)
                self.set_interaction_mode("select")
            event.accept()
            self.refresh()
            return
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            self._context_menu(event.scenePos())
            event.accept()
            return
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        if self._editing_enabled and self.interaction_mode in {"select", "edit", "editor"}:
            editable = editable_positions(self.configuration) if self.configuration else {}
            editable_hits = [(distance, hit) for distance, hit in hits if hit in editable]
            measurement_hits = [(distance, hit) for distance, hit in hits if hit[0] == "measurement"]
            if measurement_hits and (not editable_hits or measurement_hits[0][0] <= editable_hits[0][0]):
                self._select_editable([])
                self.choose_object(*measurement_hits[0][1])
                event.accept()
                return
            self.set_selected_measurement(None)
            self.selected_annotation = None
            choices = [hit for _, hit in editable_hits]
            additive = bool(event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier)
            self._select_editable(choices[:1], additive)
            if choices:
                kind, identifier = choices[0]
                if kind == "vessel":
                    self.vessel_selected.emit(identifier)
                elif kind == "annotation":
                    self.set_selected_annotation(identifier)
                    self.annotation_selected.emit(identifier)
            event.accept()
            return
        if self.interaction_mode == "place_vessel_form":
            self.map_clicked.emit(point.x(), point.y())
            event.accept()
        elif self.interaction_mode != "select":
            self.map_clicked.emit(point.x(), point.y())
            event.accept()
        elif candidates:
            unique = candidates
            if len(unique) == 1:
                self.choose_object(*unique[0])
                if (unique[0][0] == "track" and getattr(event, "double", lambda: False)()):
                    self.track_reports_requested.emit(unique[0][1])
            else:
                menu = QtWidgets.QMenu(tr("Select object"), self)
                groups = {}
                for kind, identifier in unique[:8]:
                    groups.setdefault(kind, []).append(identifier)
                for kind, identifiers in groups.items():
                    category = tr("DROP" if kind == "drop" else kind.capitalize())
                    target = menu.addMenu(category) if len(groups)>1 else menu
                    for identifier in identifiers:
                        report = self._reports_by_id.get(identifier) if kind == "report" else None
                        if report is not None and report.kind == "eoir" and report.values:
                            azimuth = (90-math.degrees(report.values[0])) % 360
                            title = f"EO/IR · {azimuth:.2f}° · {report.observed_at:g} s · {identifier}"
                        else:
                            title = f"{category} · {identifier}"
                        action = target.addAction(title)
                        action.triggered.connect(lambda _checked=False, kind=kind, identifier=identifier:
                                                 self.choose_object(kind, identifier))
                if len(unique)>8:
                    menu.addAction(tr("Additional objects are available in the inspector.")).setEnabled(False)
                self._show_picker(menu)
            event.accept()
        else:
            had_track, had_report = self.selected_track is not None, self.selected_report is not None
            self.selected_track = self.selected_report = None
            if had_track:
                self.track_selected.emit("")
            if had_report:
                self.report_selected.emit("")
            self.set_selected_measurement(None)
            self.selected_annotation = None
            self.refresh()

    def _mouse_moved(self, scene_position):
        if not self.getViewBox().sceneBoundingRect().contains(scene_position):
            return
        ray = next((identifier for _, (kind, identifier) in self._nearby(scene_position, 6)
                    if kind == "report" and identifier in self._ray_tooltips), None) if self.automatic_tooltips_enabled else None
        if not self.automatic_tooltips_enabled:
            self._clear_hover_text()
        elif ray is not None:
            QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), self._ray_tooltips[ray], self)
        elif self._hovered_ray is not None:
            QtWidgets.QToolTip.hideText()
        self._hovered_ray = ray
        point = self.getViewBox().mapSceneToView(scene_position)
        if self._annotation_preview is not None or self.interaction_mode.startswith("annotation_"):
            self.annotation_cursor_moved.emit(point.x(), point.y())
        if self.interaction_mode == "route_draw":
            self.route_cursor_moved.emit(point.x(), point.y())
        text = format_position(point.x(), point.y(), self._origin(), self.preferences["coordinate_format"], self.preferences["distance_unit"])
        if self.preferences['coordinate_format'] == 'ENU':
            latitude, longitude, _ = self._origin()
            text += f' · {tr("Scenario origin")}: {latitude:.6f}°, {longitude:.6f}°'
        if self.interaction_mode == "measure" and self._measurement_start is not None:
            self._measurement_preview = self._endpoint(point, self._nearby(scene_position, 18))
            self.refresh()
        self.coordinate_changed.emit(text)

    @contextmanager
    def batch_update(self):
        """Coalesce nested scene changes into one redraw after the outer batch.

        The controller may update truth, selection, preferences and snapshot in
        one logical frame. Deferral changes rendering only, never simulation
        timestamps, data admission or the estimator.
        """
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0 and self._refresh_pending and not self._closing:
                self.refresh()

    def refresh(self):
        if self._closing:
            return
        if self._batch_depth or self._drawing or self._dragging_object is not None:
            self._refresh_pending = True
            return
        self._refresh_pending = False
        self._presentation_timer.stop()
        self._drawing = True
        try:
            self.items_by_layer.clear()
            self._pool_used.clear()
            self._pool_counters.clear()
            self._point_batches.clear()
            self._line_batches.clear()
            self._hits.clear()
            self._segment_hits.clear()
            self._label_hits.clear()
            self._area_hits.clear()
            self._selectable_report_ids.clear()
            self._ray_tooltips.clear()
            self._occupied_labels.clear()
            self._refresh_legend()
            self._draw_background()
            self._position_overlays()
            self._draw_annotations()
            self._draw_sensors()
            self._draw_observations()
            self._draw_tracks()
            self._draw_dropped_tracks()
            self._draw_reference()
            self._draw_editing_overlay()
            self._draw_measurements()
            self._draw_tool_preview()
            if self._origin_marker is not None:
                self._point('scenario_origin', self._origin_marker, '+', '#f4eeac', size=14)
                self._label('scenario_origin', self._origin_marker, tr('Scenario origin'), '#f4eeac')
            self._flush_primitives()
            for key, item in self._item_pool.items():
                if key not in self._pool_used:
                    item.setVisible(False)
        finally:
            self._drawing = False
            if self._refresh_pending and not self._batch_depth and self._dragging_object is None:
                self._presentation_timer.start(0)
            else:
                self._schedule_console_drop_expiry()

    def _draw_editing_overlay(self):
        if self._editing_enabled and self.configuration:
            positions = editable_positions(self.configuration)
            for key in self._editable_selection:
                if key in positions:
                    if key[0] == "sensor":
                        sensor = next((sensor for sensor in self.configuration.sensors if sensor.source_id == key[1]), None)
                        if sensor is None or not self._layer("sensors") or not self._layer(sensor.kind):
                            continue
                    point = self._editable_display_position(key[0], key[1], positions[key])
                    self._point("editable_selection", point, "s", "#ffffff", size=15, filled=False)
        if self._editor_gesture:
            start, end = self._editor_gesture["start"], self._editor_gesture["current"]
            if self._editor_gesture["kind"] == "rectangle":
                self._line("edit_preview", [start, (end[0], start[1]), end, (start[0], end[1]), start], "#8ecfff", width=1.5)
            elif not self._simulator_context:
                self._line("edit_preview", [start, end], "#8ecfff", width=2)
        points = self._freehand_points or self._route_preview
        if points:
            provisional = points+([self._route_cursor] if self._route_cursor is not None else [])
            self._line("route_preview", provisional, "#ffe38f", width=2, style=QtCore.Qt.PenStyle.DashLine)
            for index, point in enumerate(points, 1):
                self._point("route_preview", point, "d", "#ffe38f", size=6)
                self._label("route_preview", point, str(index), "#ffe38f")
            if self._route_cursor is not None:
                self._point("route_preview", self._route_cursor, "+", "#ffe38f", size=7)

    def _draw_dropped_tracks(self):
        if self._track_status_policy is None or not self._layer("tracks"):
            return
        for track, _, _ in self.dropped_track_marks():
            position = (track.state[0], track.state[2])
            self._point("dropped_tracks", position, "x", TRACK_DROP, size=12, filled=False,
                hit=("drop", track.number),
                tooltip=tr("Historical DROP mark; last published position at {time:g} s. This mark is not an active track or an evaluation input.", time=track.time))
            self._label("dropped_tracks", position, self.display_track_identifier(track.number)+" · "+tr("DROP"), TRACK_DROP)

    def auto_fit(self):
        self._cancel_camera_restore()
        points = []
        if self.configuration:
            points.extend((sensor.east, sensor.north) for sensor in self.configuration.sensors if sensor.enabled)
            points.extend((vessel.initial_state[0], vessel.initial_state[2]) for vessel in self.configuration.vessels)
            points.extend((item["east"], item["north"]) for vessel in self.configuration.vessels
                          for item in getattr(vessel, "waypoints", []))
            if self._editing_enabled:
                points.extend((point.state[0], point.state[2])
                              for _, path in self._visible_nominal_paths() for point in path)
        if self.snapshot:
            points.extend((track.state[0], track.state[2]) for track in self.snapshot.tracks)
        if not points:
            west, south, east, north = IBERIA_BOUNDS
            points = [geographic_to_enu(lat, lon, self._origin()) for lat in (south,north) for lon in (west,east)]
        xmin, xmax = min(p[0] for p in points), max(p[0] for p in points)
        ymin, ymax = min(p[1] for p in points), max(p[1] for p in points)
        pad = max(300, max(xmax - xmin, ymax - ymin) * 0.15)
        self.setRange(xRange=(xmin - pad, xmax + pad), yRange=(ymin - pad, ymax + pad), padding=0)

    def camera_state(self):
        view = self.getViewBox()
        ranges = [list(values) for values in view.viewRange()]
        width = max(1.0, view.rect().width())
        return {"range": ranges, "center": [sum(values)/2 for values in ranges],
                "meters_per_pixel": (ranges[0][1]-ranges[0][0])/width}

    def restore_camera(self, state):
        if state is None:
            return
        self._pending_camera = deepcopy(state)
        self._camera_restore_geometry = None
        self._camera_restore_attempts = 0
        self._restore_camera_now(state)
        self._camera_restore_timer.start()

    def _restore_camera_now(self, state):
        if "center" in state and "meters_per_pixel" in state:
            center = state["center"]
            scale = float(state["meters_per_pixel"])
            if not math.isfinite(scale) or scale<=0 or not all(math.isfinite(value) for value in center):
                raise ValueError("Camera center and scale must be finite; scale must be positive.")
            rect = self.getViewBox().rect()
            half_width, half_height = max(1, rect.width())*scale/2, max(1, rect.height())*scale/2
            ranges = [[center[0]-half_width, center[0]+half_width], [center[1]-half_height, center[1]+half_height]]
        else:
            ranges = state["range"]
        self.setRange(xRange=ranges[0], yRange=ranges[1], padding=0)

    def _cancel_camera_restore(self, *_):
        self._pending_camera = None
        self._camera_restore_timer.stop()

    def _camera_layout_changed(self, *_):
        if self._pending_camera is not None and not self._closing:
            self._camera_restore_timer.start()

    def _settle_camera_restore(self):
        if self._pending_camera is None or self._closing:
            return
        # Dock/axis layout can settle after a synchronous result update. Keep
        # the same center and SI scale while that short presentation change
        # completes; manual pan/zoom and explicit auto-fit cancel this work.
        rect = self.getViewBox().rect()
        geometry = (rect.width(), rect.height())
        self._restore_camera_now(self._pending_camera)
        self._camera_restore_attempts += 1
        if geometry == self._camera_restore_geometry or self._camera_restore_attempts>=5:
            self._cancel_camera_restore()
        else:
            self._camera_restore_geometry = geometry
            self._camera_restore_timer.start()

    def _view_changed(self, *_):
        if self._drawing:
            return
        if not self._closing:
            self._presentation_timer.start(0)









    def _position_overlays(self):
        if not hasattr(self, "_legend_button"):
            return
        margin, gap = 6, 4
        bottom_inset = 28 if self.preferences.get("coordinate_format") == "ENU" else margin
        inset = min(bottom_inset, max(0, self.height() - MAP_CONTROL_SIZE - margin))
        control_top = max(0, self.height() - inset - MAP_CONTROL_SIZE)
        self._auto_fit_button.move(margin, control_top)
        self._legend_button.move(margin + MAP_CONTROL_SIZE + gap, control_top)
        controls_end = margin + MAP_CONTROL_SIZE
        if not self._simulator_context:
            controls_end += MAP_CONTROL_SIZE + gap

        footer = self._attribution
        footer.ensurePolished()
        size_key = (footer.text(), footer.font().toString(), footer.logicalDpiX(),
                    footer.devicePixelRatioF())
        if size_key != self._attribution_size_key:
            footer.setWordWrap(False)
            self._attribution_natural_width = footer.sizeHint().width()
            self._attribution_size_key = size_key
        available_width = self.width() - margin - controls_end - gap
        footer_bottom = self.height() - inset
        if available_width < min(120, self._attribution_natural_width):
            # Keep the controls easy to reach even when the attribution needs
            # its own line in a very narrow map.
            footer_bottom = control_top - gap
            available_width = self.width() - 2*margin
        available_width = max(1, available_width)
        wrap = self._attribution_natural_width > available_width
        if footer.wordWrap() != wrap:
            footer.setWordWrap(wrap)
        footer_width = min(self._attribution_natural_width, available_width)
        footer_height = footer.heightForWidth(footer_width) if wrap else footer.sizeHint().height()
        footer.setGeometry(max(0, self.width() - footer_width - margin),
                           max(0, footer_bottom - footer_height),
                           footer_width, footer_height)
        left = min(65, max(5, self.viewport().width() - 130))
        top = min(35, max(0, self.viewport().height() - 30))
        maximum = min(LEGEND_WIDTH, max(1, self.viewport().width() - left - 10))
        bottom = control_top if footer.isHidden() else min(control_top, footer.y())
        self._legend.setMaximumWidth(maximum)
        size = self._legend.sizeHint()
        # A wrapped legend can take up almost the entire map at high DPI.
        # When compressed horizontally, keep half the plot free vertically.
        height = bottom - top
        room = maximum == LEGEND_WIDTH or 2 * size.height() <= height
        self._legend_fits = maximum >= 110 and size.height() + gap <= height and room
        if self._legend_fits:
            self._legend.setGeometry(QtCore.QRect(QtCore.QPoint(left, top), size))
        self._update_legend_visibility()
        self._legend.raise_()
        footer.raise_()
        self._auto_fit_button.raise_()
        self._legend_button.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_overlays()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        if self._legend_popup is not None:
            self._legend_popup.hide()
        self._presentation_timer.stop()
        self._released_drag_timer.stop()
        self._cancel_camera_restore()
        if self._atlas is not None:
            self._atlas.close()
            self._atlas = None

    def close(self):
        # pyqtgraph 0.14 close() is not idempotent; Qt owners and test fixtures
        # may both close a widget during teardown.
        if self.plotItem is None:
            return True
        return super().close()
