"""Disposable read-side indexes. Only primitive numbers/JSON, no executable serialization."""
from contextlib import contextmanager, suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
from tempfile import NamedTemporaryFile
import zlib

import numpy as np

from .analysis_contracts import WorkControl
from .project_paths import configuration_directory

_MAGIC = b"CF-ANALYSIS-INDEX\x00"
_SCHEME = "2"
_TAIL = struct.Struct("<Q32s")
_NAME = re.compile(r"(batch|derived)-[0-9a-f]{64}\.cfi")


def cache_directory():
    override = os.environ.get("COASTAL_FUSION_CACHE_DIR")
    return Path(override).expanduser().resolve() if override else configuration_directory() / "analysis-cache"


def _files():
    directory = cache_directory()
    if directory.is_dir() and not directory.is_symlink() and not directory.is_junction():
        for path in directory.iterdir():
            if (_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()
                    and path.stat().st_nlink == 1):
                yield path


def cache_size():
    return sum(p.stat().st_size for p in _files())


def clear_cache():
    """Only our named, signed-as-cache files. Never recursively delete a folder."""
    removed = 0
    for path in _files():
        with path.open("rb") as f:
            if f.read(len(_MAGIC)) != _MAGIC:
                continue
            size = path.stat().st_size
        path.unlink()
        removed += size
    return removed


def _json(data):
    return json.dumps(data, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _block(stream, offset, length, expected):
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length or sha256(data).hexdigest() != expected:
        raise ValueError("Invalid cache block.")
    return zlib.decompress(data)


class Index:
    """Atomic replacement. A corrupted or obsolete file is a miss, never an analysis result."""
    def __init__(self, kind, key):
        digest = sha256(_json([_SCHEME, kind, key])).hexdigest()
        self.path = cache_directory() / f"{kind}-{digest}.cfi"
        self.header = _MAGIC + digest.encode("ascii")

    def read(self, control):
        try:
            with self.path.open("rb") as f:
                if f.read(len(self.header)) != self.header:
                    return None
                tail = f.seek(-_TAIL.size, os.SEEK_END)
                length, expected = _TAIL.unpack(f.read(_TAIL.size))
                if not 0 < length <= tail - len(self.header):
                    return None
                # Check all bytes, including incomplete/missing numeric blocks.
                f.seek(len(self.header))
                h = sha256(self.header)
                while f.tell() < tail:
                    control.checkpoint(f.tell(), tail, "cache")
                    data = f.read(min(1024 * 1024, tail - f.tell()))
                    if not data:
                        return None
                    h.update(data)
                h.update(struct.pack("<Q", length))
                if h.digest() != expected:
                    return None
                f.seek(tail - length)
                return json.loads(zlib.decompress(f.read(length)))
        except (OSError, ValueError, zlib.error, struct.error):
            return None

    @contextmanager
    def writer(self):
        path = self.path
        f = None
        try:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink():
                    raise OSError("Unsafe cache directory.")
                if path.exists():
                    with path.open("rb") as old:
                        if old.read(len(_MAGIC)) != _MAGIC:
                            raise OSError("Unidentified file at cache path.")
                f = NamedTemporaryFile("wb", dir=path.parent, suffix=".part", delete=False)
                f.write(self.header)
                writer = _Writer(f, self.header)
            except OSError:
                writer = None
            yield writer
            if writer and writer.complete:
                with suppress(OSError):
                    f.close()
                    os.replace(f.name, path)
        finally:
            if f is not None:
                with suppress(OSError):
                    f.close()
                with suppress(OSError):
                    Path(f.name).unlink(missing_ok=True)

    def store(self, payload):
        with self.writer() as writer:
            if writer:
                writer.finish(payload)


class _Writer:
    def __init__(self, file, header):
        self.file = file
        self.digest = sha256(header)
        self.failed = self.complete = False

    def append(self, raw):
        if self.failed:
            return None
        try:
            data = zlib.compress(raw, 1)
            offset = self.file.tell()
            self.file.write(data)
            self.digest.update(data)
            return offset, len(data), sha256(data).hexdigest()
        except OSError:
            self.failed = True
            return None

    def finish(self, payload):
        index = self.append(_json(payload))
        if index:
            with suppress(OSError):
                self.digest.update(struct.pack("<Q", index[1]))
                self.file.write(_TAIL.pack(index[1], self.digest.digest()))
                self.file.flush()
                self.complete = True


def _encode(samples):
    """One block per run. Intern repeated ID sets and assignments, preserve binary64 values."""
    codes = {}
    def code(sample):
        pairs = tuple(sample.matches.items()) if sample.matches is not None else None
        return codes.setdefault((sample.truth, pairs), len(codes))
    matrix = np.array([(t, s.publication, s.confirmed, code(s), *s.values)
                       for t, s in samples.items()], dtype="<f8")
    ids = _json(tuple(codes))
    return struct.pack("<Q", len(ids)) + ids + matrix.T.tobytes()


def _decode(raw, columns):
    length, = struct.unpack_from("<Q", raw)
    ids = [(tuple(truth) if truth is not None else None, dict(pairs) if pairs is not None else None)
           for truth, pairs in json.loads(raw[8:8+length])]
    matrix = np.frombuffer(raw, dtype="<f8", offset=8+length).reshape(4 + len(columns), -1)
    return ids, matrix


def _unpack(ids, matrix):
    from .batch_statistics import _Sample
    data = {}
    for stamp, published, confirmed, idx, *values in matrix.T.tolist():
        truth, pairs = ids[int(idx)]
        data[stamp] = _Sample(tuple(None if x != x else x for x in values), truth, pairs,
                              None if confirmed != confirmed else int(confirmed), bool(published))
    return data


class BatchIndex(Index):
    def __init__(self, fingerprint):
        super().__init__("batch", fingerprint)
        self.blocks = {}

    def add(self, writer, key, samples):
        if writer and not writer.failed:
            for variant, values in samples.items():
                self.blocks[(*key, variant)] = writer.append(_encode(values))

    def matrix(self, key):
        from .batch_statistics import _NUMERIC
        try:
            with self.path.open("rb") as f:
                if f.read(len(self.header)) != self.header:
                    return None
                return _decode(_block(f, *self.blocks[key]), _NUMERIC)
        except (OSError, KeyError, TypeError, ValueError, zlib.error, struct.error):
            return None

    def samples(self, key):
        result = self.matrix(key)
        return _unpack(*result) if result is not None else None

    def finish(self, writer, analysis, count, control=None):
        if not writer or writer.failed:
            return
        from .batch_statistics import _TABLES
        source = analysis.source
        # Tables are optional for scientific workspace reads. Store their chunks
        # separately so reopening a recipe does not expand all historical rows.
        tables = {}
        for _, name, _ in _TABLES:
            rows = getattr(analysis, name)
            if not rows:
                continue
            headings = tuple(rows[0])
            positions = []
            for start in range(0, len(rows), 2048):
                if control:
                    control.checkpoint(start, len(rows), "cache")
                chunk = [tuple(row[k] for k in headings) for row in rows[start:start+2048]]
                positions.append(writer.append(_json(chunk)))
            tables[name] = [headings, positions]
        writer.finish(dict(chunks=tables, examples=[(e.scenario, e.condition, e.seed) for e in analysis.examples],
                           capabilities=sorted(c.value for c in source.info.capabilities),
                           offsets=list(source._offsets.items()), blocks=list(self.blocks.items()),
                           objects=source.object_ids, count=count))
        if writer.complete:
            source.index = self

    def restore(self, args, conditions, control, source_only):
        from .batch_statistics import _TABLES, _variant_order, _BatchExample, BatchAnalysis, BatchSource
        from .analysis_contracts import Capability
        first, second, revisions, digest, summary, runs, gospa = args
        meta = self.read(control or WorkControl())
        if not meta:
            return None
        try:
            self.blocks = {tuple(key): value for key, value in meta["blocks"]}
            offsets = {tuple(key): value for key, value in meta["offsets"]}
            capabilities = [Capability(code) for code in meta["capabilities"]]
            source = BatchSource(first, second, revisions, digest, summary, offsets, runs, gospa, capabilities)
            if set(self.blocks) != set(source._scopes) or set(offsets) != {k for k in runs if runs[k]}:
                return None
            source.index = self
            source.object_ids = tuple(meta["objects"])
            if control:
                control.checkpoint(meta["count"], meta["count"], "read")
            if source_only:
                source.check_revision()
                return source
            examples = []
            for key in meta["examples"]:
                variants = runs[tuple(key)]
                values = {v: self.samples((*key, v)) for v in variants}
                if any(sample is None for sample in values.values()):
                    return None
                ordered = tuple(sorted(variants.values(), key=_variant_order))
                examples.append(_BatchExample(*key, source.period, ordered, values))
            tables = {}
            with self.path.open("rb") as f:
                for _, name, _ in _TABLES:
                    headers, positions = meta["chunks"].get(name, ([], []))
                    rows = []
                    stage = "paired" if name.startswith("paired") else "statistics"
                    for j, position in enumerate(positions):
                        if control:
                            control.checkpoint(j, len(positions), stage)
                        rows.extend(dict(zip(headers, row, strict=True))
                                    for row in json.loads(_block(f, *position)))
                    tables[name] = tuple(rows)
                    if control:
                        control.checkpoint(len(rows), len(rows), stage)
            result = BatchAnalysis(**tables, conditions=conditions, gospa=gospa, version=summary.get("coastal_fusion",""),
                                   examples=tuple(examples), source=source)
        except (ValueError, KeyError, TypeError, IndexError, OSError, zlib.error):
            return None
        source.check_revision()
        return result
