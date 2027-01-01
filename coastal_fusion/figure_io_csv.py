"""Long-form CSV of scientific samples, including hidden lines and missing values."""
import csv
import json

from .figure_io_recipe import SUPPORT


_SCOPE = ("source", "scenario", "condition", "seed", "variant", "policy", "execution", "baseline", "direction")
_MAP = ("x", "y", "vx", "vy", "state", "segment", "sensor", "observation", "receipt", "name", "id",
        "origin_latitude", "origin_longitude", "origin_height", "azimuth_rad", "range_m", "heading_deg",
        "fov_deg", "drawn")
_FIELDS = (
    "panel", "row", "metric", "weighting", "series_id", "label", "kind", "attribute", "entity_kind",
    "entity", "time_s", "interval_start_s", "interval_end_s", "value", "unit", "low", "high",
    "missing", "n", "potential", "visible", "highlighted", "in_window", "reference", "detail",
    *_SCOPE, "c_m", "p", "alpha", "selected", "present", "eligible", "contributors",
    "missing_attribute", "absent", "excluded", "unmatched", "absent_ids", "missing_ids", "excluded_ids",
    "unmatched_ids", "contributor_ids", "report_id", "track", "public_tracks", "status", *_MAP, "extra_json",
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _scope(scope):
    return {k: getattr(scope, k) for k in _SCOPE} if scope else {}


def _view(tile, t):
    return int(tile.window[0] <= t <= tile.window[1])


def scene_rows(tile, data):
    """The map reader marks decimated positions separately from the evidence."""
    context = _scope(tile.map.scope)
    for row in data.rows:
        source = dict(row)
        values = {k: source.pop(k) for k in (*_MAP, "unit", "kind", "entity") if k in source}
        stamp = source.pop("time", None)
        yield dict(context, row="map", metric="map", time_s=stamp, **values,
                   extra_json=_json(source) if source else "")


def _support_rows(tile, data):
    for stamp, populations in zip(data.population_times, data.populations, strict=True):
        for p in populations:
            yield dict(_scope(p.scope), row="population", kind=p.kind, time_s=stamp, in_window=_view(tile, stamp),
                       attribute=p.attribute, detail=p.reason, selected=p.selected, present=p.present,
                       eligible=p.eligible, contributors=p.contributors, missing_attribute=p.missing,
                       absent=p.absent, excluded=p.excluded, unmatched=p.unmatched,
                       absent_ids=_json(p.absent_ids), missing_ids=_json(p.missing_ids),
                       excluded_ids=_json(p.excluded_ids), unmatched_ids=_json(p.unmatched_ids),
                       contributor_ids=_json(p.contributor_ids))


def _event_rows(tile, data):
    for e in data.events:
        end = json.loads(e.detail).get("end_s") if e.status == "scheduled" else None
        inside = (_view(tile, e.time) if end is None else
                  int(e.time <= tile.window[1] and end >= tile.window[0]))
        yield dict(_scope(e.scope), row="event", time_s=e.time, unit="s", entity=e.lane,
                   kind=e.kind, label=e.label, detail=e.detail, report_id=e.report_id, track=e.track,
                   status=e.status, public_tracks=_json(e.public_tracks), in_window=inside,
                   interval_start_s=e.time if end is not None else None, interval_end_s=end,
                   visible=int(e.kind not in tile.panel.hidden), highlighted=int(e.kind in tile.panel.highlighted))


def _samples(tile, data):
    panel = tile.panel
    originals = dict(data.originals)
    for index, s in enumerate(data.series, 1):
        visible = s.key not in panel.hidden
        if s.kind in {"band", "ci"}:
            visible &= panel.style.bands
        if s.kind == "individual" and panel.context_only:
            visible &= s.key in panel.highlighted
        base = dict(_scope(s.scope), series_id=index, label=s.label, kind=s.kind, attribute=s.attribute,
                    unit=s.unit, visible=int(visible), highlighted=int(s.key in panel.highlighted),
                    reference=int(s.reference))
        if s.entity:
            base.update(entity_kind=s.entity.kind, entity=s.entity.identifier)
        params = s.parameters or originals.get(s.scope)
        if params:
            base.update(c_m=params.c, p=params.p, alpha=params.alpha)
        if s.interval:
            # One reduction over the entire interval, not two observed publications.
            base.update(row="interval", interval_start_s=s.x[0], interval_end_s=s.x[-1],
                        in_window=int(s.x[0] <= tile.window[1] and s.x[-1] >= tile.window[0]))
        elif s.key.startswith("history|"):
            base.update(row="reconstruction")
        elif s.kind == "individual" or (s.kind == "count" and not s.key.endswith("|count")):
            # The reader marks both observed counts and the derived n with
            # kind=count. Only the statistical reduction appends |count.
            base.update(row="sample")
        else:
            base.update(row="statistic")
        for i, t in enumerate(s.x):
            if s.interval and i:
                break
            result = base.copy()
            if not s.interval:
                result.update(time_s=t, in_window=_view(tile, t))
            detail = s.details[i] if s.details else ""
            support = SUPPORT.search(detail)
            if support:
                result.update(n=support[1], potential=support[2])
            value = s.y[i]
            low, high = (s.low[i] if s.low else None), (s.high[i] if s.high else None)
            missing = value is None or bool(s.low and (low is None or high is None))
            if value is None and i+1 < len(s.x) and s.x[i+1] == t and s.y[i+1] is not None and not detail:
                result["row"] = "gap"
            yield dict(result, value=value, low=low, high=high, detail=detail, missing=int(missing))


def experiment_rows(tile, data):
    from .campaign_view import limits, number, question
    spec, view = question(tile)
    groups = {r["group"]:r for r in data.rows}
    for kind, rows in (("aggregate", data.rows), ("observation", data.samples), ("excluded", data.result.excluded)):
        for row in rows:
            record = groups.get(row.get("group"), {})
            stamp = record.get("time")
            value = number(row, view) if kind == "aggregate" else row.get("value")
            low, high = limits(row, view) if kind == "aggregate" else (None,None)
            yield dict(row=kind, kind=spec.mode, metric=record.get("metric", row.get("metric")),
                       weighting=spec.weighting, time_s=stamp, in_window=int(stamp is None or _view(tile,stamp)),
                       unit=(data.unit if kind=="aggregate" and view.family not in ("table","share")
                             else record.get("unit")), value=value, low=low, high=high,
                       series_id=row.get("group"), label=record.get("interval"),
                       c_m=record.get("c"), p=record.get("p"), alpha=record.get("alpha"),
                       n=row.get("n",row.get("samples")), potential=row.get("potential"),
                       missing=row.get("missing", int(value is None)), entity=row.get("object",record.get("object")),
                       baseline=spec.baseline, direction="variant-reference" if spec.baseline else "",
                       highlighted=int(row.get("seed") in view.highlights),
                       **{k: row.get(k,record.get(k)) for k in _SCOPE[:-2]},
                       selected=row.get("selected"), eligible=row.get("eligible"),
                       detail=data.method+" · "+(view.statistic if kind=="aggregate" else kind),
                       extra_json=json.dumps(row,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")))


def _rows(tile, data):
    if tile.experiment:
        yield from experiment_rows(tile, data)
        return
    if tile.map is not None:
        yield from scene_rows(tile, data)
        return
    yield from _samples(tile, data)
    yield from _event_rows(tile, data)
    yield from _support_rows(tile, data)


def write_csv(path, prepared, control):
    total = 0
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=_FIELDS, lineterminator="\r\n")
        writer.writeheader()
        for i, (tile, data) in enumerate(zip(prepared.figure.tiles, prepared.data, strict=True), 1):
            for row in _rows(tile, data):
                if total % 256 == 0:
                    control.checkpoint(total, stage="csv")
                row["panel"] = i
                if tile.map is None and not tile.experiment:
                    row["metric"] = tile.panel.query.metric
                    row["weighting"] = tile.panel.query.weighting
                writer.writerow(row)
                total += 1
    control.checkpoint(total, total, "csv")
    return total
