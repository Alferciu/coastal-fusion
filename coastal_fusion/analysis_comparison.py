"""Compare saved campaign series at the common publication instants."""
import math

from PySide6 import QtCore, QtWidgets
import pyqtgraph as pg

from .analysis_controls import AnalysisViewBox, TimeAxis, cost_unit, format_time
from .desktop_views import _table, _fill_table
from .i18n import register_translations, tr
from .plot_readout import ordinary_number
from . import i18n


register_translations({
    "Variant": "Variante",
    "Variant comparison": "Comparación de variantes",
    "Immediate": "Inmediato",
    "Available groups · {wait:g} s": "Por grupos disponibles · {wait:g} s",
    "Cycles · {period:g} s": "Por ciclos · {period:g} s",
    "{variant} · {status}": "{variant} · {status}",
    "Comparison metric": "Métrica de comparación",
    "Radar position AoI": "AoI de posición radar",
    "AIS position AoI": "AoI de posición AIS",
    "AIS identity AoI": "AoI de identidad AIS",
    "EO/IR classification AoI": "AoI de clasificación EO/IR",
    "Radar position available": "Disponibilidad de posición radar",
    "AIS position available": "Disponibilidad de posición AIS",
    "AIS identity available": "Disponibilidad de identidad AIS",
    "EO/IR classification available": "Disponibilidad de clasificación EO/IR",
    "Use the same publication instant to compare variants. Gaps are missing values. Availability is 1 when at least one confirmed track has that attribute.":
        "Compara variantes en el mismo instante de publicación. Los huecos indican valores ausentes. La disponibilidad es 1 cuando al menos una traza confirmada tiene ese atributo.",
    "Completed": "Completada",
    "Failed": "Fallida",
    "No completed variants": "Sin variantes completadas",
    "Capture incomplete": "Captura incompleta",
    "Publication missing": "Publicación ausente",
    "Zero confirmed tracks": "Cero trazas confirmadas",
    "{count} confirmed tracks": "{count} trazas confirmadas",
    "Comparison at {time}": "Comparación en {time}",
    "Reference available": "Referencia disponible",
})


_METRICS = (
    ("GOSPA", "gospa", "metric", "m"),
    ("Localisation", "localisation", "metric", "cost"),
    ("Omissions", "missed", "metric", "cost"),
    ("False tracks", "false", "metric", "cost"),
    ("Radar position AoI", "radar_position_aoi", "aoi", "s"),
    ("AIS position AoI", "ais_position_aoi", "aoi", "s"),
    ("AIS identity AoI", "identity_aoi", "aoi", "s"),
    ("EO/IR classification AoI", "classification_aoi", "aoi", "s"),
    ("Radar position available", "radar_position_aoi", "availability", ""),
    ("AIS position available", "ais_position_aoi", "availability", ""),
    ("AIS identity available", "identity_aoi", "availability", ""),
    ("EO/IR classification available", "classification_aoi", "availability", ""),
)


def variant_label(variant, *, include_status=False):
    if variant["policy"] == "immediate":
        label = tr("Immediate")
    elif variant["policy"] == "available":
        label = tr("Available groups · {wait:g} s", wait=variant["group_wait"])
    elif variant["policy"] == "reference":
        label = tr("Cycles · {period:g} s", period=variant["cycle_period"])
    else:
        label = variant.get("label") or variant["id"]
    if include_status and variant["status"] != "completed":
        status = tr({"failed": "Failed", "pending": "Pending"}.get(variant["status"], variant["status"]))
        return tr("{variant} · {status}", variant=label, status=status)
    return label


class VariantComparison(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.variants = []
        self._data = {}
        self._selected = None
        self._instant = None
        self._order = 2
        self.curves = {}
        layout = QtWidgets.QVBoxLayout(self)
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(QtWidgets.QLabel("Comparison metric"))
        self.metric = QtWidgets.QComboBox()
        for label, *_ in _METRICS:
            self.metric.addItem(label)
        controls.addWidget(self.metric)
        controls.addStretch()
        layout.addLayout(controls)
        self.axis = TimeAxis('bottom', 'Time')
        view = AnalysisViewBox()
        self.plot = pg.PlotWidget(background="#0c1722", axisItems={'bottom': self.axis}, viewBox=view)
        view.plot_item = self.plot.getPlotItem()
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        self.plot.addLegend()
        self.cursor = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen('#d2dee9', width=1))
        self.plot.addItem(self.cursor, ignoreBounds=True)
        self.plot.setToolTip("Use the same publication instant to compare variants. Gaps are missing values. Availability is 1 when at least one confirmed track has that attribute.")
        layout.addWidget(self.plot, 1)
        self.time_label = QtWidgets.QLabel()
        self.time_label.setProperty("dynamic_text", True)
        layout.addWidget(self.time_label)
        self.table = _table(("Variant", "Publication", "Simulated reference", "Published value"))
        self.table.verticalHeader().hide()
        layout.addWidget(self.table)
        self.metric.currentIndexChanged.connect(self._refresh)

    def configure(self, variants, order):
        self.variants = list(variants)
        row_height = self.table.verticalHeader().defaultSectionSize()
        header_height = self.table.horizontalHeader().sizeHint().height()
        self.table.setMaximumHeight(header_height + row_height * min(len(variants), 6) + 2 * self.table.frameWidth())
        self._order = order
        self._data = {row["id"]: {} for row in variants}
        self._selected = self._instant = None
        self._refresh()

    def set_series(self, rows):
        for variant, stamp, gospa, localisation, missed, false, aoi, availability in rows:
            self._data[variant][stamp] = (dict(gospa=gospa, localisation=localisation, missed=missed, false=false),
                                          aoi, availability)
        self._refresh()

    def select_variant(self, variant):
        self._selected = variant
        self._refresh()

    def set_time(self, stamp):
        self._instant = stamp
        if stamp is not None:
            self.cursor.setValue(stamp)
        self.cursor.setVisible(stamp is not None)
        self._refresh_table()

    @staticmethod
    def _value(row, kind, key):
        if row is None:
            return None
        return row[{"metric": 0, "aoi": 1, "availability": 2}[kind]].get(key)

    def _metric(self):
        label, key, kind, unit = _METRICS[max(0, self.metric.currentIndex())]
        return label, key, kind, cost_unit(self._order) if unit == "cost" else unit

    def _refresh(self):
        label, key, kind, suffix = self._metric()
        self.plot.setLabel('left', tr(label), units=suffix or None)
        self.plot.getAxis('left').setTicks([[(0, '0'), (1, '1')]] if kind == "availability" else None)
        for item in self.curves.values():
            self.plot.removeItem(item)
        self.curves.clear()
        latest = 0.0
        colours = ('#ffd166', '#5bc0eb', '#9be28f', '#df91ff', '#ff9770', '#75e3db')
        for index, variant in enumerate(self.variants):
            identifier = variant["id"]
            values = self._data[identifier]
            if not values:
                continue
            x = sorted(values)
            y = [self._value(values[time], kind, key) for time in x]
            latest = max(latest, x[-1])
            valid = sum(value is not None for value in y)
            if not valid:
                continue
            immediate = variant["policy"] == "immediate"
            colour = "#dce4ef" if immediate else colours[index % len(colours)]
            pen = pg.mkPen(colour, width=3 if identifier == self._selected else 1.5,
                           style=QtCore.Qt.PenStyle.DashLine if immediate else QtCore.Qt.PenStyle.SolidLine)
            self.curves[identifier] = self.plot.plot(x, [math.nan if value is None else float(value) for value in y],
                name=variant_label(variant), pen=pen,
                symbol='o' if valid <= 100 else None, symbolSize=4, symbolBrush=colour, symbolPen=None,
                connect='finite')
        self.axis.set_extent(latest)
        self.set_time(self._instant)

    def _refresh_table(self):
        _, key, kind, unit = self._metric()
        instant = self._instant
        self.time_label.setText(tr("Comparison at {time}", time=format_time(instant)) if instant is not None else "")
        rows = []
        for variant in self.variants:
            row = self._data[variant["id"]].get(instant)
            publication = reference = "—"
            if row:
                availability = row[2]
                reference = tr("Reference available" if availability["reference"] else "No reference")
                if availability["publication"]:
                    count = availability["confirmed_tracks"]
                    publication = tr("Zero confirmed tracks") if count == 0 else tr("{count} confirmed tracks", count=count)
                else:
                    publication = tr("Publication missing")
            value = self._value(row, kind, key)
            if value is None:
                formatted = "—"
            elif kind == "availability":
                formatted = str(int(value))
            else:
                formatted = f"{ordinary_number(value, spanish=i18n.language() == 'es_ES')} {unit}"
            rows.append([variant_label(variant, include_status=True), publication, reference, formatted])
        _fill_table(self.table, rows)

    def retranslate(self):
        self.axis.retranslate()
        self._refresh()
