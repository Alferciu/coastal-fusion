"""Reproducible multi-seed test data for the CLI and desktop batch analysis."""

import csv
from hashlib import file_digest
import json
from pathlib import Path

from coastal_fusion import __version__


_ATTRIBUTES = ("position", "radar_position", "ais_position", "ais_identity", "eoir_classification")
_FIELDS = ("scenario", "condition", "seed", "variant", "policy", "group_wait_s", "cycle_s", "phase_s",
           "time_s", "publication", "reference", "confirmed_tracks", "gospa", "localisation", "missed", "false",
           *(name for attribute in _ATTRIBUTES for name in (f"aoi_{attribute}_s", f"availability_{attribute}")),
           "truth_ids", "track_matches")


def write_example_batch(folder, *, include_immediate=False):
    """Write known paired differences, an unmatched AoI support, and data gaps."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    series, summary_path = folder / "series.csv", folder / "campaign-summary.json"
    variants = [
        dict(id="available-0.52", policy="available", group_wait=.52, cycle_period=None),
        *(dict(id=f"cycles-{cycle}", policy="reference", group_wait=None, cycle_period=cycle)
          for cycle in (1, 2, 5, 10)),
    ]
    if include_immediate:
        variants.append(dict(id="immediate", policy="immediate", group_wait=None, cycle_period=None))
    for variant in variants:
        variant.update(status="completed", gospa={"p": 2, "c": 100, "alpha": 2})
    summary = dict(coastal_fusion=__version__, gospa={"p": 2, "c_m": 100, "alpha": 2},
                   cycle_phase_s=0, publication_period_s=1, runs=[])
    row_count = 0
    with series.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=_FIELDS)
        writer.writeheader()
        for condition, offset in (("baseline", 0), ("radar-noise-x1.5", 14)):
            parameters = dict(id=condition, control="radar_noise_scale" if offset else None,
                              factor=1.5 if offset else 1, sensors=[
                                  dict(kind="radar", name="Radar sintético", bearing_std_deg=1,
                                       range_std_m=15 if offset else 10, delay=.2,
                                       delay_jitter=.05, channel_loss_probability=.1),
                              ])
            for index in range(3):
                context = dict(scenario="Prueba de estadísticas", condition=condition, seed=6017 + index)
                summary["runs"].append(dict(context, status="completed", variants=variants,
                                            condition_parameters=parameters))
                for variant in variants:
                    cycle = variant["cycle_period"]
                    immediate = variant["policy"] == "immediate"
                    if immediate:
                        difference = -2 - index
                    else:
                        difference = cycle / 2 + index * 1.5 + offset / 14 if cycle else 0
                    for stamp in range(5):
                        publication = (index, cycle, stamp) != (2, 2, 3)
                        reference = stamp != 4
                        cost = 10 * (stamp + 1) + index + offset + difference if publication and reference else None
                        age = ({1: 2 + index, 2: 9 + index} if cycle is None
                               else {1: 4 + index, 3: 50 + index}).get(stamp) if publication else None
                        assigned = ({}
                                    if stamp == 1
                                    else {"boat": "TR002" if cycle and stamp == 3 else "TR001"})
                        metrics = dict(gospa=cost, localisation=cost ** 2 if cost is not None else None,
                                       missed=0 if cost is not None else None, false=0 if cost is not None else None)
                        ages = {name: value for attribute in _ATTRIBUTES for name, value in (
                            (f"aoi_{attribute}_s", age),
                            (f"availability_{attribute}", int(age is not None) if publication else None),
                        )}
                        writer.writerow(dict(context, variant=variant["id"], policy=variant["policy"],
                                             group_wait_s=variant["group_wait"], cycle_s=cycle,
                                             phase_s=0 if cycle else None, time_s=stamp,
                                             publication=int(publication), reference=int(reference),
                                             confirmed_tracks=int(stamp != 1) if publication else None,
                                             truth_ids='["boat"]' if reference else None,
                                             track_matches=json.dumps(assigned) if publication and reference else None,
                                             **metrics, **ages))
                        row_count += 1
    with series.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    summary["series"] = dict(path=series.name, rows=row_count, sha256=digest, verified=True)
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return series, summary_path
