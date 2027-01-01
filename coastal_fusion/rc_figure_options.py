"""Advanced settings for the active publication. All changes use the existing recipe model."""
from dataclasses import replace
import json

from PySide6 import QtGui as G, QtWidgets as W

from .figure_models import change_tile, placement, validate
from .figure_scales import signature
from .i18n import language
from .rc_common import bi
from .study_controls import real
from .study_pen import edit_curves


def edit_series(page):
    item = page.figure.tiles[page.index]
    styles = edit_curves(page, language(), page.prepared.data[page.index].series, dict(item.panel.overrides))
    if styles is not None:
        panel = replace(item.panel, overrides=tuple(styles.items()))
        tiles = list(page.figure.tiles)
        tiles[page.index] = replace(item, panel=panel)
        page._edit(tiles=tuple(tiles))


def edit_options(page):
    dialog = FigureOptions(page)
    try:
        if dialog.exec():
            f = dialog.updated
            if any(a.y_group != b.y_group for a, b in zip(page.figure.tiles, f.tiles, strict=True)):
                page._grouping = False
            page._edit(tiles=f.tiles, rows=f.rows, widths=f.widths, style=f.style, margin=f.margin, gap=f.gap)
    finally:
        dialog.deleteLater()


def _number(value):
    if value is None:
        return ""
    text = str(value).removesuffix(".0")
    return text.replace(".", ",") if language().startswith("es") else text


def _fit(tile, data):
    # The window is a display crop. Never expand or rewrite the scientific query.
    query = tile.panel.query
    limits = [(s.x[0], s.x[-1]) for s in data.series if len(s.x)]
    if data.events:
        low = min(e.time for e in data.events)
        high = max((json.loads(e.detail).get("end_s") or e.time)
                   if e.status == "scheduled" else e.time for e in data.events)
        limits.append((low, high))
    low = query.start if query.start is not None else min((a for a, _ in limits), default=tile.window[0])
    high = query.end if query.end is not None else max((b for _, b in limits), default=tile.window[1])
    return (low, high) if high > low else tile.window


class FigureOptions(W.QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.index, self.prepared = page.index, page.prepared
        fig = self.prepared.figure
        tile = fig.tiles[self.index]
        self.fields = {}
        self.setWindowTitle(bi("Ajustes avanzados", "Advanced settings"))
        layout = W.QVBoxLayout(self)
        self.tabs = W.QTabWidget()
        layout.addWidget(self.tabs)

        def tab(label):
            body = W.QWidget()
            self.tabs.addTab(body, label)
            form = W.QFormLayout(body)
            form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
            return form

        def field(key, label, value, hint=""):
            edit = self.fields[key] = W.QLineEdit(value if isinstance(value, str) else _number(value))
            edit.setAccessibleName(label)
            edit.setPlaceholderText(hint)
            form.addRow(label, edit)
            return edit

        family = "time"
        if tile.experiment:
            from .campaign_view import decode
            family = decode(tile.experiment)[1].family
        temporal = not tile.map and family in ("time", "cut")
        self.quantity = signature(tile, self.prepared.data[self.index])
        auto = bi("Automático", "Automatic")
        if temporal or self.quantity:
            form = tab(bi("Ejes del panel", "Panel axes"))
            current = W.QLabel(tile.title or bi("Gráfica ", "Chart ")+str(self.index+1))
            current.setWordWrap(True)
            form.addRow(current)
            if temporal:
                unit = "m" if family == "cut" else "s"
                field("start", bi("Inicio", "Start")+f" ({unit})", tile.window[0])
                field("end", bi("Fin", "End")+f" ({unit})", tile.window[1])
                self.fit = W.QPushButton(bi("Ajustar a los datos", "Fit data"))
                self.fit.clicked.connect(self._fit_view)
                form.addRow(self.fit)
                field("x_label", bi("Título X", "X title"), tile.panel.style.x_label, auto)
            if self.quantity:
                style = tile.panel.style
                low, high = style.y_range or (None, None)
                field("low", bi("Valor mínimo", "Minimum value"), low, auto)
                field("high", bi("Valor máximo", "Maximum value"), high, auto)
                field("y_label", bi("Título de la magnitud", "Value axis title"), style.y_label, auto)
                field("y_group", bi("Grupo de escala", "Scale group"), tile.y_group,
                      bi("Vacío para separar", "Leave blank to unlink"))
                self.auto = W.QPushButton(bi("Escala automática", "Automatic scale"))
                self.auto.clicked.connect(self.fields["low"].clear)
                self.auto.clicked.connect(self.fields["high"].clear)
                form.addRow(self.auto)
            hint = W.QLabel(bi("Usa las unidades originales. Los límites se aplican al grupo vinculado. "
                              "El encuadre no modifica la selección de datos.",
                              "Use original units. Limits apply to the linked group. "
                              "The view does not change the data selection."))
            hint.setWordWrap(True)
            form.addRow(hint)

        form = tab(bi("Distribución y estilo", "Layout and style"))
        if fig.columns > 1:
            field("span", bi("Columnas del panel", "Panel span"), min(tile.span, fig.columns))
            field("widths", bi("Pesos de columnas", "Column weights"), " ".join(map(_number, fig.widths)),
                  bi("Un peso por columna, separados por espacios", "One weight per column, space-separated"))
        field("margin", bi("Margen exterior (mm)", "Outer margin (mm)"), fig.margin)
        field("gap", bi("Separación (mm)", "Gap (mm)"), fig.gap)
        field("ticks", bi("Marcas objetivo por eje", "Target ticks per axis"), fig.style.ticks)
        field("line_width", bi("Grosor de línea (pt)", "Line width (pt)"), fig.style.line_width)
        field("marker_size", bi("Tamaño del símbolo (pt)", "Marker size (pt)"), fig.style.marker_size)
        field("palette", bi("Paleta", "Palette"), " ".join(fig.style.palette), "#1C567F #D15F26")
        hint = W.QLabel(bi("Los ajustes de estilo se aplican a toda la figura. Deja la paleta vacía "
                           "para usar los colores automáticos. Las marcas se adaptan al espacio disponible.",
                           "Style settings affect the whole figure. Leave the palette empty for automatic "
                           "colours. Tick density adapts to the available space."))
        hint.setWordWrap(True)
        form.addRow(hint)
        self.error = W.QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color:#ffc86b")
        layout.addWidget(self.error)
        buttons = W.QDialogButtonBox()
        buttons.addButton(bi("Aceptar", "OK"), W.QDialogButtonBox.AcceptRole)
        buttons.addButton(bi("Cancelar", "Cancel"), W.QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(510, self.sizeHint().height())

    def _fit_view(self):
        fig = self.prepared.figure
        active = fig.tiles[self.index]
        limits = [_fit(t, d) for i, (t, d) in enumerate(zip(fig.tiles, self.prepared.data, strict=True))
                  if i == self.index or (active.x_group and t.x_group == active.x_group)]
        self.fields["start"].setText(_number(min(a for a, _ in limits)))
        self.fields["end"].setText(_number(max(b for _, b in limits)))

    def accept(self):
        try:
            self.updated = self.settings()
        except (ValueError, OverflowError) as exc:
            self.error.setText(str(exc))
            return
        super().accept()

    def settings(self):
        fig = self.prepared.figure
        tile = fig.tiles[self.index]
        fields = {k: w.text().strip() for k, w in self.fields.items()}
        def number(key, parse=real):
            try:
                return parse(fields[key])
            except (ValueError, OverflowError):
                self.fields[key].setFocus()
                raise ValueError(bi("Revisa el valor de ", "Check the value of ")+self.fields[key].accessibleName()) from None

        style = tile.panel.style
        if "start" in fields:
            tile = replace(tile, window=(number("start"), number("end")))
            style = replace(style, x_label=fields["x_label"])
        if self.quantity:
            limits = (number("low"), number("high")) if fields["low"] or fields["high"] else None
            style = replace(style, y_range=limits, y_label=fields["y_label"])
            tile = replace(tile, y_group=fields["y_group"])
        widths = fig.widths
        if "span" in fields:
            span = number("span", int)
            if not 1 <= span <= fig.columns:
                raise ValueError(bi("Revisa las columnas del panel.", "Check the panel span."))
            tile = replace(tile, span=span)
            widths = number("widths", lambda s: tuple(real(v) for v in s.split()))
        tile = replace(tile, panel=replace(tile.panel, style=style))
        fig = change_tile(fig, self.index, tile)
        original = self.prepared.figure.tiles[self.index]
        if self.quantity and tile.y_group and (original.y_group != tile.y_group or
                                               original.panel.style.y_range != style.y_range):
            tiles = list(fig.tiles)
            for i, peer in enumerate(tiles):
                if i == self.index or peer.y_group != tile.y_group:
                    continue
                if signature(peer, self.prepared.data[i]) != self.quantity:
                    raise ValueError(bi("Grupo incompatible. Revisa magnitud, unidades y orientación.",
                                        "Incompatible group. Check quantity, units and orientation."))
                other = replace(peer.panel.style, y_range=style.y_range)
                tiles[i] = replace(peer, panel=replace(peer.panel, style=other))
            fig = replace(fig, tiles=tuple(tiles))
        palette = tuple(fields["palette"].split())
        if not all(G.QColor.isValidColorName(c) for c in palette):
            raise ValueError(bi("Separa los colores válidos con espacios.", "Separate valid colours with spaces."))
        publication = replace(fig.style, palette=palette, ticks=number("ticks", int),
                              line_width=number("line_width"), marker_size=number("marker_size"))
        _, rows, columns = placement(fig)
        fig = replace(fig, margin=number("margin"), gap=number("gap"), style=publication,
                      widths=widths, rows=fig.rows if len(fig.rows) == rows else ())
        validate(fig)
        if (2*fig.margin + (columns-1)*fig.gap >= fig.width or
                2*fig.margin + (rows-1)*fig.gap >= fig.height):
            raise ValueError(bi("Reduce el margen o la separación.", "Reduce the margin or gap."))
        return fig
