"""Campaign selection, verified source binding and conversion to publication panels.

All IO, projection and statistical calculations run under the session's serial
worker. The desktop and the figure compositor use the same materialized result.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from math import ceil, isfinite
from pathlib import Path
import json
import re

from .analysis_contracts import Capability
from .batch_statistics import BatchSource
from .campaign_sources import add_sources
from .campaign_view import ATTRS, COMPONENTS, LABELS, View, campaign_tile, question
from .experiment_data import ExperimentSpec, Interval, has_overlap
from .figure_models import Figure, Prepared, Publication
from .figure_service import materialize
from .posthoc import recorded_parameters
from .study_names import batch_object_names, dimension_label, distinguish, object_names, variant_labels, variant_metadata
from .study_selection import selection_label

PALETTE = ("#50e0c3", "#ffbb64", "#85b6ff", "#de91ec", "#f08289", "#a4d986")
KINDS = {
    "gospa": ("GOSPA · Total", "GOSPA · Total"),
    "components": ("GOSPA · Componentes", "GOSPA · Components"),
    "omissions": ("Objetos omitidos", "Missed objects"),
    "false_tracks": ("Falsas trazas", "False tracks"),
    "sensitivity": ("GOSPA según la distancia de corte", "GOSPA by cutoff distance"),
    "aoi": ("Edad de la información (AoI)", "Age of information (AoI)"),
    "availability": ("Disponibilidad", "Availability"),
    "contributors": ("Contribuyentes", "Contributors"),
    "object": ("Contribución al error", "Error contribution"),
    "subset": ("GOSPA por selección de objetos", "GOSPA by object selection"),
}
FAMILIES = {
    "time": ("Evolución temporal", "Time series"),
    "box": ("Distribución por semillas (cajas)", "Seed distribution (boxes)"),
    "dot": ("Comparación de medias", "Mean comparison"),
    "stack": ("Barras apiladas", "Stacked bars"),
    "paired": ("Diferencias pareadas", "Paired differences"),
    "cut": KINDS["sensitivity"],
}

# The toolbar and the composer share stable question IDs across languages.
PRESETS = {
    "time": ("gospa","time"), "box": ("gospa","box"), "stack": ("components","stack"),
    "mean": ("gospa","dot"), "paired": ("gospa","paired"),
    "omissions": ("omissions","time"), "false_tracks": ("false_tracks","time"),
    "cut": ("sensitivity","cut"), "aoi_time": ("aoi","time"), "aoi_box": ("aoi","box"),
    "aoi_mean": ("aoi","dot"), "availability": ("availability","dot"),
    "contributors": ("contributors","time"), "object": ("object","time"), "subset": ("subset","time"),
}
MENU = {k:FAMILIES[f] if kind in ("gospa","aoi") else KINDS[kind] for k,(kind,f) in PRESETS.items()}
MENU["stack"] = ("Componentes (barras)","Components (bars)")


@dataclass(frozen=True)
class Catalogue:
    name: str
    scopes: tuple
    items: dict
    states: bool
    ages: bool
    cutoffs: tuple
    incomplete: int
    metadata: object

    def translated(self,lang):
        return replace(self,items=_items(self.scopes,self.metadata,self.items["object"],lang))

    @property
    def kinds(self):
        return tuple(k for k in KINDS if (k not in ("aoi","availability","contributors") or self.ages)
                     and (k not in ("sensitivity","subset") or self.states)
                     and (k not in ("object","subset") or self.items["object"]))

    @property
    def unavailable(self):
        issues = {}
        if not self.states:
            for key in ("cut","subset"):
                issues[key] = ("Faltan posiciones estimadas y de referencia. Abre una grabación SQLite o una campaña con estados individuales.",
                               "Estimated and reference positions are missing. Open a SQLite recording or a campaign with individual states.")
        elif not self.items["object"]:
            issues["subset"] = ("Faltan objetos de referencia registrados.","No recorded reference objects.")
        if len(self.items["variant"])<2 or None in self.items["seed"]:
            issues["paired"] = ("Se requieren políticas comparables con semilla.",
                                "Comparable policies with known seeds are required.")
        if len(self.items["seed"])<2 or None in self.items["seed"]:
            for key in ("box","aoi_box"):
                issues[key] = ("Se necesitan varias semillas.","Multiple seeds are required.")
        if None in self.items["seed"]:
            for key in ("time","aoi_time"):
                issues[key] = ("Evolución por semilla. Abre la grabación individual.",
                               "Per-seed time series. Open the individual recording.")
        return issues

    def active(self, selections, baseline=None):
        keys = {k:set(selections[k]) for k in ("scenario","condition","variant","seed")}
        if baseline:
            keys["variant"].add(baseline)
        return tuple(s for s in self.scopes if all(getattr(s,k) in selected for k,selected in keys.items()))


def _path(source):
    if isinstance(source, BatchSource):
        return source._paths[0].resolve()
    return Path(getattr(getattr(source, "_recording", source), "path", "")).resolve()


def _sort(text):
    return tuple((1,float(p)) if i % 2 else (0,p) for i,p in enumerate(re.split(r"(\d+(?:\.\d+)?)",str(text))))


def _individual_files(folder,control):
    for directory,children,files in folder.walk():
        control.checkpoint(stage="metadata")
        children[:] = [name for name in children if name.casefold()!=".campaign-work"
                       and (directory/name).resolve()==directory/name]
        for name in files:
            path = directory/name
            if path.suffix.casefold() in (".sqlite",".cfc") and path.resolve()==path:
                yield path


def _state_paths(folder,control):
    """Bind retained SQLite runs to their verified batch conditions."""
    from .compact_source import compact_paths, validate_retention
    summary = folder/"campaign-summary.json"
    if not summary.is_file():
        return tuple(sorted(_individual_files(folder,control))),None
    if summary.resolve()!=summary:
        raise ValueError("Unexpected linked batch manifest.")
    with summary.open(encoding="utf-8-sig") as file:
        data = json.load(file)
    if not isinstance(data,dict) or not isinstance(data.get("runs"),list):
        raise ValueError("Invalid compact batch manifest.")
    runs = data["runs"]
    if data.get("retention")=="compact" or any("compact" in run for run in runs):
        return compact_paths(folder,control=control,include_recordings=True),None
    if data.get("passed") is not True or data.get("status")!="completed":
        raise ValueError("Only completed batches can be opened as compact archives.")
    validate_retention(data)
    names = {Path(run["recording"]).name for run in runs if run.get("recording")}
    if not names:
        return (),None
    paths = tuple(sorted(p for p in _individual_files(folder,control) if p.name in names))
    if len(paths)!=len(names) or {p.name for p in paths}!=names:
        raise ValueError("Missing or linked recording in batch.")
    return paths,folder/"series.csv"


def campaign_inputs(paths):
    """Use one identity for the public manifest and internal CSV or directory entry points."""
    entries = []
    for path in map(Path,paths):
        if path.name.casefold()=="campaign-summary.json":
            path = path.parent.resolve()/"campaign-summary.json"
        else:
            path = path.resolve()
            if path.name.casefold()=="series.csv" or path.is_dir():
                folder = path.parent if path.name.casefold()=="series.csv" else path
                manifest = folder/"campaign-summary.json"
                if manifest.is_file():
                    path = manifest
        entries.append(path)
    return tuple(dict.fromkeys(entries))


def open_campaign(control, service, paths, lang, archive=False):
    """Previous readers stay usable by other tabs but never silently add replicates."""
    paths = campaign_inputs(paths)
    if any(part.casefold()==".campaign-work" for path in paths for part in path.parts):
        raise ValueError("Select published files." if lang=="en" else "Selecciona archivos ya publicados.")
    manifests = tuple(p for p in paths if p.suffix.casefold()==".json")
    for manifest in manifests:
        if manifest.name.casefold()!="campaign-summary.json" or not manifest.is_file():
            raise ValueError("Select campaign-summary.json." if lang=="en" else "Selecciona campaign-summary.json.")
        if manifest.resolve()!=manifest:
            raise ValueError("Unexpected linked batch manifest.")
        if not archive and not manifest.with_name("series.csv").is_file():
            raise ValueError("Missing series.csv next to campaign-summary.json." if lang=="en" else
                             "Falta series.csv junto a campaign-summary.json.")
    parent = batch = None
    if archive and manifests and len(paths)!=1:
        raise ValueError("Choose one campaign to open its retained states." if lang=="en" else
                         "Selecciona una sola campaña para abrir sus estados conservados.")
    if (archive and manifests) or (len(paths)==1 and paths[0].is_dir()
                                   and (archive or not (paths[0]/"series.csv").exists())):
        folder = paths[0].parent if manifests else paths[0]
        paths,batch = _state_paths(folder,control)
        if manifests and not paths:
            raise ValueError("This campaign retained no individual states. Open Aggregate results." if lang=="en" else
                             "Esta campaña no conservó estados individuales. Abre Resultados agregados.")
        if not batch and (folder/"campaign-summary.json").is_file() and any(
                p.suffix.casefold()==".sqlite" for p in paths):
            parent = folder
    paths = tuple(dict.fromkeys(p/"series.csv" if p.is_dir() else p.with_name("series.csv")
                  if p.name.casefold()=="campaign-summary.json" else p for p in paths))
    if not paths:
        raise ValueError("No compatible files." if lang=="en" else "No hay archivos compatibles.")
    if parent is None and batch is None and len(paths)==1 and paths[0].suffix.casefold()==".sqlite":
        return paths[0]
    key = None
    if batch:
        # A series-only campaign may have retained a few complete recordings.
        # The CSV is used for alignment, never as an additional replicate.
        add_sources(control,service,(batch,))
        key = next(s.info.fingerprint for s in service.external if _path(s)==batch)
    add_sources(control, service, paths, batch_key=key, archive=parent)
    selected = set(paths)
    sources = tuple(s for s in service.external if _path(s) in selected)
    scopes = tuple(scope for src in sources for scope in src.info.scopes)
    if not scopes:
        raise ValueError("No runs available." if lang=="en" else "No hay ejecuciones disponibles.")
    if len({_path(s) for s in sources})!=len(paths) or has_overlap(sources,scopes):
        raise ValueError("Repeated acquisition. Choose one copy per run." if lang=="en" else
                         "Adquisición repetida. Elige un único origen por ejecución.")
    names, missing, cutoffs = defaultdict(set), {}, set()
    for i,src in enumerate(sources):
        control.checkpoint(i,len(sources),"metadata")
        inv = service.catalogues[src.info.scopes]
        missing[src.info.fingerprint] = inv.incomplete
        for obj in inv.objects:
            names[obj]
        mappings = batch_object_names(src,control).values()
        if not isinstance(src,BatchSource):
            source = getattr(src,"_recording",src)
            metadata = (source.reader.metadata if hasattr(source,"reader") else source.metadata(src.info.scopes[0]))
            mappings = (object_names(metadata.get("configuration") or {},metadata.get("campaign_configuration") or {}),)
        for mapping in mappings:
            for obj,label in mapping.items():
                if obj in names:
                    names[obj].add(label)
        for scope in src.info.scopes:
            cutoffs.add(recorded_parameters(src.gospa_parameters(scope)).c)
    objects = distinguish({obj:next(iter(labels)) if len(labels)==1 else str(obj)
                           for obj, labels in names.items()},str)
    metadata = variant_metadata(sources)
    items = _items(scopes,metadata,objects,lang)
    states = all({Capability.REFERENCE_STATES,Capability.TRACK_STATES} <= s.info.capabilities for s in sources)
    ages = all(Capability.AOI_MEANS in s.info.capabilities for s in sources)
    name = next(iter(items["scenario"].values())) if len(items["scenario"])==1 else None
    return Catalogue(name or paths[0].parent.name,scopes,items,states,ages,tuple(sorted(cutoffs)),sum(missing.values()),metadata)


def _items(scopes,metadata,objects,lang):
    variants = variant_labels(scopes,lang,metadata=metadata)
    variant = {v:variants.get(v,dimension_label("policy",s.policy,lang)) for s in scopes for v in (s.variant,)}
    ordered = sorted(variant,key=lambda v: (0 if str(v).startswith("available-") else
                                           2 if v=="immediate" else 1,_sort(v)))
    conditions = list(dict.fromkeys(s.condition for s in scopes))
    conditions.sort(key=lambda c:c!="baseline")
    return {
        "scenario": {s.scenario:dimension_label("scenario",s.scenario,lang) for s in scopes},
        "condition": {c:("Base" if c=="baseline" and lang=="es" else dimension_label("condition",c,lang))
                      for c in conditions},
        "variant": {v:variant[v].replace(" · "," (",1)+")" if " · " in variant[v] else variant[v] for v in ordered},
        "seed": {s:str(s) if s is not None else "—" for s in sorted({s.seed for s in scopes},key=_sort)},
        "attribute": {a:label[lang=="en"][0].upper()+label[lang=="en"][1:] for a,label in ATTRS.items()},
        "component": {c:LABELS[c][lang=="en"] for c in COMPONENTS},
        "object": objects,
    }


def stamp(value, fmt, lang):
    """Format the actual publication time. Propagate carries before splitting."""
    ticks = round(value*1000)
    seconds, ms = divmod(abs(ticks),1000)
    text = f"{seconds//60:02}:{seconds%60:02}" if fmt!="s" else str(seconds)
    return ("−" if ticks<0 else "")+text+(("." if lang=="en" else ",")+f"{ms:03}" if ms else "")


def seconds(text):
    parts = text.strip().replace(",",".").replace("−","-").split(":")
    if len(parts)==1:
        value = float(parts[0])
    elif len(parts)==2 and parts[0].isdigit() and 0 <= float(parts[1]) < 60:
        value = int(parts[0])*60+float(parts[1])
    else:
        raise ValueError
    if not isfinite(value):
        raise ValueError
    return value


def title_for(kind, family, en):
    if family=="paired":
        return FAMILIES[family][en]
    if kind=="gospa":
        return {"box":("Distribución del GOSPA medio","Distribution of mean GOSPA"),
                "time":("GOSPA medio por instante","Mean GOSPA over time"),
                "dot":("GOSPA medio","Mean GOSPA")}.get(family,KINDS[kind])[en]
    return KINDS[kind][en]


@dataclass(frozen=True)
class Draft:
    selections: dict
    kind: str = "gospa"
    family: str = "time"
    mode: str = "attribution"
    baseline: str | None = None
    uncertainty: str = "none"
    start: str = ""
    end: str = ""
    cuts: tuple[float,...] = ()
    cut_options: tuple[float,...] = ()
    title: str = ""
    summary: bool = True
    individuals: bool = False
    grid: bool = True
    markers: bool = True
    original: bool = True
    exclusion: bool = True
    contributions: tuple = ()
    pair_values: bool = False
    pair_symbol: str = ""

    def scopes(self, catalogue):
        return catalogue.active(self.selections,self.baseline if self.family=="paired" else None)

    def build(self, catalogue, lang, fmt, group):
        en = lang=="en"
        def require(ok,es,english):
            if not ok:
                raise ValueError(english if en else es)
        intervals = ()
        if self.start or self.end:
            try:
                intervals = (Interval("T",seconds(self.start),seconds(self.end)),)
            except ValueError:
                require(False,"Indica inicio y fin en orden.","Enter ordered start and end times.")
        selected, kind, family = self.selections,self.kind,self.family
        scopes = self.scopes(catalogue)
        require(scopes,"No hay combinaciones para esta selección.","No combinations for this selection.")
        baseline = self.baseline if family=="paired" else None
        if family=="paired":
            require(baseline and any(s.variant==baseline for s in scopes) and any(s.variant!=baseline for s in scopes),
                    "Selecciona la referencia y otra política.","Select the reference and another policy.")
        if family=="box":
            require(len({s.seed for s in scopes if s.seed is not None})>1,
                    "Selecciona al menos dos semillas.","Select at least two seeds.")
        time = family=="time"
        curves = family in ("time","cut")
        require(not curves or self.individuals or self.summary,
                "Activa la media o las semillas.","Enable means or individual seeds.")
        mode = self.mode if kind=="object" else "sensitivity" if kind=="sensitivity" else "original"
        require(mode not in ("sensitivity","subset") or catalogue.states,
                "Se necesitan posiciones de referencia y estimaciones.","Both reference and estimated positions are needed.")
        included = selected["object"] if kind=="object" else ()
        require(kind!="object" or included,
                "Selecciona al menos un objeto.","Select at least one object.")
        entities = included
        if mode=="subset":
            require(self.original or self.exclusion,"Elige qué GOSPA representar.","Choose the GOSPA to plot.")
            # Only the editing control uses inclusion. Existing recipes and the
            # fixed-cohort query still store the objects to remove (exclude=True).
            keep = set(included)
            entities = tuple(k for k in catalogue.items["object"] if k not in keep)
            selected_label = selection_label(included,catalogue.items["object"],lang)
        cuts = ()
        paired_cuts = family=="paired" and mode in ("sensitivity","subset")
        if mode=="sensitivity" or paired_cuts:
            cuts = tuple(sorted(set(self.cuts)))
            require(cuts and all(isfinite(c) and c>0 for c in cuts),
                    "Selecciona un corte positivo.","Select a positive cutoff.")
            require(paired_cuts or len(cuts)>1,
                    "Selecciona al menos dos cortes.","Select at least two cutoffs.")
        metrics = ("gospa",)
        if kind=="components":
            metrics = selected["component"]
        elif kind in ("omissions","false_tracks"):
            metrics = (kind,)
        elif kind=="contributors":
            metrics = tuple("contributors_"+a for a in selected["attribute"]) if catalogue.states else ("contributors_position",)
        elif kind in ("aoi","availability"):
            metrics = tuple("aoi_"+attr+"_s" if kind=="aoi" else "availability_"+attr
                            for attr in selected["attribute"])
        elif mode=="attribution":
            metrics = self.contributions if catalogue.states else ("missed",)
        require(metrics,"Selecciona una magnitud.","Choose a metric.")
        title = self.title or title_for(kind,family,en)
        if family=="stack" and len(metrics)!=len(COMPONENTS):
            title = ("Selected components" if en else "Componentes seleccionados")
        labels = catalogue.items
        if kind=="object" and not self.title:
            title = MENU["subset" if mode=="subset" else "object"][en]
            if mode=="attribution" and len(entities)==1:
                title += " · "+labels["object"][entities[0]]
        aliases = tuple((str(k),v) for dim in ("variant","condition") for k,v in labels[dim].items())
        policies = tuple(map(str, labels["variant"]))
        view = View(family="dot" if family=="paired" else family,
                    category="condition" if family in ("dot","paired","box") else "variant",
                    uncertainty=self.uncertainty if family in ("time","paired","dot","cut") and
                    (not curves or self.summary) else "none", means=False,counts=False,
                    horizontal=family=="paired",individuals=self.individuals and curves,
                    summary=self.summary or not curves,aliases=aliases,
                    order=policies+tuple(map(str,labels["condition"])))
        if family=="paired":
            view = replace(view,values=self.pair_values,
                           symbols=(self.pair_symbol,) if self.pair_symbol else view.symbols)
        if paired_cuts:
            cut_names = {str(c):str(c).removesuffix(".0").replace(".", "." if en else ",")+" m" for c in cuts}
            names = dict(aliases)
            names.update(cut_names)
            # With one cutoff and one contrast the plotting engine falls back
            # to the variant as its only categorical key.
            if len(cuts)==1 and len(selected["variant"])==1:
                names[selected["variant"][0]] = cut_names[str(cuts[0])]
            view = replace(view,category="c",aliases=tuple(names.items()))
        facets = []
        # A compact stack can share one category axis. Reserve two lines
        # for the short policy keys and about four em per labelled bar.
        bar_mm = 4*8.5*25.4/72
        grouped_stack = (family=="stack" and len(selected["condition"])>1
                         and len(selected["condition"])*len(selected["variant"])*bar_mm<=Figure().width-24)
        if family=="stack" and len(selected["variant"])>1:
            groups = [v for v in selected["variant"] if str(v).startswith("available-")]
            if groups and (grouped_stack or len(groups)==1):
                name = labels["variant"][groups[0]] if len(groups)==1 else (
                    "Available groups" if en else "Grupos disponibles")
                title += " · G = "+name
                if not grouped_stack:
                    view = replace(view,aliases=tuple((k,"G" if k==groups[0] else label) for k,label in aliases))
            if grouped_stack and "immediate" in selected["variant"]:
                title += " · I = "+labels["variant"]["immediate"]
        if family in ("stack","dot","box") and len(selected["variant"])==1:
            title += " · "+labels["variant"][selected["variant"][0]]
        by_condition = paired_cuts or (family not in ("dot","paired","box") and not grouped_stack)
        for scenario in selected["scenario"]:
            for condition in (selected["condition"] if by_condition else (None,)):
                group_scopes = tuple(s for s in scopes if s.scenario==scenario and
                                     (not by_condition or s.condition==condition))
                if not group_scopes:
                    continue
                requests = ((mode,metrics),) if family=="stack" else tuple((mode,(m,)) for m in metrics)
                full_mode = "sensitivity" if paired_cuts else "original"
                if mode=="subset" and not entities:
                    requests = ((full_mode,metrics),)
                elif mode=="subset":
                    requests = tuple((method,metrics) for method,show in
                                     ((full_mode,self.original),("subset",self.exclusion)) if show)
                for method,fields in requests:
                    spec = ExperimentSpec(scopes=group_scopes,metrics=fields,intervals=intervals,
                                          weighting="seed_series" if time else "seed" if
                                          all(s.seed is not None for s in group_scopes) else "execution",
                                          mode=method,baseline=baseline,entities=entities if method in ("subset","attribution") else (),
                                          population="track" if kind=="contributors" and catalogue.states else "original",
                                          cutoffs=cuts)
                    captions = []
                    if len(selected["scenario"])>1:
                        captions.append(labels["scenario"][scenario])
                    if by_condition and condition is not None:
                        captions.append(labels["condition"][condition])
                    elif not by_condition and len(selected["condition"])==1:
                        captions.append(labels["condition"][selected["condition"][0]])
                    if family!="stack" and kind in ("aoi","availability","components","contributors"):
                        captions.append(LABELS[fields[0]][en])
                    if mode=="subset":
                        if method=="sensitivity":
                            captions.append("Full set" if en else "Conjunto completo")
                        else:
                            captions.append(("Original GOSPA" if en else "GOSPA original") if method=="original"
                                            else selected_label)
                    if method=="attribution":
                        captions.append(LABELS[fields[0]][en])
                    if baseline:
                        if paired_cuts and len(selected["variant"])==1:
                            captions.append(labels["variant"][selected["variant"][0]])
                        elif paired_cuts and len(cuts)==1:
                            captions.append(cut_names[str(cuts[0])])
                        captions.append(("Reference · " if en else "Referencia · ")+labels["variant"][baseline])
                    tile = campaign_tile(spec,view," · ".join(captions) or title)
                    panel = replace(tile.panel, style=replace(tile.panel.style,grid=self.grid))
                    facets.append(replace(tile,panel=panel,time_format="s" if fmt=="s" else "ms",
                                          x_group=group if curves else "", y_group=group+"_"+"_".join(fields)))
        require(facets,"Sin datos disponibles.","No data available.")
        cols = 2 if curves and len(facets)>2 else 1
        style = Publication(shared_legend=_same_legend(facets),font_size=8.5,marker_size=3.35)
        height = (max(92,42*len(facets)) if not curves else 78*ceil(len(facets)/cols))
        # The common key occupies the first row. Make room for it while
        # preserving identical plot areas on linked categorical scales.
        rows = (1.24,)+(1.,)*(len(facets)-1) if not curves and len(facets)>1 else ()
        figure = Figure(tuple(facets),style,language=lang,columns=cols,height=height,rows=rows,
                        formats=("pdf","csv"),
                        title=title if title!=facets[0].title else "",letters=len(facets)>1)
        return figure


def calculate(control, service, figure, previous=None):
    """Project through the very same query as a restored figure, never through pixels."""
    prepared = materialize(figure,service.sources,control,previous)
    if prepared.data[0].series:
        xs = [(s.x[0],s.x[-1]) for d in prepared.data for s in d.series if s.x]
        low, high = min(x[0] for x in xs),max(x[1] for x in xs)
        spec,view = question(figure.tiles[0])
        if view.family=="time" and spec.intervals:
            low,high = spec.intervals[0].start,spec.intervals[0].end
        if low==high:
            low,high = low-.5,high+.5
        elif view.family=="cut":
            margin = .04*(high-low)
            low,high = low-margin,high+margin
        tiles = tuple(replace(t,window=(low,high)) for t in figure.tiles)
        prepared = replace(prepared,figure=replace(figure,tiles=tiles))
    control.checkpoint()
    return prepared


def _same_legend(tiles):
    """Linked axes do not imply a common metric, selection or visual key."""
    first = None
    for tile in tiles:
        spec,view = question(tile)
        identity = (spec.mode,spec.metrics,spec.entities,spec.exclude,spec.baseline,spec.cutoffs,
                    spec.population,spec.weighting,view)
        if first is not None and first!=identity:
            return False
        first = identity
    return True


def combine(documents, lang):
    if not documents:
        return None
    if len(documents)==1:
        return documents[0]
    tiles, data = [], []
    pair_group = None
    for doc in documents:
        for tile, panel in zip(doc.figure.tiles,doc.data,strict=True):
            heading = " · ".join(filter(None,(doc.figure.title,tile.title)))
            if tile.experiment and question(tile)[0].baseline:
                # Only like-for-like contrasts share their numeric scale.
                pair_group = pair_group or tile.y_group
                tile = replace(tile,y_group=pair_group)
            tiles.append(replace(tile,title=heading))
            data.append(panel)
    cols = min(d.figure.columns for d in documents)
    style = replace(documents[0].figure.style,shared_legend=_same_legend(tiles))
    return Prepared(Figure(tuple(tiles),style=style,language=lang,
                           columns=cols,height=sum(d.figure.height for d in documents),
                           formats=("pdf","csv")),tuple(data))
