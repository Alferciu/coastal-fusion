"""Manual notes and immutable references to actual events and samples."""
from dataclasses import replace
from PySide6 import QtWidgets as W
from PySide6.QtGui import QColor

from .figure_models import Annotation
from .study_controls import real
from .study_format import format_time

KINDS = {
    "vertical": ("Instante", "Time marker"),
    "horizontal": ("Referencia horizontal", "Horizontal reference"),
    "span": ("Intervalo sombreado", "Shaded interval"),
    "event": ("Acontecimiento registrado", "Recorded event"),
    "sample": ("Muestra publicada", "Published sample"),
    "arrow": ("Llamada con flecha", "Arrow callout"),
    "text": ("Texto libre", "Text"),
}


def note_label(a, language):
    name = KINDS[a.kind][language == "en"]
    if a.event is not None:
        name = a.event.label
    value = str(a.y) if a.kind == "horizontal" else format_time(a.x, language)
    return " · ".join(filter(None, (name, value, a.text)))


def annotate(figure, index, note, previous=None, linked=False):
    tiles = list(figure.tiles)
    active = tiles[index]
    for i, t in enumerate(tiles):
        if i != index and not (linked and active.x_group and t.x_group == active.x_group and not t.map):
            continue
        notes = list(t.annotations)
        if previous is not None and previous in notes:
            notes.remove(previous)
        if note is not None and note not in notes:
            if i != index and note.kind not in ("vertical", "span", "event"):
                raise ValueError("Solo referencias temporales / Time references only")
            notes.append(note)
        tiles[i] = replace(t, annotations=tuple(notes))
    return replace(figure, tiles=tuple(tiles))


class NoteDialog(W.QDialog):
    def __init__(self, parent, prepared, index, initial=None):
        super().__init__(parent)
        self.t = t = parent.t
        self.lang = lang = prepared.figure.language
        tile = prepared.figure.tiles[index]
        initial = initial or Annotation(x=tile.window[0], end=tile.window[1])
        self.setWindowTitle(t("Anotación de la figura", "Figure annotation"))
        self.resize(490, 250)
        form = self.form = W.QFormLayout(self)
        self.kind = W.QComboBox()
        for key, names in KINDS.items():
            self.kind.addItem(t(*names), key)
        self.kind.setCurrentIndex(self.kind.findData(initial.kind))
        form.addRow(t("Tipo", "Type"), self.kind)
        self.event, self.series = W.QComboBox(), W.QComboBox()
        for selector in (self.event, self.series):
            selector.setSizePolicy(W.QSizePolicy.Ignored, W.QSizePolicy.Fixed)
            selector.setEditable(True)
            selector.setInsertPolicy(W.QComboBox.NoInsert)
            from PySide6.QtCore import Qt
            selector.completer().setFilterMode(Qt.MatchContains)
        self.events = []
        for d in prepared.data:
            for i, e in enumerate(getattr(d, "events", ())):
                self.events.append(e)
                track = d.life[i][0] if getattr(d, "life", ()) else e.track
                label = " · ".join(filter(None, (format_time(round(e.time, 6), lang), e.label,
                                                 track, e.lane, e.report_id)))
                self.event.addItem(label)
                if e == initial.event:
                    self.event.setCurrentIndex(self.event.count()-1)
        self.curves = []
        if not tile.panel.query.evolution:
            for s in prepared.data[index].series:
                if not s.interval and s.kind not in ("band", "ci"):
                    self.curves.append(s)
                    self.series.addItem(s.label)
                    if s.key == initial.series:
                        self.series.setCurrentIndex(self.series.count()-1)
        form.addRow(t("Registro", "Record"), self.event)
        form.addRow(t("Serie", "Series"), self.series)
        self.fields = {}
        for attr, label in (("x", t("Instante (s)", "Time (s)")), ("end", t("Fin (s)", "End (s)")),
                            ("y", t("Y original", "Source Y")), ("text", t("Etiqueta", "Label")),
                            ("color", t("Color opcional", "Optional colour")),
                            ("dx", "Δx (pt)"), ("dy", "Δy (pt)")):
            value = getattr(initial, attr)
            field = W.QLineEdit(value if isinstance(value, str) else format_time(value, lang, suffix=False))
            self.fields[attr] = field
            form.addRow(label, field)
        self.fields["color"].setPlaceholderText("#176497")
        self.locked = W.QCheckBox(t("Bloquear posición del texto", "Lock text position"))
        self.locked.setChecked(initial.locked)
        form.addRow(self.locked)
        self.linked = W.QCheckBox(t("También en el grupo temporal", "Also in linked time group"))
        self.linked.setEnabled(bool(tile.x_group))
        form.addRow(self.linked)
        hint = W.QLabel(t("Usa segundos de simulación. Para elegir un evento, incorpora su cronología. "
                          "Desplazamiento en puntos hacia la derecha y abajo.",
                          "Use simulation seconds. Include the timeline to select a recorded event. "
                          "Positive offsets move text right and down."))
        hint.setWordWrap(True)
        hint.setObjectName("studyHint")
        form.addRow(hint)
        box = W.QDialogButtonBox()
        box.addButton(t("Aceptar", "OK"), W.QDialogButtonBox.AcceptRole)
        box.addButton(t("Cancelar", "Cancel"), W.QDialogButtonBox.RejectRole)
        box.accepted.connect(self.confirm)
        box.rejected.connect(self.reject)
        form.addRow(box)
        self.kind.currentIndexChanged.connect(self.update_form)
        self.update_form()

    def update_form(self):
        k = self.kind.currentData()
        self.form.setRowVisible(self.series, k == "sample")
        self.form.setRowVisible(self.event, k == "event")
        self.form.setRowVisible(self.fields["x"], k not in ("horizontal", "event"))
        self.form.setRowVisible(self.fields["y"], k in ("horizontal", "arrow", "text"))
        self.form.setRowVisible(self.fields["end"], k == "span")
        self.form.setRowVisible(self.linked, k in ("span", "event", "vertical"))

    def confirm(self):
        t = self.t
        k = self.kind.currentData()
        try:
            values = {name: box.text().strip() if name in ("text","color") else real(box.text())
                      for name, box in self.fields.items() if not box.isHidden()}
            if values["color"] and not QColor.isValidColorName(values["color"]):
                raise ValueError
            if k == "event":
                if self.event.currentIndex() < 0 or self.event.currentText() != self.event.itemText(self.event.currentIndex()):
                    raise ValueError
                e = self.events[self.event.currentIndex()]
                values.update(event=e, x=e.time)
            if k == "sample":
                if self.series.currentIndex() < 0 or self.series.currentText() != self.series.itemText(self.series.currentIndex()):
                    raise ValueError
                s = self.curves[self.series.currentIndex()]
                y = s.y[s.x.index(values["x"])]
                if y is None:
                    raise ValueError
                values.update(series=s.key, y=y)
            if (k == "span" and values["end"] <= values["x"]) or (k == "text" and not values["text"]):
                raise ValueError
        except ValueError:
            W.QMessageBox.warning(self, self.windowTitle(),
                                  t("Revisa los valores. Las muestras deben existir en el instante exacto.",
                                    "Check the values. Samples must exist at the exact time."))
            return
        self.note = Annotation(kind=k, locked=self.locked.isChecked(), **values)
        self.propagate = self.linked.isChecked() and not self.linked.isHidden()
        self.accept()
