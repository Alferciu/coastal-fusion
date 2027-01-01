"""Presentation-only plot windows and explicit time units; stored values stay SI."""
from __future__ import annotations
import math
from pathlib import Path
import re
from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg
from pyqtgraph.exporters import MatplotlibExporter
from pyqtgraph.GraphicsScene.exportDialog import ExportDialog
from .i18n import register_translations, tr
from .project_paths import recordings_directory


AXIS_SCALE_HELP = 'Alt + wheel adjusts this axis. Centre plots restores automatic scales.'


class ProjectPlotExportDialog(ExportDialog):
    """Use pyqtgraph's format editors with an explicit destination picker."""

    def updateFormatList(self):
        super().updateFormatList()
        formats = self.ui.formatList
        for row in reversed(range(formats.count())):
            if formats.item(row).expClass is MatplotlibExporter:
                # Its secondary toolbar owns a separate unrestricted save dialog.
                formats.takeItem(row)

    def exportClicked(self):
        exporter = self.currentExporter
        if exporter is None:
            return

        def choose_export_path(filter=None, opts=None):
            root = recordings_directory()
            root.mkdir(parents=True, exist_ok=True)
            filters = filter if isinstance(filter, str) else ";;".join(filter or ())
            filename, selected = QtWidgets.QFileDialog.getSaveFileName(
                self, tr('Export plot…'), str(root / "plot"), filters)
            if not filename:
                return
            extension = re.search(r"\*\.(\w+)\b", selected)
            if extension and Path(filename).suffix.casefold() != f".{extension[1].casefold()}":
                filename = f"{filename}.{extension[1]}"
            destination = Path(filename).resolve()
            exporter.export(fileName=str(destination), **(opts or {}))

        self.selectBox.hide()
        exporter.fileSaveDialog = choose_export_path
        try:
            exporter.export()
        except (OSError, ValueError, RuntimeError) as error:
            QtWidgets.QMessageBox.warning(self, tr("Cannot export"), tr(str(error)))
        finally:
            del exporter.fileSaveDialog


class TimeText(str):
    """Readable clock text with the unchanged seconds available for inspection."""
    def __new__(cls, text, exact):
        item = super().__new__(cls, text)
        item.exact = exact
        return item


def format_time(value):
    """Format elapsed time, not calendar time; round only the visible label."""
    if value is None or not math.isfinite(value):
        return TimeText('—', '—')
    if 0 < abs(value) < .001:
        fraction = f'{abs(value):.15f}'.split('.')[1].rstrip('0')
        if not fraction:
            return TimeText(f'{value!r} s', f'{value!r} s')
        fraction = fraction.ljust(6, '0')
        return TimeText(('-' if value < 0 else '')+'00:00.'+fraction, f'{value!r} s')
    milliseconds = round(abs(value) * 1000)
    hours, remainder = divmod(milliseconds, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, millis = divmod(remainder, 1000)
    clock = f'{minutes:02}:{seconds:02}.{millis:03}'
    if hours:
        clock = f'{hours:02}:' + clock
    if value < 0:
        clock = '-' + clock
    return TimeText(clock, f'{value!r} s')


def time_unit(seconds):
    value=abs(float(seconds))
    return ((3600.,'h') if value>=7200 else (60.,'min') if value>=120
            else (.001,'ms') if 0 < value < 1 else (1.,'s'))


def format_age(value):
    if value is None or not math.isfinite(value): return '—'
    if abs(value) >= 1 or value == 0:
        return format_time(value)
    factor,unit=time_unit(value)
    scaled = value/factor
    digits = max(2, 1-math.floor(math.log10(abs(scaled)))) if scaled else 2
    text = f'{scaled:.{digits}f}'
    if digits > 2:
        text = text.rstrip('0')
    return TimeText(f'{text} {unit}', f'{value!r} s')


def cost_unit(order):
    text=f'{order:g}'
    if float(order)==1:return 'm'
    if float(order).is_integer():return 'm'+text.translate(str.maketrans('0123456789-','⁰¹²³⁴⁵⁶⁷⁸⁹⁻'))
    return f'm^({text})'


class TimeAxis(pg.AxisItem):
    """Tick labels convert seconds without rescaling scientific curve arrays."""
    def __init__(self, orientation, title):
        super().__init__(orientation=orientation)
        self.clock_axis = orientation in ('bottom', 'top')
        self.title_key=title
        self.factor,self.unit=1.,'s'
        self._last_label = None
        self.enableAutoSIPrefix(False)
        self.set_extent(0)

    def set_extent(self, seconds):
        factor, unit = (1., 'mm:ss' if abs(seconds) < 3600 else 'hh:mm:ss') if self.clock_axis else time_unit(seconds)
        label = f'{tr(self.title_key)} ({unit})'
        if factor == self.factor and label == self._last_label:
            return
        self.factor, self.unit, self._last_label = factor, unit, label
        self.setLabel(label)
        self.picture=None
        self.update()

    def tickStrings(self, values, scale, spacing):
        if self.clock_axis:
            return [str(format_time(float(value))) for value in values]
        def label(value):
            scaled = float(value)/self.factor
            digits = max(0, 2-math.floor(math.log10(abs(scaled)))) if scaled else 0
            return f'{scaled:.{digits}f}'.rstrip('0').rstrip('.') if digits else f'{scaled:.0f}'
        return [label(value) for value in values]

    def retranslate(self):
        label = f'{tr(self.title_key)} ({self.unit})'
        if label != self._last_label:
            self._last_label = label
            self.setLabel(label)


class AnalysisViewBox(pg.ViewBox):
    """Local presentation menu without transforms or curve-data operations."""

    sigTimeZoomStarting = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.plot_item = None
        self.analysis_menu = None

    def wheelEvent(self, event, axis=None):
        if axis not in (0, 1) or not event.modifiers() & QtCore.Qt.KeyboardModifier.AltModifier:
            super().wheelEvent(event, axis=axis)
            return
        if not event.delta() or not self.state['mouseEnabled'][axis]:
            event.ignore()
            return
        lower, upper = self.viewRange()[axis]
        width = upper - lower
        if not math.isfinite(width) or width <= 0.:
            event.ignore()
            return
        position = self.mapSceneToView(event.scenePos())
        anchor = min(upper, max(lower, position.x() if axis == 0 else position.y()))
        # Use the pointer on the axis as the zoom anchor and never display
        # negative elapsed times or costs through this gesture.
        steps = min(8., max(-8., event.delta() / 120.))
        minimum = max(.001 if axis == 0 else .000001, 32 * math.ulp(max(abs(lower), abs(upper))))
        span = max(minimum, width * .8 ** steps)
        start = max(0., anchor - (anchor - lower) / width * span)
        end = start + span
        if not math.isfinite(end) or start >= end:
            event.ignore()
            return
        if axis == 0:
            self.sigTimeZoomStarting.emit()
            self.setXRange(start, end, padding=0)
        else:
            self.setYRange(start, end, padding=0)
        event.accept()
        self.sigRangeChangedManually.emit([axis == 0, axis == 1])

    def build_analysis_menu(self):
        menu = QtWidgets.QMenu()
        fit = menu.addAction(tr('Fit plot'))
        fit.triggered.connect(self._fit_plot)
        group = QtGui.QActionGroup(menu)
        for title, mode in (('Pan plot', self.PanMode), ('Rectangle zoom', self.RectMode)):
            action = menu.addAction(tr(title))
            action.setCheckable(True)
            action.setChecked(self.state['mouseMode'] == mode)
            group.addAction(action)
            action.triggered.connect(lambda _checked, target=mode: self.setMouseMode(target))
        menu.addSeparator()
        export = menu.addAction(tr('Export plot…'))
        export.triggered.connect(self._export_plot)
        return menu

    def raiseContextMenu(self, event):
        # Do not append inherited transform/downsampling/export-all menus.
        if self.analysis_menu is not None:
            self.analysis_menu.deleteLater()
        self.analysis_menu = self.build_analysis_menu()
        self.analysis_menu.popup(event.screenPos().toPoint())

    def _fit_plot(self):
        self.autoRange()
        self.sigRangeChangedManually.emit([True, True])

    def _export_plot(self):
        scene = self.scene()
        if self.plot_item is not None and scene is not None:
            if scene.exportDialog is None:
                scene.exportDialog = ProjectPlotExportDialog(scene)
            scene.exportDialog.show(self.plot_item)


class PlotWindow(QtWidgets.QWidget):
    changed=QtCore.Signal()
    def __init__(self, title, parent=None):
        super().__init__(parent)
        layout=QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        self.title_label = QtWidgets.QLabel(title)
        self.title_key = title
        self.help_key = None
        layout.addWidget(self.title_label)
        self.mode=QtWidgets.QComboBox()
        for label,value in (('All history',None),('Last 60 s',60.),('Last 120 s',120.),('Last 300 s',300.),('Custom window',-1.)):
            self.mode.addItem(label,value)
        self.seconds=QtWidgets.QSpinBox()
        self.seconds.setRange(1,8640000)
        self.seconds.setValue(60)
        self.seconds.setSuffix(' s')
        self.seconds.setVisible(False)
        self.follow=QtWidgets.QCheckBox(tr('Follow cursor'))
        self.follow.setProperty('translation_text', 'Follow cursor')
        self.follow.setChecked(True)
        follow_help = 'Keep the end of the time window at the playback cursor. Zoom or pan to suspend.'
        self.follow.setProperty('translation_tooltip', follow_help)
        self.follow.setToolTip(tr(follow_help))
        layout.addWidget(self.mode,1)
        layout.addWidget(self.seconds)
        layout.addWidget(self.follow)
        self.mode.currentIndexChanged.connect(self._changed)
        self.seconds.valueChanged.connect(lambda _:self.changed.emit())
        self.follow.toggled.connect(lambda _:self.changed.emit())

    def retranslate(self):
        if self.help_key:
            self.title_label.setToolTip(tr(self.help_key))
        with QtCore.QSignalBlocker(self.mode):
            for index, label in enumerate(('All history','Last 60 s','Last 120 s','Last 300 s','Custom window')):
                self.mode.setItemText(index, tr(label))
        self.follow.setText(tr('Follow cursor'))
        self.follow.setToolTip(tr('Keep the end of the time window at the playback cursor. Zoom or pan to suspend.'))

    def set_information(self, text):
        self.help_key = text
        self.title_label.setText(self.title_key+' ⓘ')
        self.title_label.setProperty('translation_tooltip', text)
        self.title_label.setToolTip(tr(text))

    def _changed(self):
        self.seconds.setVisible(self.mode.currentData()==-1.)
        self.follow.setChecked(True)
        self.changed.emit()

    def bounds(self, first, cursor):
        window=self.mode.currentData()
        if window==-1.:window=float(self.seconds.value())
        start=float(first) if window is None else max(float(first),float(cursor)-window)
        end=float(cursor)
        if end<=start:end=start+1.
        return start,end

    def suspend(self, axes):
        if axes[0]:
            with QtCore.QSignalBlocker(self.follow):
                self.follow.setChecked(False)

    def resume(self):
        with QtCore.QSignalBlocker(self.follow):
            self.follow.setChecked(True)


register_translations({
 AXIS_SCALE_HELP:'Alt + rueda ajusta este eje. Recentrar gráficas restaura las escalas automáticas.',
 'Fit plot':'Ajustar encuadre', 'Pan plot':'Desplazar gráfica',
 'Rectangle zoom':'Zoom por rectángulo', 'Export plot…':'Exportar gráfica…',
 'All history':'Todo el historial', 'Last 60 s':'Últimos 60 s', 'Last 120 s':'Últimos 120 s',
 'Last 300 s':'Últimos 300 s', 'Custom window':'Ventana configurable', 'Follow cursor':'Seguir cursor',
 'Keep the end of the time window at the playback cursor. Zoom or pan to suspend.':'La ventana de tiempo termina en el cursor de reproducción. Amplía o desplaza la gráfica para suspenderlo.',
 'Back to start':'Volver al inicio',
 'GOSPA compares confirmed positions with the reference at the same instant. Total in metres; costs add before the p-root.':'GOSPA compara las posiciones confirmadas con la referencia del mismo instante. Total en metros. Los costes se suman antes de la raíz de orden p.',
 'Age of information in seconds since the observation that supplied each value. The mean uses confirmed tracks with that value.':'Antigüedad en segundos desde la observación que aportó cada valor. La media usa las trazas confirmadas que disponen de ese valor.',
})
