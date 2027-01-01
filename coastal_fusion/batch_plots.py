"""Batch figures using only recorded publications and their verified statistics."""

from collections import defaultdict
from functools import partial
from io import BytesIO
from math import ceil, isfinite
from textwrap import fill

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import ScalarFormatter

from .batch_statistics import (
    _ATTRIBUTES, _CYCLES_MINUS_GROUPS, _NUMERIC, _WAIT_MINUS_IMMEDIATE, _units, _variant_order,
)


class _DecimalComma(ScalarFormatter):
    def __call__(self, value, pos=None):
        return super().__call__(value, pos).replace(".", ",")

    def get_offset(self):
        return super().get_offset().replace(".", ",")


class _Labels:
    """Pass the requested language to a worker without touching process locale."""

    def __init__(self, language):
        if language not in ("es", "en"):
            raise ValueError("Unsupported interface language.")
        self.spanish = language == "es"

    def __call__(self, es, en):
        return es if self.spanish else en

    def number(self, value, spec="g"):
        rendered = format(value, spec)
        return rendered.replace(".", ",") if self.spanish else rendered


_ATTRIBUTE_EN = {
    "position": "Kinematic position",
    "radar_position": "Radar position",
    "ais_position": "AIS position",
    "ais_identity": "AIS identity",
    "eoir_classification": "EO/IR classification",
}
_IMMEDIATE_STYLE = ("#344152", "X")
_GROUP_STYLE = ("#146c61", "o")
_CYCLE_STYLES = {
    1: ("#2566a8", "s"),
    2: ("#a66517", "D"),
    5: ("#77589d", "^"),
    10: ("#b24247", "v"),
}
_COMPONENTS = (
    ("localisation", ("Localización", "Localisation"), "#477e9e"),
    ("missed", ("Omisiones", "Misses"), "#c88739"),
    ("false", ("Falsas trazas", "False tracks"), "#865b8d"),
)
_CONDITION_LABELS = {
    "baseline": ("Base", "Baseline"),
    "radar-noise-x2": ("Ruido radar ×2", "Radar noise ×2"),
    "delivery-delay-plus-2s": ("Retardo +2 s", "Delay +2 s"),
    "delivery-jitter-x2": ("Variación del retardo ×2", "Delay jitter ×2"),
    "channel-loss-x4": ("Pérdidas de canal ×4", "Channel loss ×4"),
}
_CONTRAST_LABELS = {
    _CYCLES_MINUS_GROUPS: ("Ciclos menos grupos", "Cycles minus groups"),
    _WAIT_MINUS_IMMEDIATE: ("Variantes con espera menos Inmediato", "Waiting policies minus immediate"),
}


def _condition_name(t, condition):
    return t(*_CONDITION_LABELS[condition]) if condition in _CONDITION_LABELS else condition


def _variant_style(variant):
    if variant["policy"] == "immediate":
        return _IMMEDIATE_STYLE
    if variant["policy"] == "available":
        return _GROUP_STYLE
    return _CYCLE_STYLES.get(variant["cycle_s"], ("#545e69", "P"))


def _variant_label(t, variant, *, split=False):
    if variant["policy"] == "immediate":
        return t("Inmediato", "Immediate")
    separator = "\n" if split else " "
    if variant["policy"] == "available":
        seconds = t.number(variant["group_wait_s"])
        return f"{t('Grupos', 'Groups')}{separator}{seconds} s"
    return f"{t('Ciclo', 'Cycle')}{separator}{t.number(variant['cycle_s'])} s"


def _figure(title, subtitle, size):
    figure = Figure(figsize=size, layout="constrained")
    FigureCanvasAgg(figure)
    figure.suptitle(f"{title}\n{subtitle}", fontsize=11, linespacing=1.45)
    return figure


def _scenario_subtitle(scenario, detail, variants):
    if len(variants) > 5:
        return f"{fill(scenario, 54)}\n{detail}"
    return f"{scenario} · {detail}"


def _facets(title, subtitle, count, *, max_columns=3, sharey=False, variant_count=0):
    columns = min(count, max_columns)
    rows = ceil(count / columns)
    column_width = max(3.15, .72 * variant_count - .45)
    figure = _figure(title, subtitle, (max(5.5, column_width * columns), 2.45 * rows + .72))
    axes = list(figure.subplots(rows, columns, squeeze=False, sharey=sharey).flat)
    for axis in axes[count:]:
        axis.set_visible(False)
    return figure, axes[:count]


def _style(t, axis, *, grid="y"):
    if t.spanish:
        for dimension in (axis.xaxis, axis.yaxis):
            if isinstance(dimension.get_major_formatter(), ScalarFormatter):
                dimension.set_major_formatter(_DecimalComma())
    axis.set_axisbelow(True)
    axis.grid(axis=grid, color="#dce4eb", linewidth=.65)
    axis.spines[["top", "right"]].set_visible(False)
    axis.tick_params(labelsize=8, length=3)


def _variant_ticks(t, axis, variants):
    axis.set_xticks(range(len(variants)), [_variant_label(t, v, split=True) for v in variants])
    axis.set_xlim(-.55, len(variants) - .45)
    for tick, variant in zip(axis.get_xticklabels(), variants):
        tick.set_color(_variant_style(variant)[0])


def _condition_ticks(t, axis, conditions):
    axis.set_yticks(range(len(conditions)), [fill(_condition_name(t, c), 18) for c in conditions])
    axis.set_ylim(len(conditions) - .5, -.5)


def _legend(t, figure, variants):
    handles = []
    for variant in variants:
        color, marker = _variant_style(variant)
        handles.append(Line2D([], [], color=color, marker=marker, linewidth=1.15, markersize=4.5,
                              linestyle="--" if variant["policy"] == "immediate" else "-",
                              label=_variant_label(t, variant)))
    figure.legend(handles=handles, loc="outside lower center", ncols=len(handles) if len(handles) <= 5 else 3,
                  fontsize=8, frameon=False)


def _empty(t, axis):
    axis.text(.5, .5, t("Sin datos disponibles", "No data available"), transform=axis.transAxes, ha="center",
              va="center", color="#455568", fontsize=9)


def _distributions(t, scenario, conditions, variants, samples, gospa):
    settings = f"p = {t.number(gospa['p'])}, c = {t.number(gospa['c_m'])} m, α = {t.number(gospa['alpha'])}"
    subtitle = _scenario_subtitle(scenario, f"{t('Una media por semilla', 'One mean per seed')} · {settings}", variants)
    figure, axes = _facets(t("Distribución de GOSPA total", "Total GOSPA distribution"), subtitle,
                          len(conditions), sharey=True, variant_count=len(variants))
    for axis, condition in zip(axes, conditions):
        plotted = False
        for index, variant in enumerate(variants):
            scores = samples[condition, variant["variant"]]
            if not scores:
                continue
            plotted = True
            color, _ = _variant_style(variant)
            axis.boxplot([scores], positions=[index], widths=.48, manage_ticks=False, patch_artist=True,
                         boxprops=dict(facecolor=color + "38", edgecolor=color, linewidth=1.1),
                         medianprops=dict(color=color, linewidth=1.6), whiskerprops=dict(color=color),
                         capprops=dict(color=color),
                         flierprops=dict(marker="o", markerfacecolor="none", markeredgecolor=color, markersize=3))
        if not plotted:
            _empty(t, axis)
        _style(t, axis)
        _variant_ticks(t, axis, variants)
        axis.set_title(_condition_name(t, condition), loc="left", fontsize=9)
        axis.set_ylabel("GOSPA (m)", fontsize=8)
    return figure


def _costs(t, scenario, conditions, variants, means, gospa):
    unit = _units("localisation", gospa)
    if t.spanish:
        unit = unit.replace(".", ",")
    subtitle = _scenario_subtitle(scenario, t("Cada barra suma los costes medios de sus tres componentes", "Each bar sums the mean costs of the three components"), variants)
    figure, axes = _facets(
        t("Componentes de GOSPA", "GOSPA components"), subtitle,
        len(conditions), sharey=True, variant_count=len(variants),
    )
    for axis, condition in zip(axes, conditions):
        for index, variant in enumerate(variants):
            rows = [means.get((condition, variant["variant"], metric)) for metric, _, _ in _COMPONENTS]
            if not all(row is not None and row["mean"] is not None for row in rows):
                axis.text(index, 0, "—", ha="center", va="bottom", fontsize=8, color="#455568")
                continue
            bottom = 0.0
            for row, (_, _, color) in zip(rows, _COMPONENTS):
                value = row["mean"]
                axis.bar(index, value, bottom=bottom, color=color, width=.57)
                bottom += value
        _style(t, axis)
        _variant_ticks(t, axis, variants)
        axis.set_title(_condition_name(t, condition), loc="left", fontsize=9)
        axis.set_ylabel(f"{t('Coste medio', 'Mean cost')} ({unit})", fontsize=8)
    figure.legend(handles=[Patch(facecolor=color, label=t(*label)) for _, label, color in _COMPONENTS],
                  loc="outside lower center", ncols=3, fontsize=8, frameon=False)
    return figure


def _points(t, axis, conditions, variants, rows, value_key):
    for row_index, condition in enumerate(conditions):
        for position, variant in enumerate(variants):
            row = rows.get((condition, variant["variant"]))
            value = row[value_key] if row is not None else None
            if value is None:
                continue
            offset = .72 * ((position + .5) / len(variants) - .5)
            low, high = row["ci95_low"], row["ci95_high"]
            errors = None if low is None or high is None else [[value - low], [high - value]]
            color, marker = _variant_style(variant)
            axis.errorbar(value, row_index + offset, xerr=errors, color=color, fmt=marker, markersize=4.4,
                          capsize=2, linewidth=1.1, zorder=3)
    _style(t, axis, grid="x")
    _condition_ticks(t, axis, conditions)


def _paired(t, scenario, conditions, variants, contrasts):
    directions = tuple(direction for direction in _CONTRAST_LABELS if direction in contrasts)
    only_cycles = directions == (_CYCLES_MINUS_GROUPS,)
    subtitle = _scenario_subtitle(scenario, t("Media e IC del 95 %", "Mean and 95% CI"), variants)
    if only_cycles:
        subtitle = f"{scenario} · " + t("Ciclo menos grupos · Media e IC del 95 %", "Cycle minus groups · Mean and 95% CI")
    figure = _figure(t("Diferencia pareada de GOSPA", "Paired GOSPA difference"), subtitle,
                     (7.5, max(3.2, 1.65 + .52 * len(conditions) * len(directions))))
    axes = figure.subplots(len(directions), 1, squeeze=False, sharex=True)[:, 0]
    plotted = set()
    for axis, direction in zip(axes, directions):
        rows = contrasts[direction]
        identifiers = {variant for _, variant in rows}
        active = [variant for variant in variants if variant["variant"] in identifiers]
        plotted.update(identifiers)
        axis.axvline(0, color="#677584", linestyle="--", linewidth=1)
        _points(t, axis, conditions, active, rows, "mean_difference")
        if not only_cycles:
            axis.set_title(t(*_CONTRAST_LABELS[direction]), loc="left", fontsize=9)
    label = (t("Diferencia de GOSPA (m) · Valores negativos favorecen al ciclo", "GOSPA difference (m) · Negative values favour the cycle") if only_cycles
             else t("Diferencia de GOSPA (m) · Valores negativos favorecen a la variante evaluada", "GOSPA difference (m) · Negative values favour the evaluated variant"))
    axes[-1].set_xlabel(label, fontsize=9)
    _legend(t, figure, [variant for variant in variants if variant["variant"] in plotted])
    return figure


def _age(t, scenario, conditions, variants, means):
    subtitle = _scenario_subtitle(scenario, t("Media e IC del 95 % por atributo disponible", "Mean and 95% CI for each available attribute"), variants)
    figure, axes = _facets(t("Antigüedad de la información (AoI)", "Age of information (AoI)"), subtitle,
                          len(_ATTRIBUTES), max_columns=2)
    for axis, (attribute, label) in zip(axes, _ATTRIBUTES.items()):
        metric = f"aoi_{attribute}_s"
        rows = {(condition, variant): row for (condition, variant, field), row in means.items()
                if field == metric}
        _points(t, axis, conditions, variants, rows, "mean")
        if not any(row["mean"] is not None for row in rows.values()):
            _empty(t, axis)
        axis.set_title(t(label, _ATTRIBUTE_EN[attribute]), loc="left", fontsize=9)
        axis.set_xlabel("AoI (s)", fontsize=8)
    _legend(t, figure, variants)
    return figure


def _availability(t, scenario, conditions, variants, means):
    if len(variants) > 5:
        scenario = fill(scenario, 54)
    figure, axes = _facets(t("Disponibilidad de la información", "Information availability"),
                          f"{scenario}\n" + t(
                              "Porcentaje de publicaciones registradas con el atributo\nen al menos una traza confirmada",
                              "Percentage of recorded publications with the attribute\nin at least one confirmed track"),
                          len(_ATTRIBUTES), max_columns=2, variant_count=len(variants))
    for axis, (attribute, label) in zip(axes, _ATTRIBUTES.items()):
        metric = f"availability_{attribute}"
        values = [[means.get((condition, variant["variant"], metric), {}).get("mean")
                   for variant in variants] for condition in conditions]
        axis.imshow([[value if value is not None else float("nan") for value in row]
                     for row in values], vmin=0, vmax=1, cmap="Blues", aspect="auto")
        for row, items in enumerate(values):
            for column, value in enumerate(items):
                formatted = "—" if value is None else t.number(100 * value, ".1f") + t(" %", "%")
                color = "white" if value is not None and value >= .68 else "#25354a"
                axis.text(column, row, formatted, color=color, ha="center", va="center", fontsize=8)
        _variant_ticks(t, axis, variants)
        _condition_ticks(t, axis, conditions)
        axis.tick_params(labelsize=8, length=0)
        axis.spines[:].set_visible(False)
        axis.set_title(t(label, _ATTRIBUTE_EN[attribute]), loc="left", fontsize=9)
    return figure


def _timeline(t, example, time_window):
    variants = [v for v in example.variants if v["policy"] in ("immediate", "available")]
    cycles = [v for v in example.variants if v["policy"] == "reference"]
    if cycles:
        variants.append(cycles[0])
        if len(cycles) > 1:
            variants.append(cycles[-1])
    subtitle = _scenario_subtitle(example.scenario, f"{_condition_name(t, example.condition)} · {t('Semilla', 'Seed')} {example.seed}",
                                  example.variants)
    figure = _figure(t("Evolución temporal de una ejecución", "Time series for one run"), subtitle, (8.2, 6.1))
    axes = figure.subplots(3, 1, sharex=True)
    fields = (
        ("gospa", t("GOSPA total (m)", "Total GOSPA (m)")),
        ("aoi_position_s", t("AoI de posición (s)", "Position AoI (s)")),
        ("aoi_eoir_classification_s", t("AoI de clase EO/IR (s)", "EO/IR class AoI (s)")),
    )
    for variant in variants:
        color, marker = _variant_style(variant)
        immediate = variant["policy"] == "immediate"
        times, data = [], []
        samples = example.samples[variant["variant"]]
        for stamp in sorted(samples):
            if time_window is not None and not time_window[0] <= stamp <= time_window[1]:
                continue
            if times and stamp - times[-1] > example.period * (1 + 1e-8):
                times.append(times[-1] + example.period)
                data.append(None)
            times.append(stamp)
            data.append(samples[stamp])
        for axis, (field, _) in zip(axes, fields):
            index = _NUMERIC.index(field)
            axis.plot(times, [sample.values[index] if sample is not None else None for sample in data],
                      color=color, linewidth=1.05, marker=marker, markersize=2.7,
                      linestyle="--" if immediate else "-", zorder=3 if immediate else 2,
                      markevery=max(1, len(times) // 25))
    for axis, (_, label) in zip(axes, fields):
        _style(t, axis)
        axis.set_ylabel(label, fontsize=8)
        if time_window is not None:
            axis.set_xlim(*time_window)
        if not any(any(value is not None for value in line.get_ydata()) for line in axis.lines):
            _empty(t, axis)
    axes[-1].set_xlabel(t("Tiempo lógico de publicación (s)", "Logical publication time (s)"), fontsize=9)
    _legend(t, figure, variants)
    return figure


def _save(figure, folder, name):
    filenames = [f"{name}.pdf", f"{name}.png"]
    figure.savefig(folder / filenames[0], metadata={"CreationDate": None, "ModDate": None})
    figure.savefig(folder / filenames[1], dpi=220)
    figure.clear()
    return filenames


def _figure_specs(analysis, time_window, *, language="es"):
    """Describe the export without constructing figures that may already exist."""
    t = _Labels(language)
    if time_window is not None:
        start, stop = time_window
        if not all(isfinite(value) for value in (start, stop)) or start < 0 or stop <= start:
            raise ValueError("The time window must have a finite, nonnegative start and a later end.")
    scenarios = sorted({row["scenario"] for row in analysis.seed_rows})
    examples = {entry.scenario: entry for entry in analysis.examples}
    for number, scenario in enumerate(scenarios, 1):
        rows = [row for row in analysis.variant_rows if row["scenario"] == scenario]
        variants = sorted({row["variant"]: row for row in rows}.values(), key=_variant_order)
        conditions = sorted({row["condition"] for row in rows}, key=lambda name: (name != "baseline", name))
        means = {(row["condition"], row["variant"], row["metric"]): row for row in rows}
        samples = defaultdict(list)
        for row in analysis.seed_rows:
            if row["scenario"] == scenario and row["metric"] == "gospa" and row["value"] is not None:
                samples[row["condition"], row["variant"]].append(row["value"])
        contrasts = defaultdict(dict)
        for row in analysis.paired_rows:
            if row["scenario"] == scenario and row["metric"] == "gospa":
                contrasts[row["direction"]][row["condition"], row["variant"]] = row
        prefix = f"escenario-{number:02}-" if len(scenarios) > 1 else ""
        figures = [
            ("gospa-distribucion", partial(_distributions, t, scenario, conditions, variants, samples, analysis.gospa)),
            ("gospa-costes", partial(_costs, t, scenario, conditions, variants, means, analysis.gospa)),
        ]
        if contrasts:
            figures.append(("gospa-pareado", partial(_paired, t, scenario, conditions, variants, contrasts)))
        figures.extend((
            ("aoi-media", partial(_age, t, scenario, conditions, variants, means)),
            ("aoi-disponibilidad", partial(_availability, t, scenario, conditions, variants, means)),
        ))
        entry = {"scenario": scenario, "files": []}
        if (example := examples.get(scenario)) is not None:
            figures.append(("episodio-temporal", partial(_timeline, t, example, time_window)))
            entry["temporal_example"] = {
                "seed": example.seed, "condition": example.condition, "time_window_s": time_window,
            }
        yield entry, [(prefix + name, build) for name, build in figures]


def export_figures(analysis, folder, *, time_window=None, control=None, language="es"):
    """Write the compact figure set and return the figure index for method.json."""
    index = []
    for entry, figures in _figure_specs(analysis, time_window, language=language):
        names = []
        for index_in_set, (name, build) in enumerate(figures):
            if control is not None:
                control.checkpoint(index_in_set, len(figures), "figures")
            names.extend(_save(build(), folder, name))
        if control is not None:
            control.checkpoint(len(figures), len(figures), "figures")
        entry["files"] = names
        index.append(entry)
    return index


def batch_figure_pngs(analysis, read_png=None, *, control=None, language="es"):
    """Render in memory. An optional provider must verify image provenance."""
    images = {}
    for _, figures in _figure_specs(analysis, None, language=language):
        for index, (name, build) in enumerate(figures):
            if control is not None:
                control.checkpoint(index, len(figures), "figures")
            image = read_png(name) if read_png is not None else None
            if image is None:
                figure = build()
                try:
                    with BytesIO() as buffer:
                        figure.savefig(buffer, format="png", dpi=220)
                        image = buffer.getvalue()
                finally:
                    figure.clear()
            images[name] = image
        if control is not None:
            control.checkpoint(len(figures), len(figures), "figures")
    return images
