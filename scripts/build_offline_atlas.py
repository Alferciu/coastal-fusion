"""Prepare the offline Spanish/Portuguese atlas from public vector data.

Network access is an explicit build-time action, never a runtime map feature.
Downloaded GeoJSON pages and their hashes remain reproducible research inputs.
No estimator, scenario or observation data is read or written by this script.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys
import time
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from coastal_fusion.offline_atlas import IBERIA_BOUNDS, LOD_TOLERANCES, clip_polyline


MAINLAND_QUERY_BOUNDS = (-10.5, 35.0, 5.0, 44.5)
CANARY_QUERY_BOUNDS = (-18.3, 27.5, -13.3, 29.5)
MAP_SOURCES = ROOT / "artifacts" / "map-sources"
# Selection windows locate real source geometry, never fabricated shorelines.
# The final navigation boxes below are derived from that geometry with padding.
REGION_WINDOWS = {
    "Baleares": (1.1, 38.6, 4.5, 40.15),
    "Canarias": CANARY_QUERY_BOUNDS,
    "Ceuta": (-5.4, 35.85, -5.27, 35.94),
    "Melilla": (-3.04, 35.25, -2.9, 35.33),
    "Alborán": (-3.045, 35.925, -3.02, 35.947),
    "Chafarinas": (-2.455, 35.175, -2.415, 35.195),
    "Vélez de la Gomera": (-4.31, 35.165, -4.295, 35.18),
    "Alhucemas": (-3.902, 35.208, -3.88, 35.222),
}


SOURCES = {
    "ign_coast": dict(url="https://api-features.idee.es/collections/landwaterboundary/items", kind="coast",
                      attribution="IGN/SCNE", license="CC BY 4.0",
                      license_url="https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf",
                      detail="Official IGN/SCNE land-water boundary; display simplification is not positional accuracy."),
    "ign_structures": dict(url="https://api-features.idee.es/collections/shorelineconstruction/items", kind="structure",
                           attribution="IGN/SCNE", license="CC BY 4.0",
                           license_url="https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf",
                           detail="Official shoreline constructions, including mapped breakwaters and quay structures."),
    "ign_ports": dict(url="https://api-features.idee.es/collections/portarea/items", kind="port",
                      attribution="IGN/SCNE", license="CC BY 4.0",
                      license_url="https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf",
                      detail="Official port-area outlines; not a navigation boundary or a land/water classification."),
    "dgt_coast": dict(url="https://ogcapi.dgterritorio.gov.pt/collections/linha_costa/items", kind="coast",
                      attribution="Direção-Geral do Território", license="CC BY 4.0",
                      license_url="https://www.dgterritorio.gov.pt/dados-abertos",
                      detail="Official Portuguese mainland coastline; no uniform detailed harbour coverage is asserted."),
}


def fetch_source(name, source, folder, allow_download=False, *, bounds=MAINLAND_QUERY_BOUNDS):
    records, offset, total, pages, identifiers = [], 0, None, [], set()
    while total is None or offset < total:
        page = folder / f"{name}-{offset:05d}.json.gz"
        query = dict(f="json", limit=500, offset=offset, bbox=",".join(map(str, bounds)))
        url = source["url"]+"?"+urlencode(query)
        if page.exists():
            raw = gzip.decompress(page.read_bytes())
        else:
            if not allow_download:
                raise FileNotFoundError("Missing cached geographic page: "+str(page))
            request = Request(url, headers={"User-Agent": "CoastalFusion offline atlas preparation", "Accept": "application/geo+json"})
            for attempt in range(4):
                try:
                    with urlopen(request, timeout=60) as response:
                        raw = response.read(90_000_001)
                    if len(raw) > 90_000_000:
                        raise ValueError("Geographic response exceeds the explicit page limit.")
                    break
                except OSError:
                    if attempt == 3:
                        raise
                    time.sleep(attempt+1)
            page.write_bytes(gzip.compress(raw, mtime=0))
        data = json.loads(raw)
        features = data.get("features", [])
        if not isinstance(features, list) or not features:
            if total is not None and offset < total:
                raise ValueError(f"Incomplete geographic page for {name} at {offset}.")
            break
        total = int(data.get("numberMatched", offset+len(features)))
        for feature in features:
            identifier = str(feature.get("id"))
            if identifier in identifiers:
                raise ValueError(f"Repeated feature {identifier} in {name}; pagination is not stable.")
            identifiers.add(identifier)
            records.append(feature)
        pages.append(dict(url=url, path=page.relative_to(ROOT).as_posix(), sha256=hashlib.sha256(raw).hexdigest(),
                          features=len(features), bytes=len(raw)))
        offset += len(features)
        print(f"{name}: {offset}/{total} features", flush=True)
    if total is None or len(records) != total:
        raise ValueError(f"Geographic count mismatch for {name}: {len(records)}/{total}.")
    return name, records, {**source, "features": total, "query_bounds": bounds, "pages": pages}


def simplify(points, tolerance):
    """Ramer-Douglas-Peucker in a geographic display approximation, in metres."""
    values = np.asarray(points, dtype=float)[:, :2]
    if len(values) <= 2:
        return values.tolist()
    scale = np.array([111320*math.cos(math.radians(float(values[:, 1].mean()))), 111320.0])
    planar = values*scale
    keep = np.zeros(len(values), dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, len(values)-1)]
    tolerance_squared = tolerance*tolerance
    while stack:
        first, last = stack.pop()
        if last <= first+1:
            continue
        vector = planar[last]-planar[first]
        squared = float(vector @ vector)
        relative = planar[first+1:last]-planar[first]
        if squared:
            ratios = np.clip(relative @ vector/squared, 0, 1)
            delta = relative-ratios[:, None]*vector
        else:
            delta = relative
        distances = np.einsum("ij,ij->i", delta, delta)
        index = int(np.argmax(distances))
        if distances[index] > tolerance_squared:
            middle = first+1+index
            keep[middle] = True
            stack.extend(((first, middle), (middle, last)))
    return values[keep].tolist()


def lines(geometry):
    kind, values = geometry["type"], geometry["coordinates"]
    if kind == "LineString":
        return [values]
    if kind == "MultiLineString" or kind == "Polygon":
        return values
    if kind == "MultiPolygon":
        return [ring for polygon in values for ring in polygon]
    raise ValueError(f"Unsupported geographic geometry: {kind}")


def clip_ring(points, bounds):
    """Clip overview land only; never close an open detailed coastline by guess."""
    output = [list(point[:2]) for point in points]
    for axis, limit, greater in ((0, bounds[0], True), (0, bounds[2], False),
                                 (1, bounds[1], True), (1, bounds[3], False)):
        source, output = output, []
        if not source:
            break
        previous = source[-1]
        before = previous[axis] >= limit if greater else previous[axis] <= limit
        for current in source:
            inside = current[axis] >= limit if greater else current[axis] <= limit
            if inside != before:
                ratio = (limit-previous[axis])/(current[axis]-previous[axis])
                output.append([previous[index]+ratio*(current[index]-previous[index]) for index in (0, 1)])
            if inside:
                output.append(current)
            previous, before = current, inside
    if len(output) > 2 and output[-1] != output[0]:
        output.append(output[0])
    return output


def add_part(connection, kind, name, source, detail, lod, points, rings=False):
    flattened = [point for ring in points for point in ring] if rings else points
    if len(flattened) < 2:
        return
    array = np.asarray(flattened, dtype=float)
    west, south = array.min(axis=0)
    east, north = array.max(axis=0)
    span = max((east-west)*111320*math.cos(math.radians((south+north)/2)), (north-south)*111320)
    data = zlib.compress(json.dumps(points, separators=(",", ":"), allow_nan=False).encode(), 6)
    row = connection.execute("INSERT INTO parts(kind,name,source,detail,lod,span_m,data) VALUES(?,?,?,?,?,?,?)",
                             (kind, name, source, detail, lod, span, data))
    connection.execute("INSERT INTO spatial VALUES(?,?,?,?,?)", (row.lastrowid, west, east, south, north))


def navigation_places(features, coast_features):
    """Derive view centres from named official port areas, not sensor positions."""
    def plain(text):
        return "".join(char for char in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(char))
    places = {}
    terms = {"Cartagena": "puerto de cartagena", "Cádiz": "puerto de cadiz", "Ferrol": "ferrol",
             "Barcelona": "puerto de barcelona", "Vigo": "puerto de vigo", "Valencia": "puerto de valencia",
             "Algeciras": "algeciras"}
    for name, term in terms.items():
        selected = [feature for feature in features if term in plain(str((feature.get("properties") or {}).get("nombre", "")))]
        if not selected:
            raise ValueError("Missing named official port geometry: "+name)
        points = [point[:2] for feature in selected for line in lines(feature["geometry"]) for point in line]
        xs, ys = zip(*points)
        bbox = padded_bounds((min(xs), min(ys), max(xs), max(ys)), minimum_padding=.025)
        places[name] = dict(latitude=(min(ys)+max(ys))/2, longitude=(min(xs)+max(xs))/2, bbox=bbox,
                            source="IGN/SCNE PortArea", purpose="Navigation view centre only; not a harbour entrance or sensor position.")
    # Centre of the explicitly downloaded Lisbon supplement area. It is a view
    # convenience and never changes the origin, sensor or vessel coordinates.
    places["Lisboa"] = dict(latitude=38.71, longitude=-9.125, bbox=(-9.3, 38.6, -8.95, 38.82), source="Lisbon infrastructure download extent",
                            purpose="Navigation view centre only; not a harbour entrance or sensor position.")
    for name, window in REGION_WINDOWS.items():
        points, identifiers = [], set()
        for feature in coast_features:
            included = False
            for line in lines(feature["geometry"]):
                # Fast bounding check avoids clipping unrelated detailed lines.
                xs, ys = zip(*(point[:2] for point in line))
                if max(xs) < window[0] or min(xs) > window[2] or max(ys) < window[1] or min(ys) > window[3]:
                    continue
                for clipped in clip_polyline(line, window):
                    points.extend(clipped)
                    included = True
            if included:
                identifiers.add(str(feature["id"]))
        if not points:
            raise ValueError("Missing official coastline geometry for navigation region: "+name)
        xs, ys = zip(*points)
        geometry_bounds = (min(xs), min(ys), max(xs), max(ys))
        places[name] = dict(latitude=(min(ys)+max(ys))/2, longitude=(min(xs)+max(xs))/2,
                            bbox=padded_bounds(geometry_bounds), geometry_bounds=geometry_bounds,
                            source="IGN/SCNE LandWaterBoundary", source_feature_ids=sorted(identifiers),
                            selection_bounds=window,
                            purpose="Navigation view only; not a boundary, harbour entrance, sensor position or navigable-water mask.")
    return places


def padded_bounds(bounds, minimum_padding=.008):
    """Keep small islands visible and provide room around source-derived extents."""
    west, south, east, north = bounds
    longitude_padding = max(minimum_padding, (east-west)*.08)
    latitude_padding = max(minimum_padding, (north-south)*.08)
    return (max(IBERIA_BOUNDS[0], west-longitude_padding), max(IBERIA_BOUNDS[1], south-latitude_padding),
            min(IBERIA_BOUNDS[2], east+longitude_padding), min(IBERIA_BOUNDS[3], north+latitude_padding))


def build(output, cache, download, extension_cache=None):
    cache.mkdir(parents=True, exist_ok=True)
    if not download and not all(list(cache.glob(name+"-*.json.gz")) for name in SOURCES):
        raise ValueError("Missing source pages. Use --download explicitly to fetch public source data.")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda item: fetch_source(item[0], item[1], cache, download), SOURCES.items()))
    extension_cache = extension_cache or MAP_SOURCES / "canaries"
    extension_cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        extensions = list(pool.map(lambda item: fetch_source(item[0], item[1], extension_cache, download,
                                                             bounds=CANARY_QUERY_BOUNDS),
                                   ((name, source) for name, source in SOURCES.items() if name.startswith("ign_"))))
    extensions = {name: (features, evidence) for name, features, evidence in extensions}
    merged_results = []
    for name, features, evidence in results:
        if name in extensions:
            extra_features, extra_evidence = extensions[name]
            existing_ids = {str(feature["id"]) for feature in features}
            if existing_ids.intersection(str(feature["id"]) for feature in extra_features):
                raise ValueError("Overlapping source windows contain repeated feature identifiers: "+name)
            evidence = {**evidence, "features": len(features)+len(extra_features),
                        "query_bounds": [MAINLAND_QUERY_BOUNDS, CANARY_QUERY_BOUNDS],
                        "regions": [{"name": "Iberian/Mediterranean area", "bounds": MAINLAND_QUERY_BOUNDS,
                                     "features": len(features)},
                                    {"name": "Canary Islands", "bounds": CANARY_QUERY_BOUNDS,
                                     "features": len(extra_features)}],
                        "pages": evidence["pages"]+extra_evidence["pages"]}
            features = features+extra_features
        merged_results.append((name, features, evidence))
    results = merged_results
    by_source = {name: features for name, features, _ in results}
    temporary = output.with_suffix(".building.sqlite")
    if temporary.exists():
        raise FileExistsError("An incomplete atlas build already exists: "+str(temporary))
    output.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(temporary)
    connection.executescript("""
        CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE parts(id INTEGER PRIMARY KEY,kind TEXT,name TEXT,source TEXT,detail TEXT,lod INTEGER,span_m REAL,data BLOB);
        CREATE INDEX parts_lod ON parts(lod);
        CREATE VIRTUAL TABLE spatial USING rtree(id,min_lon,max_lon,min_lat,max_lat);
    """)
    metadata = dict(format="coastal-fusion-iberia-atlas-v1", created_utc=datetime.now(timezone.utc).isoformat(),
                    bounds=IBERIA_BOUNDS, lod_tolerances_m=LOD_TOLERANCES,
                    attribution="Obra derivada de IGN/SCNE · CC BY 4.0 · DGT Portugal · Natural Earth (overview)",
                    display_only=True, navigation_use=False, sources={})
    try:
        for source_name, features, evidence in results:
            metadata["sources"][source_name] = evidence
            if source_name == "ign_ports":
                metadata["places"] = navigation_places(features, by_source["ign_coast"])
            for feature in features:
                props = feature.get("properties") or {}
                name = str(props.get("nombre") or props.get("name") or "")
                for raw in lines(feature["geometry"]):
                    if len(raw) < 2:
                        continue
                    for clipped in clip_polyline(raw, IBERIA_BOUNDS):
                        for lod, tolerance in enumerate(LOD_TOLERANCES):
                            if evidence["kind"] in {"port", "structure"} and lod >= 2:
                                continue
                            reduced = simplify(clipped, tolerance)
                            for start in range(0, len(reduced)-1, 255):
                                add_part(connection, evidence["kind"], name, source_name, evidence["detail"],
                                         lod, reduced[start:start+256])
            print(f"Indexed {source_name}", flush=True)
        natural_file = ROOT/"assets/maps/natural_earth_land_10m.geojson.gz"
        with gzip.open(natural_file, "rt", encoding="utf-8") as stream:
            natural = json.load(stream)
        for feature in natural["features"]:
            geometry = feature["geometry"]
            polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
            for polygon in polygons:
                clipped = [ring for ring in (clip_ring(ring, IBERIA_BOUNDS) for ring in polygon) if len(ring) >= 4]
                if clipped:
                    for lod in (2, 3):
                        rings = [simplify(ring, LOD_TOLERANCES[lod]) for ring in clipped]
                        rings = [ring for ring in rings if len(ring) >= 4]
                        if rings:
                            add_part(connection, "land", "", "natural_earth", "General land overview, 1:10,000,000; no harbour precision.", lod, rings, rings=True)
        metadata["sources"]["natural_earth"] = json.loads((ROOT/"assets/maps/SOURCE.json").read_text(encoding="utf-8"))
        metadata["counts_by_kind_lod"] = [list(row) for row in connection.execute("SELECT kind,lod,COUNT(*) FROM parts GROUP BY kind,lod")]
        for key, value in metadata.items():
            connection.execute("INSERT INTO metadata VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))
        connection.commit()
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Atlas integrity check failed.")
        connection.close()
        publish_atlas(temporary, output, metadata)
    finally:
        connection.close()
    print(json.dumps({"path": str(output), "bytes": output.stat().st_size, "counts": metadata["counts_by_kind_lod"]}))


def publish_atlas(temporary, output, metadata):
    """Replace only a completed atlas, tolerating short Windows sharing delays."""
    for attempt in range(5):
        try:
            temporary.replace(output)
            break
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.2*(attempt+1))
    manifest = {**metadata, "database_sha256": hashlib.sha256(output.read_bytes()).hexdigest(), "database_bytes": output.stat().st_size}
    (output.parent/"IBERIA_SOURCES.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT/"assets/maps/iberia.sqlite")
    parser.add_argument("--cache", type=Path, default=MAP_SOURCES / "iberia",
                        help="Cached Iberian and Mediterranean pages under the project root.")
    parser.add_argument("--extension-cache", type=Path, default=MAP_SOURCES / "canaries",
                        help="Cached Canary Islands pages under the project root.")
    arguments = parser.parse_args()
    build(arguments.output, arguments.cache, arguments.download, arguments.extension_cache)
