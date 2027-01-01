"""Event lanes over the original logical clock. No wall-time substitutions."""
from dataclasses import replace
import json
import math

from .analysis_contracts import Entity, Query
from .analysis_queries import recorded_incorporations
from .study_models import Event, PanelData, ReportClock
from .study_names import scope_labels, variant_metadata

EVENTS = {
    "observation": ("Observación", "Observation"),
    "reception": ("Recepción", "Reception"),
    "incorporation": ("Incorporación", "Incorporation"),
    "rejection": ("Rechazo", "Rejection"),
    "duplicate": ("Duplicado", "Duplicate"),
    "publication": ("Publicación", "Publication"),
    "creation": ("Alta", "Creation"),
    "confirmation": ("Confirmación", "Confirmation"),
    "first_confirmation": ("Primera publicación confirmada", "First confirmed publication"),
    "transition": ("Cambio de estado publicado", "Published state change"),
    "expiry": ("Caducidad", "Expiry"),
    "other": ("Otros eventos", "Other events"),
}
LIFE = ("creation", "confirmation", "first_confirmation", "transition", "expiry")
REPORT_KINDS = ("observation", "reception", "incorporation", "rejection", "duplicate", "creation")


def report_events(record):
    """Preserve each stored timestamp, including ties and genuine zeroes."""
    for kind, field in (("observation", "observed_at"), ("reception", "received_at")):
        if record.get(field) is not None:
            yield kind, record[field]
    status = record["status"]
    if status == "incorporated" and record.get("incorporated_at") is not None:
        yield "incorporation", record["incorporated_at"]
        if record.get("association") == "new_candidate":
            yield "creation", record["incorporated_at"]
    elif record.get("decision_at") is not None:
        if status.startswith("duplicate"):
            kind = "duplicate"
        elif status.startswith(("rejected", "invalid")):
            kind = "rejection"
        else:
            kind = "other"
        yield kind, record["decision_at"]


def _clock(record, scope, labels, query):
    """Keep the original report clock even when the visible query cuts a decision."""
    events = dict(report_events(record))
    decision = next((kind for kind in ("incorporation", "rejection", "duplicate", "other")
                     if kind in events), "")
    return ReportClock(scope, labels, events.get("observation"), events.get("reception"),
                       decision, events.get(decision), record.get("track_number") or "",
                       start=query.start, end=query.end)


def _attests(frame, number, report_id):
    """Some archives lack lineage, and a published track can have a bounded history."""
    for track in frame["tracks"]:
        if track["number"] == number:
            ids = track.get("report_ids")
            return isinstance(ids, (list, tuple)) and report_id in ids
    return False


def report_statuses(data: PanelData, t: float, language: str):
    """Only for a single verified report, independent of graphical visibility.

    Pending requires a receipt and a later recorded decision. Publication
    requires the report ID in the attributed track's published history.
    """
    if not data.report_id or t is None or not math.isfinite(t):
        return ()
    en = language.startswith("en")
    statuses = []
    for row in data.reports:
        if (row.start is not None and t < row.start) or (row.end is not None and t > row.end):
            continue
        if row.decided is not None and row.decided <= t:
            if row.decision == "incorporation":
                if row.published is not None and row.published <= t:
                    state = ("Incorporado y publicado", "Incorporated and published")
                else:
                    state = ("Incorporado", "Incorporated")
            elif row.decision == "rejection":
                state = ("Rechazado", "Rejected")
            elif row.decision == "duplicate":
                state = ("Duplicado", "Duplicate")
            else:
                state = ("Otra decisión", "Other decision")
        elif row.received is not None and row.received <= t:
            if row.decided is not None and row.decided > t:
                state = ("Pendiente", "Pending")
            else:
                state = ("Recibido", "Received")
        elif row.observed is not None and row.observed <= t:
            state = ("Observado", "Observed")
        else:
            state = ("Sin evento previo", "No prior event")
        statuses.append((row.lane_labels[en], state[en]))
    return tuple(statuses)


def timeline(sources, spec, language, control):
    en = language.startswith("en")

    def tr(es, eng):
        return eng if en else es

    query = Query(spec.scopes, spec.start, spec.end)
    wanted = set(spec.event_kinds or EVENTS)
    result = []
    notes = []
    selected = [s for source in sources for s in source.info.scopes
                if spec.scopes is None or s in spec.scopes]
    if not selected:
        issue = ("Elige ejecuciones.", "Select runs.")
        return PanelData(note=issue[en], notes=issue)
    metadata = variant_metadata(sources)
    es_names = scope_labels(selected, "es", compact=True, metadata=metadata)
    en_names = scope_labels(selected, "en", compact=True, metadata=metadata)
    lanes = {s: (es_names[s], en_names[s]) for s in selected}
    details = {s: repr(s) for s in selected}
    term = spec.report.strip().casefold()
    report_id, clocks, ambiguous = "", {}, False

    lifecycle = not term and wanted.issubset(LIFE)
    members, bounds = {}, {}

    def record_presence(scope, number, t):
        key = scope, number
        lo, hi = bounds.get(key, (t, t))
        bounds[key] = min(lo, t), max(hi, t)

    def add(scope, t, kind, detail, detail_labels=(), *, member="", before="", after="", **evidence):
        if kind not in wanted or t is None or not query.accepts(scope, t):
            return
        if not math.isfinite(t):
            raise ValueError(tr("Tiempo de evento no válido.", "Invalid event time."))
        result.append(Event(t, lanes[scope][en], EVENTS[kind][en], kind, detail, detail_labels,
                            lane_labels=lanes[scope], scope=scope, **evidence))
        if lifecycle:
            track = member or evidence.get("track", "")
            members[id(result[-1])] = (track, before, after)
            if track:
                record_presence(scope, track, t)

    for source in sources:
        available = {s.execution: s for s in source.info.scopes if s in lanes}
        if not available:
            continue
        reader = getattr(source, "reader", None)
        if reader is None:
            notes.append(("El lote conserva publicaciones. Abre la grabación para consultar informes y estados.",
                            "The batch retains publications. Open the recording for reports and states."))
            if "publication" in wanted:
                subset = frozenset(s for s in source.info.scopes if s in lanes)
                for row in source.publications(Query(subset, spec.start, spec.end), control=control):
                    if row.published:
                        add(row.scope, row.time, "publication", details[row.scope])
            continue
        single = len(source.info.scopes) == 1

        def scope_of(record):
            execution = record.get("execution_id")
            if execution is None and single:
                return source.info.scopes[0]
            return available.get(execution)

        def accepts(scope, number):
            return scope is not None and (spec.tracks is None or
                                          (number and Entity(scope, "track", number) in spec.tracks))

        if term or wanted.intersection((*REPORT_KINDS, "other")):
            names = reader.source_names()
            for i, (payload,) in enumerate(reader.connection.execute("SELECT data FROM reports ORDER BY id")):
                if not i % 128:
                    control.checkpoint(i, stage="reports")
                rec = json.loads(payload)
                scope = scope_of(rec)
                sensor = rec.get("source_id")
                track = rec.get("track_number")
                if not accepts(scope, track) or (spec.sensors is not None and
                        (not sensor or Entity(scope, "sensor", sensor) not in spec.sensors)):
                    continue
                rid = rec.get("report_id") or ""
                if term and term not in rid.casefold():
                    continue
                if term and not ambiguous:
                    if scope in clocks or (report_id and rid != report_id):
                        ambiguous = True
                    else:
                        report_id = rid
                        clocks[scope] = _clock(rec, scope, lanes[scope], query)
                detail = " · ".join(str(x) for x in (rid, names.get(sensor, sensor), track, rec.get("kind"),
                                   rec.get("status"), rec.get("association"), rec.get("reason")) if x)
                for kind, t in report_events(rec):
                    add(scope, t, kind, detail, report_id=rid, track=track or "",
                        status=rec["status"], after="candidate")
        # Reports (possibly filtered) have their own clock. Publication ticks
        # are global and never imply incorporation of a particular report.
        if not term:
            explicit = set()
            if wanted.intersection(("expiry", "other", "confirmation", "transition", "rejection", "duplicate")):
                types = {"track_expired": "expiry", "track_confirmed": "confirmation",
                         "duplicate_report_received": "duplicate", "rejected_message": "rejection",
                         "track_lost": "transition"}
                for i, (t, raw) in enumerate(reader.connection.execute("SELECT time,data FROM events ORDER BY id")):
                    if not i % 128:
                        control.checkpoint(i, stage="events")
                    record = json.loads(raw)
                    scope = scope_of(record)
                    number = record.get("track_number")
                    code = record.get("kind", "")
                    sensor = record.get("source_id")
                    if sensor and spec.sensors is not None and (scope is None or
                            Entity(scope, "sensor", sensor) not in spec.sensors):
                        continue
                    if accepts(scope, number):
                        if lifecycle and code == "track_lost":
                            # Internal loss is not a change of *published* state.
                            continue
                        if code == "track_confirmed":
                            explicit.add((scope, number))
                        add(scope, t, types.get(code, "other"), " · ".join(str(item) for item in (
                            number, code, sensor, record.get("reason"), record.get("closure")) if item),
                            member=number, after={"track_confirmed": "confirmed",
                                                  "track_expired": "expired"}.get(code, ""))
            if "confirmation" in wanted and single:
                scope = source.info.scopes[0]
                seen = {number for lane, number in explicit if lane == scope}
                for hit in recorded_incorporations(reader):
                    if hit.confirmed and hit.number not in seen and accepts(scope, hit.number):
                        seen.add(hit.number)
                        detail = (hit.number + " · reconstruida por incorporaciones",
                                  hit.number + " · reconstructed from incorporations")
                        add(scope, hit.time, "confirmation", detail[en], detail, member=hit.number, after="confirmed")
            elif "confirmation" in wanted:
                notes.append(("Con varias ejecuciones solo se muestran confirmaciones explícitas.",
                                "Only explicit confirmations are shown for multiple runs."))
        changes = lifecycle or (not term and bool(wanted.intersection(("transition", "first_confirmation"))))
        if "publication" in wanted or changes:
            previous, confirmed = {}, set()
            # Start at the first stored row for history, never at the left
            # viewport edge: an existing track must not look newly confirmed.
            for i, frame in enumerate(reader.iter_publications()):
                if not i % 128:
                    control.checkpoint(i, stage="publications")
                scope = scope_of(frame)
                t = frame["time"]
                if not scope or (spec.end is not None and t > spec.end):
                    continue
                # The grid is global. A coincident tick or even the same track
                # number is insufficient evidence of this report's publication.
                clock = clocks.get(scope)
                tracks = ()
                if (not ambiguous and clock and clock.track and clock.decision == "incorporation"
                        and t >= clock.decided and _attests(frame, clock.track, report_id)):
                    tracks = (clock.track,)
                    if clock.published is None or t < clock.published:
                        clocks[scope] = replace(clock, published=t)
                add(scope, t, "publication", details[scope], public_tracks=tracks,
                    report_id=report_id if tracks else "")
                if not changes:
                    continue
                current = {}
                for track in frame["tracks"]:
                    number, status = track["number"], track["status"]
                    if not accepts(scope, number):
                        continue
                    key = (scope, number)
                    current[number] = status
                    if lifecycle and query.accepts(scope, t):
                        # Last evidenced publication, never the window boundary.
                        record_presence(scope, number, t)
                    if track["confirmed"] and key not in confirmed:
                        confirmed.add(key)
                        add(scope, t, "first_confirmation", number, member=number, after=status)
                    old = previous.get(scope, {}).get(number)
                    if old is not None and old != status:
                        add(scope, t, "transition", f"{number} · {old} → {status}",
                            member=number, before=old, after=status)
                previous[scope] = current
        source.check_revision()
    control.checkpoint(stage="events")
    if not result:
        notes.append(("Sin eventos en esta selección.", "No events in this selection."))
    labels = ["Reloj lógico · publicaciones globales", "Logical time · global publications"]
    if "confirmation" in wanted and not term:
        labels[0] += " · confirmación reconstruida si hay historial"
        labels[1] += " · confirmation reconstructed where supported"
    if ambiguous:
        # A later scope can reveal an ambiguous search. Do not retain any
        # publication attestations collected before that became apparent.
        report_id, clocks = "", {}
        result = [replace(e, public_tracks=(), report_id="") if e.public_tracks else e for e in result]
        notes.append(("Coincidencias múltiples. Filtra por un informe único para comparar estados.",
                      "Multiple matches. Filter by one report to compare states."))
    if term:
        text = report_id or spec.report.strip()
        if len(text) > 16:
            text = "…" + text[-10:]
        labels = [label + " · " + text for label in labels]
    messages = tuple(" ".join(pair[i] for pair in dict.fromkeys(notes)) for i in (0, 1))
    result.sort(key=lambda e: e.time)
    return PanelData(events=tuple(result), description=labels[en],
                     life=tuple(members[id(e)] for e in result) if lifecycle else (),
                     lifetimes=tuple((s, n, a, b) for (s, n), (a, b) in bounds.items() if b > a),
                     note=messages[en], unit="s", descriptions=tuple(labels), notes=messages,
                     report_id=report_id, reports=tuple(clocks.values()))
