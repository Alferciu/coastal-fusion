"""Persist the statistical question independently of how its answer will be drawn."""
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite

from .experiment_data import ALGORITHM, ExperimentSpec
from .figure_models import Tile
from .study_models import PanelData, PanelSpec, PlotStyle, Series, StudySpec
from .study_names import dimension_label

FAMILIES = {
    "box": ("Cajas y bigotes", "Box and whiskers"),
    "stack": ("Costes apilados", "Stacked costs"),
    "share": ("Contribuciones relativas", "Relative contributions"),
    "bar": ("Barras agrupadas", "Grouped bars"),
    "dot": ("Puntos e intervalos", "Points and intervals"),
    "time": ("Series por publicación", "Publication series"),
    "cut": ("Sensibilidad al corte", "Cutoff sensitivity"),
    "table": ("Tabla de resultados", "Results table"),
}
ATTRS = {
    "position": ("posición conjunta", "combined position"),
    "radar_position": ("posición radar", "radar position"),
    "ais_position": ("posición AIS", "AIS position"),
    "ais_identity": ("identidad AIS", "AIS identity"),
    "eoir_classification": ("clasificación EO/IR", "EO/IR classification"),
}
LABELS = {
    "gospa": ("GOSPA", "GOSPA"), "localisation": ("Localización", "Localisation"),
    "missed": ("Omisiones", "Omissions"), "false": ("Falsas trazas", "False tracks"),
    "coverage": ("Cobertura", "Coverage"), "confirmed": ("Confirmadas", "Confirmed"),
    "matches": ("Correspondencias", "Matches"), "false_tracks": ("N.º de falsas trazas", "False count"),
    "omissions": ("N.º de omisiones", "Omission count"), "cost": ("Coste atribuido", "Attributed cost"),
    "eligible": ("Elegibles", "Eligible"), "matched": ("Con correspondencia", "Matched"),
    "unmatched": ("Sin correspondencia", "Unmatched"),
    "localisation_share": ("Cuota de localización", "Localisation share"),
    "missed_share": ("Cuota de omisiones", "Missed share"), "cost_share": ("Cuota de coste", "Cost share"),
}
for _key, (_es, _en) in ATTRS.items():
    LABELS["aoi_"+_key+"_s"] = ("AoI de "+_es, _en.capitalize()+" AoI")
    LABELS["availability_"+_key] = ("Disponibilidad · "+_es, "Availability · "+_en)
    LABELS["contributors_"+_key] = ("Contribuyentes · "+_es, "Contributors · "+_en)

STATS = {"mean": ("Media", "Mean"), "median": ("Mediana", "Median"),
         "min": ("Mínimo", "Minimum"), "max": ("Máximo", "Maximum"),
         "std": ("Desviación típica", "Standard deviation"), "se": ("Error estándar", "Standard error"),
         "variance": ("Varianza", "Variance"), "iqr": ("Rango intercuartílico", "Interquartile range"),
         "q1": ("Primer cuartil", "First quartile"), "q3": ("Tercer cuartil", "Third quartile"),
         "n": ("Observaciones válidas", "Valid observations"), "n_seeds": ("Semillas válidas", "Valid seeds"),
         "percentile": ("Primer percentil elegido", "First selected percentile")}
ERRORS = {"none": ("Sin intervalo", "No interval"), "ci": ("IC de Student", "Student CI"),
          "std": ("Desviación típica", "Standard deviation"), "se": ("Error estándar", "Standard error"),
          "band": ("Banda de percentiles", "Percentile band"), "both": ("Percentiles e IC", "Percentiles and CI")}
COMPONENTS = ("localisation", "missed", "false")
SYMBOLS = ("circle", "square", "diamond", "triangle", "ring", "open_square", "open_diamond", "cross")


@dataclass(frozen=True)
class View:
    family: str = "box"
    category: str = "condition"
    statistic: str = "mean"
    uncertainty: str = "none"
    horizontal: bool = False
    means: bool = True
    individuals: bool = False
    counts: bool = True
    values: bool = False
    totals: bool = False
    spacing: float = .22
    order: tuple[str, ...] = ()
    aliases: tuple[tuple[str, str], ...] = ()
    symbols: tuple[str, ...] = SYMBOLS
    highlights: tuple[int, ...] = ()
    summary: bool = True
    columns: tuple[str, ...] = ("n", "mean", "std", "ci_low", "ci_high")
    def __post_init__(self):
        if (self.family not in FAMILIES or self.statistic not in STATS or self.uncertainty not in ERRORS
                or not isfinite(self.spacing) or not 0 <= self.spacing < 1 or not self.symbols
                or set(self.symbols).difference(SYMBOLS) or not self.columns):
            raise ValueError("Revisa estilo e intervalo / Check style and interval")
        if self.horizontal and self.family != "dot":
            raise ValueError("Selecciona puntos para la vista horizontal / Choose points for horizontal view")


def encode(spec, view):
    question = spec.to_dict()
    question.pop("scopes")
    return json.dumps(dict(query=question, view=asdict(view), algorithm=ALGORITHM,
                           box=dict(quantiles="linear (n-1)q", whiskers="extreme samples within 1.5 IQR",
                                    outliers="strictly outside fences")),
                      sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


@lru_cache(maxsize=32)
def decode(text):
    item = json.loads(text)
    spec = ExperimentSpec.from_dict(item["query"])
    raw = item["view"]
    for k in ("order", "symbols", "highlights", "columns"):
        raw[k] = tuple(raw[k])
    raw["aliases"] = tuple(map(tuple, raw["aliases"]))
    view = View(**raw)
    if encode(spec, view) != text:
        raise ValueError("Método de campaña incompatible / Incompatible campaign method")
    return spec, view


def question(tile):
    spec, view = decode(tile.experiment)
    scopes = tuple(sorted(tile.panel.query.scopes, key=repr))
    return replace(spec, scopes=scopes), view


def campaign_tile(spec, view, title, *, window=(0., 1.), base=None):
    if not spec.scopes:
        raise ValueError("Selecciona ejecuciones / Select runs")
    query = StudySpec("experiment", frozenset(spec.scopes), weighting=spec.weighting)
    style = PlotStyle(decimals=2)
    if not base:
        base = Tile(PanelSpec(query, style, linked=False), window)
    return replace(base, experiment=encode(spec, view), title=title, window=window,
                   panel=replace(base.panel, query=query))


def number(row, view):
    key = view.statistic
    if key == "percentile":
        return next(iter(row.get("percentiles") or ()), None)
    return row.get(key)


def limits(row, view):
    value = number(row, view)
    if value is not None:
        if view.uncertainty in ("ci","both"):
            return row["ci_low"], row["ci_high"]
        if view.uncertainty in ("std","se") and row[view.uncertainty] is not None:
            e = row[view.uncertainty]
            return value-e, value+e
        if view.uncertainty == "band" and row.get("percentiles"):
            return row["percentiles"][0], row["percentiles"][-1]
    return None, None


def caption(name, value, view, en):
    label = dict(view.aliases).get(str(value))
    if label:
        return label
    if name == "metric":
        return LABELS.get(value, (value, value))[en]
    if name in ("p","alpha","c"):
        return ("α" if name == "alpha" else name)+" = "+format(value, "g")
    return dimension_label(name, value, "en" if en else "es")


def coordinates(rows, view):
    keys = ("scenario", "condition", "variant", "policy", "source", "seed", "execution",
            "object", "interval", "metric", "c", "p", "alpha")
    varying = [k for k in keys if len({r.get(k) for r in rows}) > 1]
    if view.family == "cut":
        return (), tuple(k for k in varying if k != "c")
    if view.family == "time":
        return (), tuple(varying)
    if view.family in ("stack","share"):
        return tuple(k for k in varying if k != "metric"), ("metric",)
    category = view.category if view.category in varying else next(iter(varying), "variant")
    return (category,), tuple(k for k in varying if k != category)


def tag(row, keys, view, en):
    return " · ".join(caption(k, row[k], view, en) if row.get(k) is not None else "—" for k in keys)


def _common_support(result, view, control, components=COMPONENTS):
    """Same n is insufficient if one component is missing on different timestamps."""
    identifiers = ("source", "scenario", "condition", "seed", "variant", "policy", "execution",
                   "samples", "support_start", "support_end", "support_sha256")
    keys, _ = coordinates(result.rows, view)
    hashes = defaultdict(sha256)
    for i, sample in enumerate(result.samples):
        if i % 2048 == 0:
            control.checkpoint(i, len(result.samples), "plot")
        if sample["value"] is not None:
            support = tuple(sample[k] for k in identifiers)
            hashes[sample["group"]].update(repr(support).encode("utf-8"))
    groups = defaultdict(dict)
    for row in result.rows:
        key = tuple(row.get(k) for k in keys)
        groups[key][row["metric"]] = hashes[row["group"]].digest()
    return all(set(block) == set(components) and len(set(block.values())) == 1 for block in groups.values())


@dataclass(frozen=True, slots=True)
class CampaignData(PanelData):
    result: object = None
    method: str = ALGORITHM
    @property
    def rows(self):
        return self.result.rows
    @property
    def samples(self):
        return self.result.samples


def project(spec, view, result, language, control):
    en = language == "en"
    def require(ok, es, english):
        if not ok:
            raise ValueError(english if en else es)
    rows = result.rows
    require(rows, "No hay combinaciones válidas. Revisa las selecciones, fuentes y ventanas.",
            "No valid combinations. Check selections, sources and windows.")
    units = {r["unit"] for r in rows}
    require(len(units) == 1 or view.family == "table", "Separa las unidades en distintos paneles.",
            "Split different units into separate panels.")
    if view.family == "table":
        return CampaignData(result=result)
    require((spec.weighting == "seed_series") == (view.family == "time"),
            "Para la evolución temporal elige Semillas por instante y Series por publicación.",
            "Choose Seeds per instant and Publication series together.")
    if view.family in ("stack","share"):
        permitted = set(spec.metrics) <= set(COMPONENTS) if view.family == "stack" else set(spec.metrics) == set(COMPONENTS)
        require(permitted and not spec.baseline and spec.mode != "attribution" and view.statistic == "mean",
                "Apila medias de costes sin contraste. Las cuotas requieren los tres componentes.",
                "Stack unpaired cost means. Shares require all three components.")
        require(_common_support(result, view, control, spec.metrics),
                "Los costes necesitan las mismas publicaciones válidas en cada ejecución.",
                "Components need common publication support in every run.")
    if view.family == "cut":
        require(spec.mode in ("sensitivity","subset"), "Elige sensibilidad o subconjunto para el eje de cortes.",
                "Select sensitivity or subset reassignment for cutoffs.")
        if view.individuals or view.highlights:
            require(spec.weighting == "seed", "Para mostrar semillas individuales usa una observación por semilla.",
                    "Choose one observation per seed to show individual seed curves.")
    if view.family == "box":
        require(view.statistic in ("mean","median"), "La caja usa la distribución en sus unidades originales.",
                "A box represents the distribution in its original units.")
    if view.family not in ("dot","time","cut"):
        require(view.uncertainty == "none", "Para mostrar intervalos usa puntos, evolución temporal o sensibilidad.",
                "Choose points, time series or cutoff sensitivity to display intervals.")
    if view.family == "dot":
        require(view.uncertainty != "both", "Elige percentiles o intervalo de confianza para los puntos.",
                "Choose either percentiles or confidence intervals for points.")
    if view.uncertainty in ("ci","both"):
        require(spec.weighting in ("seed","seed_series"), "El intervalo de Student requiere semillas independientes.",
                "Student intervals require independent seeds.")
    if view.uncertainty in ("band","both") or view.family in ("time","cut") and (view.individuals or view.highlights):
        require(view.statistic not in ("n","n_seeds","variance","std","se","iqr"),
                "Usa un estadístico de posición para superponer muestras o percentiles.",
                "Choose a location statistic to overlay samples or percentiles.")
    if view.uncertainty in ("std","se","ci","both"):
        require(view.statistic == "mean", "Los intervalos de media requieren la media.",
                "Mean intervals require the mean.")
    if view.uncertainty in ("band","both"):
        require(len(spec.percentiles) >= 2 and sorted(spec.percentiles) == list(spec.percentiles),
                "Ordena dos o más percentiles.", "Choose two or more ascending percentiles.")
    if view.statistic == "percentile":
        require(spec.percentiles, "Elige un percentil.", "Select a percentile.")
    unit = next(iter(units))
    if view.family == "share":
        unit = "fraction"
    elif view.statistic in ("n","n_seeds"):
        unit = "count"
    elif view.statistic == "variance":
        unit = "("+unit+")²"
    if view.family not in ("time","cut"):
        return CampaignData(result=result, unit=unit)
    _, line_keys = coordinates(rows, view)
    groups = defaultdict(list)
    axis = "c" if view.family == "cut" else "time"
    for r in rows:
        groups[tuple(r.get(k) for k in line_keys)].append(r)
    samples = defaultdict(dict)
    if view.individuals or view.highlights:
        for i, sample in enumerate(result.samples):
            if i % 1024 == 0:
                control.checkpoint(i, len(result.samples), "plot")
            if view.individuals or sample["seed"] in view.highlights:
                samples[sample["group"]][sample["seed"]] = sample["value"]
    series = []
    order = {k:i for i,k in enumerate(view.order)}
    for key in sorted(groups,key=lambda g:tuple((order.get(str(k),len(order)),str(k)) for k in g)):
        block = groups[key]
        control.checkpoint(stage="plot")
        block.sort(key=lambda r:r[axis])
        label = tag(block[0], line_keys, view, en)
        x = tuple(r[axis] for r in block)
        require(len(set(x)) == len(x), "Grupos superpuestos. Separa las series.", "Split overlapping series.")
        ys = tuple(number(r, view) for r in block)
        details = tuple(f"n={r['n']}/{r['potential']}" for r in block)
        def add(kind, suffix, values, *bounds, accent=False):
            name = " · ".join(filter(None, (label, suffix)))
            series.append(Series(repr((key,kind,suffix)), name, unit, x, values, kind, *bounds,
                                 details=details, style_key=repr(key), reference=accent, group=json.dumps(key)))
        if view.summary:
            add(view.statistic, STATS[view.statistic][en], ys)
            if view.uncertainty != "none":
                if view.uncertainty in ("band", "both"):
                    lo, hi = spec.percentiles[0], spec.percentiles[-1]
                    add("band", f"P{lo:g}–P{hi:g}", ys,
                        *(tuple((r.get("percentiles") or [None])[j] for r in block) for j in (0,-1)))
                if view.uncertainty != "band":
                    desc = ERRORS[view.uncertainty][en] if view.uncertainty not in ("ci","both") else (
                        ("CI " if en else "IC ")+f"{spec.confidence*100:g} %")
                    add("ci" if view.uncertainty in ("ci","both") else "band", desc, ys,
                        *tuple(zip(*(limits(r, view) for r in block))))
        for seed in sorted({s for r in block for s in samples[r["group"]]}, key=str):
            add("individual", dimension_label("seed",seed,language),
                tuple(samples[r["group"]].get(seed) for r in block), accent=seed in view.highlights)
    require(series, "Selecciona medias o series visibles.", "Choose summaries or visible series.")
    return CampaignData(result=result, series=tuple(series), unit=unit)
