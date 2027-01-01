"""Assemble publication scenes from isolated read-side handles. No tracking or tape replay."""
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from heapq import merge
import json
import math

import numpy as np

from .analysis_contracts import Query, file_sha256
from .figure_map import Scene
from .geographic_formats import geographic_to_enu
from .geometry import enu_to_wgs84
from .offline_atlas import ATLAS_FILE, OfflineAtlas, display_lines
from .posthoc import cohort_at, recorded_parameters
from .presentation import report_at_time
from .recording import report_from_dict, snapshot_from_dict
from .study_metrics import settings, source_reader
from .study_names import distinguish, object_names


def has_plan(config, kind):
    """Only recorded instructions qualify. Labels resolved from a catalogue do not."""
    if not config or "duration" not in config:
        return False
    try:
        if not math.isfinite(config["duration"]) or config["duration"] < 0:
            return False
        vessels = config.get("vessels", ())
        controls = config.get("control_events", ())
        if kind == "schedule":
            return bool(controls or any(v.get("birth_time", 0) > 0 or v.get("manoeuvres") for v in vessels)
                        or any(s.get("delay_windows") or s.get("blackout_windows") for s in config.get("sensors", ())))
        planned = [*vessels, *(c["vessel"] for c in controls if c["action"] == "create")]
        if ("truth_step" not in config or not planned or
                any(not v.get("truth_id") or not v.get("initial_state") for v in planned)):
            return False
        from .config import ScenarioConfig
        ScenarioConfig.from_dict(config)
        return True
    except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError):
        return False


def recorded_plan(reader, kind, execution=None):
    """Use the same availability rule in the menu and the publication renderer."""
    configuration = reader.metadata.get("campaign_configuration")
    if has_plan(configuration, kind):
        return configuration
    if execution is not None:
        for item in reader.executions():
            if item["id"] == execution and has_plan(item.get("configuration"), kind):
                return item["configuration"]
    config = reader.configuration
    return config if has_plan(config, kind) else None


def _atlas(origin, roi, control):
    x, y, w, h = roi
    # Keep a geometric apron around the requested region. A square-pixel fit
    # may expose extra geography on one axis when a panel is resized.
    radius = max(w, h)*1.6
    corners = [enu_to_wgs84(x+i*radius, y+j*radius, *origin) for i in (-1, 1) for j in (-1, 1)]
    lat, lon, _ = zip(*corners)
    bounds = min(lon), min(lat), max(lon), max(lat)
    # A stable geographic level for the same extent, independent of screen/DPI.
    with OfflineAtlas() as atlas:
        resolution = max(w, h) / 1800
        view = atlas.query(bounds, resolution)
        while view.truncated and view.lod < 3:
            control.checkpoint(stage="atlas")
            resolution = (12., 120., 1000.)[view.lod]
            view = atlas.query(bounds, resolution)
        if view.truncated:
            raise ValueError("Reduce el área de cartografía / Reduce the atlas extent")
    hashes = [file_sha256(ATLAS_FILE, control)]
    supplement = ATLAS_FILE.with_name("lisbon_structures.geojson.gz")
    if supplement.is_file():
        hashes.append(file_sha256(supplement, control))
    digest = sha256(" ".join(hashes).encode("ascii")).hexdigest()

    def project(points):
        arr = np.asarray(points, dtype=float)
        east, north = geographic_to_enu(arr[:, 1], arr[:, 0], origin)
        return tuple(zip(east.tolist(), north.tolist()))

    land, lines = [], []
    for i, feature in enumerate(view.features):
        control.checkpoint(i, len(view.features), "atlas")
        if feature["kind"] == "land":
            land.append(("land", tuple(project(r) for r in feature["rings"] if r)))
        else:
            lines.append({"kind": feature["kind"], "points": project(feature["points"])})
    credits = "CC BY 4.0 · IGN/SCNE 2023–2026 · DGT Portugal"
    if land:
        credits += " · Natural Earth"
    if any(f["source"] == "osm_lisbon" for f in view.features):
        credits += " · © OpenStreetMap contributors · ODbL 1.0"
    return (*land, *display_lines(lines)), digest, credits


def _planned_paths(configuration, objects, control):
    """Sample the programmed movement only. No detector, tracker, measurements or causal tape."""
    from .config import ScenarioConfig
    from .simulation import ControlledWorld

    config = ScenarioConfig.from_dict(configuration)
    controls = [{**e, "vessel": {**e["vessel"], "process_noise": 0.}} if e["action"] == "create" else e
                for e in config.control_events]
    config = replace(config, control_events=controls,
                     vessels=[replace(v, process_noise=0.) for v in config.vessels])
    world = ControlledWorld(config, history_limit=2)
    extra = {config.duration, *(v.birth_time for v in config.vessels), *(e["time"] for e in controls)}
    extra.update(m["time"] for v in config.vessels for m in v.manoeuvres)
    for event in controls:
        if event["action"] == "create":
            extra.update(m["time"] for m in event["vessel"].get("manoeuvres", ()))
    paths = defaultdict(list)
    steps = math.floor(config.duration/config.truth_step)
    grid = (round(i*config.truth_step, 6) for i in range(steps+1))
    prev = None
    ids, segments = set(), defaultdict(int)
    for i, t in enumerate(merge(grid, sorted(extra))):
        if t == prev or not 0 <= t <= config.duration:
            continue
        control.checkpoint(i, steps+len(extra)+1, "nominal")
        current = set()
        for point in world.at(t):
            key = point.truth_id
            if objects is not None and key not in objects:
                continue
            if key not in ids:
                segments[key] += 1
            paths[key, segments[key]].append(point)
            current.add(key)
        prev, ids = t, current
    return paths


def _observations(reader, spec, sensors, control, emit):
    sql = """SELECT data FROM reports WHERE received_at BETWEEN ? AND ?
             AND execution_id IS ? ORDER BY received_at,id"""
    args = (spec.time-spec.observation_window, spec.time, spec.scope.execution)
    for i, (raw,) in enumerate(reader.connection.execute(sql, args)):
        control.checkpoint(i, None, "reports")
        r = report_from_dict(json.loads(raw))
        if r.kind not in spec.layers or not r.values:
            continue
        sensor = sensors.get(r.source_id)
        fields = {}
        # East-origin, counterclockwise angles. A bearing is never a measured position.
        if r.kind == "ais" and len(r.values) >= 2:
            x, y = r.values[:2]
        elif sensor and r.kind == "radar" and len(r.values) >= 2:
            angle, distance = r.values[:2]
            x = sensor["east"] + distance * math.cos(angle)
            y = sensor["north"] + distance * math.sin(angle)
            fields.update(azimuth_rad=angle, range_m=distance)
        elif sensor and r.kind == "eoir":
            x, y = sensor["east"], sensor["north"]
            fields.update(azimuth_rad=r.values[0])
        else:
            continue
        emit(kind=r.kind, time=r.observed_at, observation=r.observed_at, receipt=r.received_at,
             x=x, y=y, entity=r.report_id, sensor=r.source_id, id=r.report_id,
             unit="rad" if r.kind == "eoir" else "m", state=report_at_time(r, spec.time)["status"], **fields)


def _fit(rows):
    left = bottom = math.inf
    right = top = -math.inf
    for row in rows:
        if not row["drawn"] or "x" not in row:
            continue
        x, y = row["x"], row["y"]
        radius = row["range_m"] if row["kind"] == "coverage" else 0.
        left, right = min(left, x-radius, row.get("target_x", x)), max(right, x+radius, row.get("target_x", x))
        bottom, top = min(bottom, y-radius, row.get("target_y", y)), max(top, y+radius, row.get("target_y", y))
    if left == math.inf:
        return 0., 0., 1000., 1000.
    cx, cy = (right+left)*.5, (top+bottom)*.5
    w, h = right-left, top-bottom
    pad = max(w, h)*.18 or 50.
    return cx, cy, w+2*pad, h+2*pad


def _extent_points(rows, layers):
    """Include finite drawn geometry and the true extrema of each coverage sector."""
    layer_for = {"track": "tracks", "object": "references", "sensor": "sensors", "pair": "pairs"}
    for row in rows:
        kind = row["kind"]
        if not row["drawn"] or "x" not in row or layer_for.get(kind, kind) not in layers:
            continue
        x, y = row["x"], row["y"]
        yield x, y
        if "target_x" in row:
            yield row["target_x"], row["target_y"]
        if kind == "coverage":
            angle, width, distance = row["heading_deg"], row["fov_deg"], row["range_m"]
            low, high = angle-width/2, angle+width/2
            directions = (a for a in range(0, 360, 90) if (a-low) % 360 <= width)
            for a in (low, high, *directions):
                yield x+distance*math.sin(math.radians(a)), y+distance*math.cos(math.radians(a))


def _extent(rows, spec):
    if spec.fit_layers is None:
        return _fit(rows)  # The v1 scene signature includes padding.
    left = bottom = math.inf
    right = top = -math.inf
    for x, y in _extent_points(rows, frozenset(spec.fit_layers)):
        left, right = min(left, x), max(right, x)
        bottom, top = min(bottom, y), max(top, y)
    if left == math.inf:
        return None
    w, h = right-left, top-bottom
    # Padding is per edge and relative to each span. A point has no intrinsic span.
    unit = max(w, h) or 100.
    return ((right+left)/2, (top+bottom)/2, (w or unit)*(1+2*spec.padding),
            (h or unit)*(1+2*spec.padding))


def _position(kind, identifier, t, vector, **kwargs):
    x, vx, y, vy = vector
    if not all(map(math.isfinite, vector)):
        raise ValueError("Posición no válida / Invalid position")
    return dict(kind=kind, entity=identifier, time=t, x=x, vx=vx, y=y, vy=vy, **kwargs)


def _pairs(source, pub, tracks, objects, emit):
    """Measure a requested pair or show the full assignment filtered for display only."""
    if not pub.published or pub.snapshot is None or pub.reference is None:
        raise ValueError("Se necesitan estimaciones y referencia / Estimates and reference required")
    cfg = recorded_parameters(source.gospa_parameters(pub.scope))
    cohort = cohort_at(pub, cfg)
    if not cohort.full:
        raise ValueError("Asignación no disponible / Assignment unavailable")
    refs = {p.truth_id: p.state for p in pub.reference}
    estimates = {p.number: p.state for p in pub.snapshot.tracks if p.confirmed}
    matches = dict(cohort.row.matches)
    candidates = matches.items()
    if objects and len(objects) == 1 and tracks and len(tracks) == 1:
        candidates = ((next(iter(objects)), next(iter(tracks))),)
    for obj, number in candidates:
        if (objects is not None and obj not in objects) or (tracks is not None and number not in tracks):
            continue
        fields = dict(kind="pair", entity=obj, track_number=number, time=pub.time, method=cohort.origin,
                      c=cfg.c, p=cfg.p, alpha=cfg.alpha, reference_count=len(refs),
                      estimate_count=len(estimates), assigned_track=matches.get(obj))
        if obj not in refs or number not in estimates:
            emit(**fields, drawn=False, state="no_reference" if obj not in refs else "no_confirmed_estimate")
            continue
        x, _, y, _ = refs[obj]
        tx, _, ty, _ = estimates[number]
        emit(**fields, x=x, y=y, target_x=tx, target_y=ty, distance_m=math.hypot(tx-x, ty-y),
             state="matched" if matches.get(obj) == number else "not_matched")


def _history(source, spec, period, names, tracks, control, emit, captions):
    start, stop = spec.bounds
    # Keep every selected sample, including those omitted by the graphical cadence.
    paths = defaultdict(list)
    series = defaultdict(int)
    previous = {}
    seen = False
    tracks_filter = set(spec.tracks) if spec.tracks is not None else None
    objects_filter = set(spec.objects) if spec.objects is not None else None
    history = bool({"track_history", "reference_history"}.intersection(spec.layers))
    scan = Query(frozenset((spec.scope,)), start if history else spec.time, spec.time)
    for pub in source.publications(scan, control=control):
        t = pub.time
        current = t == spec.time
        if current:
            seen = True
            emit(kind="frame", time=t, state="published" if pub.published else "unpublished",
                 reference_present=pub.reference is not None, drawn=False, unit="s")
            if "pairs" in spec.layers:
                _pairs(source, pub, tracks_filter, objects_filter, emit)
        # A missing row, a lost track, an identity change or a clock gap terminates a path.
        active = {}
        for kind, members, selection, layer, trail in (
                ("track", pub.snapshot.tracks if pub.snapshot else (), tracks_filter, "tracks", "track_history"),
                ("object", pub.reference or (), objects_filter, "references", "reference_history")):
            found = set()
            for item in members:
                if kind == "track":
                    key, status = item.number, item.status
                    tracks.add(key)
                else:
                    key, status = item.truth_id, "reference"
                    names.setdefault(key, captions.get(key, key))
                if selection is not None and key not in selection:
                    continue
                found.add(key)
                props = dict(state=status, name=names.get(key, key) if kind == "object" else key)
                if current:
                    pos = _position(kind, key, t, item.state, **props)
                    emit(**pos, drawn=layer in spec.layers)
                    if "vectors" in spec.layers:
                        dt = spec.vector_seconds
                        emit(**dict(pos, kind="vectors", source_kind=kind, vector_seconds=dt,
                                    target_x=pos["x"]+pos["vx"]*dt, target_y=pos["y"]+pos["vy"]*dt),
                             drawn=bool(dt and (pos["vx"] or pos["vy"])))
                if trail not in spec.layers or t > stop:
                    continue
                series_key = kind, key
                prev = previous.get(series_key)
                contact = item.identity or (prev[1] if prev else None)
                if (not prev or not period or not math.isclose(t-prev[0], period, abs_tol=1e-8, rel_tol=0)
                        or (prev[1] and contact != prev[1]) or status == "lost"):
                    series[series_key] += 1
                if status != "lost":
                    active[series_key] = t, contact
                seg = series[series_key]
                paths[series_key, seg].append(_position(trail, key, t, item.state, segment=seg, **props))
            if selection is not None and (current or (trail in spec.layers and t <= stop)):
                missing = "absent"
                if kind == "track" and not pub.published:
                    missing = "missing_publication"
                if kind == "object" and pub.reference is None:
                    missing = "missing_reference"
                for key in sorted(selection-found):
                    emit(kind=kind, entity=key, time=t, state=missing, drawn=False)
        previous = active
    if not seen:
        raise ValueError("Sin muestra en ese instante. Selecciona un tiempo registrado. / "
                         "No sample at this instant. Choose a recorded time.")
    for path in paths.values():
        last_drawn = -math.inf
        for i, point in enumerate(path):
            if i % 1024 == 0:
                control.checkpoint(stage="history")
            chosen = (i == len(path)-1 or point["time"]-last_drawn >= spec.interval)
            if chosen:
                last_drawn = point["time"]
            emit(**point, drawn=chosen)


def _expired(reader, spec, tracks, control, emit):
    """Only explicit expiry events. Never project a position to the expiry clock."""
    events = reader.connection.execute(
        """SELECT time, data FROM events WHERE time <= ?
           AND json_extract(data,'$.kind') = 'track_expired'
           AND time + COALESCE(json_extract(data,'$.visual_lifetime_s'),5) > ?
           ORDER BY time,id""", (spec.time, spec.time))
    for when, raw in events:
        control.checkpoint(stage="map")
        event = json.loads(raw)
        key = event["track_number"]
        if (event.get("execution_id") or None) != (spec.scope.execution or None):
            continue
        tracks.add(key)
        if spec.tracks is not None and key not in spec.tracks:
            continue
        # If expiry and publication coincide, the track may have already been
        # removed. Never bridge a missing track in an earlier publication.
        rows = reader.connection.execute(
            "SELECT time,data FROM snapshots WHERE time<=? ORDER BY time DESC,id DESC", (when,))
        for stamp, payload in rows:
            frame = snapshot_from_dict(json.loads(payload))
            if frame.execution_id != event.get("execution_id"):
                break
            track = next((t for t in frame.tracks if t.number==key and t.confirmed),None)
            if track is not None:
                emit(**_position("expired",key,when,track.state,name=key,state="expired",
                                 last_publication=stamp,visual_lifetime_s=event.get("visual_lifetime_s",5.)))
                break
            if stamp < when:
                break


def build_scene(sources, spec, control):
    control.checkpoint(stage="map")
    matches = [s for s in sources if spec.scope in s.info.scopes]
    if len(matches) != 1 or (reader := source_reader(matches[0])) is None:
        raise ValueError("El mapa requiere una grabación / A recording is required for maps")
    source = matches[0]
    source.check_revision()
    default, configurations = settings(reader)
    config = configurations.get(spec.scope.execution, default)
    campaign = reader.metadata.get("campaign_configuration") or {}
    nominal = next((c for c in (campaign, config, default) if has_plan(c,"nominal")), None)
    names = distinguish(object_names(config, campaign, recorded_only=True), str)
    captions = names or distinguish(object_names(config, campaign), str)
    tracks = set()
    rows = []
    geo = {}
    origin = None
    if config.get("origin_latitude") is not None and config.get("origin_longitude") is not None:
        origin = (config["origin_latitude"], config["origin_longitude"], config.get("origin_height", 0.))
        geo = dict(zip(("origin_latitude", "origin_longitude", "origin_height"), origin))

    def emit(**fields):
        rows.append(dict({"unit": "m", "drawn": True}, **geo, **fields))

    warnings = []
    _history(source, spec, config.get("fusion_period"), names, tracks, control, emit, captions)
    if "expired" in spec.layers:
        _expired(reader,spec,tracks,control,emit)
    methods = sorted({row["method"] for row in rows if row["kind"] == "pair"})
    if methods:
        method_names = {"stored": "asignación registrada", "reconstructed": "asignación reconstruida"}
        warnings.append(("Procedencia de las correspondencias · " + ", ".join(method_names[m] for m in methods),
                         "Correspondence origin · " + ", ".join(methods)))
    sensors = {(s.get("node_id") or s.get("source_id")): s for s in config.get("sensors", ())
               if s.get("enabled", True) and "east" in s and "north" in s and
               (s.get("node_id") or s.get("source_id"))}
    for key, sensor in sensors.items():
        fields = dict(entity=key, time=spec.time, name=sensor.get("name") or sensor["kind"],
                      x=sensor["east"], y=sensor["north"], sensor=sensor["kind"])
        emit(kind="sensor", **fields, drawn="sensors" in spec.layers)
        if "coverage" in spec.layers and all(k in sensor for k in ("max_range_m", "heading_deg", "fov_deg")):
            emit(kind="coverage", **fields, range_m=sensor["max_range_m"],
                 heading_deg=sensor["heading_deg"], fov_deg=sensor["fov_deg"])
    if {"radar", "ais", "eoir"}.intersection(spec.layers):
        _observations(reader, spec, sensors, control, emit)
    has_nominal = nominal is not None
    if "nominal" in spec.layers:
        if not has_nominal:
            raise ValueError("Sin planificación nominal registrada / Missing recorded route plan")
        for (key, seg), path in _planned_paths(nominal, spec.objects, control).items():
            for point in path:
                emit(**_position("nominal", key, point.time, point.state, name=names.get(key, key), segment=seg))
    fit = _extent(rows, spec)
    if fit is None:
        fit = _fit(rows)
        warnings.append(("Sin geometrías en el ajuste elegido. Se usa el encuadre general.",
                         "No geometry in the fit selection. Using general extent."))
    atlas, digest, credits = (), "", ""
    if "atlas" in spec.layers:
        if origin is not None:
            atlas, digest, credits = _atlas(origin, spec.roi or fit, control)
            if not atlas:
                warnings.append(("Sin geometría del atlas en este encuadre.", "No atlas geometry in this frame."))
        else:
            warnings.append(("Sin origen geográfico registrado.", "No recorded geographic origin."))
    source.check_revision()
    control.checkpoint(stage="map")
    note = tuple(" ".join(item[lang] for item in warnings) for lang in (0, 1))
    return Scene(origin, fit, tuple(rows), tuple(sorted(tracks)), tuple(sorted(names.items())),
                 atlas, digest, credits, note, has_nominal)
