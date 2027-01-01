"""One physical page model and a single paint path for previews and file drivers."""
from dataclasses import replace
from math import isfinite

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from .figure_models import UNITS_MM, letter, placement, validate
from .figure_scales import signature, visible_samples
from .study_axes import extent as series_extent
from .study_names import scope_labels


def _divide(start, length, n, weights, gap):
    weights = weights or (1.,)*n
    step = (length - (n-1)*gap)/sum(weights)
    bounds = []
    for weight in weights:
        bounds.append((start, start+step*weight))
        start += step*weight + gap
    return bounds


def _synchronise(tiles, datasets, language, control=None):
    """Apply shared physical ranges in the original measurement units, just for painting."""
    groups = {}
    ranges = {}
    for tile, data in zip(tiles, datasets, strict=True):
        if not tile.y_group or tile.map:
            continue
        key = tile.y_group
        kind = signature(tile, data)
        if kind is None or groups.setdefault(key, kind) != kind:
            raise ValueError((f"Incompatible scales in group {key}. Check quantity, units and orientation."
                              if language == "en" else
                              f"Escalas incompatibles en el grupo {key}. Revisa magnitud, unidades y orientación."))
        values = tile.panel.style.y_range
        if tile.experiment and not values:
            from .campaign_plot import extent
            values = extent(tile, data, language=="en")
        if not values:
            values = series_extent(visible_samples(tile, data, control, "layout"),
                                   tile.window, data.unit == "count")
            if not values:
                continue
        low, high = ranges.get(key, values)
        ranges[key] = (min(low, values[0]), max(high, values[1]))
    for tile in tiles:
        if tile.y_group in ranges and not tile.map:
            style = replace(tile.panel.style, y_range=ranges[tile.y_group])
            tile = replace(tile, panel=replace(tile.panel, style=style))
        yield tile


def paint(painter, prepared, control):
    """Coordinates are tenths of a typographical point for every driver."""
    from .figure_plot import paint_plots
    control.checkpoint(stage="layout")
    fig = prepared.figure
    validate(fig)
    en = fig.language == "en"
    style = fig.style
    page = QRectF(0, 0, fig.width*UNITS_MM, fig.height*UNITS_MM)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
    painter.fillRect(page, QColor("#0c1a28" if style.dark else "#ffffff"))
    room = page.adjusted(*(i*fig.margin*UNITS_MM for i in (1, 1, -1, -1)))
    gap = fig.gap*UNITS_MM

    def heading(rect, text, ratio=1., strong=True, draw=True):
        if not text:
            return 0.
        font = QFont(style.font)
        font.setPixelSize(max(1, round(10*style.font_size*ratio)))
        font.setBold(strong)
        font.setHintingPreference(QFont.PreferNoHinting)
        painter.setFont(font)
        painter.setPen(QColor(("#f6fbff" if strong else "#becfe2") if style.dark else
                              ("#142637" if strong else "#435765")))
        flags = Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap
        box = QFontMetricsF(font).boundingRect(rect, flags, text)
        if box.width() > rect.width()+1 or box.height() > rect.height()+1:
            raise ValueError("Shorten the title or enlarge the figure." if en else
                             "Acorta el título o aumenta el tamaño de la figura.")
        if draw:
            painter.drawText(rect, flags, text)
        return box.height()+font.pixelSize()*.32

    for text, ratio, strong in ((fig.title, 1.32, True), (fig.subtitle, 1., False)):
        room.setTop(room.top()+heading(room, text, ratio, strong))
    positions, nr, nc = placement(fig)
    rows = _divide(room.top(), room.height(), nr, fig.rows, gap)
    cols = _divide(room.left(), room.width(), nc, fig.widths, gap)
    boxes, heights = [], [0.]*nr
    tiles = list(_synchronise(fig.tiles, prepared.data, fig.language, control))
    headings = []
    for i, (row, col, span) in enumerate(positions):
        tile = tiles[i]
        x, y = cols[col][0], rows[row][0]
        rect = QRectF(x, y, cols[col+span-1][1]-x, rows[row][1]-y)
        title = " ".join(filter(None, (letter(i) if fig.letters else "", tile.title)))
        title_h = heading(rect, title, 1.02, draw=False)
        provenance = ""
        if fig.provenance:
            scopes = (tile.map.scope,) if tile.map else tile.panel.query.scopes
            scopes = tuple(sorted(scopes or (), key=repr))
            if tile.experiment:
                provenance = (f"{len(scopes)} "+("runs" if en else "ejecuciones")+" · "+
                              ", ".join(sorted({s.scenario or "—" for s in scopes})))
            else:
                labels = scope_labels(scopes, fig.language)
                provenance = "  ·  ".join(dict.fromkeys(labels[s] for s in scopes))
            title_h += heading(rect.adjusted(0, title_h, 0, 0), provenance, .91, False, draw=False)
        headings.append((QRectF(rect), title, provenance))
        heights[row] = max(heights[row], title_h)
        boxes.append(rect)
    frames = {}
    for (row, _, _), tile, rect in zip(positions, tiles, boxes):
        rect.setTop(rect.top()+heights[row])
        if tile.map and tile.map_group:
            frames.setdefault(tile.map_group, []).append(rect)
    for group in frames.values():
        width, height = min(r.width() for r in group), min(r.height() for r in group)
        for r in group:
            centre = r.center()
            r.setWidth(width)
            r.setHeight(height)
            r.moveCenter(centre)
    plots, indices = [], []
    for i, ((row, _, _), tile, data, rect) in enumerate(zip(positions, tiles, prepared.data, boxes)):
        control.checkpoint(i, len(tiles), "paint")
        if rect.width() < 10*UNITS_MM or rect.height() < 6*UNITS_MM:
            raise ValueError("Increase the page size or reduce the number of cells." if en else
                             "Amplía la figura o reduce el número de celdas.")
        if tile.map:
            from .figure_map import paint_map
            painter.save()
            try:
                paint_map(painter, rect, tile.map, data, style, fig.language)
            finally:
                painter.restore()
        else:
            plots.append((tile, data, rect))
            indices.append(i)
    if plots:
        interiors = paint_plots(painter, plots, style, fig.language, control,
                                flow=not fig.rows and len(plots) == len(tiles))
    # Free rows can shift to compensate for the shared legend. Map frames,
    # in contrast, may have been centred in the original cell.
    for (row, _, _), tile, rect, (area, title, provenance) in zip(positions, tiles, boxes, headings):
        if not tile.map:
            area.moveTop(rect.top()-heights[row])
        height = heading(area, title, 1.02)
        if provenance:
            heading(area.adjusted(0, height, 0, 0), provenance, .91, False)
    if plots:
        for i, rect in zip(indices, interiors, strict=True):
            boxes[i] = rect
    return tuple(boxes)


def preview(prepared, control, dpi=165):
    """Rasterise a proof off the UI thread. File drivers always paint from the model."""
    from .figure_preflight import collect, summary, warn
    fig = prepared.figure
    validate(fig)
    # Bound only the preview cache, never export size, data or series.
    scale = min(dpi/720., (12_000_000/(fig.width*fig.height))**.5/UNITS_MM)
    if not isfinite(scale) or scale <= 0:
        raise ValueError("Invalid preview size")
    w, h = (round(value*UNITS_MM*scale) for value in (fig.width, fig.height))
    image = QImage(w, h, QImage.Format_RGB32)
    if image.isNull():
        raise ValueError("Check page dimensions" if fig.language == "en" else "Revisa las dimensiones.")
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        conflicts = {}
        with collect(conflicts=conflicts) as messages:
            if fig.style.font_size < 7:
                warn("Base font below 7 pt. Check the final print size." if fig.language == "en"
                     else "Letra base menor de 7 pt. Revisa el tamaño final de impresión.")
            boxes = paint(painter, prepared, control)
    finally:
        painter.end()
    if messages:
        image.setText("preflight", summary(messages))
    if conflicts:
        image.setText("conflicts", summary(conflicts))
    return image, boxes
