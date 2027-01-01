"""Read the shared Spanish/Portuguese vector atlas without network access.

The atlas is display context only. WGS84 geometry is selected by visible bounds
and scale before the caller projects it to the unchanged scientific ENU plane.
Detailed lines are not a land mask and port-area outlines are not navigable water.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
import gzip
import math
from pathlib import Path
import sqlite3
import zlib

from .project_paths import data_root


ATLAS_FILE = data_root() / "assets" / "maps" / "iberia.sqlite"
# Bounds include the Canary Islands as well as the Iberian/Mediterranean area.
IBERIA_BOUNDS = (-18.5, 27.4, 5.0, 44.5)
LOD_TOLERANCES = (2.0, 20.0, 200.0, 1500.0)


def _intersects(first, second):
    return not (first[2] < second[0] or first[0] > second[2]
                or first[3] < second[1] or first[1] > second[3])


def display_lines(features):
    """Draw an exactly coincident segment once, retaining full source precision.

    A mapped shoreline construction takes precedence over the land/water line
    it coincides with; both take precedence over a port-area outline.
    Nothing is removed from the atlas or its query results. Nearby, nonidentical
    geometry is deliberately kept: proximity does not prove duplication.
    """
    priority = {'structure': 0, 'coast': 1, 'port': 2}
    seen, output = set(), []
    for feature in sorted(features, key=lambda item: priority.get(item['kind'], 3)):
        kind = feature['kind']
        if kind == 'land':
            continue
        points = [tuple(map(float, point[:2])) for point in feature['points']]
        run = []
        for start, end in zip(points, points[1:]):
            if start == end:
                continue
            key = tuple(sorted((start, end)))
            if key in seen:
                if len(run)>1:
                    output.append((kind, tuple(run)))
                run = []
                continue
            seen.add(key)
            if not run:
                run = [start]
            run.append(end)
        if len(run)>1:
            output.append((kind, tuple(run)))
    return tuple(output)


def clip_polyline(points, bounds):
    """Clip line segments to a lon/lat rectangle without joining separate runs."""
    west, south, east, north = bounds
    output, run = [], []
    for start, end in zip(points, points[1:]):
        x, y = start[:2]
        dx, dy = end[0]-x, end[1]-y
        lower, upper = 0.0, 1.0
        valid = True
        for p, q in ((-dx, x-west), (dx, east-x), (-dy, y-south), (dy, north-y)):
            if p == 0:
                if q < 0:
                    valid = False
                    break
            else:
                ratio = q/p
                if p < 0:
                    lower = max(lower, ratio)
                else:
                    upper = min(upper, ratio)
                if lower > upper:
                    valid = False
                    break
        if not valid:
            if len(run) > 1:
                output.append(run)
            run = []
            continue
        first = (x+lower*dx, y+lower*dy)
        last = (x+upper*dx, y+upper*dy)
        if run and (abs(run[-1][0]-first[0]) > 1e-10 or abs(run[-1][1]-first[1]) > 1e-10):
            if len(run) > 1:
                output.append(run)
            run = []
        if not run:
            run.append(first)
        if last != run[-1]:
            run.append(last)
    if len(run) > 1:
        output.append(run)
    return output


@dataclass(frozen=True)
class AtlasView:
    features: tuple
    attribution: str
    detail_notes: tuple
    lod: int
    truncated: bool = False


class OfflineAtlas:
    """Small spatially indexed, scale-aware, read-only atlas reader.

    One instance belongs to one GUI thread. The eight-entry cache retains only
    queried viewports, not a second copy of all Iberian detailed coordinates.
    """

    def __init__(self, path=None, *, cache_size=8, maximum_features=3500):
        self.path = Path(path or ATLAS_FILE).resolve()
        self.connection = sqlite3.connect(self.path.as_uri()+"?mode=ro&immutable=1", uri=True)
        self.connection.execute("PRAGMA query_only=ON")
        self.metadata = {key: json.loads(value) for key, value in self.connection.execute("SELECT key,value FROM metadata")}
        if self.metadata.get("format") != "coastal-fusion-iberia-atlas-v1":
            self.connection.close()
            raise ValueError("Unsupported offline atlas format.")
        self.cache_size = max(1, min(int(cache_size), 32))
        self.maximum_features = max(100, min(int(maximum_features), 10000))
        self._cache = OrderedDict()
        self._supplement = []
        supplement = self.path.parent / "lisbon_structures.geojson.gz"
        if supplement.exists():
            with gzip.open(supplement, "rt", encoding="utf-8") as stream:
                data = json.loads(stream.read(5_000_001))
            for feature in data["features"]:
                points = feature["geometry"]["coordinates"]
                xs, ys = zip(*points)
                self._supplement.append((feature, (min(xs), min(ys), max(xs), max(ys))))
            self.metadata["supplementary_sources"] = [
                json.loads((self.path.parent / "OSM_LISBON_SOURCE.json").read_text(encoding="utf-8"))]

    @property
    def attribution(self):
        extra = " · © OpenStreetMap contributors · ODbL 1.0" if self._supplement else ""
        return self.metadata["attribution"]+extra

    @staticmethod
    def level(metres_per_pixel):
        value = float(metres_per_pixel)
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Map resolution must be a finite positive value.")
        return 0 if value < 12 else 1 if value < 120 else 2 if value < 1000 else 3

    def query(self, bounds, metres_per_pixel=20.0):
        bounds = tuple(float(value) for value in bounds)
        if len(bounds) != 4 or not all(map(math.isfinite, bounds)):
            raise ValueError("Visible bounds require four finite WGS84 coordinates.")
        west, south, east, north = bounds
        if west >= east or south >= north or west < -180 or east > 180 or south < -90 or north > 90:
            raise ValueError("Visible WGS84 bounds are invalid.")
        lod = self.level(metres_per_pixel)
        key = (*bounds, lod, self.maximum_features)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        if not _intersects(bounds, self.metadata["bounds"]):
            return AtlasView((), self.attribution, ("Outside the packaged atlas area.",), lod)
        rows = self.connection.execute(
            """SELECT p.id,p.kind,p.name,p.source,p.detail,p.data FROM parts p
               JOIN spatial s ON p.id=s.id
               WHERE p.lod=? AND s.max_lon>=? AND s.min_lon<=?
                 AND s.max_lat>=? AND s.min_lat<=? AND p.span_m>=?
               ORDER BY CASE p.kind WHEN 'land' THEN 0 WHEN 'coast' THEN 1
                         WHEN 'structure' THEN 2 ELSE 3 END,p.id LIMIT ?""",
            (lod, west, east, south, north, float(metres_per_pixel)*0.5, self.maximum_features+1)).fetchall()
        truncated = len(rows) > self.maximum_features
        output = []
        for identifier, kind, name, source, detail, compressed in rows[:self.maximum_features]:
            geometry = json.loads(zlib.decompress(compressed))
            item = dict(id=identifier, kind=kind, name=name, source=source, detail=detail)
            if kind == "land":
                # Overview rings are already regionally clipped and simplified.
                # Detailed coastline/port lines remain a separate layer.
                item["rings"] = geometry
                output.append(item)
            else:
                for index, points in enumerate(clip_polyline(geometry, bounds)):
                    output.append({**item, "id": f"{identifier}:{index}", "points": points})
        if lod < 2:
            for feature, feature_bounds in self._supplement:
                if not _intersects(feature_bounds, bounds):
                    continue
                for index, points in enumerate(clip_polyline(feature["geometry"]["coordinates"], bounds)):
                    output.append(dict(id=f"osm:{feature['id']}:{index}", kind="structure",
                                       name=feature["properties"].get("name", ""), source="osm_lisbon",
                                       detail="Mapped OSM pier/breakwater/groyne; no completeness or navigation accuracy asserted.",
                                       points=points))
        bounded, point_count = [], 0
        for feature in output:
            size = sum(map(len, feature["rings"])) if "rings" in feature else len(feature["points"])
            if len(bounded) >= self.maximum_features or point_count+size > 50_000:
                truncated = True
                continue
            bounded.append(feature)
            point_count += size
        output = bounded
        notes = ["Display context; not a nautical chart or navigation aid."]
        if lod < 2:
            notes.append("Spanish coast and harbour outlines: IGN/SCNE; Portuguese coastline has a coarser source scale.")
            if any(feature['kind'] == 'port' for feature in output):
                notes.append('Dashed outlines mark port-facility limits, not navigable water.')
        if truncated:
            notes.append("Visible detail limit reached; zoom in for the remaining features.")
        view = AtlasView(tuple(output), self.attribution, tuple(notes), lod, truncated)
        self._cache[key] = view
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return view

    def close(self):
        self._cache.clear()
        self._supplement.clear()
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
