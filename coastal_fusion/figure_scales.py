"""Physical and semantic constraints for linked publication axes."""
from collections import defaultdict
from dataclasses import replace
from math import fsum

import numpy as np

from .study_drawing import Samples


def visible_samples(tile, data, control, stage):
    """Use the same bounds, missing pairs and visibility rules for linked and individual axes."""
    panel, grids = tile.panel, {}
    for i, series in enumerate(data.series):
        if control and i % 128 == 0:
            control.checkpoint(stage=stage)
        if series.key in panel.hidden or (series.kind in ("band", "ci") and not panel.style.bands):
            continue
        if panel.context_only and series.kind == "individual" and series.key not in panel.highlighted:
            continue
        if id(series.x) not in grids:
            grids[id(series.x)] = np.asarray(series.x, dtype=float)
        yield Samples(series, grids[id(series.x)], i)


def _quantity(metric):
    if metric.startswith("aoi_"):
        return "aoi"
    for prefix in ("availability", "contributors"):
        if metric.startswith(prefix+"_"):
            return prefix
    if metric in ("sensitivity", "subset"):
        return "gospa"
    if metric in ("localisation", "missed", "false", "cost", "attribution",
                  "attribution_localisation", "attribution_missed"):
        return "cost"
    return metric


def signature(tile, data):
    """Match measured quantities, not just equal dimensions or user-written labels."""
    q = tile.panel.query
    if tile.map or q.metric in ("events", "schedule") or data.events:
        return None
    unit = data.unit or (data.series[0].unit if data.series else "")
    if not unit:
        return None
    display = tile.panel.style.age_unit if unit == "s" else tile.percentage if unit == "fraction" else None
    horizontal = False
    quantity = frozenset((_quantity(q.metric),))
    relative = False
    difference = bool(q.baseline)
    if tile.experiment:
        from .campaign_view import decode
        spec, view = decode(tile.experiment)
        if view.family == "table":
            return None
        horizontal = view.horizontal
        difference, relative = bool(spec.baseline), spec.relative
        quantity = frozenset(map(_quantity, spec.metrics))
        if view.family == "share":
            quantity = "component_fraction"
        if view.statistic in ("n", "n_seeds"):
            quantity = view.statistic
    return quantity, unit, display, horizontal, difference, relative


def group_scales(figure, data, selected=None):
    """Group all like quantities or just peers of the active chart. Do not retain orphan links."""
    keys = [signature(t, d) for t, d in zip(figure.tiles, data, strict=True)]
    groups = defaultdict(list)
    for i, key in enumerate(keys):
        if key is not None and (selected is None or key == keys[selected]):
            groups[key].append(i)
    tiles = list(figure.tiles)
    reserved = {tile.y_group for key, tile in zip(keys, tiles) if key not in groups}
    serial = 0
    for indices in groups.values():
        group = ""
        if len(indices) > 1:
            serial += 1
            while f"Y{serial}" in reserved:
                serial += 1
            group = f"Y{serial}"
        for i in indices:
            tiles[i] = replace(tiles[i], y_group=group)
    return replace(figure, tiles=tuple(tiles))


def _components(lanes, horizontal):
    """Connected components of aligned rows/columns and their physical scale links."""
    neighbors = defaultdict(list)
    tags = defaultdict(list)
    for i, lane in enumerate(lanes):
        for panel in lane:
            t = panel.tile
            if t.x_group and horizontal:
                tags[i].append(("X", t.x_group))
            if t.y_group and bool(getattr(panel, "h", False)) == horizontal:
                tags[i].append(("Y", t.y_group))
        for tag in tags[i]:
            neighbors[tag].append(i)
    remaining = set(tags)
    while remaining:
        stack = [remaining.pop()]
        component = []
        while stack:
            i = stack.pop()
            component.append(i)
            for tag in tags[i]:
                for j in neighbors.pop(tag, ()):
                    if j in remaining:
                        remaining.remove(j)
                        stack.append(j)
        if len(component) > 1:
            yield component


def match_lengths(rows, columns, flow):
    """Use post-decoration extents. A shared legend must not change units per mm."""
    for indices in _components(columns, True):
        size = min(columns[i][0].inner.width() for i in indices)
        for i in indices:
            for a in columns[i]:
                gap = (a.inner.width() - size) / 2
                a.inner.adjust(gap, 0, -gap, 0)

    changes = {}
    for indices in _components(rows, False):
        sizes = [rows[i][0].inner.height() for i in indices]
        # With free rows, give each row its own decoration allowance. Keep
        # explicit row weights and externally positioned maps in place.
        if flow and not any(a.legend.rows and a.legend.side == "right" for i in indices for a in rows[i]):
            height = fsum(sizes)/len(indices)
            for i, size in zip(indices, sizes):
                changes[i] = height-size
        else:
            height = min(sizes)
            for i in indices:
                for a in rows[i]:
                    gap = (a.inner.height() - height) / 2
                    a.inner.adjust(0, gap, 0, -gap)
    if changes:
        dy = 0.
        for i, row in enumerate(rows):
            increment = changes.get(i, 0.)
            for panel in row:
                panel.outer.adjust(0, dy, 0, dy+increment)
                panel.inner.adjust(0, dy, 0, dy+increment)
            dy += increment
