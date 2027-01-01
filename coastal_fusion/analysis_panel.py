"""Read-only playback of one current-format SQLite recording."""
from collections import OrderedDict
from bisect import bisect_left, bisect_right
from concurrent.futures import CancelledError
from dataclasses import asdict, replace
from datetime import datetime
import json
import math
from pathlib import Path
import sqlite3
import time
from PySide6 import QtCore, QtWidgets
import pyqtgraph as pg
from .config import ScenarioConfig
from .domain import RunResult
from .map_view import MapWidget
from .analysis_controls import AXIS_SCALE_HELP, AnalysisViewBox, TimeAxis, PlotWindow, format_age, format_time, TimeText, cost_unit
from .track_selector import TrackSelector
from .analysis_workspace import AnalysisWorkspace
from .analysis_queries import AnalysisQueries, RecordingCheck
from .analysis_comparison import VariantComparison, variant_label
from .batch_results_dialog import BatchResultsDialog
from .plot_readout import age_at, nearby_publication, ordinary_number, recorded_metric_line
from .project_paths import batch_directory, recordings_directory
from . import i18n
from .i18n import language, signals
from .analysis_tables import DetailTable, PageBar
from .desktop_views import _button, _table, _fill_table, _public_config
from .i18n import tr, register_translations, translate_widget_tree

register_translations({
    'Scientific analysis…': 'Análisis científico…',
    'Open figure recipe…': 'Abrir receta de figura…',
    'Campaign analysis…': 'Análisis de campañas…',
    'Open configurable charts and statistics in a separate window. Playback and map stay here.':
        'Abre gráficas y estadísticas configurables en otra ventana. La reproducción y el mapa siguen aquí.',
    'Checking recording…':'Comprobando la grabación…',
    'Checking stored publications…':'Comprobando las publicaciones…',
    'Checking recorded times…':'Comprobando los instantes registrados…',
    'Reading an isolated recording copy…':'Leyendo una copia aislada de la grabación…',
    'The recording changed during analysis. Reload the files.':'La grabación cambió durante el análisis. Vuelve a abrirla.',
    'An outstanding rollback journal prevents archived analysis.':'La grabación tiene una transacción de escritura pendiente.',
    'Incomplete recorded campaign grid.':'Faltan instantes esperados en la campaña.',
    'The campaign grid omits stored publications.':'Faltan publicaciones grabadas en la serie de la campaña.',
    'The campaign grid omits a recorded reference.':'Falta una referencia grabada en la serie de la campaña.',
    'Inconsistent campaign publication or reference.':'La publicación o la referencia de la campaña no es coherente.',
    'Inconsistent recorded age and availability.':'La edad registrada y su disponibilidad no concuerdan.',
    'Inconsistent number of confirmed tracks.':'El recuento de trazas confirmadas no concuerda.',
    'Loading history… {percent}%':'Cargando el historial… {percent} %',
    'Invalid recording metadata.':'Los metadatos de la grabación no son válidos.',
    'Invalid recording configuration.':'La configuración de la grabación no es válida.',
    'Invalid recording execution.':'La ejecución de la grabación no es válida.',
    'Invalid publication time.':'El instante de publicación no es válido.',
    'Invalid publication index.':'El índice de publicaciones no es válido.',
    'Invalid campaign variant identifier.':'El identificador de variante no es válido.',
    'Invalid recorded state vector.':'El vector de estado grabado no es válido.',
    'Invalid or duplicate recorded identifier.':'Hay un identificador no válido o repetido en la grabación.',
    'Invalid recorded metric.':'La métrica grabada no es válida.',
    'Invalid recorded age.':'La edad grabada no es válida.',
    'Invalid recorded report time.':'El instante del informe grabado no es válido.',
    'Invalid recorded event.':'El evento grabado no es válido.',
    'Invalid recording data. {error}':'Hay datos no válidos en la grabación. {error}',
    'Export results…':'Exportar resultados…',
    'Variant on map':'Variante en el mapa',
    'Choose which variant is shown on the map, in the Inspector and in the recording tables.':'Elige qué variante se muestra en el mapa, el Inspector y las tablas de la grabación.',
    'Compare variants…':'Comparar variantes…',
    'Open the metrics of all variants together at the playback time.':'Abre la comparación de las métricas de todas las variantes en el instante consultado.',
    'No publication at {time}. Showing {display_time}.':'Sin publicación en {time}. Se muestra la de {display_time}.',
    'SQLite recording (*.sqlite)':'Grabación SQLite (*.sqlite)',
    'Export reports, metrics, tracks and reference as CSV, with the configuration and events.':'Exporta informes, métricas, trazas y referencia en CSV, junto con la configuración y los eventos.',
    'Show the simulated reference stored for evaluation.':'Muestra la referencia simulada guardada para evaluar.',
    'No recorded reference':'Sin referencia grabada',
    'No recorded publications':'Sin publicaciones grabadas',
    'No evaluation':'Sin evaluar',
    'Sources':'Fuentes', 'Recording duration':'Duración',
    'Recording interval':'Intervalo de grabación', 'Incorporated':'Incorporados',
    'Metrics at selected publication':'Métricas de la publicación seleccionada',
    'All tracks':'Todas las trazas',
    'Points retain published ages. Lines use recorded incorporations and observation origins.':'Los puntos conservan las edades publicadas. Las líneas usan las incorporaciones registradas y el origen de cada observación.',
    'When the sensor made the observation.':'Cuándo realizó la observación el sensor.',
    'When the Console received the report.':'Cuándo recibió el informe la Consola.',
    'When the Console incorporated the report.':'Cuándo incorporó el informe la Consola.',
    'Complete recording history; the vertical line is the playback cursor.':'Historial de la grabación completa; la línea vertical es el cursor de reproducción.',
    'Historical track':'Traza histórica', 'All report states':'Todos los estados de informe',
    'Radar position':'Posición radar', 'AIS position':'Posición AIS',
    'Simulated reference':'Referencia simulada', 'All events':'Todos los eventos', 'Other events':'Otros eventos',
    'Associated':'Asociados', 'Without association':'Sin asociación', 'Rejected':'Rechazados',
    'Pending':'Pendientes', 'Duplicates':'Duplicados', 'Processed':'Procesados', 'System':'Sistema',
    'Publications':'Publicaciones', 'Simulated time':'Tiempo simulado',
    'Analysis query failed: {error}':'Error al consultar Análisis: {error}',
    'Choose a recorded historical track':'Elegir una traza del historial grabado',
    'This recorded track has no published states; no AoI history is invented.':'Esta traza grabada no tiene estados publicados; no se inventa un historial de AoI.',
    'Choose the confirmed-track mean or the history of one track, including its candidate period.':'Elige la media de trazas confirmadas o el historial de una traza, incluido su periodo de candidatura.',
})


register_translations({
    'Move the pointer over the plot to inspect values.': 'Mueve el cursor sobre la gráfica para consultar valores.',
    'Recorded publication': 'Publicación grabada',
    'Published value': 'Valor publicado',
    'Temporal reconstruction': 'Reconstrucción temporal',
    'Recorded incorporation': 'Incorporación registrada',
    'Snap to points': 'Ajustar a puntos',
    'Snap to nearby publications or recorded incorporations.': 'Ajusta el cursor a publicaciones o incorporaciones registradas cercanas.',
    'Total GOSPA (m)': 'GOSPA total (m)',
    'Component costs': 'Costes de componentes',
    'Localisation': 'Localización',
    'Omissions': 'Omisiones',
    'False tracks': 'Falsas trazas',
    'Switch between total GOSPA and its component costs. Points are recorded evaluations.': 'Cambia entre GOSPA total y los costes por componente. Los puntos son evaluaciones registradas.',
    'Starts candidate': 'Inicia candidata',
    'Kinematic association': 'Asociación cinemática',
    'Attribute update': 'Actualiza atributo',
    'Bearing association': 'Asociación angular',
    'No compatible track': 'Sin traza compatible',
    'Ambiguous': 'Ambigua',
    'Duplicate': 'Duplicado',
    'Out of sequence': 'Fuera de secuencia',
    'Group closed': 'Grupo cerrado',
    'Group not declared': 'Grupo sin declarar',
    'Outside group': 'Fuera del grupo',
    'Capacity reached': 'Límite de capacidad',
    'Track numbers exhausted': 'Numeración agotada',
    'Invalid report': 'Informe inválido',
    'Source loss': 'Pérdida en origen',
    'Channel loss': 'Pérdida en el canal',
    'Outside the interval': 'Fuera del intervalo',
    'Execution ended': 'Ejecución finalizada',
    'Processing detail': 'Detalle de procesamiento',
})


_REPORT_REASON_BY_STATUS = {
    'duplicate': 'Duplicate',
    'duplicate_ais': 'Duplicate',
    'rejected_out_of_sequence': 'Out of sequence',
    'rejected_group_closed': 'Group closed',
    'rejected_group_contract': 'Group not declared',
    'rejected_group_membership': 'Outside group',
    'rejected_capacity': 'Capacity reached',
    'invalid': 'Invalid report',
    'invalid_source': 'Invalid report',
    'dropped_generation': 'Source loss',
    'dropped_channel': 'Channel loss',
    'pending_outside_interval': 'Outside the interval',
    'execution_ended_unprocessed': 'Execution ended',
}
_REPORT_REASON_BY_ASSOCIATION = {
    'new_candidate': 'Starts candidate',
    'candidate_update': 'Kinematic association',
    'confirmed_update': 'Kinematic association',
    'attribute_update': 'Attribute update',
    'associated': 'Bearing association',
    'unassociated': 'No compatible track',
    'ambiguous': 'Ambiguous',
    'initiation_exhausted': 'Track numbers exhausted',
}


def _report_reason(record):
    if record.status == 'incorporated' or record.association == 'initiation_exhausted':
        reason = _REPORT_REASON_BY_ASSOCIATION.get(record.association)
        if reason is not None:
            return reason
    return _REPORT_REASON_BY_STATUS.get(record.status) or ('Processing detail' if record.reason else None)


class _ActionRows(QtWidgets.QLayout):
    """Keep the original button order, wrapping at the translated size hints."""

    def __init__(self):
        super().__init__()
        self._items = []

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < self.count() else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < self.count() else None

    def hasHeightForWidth(self):
        return True

    def minimumSize(self):
        size = QtCore.QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def sizeHint(self):
        width = sum(item.sizeHint().width() for item in self._items)
        width += max(0, self.count() - 1) * max(0, self.spacing())
        return QtCore.QSize(width, self.heightForWidth(width))

    def heightForWidth(self, width):
        return self._arrange(width)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect.width(), rect.topLeft())

    def _arrange(self, width, origin=None):
        x = y = height = 0
        gap = max(0, self.spacing())
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint()
            if x and x + size.width() > width:
                y += height + gap
                x = height = 0
            if origin is not None:
                item.setGeometry(QtCore.QRect(origin + QtCore.QPoint(x, y), size))
            height = max(height, size.height())
            x += size.width() + gap
        return y + height


class AnalysisPane(QtWidgets.QWidget):
    """Indexed recording playback; never reconstructs a source simulator."""

    frame_changed = QtCore.Signal(object, object, object)
    recording_opened = QtCore.Signal()
    recording_closing = QtCore.Signal()
    status_message = QtCore.Signal(str)

    def __init__(self, preferences, parent=None, *, embedded=False):
        super().__init__(parent)
        self.reader = None
        self.recording_source = None
        self._frame_count = 0
        self._has_recorded_reference = False
        self.index = 0
        self._playing = False
        self._scrubbing = self._scrub_resume = False
        self._frame_cache = OrderedDict()
        self._plot_history = []
        self._gospa_hover_points = []
        self._aoi_hover_points = {}
        self._metric_details = []
        self._metric_times = []
        self._aoi_evolution = {}
        self._aoi_publication = {}
        self._aoi_incorporation_times = {}
        self._aoi_snap_times = []
        self._plot_selected = None
        self._known_track_first_seen = {}
        self._query_worker = None
        self._opening = None
        self._query_tokens = {}
        self._history_cache = OrderedDict()
        self._history_ready = False
        self._source_names = {}
        self._scope_start = 0
        self._scope_end = -1
        self._anchor_wall = self._anchor_time = 0.0
        self._last_reports_key = None
        self._query_status_message = None
        self._campaign_variants = []
        self._comparison_loaded = False
        self._comparison_dialog = None
        self.variant_comparison = None
        self._batch_results = None
        self.study = None
        self.recipe_study = None
        self.config = ScenarioConfig(vessels=[], sensors=[])
        self.embedded = embedded
        self._init_publications(preferences)
        if embedded:
            # Snapshot and display aliases for the Inspector, never a second workspace.
            self.map.setParent(self)
            self.map.hide()
            self.truth_check.hide()
            self.plot_cursors = ()
            self.plot_readouts = ()
            _, layout = self._build_tables()
            layout.insertWidget(1, self.aoi_track)
            self.metrics.setMaximumHeight(16777215)
            layout.addStretch()
            return
        layout = QtWidgets.QVBoxLayout(self)
        buttons = _ActionRows()
        layout.addLayout(buttons)
        self.open_batch_button = _button("Open batch results…", self.open_batch_dialog)
        self.study_button = _button("Scientific analysis…", self.open_study)
        self.recipe_button = _button("Open figure recipe…", self.open_figure_recipe)
        self.campaign_button = _button("Campaign analysis…", self.open_campaign_analysis)
        self.campaign_button.setToolTip("Compare completed runs and their statistics without starting a campaign.")
        self.recipe_button.setToolTip("Open a saved figure composition and check its data sources.")
        self.study_button.setToolTip("Open configurable charts and statistics in a separate window. Playback and map stay here.")
        batch_help = "Open a batch folder to consult its recorded statistics."
        self.open_batch_button.setProperty("translation_tooltip", batch_help)
        self.open_batch_button.setToolTip(tr(batch_help))
        self.close_button = _button("Close recording", self.close_recording)
        self.export_button = _button("Export results…", self.export_dialog)
        export_help = "Export reports, metrics, tracks and reference as CSV, with the configuration and events."
        self.export_button.setProperty('translation_tooltip', export_help)
        self.export_button.setToolTip(tr(export_help))
        self._file_buttons = (self.open_button, self.open_batch_button, self.study_button, self.campaign_button,
                              self.recipe_button, self.close_button, self.export_button)
        for widget in (*self._file_buttons, self.play_button,
                       self.restart_button, self.previous_button, self.next_button, self.rate):
            buttons.addWidget(widget)
        variant_layout = self.variant_controls.layout()
        self.compare_variants_button = _button("Compare variants…", self.open_variant_comparison)
        self.compare_variants_button.setToolTip("Open the metrics of all variants together at the playback time.")
        variant_layout.addWidget(self.compare_variants_button)
        variant_layout.addStretch()
        self.variant_controls.hide()
        layout.addWidget(self.variant_controls)
        self.compact_controls = QtWidgets.QCheckBox("Compact controls")
        self.compact_controls.setToolTip("Hide file actions and recording details. Clear to show them again.")
        checks = QtWidgets.QHBoxLayout()
        checks.addWidget(self.truth_check)
        checks.addWidget(self.compact_controls)
        checks.addStretch()
        layout.addLayout(checks)
        layout.addWidget(self.label)
        self.compact_time = QtWidgets.QLabel()
        self.compact_time.setProperty("dynamic_text", True)
        self.compact_time.setProperty("dynamic_tooltip", True)
        self.compact_time.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.compact_time.setWordWrap(True)
        self.compact_time.hide()
        layout.addWidget(self.compact_time)
        self.compact_controls.toggled.connect(self._compact_header)
        layout.addWidget(self.query_status)
        layout.addWidget(self.map, 3)
        self.rate.currentIndexChanged.connect(self._rate_changed)
        layout.addWidget(self.slider)
        metrics_page, metrics_layout = self._build_tables()
        plot_controls = QtWidgets.QHBoxLayout()
        self.centre_plots = _button("Centre plots", self.center_plots)
        self.centre_plots.setProperty('translation_tooltip', AXIS_SCALE_HELP)
        plot_controls.addWidget(self.centre_plots)
        plot_controls.addStretch()
        metrics_layout.addLayout(plot_controls)
        plots = QtWidgets.QHBoxLayout()
        self.gospa_time_axis=TimeAxis('bottom','Time')
        self.aoi_time_axis=TimeAxis('bottom','Time')
        self.aoi_age_axis=TimeAxis('left','AoI')
        self.gospa_plot = pg.PlotWidget(background="#0c1722",axisItems={'bottom':self.gospa_time_axis}, viewBox=AnalysisViewBox())
        self.gospa_plot.setMinimumHeight(170)
        self.gospa_plot.setLabel("left", "GOSPA", units="m")
        self.gospa_plot.getAxis('left').enableAutoSIPrefix(False)
        self.gospa_curve = self.gospa_plot.plot(pen=None, symbol='o', symbolSize=5,
                                               symbolBrush='#ffd166', symbolPen=None)
        self.gospa_line = self.gospa_plot.plot(pen=pg.mkPen('#ffd166', width=2), connect='finite')
        self.gospa_component_series = (('localisation', '#42b7f5', 'Localisation'),
                                       ('missed', '#ffbc70', 'Omissions'),
                                       ('false', '#c39bff', 'False tracks'))
        self.gospa_stack = QtWidgets.QStackedWidget()
        self.gospa_stack.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                                       QtWidgets.QSizePolicy.Policy.Ignored)
        self.gospa_stack.addWidget(self.gospa_plot)
        self.gospa_components = QtWidgets.QWidget()
        self.gospa_stack.addWidget(self.gospa_components)
        component_layout = QtWidgets.QVBoxLayout(self.gospa_components)
        component_layout.setContentsMargins(0, 0, 0, 0)
        component_layout.setSpacing(0)
        self.gospa_component_axes = {}
        self.gospa_component_plots = {}
        self.gospa_component_curves = {}
        for index, (name, color, _title) in enumerate(self.gospa_component_series):
            axis = TimeAxis('bottom', 'Time')
            plot = pg.PlotWidget(background='#0c1722', axisItems={'bottom': axis}, viewBox=AnalysisViewBox())
            show_time = index == len(self.gospa_component_series)-1
            plot.setMinimumHeight(125 if show_time else 90)
            cost_axis = plot.getAxis('left')
            cost_axis.setWidth(73)
            cost_axis.setTickDensity(.55)
            cost_axis.enableAutoSIPrefix(False)
            if not show_time:
                plot.hideAxis('bottom')
            self.gospa_component_axes[name] = axis
            self.gospa_component_plots[name] = plot
            self.gospa_component_curves[name] = plot.plot(pen=pg.mkPen(color, width=1.5),
                symbol='o', symbolSize=4, symbolBrush=color, symbolPen=None, connect='finite')
            component_layout.addWidget(plot, 1)
        self._gospa_component_fields = {plot: name for name, plot in self.gospa_component_plots.items()}
        self._syncing_gospa_ranges = False
        for plot in self.gospa_component_plots.values():
            plot.getViewBox().sigXRangeChanged.connect(lambda _view, limits, target=plot:
                                                      self._sync_gospa_ranges(target, limits))
        self.aoi_plot = pg.PlotWidget(background="#0c1722",axisItems={'bottom':self.aoi_time_axis,'left':self.aoi_age_axis}, viewBox=AnalysisViewBox())
        self.aoi_plot.setMinimumHeight(125)
        self.aoi_plot.getViewBox().sigYRangeChanged.connect(
            lambda _view, limits: self.aoi_age_axis.set_extent(max(abs(value) for value in limits)))
        all_plots = (self.gospa_plot, self.aoi_plot, *self.gospa_component_plots.values())
        for plot in all_plots:
            margins = (8, 2, 18, 2) if plot in self._gospa_component_fields else (8, 8, 18, 12)
            plot.getPlotItem().layout.setContentsMargins(*margins)
            plot.getPlotItem().hideButtons()
            plot.getPlotItem().setMenuEnabled(False, enableViewBoxMenu=True)
            view = plot.getViewBox()
            view.plot_item = plot.getPlotItem()
            view.enableAutoRange(x=False, y=True)
            view.setAutoVisible(y=True)
            view.sigTimeZoomStarting.connect(lambda target=plot: self._preserve_plot_heights(target))
            view.sigXRangeChanged.connect(lambda _, limits, axis=plot.getAxis('bottom'):
                                          axis.set_extent(max(map(abs, limits))))
            plot.scene().sigMouseMoved.connect(lambda position, target=plot: self._plot_hover(target, position))
        # Original publication values stay identifiable; the separate lines
        # reconstruct ageing and instantaneous updates without rerunning tracking.
        self.aoi_series = (("radar_position_aoi", "#42b7f5", "Radar position"),
                           ("ais_position_aoi", "#c39bff", "AIS position"),
                           ("identity_aoi", "#52dfbd", "AIS identity"),
                           ("classification_aoi", "#ffbc70", "EO/IR class"))
        self.aoi_curves = {name: self.aoi_plot.plot(pen=None, symbol='o', symbolSize=4,
                                                  symbolBrush=color, symbolPen=None, name=tr(label))
                           for name, color, label in self.aoi_series}
        self.aoi_evolution_curves = {name: self.aoi_plot.plot(pen=pg.mkPen(color, width=2))
                           for name, color, _label in self.aoi_series}
        self.plot_cursors = []
        for plot in all_plots:
            cursor = pg.InfiniteLine(pos=0, angle=90, pen=pg.mkPen('#c39bff', width=1))
            plot.addItem(cursor, ignoreBounds=True)
            self.plot_cursors.append(cursor)
        self.gospa_window=PlotWindow('GOSPA')
        self.aoi_window=PlotWindow('AoI')
        self.gospa_view = QtWidgets.QComboBox()
        self.gospa_view.addItem(tr('Total GOSPA (m)'), None)
        self.gospa_view.setItemData(0, 'Total GOSPA (m)', int(QtCore.Qt.ItemDataRole.UserRole)+41)
        gospa_view_help = 'Switch between total GOSPA and its component costs. Points are recorded evaluations.'
        self.gospa_view.setToolTip(tr(gospa_view_help))
        self.gospa_view.setProperty('translation_tooltip', gospa_view_help)
        self.gospa_view.currentIndexChanged.connect(self._set_gospa_view)
        self.aoi_snap = QtWidgets.QCheckBox(tr('Snap to points'))
        self.aoi_snap.setProperty('translation_text', 'Snap to points')
        snap_help = 'Snap to nearby publications or recorded incorporations.'
        self.aoi_snap.setToolTip(tr(snap_help))
        self.aoi_snap.setProperty('translation_tooltip', snap_help)
        self.aoi_snap.toggled.connect(lambda _: self._clear_plot_readout(self.aoi_plot))
        self.aoi_legend = QtWidgets.QWidget()
        legend_layout = QtWidgets.QGridLayout(self.aoi_legend)
        legend_layout.setContentsMargins(0, 0, 0, 0)
        self.aoi_checks = {}
        for index, (name, color, label) in enumerate(self.aoi_series):
            check = QtWidgets.QCheckBox(tr(label))
            check.setProperty('translation_text', label)
            check.setStyleSheet(f'color: {color}')
            check.setChecked(True)
            check.toggled.connect(lambda enabled, key=name: self._set_aoi_visibility(key, enabled))
            row, column = {'radar_position_aoi': (0, 0), 'ais_position_aoi': (0, 1),
                           'classification_aoi': (1, 0), 'identity_aoi': (1, 1)}[name]
            legend_layout.addWidget(check, row, column)
            self.aoi_checks[name] = check
        self.plot_readouts = {}
        self.hover_cursors = {}
        self.hover_markers = {}
        for plot in all_plots:
            hover_pen = (pg.mkPen('#e8edf3', width=1) if plot is self.aoi_plot
                         else pg.mkPen('#74d6df', width=1, style=QtCore.Qt.PenStyle.DotLine))
            cursor = pg.InfiniteLine(angle=90, movable=False, pen=hover_pen)
            cursor.setVisible(False)
            plot.addItem(cursor, ignoreBounds=True)
            marker = pg.PlotDataItem(pen=None, symbol='o', symbolSize=10,
                                    symbolBrush=None, symbolPen=pg.mkPen('#e8edf3', width=2))
            plot.addItem(marker, ignoreBounds=True)
            marker.setVisible(False)
            self.hover_cursors[plot] = cursor
            self.hover_markers[plot] = marker
            viewport = plot.viewport()
            label = QtWidgets.QLabel(viewport)
            label.setObjectName('plotValueReadout')
            label.setProperty('dynamic_text', True)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
            label.setWordWrap(plot not in self._gospa_component_fields)
            label.setMargin(6)
            label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setStyleSheet('QLabel#plotValueReadout { background: #132638; border: 1px solid #46617a; }')
            label.hide()
            self.plot_readouts[plot] = label
        plot_panels = []
        for plot,control,legend in ((self.gospa_plot,self.gospa_window,self.gospa_view),(self.aoi_plot,self.aoi_window,self.aoi_legend)):
            panel=QtWidgets.QVBoxLayout()
            panel.addWidget(control)
            if plot is self.aoi_plot:
                selection = QtWidgets.QHBoxLayout()
                selection.addWidget(QtWidgets.QLabel("Historical track"))
                selection.addWidget(self.aoi_track, 1)
                selection.addWidget(self.aoi_snap)
                panel.addLayout(selection)
                description = QtWidgets.QLabel("Points retain published ages. Lines use recorded incorporations and observation origins.")
                description.setWordWrap(True)
                panel.addWidget(description)
            panel.addWidget(self.gospa_stack if plot is self.gospa_plot else plot,1)
            panel.addWidget(legend)
            plots.addLayout(panel,1)
            plot_panels.append(panel)
            control.changed.connect(lambda:self.set_frame(self.index))
            plot.getViewBox().sigRangeChangedManually.connect(control.suspend)
        self.gospa_window.set_information('GOSPA compares confirmed positions with the reference at the same instant. Total in metres; costs add before the p-root.')
        self.aoi_window.set_information('Age of information in seconds since the observation that supplied each value. The mean uses confirmed tracks with that value.')
        for plot in self.gospa_component_plots.values():
            plot.getViewBox().sigRangeChangedManually.connect(self.gospa_window.suspend)
        self._set_gospa_view()
        aoi_track_help = 'Choose the confirmed-track mean or the history of one track, including its candidate period.'
        self.aoi_track.setProperty('translation_tooltip', aoi_track_help)
        self.aoi_track.setToolTip(tr(aoi_track_help))
        metrics_layout.insertLayout(1, plots, 1)
        # Reserve the actual controls + plot + table height; a smaller outer
        # tab height clips both plot axes/legend even with plot minimum sizes.
        metrics_page.setMinimumHeight(375)
        self.tabs.setMinimumHeight(400)
        self.tabs.setMaximumHeight(530)
        layout.addWidget(self.tabs, 2)
        # These are the same recorded views, moved into native dock panels.
        # Changing their layout never invokes the simulator or the evaluator.
        metrics_layout.removeItem(plots)
        detached_plots=[]
        while plots.count():
            child=plots.takeAt(0).layout()
            holder=QtWidgets.QWidget()
            holder.setLayout(child)
            detached_plots.append(holder)
        layout.removeWidget(self.map)
        layout.removeWidget(self.tabs)
        metrics_page.setMinimumHeight(0)
        self.tabs.setMinimumHeight(0)
        self.tabs.setMaximumHeight(16777215)
        self.metrics.setMaximumHeight(16777215)
        self.dock_workspace=AnalysisWorkspace(self.map,*detached_plots,self.tabs,self)
        # A saved dock arrangement can be larger than the current screen.
        # Leave playback and source actions reachable above the scroll area.
        viewport = QtWidgets.QScrollArea()
        viewport.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        viewport.setWidgetResizable(True)
        viewport.setWidget(self.dock_workspace)
        layout.addWidget(viewport, 1)
        for plot in self.plot_readouts:
            plot.viewport().installEventFilter(self)
        self.retranslate_ui()

    def _build_tables(self):
        self.tabs = QtWidgets.QTabWidget()
        metric_headers = ("Time", "GOSPA", "Localiz.", "Omissions", "False", "Position AoI", "Identity AoI", "Class AoI")
        self.metrics = _table(metric_headers)
        header = self.metrics.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        self.metrics.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.metrics.setWordWrap(False)
        # Size initial columns once for both languages and typical recorded
        # values. Playback and retranslation then preserve manual adjustments.
        clock = "00:00:00.000"
        component = "123456.789 m²"
        gospa_samples = ("1234.567 m", *(i18n.translate_for(text, locale)
                         for text in ("No reference", "No evaluation") for locale in ("es_ES", "en_GB")))
        samples = ((clock,), gospa_samples, (component,), (component,), (component,), (clock,), (clock,), (clock,))
        cell_font = self.metrics.fontMetrics()
        for column, (key, values) in enumerate(zip(metric_headers, samples)):
            heading_width = max(header.fontMetrics().horizontalAdvance(i18n.translate_for(key, locale))
                                for locale in ("es_ES", "en_GB"))
            value_width = max(cell_font.horizontalAdvance(value) for value in values)
            self.metrics.setColumnWidth(column, max(heading_width + 24, value_width + 16))
        self.metrics.verticalHeader().hide()
        for column,title in ((2,'Localisation cost'),(3,'Missed cost'),(4,'False-track cost')):
            self.metrics.horizontalHeaderItem(column).setToolTip(tr(title))
        metrics_page = QtWidgets.QWidget()
        metrics_layout = QtWidgets.QVBoxLayout(metrics_page)
        metrics_layout.addWidget(QtWidgets.QLabel("Metrics at selected publication"))
        metrics_layout.addWidget(self.metrics)
        self.metrics.setMaximumHeight(95)
        report_page = QtWidgets.QWidget()
        report_layout = QtWidgets.QVBoxLayout(report_page)
        report_note = QtWidgets.QLabel("Complete recording; these tables are independent of the playback cursor.")
        report_note.setWordWrap(True)
        report_layout.addWidget(report_note)
        filters = QtWidgets.QHBoxLayout()
        self.track_filter = QtWidgets.QLineEdit()
        self.track_filter.setPlaceholderText("All tracks")
        self.track_completer = QtWidgets.QCompleter([], self.track_filter)
        self.track_completer.setCaseSensitivity(QtCore.Qt.CaseSensitivity.CaseInsensitive)
        self.track_filter.setCompleter(self.track_completer)
        history_action = self.track_filter.addAction(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_ArrowDown),
                                                     QtWidgets.QLineEdit.ActionPosition.TrailingPosition)
        history_action.setToolTip(tr("Choose a recorded historical track"))
        history_action.setProperty('translation_tooltip', 'Choose a recorded historical track')
        history_action.triggered.connect(self._choose_report_track)
        filters.addWidget(QtWidgets.QLabel("Historical track"))
        filters.addWidget(self.track_filter)
        self.report_category = QtWidgets.QComboBox()
        for label, value in (("All report states", None), ("Associated", "associated"),
                             ("Without association", "unassociated"), ("Rejected", "rejected"),
                             ("Pending", "pending"), ("Duplicates", "duplicate"), ("Processed", "incorporated")):
            self.report_category.addItem(label, value)
        filters.addWidget(self.report_category)
        report_layout.addLayout(filters)
        self.report_pages = PageBar()
        self.page = self.report_pages.page
        report_layout.addWidget(self.report_pages)
        self.reports = DetailTable(["Report", "Source", "Observation", "Reception", "Incorporation", "Status", "Track", "Reason"])
        report_layout.addWidget(self.reports)
        self.tabs.addTab(metrics_page, "Metrics")
        self.tabs.addTab(report_page, "Reports")
        diagnostics = QtWidgets.QWidget()
        diagnostic_layout = QtWidgets.QVBoxLayout(diagnostics)
        diagnostic_note = QtWidgets.QLabel("Complete recording; these tables are independent of the playback cursor.")
        diagnostic_note.setWordWrap(True)
        diagnostic_layout.addWidget(diagnostic_note)
        self.event_filter = QtWidgets.QComboBox()
        for label, value in (("All events", None), ("Simulated reference", "reference"), ("Other events", "other")):
            self.event_filter.addItem(label, value)
        diagnostic_layout.addWidget(self.event_filter)
        self.event_pages = PageBar()
        self.event_page = self.event_pages.page
        diagnostic_layout.addWidget(self.event_pages)
        self.events = DetailTable(["Time", "Event", "Source", "Details"])
        diagnostic_layout.addWidget(self.events)
        self.tabs.addTab(diagnostics, "Events")
        continuity_page = QtWidgets.QWidget()
        continuity_layout = QtWidgets.QVBoxLayout(continuity_page)
        self.continuity_pages = PageBar()
        continuity_layout.addWidget(self.continuity_pages)
        self.continuity = DetailTable(["Track", "Incorporated", "Observation", "Incorporation", "Expired at"])
        continuity_layout.addWidget(self.continuity)
        self.tabs.addTab(continuity_page, "Continuity")
        self.event_pages.changed.connect(self.refresh_diagnostics)
        self.event_filter.currentIndexChanged.connect(self._reset_events)
        self.continuity_pages.changed.connect(self.refresh_continuity)
        self.report_filter_timer = QtCore.QTimer(self)
        self.report_filter_timer.setSingleShot(True)
        self.report_filter_timer.setInterval(180)
        self.report_filter_timer.timeout.connect(self._reset_reports)
        self.track_filter.textChanged.connect(lambda: self.report_filter_timer.start())
        self.report_category.currentIndexChanged.connect(self._reset_reports)
        self.report_pages.changed.connect(self.refresh_reports)
        return metrics_page, metrics_layout

    def _init_publications(self, preferences):
        """Playback and publication queries shared with the unified workspace."""
        self.open_button = _button("Open recording…", self.open_dialog)
        self.play_button = _button("Play", self.toggle_play)
        self.play_button.setProperty("dynamic_text", True)
        self.restart_button = _button("Back to start", self.restart_playback)
        self.previous_button = _button("◀ Step", lambda: self.set_frame(self.index-1))
        self.next_button = _button("Step ▶", lambda: self.set_frame(self.index+1))
        self.rate = QtWidgets.QComboBox()
        for value in (0.5, 1, 2, 5, 10):
            self.rate.addItem(tr("{value:g}×", value=value), value)
        self.rate.setProperty("literal_combo_items", True)
        self.rate.setCurrentIndex(1)
        self.variant_controls = QtWidgets.QWidget()
        variant_layout = QtWidgets.QHBoxLayout(self.variant_controls)
        variant_layout.setContentsMargins(0, 0, 0, 0)
        self.variant_selector = QtWidgets.QComboBox()
        variant_label_widget = QtWidgets.QLabel("Variant" if self.embedded else "Variant on map")
        variant_label_widget.setBuddy(self.variant_selector)
        variant_layout.addWidget(variant_label_widget)
        self.variant_selector.setProperty('literal_combo_items', True)
        self.variant_selector.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.variant_selector.setToolTip(
            "Choose which variant is shown on the map, in the Inspector and in the recording tables.")
        self.variant_selector.currentIndexChanged.connect(self._variant_changed)
        variant_layout.addWidget(self.variant_selector)
        self.truth_check = QtWidgets.QCheckBox("Show recorded reference", self)
        self.truth_check.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)
        self.truth_check.setEnabled(False)
        reference_help = "Show the simulated reference stored for evaluation."
        self.truth_check.setProperty('translation_tooltip', reference_help)
        self.truth_check.setToolTip(tr(reference_help))
        self.truth_check.toggled.connect(self._reference_changed)
        self.label = QtWidgets.QLabel()
        self.label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setProperty("dynamic_text", True)
        self.label.setProperty("dynamic_tooltip", True)
        self.query_status = QtWidgets.QLabel()
        self.query_status.hide()
        self.query_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.query_status.setWordWrap(True)
        self.query_status.setProperty("dynamic_text", True)
        self.map = MapWidget()
        self.map.setMinimumHeight(190)
        self.map.set_preferences(preferences)
        self.map.set_editing_enabled(False)
        self.map.set_display_aliases(True)
        self.map.set_reference_visibility(False)
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.valueChanged.connect(self.set_frame)
        self.slider.sliderPressed.connect(self._slider_pressed)
        self.slider.sliderReleased.connect(self._slider_released)
        self.aoi_track = TrackSelector()
        self.aoi_track.setMinimumWidth(170)
        self.aoi_track.addItem(tr("All confirmed tracks (mean)"), None)
        self.aoi_track.setProperty('literal_combo_items', True)
        self.aoi_track.currentIndexChanged.connect(self._track_changed)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        signals.language_changed.connect(self.retranslate_ui)

    def _reference_changed(self, checked):
        self.map.set_reference_visibility(checked)
        self.map.set_preferences({**self.map.preferences,'evaluation_mode':checked})
        if self.frame_count:self.set_frame(self.index)

    def center_plots(self):
        for control in (self.gospa_window, self.aoi_window):
            control.resume()
        for plot in (self.gospa_plot, self.aoi_plot, *self.gospa_component_plots.values()):
            plot.enableAutoRange(y=True)
        self._update_plot_ranges()

    @property
    def frame_count(self):
        return self._frame_count

    def open_dialog(self):
        directory = recordings_directory()
        directory.mkdir(parents=True, exist_ok=True)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Open recording…"), str(directory), tr("SQLite recording (*.sqlite)"))
        if path:
            try:
                self.open_recording(Path(path).resolve())
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                QtWidgets.QMessageBox.warning(self, tr("Cannot open recording"), tr(str(error)))

    def open_batch_dialog(self):
        if self._batch_results is not None and self._batch_results.busy:
            self._batch_results.show()
            self._batch_results.raise_()
            return
        directory = batch_directory()
        directory.mkdir(parents=True, exist_ok=True)
        path = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Open batch results…"), str(directory))
        if path:
            try:
                self.open_batch_results(path)
            except (OSError, ValueError, RuntimeError) as error:
                QtWidgets.QMessageBox.warning(self, tr("Batch results"), tr(str(error)))

    def open_campaign_analysis(self):
        studio = self.recipe_study
        if not studio or studio.is_closed:
            from .study_window import StudyWindow
            studio = self.recipe_study = StudyWindow(self)
        return studio.campaign(standalone=True)

    def open_figure_recipe(self):
        """Restore independently of any open playback, timeline or batch."""
        from .study_window import StudyWindow
        from .figure_window import Composer
        if self.recipe_study and self.recipe_study.composer and self.recipe_study.composer.busy:
            self.recipe_study.composer.raise_()
            return
        name, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Open figure recipe…"), "",
                                                       "Coastal Fusion (*.json)")
        if not name:
            return
        if not self.recipe_study or self.recipe_study.is_closed or not self.recipe_study.composer:
            study = self.recipe_study = StudyWindow(self)
            study.composer = Composer(study, ())
            study.composer.destroyed.connect(study.close)
        composer = self.recipe_study.composer
        composer.showNormal()
        composer.raise_()
        composer.activateWindow()
        composer.restore(Path(name))
        return composer

    def open_study(self):
        if self.recording_source is None:
            return
        from .study_window import StudyWindow
        if self.study is None or self.study.is_closed:
            self.study = StudyWindow(self)
            self.study.open_recording(self.recording_source)
            if self.frame_count:
                self.study.pin(self.frame(self.index).time)
        self.study.present()
        return self.study

    def open_batch_results(self, path):
        if self._batch_results is None:
            self._batch_results = BatchResultsDialog(self)
        self._batch_results.load(path)
        self._batch_results.show()
        self._batch_results.raise_()
        return self._batch_results

    def close_batch_results(self):
        if self._batch_results is not None:
            if not self._batch_results.shutdown():
                return False
            self._batch_results.deleteLater()
            self._batch_results = None
        return True

    def open_recording(self, path, *, cursor_time=None, show_reference=False):
        candidate = self._check_recording(path, cursor_time)
        if candidate is None:
            return
        if not self.close_recording():
            candidate.source.close()
            return
        self._campaign_variants = candidate.variants
        if len(self._campaign_variants) > 1:
            self._show_variant_choices(candidate.reader.variant)
            self.variant_controls.show()
            if self.variant_comparison is not None:
                self.variant_comparison.configure(self._campaign_variants, candidate.config.metrics.p)
        self._open_reader(candidate, show_reference=show_reference)

    def _check_recording(self, path, cursor_time, variant=None):
        """Do not close the active reader or reset its widgets on failure/cancel."""
        if self._opening is not None:
            return None
        check = self._opening = RecordingCheck(path, variant, cursor_time)
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(tr("Checking recording…"))
        layout = QtWidgets.QVBoxLayout(dialog)
        stage = QtWidgets.QLabel(tr("Checking recording…"))
        layout.addWidget(stage)
        bar = QtWidgets.QProgressBar(dialog)
        layout.addWidget(bar)
        cancel = _button(tr("Cancel"), dialog.reject)
        layout.addWidget(cancel, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
        check.progress.connect(bar.setValue)
        check.stage_changed.connect(lambda message: stage.setText(tr(message)))
        check.finished.connect(dialog.accept)
        try:
            check.start()
            # Keep the synchronous API used by the desktop. Longer scans enter
            # a modal event loop so repaint, progress and cancellation remain live.
            if not check.wait(50) and not dialog.exec():
                check.control.cancel()
            check.wait()
            if check.control.cancelled or isinstance(check.error, CancelledError):
                if check.source:
                    check.source.close()
                return None
            if check.error is not None:
                raise check.error
            check.config = _public_config(check.metadata["configuration"])
            for entry in check.variants:
                variant_label(entry, include_status=True)
            return check
        except Exception as error:
            if check.source:
                check.source.close()
            raise ValueError(tr("Invalid recording data. {error}", error=tr(str(error)))) from error
        finally:
            self._opening = None
            dialog.deleteLater()

    def _open_reader(self, candidate, *, show_reference=False):
        self.recording_source = candidate.source
        self.reader = reader = candidate.reader
        self._frame_count = candidate.count
        self.config = candidate.config
        self._session_metadata = candidate.metadata
        self._scope_start, self._scope_end = 0, self.frame_count-1
        self.slider.setRange(0, max(0, self._scope_end))
        self._has_recorded_reference = candidate.has_reference
        self.truth_check.setEnabled(self._has_recorded_reference)
        reference_visible = self._has_recorded_reference and show_reference
        with QtCore.QSignalBlocker(self.truth_check):
            self.truth_check.setChecked(reference_visible)
        self.map.reset_session()
        self.map.set_reference_visibility(reference_visible)
        self.map.set_preferences({**self.map.preferences, 'evaluation_mode': reference_visible})
        self._last_reports_key = None
        self._query_worker = AnalysisQueries(candidate.source.read_path, self, variant=reader.variant,
                                             immutable=candidate.source.immutable)
        self._query_worker.completed.connect(self._query_completed)
        self._query_worker.progress.connect(self._query_progress)
        self._query_worker.start()
        with QtCore.QSignalBlocker(self.aoi_track):
            self.aoi_track.clear()
            self.aoi_track.addItem(tr("All confirmed tracks (mean)"), None)
        self.recording_opened.emit()
        # A campaign uses one time grid. Retain the current instant when it
        # exists in the chosen series, and otherwise seek the preceding row.
        self.set_frame(candidate.index)
        self.map.auto_fit()
        self._request_query("metadata")
        if self.frame_count and not self.embedded:
            self._request_history()
        self.refresh_reports()
        self.refresh_diagnostics()
        self.refresh_continuity()
        self.refresh_controls()
        if self.variant_comparison is not None and len(self._campaign_variants) > 1:
            self.variant_comparison.select_variant(reader.variant)
            self._request_comparison()
        self.status_message.emit(str(candidate.source.path))

    def _show_variant_choices(self, selected):
        with QtCore.QSignalBlocker(self.variant_selector):
            self.variant_selector.clear()
            for variant in self._campaign_variants:
                self.variant_selector.addItem(variant_label(variant, include_status=True), variant["id"])
                if variant["status"] != "completed":
                    self.variant_selector.model().item(self.variant_selector.count()-1).setEnabled(False)
            self.variant_selector.setCurrentIndex(self.variant_selector.findData(selected))

    def _variant_changed(self, *_):
        selected = self.variant_selector.currentData()
        if self.reader is None or selected is None or selected == self.reader.variant:
            return
        cursor_time = self._display_time(self.frame(self.index)) if self.frame_count else None
        show_reference = self.truth_check.isChecked()
        try:
            candidate = self._check_recording(self.recording_source.path, cursor_time, selected)
            if candidate is None:
                if self.reader is not None:
                    self._show_variant_choices(self.reader.variant)
                return
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            self._show_variant_choices(self.reader.variant)
            self._set_query_status("Analysis query failed: {error}", error=str(error))
            return
        if not self.close_recording(keep_campaign=True):
            candidate.source.close()
            self._show_variant_choices(self.reader.variant)
            return
        # A track number belongs to its variant, even when another variant uses
        # the same number. Keep the report status filter but clear the track.
        with QtCore.QSignalBlocker(self.track_filter):
            self.track_filter.clear()
        self._open_reader(candidate, show_reference=show_reference)
        if self.frame_count and cursor_time is not None:
            displayed = self.frame(self.index).time
            if displayed != cursor_time:
                self._set_query_status("No publication at {time}. Showing {display_time}.",
                                       time=format_time(cursor_time), display_time=format_time(displayed))

    def open_variant_comparison(self):
        if self.reader is None or len(self._campaign_variants) < 2:
            return
        if self._comparison_dialog is None:
            dialog = self._comparison_dialog = QtWidgets.QDialog(self)
            dialog.setWindowTitle("Variant comparison")
            bounds = self.screen().availableGeometry()
            dialog.resize(min(900, bounds.width() * 9 // 10), min(560, bounds.height() * 9 // 10))
            layout = QtWidgets.QVBoxLayout(dialog)
            self.variant_comparison = VariantComparison(dialog)
            self.variant_comparison.configure(self._campaign_variants, self.reader.configuration.get('metrics', {}).get('p', 2))
            self.variant_comparison.select_variant(self.reader.variant)
            layout.addWidget(self.variant_comparison)
            close = _button("Close", dialog.close)
            layout.addWidget(close, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
            translate_widget_tree(dialog)
            self.variant_comparison.retranslate()
        dialog = self._comparison_dialog
        self.variant_comparison.set_time(self.frame(self.index).time if self.frame_count else None)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self._request_comparison()

    def close_variant_comparison(self):
        if self._comparison_dialog is not None:
            self._comparison_dialog.close()

    def _request_comparison(self):
        if not self._comparison_loaded and self._comparison_dialog.isVisible():
            self._request_query("comparison")


    def _display_time(self, frame):
        return frame.time

    def frame(self, index):
        if index not in self._frame_cache:
            self._frame_cache[index] = self.reader.snapshot(index)
            if len(self._frame_cache) > 256:
                self._frame_cache.popitem(last=False)
        frame = self._frame_cache[index]
        if frame.metrics.gospa is None and 0 <= index < len(self._metric_details):
            row = self._metric_details[index]
            if row["time"] == frame.time and row["gospa"] is not None:
                frame = replace(frame, metrics=replace(frame.metrics, gospa=row["gospa"],
                    localisation=row["localisation"], missed=row["missed"], false=row["false"]))
                self._frame_cache[index] = frame
        return frame

    def _request_query(self, kind, **arguments):
        if self._query_worker is None:
            return
        token = self._query_tokens.get(kind, 0)+1
        self._query_tokens[kind] = token
        self._query_worker.request(kind, token, **arguments)

    def _populate_tracks(self, identifiers):
        selected = self.aoi_track.currentData()
        numbers = sorted(set(identifiers) | set(self._known_track_first_seen))
        self._known_track_first_seen.update({number: None for number in numbers})
        with QtCore.QSignalBlocker(self.aoi_track):
            self.aoi_track.clear()
            self.aoi_track.addItem(tr("All confirmed tracks (mean)"), None)
            for number in numbers:
                self.aoi_track.addItem(self.map.display_track_identifier(number), number)
            self.aoi_track.setCurrentIndex(max(0, self.aoi_track.findData(selected)))
        self.track_completer.model().setStringList(numbers)

    def _track_changed(self, *_):
        if not self.embedded:
            self._request_history()
        if self.frame_count:
            self.set_frame(self.index)

    def _request_history(self):
        selected = self.aoi_track.currentData()
        self._plot_selected = selected
        self._history_ready = selected in self._history_cache
        if self._history_ready:
            if self._query_worker is not None:
                self._query_tokens["history"] = self._query_tokens.get("history", 0) + 1
                self._query_worker.cancel("history")
            self._show_history(self._history_cache[selected])
        elif self.reader is not None:
            self._aoi_evolution = {}
            self._aoi_publication = {}
            self._aoi_incorporation_times = {}
            self._clear_plot_readout(self.aoi_plot)
            for curve in (*self.aoi_curves.values(), *self.aoi_evolution_curves.values()):
                curve.setData([], [])
            self._set_query_status("Loading…")
            self._request_query("history", selected=selected)

    def _show_history(self, result):
        for plot in self.plot_readouts:
            self._clear_plot_readout(plot)
        self._plot_history = result["gospa"]
        self._metric_details = result['metric_details']
        self._metric_times = [row['time'] for row in self._metric_details]
        self._gospa_hover_points = [(timestamp, value) for timestamp, value, _execution in result['gospa'] if value is not None and math.isfinite(value)]
        # The connecting line stops at missing reference and execution boundaries.
        self.gospa_curve.setData([point[0] for point in self._gospa_hover_points],
                                [point[1] for point in self._gospa_hover_points])
        self.gospa_line.setData(*recorded_metric_line(self._metric_details), connect='finite')
        selected_order = self.gospa_view.currentData()
        with QtCore.QSignalBlocker(self.gospa_view):
            self.gospa_view.clear()
            self.gospa_view.addItem(tr('Total GOSPA (m)'), None)
            role = int(QtCore.Qt.ItemDataRole.UserRole)+41
            self.gospa_view.setItemData(0, 'Total GOSPA (m)', role)
            for order in sorted({row['p'] for row in self._metric_details if row['gospa'] is not None}):
                title = f'Component costs ({cost_unit(order)})'
                register_translations({title: f'Costes de componentes ({cost_unit(order)})'})
                self.gospa_view.addItem(tr(title), order)
                self.gospa_view.setItemData(self.gospa_view.count()-1, title, role)
            self.gospa_view.setCurrentIndex(max(0, self.gospa_view.findData(selected_order)))
        self._set_gospa_view()
        ages = result["ages"]
        self._aoi_evolution = ages.evolution
        self._aoi_publication = ages.publication
        self._aoi_incorporation_times = ages.availability or {}
        self._refresh_aoi_snap_times()
        self._populate_tracks(ages.track_numbers)
        finite = []
        for attribute, curve in self.aoi_curves.items():
            curve.setVisible(False)
            times, values = ages.publication[attribute]
            points = [(timestamp, value) for timestamp, value in zip(times, values) if math.isfinite(value)]
            self._aoi_hover_points[attribute] = points
            curve.setData([point[0] for point in points], [point[1] for point in points])
            curve.setVisible(bool(points) and self.aoi_checks[attribute].isChecked())
            self.aoi_evolution_curves[attribute].setData(*ages.evolution[attribute], connect="finite")
            self.aoi_evolution_curves[attribute].setVisible(self.aoi_checks[attribute].isChecked())
            finite.extend(value for value in ages.evolution[attribute][1] if math.isfinite(value))
        self.aoi_age_axis.set_extent(max(finite, default=0.))
        self._history_ready = True
        if self.frame_count:
            self._refresh_metrics(self.frame(self.index))
        if result["selected"] is not None and result["selected"] not in ages.track_numbers:
            self._set_query_status("This recorded track has no published states; no AoI history is invented.")
        else:
            self._set_query_status()
        self._update_plot_ranges()

    def _set_aoi_visibility(self, attribute, enabled):
        self.aoi_curves[attribute].setVisible(enabled)
        self.aoi_evolution_curves[attribute].setVisible(enabled)
        self._refresh_aoi_snap_times()
        self._clear_plot_readout(self.aoi_plot)

    def _refresh_aoi_snap_times(self):
        # Snap only to recorded publications or actual incorporations, never
        # observation origins, interpolated times or deletion markers.
        self._aoi_snap_times = sorted({stamp
            for key, (times, values) in self._aoi_publication.items()
            if key in self.aoi_checks and self.aoi_checks[key].isChecked()
            for stamp, value in zip(times, values) if math.isfinite(value)} | {
                stamp for key, times in self._aoi_incorporation_times.items()
                if key in self.aoi_checks and self.aoi_checks[key].isChecked()
                for stamp in times})

    def _set_gospa_view(self, *_):
        order = self.gospa_view.currentData()
        total = order is None
        previous = self._active_gospa_plot()
        limits = previous.getViewBox().viewRange()[0]
        self.gospa_curve.setVisible(total)
        self.gospa_line.setVisible(total)
        self.gospa_stack.setMinimumHeight(self.gospa_plot.minimumHeight() if total
                                          else self.gospa_components.minimumSizeHint().height())
        self.gospa_stack.setCurrentWidget(self.gospa_plot if total else self.gospa_components)
        for key, curve in self.gospa_component_curves.items():
            data = ([], []) if total else recorded_metric_line(self._metric_details, key, order)
            curve.setData(*data, connect='finite')
            curve.setVisible(not total)
        self._label_gospa_view()
        self._clear_plot_readout(self.gospa_plot)
        self._clear_plot_readout(self.gospa_component_plots['localisation'])
        current = self._active_gospa_plot()
        if current is not previous:
            current.setXRange(*limits, padding=0)
        if not total:
            self._sync_gospa_ranges(current, current.getViewBox().viewRange()[0])

    def _active_gospa_plot(self):
        return (self.gospa_plot if self.gospa_stack.currentWidget() is self.gospa_plot
                else self.gospa_component_plots['localisation'])

    def _preserve_plot_heights(self, source):
        # A manual horizontal zoom can hide samples. Freeze the current
        # vertical scales before a visible-data autoscale is queued.
        plots = self.gospa_component_plots.values() if source in self._gospa_component_fields else (source,)
        for plot in plots:
            view = plot.getViewBox()
            if view.autoRangeEnabled()[1]:
                view.setYRange(*view.viewRange()[1], padding=0)

    def _sync_gospa_ranges(self, source, limits):
        if self._syncing_gospa_ranges or self.gospa_stack.currentWidget() is not self.gospa_components:
            return
        self._syncing_gospa_ranges = True
        try:
            for plot in self.gospa_component_plots.values():
                if plot is not source:
                    plot.setXRange(*limits, padding=0)
        finally:
            self._syncing_gospa_ranges = False

    def _label_gospa_view(self, *_):
        order = self.gospa_view.currentData()
        for key, color, title in self.gospa_component_series:
            plot = self.gospa_component_plots[key]
            units = f' ({cost_unit(order)})' if order is not None else ''
            plot.setTitle(tr(title) + units, color=color, size='9pt')

    def _plot_hover(self, plot, position):
        if not plot.getViewBox().sceneBoundingRect().contains(position):
            self._clear_plot_readout(plot)
            return
        view = plot.getViewBox()
        instant = view.mapSceneToView(position).x()
        bounds = view.viewRange()[0]
        scale = view.sceneBoundingRect().width()/max(1e-12, bounds[1]-bounds[0])
        spanish = language() == 'es_ES'
        number = lambda value: ordinary_number(value, spanish=spanish)
        label = self.plot_readouts[plot]
        marker = self.hover_markers[plot]
        cursor = self.hover_cursors[plot]
        component = self._gospa_component_fields.get(plot)
        if plot is self.gospa_plot or component is not None:
            order = self.gospa_view.currentData()
            index = nearby_publication(self._metric_times, instant, scale)
            if index is None:
                self._clear_plot_readout(plot)
                return
            radius = 12.
            left = bisect_left(self._metric_times, instant-radius/scale)
            right = bisect_right(self._metric_times, instant+radius/scale)
            nearby, missing = [], []
            for candidate in range(left, right):
                row = self._metric_details[candidate]
                if order is not None and row['p'] != order:
                    continue
                if row['gospa'] is None:
                    missing.append(candidate)
                    continue
                value = row[component or 'gospa']
                if value is None or not math.isfinite(value):
                    continue
                point = view.mapViewToScene(QtCore.QPointF(row['time'], value))
                delta = point-position
                distance = delta.x()**2+delta.y()**2
                if distance <= radius**2:
                    nearby.append((distance, row['time'], candidate))
            if nearby:
                index = min(nearby)[2]
            elif missing:
                # Publications without a computed GOSPA remain queryable by time.
                index = min(missing, key=lambda candidate: abs(self._metric_times[candidate]-instant))
            else:
                self._clear_plot_readout(plot)
                return
            row = self._metric_details[index]
            targets = self.gospa_component_plots.values() if component is not None else (plot,)
            for target in targets:
                field = self._gospa_component_fields.get(target, 'gospa')
                value = row[field]
                valid = value is not None and math.isfinite(value)
                highlight = self.hover_markers[target]
                if valid:
                    highlight.setData([row['time']], [value])
                else:
                    highlight.setData([], [])
                highlight.setVisible(valid)
                self.hover_cursors[target].setValue(row['time'])
                self.hover_cursors[target].show()
                if target is not plot:
                    self.plot_readouts[target].hide()
            prefix = f"{tr('Recorded publication')} · t={format_time(row['time'])}"
            absent_metric = tr('No evaluation' if row.get('reference_available') else 'No reference')
            if component is not None:
                value = (absent_metric if row['gospa'] is None else
                         f"{number(row[component])} {cost_unit(row['p'])}")
                label.setText(f"{value} · t={format_time(row['time'])}")
            elif row['gospa'] is None:
                label.setText(f"{prefix}\nGOSPA: {absent_metric}")
            else:
                units = cost_unit(row['p'])
                label.setText(f"{prefix}\n"
                              f"GOSPA: {number(row['gospa'])} m\n"
                              f"{tr('Localisation cost')}: {number(row['localisation'])} {units}\n"
                              f"{tr('Omissions')}: {number(row['missed'])} {units}\n"
                              f"{tr('False-track cost')}: {number(row['false'])} {units}")
            label.setToolTip(json.dumps(row, ensure_ascii=False, indent=2))
        else:
            if not self._history_ready:
                self._clear_plot_readout(plot)
                return
            if self.aoi_snap.isChecked():
                index = nearby_publication(self._aoi_snap_times, instant, scale)
                if index is not None:
                    instant = self._aoi_snap_times[index]
            cursor.setValue(instant)
            cursor.show()
            entries, raw, highlights_x, highlights_y = [], {'time': instant}, [], []
            published = False
            for key, _color, title in self.aoi_series:
                if not self.aoi_checks[key].isChecked():
                    continue
                value = age_at(self._aoi_evolution.get(key, ([], [])), instant)
                entries.append(f'{tr(title)}: {number(value)}'+(' s' if value is not None else ''))
                raw[key] = value
                times, values = self._aoi_publication.get(key, ([], []))
                index = nearby_publication(times, instant, scale)
                if index is not None and math.isfinite(values[index]):
                    highlights_x.append(times[index]); highlights_y.append(values[index])
                    published |= abs(times[index]-instant) <= 1e-9
            marker.setData(highlights_x, highlights_y)
            marker.setVisible(bool(highlights_x))
            incorporated = False
            for key, times in self._aoi_incorporation_times.items():
                if key not in self.aoi_checks or not self.aoi_checks[key].isChecked():
                    continue
                offset = bisect_left(times, instant-1e-9)
                if offset < len(times) and abs(times[offset]-instant) <= 1e-9:
                    incorporated = True
                    break
            kind = tr('Published value' if published else
                      'Recorded incorporation' if incorporated else 'Temporal reconstruction')
            label.setText(f'{kind} · t={format_time(instant)}\n'+'\n'.join(entries))
            label.setToolTip(json.dumps(raw, ensure_ascii=False, indent=2))
        self._position_plot_readout(plot, position, cursor.value())

    def _position_plot_readout(self, plot, pointer, time):
        label = self.plot_readouts[plot]
        view = plot.getViewBox()
        bounds = plot.mapFromScene(view.sceneBoundingRect()).boundingRect().intersected(plot.viewport().rect())
        bounds.adjust(2, 2, -2, -2)
        if bounds.isEmpty():
            label.hide()
            return
        point = plot.mapFromScene(pointer)
        point.setX(plot.mapFromScene(view.mapViewToScene(QtCore.QPointF(time, 0))).x())
        width = min(label.sizeHint().width(), bounds.width())
        height = min(label.heightForWidth(width) if label.wordWrap() else label.sizeHint().height(),
                     bounds.height())
        x = point.x()+12 if point.x()+12+width <= bounds.right() else point.x()-12-width
        y = point.y()+12 if point.y()+12+height <= bounds.bottom() else point.y()-12-height
        x = min(max(bounds.left(), x), bounds.right()-width+1)
        y = min(max(bounds.top(), y), bounds.bottom()-height+1)
        label.setGeometry(x, y, width, height)
        label.show()
        label.raise_()

    def _clear_plot_readout(self, plot):
        targets = self.gospa_component_plots.values() if plot in self._gospa_component_fields else (plot,)
        for target in targets:
            self.hover_cursors[target].hide()
            self.hover_markers[target].hide()
            self.plot_readouts[target].hide()
            self.plot_readouts[target].setText(tr('Move the pointer over the plot to inspect values.'))
            self.plot_readouts[target].setToolTip('')

    def eventFilter(self, watched, event):
        if event.type() in (QtCore.QEvent.Type.Leave, QtCore.QEvent.Type.ToolTip):
            # Docking can invalidate the Python wrapper for a Qt-owned viewport.
            # Resolve the current parent instead of keeping that wrapper as a key.
            plot = watched.parentWidget()
            if plot in self.plot_readouts:
                if event.type() == QtCore.QEvent.Type.ToolTip:
                    return plot.getViewBox().sceneBoundingRect().contains(plot.mapToScene(event.pos()))
                self._clear_plot_readout(plot)
        return super().eventFilter(watched, event)

    def _reset_events(self, *_):
        with QtCore.QSignalBlocker(self.event_page):
            self.event_page.setValue(1)
        self.refresh_diagnostics()

    def _set_query_status(self, message=None, **values):
        self._query_status_message = (message, values)
        if "error" in values:
            values = dict(values, error=tr(values["error"]))
        self.query_status.setText(tr(message, **values) if message else '')
        self.query_status.setVisible(bool(message))

    def _query_progress(self, kind, token, percent):
        if (self.sender() is self._query_worker and self.reader is not None
                and kind == "history" and token == self._query_tokens.get(kind)
                and self._query_status_message and self._query_status_message[0] in
                ("Loading…", "Loading history… {percent}%")):
            self._set_query_status("Loading history… {percent}%", percent=percent)

    def _query_completed(self, kind, token, result, error):
        if self.sender() is not self._query_worker or self.reader is None:
            return
        if kind != "open" and token != self._query_tokens.get(kind):
            return
        if error:
            self._set_query_status("Analysis query failed: {error}", error=error)
            if kind in ("reports", "events", "continuity"):
                getattr(self, kind).setEnabled(True)
            return
        if kind == "metadata":
            self._source_names = result["source_names"]
            if self.frame_count:
                self._refresh_recording_label(self.frame(self.index))
            self._populate_tracks(result["tracks"])
            self.refresh_reports()
            self.refresh_diagnostics()
        elif kind == "history":
            selected = result["selected"]
            self._history_cache[selected] = result
            self._history_cache.move_to_end(selected)
            while len(self._history_cache) > 8:
                self._history_cache.popitem(last=False)
            if selected == self.aoi_track.currentData():
                self._show_history(result)
        elif kind == "comparison":
            self._comparison_loaded = True
            self.variant_comparison.set_series(result)
        elif kind == "reports":
            rows = [[r.report_id, self._source_names.get(r.source_id, r.source_id),
                     format_time(r.observed_at), format_time(r.received_at), format_time(r.incorporated_at),
                     r.status, r.track_number, _report_reason(r)] for r in result["rows"]]
            self.reports.fill(rows, [asdict(r) for r in result["rows"]], translated_columns=(5, 7),
                              exact_fields={7: 'reason'})
            self.reports.setEnabled(True)
            for row, record in enumerate(result["rows"]):
                self.reports.item(row, 1).setToolTip(self._source_names.get(record.source_id, "")+"\n"+record.source_id)
                self.reports.item(row, 1).setData(QtCore.Qt.ItemDataRole.UserRole, record.source_id)
            self.report_pages.update_page(result["page"], result["pages"], result["total"], len(rows))
        elif kind == "events":
            rows = [[format_time(event.get("time")), "Simulated reference" if event.get("kind", event.get("event", "")) == "reference" else event.get("kind", event.get("event", "")),
                     self._source_names.get(event.get("source_id"), event.get("source_id")),
                     json.dumps(event, ensure_ascii=False, separators=(",", ":"))] for event in result["rows"]]
            self.events.fill(rows, result["rows"], translated_columns=(1,))
            self.events.setEnabled(True)
            for row, event in enumerate(result["rows"]):
                if event.get("source_id"):
                    source = event["source_id"]
                    self.events.item(row, 2).setToolTip(self._source_names.get(source, "")+"\n"+source)
                    self.events.item(row, 2).setData(QtCore.Qt.ItemDataRole.UserRole, source)
                else:
                    self.events.set_translation(self.events.item(row, 2), 'System')
            self.event_pages.update_page(result["page"], result["pages"], result["total"], len(rows))
        elif kind == "continuity":
            rows = [[self.map.display_track_identifier(row["track_number"]), row["report_count"],
                     self._time_interval(row["first_observed_at"], row["last_observed_at"]),
                     self._time_interval(row["first_incorporated_at"], row["last_incorporated_at"]),
                     format_time(row["expired_at"])] for row in result["rows"]]
            self.continuity.fill(rows, result["rows"])
            self.continuity.setEnabled(True)
            self.continuity_pages.update_page(result["page"], result["pages"], result["total"], len(rows))

    @staticmethod
    def _time_interval(first, last):
        return TimeText(f'{format_time(first)} – {format_time(last)}', f'{first!r} – {last!r} s')

    def _update_plot_ranges(self):
        if not self.frame_count:return
        cursor=self._display_time(self.frame(self.index))
        first=self._display_time(self.frame(self._scope_start))
        for plot, control in ((self._active_gospa_plot(), self.gospa_window), (self.aoi_plot, self.aoi_window)):
            if not control.follow.isChecked():continue
            low,high=control.bounds(first, self.frame(self._scope_end).time if control.mode.currentData() is None else cursor)
            plot.setXRange(low,high,padding=0)
            if plot.getViewBox().autoRangeEnabled()[1]:
                plot.setAutoVisible(y=True)

    def set_frame(self, index):
        if not self.frame_count or self._scope_end<self._scope_start:
            self.refresh_controls()
            return
        self.index = max(self._scope_start, min(int(index), self._scope_end))
        frame = self.frame(self.index)
        self.config = _public_config(self.reader.configuration_at(frame.time))
        recent = [self.frame(i) for i in range(max(0,self.index-60), self.index+1)]
        if frame.execution_id is not None:
            recent = [item for item in recent if item.execution_id == frame.execution_id]
        reports = self.reader.reports_at(frame.time, limit=1000)
        expiries, drop_sources = self.reader.map_track_expiries(recent[0].time, frame.time, frame.execution_id)
        view = RunResult("recorded-view", self.config.to_dict(), snapshots=recent, reports=reports,
                         control_messages=expiries)
        with self.map.batch_update():
            self.map.set_clock_time(frame.time)
            self.map.update_scene(frame, view, self.config, len(view.snapshots)-1, drop_sources=drop_sources)
        with QtCore.QSignalBlocker(self.slider):
            self.slider.setValue(self.index)
        self._refresh_recording_label(frame)
        self._refresh_metrics(frame)
        if self._comparison_dialog is not None and self._comparison_dialog.isVisible():
            self.variant_comparison.set_time(frame.time)
        for cursor in self.plot_cursors:
            cursor.setValue(frame.time)
        if self.study is not None and not self.study.is_closed:
            self.study.pin(frame.time)
        if not self.embedded:
            self._update_plot_ranges()
        self.frame_changed.emit(frame, view, self.config)
        self.refresh_controls()

    def _compact_header(self, compact):
        for button in self._file_buttons:
            button.setVisible(not compact)
        self.label.setVisible(not compact)
        self.compact_time.setVisible(compact)
        if compact:
            self._compact_summary()

    def _compact_summary(self):
        self.compact_time.setText(self.label.text().rsplit("\n", 1)[-1])
        self.compact_time.setToolTip(self.label.text())

    def _refresh_recording_label(self, frame):
        metadata = self._session_metadata
        first, last = self.frame(0).time, self.frame(self.frame_count-1).time
        title = metadata.get('recording_name') or metadata.get('session_name') or self.config.name
        created = metadata.get('created_at', '—')
        try:
            local_time = datetime.fromisoformat(created).astimezone()
            offset = local_time.strftime("%z")
            created = local_time.strftime("%d/%m/%Y %H:%M:%S") + f" UTC{offset[:3]}:{offset[3:]}"
        except (TypeError, ValueError):
            pass
        self.label.setText(f"{title} · {created}\n"
            f"{tr('Sources')}: {len(self._source_names) or len(self.config.sensors)} · {tr('Publications')}: {self.frame_count} · "
            f"{tr('Recording duration')}: {format_time(last-first)} · {tr('Recording interval')}: {format_time(first)} – {format_time(last)}\n"
            f"{tr('Simulated time')}: {format_time(frame.time)} · {self.index+1}/{self.frame_count}")
        self.label.setToolTip(f'{tr("Simulated time")}: {frame.time!r} s\n{tr("Recording interval")}: {first!r} – {last!r} s\n{tr("Recording duration")}: {last-first!r} s')
        if not self._has_recorded_reference:
            self.label.setText(self.label.text()+' · '+tr('No recorded reference'))
        elif self.truth_check.isChecked():
            self.label.setText(self.label.text()+' · '+(tr('Recorded reference: {count} positions',count=len(frame.truth))
                if frame.truth or frame.metrics.truth_count is not None else tr('No reference at this recorded instant')))
        if not self.embedded and self.compact_controls.isChecked():
            self._compact_summary()

    def _refresh_metrics(self, frame):
        selected = self.aoi_track.currentData()
        def mean(attribute):
            values = [getattr(track, attribute) for track in frame.tracks if
                      (selected is None and track.confirmed or track.number == selected)
                      and getattr(track, attribute) is not None]
            return format_age(sum(values)/len(values)) if values else "—"
        cost = lambda value: "—" if value is None else tr("{value:.3f} {unit}", value=value, unit=cost_unit(self.config.metrics.p))
        mean_ages = [mean(attribute) for attribute in ('position_aoi', 'identity_aoi', 'classification_aoi')]
        gospa = frame.metrics.gospa
        gospa_status = tr("No evaluation" if frame.truth or frame.metrics.truth_count is not None else "No reference")
        _fill_table(self.metrics, [[format_time(self._display_time(frame)), gospa_status if gospa is None else tr("{value:.3f} m", value=gospa),
            cost(frame.metrics.localisation), cost(frame.metrics.missed), cost(frame.metrics.false), *mean_ages]])
        self.metrics.item(0, 0).setToolTip(f'{self._display_time(frame)!r} s')
        for column in range(1, 5):
            item = self.metrics.item(0, column)
            item.setToolTip(item.text())
        for column, age in enumerate(mean_ages, 5):
            self.metrics.item(0, column).setToolTip(getattr(age, 'exact', str(age)))

    def refresh_reports(self, *_):
        track = self.track_filter.text().strip() or None
        if self.reader:
            self.reports.setEnabled(False)
            self.report_pages.set_loading()
            self._request_query("reports", page=self.page.value(), track_number=track,
                                category=self.report_category.currentData())

    def _reset_reports(self, *_):
        with QtCore.QSignalBlocker(self.page):
            self.page.setValue(1)
        self.refresh_reports()

    def _choose_report_track(self):
        self.track_completer.setCompletionPrefix("")
        self.track_completer.complete()

    def refresh_diagnostics(self, *_):
        if self.reader:
            self.events.setEnabled(False)
            self.event_pages.set_loading()
            self._request_query("events", page=self.event_page.value(), event_type=self.event_filter.currentData())

    def refresh_continuity(self, *_):
        if self.reader:
            self.continuity.setEnabled(False)
            self.continuity_pages.set_loading()
            self._request_query("continuity", page=self.continuity_pages.page.value())

    def toggle_play(self):
        if self._playing:
            self.stop_playback()
        elif self.frame_count:
            if self.index == self._scope_end:
                self.set_frame(self._scope_start)
            self._resume_playback()

    def _resume_playback(self):
        self._playing=True
        self._anchor_wall=time.monotonic()
        self._anchor_time=self._display_time(self.frame(self.index))
        self.timer.start()
        self.refresh_controls()

    def _slider_pressed(self):
        self._scrub_resume=self._playing
        self._scrubbing=True
        self._playing=False
        self.timer.stop()
        self.refresh_controls()

    def _slider_released(self):
        resume=self._scrub_resume and self._scrubbing
        self._scrubbing=self._scrub_resume=False
        if resume and self.frame_count and self.index<self._scope_end:self._resume_playback()
        else:self.refresh_controls()

    def _rate_changed(self,*_):
        if self._playing and self.frame_count:self._resume_playback()

    def restart_playback(self):
        self.stop_playback()
        if self.frame_count:self.set_frame(self._scope_start)

    def _tick(self):
        if not self._playing or not self.frame_count:
            return
        target = self._anchor_time+(time.monotonic()-self._anchor_wall)*float(self.rate.currentData())
        index = self.index
        while index < self._scope_end and self._display_time(self.frame(index+1)) <= target and index-self.index < 200:
            index += 1
        if index != self.index:
            self.set_frame(index)
        if index == self._scope_end:
            self.stop_playback()

    def stop_playback(self):
        self._playing = False
        self._scrubbing=self._scrub_resume=False
        self.timer.stop()
        self.refresh_controls()

    def refresh_controls(self):
        self.study_button.setEnabled(self.recording_source is not None)
        available = self.frame_count > 0 and self._scope_end >= self._scope_start
        self.play_button.setText(tr("Pause" if self._playing else "Play"))
        self.play_button.setEnabled(available)
        if not available:
            self.compact_controls.setChecked(False)
        self.compact_controls.setVisible(available)
        self.close_button.setEnabled(self.reader is not None)
        self.previous_button.setEnabled(available and self.index > self._scope_start and not self._playing)
        self.next_button.setEnabled(available and self.index < self._scope_end and not self._playing)
        self.export_button.setEnabled(available)
        self.restart_button.setEnabled(available)
        self.slider.setEnabled(available)
        if not available:
            if self.reader is not None and (self._campaign_variants or self._session_metadata.get("campaign_capture")):
                self.label.setText(tr("Capture incomplete" if self._session_metadata.get("state") != "completed"
                                      else "No completed variants"))
            elif self.reader is not None:
                details = tr('No recorded publications')
                if not self._has_recorded_reference:
                    details += ' · '+tr('No recorded reference')
                self.label.setText(details)
            else:
                self.label.setText(tr("No recording loaded"))
            self.label.setToolTip('')

    def retranslate_ui(self, *_):
        translate_widget_tree(self)
        for index in range(self.rate.count()):
            self.rate.setItemText(index, tr("{value:g}×", value=self.rate.itemData(index)))
        if not self.embedded:
            self.dock_workspace.retranslate()
            for control in (self.gospa_window, self.aoi_window):
                control.retranslate()
            for axis in (self.gospa_time_axis, self.aoi_time_axis, self.aoi_age_axis,
                         *self.gospa_component_axes.values()):
                axis.retranslate()
            for plot in self.plot_readouts:
                for orientation in ('bottom', 'left'):
                    plot.getAxis(orientation).setToolTip(tr(AXIS_SCALE_HELP))
            self._label_gospa_view()
        if len(self._campaign_variants) > 1 and self.reader is not None:
            self._show_variant_choices(self.reader.variant)
        if self.variant_comparison is not None:
            self.variant_comparison.retranslate()
        for bar in (self.report_pages, self.event_pages, self.continuity_pages):
            bar.retranslate()
        for table in (self.reports, self.events, self.continuity):
            table.retranslate()
        for column, help_text in enumerate(("When the sensor made the observation.",
                "When the Console received the report.", "When the Console incorporated the report."), 2):
            self.reports.horizontalHeaderItem(column).setToolTip(tr(help_text))
        for column, title in ((2, 'Localisation cost'), (3, 'Missed cost'), (4, 'False-track cost')):
            self.metrics.horizontalHeaderItem(column).setToolTip(tr(title))
        with QtCore.QSignalBlocker(self.aoi_track):
            self.aoi_track.setItemText(0, tr('All confirmed tracks (mean)'))
        if self._query_status_message:
            message, values = self._query_status_message
            self._set_query_status(message, **values)
        for plot in self.plot_readouts:
            self._clear_plot_readout(plot)
        if self.frame_count:
            frame = self.frame(self.index)
            self._refresh_recording_label(frame)
            self._refresh_metrics(frame)
        self.refresh_controls()

    def export_dialog(self):
        if self.reader is not None:
            try:
                root = self.recording_source.path.parent
                root.mkdir(parents=True, exist_ok=True)
                directory = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Export results…"), str(root))
                if not directory:
                    return
                folder = self.reader.export(Path(directory).resolve())
                self.status_message.emit(str(Path(folder).resolve()))
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                QtWidgets.QMessageBox.warning(self, tr("Cannot export"), tr(str(error)))

    def close_reader(self):
        if self.study is not None and not self.study.is_closed:
            if not self.study.close():
                return False
        self.study = None
        self.stop_playback()
        if self.reader is not None:
            self.recording_closing.emit()
        if self._query_worker is not None:
            worker, self._query_worker = self._query_worker, None
            worker.stop()
            worker.deleteLater()
        if self.recording_source is not None:
            self.recording_source.close()
            self.recording_source = None
            self.reader = None
        return True

    def close_recording(self, *, keep_campaign=False):
        if not self.close_reader():
            return False
        if self._opening is not None:
            self._opening.control.cancel()
        self._frame_count = 0
        self._has_recorded_reference = False
        if not keep_campaign:
            self._campaign_variants = []
            self._comparison_loaded = False
            self.close_variant_comparison()
            if self.variant_comparison is not None:
                self.variant_comparison.configure([], 2)
            self._show_variant_choices(None)
            self.variant_controls.hide()
        self._frame_cache.clear()
        self._plot_history=[]
        self._gospa_hover_points.clear()
        self._aoi_hover_points.clear()
        self._metric_details.clear()
        self._metric_times.clear()
        self._aoi_evolution.clear()
        self._aoi_publication.clear()
        self._aoi_incorporation_times.clear()
        self._aoi_snap_times.clear()
        for plot in self.plot_readouts:
            self._clear_plot_readout(plot)
        self._history_cache.clear()
        self._history_ready = False
        self._source_names = {}
        self.report_filter_timer.stop()
        self._set_query_status()
        self._known_track_first_seen.clear()
        self._scope_start,self._scope_end=0,-1
        self._plot_selected=None
        self.truth_check.setEnabled(False)
        self.truth_check.setChecked(False)
        self.map.set_reference_visibility(False)
        self.index = 0
        with QtCore.QSignalBlocker(self.slider):
            self.slider.setRange(0,0)
        self.metrics.setRowCount(0)
        self.gospa_curve.setData([],[])
        self.gospa_line.setData([],[])
        with QtCore.QSignalBlocker(self.gospa_view):
            self.gospa_view.clear()
            self.gospa_view.addItem(tr('Total GOSPA (m)'), None)
            self.gospa_view.setItemData(0, 'Total GOSPA (m)', int(QtCore.Qt.ItemDataRole.UserRole)+41)
        self._set_gospa_view()
        for curve in (*self.aoi_curves.values(), *self.aoi_evolution_curves.values()):
            curve.setData([],[])
        self.center_plots()
        for table in (self.reports, self.events, self.continuity):
            table.fill([], [])
            table.setEnabled(True)
        for bar in (self.report_pages, self.event_pages, self.continuity_pages):
            bar.update_page(1, 1, 0, 0)
        self.map.reset_session()
        self.map.update_scene(None, None, ScenarioConfig(vessels=[],sensors=[]))
        self.recording_opened.emit()
        self.refresh_reports()
        self.refresh_diagnostics()
        self.refresh_controls()
        return True

    def confirm_close_studies(self):
        from .figure_guard import confirm_all
        return confirm_all((self.study, self.recipe_study, getattr(self._batch_results, "study", None)))

    def closeEvent(self, event):
        if not self.confirm_close_studies():
            event.ignore()
            return
        # Stop deferred map work before clearing the recording, which can
        # change the view and otherwise schedule another zero-duration timer.
        self.map.shutdown()
        if self.recipe_study and not self.recipe_study.is_closed:
            self.recipe_study.close()
        self.close_batch_results()
        self.close_recording()
        super().closeEvent(event)

