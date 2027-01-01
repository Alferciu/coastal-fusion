"""Native figure maps. Coordinates are recorded ENU metres. A view is independent of the desktop."""
from dataclasses import dataclass
import math

from .analysis_contracts import Scope, WorkControl

ROI = tuple[float, float, float, float]  # centre east, centre north, width, height (m)
DEFAULT_LAYERS = ("tracks", "references", "track_history", "labels", "north", "scale", "legend", "atlas")
LAYERS = {
    "tracks": ("Posiciones estimadas", "Estimated positions"),
    "references": ("Referencia grabada", "Recorded reference"),
    "track_history": ("Rastros estimados", "Estimated history"),
    "reference_history": ("Rastros de referencia", "Reference history"),
    "nominal": ("Rutas nominales", "Nominal routes"),
    "vectors": ("Vectores de velocidad", "Velocity vectors"),
    "states": ("Estados de traza", "Track states"),
    "expired": ("Última posición al caducar", "Last position at expiry"),
    "pairs": ("Correspondencias GOSPA y distancias", "GOSPA matches and distances"),
    "labels": ("Etiquetas", "Labels"),
    "radar": ("Observaciones radar", "Radar observations"),
    "ais": ("Observaciones AIS", "AIS observations"),
    "eoir": ("Direcciones EO/IR", "EO/IR bearings"),
    "sensors": ("Sensores", "Sensors"),
    "coverage": ("Cobertura configurada", "Configured coverage"),
    "atlas": ("Cartografía sin conexión", "Offline atlas"),
    "north": ("Norte", "North"),
    "scale": ("Escala gráfica", "Scale bar"),
    "legend": ("Leyenda", "Legend"),
}
MISSING_PLAN = ("Esta grabación no contiene la planificación original del escenario",
                "This recording does not contain the original scenario plan")
PAIR_HELP = ("Muestra las correspondencias entre estimaciones y objetos de referencia utilizadas en la evaluación. "
             "Selecciona una traza y un objeto para medir su distancia aunque no estén emparejados.",
             "Shows the matches between estimates and reference objects used in the evaluation. "
             "Select one track and one object to measure their distance even if they are not matched.")


FIT_LAYERS = tuple(k for k in LAYERS if k not in
                   {"states", "labels", "atlas", "north", "scale", "legend"})


@dataclass(frozen=True, slots=True)
class MapSpec:
    scope: Scope
    time: float
    roi: ROI | None = None
    tracks: tuple[str, ...] | None = None
    objects: tuple[str, ...] | None = None
    layers: tuple[str, ...] = DEFAULT_LAYERS
    duration: float = 45.
    interval: float = 1.
    start: float | None = None
    end: float | None = None
    observation_window: float = 3.
    vector_seconds: float = 10.
    # Label centres in fractions of map frame, relative to top left.
    pins: tuple[tuple[str, float, float], ...] = ()
    aliases: tuple[tuple[str, str], ...] = ()
    fit_layers: tuple[str, ...] | None = FIT_LAYERS
    padding: float = .15
    symbol_scale: float = 1.
    trail_width: float = 1.

    def __post_init__(self):
        values = (self.time, self.duration, self.interval, self.observation_window, self.vector_seconds,
                  self.start, self.end)
        if (any(not math.isfinite(x) for x in values if x is not None) or self.interval <= 0
                or min(self.duration, self.observation_window, self.vector_seconds) < 0
                or self.bounds[0] > self.bounds[1] or self.bounds[1] > self.time):
            raise ValueError("Intervalo del mapa no válido / Invalid map interval")
        if self.roi is not None:
            _valid_roi(self.roi)
        if set(self.layers).difference(LAYERS):
            raise ValueError("Capa desconocida / Unknown map layer")
        if (self.fit_layers is not None and set(self.fit_layers).difference(FIT_LAYERS)
                or not all(map(math.isfinite, (self.padding, self.symbol_scale, self.trail_width)))
                or self.padding < 0 or min(self.symbol_scale, self.trail_width) <= 0):
            raise ValueError("Revisa ajuste, símbolos y rastros / Check fit, symbols and trails")
        if any(not (0 <= x <= 1 and 0 <= y <= 1) for _, x, y in self.pins):
            raise ValueError("Etiqueta fuera del mapa / Label outside map")

    @property
    def bounds(self):
        stop = self.time if self.end is None else self.end
        return (stop-self.duration if self.start is None else self.start), stop


@dataclass(frozen=True, slots=True)
class Scene:
    origin: tuple[float, float, float] | None
    fit: ROI
    rows: tuple[dict, ...]
    tracks: tuple[str, ...] = ()
    objects: tuple[tuple[str, str], ...] = ()
    atlas: tuple = ()
    atlas_sha256: str = ""
    credits: str = ""
    note: tuple[str, str] = ("", "")
    nominal_available: bool = False


def _valid_roi(roi):
    if len(roi) != 4 or min(roi[2:]) <= 0 or not all(map(math.isfinite, roi)):
        raise ValueError("Encuadre no válido / Invalid map frame")


def transformed_roi(roi, dx=0., dy=0., zoom=1.) -> ROI:
    """Pan by fractions of the current extent (east/north). zoom=2 halves both extents."""
    if not math.isfinite(zoom) or zoom <= 0:
        raise ValueError("Zoom no válido / Invalid zoom")
    x, y, w, h = roi
    result = x + w * dx, y + h * dy, w / zoom, h / zoom
    _valid_roi(result)
    return result


def map_geometry(roi, rect, style):
    """Physical map box and drawing units per metre, identical on both axes."""
    w, h = roi[2:]
    edge = max(3., style.line_width*5.)
    box = rect.adjusted(edge, edge, -edge, -edge)
    if box.isEmpty():
        raise ValueError("Amplía el mapa / Enlarge the map")
    scale = min(box.width()/w, box.height()/h)
    # Very long strips must remain within the geographic query apron.
    span = 3*max(w, h)*scale
    box.setWidth(min(span, box.width()))
    box.setHeight(min(span, box.height()))
    box.moveCenter(rect.center())
    return box, scale


def drag_roi(roi, rect, style, dx, dy):
    """Convert physical cursor displacement into fractions for transformed_roi."""
    _, scale = map_geometry(roi, rect, style)
    return -dx / (roi[2]*scale), dy / (roi[3]*scale)


def common_roi(scenes) -> ROI:
    scenes = tuple(scenes)
    if not scenes or len({scene.origin for scene in scenes}) != 1 or (
            len(scenes) > 1 and scenes[0].origin is None):
        raise ValueError("Se necesita un origen ENU común / A common ENU origin is required")
    x, y, w, h = zip(*(scene.fit for scene in scenes))
    left = min(c-d/2 for c, d in zip(x, w))
    right = max(c+d/2 for c, d in zip(x, w))
    bottom = min(c-d/2 for c, d in zip(y, h))
    top = max(c+d/2 for c, d in zip(y, h))
    return (left+right)/2, (bottom+top)/2, right-left, top-bottom


def read_map(sources, spec: MapSpec, control: WorkControl) -> Scene:
    from .figure_map_data import build_scene
    return build_scene(sources, spec, control)


def paint_map(painter, rect, spec: MapSpec, scene: Scene, style, language: str, *, targets=None):
    from .figure_map_drawing import draw
    painter.save()
    try:
        draw(painter, rect, spec, scene, style, language, targets)
    finally:
        painter.restore()


from .figure_map_editor import MapEditor  # noqa: E402,F401
