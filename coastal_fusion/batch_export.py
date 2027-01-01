"""Export the saved one-second variant series without replaying the capture."""

import csv
from contextlib import closing
from hashlib import file_digest, sha256
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3


GOSPA_FIELDS = ("gospa", "localisation", "missed", "false")
AOI_COLUMNS = {
    "position": "position_aoi",
    "radar_position": "radar_position_aoi",
    "ais_position": "ais_position_aoi",
    "ais_identity": "identity_aoi",
    "eoir_classification": "classification_aoi",
}
SERIES_FIELDS = (
    "scenario", "condition", "seed", "variant", "policy", "group_wait_s", "cycle_s", "phase_s",
    "time_s", "publication", "reference", "confirmed_tracks", *GOSPA_FIELDS,
    *(field for name in AOI_COLUMNS for field in (f"aoi_{name}_s", f"availability_{name}")),
    "truth_ids", "track_matches",
)


def variant_sort_key(policy, cycle_period, identifier):
    """Order consolidated results as Analysis presents the temporal variants."""
    return {"immediate": 0, "available": 1, "reference": 2}[policy], cycle_period or 0, identifier


def _encoded_csv(rows):
    buffer = StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _stored_series(recording, run, continuity):
    """Keep SQL NULLs, booleans and valid empty sets distinct in the CSV."""
    query = """
        SELECT e.time,e.publication,e.reference_present,e.metrics,e.aoi,e.availability,r.truth
        FROM variant_evaluations e LEFT JOIN campaign_reference r ON r.time=e.time
        WHERE e.variant_id=? ORDER BY e.time
    """
    with closing(sqlite3.connect(Path(recording).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        variants = sorted(run["variants"], key=lambda row: variant_sort_key(
            row["policy"], row["cycle_period"], row["id"]))
        for variant in variants:
            identifier = variant["id"]
            detail = continuity[identifier]
            config = variant["configuration"]
            expected_grid = range(int(run["capture"]["effective_stop"]) + 1)
            series = db.execute(query, (identifier,))
            for expected, row in zip(expected_grid, series, strict=True):
                time, publication, reference, metrics, aoi, availability, truth = row
                if time != expected:
                    raise ValueError(f"{identifier} has an unexpected series instant {time:g} s (expected {expected}).")
                metrics = json.loads(metrics) if metrics is not None else {}
                aoi = json.loads(aoi)
                availability = json.loads(availability)
                truth_ids = sorted(point["truth_id"] for point in json.loads(truth)) if truth is not None else None
                if reference != (truth_ids is not None) or (publication and reference and time not in detail):
                    raise ValueError(f"{identifier} is missing matching continuity data at {time:g} s.")
                yield (
                    run["scenario"], run["condition"], run["seed"], identifier, variant["policy"],
                    variant["group_wait"], variant["cycle_period"],
                    config["fusion_start"] if variant["policy"] == "reference" else None,
                    time, publication, reference, availability["confirmed_tracks"],
                    *(metrics.get(field) for field in GOSPA_FIELDS),
                    *(value for field in AOI_COLUMNS.values() for value in
                      (aoi[field], None if availability[field] is None else int(availability[field]))),
                    None if truth_ids is None else json.dumps(truth_ids, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(detail[time], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    if publication and reference else None,
                )


class BatchSeries:
    """Append and read back one seed at a time before discarding its SQLite."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = 0
        header = _encoded_csv((SERIES_FIELDS,))
        self._digest = sha256(header)
        with self.path.open("xb") as stream:
            stream.write(header)

    def append(self, recording, run, continuity):
        rows = list(_stored_series(recording, run, continuity))
        payload = _encoded_csv(rows)
        digest = sha256(payload).hexdigest()
        with self.path.open("r+b") as stream:
            stream.seek(0, os.SEEK_END)
            start = stream.tell()
            try:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(start)
                if sha256(stream.read()).hexdigest() != digest:
                    raise OSError("The series CSV differs from the exported SQLite rows.")
            except BaseException:
                stream.truncate(start)
                raise
        self.rows += len(rows)
        self._digest.update(payload)
        return {"rows": len(rows), "sha256": digest, "verified": True}

    def summary(self):
        return {"path": self.path.name, "rows": self.rows, "sha256": self._digest.hexdigest(), "verified": True}

    def verify(self):
        with self.path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != self._digest.hexdigest():
                raise OSError("The batch series failed its final integrity check.")
