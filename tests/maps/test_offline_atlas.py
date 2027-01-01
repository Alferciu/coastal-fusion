"""Scientific positions stay independent from packaged offline cartography."""

from collections import Counter
import gzip
import hashlib
import json
import socket
import sqlite3

import pytest

from coastal_fusion.geographic_formats import geographic_to_enu
from coastal_fusion.geometry import enu_to_wgs84
from coastal_fusion.offline_atlas import ATLAS_FILE, OfflineAtlas, clip_polyline


PLACES = {
    "Cartagena": (-1.05, 37.54, -.92, 37.64),
    "Cádiz": (-6.4, 36.45, -6.1, 36.65),
    "Ferrol": (-8.4, 43.4, -8.1, 43.6),
    "Barcelona": (2.05, 41.25, 2.25, 41.45),
    "Vigo": (-8.85, 42.15, -8.6, 42.35),
    "Valencia": (-.4, 39.35, -.2, 39.55),
    "Lisboa": (-9.3, 38.6, -8.95, 38.82),
}


@pytest.mark.parametrize("name,bounds", PLACES.items())
def test_real_coast_and_harbour_features_available_without_network(monkeypatch, name, bounds):
    def forbidden(*_, **__):
        raise AssertionError("The offline atlas must never open a network connection.")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    with OfflineAtlas() as atlas:
        view = atlas.query(bounds, metres_per_pixel=2)
        counts = Counter(item["kind"] for item in view.features)
        assert counts["coast"] > 0
        assert counts["structure"] > 0
        assert not view.truncated
        if name != "Lisboa":
            assert counts["port"] > 0
        else:
            assert any(item["source"] == "osm_lisbon" for item in view.features)
            assert "OpenStreetMap" in view.attribution and "ODbL" in view.attribution
        for item in view.features:
            for longitude, latitude in item["points"]:
                assert bounds[0]-1e-10 <= longitude <= bounds[2]+1e-10
                assert bounds[1]-1e-10 <= latitude <= bounds[3]+1e-10


def test_view_navigation_does_not_rebase_physical_positions():
    origin = (37.6, -.98, 0)
    with OfflineAtlas() as atlas:
        original_places = json.dumps(atlas.metadata["places"], sort_keys=True)
        for name, location in atlas.metadata["places"].items():
            latitude, longitude = location["latitude"], location["longitude"]
            point = geographic_to_enu(latitude, longitude, origin)
            atlas.query((longitude-.03, latitude-.03, longitude+.03, latitude+.03), 5)
            restored = enu_to_wgs84(*point, *origin)
            assert restored[0] == pytest.approx(latitude, abs=1e-8), name
            assert restored[1] == pytest.approx(longitude, abs=1e-8), name
        assert origin == (37.6, -.98, 0)
        assert json.dumps(atlas.metadata["places"], sort_keys=True) == original_places


def test_overview_is_bounded_and_does_not_promise_fine_harbour_detail():
    with OfflineAtlas(maximum_features=1000) as atlas:
        overview = atlas.query((-10.5, 35, 5, 44.5), 2000)
        assert overview.lod == 3 and not overview.truncated
        assert len(overview.features) <= 1000
        assert any(item["kind"] == "land" and item["source"] == "natural_earth" for item in overview.features)
        assert all(item["kind"] not in {"structure", "port"} for item in overview.features)
        assert sum(len(item.get("points", [])) for item in overview.features) < 10000
        fine = atlas.query(PLACES["Cartagena"], 2)
        assert fine.lod == 0 and all(item["kind"] != "land" for item in fine.features)


def test_visible_cache_has_a_fixed_limit_and_same_view_reuses_geometry():
    with OfflineAtlas(cache_size=2) as atlas:
        first = atlas.query(PLACES["Cartagena"], 2)
        assert atlas.query(PLACES["Cartagena"], 2) is first
        atlas.query(PLACES["Cádiz"], 2)
        atlas.query(PLACES["Ferrol"], 2)
        assert len(atlas._cache) == 2
        assert atlas.query(PLACES["Cartagena"], 2) is not first


def test_only_read_queries_and_no_packaged_asset_changes():
    files = [ATLAS_FILE, ATLAS_FILE.parent/"lisbon_structures.geojson.gz", ATLAS_FILE.parent/"OSM_LISBON_SOURCE.json"]
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
    with OfflineAtlas() as atlas:
        assert atlas.connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            atlas.connection.execute("DELETE FROM metadata")
        atlas.query(PLACES["Lisboa"], 2)
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in files} == before


def test_clipping_never_connects_runs_across_the_outside_of_the_view():
    result = clip_polyline([(-2, 0), (0, 0), (2, 0), (2, 2), (-2, 2), (-2, 0), (0, 0)], (-1, -1, 1, 1))
    assert result == [[(-1, 0), (0, 0), (1, 0)], [(-1, 0), (0, 0)]]


def test_osm_derivative_is_a_separate_licensed_machine_readable_file():
    root = ATLAS_FILE.parent
    source = json.loads((root/"OSM_LISBON_SOURCE.json").read_text(encoding="utf-8"))
    raw = (root/"lisbon_structures.geojson.gz").read_bytes()
    data = json.loads(gzip.decompress(raw))
    assert source["derived_sha256"] == hashlib.sha256(raw).hexdigest()
    assert data["license"] == source["license_url"]
    assert len(data["features"]) == source["features"] == 446
    with OfflineAtlas() as atlas:
        assert not atlas.connection.execute("SELECT 1 FROM parts WHERE source='osm_lisbon'").fetchone()
    assert "Open Database License" in (root/"ODbL-1.0.txt").read_text(encoding="utf-8")


def test_explicit_offline_preparation_never_fetches_a_missing_second_page(tmp_path, monkeypatch):
    from scripts import build_offline_atlas as preparation
    # Model a project-local cache even when pytest's system temp is elsewhere.
    # The unchanged preparation tool records paths relative to its project root.
    monkeypatch.setattr(preparation, "ROOT", tmp_path)
    source = preparation.SOURCES["ign_ports"]
    raw = json.dumps(dict(numberMatched=2, features=[dict(id="first")])).encode()
    (tmp_path/"ign_ports-00000.json.gz").write_bytes(gzip.compress(raw))
    monkeypatch.setattr(preparation, "urlopen", lambda *_args, **_kwargs: pytest.fail("Unexpected online access"))
    with pytest.raises(FileNotFoundError, match="Missing cached geographic page"):
        preparation.fetch_source("ign_ports", source, tmp_path, allow_download=False)


@pytest.mark.parametrize("bounds,resolution", [((-1, 2, -2, 3), 2), ((-181, 0, 1, 1), 2), ((0, 0, 1, 1), 0)])
def test_invalid_view_is_rejected(bounds, resolution):
    with OfflineAtlas() as atlas:
        with pytest.raises(ValueError):
            atlas.query(bounds, resolution)
