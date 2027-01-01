"""Shared, presentation-only annotation drawing state."""

from copy import deepcopy
import math
from uuid import uuid4


class AnnotationDraft:
    """Build one annotation without knowing about a map, sensor or estimator."""

    def __init__(self):
        self.cancel()

    @property
    def active(self):
        return self.kind is not None

    def start(self, kind):
        if kind not in {"point", "line", "polygon", "circle"}:
            raise ValueError("Unsupported annotation kind.")
        self.cancel()
        self.kind = kind

    def add(self, east, north):
        if not self.active:
            return
        if self.kind == "circle" and self.points:
            self.move(east, north)
            return
        self.points.append(self._point(east, north))

    def move(self, east, north):
        if not self.active:
            return
        self.cursor = self._point(east, north)
        if self.kind == "circle" and self.points and not self._numeric_radius:
            self.radius_m = math.dist(self.points[0], self.cursor)

    def set_radius(self, radius_m):
        value = float(radius_m)
        if not math.isfinite(value) or value < 0:
            raise ValueError("Circle needs a centre and a positive radius.")
        self.radius_m = value
        self._numeric_radius = value > 0

    def preview(self):
        if not self.active:
            return None
        return {"kind": self.kind, "points": deepcopy(self.points),
                "cursor": deepcopy(self.cursor), "radius_m": self.radius_m}

    def finish(self, label="", color="#8ed6ff"):
        if not self.active:
            return None
        minimum = {"point": 1, "line": 2, "polygon": 3, "circle": 1}[self.kind]
        if len(self.points) < minimum:
            raise ValueError("A line needs at least two points; a polygon needs at least three.")
        if self.kind == "circle" and (self.radius_m is None or self.radius_m <= 0):
            raise ValueError("Circle needs a centre and a positive radius.")
        annotation = {"id": uuid4().hex, "kind": self.kind, "points": deepcopy(self.points),
                      "label": label, "color": color}
        if self.kind == "circle":
            annotation["radius_m"] = self.radius_m
        self.cancel()
        return annotation

    def cancel(self):
        self.kind = None
        self.points = []
        self.cursor = None
        self.radius_m = None
        self._numeric_radius = False

    @staticmethod
    def _point(east, north):
        point = [float(east), float(north)]
        if not all(math.isfinite(value) for value in point):
            raise ValueError("Annotation coordinates must be finite.")
        return point
