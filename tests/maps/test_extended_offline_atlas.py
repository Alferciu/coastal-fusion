"""The extended atlas supplies real regional geometry without affecting science."""

from collections import Counter
import json
import socket
from urllib.parse import parse_qs, urlsplit

import pytest

from coastal_fusion.offline_atlas import ATLAS_FILE, IBERIA_BOUNDS, OfflineAtlas


REGIONS = {
    "Baleares": ((1.1, 38.6, 4.5, 40.15), 400),
    "Canarias": ((-18.3, 27.5, -13.3, 29.5), 400),
    "Ceuta": ((-5.4, 35.85, -5.27, 35.94), 2),
    "Melilla": ((-3.04, 35.25, -2.9, 35.33), 2),
    "Alborán": ((-3.045, 35.925, -3.02, 35.947), 2),
    "Chafarinas": ((-2.455, 35.175, -2.415, 35.195), 2),
    "Vélez de la Gomera": ((-4.31, 35.165, -4.295, 35.18), 2),
    "Alhucemas": ((-3.902, 35.208, -3.88, 35.222), 2),
}


@pytest.mark.parametrize("name", REGIONS)
def test_every_requested_region_has_source_geometry_and_usable_view_bounds(monkeypatch, name):
    monkeypatch.setattr(socket, "create_connection", lambda *_a, **_k: pytest.fail("Atlas attempted network access"))
    bounds, resolution = REGIONS[name]
    with OfflineAtlas() as atlas:
        view = atlas.query(bounds, resolution)
        assert any(f["kind"] == "coast" and f["source"] == "ign_coast" for f in view.features), name
        assert not view.truncated, name
        place = atlas.metadata["places"][name]
        west, south, east, north = place["bbox"]
        assert IBERIA_BOUNDS[0] <= west < place["longitude"] < east <= IBERIA_BOUNDS[2]
        assert IBERIA_BOUNDS[1] <= south < place["latitude"] < north <= IBERIA_BOUNDS[3]
        real = place["geometry_bounds"]
        assert west < real[0] <= real[2] < east
        assert south < real[1] <= real[3] < north
        assert place["source_feature_ids"]
        assert place["source"] == "IGN/SCNE LandWaterBoundary"


CANARY_ISLAND_WINDOWS = {
    "El Hierro": (-18.2, 27.6, -17.85, 27.85),
    "La Palma": (-18.0, 28.4, -17.7, 28.9),
    "La Gomera": (-17.4, 28.0, -17.05, 28.25),
    "Tenerife": (-16.95, 27.95, -16.1, 28.65),
    "Gran Canaria": (-15.85, 27.7, -15.3, 28.2),
    "Fuerteventura": (-14.55, 28.0, -13.8, 28.8),
    "Lanzarote and La Graciosa": (-13.9, 28.8, -13.3, 29.45),
}


@pytest.mark.parametrize("name,bounds", CANARY_ISLAND_WINDOWS.items())
def test_canary_geographic_windows_have_real_coastlines(name, bounds):
    with OfflineAtlas() as atlas:
        view = atlas.query(bounds, 150)
        assert any(f["kind"] == "coast" for f in view.features), name
        assert not view.truncated, name


@pytest.mark.parametrize("bounds", [(-16.27, 28.44, -16.22, 28.5), (-15.45, 28.1, -15.4, 28.17),
                                    (2.6, 39.53, 2.7, 39.6)])
def test_canary_and_balearic_harbours_supply_mapped_detail(bounds):
    with OfflineAtlas() as atlas:
        counts = Counter(f["kind"] for f in atlas.query(bounds, 2).features)
        assert counts["coast"] and counts["structure"] and counts["port"]


def test_size_licensing_and_source_windows_are_explicit():
    # An offline regional atlas should not silently turn into a huge tile bundle.
    assert ATLAS_FILE.stat().st_size < 30_000_000
    source = json.loads((ATLAS_FILE.parent/"IBERIA_SOURCES.json").read_text(encoding="utf-8"))
    assert source["bounds"] == list(IBERIA_BOUNDS)
    for key, total in [("ign_coast", 11092), ("ign_structures", 2184), ("ign_ports", 805)]:
        item = source["sources"][key]
        assert item["license"] == "CC BY 4.0"
        assert item["features"] == total
        assert [r["name"] for r in item["regions"]] == ["Iberian/Mediterranean area", "Canary Islands"]
        windows = {tuple(map(float, parse_qs(urlsplit(page["url"]).query)["bbox"][0].split(",")))
                   for page in item["pages"]}
        assert windows == {(-10.5, 35.0, 5.0, 44.5), REGIONS["Canarias"][0]}
        assert windows == {tuple(bounds) for bounds in item["query_bounds"]}
        assert all(page["sha256"] for page in item["pages"])
    assert source["display_only"] and not source["navigation_use"]


def test_query_outside_a_regional_atlas_uses_the_file_bounds(tmp_path):
    import sqlite3

    target = tmp_path/"regional.sqlite"
    with sqlite3.connect(target) as connection:
        connection.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        for key, value in {"format": "coastal-fusion-iberia-atlas-v1", "bounds": [-10.5,35,5,44.5],
                           "attribution": "test"}.items():
            connection.execute("INSERT INTO metadata VALUES(?,?)", (key, json.dumps(value)))
    with OfflineAtlas(target) as atlas:
        result = atlas.query((-18, 28, -17, 29), 100)
        assert not result.features
        assert result.detail_notes == ("Outside the packaged atlas area.",)
