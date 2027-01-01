"""Physical publication specification, independent of the desktop and of Qt."""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import isfinite
from typing import TYPE_CHECKING

from .study_models import Event, PanelData, PanelSpec

if TYPE_CHECKING:
    from .figure_map import MapSpec, Scene

# Common canvas unit for all drivers. One point is 1/72 in.
UNITS_MM = 720 / 25.4


@dataclass(frozen=True, slots=True)
class Annotation:
    kind: str = "vertical"
    x: float = 0.
    y: float = 0.
    end: float = 0.
    text: str = ""
    color: str = ""
    series: str = ""
    dx: float = 0.
    dy: float = 0.
    locked: bool = False
    event: Event | None = None


@dataclass(frozen=True, slots=True)
class Tile:
    panel: PanelSpec
    window: tuple[float, float]
    title: str = ""
    map: MapSpec | None = None
    x_group: str = ""
    y_group: str = ""
    map_group: str = ""
    time_format: str = "ms"
    clock: str = "publication"
    relative: bool = False
    percentage: bool = True
    legend: str = "top"
    annotations: tuple[Annotation, ...] = ()
    span: int = 1
    experiment: str = ""
    legend_mode: str = "auto"
    legend_groups: tuple[tuple[str, str], ...] = ()
    event_times: tuple[str, ...] | None = None
    event_labels: str = "time"
    separate_lanes: bool = True
    # Legend-only metadata. PanelSpec.hidden controls the underlying curves.
    legend_aliases: tuple[tuple[str, str], ...] = ()
    legend_hidden: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Publication:
    font: str = "Segoe UI"
    font_size: float = 9.
    dark: bool = False
    line_width: float = 1.15
    marker_size: float = 3.6
    marker_every: int = 0
    ticks: int = 6
    shared_legend: bool = False
    palette: tuple[str, ...] = ()
    alpha: float = .19
    align_areas: bool = True


@dataclass(frozen=True, slots=True)
class Figure:
    tiles: tuple[Tile, ...] = ()
    style: Publication = Publication()
    width: float = 155.
    height: float = 122.
    dpi: int = 300
    formats: tuple[str, ...] = ("pdf", "svg", "png", "csv")
    language: str = "es"
    title: str = ""
    subtitle: str = ""
    letters: bool = True
    provenance: bool = False
    columns: int = 1
    rows: tuple[float, ...] = ()
    widths: tuple[float, ...] = ()
    margin: float = 4.
    gap: float = 3.


@dataclass(frozen=True, slots=True)
class Prepared:
    figure: Figure
    data: tuple[PanelData | Scene, ...]


def letter(index):
    label = ""
    while index >= 0:
        index, pos = divmod(index, 26)
        index -= 1
        label = chr(97+pos) + label
    return "(" + label + ")"


def placement(figure):
    """Row-major placement with explicit column spans. Empty weights mean equal."""
    row = column = 0
    positions = []
    cols = min(figure.columns, sum(t.span for t in figure.tiles))
    if cols <= 0 or any(t.span <= 0 for t in figure.tiles):
        raise ValueError("Check layout and panel count")
    for t in figure.tiles:
        n = min(t.span, cols)
        if column+n > cols:
            column = 0
            row += 1
        positions.append((row, column, n))
        column += n
    return positions, row+1, cols


def validate(figure):
    def require(ok, es, en):
        if not ok:
            raise ValueError(en if figure.language == "en" else es)

    s = figure.style
    require(figure.tiles, "Añade un panel.", "Add a panel.")
    require(all(isfinite(x) and x > 0 for x in (
        figure.width, figure.height, figure.dpi, s.line_width, s.font_size, s.marker_size,
        *figure.rows, *figure.widths)) and s.ticks >= 2 and s.marker_every >= 0 and
        0 <= s.alpha <= 1 and all(isfinite(x) and x >= 0 for x in (figure.margin, figure.gap)),
        "Revisa las dimensiones y el estilo.", "Check dimensions and style.")
    require(figure.language in ("es","en"), "Idioma desconocido.", "Unknown language.")
    _, nr, nc = placement(figure)
    require((not figure.rows or len(figure.rows) == nr) and (not figure.widths or len(figure.widths) == nc),
            f"Indica {nr} pesos de fila y {nc} de columna o deja el campo vacío.",
            f"Specify {nr} row and {nc} column weights or leave blank.")
    groups = {}
    for t in figure.tiles:
        a, b = t.window
        require(t.clock in ("publication","simulation","event","observation","reception","incorporation")
                and t.time_format in ("s","ms","hms","milliseconds","min","h")
                and t.panel.style.age_unit in ("s","ms","min","h")
                and t.legend in ("none","top","bottom","right"),
                "Revisa los ejes y la leyenda.", "Check axes and legend.")
        require(not (t.map and t.annotations), "Usa etiquetas en los mapas.", "Use labels for maps.")
        require(t.legend_mode in ("auto", "individual", "grouped", "custom", "paired")
                and all(len(dict(entries)) == len(entries) and all(k and v.strip() for k, v in entries)
                        for entries in (t.legend_groups, t.legend_aliases))
                and len(set(t.legend_hidden)) == len(t.legend_hidden) and all(t.legend_hidden)
                and t.event_labels in ("time", "detail", "both", "none"),
                "Revisa las entradas de leyenda y los rótulos.", "Check legend entries and labels.")
        if t.panel.style.y_range:
            low, high = t.panel.style.y_range
            require(isfinite(low) and isfinite(high) and low < high, "Revisa los límites Y.", "Check Y limits.")
        require(0 <= t.panel.style.decimals <= 17, "Usa de 0 a 17 decimales.", "Use 0 to 17 decimal places.")
        require(isfinite(a) and isfinite(b) and a < b, "Revisa la ventana temporal.", "Check time window.")
        if t.x_group and not t.map:
            axis = "time"
            if t.experiment:
                from .campaign_view import decode
                axis = decode(t.experiment)[1].family
            require(axis in ("time","cut") and groups.setdefault(t.x_group,(axis,t.window)) == (axis,t.window),
                    "El grupo X debe compartir magnitud y límites. Separa los cortes del tiempo.",
                    "X groups need the same quantity and range. Separate cutoffs from time.")
        for note in t.annotations:
            require(note.kind in ("vertical","horizontal","span","sample","arrow","text","event")
                    and all(isfinite(x) for x in (note.x, note.y, note.end, note.dx, note.dy))
                    and (note.kind != "span" or note.x < note.end)
                    and (note.kind == "event") == (note.event is not None)
                    and (not note.event or note.x == note.event.time),
                    "Anotación incoherente.", "Inconsistent annotation.")


def change_tile(figure, index, tile):
    """A local edit propagates only a linked window or an explicitly shared ROI."""
    tiles = list(figure.tiles)
    if tile.experiment:
        from .campaign_view import decode
        family = decode(tile.experiment)[1].family
        if family not in ("time", "cut"):
            tile = replace(tile, x_group="", y_group="" if family=="table" else tile.y_group)
    tiles[index] = tile
    for i, peer in enumerate(tiles):
        if tile.map and peer.map and tile.map_group and peer.map_group == tile.map_group:
            tiles[i] = replace(peer, map=replace(peer.map, roi=tile.map.roi))
        elif not tile.map and not peer.map and tile.x_group and tile.x_group == peer.x_group:
            tiles[i] = replace(peer, window=tile.window)
    return replace(figure, tiles=tuple(tiles))
