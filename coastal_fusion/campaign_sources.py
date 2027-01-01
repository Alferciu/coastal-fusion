"""Source and inventory transactions, run only by the study's serial reader."""
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from .analysis_alignment import AlignedSource
from .batch_statistics import BatchSource
from .compact_source import CompactSource
from .experiment_data import bind_condition, inventory, has_overlap
from .figure_service import _preferred
from .recording_source import RecordingSource


@dataclass(frozen=True)
class Catalogue:
    scopes: tuple
    names: dict
    objects: tuple
    tracks: tuple
    incomplete: int
    batches: tuple
    overlap: bool = False


def _name(source):
    if isinstance(source,BatchSource):
        return source._paths[0].parent.name
    if isinstance(source,AlignedSource):
        return "SQLite ↔ CSV · "+source._recording.path.stem
    return source.path.name


def add_sources(control, service, paths=(), batch_key=None, *, archive=None):
    """Offer only committed files. No partially loaded set can replace the prior selection."""
    fresh = []
    # A user can reopen an archive or bind an already opened SQLite file.
    # Reuse the same verified reader for each variant until the service closes.
    readers = {}
    for existing in service.external:
        rec = existing._recording if isinstance(existing, AlignedSource) else existing
        if isinstance(rec, RecordingSource):
            readers.setdefault(rec.path, {})[rec.reader.variant] = rec
    with ExitStack() as stack:
        from .batch_statistics import open_batch_source
        parent = next((s for s in service.sources if isinstance(s,BatchSource)
                       and s.info.fingerprint == batch_key), None)
        if batch_key and not parent:
            raise ValueError("Batch not found.")
        if archive is not None:
            parent = open_batch_source(archive/"series.csv",archive/"campaign-summary.json",control=control)
            signatures = {(s.condition, s.seed, s.variant): parent.capture_signature(s) for s in parent.info.scopes}
        for i,path in enumerate(paths):
            control.checkpoint(i,len(paths),"metadata")
            path = Path(path).resolve()
            if path.is_dir() or path.suffix.casefold()==".csv":
                folder = path if path.is_dir() else path.parent
                fresh.append(open_batch_source(folder/"series.csv" if path.is_dir() else path,
                                               folder/"campaign-summary.json",control=control))
            elif path.suffix.casefold()==".cfc":
                package = stack.enter_context(CompactSource(path,control=control))
                if archive is not None:
                    for scope in package.info.scopes:
                        if signatures.get((scope.condition, scope.seed, scope.variant)) != package.capture_signature(scope):
                            raise ValueError("Compact acquisition differs from batch.")
                fresh.append(package)
            else:
                available = readers.setdefault(path, {})
                def recording(variant=None):
                    candidate = next(iter(available.values()), None) if variant is None else available.get(variant)
                    if candidate is not None:
                        candidate.check_revision()
                        return candidate
                    rec = stack.enter_context(RecordingSource(path,variant=variant,control=control))
                    available[rec.reader.variant] = rec
                    return rec
                first = recording()
                group = [first]+[recording(key) for key,status in first.variant_statuses
                                  if status=="completed" and key!=first.reader.variant]
                if len({s.info.fingerprint for s in group}) != 1:
                    raise ValueError("The recording changed during analysis. Reload the files.")
                fresh.extend(bind_condition(s,parent) if parent else s for s in group)
        if archive is not None:
            keys = [(s.condition, s.seed, s.variant) for item in fresh for s in item.info.scopes]
            if len(keys) != len(signatures) or set(keys) != signatures.keys():
                raise ValueError("Missing or duplicate execution in the mixed archive.")
        filtered = {s.info.scopes:s for s in fresh}
        candidates = _preferred(tuple(filtered.values()), service.sources)
        scopes, names, tracks, objects, batches = [], {}, set(), set(), []
        missing = {}
        for i,s in enumerate(candidates):
            control.checkpoint(i,len(candidates),"metadata")
            s.check_revision()
            k = s.info.scopes
            if k not in service.catalogues:
                service.catalogues[k] = inventory((s,),control)
            info = service.catalogues[k]
            if isinstance(s,BatchSource):
                batches.append(s.info.fingerprint)
            names[s.info.fingerprint] = _name(s)
            scopes.extend(info.scopes)
            tracks.update(info.tracks)
            objects.update(info.objects)
            key = s.info.parents[0] if isinstance(s,AlignedSource) else s.info.fingerprint
            missing[key] = max(info.incomplete, missing.get(key,0))
        overlap = has_overlap(candidates, scopes)
        control.checkpoint()
        service.handles.enter_context(stack.pop_all())
        service.external = _preferred(tuple(filtered.values()),service.external)
        return Catalogue(tuple(scopes),names,tuple(sorted(objects)),tuple(sorted(tracks)),sum(missing.values()),
                         tuple(batches),overlap)


def read_view(control, service, figure, previous, fit=False):
    """Compute once, keep tables accessible even if physical layout needs more room."""
    from .figure_render import preview
    from .figure_service import materialize
    prepared = materialize(figure,service.sources,control,previous)
    if fit and prepared.data[0].series:
        from dataclasses import replace
        series = prepared.data[0].series
        low = min(s.x[0] for s in series)
        high = max(s.x[-1] for s in series)
        pad = .04*(high-low) or max(abs(low)*.04, .5)
        tile = replace(figure.tiles[0], window=(low-pad, high+pad))
        prepared = replace(prepared,figure=replace(figure,tiles=(tile,)))
    control.checkpoint()
    try:
        image, boxes = preview(prepared,control)
        return prepared,image,boxes,None
    except ValueError as error:
        return prepared,None,(),str(error)
