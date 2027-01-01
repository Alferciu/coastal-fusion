"""Prepare the separate ODbL Lisbon harbour-structure dataset."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
QUERY = '[out:json][timeout:35];way["man_made"~"^(pier|breakwater|groyne)$"](38.60,-9.30,38.82,-8.95);out geom;'
URL = "https://overpass-api.de/api/interpreter"


def build(raw_path, output, allow_download=False):
    if not raw_path.exists():
        if not allow_download:
            raise FileNotFoundError("Missing cached OSM source; use --download explicitly.")
        request = Request(URL+"?"+urlencode({"data": QUERY}), headers={"User-Agent": "CoastalFusion offline atlas preparation"})
        with urlopen(request, timeout=50) as response:
            raw = response.read(5_000_001)
        if len(raw) > 5_000_000:
            raise ValueError("The bounded OSM request exceeds its explicit size limit.")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(raw)
    raw = raw_path.read_bytes()
    data = json.loads(raw)
    if data.get("remark"):
        raise ValueError("The OSM response is incomplete: "+data["remark"])
    features = []
    for item in data["elements"]:
        points = [[point["lon"], point["lat"]] for point in item.get("geometry", [])]
        if len(points) < 2:
            continue
        features.append(dict(type="Feature", id=str(item["id"]),
                             properties=dict(name=item.get("tags", {}).get("name", ""),
                                             man_made=item.get("tags", {}).get("man_made"), source="OpenStreetMap contributors"),
                             geometry=dict(type="LineString", coordinates=points)))
    content = dict(type="FeatureCollection", name="Lisbon mapped harbour structures",
                   license="https://opendatacommons.org/licenses/odbl/1-0/",
                   attribution="© OpenStreetMap contributors", features=features)
    encoded = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    output.mkdir(parents=True, exist_ok=True)
    file = output/"lisbon_structures.geojson.gz"
    file.write_bytes(gzip.compress(encoded, mtime=0))
    metadata = dict(title="Lisbon harbour structures", source="OpenStreetMap contributors", url=URL, query=QUERY,
                    bounds=[-9.30, 38.60, -8.95, 38.82], features=len(features), license="ODbL 1.0",
                    license_url=content["license"], attribution=content["attribution"],
                    copyright_url="https://www.openstreetmap.org/copyright",
                    osm_base_timestamp=data["osm3s"]["timestamp_osm_base"],
                    raw_sha256=hashlib.sha256(raw).hexdigest(), derived_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                    transformation="Select way geometry for piers, breakwaters and groynes; retain OSM way identifiers and WGS84 coordinates. No inferred structures.",
                    packaging="Separate ODbL data file; not merged into the IGN/DGT SQLite database.")
    (output/"OSM_LISBON_SOURCE.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(dict(features=len(features), file=str(file), bytes=file.stat().st_size)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--source", type=Path, default=ROOT/"artifacts/map-sources/lisbon_osm_infrastructure.json")
    parser.add_argument("--output", type=Path, default=ROOT/"assets/maps")
    arguments = parser.parse_args()
    build(arguments.source, arguments.output, arguments.download)
