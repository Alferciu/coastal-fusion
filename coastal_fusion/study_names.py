"""Captions only. Neither display strings nor abbreviations are analysis keys."""
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from os.path import commonprefix
import re
from threading import Lock
from types import MappingProxyType
from weakref import WeakKeyDictionary


_POLICIES = {
    "available": ("Grupos disponibles", "Available groups"),
    "cycles": ("Por ciclos", "Cycles"),
    "reference": ("Por ciclos", "Cycles"),
    "immediate": ("Inmediato", "Immediate"),
}
_CONDITIONS = {
    "baseline": ("Condición base", "Baseline"),
    "radar-noise": ("Ruido radar", "Radar noise"),
    "delivery-delay": ("Retardo de entrega", "Delivery delay"),
    "delivery-jitter": ("Variación del retardo", "Delivery jitter"),
    "channel-loss": ("Pérdidas de canal", "Channel loss"),
}
_NUMBER = r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"
_BATCH_NAMES = WeakKeyDictionary()
_LOCK = Lock()


def _vessel_names(config):
    vessels = [*(config.get("vessels") or ())]
    vessels.extend(item.get("vessel") for item in config.get("control_events") or ()
                   if isinstance(item, dict) and item.get("action") == "create")
    return {entry["truth_id"]: entry["display_name"].strip() for entry in vessels
            if isinstance(entry, dict) and isinstance(entry.get("truth_id"), str) and entry["truth_id"]
            and isinstance(entry.get("display_name"), str) and entry["display_name"].strip()}


@lru_cache(maxsize=32)
def _example(path, mtime_ns, size):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return data if isinstance(data, dict) else {}


def public_identity(config):
    """Canonical identity of an example's *public* geometry and sensor settings.

    Projections omit simulation truth. Allow int/float equivalents and arbitrary
    ordering of sensor nodes but never match just a scenario name or truth ID.
    """
    keys = ("name", "epoch", "origin_latitude", "origin_longitude", "origin_height")
    if not config.get("name") or any(config.get(k) is None for k in keys):
        return None
    sensors = config.get("sensors") or ()
    if not sensors or any(not isinstance(s, dict) or not isinstance(s.get("node_id"), str)
                          or not s["node_id"] for s in sensors):
        return None
    if len({s["node_id"] for s in sensors}) != len(sensors):
        return None

    def numeric(value):
        return float(value) if type(value) is int else value

    try:
        identity = {k: numeric(config[k]) for k in keys}
        identity["sensors"] = {s["node_id"]: {k: numeric(v) for k,v in s.items()} for s in sensors}
        raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":"))
        return sha256(raw.encode("utf-8")).hexdigest()
    except (ValueError, TypeError, OverflowError):
        return None


@lru_cache(maxsize=32)
def _scenario_labels(path, mtime_ns, size):
    from .config import ScenarioConfig
    from .session_protocol import public_configuration
    candidate = _example(path, mtime_ns, size)
    if not candidate:
        return None, {}
    try:
        # Apply the same defaults and derived node IDs as the Simulator.
        public = public_configuration(ScenarioConfig.from_dict(candidate))
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
        # An older format can still carry the *exact* recorded projection.
        public = candidate
    return public_identity(public), _vessel_names(candidate)


def _catalogue_names(config):
    """Resolve captions only. An absent, partial or ambiguous match yields no aliases."""
    from .project_paths import data_root, scenario_directory
    key = public_identity(config)
    if key is None:
        return {}
    root = data_root()
    result = None
    # Older, non-distributed scenarios contribute verified captions, never routes.
    path = root / "assets" / "recording_labels.json"
    try:
        stat = path.stat()
        catalogue = _example(path, stat.st_mtime_ns, stat.st_size)
        if catalogue.get("format") == "public-recording-labels-v1":
            result = catalogue["scenarios"].get(key, {}).get("labels")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    for folder in (root / "scenarios" / "Examples", scenario_directory() / "Own"):
        for path in folder.glob("*.json"):
            try:
                stat = path.stat()
                identity, labels = _scenario_labels(path, stat.st_mtime_ns, stat.st_size)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if identity != key:
                continue
            if result is not None:
                return {}
            result = labels
    return dict(result or {})


def object_names(config, campaign, *, recorded_only=False):
    """Always prefer recorded labels. A catalogue label is not evidence of presence."""
    names = {**_vessel_names(campaign), **_vessel_names(config)}
    if names or recorded_only or config.get("vessels") or campaign.get("vessels"):
        return names
    return _catalogue_names(config)


def batch_object_names(source, control):
    """Borrow the validated summary only for labels. Do not retain its simulation data.

    The batch index exposes run keys and assignments, but no object titles.
    Cache only the small name map for the lifetime of that specific index.
    """
    if source.info.kind != "series.csv":
        return {}
    from .batch_statistics import BatchSource
    if not isinstance(source, BatchSource):
        return {}
    source.check_revision()
    with _LOCK:
        existing = _BATCH_NAMES.get(source)
    if existing is not None:
        return existing
    control.checkpoint(stage="metadata")
    _, summary_path = source._paths
    with summary_path.open(encoding="utf-8-sig") as file:
        runs = json.load(file)["runs"]
    result = {}
    for i, run in enumerate(runs):
        if i % 64 == 0:
            control.checkpoint(i, len(runs), "metadata")
        config = run.get("configuration")
        if isinstance(config, dict):
            key = run["scenario"], run["condition"], int(run["seed"])
            result[key] = MappingProxyType(object_names(config, {}))
    control.checkpoint(stage="metadata")
    source.check_revision()
    with _LOCK:
        return _BATCH_NAMES.setdefault(source, MappingProxyType(result))


def exact(value, language="es"):
    """Keep distinct settings distinct, including subsecond periods and quantiles."""
    number = str(value).removesuffix(".0")
    return number if language.startswith("en") else number.replace(".", ",")


def parameter_label(params, language="es", fields=("c", "p", "alpha")):
    parts = {"c": f"c={exact(params.c, language)} m", "p": f"p={exact(params.p, language)}",
             "alpha": f"α={exact(params.alpha, language)}"}
    return " · ".join(parts[k] for k in fields)


def variant_label(variant, language="es", *, metadata=None):
    """Prefer the recorded period, including for nonstandard variant IDs."""
    en = language.startswith("en")
    meta = metadata or {}
    policy = meta.get("policy")
    cycle = meta.get("cycle_period", meta.get("cycle_s"))
    wait = meta.get("group_wait", meta.get("group_wait_s"))
    if policy == "available" and wait is not None:
        return f"{_POLICIES[policy][en]} · {exact(wait, language)} s"
    if policy in ("reference", "cycles") and cycle is not None:
        seconds = exact(cycle, language)
        return f"{seconds} s cycle" if en else f"Ciclo de {seconds} s"
    if policy == "immediate":
        return _POLICIES[policy][en]
    # Scope-only selectors carry the public variant key but not its metadata.
    # Only decode the exact campaign_store formats. User-defined names are literal.
    match = re.fullmatch(rf"(available|cycles)-({_NUMBER})", variant or "")
    if match:
        name, value = match.groups()
        return variant_label(None, language, metadata={"policy": name, "group_wait": value, "cycle_s": value})
    return _POLICIES[variant][en] if variant in _POLICIES else variant or "—"


def dimension_label(key, value, language="es"):
    if value is None:
        return "—"
    en = language.startswith("en")
    if key == "seed":
        return ("Seed " if en else "Semilla ") + str(value)
    if key == "variant":
        return variant_label(value, language)
    if key == "policy" and value in _POLICIES:
        return _POLICIES[value][en]
    if key == "condition":
        if value in _CONDITIONS:
            return _CONDITIONS[value][en]
        match = re.fullmatch(rf"(.+)-(x|plus-)({_NUMBER})(s?)", value)
        if match and match[1] in _CONDITIONS:
            sign = "×" if match[2] == "x" else "+"
            suffix = " s" if match[4] else ""
            return f"{_CONDITIONS[match[1]][en]} {sign}{exact(match[3], language)}{suffix}"
    return str(value)


def variant_metadata(sources):
    """Read settings from existing handles, never infer them from filenames."""
    result = {}
    for source in sources:
        reader = getattr(getattr(source, "_recording", source), "reader", None)
        if reader is not None:
            data = getattr(reader, "metadata", {})
            meta = data.get("campaign_variant") or {}
            configs = {} if meta else {item["id"]: item.get("configuration", {})
                                      for item in getattr(reader, "executions", tuple)()}
            for scope in source.info.scopes:
                config = configs.get(scope.execution, data.get("configuration") or {})
                result[scope] = MappingProxyType({
                    "policy": meta.get("policy", config.get("temporal_mode", scope.policy)),
                    "group_wait": meta.get("group_wait", config.get("data_group_wait")),
                    "cycle_period": meta.get("cycle_period", config.get("cycle_interval")),
                })
        elif callable(getattr(source, "variant", None)):
            result.update((s, MappingProxyType(source.variant(s))) for s in source.info.scopes)
    return MappingProxyType(result)


def variant_labels(scopes, language="es", *, metadata=None):
    """Keep distinct variant IDs selectable even with matching display periods."""
    metadata = metadata or {}
    names = defaultdict(set)
    for scope in scopes:
        if scope.variant:
            names[scope.variant].add(variant_label(scope.variant, language, metadata=metadata.get(scope)))
    return distinguish({k: next(iter(v)) if len(v) == 1 else k for k, v in names.items()}, str)


def distinguish(labels, identifiers):
    """Append only the necessary prefix in a set of colliding captions."""
    buckets = defaultdict(list)
    for key, label in labels.items():
        buckets[label].append(key)
    result = labels.copy()
    for label, keys in buckets.items():
        if len(keys) < 2:
            continue
        ordered = sorted((identifiers(key), key) for key in keys)
        # A sorted string's longest shared prefix occurs with a neighbour.
        n = max(4, 1 + max(len(commonprefix([a[0], b[0]])) for a, b in zip(ordered, ordered[1:])))
        for value, key in ordered:
            result[key] = f"{label} · {value[:n]}"
    return result


def scope_labels(scopes, language="es", *, compact=False, metadata=None):
    """Compact legends omit invariant dimensions, including execution IDs."""
    scopes = tuple(dict.fromkeys(scopes))
    metadata = metadata or {}
    values = {s: variant_label(s.variant or s.policy, language, metadata=metadata.get(s))
              if s.variant or s.policy else "" for s in scopes}
    dimensions = {}
    for key in ("seed", "condition", "scenario"):
        unique = {getattr(s, key) for s in scopes}
        dimensions[key] = len(unique) > 1 or (not compact and key != "scenario")
    if compact and any(dimensions.values()) and len(set(values.values())) == 1:
        values = dict.fromkeys(scopes, "")
    names = {}
    for s in scopes:
        parts = [values[s]]
        parts.extend(dimension_label(k, getattr(s, k), language) for k, show in dimensions.items()
                     if show and getattr(s, k) is not None)
        fallback = ("Run " if language.startswith("en") else "Ejecución ") + (s.execution or s.source)[:8]
        names[s] = " · ".join(filter(None, parts)) or s.scenario or fallback
    if len(set(names.values())) == len(names):
        return names
    # Execution IDs and source digests distinguish repeated runs. A stable
    # ordinal protects the case of genuinely identical displayed dimensions.
    ids = {s: s.execution or s.variant or s.source for s in scopes}
    if len(set(ids.values())) < len(ids):
        ids = {s: f"{s.source[:8]}·{i}" for i, s in enumerate(sorted(scopes, key=repr), 1)}
    return distinguish(names, ids.__getitem__)


def common_scope(scopes, language="es", *, metadata=None):
    """Only show shared dimensions once. A single execution has its own heading."""
    if len(scopes) < 2:
        return ""
    metadata = metadata or {}
    variants = {variant_label(s.variant or s.policy, language, metadata=metadata.get(s))
                if s.variant or s.policy else "" for s in scopes}
    parts = [next(iter(variants))] if len(variants) == 1 else []
    for key in ("seed", "condition"):
        unique = {getattr(s, key) for s in scopes}
        if len(unique) == 1 and None not in unique:
            parts.append(dimension_label(key, next(iter(unique)), language))
    return " · ".join(filter(None, parts))


def scope_label(scope, language="es", *, metadata=None):
    return scope_labels((scope,), language, metadata=metadata)[scope]
