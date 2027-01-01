"""Check seed-level pairing/uncertainty without re-running tracking."""

import csv
from concurrent.futures import CancelledError
import json
import math
from pathlib import Path
from statistics import stdev

import pytest

from coastal_fusion.analysis_contracts import WorkControl
from coastal_fusion.batch_statistics import _publish_export, _registered_metadata, _series_groups, analyze_batch, export_batch
from tests.batch_statistics_factory import write_example_batch


def _row(rows, **keys):
    found = [row for row in rows if all(row[k] == v for k, v in keys.items())]
    assert len(found) == 1
    return found[0]


def test_progress_preserves_exact_statistics_and_distinguishes_empty_from_absent(tmp_path):
    series, summary = write_example_batch(tmp_path / "input", include_immediate=True)
    metadata = json.loads(summary.read_text(encoding="utf-8"))
    updates = []
    analysis = analyze_batch(series, summary, control=WorkControl(lambda *items: updates.append(items)))
    assert analysis == analyze_batch(series, summary)
    for stage in ("hash", "read", "statistics", "paired"):
        done, total = [(a, b) for a, b, step in updates if step == stage][-1]
        assert done == total > 0
    assert (metadata["series"]["rows"], metadata["series"]["rows"], "read") in updates
    _, period, runs, _ = _registered_metadata(metadata)
    groups = dict((key, values) for key, _, values in _series_groups(series, runs, period, metadata["series"]["rows"]))
    data = groups[("Prueba de estadísticas", "baseline", 6019)]["cycles-2"]
    assert data[1].publication and data[1].confirmed == 0 and data[1].matches == {}
    assert not data[3].publication and data[3].confirmed is None and data[3].truth == ("boat",)
    assert data[4].publication and data[4].truth is None and data[4].matches is None


@pytest.mark.parametrize("stage", ["metadata", "hash", "read", "statistics", "paired"])
def test_analysis_cancels_inside_worker_without_publishing_partial_results(tmp_path, stage):
    paths = write_example_batch(tmp_path / "input")
    control = WorkControl(lambda done, total, name: control.cancel() if name == stage and total else None)
    with pytest.raises(CancelledError):
        analyze_batch(*paths, control=control)
    assert all(path.is_file() for path in paths)


def test_cannot_mix_revisions_when_source_changes_while_loading(tmp_path):
    series, summary = write_example_batch(tmp_path / "input")

    def change_file(done, total, stage):
        if stage == "read" and done == total:
            summary.write_bytes(summary.read_bytes() + b" ")

    with pytest.raises(ValueError, match="changed during analysis"):
        analyze_batch(series, summary, control=WorkControl(change_file))


def test_cancelling_render_discards_staged_tables(tmp_path):
    analysis = analyze_batch(*write_example_batch(tmp_path / "input"))
    control = WorkControl(lambda done, total, name: control.cancel() if name == "figures" else None)
    with pytest.raises(CancelledError):
        export_batch(analysis, tmp_path / "derived", control=control)
    assert list(tmp_path.iterdir()) == [tmp_path / "input"]


def test_paired_statistics_use_seed_as_unit_and_common_time_support(tmp_path):
    analysis = analyze_batch(*write_example_batch(tmp_path / "input"))
    assert len(analysis.conditions) == 2
    key = dict(condition="baseline", variant="cycles-1", metric="gospa")
    paired = _row(analysis.paired_rows, **key)
    differences = [.5, 2, 3.5]
    margin = 4.302652729696142 * stdev(differences) / math.sqrt(3)
    assert paired["direction"] == "cycles - available"
    assert paired["n_pairs"] == 3 and paired["mean_difference"] == 2
    assert paired["sample_std"] == 1.5
    assert (paired["ci95_low"], paired["ci95_high"]) == pytest.approx((2 - margin, 2 + margin))
    descriptive = _row(analysis.variant_rows, **key)
    assert descriptive["n_seeds"] == 3
    assert descriptive["mean"] == pytest.approx(28.)
    assert descriptive["sample_std"] == 2.5
    assert _row(analysis.variant_rows, condition="baseline", variant="cycles-1", metric="missed")["sample_std"] == 0
    assert descriptive["ci95_low"] < 28 < descriptive["ci95_high"]

    aoi = _row(analysis.paired_rows, condition="baseline", variant="cycles-1", metric="aoi_ais_position_s")
    assert aoi["mean_difference"] == 2 and aoi["n_pairs"] == 3
    seed_aoi = _row(analysis.paired_seed_rows, condition="baseline", seed=6017, variant="cycles-1",
                    metric="aoi_ais_position_s")
    assert seed_aoi["samples"] == 1 and seed_aoi["difference"] == 2
    availability = _row(analysis.seed_rows, condition="baseline", seed=6017, variant="available-0.52",
                        metric="availability_ais_position")
    assert availability["samples"] == 5 and availability["value"] == .4
    id_changes = _row(analysis.paired_seed_rows, condition="baseline", seed=6019,
                      variant="cycles-2", metric="id_changes")
    assert id_changes["samples"] == 3 and id_changes["difference"] == 0
    assert _row(analysis.seed_rows, condition="baseline", seed=6017, variant="available-0.52",
                metric="same_id_returns_after_gap")["value"] == 1
    assert _row(analysis.paired_rows, condition="radar-noise-x1.5", variant="cycles-1",
                metric="gospa")["mean_difference"] == 3


def test_single_seed_is_descriptive_and_zero_is_not_missing(tmp_path):
    series, path = write_example_batch(tmp_path / "input")
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["runs"] = metadata["runs"][:1]
    metadata.pop("series")
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with series.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        fields = reader.fieldnames
        rows = [row for row in reader if row["condition"] == "baseline" and row["seed"] == "6017"]
    with series.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    analysis = analyze_batch(series, path)
    assert all(row["sample_std"] is None and row["ci95_low"] is None and row["ci95_high"] is None for row in
               (*analysis.variant_rows, *analysis.paired_rows))
    omitted = _row(analysis.variant_rows, condition="baseline", variant="available-0.52", metric="missed")
    assert omitted["n_seeds"] == 1 and omitted["mean"] == 0


@pytest.mark.parametrize("language", ("es", "en"))
def test_batch_figure_language_is_independent_of_ui_and_preserves_original_data(tmp_path, language):
    from coastal_fusion.batch_plots import _figure_specs, _variant_label, _Labels

    analysis = analyze_batch(*write_example_batch(tmp_path / "input", include_immediate=True))
    for _, builders in _figure_specs(analysis, None, language=language):
        figures = [build() for _, build in builders]
        titles = [figure._suptitle.get_text().splitlines()[0] for figure in figures]
        assert titles == ([
            "Distribución de GOSPA total", "Componentes de GOSPA", "Diferencia pareada de GOSPA",
            "Antigüedad de la información (AoI)", "Disponibilidad de la información",
            "Evolución temporal de una ejecución",
        ] if language == "es" else [
            "Total GOSPA distribution", "GOSPA components", "Paired GOSPA difference",
            "Age of information (AoI)", "Information availability", "Time series for one run",
        ])
        for figure in figures:
            figure.clear()
    group = {"policy": "available", "group_wait_s": .52}
    assert _variant_label(_Labels(language), group) == ("Grupos 0,52 s" if language == "es" else "Groups 0.52 s")
    assert group["group_wait_s"] == .52


@pytest.mark.parametrize("include_immediate", (False, True))
def test_exports_compact_figures_and_tables_for_all_conditions(tmp_path, include_immediate):
    analysis = analyze_batch(*write_example_batch(tmp_path / "input", include_immediate=include_immediate))
    paths = export_batch(analysis, tmp_path / "results", time_window=(1, 3))
    expected_figures = {"gospa-distribucion", "gospa-costes", "gospa-pareado", "aoi-media",
                        "aoi-disponibilidad", "episodio-temporal"}
    assert len(paths) == 17
    for extension, signature in ((".pdf", b"%PDF"), (".png", b"\x89PNG")):
        assert {path.stem for path in paths if path.suffix == extension
                and path.read_bytes().startswith(signature)} == expected_figures
    with (tmp_path / "results" / "paired-summary.csv").open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == len(analysis.paired_rows)
    keys = dict(condition="baseline", variant="cycles-1", metric="gospa")
    assert float(_row(rows, **keys, baseline="available-0.52")["sample_std"]) == 1.5
    with (tmp_path / "results" / "by-variant.csv").open(newline="", encoding="utf-8-sig") as file:
        assert float(_row(list(csv.DictReader(file)), **keys)["sample_std"]) == 2.5
    for filename in ("by-seed.csv", "paired-by-seed.csv"):
        with (tmp_path / "results" / filename).open(newline="", encoding="utf-8-sig") as file:
            assert "sample_std" not in csv.DictReader(file).fieldnames
    if include_immediate:
        immediate_pairs = [row for row in rows if row["baseline"] == "immediate" and row["metric"] == "gospa"]
        assert len(immediate_pairs) == 10
        assert {row["direction"] for row in immediate_pairs} == {"wait - immediate"}
    metadata = json.loads((tmp_path / "results" / "method.json").read_text(encoding="utf-8"))
    assert metadata["gospa"] == {"p": 2, "c_m": 100, "alpha": 2}
    assert metadata["figure_language"] == "es"
    assert metadata["conditions"][1]["parameters"]["sensors"][0]["range_std_m"] == 15
    assert metadata["figures"][0]["temporal_example"] == {
        "seed": 6017, "condition": "baseline", "time_window_s": [1, 3],
    }
    with pytest.raises(FileExistsError):
        export_batch(analysis, tmp_path / "results")


def test_export_retries_a_transient_windows_rename_failure(tmp_path, monkeypatch):
    staging = tmp_path / "staging"
    staging.mkdir()
    (staging / "table.csv").write_bytes(b"mean\n1\n")
    destination = tmp_path / "figures"
    rename = Path.rename

    def blocked_once(path, target):
        assert path == staging and target == destination and not destination.exists()
        monkeypatch.setattr(Path, "rename", rename)
        error = PermissionError("Access is denied")
        error.winerror = 5
        raise error

    monkeypatch.setattr(Path, "rename", blocked_once)
    _publish_export(staging, destination)
    assert not staging.exists()
    assert (destination / "table.csv").read_bytes() == b"mean\n1\n"


def test_immediate_pairs_keep_waiting_contrasts_and_common_support(tmp_path):
    analysis = analyze_batch(*write_example_batch(tmp_path / "input", include_immediate=True))
    key = dict(condition="baseline", metric="gospa")
    immediate = _row(analysis.variant_rows, variant="immediate", **key)
    assert immediate["group_wait_s"] is immediate["cycle_s"] is immediate["phase_s"] is None
    expected = {
        ("cycles-1", "available-0.52"): (2, "cycles - available"),
        ("available-0.52", "immediate"): (3, "wait - immediate"),
        ("cycles-1", "immediate"): (5, "wait - immediate"),
    }
    for (variant, baseline), (difference, direction) in expected.items():
        row = _row(analysis.paired_rows, variant=variant, baseline=baseline, **key)
        assert row["mean_difference"] == difference and row["direction"] == direction
        assert row["n_pairs"] == 3 and row["ci95_low"] < difference < row["ci95_high"]

    seed = _row(analysis.paired_seed_rows, condition="baseline", variant="cycles-2", baseline="immediate",
                seed=6019, metric="gospa")
    assert seed["difference"] == 8 and seed["samples"] == 3


@pytest.mark.parametrize("field,value", (("group_wait", .52), ("cycle_period", 1)))
def test_immediate_rejects_waiting_parameters(tmp_path, field, value):
    series, path = write_example_batch(tmp_path / "input", include_immediate=True)
    metadata = json.loads(path.read_text(encoding="utf-8"))
    variant = next(item for item in metadata["runs"][0]["variants"] if item["id"] == "immediate")
    variant[field] = value
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid recorded processing policy"):
        analyze_batch(series, path)


def test_mixed_metric_parameters_are_rejected(tmp_path):
    series, path = write_example_batch(tmp_path / "input")
    metadata = json.loads(path.read_text(encoding="utf-8"))
    metadata["runs"][0]["variants"][2]["gospa"]["c"] = 121
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="different GOSPA parameters"):
        analyze_batch(series, path)


def test_seed_with_failed_run_is_not_included_in_pairs(tmp_path):
    series, path = write_example_batch(tmp_path / "input")
    metadata = json.loads(path.read_text(encoding="utf-8"))
    failed = metadata["runs"][0]
    failed["status"] = "failed"
    metadata.pop("series")
    path.write_text(json.dumps(metadata), encoding="utf-8")
    with series.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        fields = reader.fieldnames
        rows = [row for row in reader if not (row["condition"] == failed["condition"]
                                             and int(row["seed"]) == failed["seed"])]
    with series.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    analysis = analyze_batch(series, path)
    baseline = _row(analysis.paired_rows, condition="baseline", variant="cycles-1", metric="gospa")
    alternative = _row(analysis.paired_rows, condition="radar-noise-x1.5", variant="cycles-1", metric="gospa")
    assert baseline["n_pairs"] == 2 and baseline["mean_difference"] == 2.75
    assert alternative["n_pairs"] == 3 and alternative["mean_difference"] == 3
