"""Named statistical units, compatible paired supports and exact interval endpoints."""
from array import array
from collections import defaultdict
from collections.abc import Sequence
from functools import lru_cache
from hashlib import sha256
from math import fsum, isnan, nan, sqrt
from statistics import fmean, stdev

import numpy as np
from scipy.stats import t as student_t

from .batch_statistics import _ci


def windows(times, spec):
    if not spec.intervals:
        yield None, np.arange(len(times))
        return
    if spec.union:
        selected = np.zeros(len(times), dtype=bool)
        for window in spec.intervals:
            selected |= (times >= window.start) & (times <= window.end)
        yield " ∪ ".join(i.name for i in spec.intervals), np.flatnonzero(selected)
    else:
        for i in spec.intervals:
            yield i.name, np.flatnonzero((times >= i.start) & (times <= i.end))


def _unit(values, index, summed=False):
    if not len(index):
        return None
    if values.denominator is not None:
        total = fsum(values.denominator[index])
        return fsum(values.numerator[index]) / total if total else None
    return fsum(values.values[index]) if summed else fmean(values.values[index])


def _finite(x):
    return None if isnan(x) else float(x)


def summarise(signal, baseline, spec, metric):
    """Emit interval, time, final value, internal support, numerator metadata and optional member."""
    paired = baseline is not None
    if paired:
        _, indexes, targets = np.intersect1d(signal.time, baseline.time, assume_unique=True, return_indices=True)
    else:
        indexes = np.arange(len(signal.time))
        targets = None
    for name, window in windows(signal.time[indexes], spec):
        idx = indexes[window]
        values = signal.values[idx]
        times = signal.time[idx]
        selected = np.isfinite(values)
        target = targets[window] if paired else None
        if paired:
            other = baseline.values[target]
            selected &= np.isfinite(other)
        if spec.weighting in ("publication", "observation", "seed_series"):
            changes = values
            if paired:
                changes = values-other
                if spec.relative:
                    changes = np.divide(changes, other, out=np.full_like(changes, np.nan), where=other != 0)
            for i, t in enumerate(times):
                item = _finite(changes[i])
                member = signal.members[idx[i]] if signal.members else None
                yield (name, float(t) if spec.weighting == "seed_series" else None, item, int(item is not None),
                       1, _finite(values[i]), _finite(other[i]) if paired else None,
                       float(t), float(t), None, member)
            if not len(window) and spec.weighting != "seed_series":
                yield name, None, None, 0, 0, None, None, None, None, None, None
            continue
        if spec.weighting == "life":
            members = defaultdict(list)
            for k in idx:
                members[signal.members[k]].append(k)
            for entity, indices in members.items():
                usable = [k for k in indices if np.isfinite(signal.values[k])]
                average = _unit(signal, usable)
                stamps = signal.time[usable]
                yield (name, None, average, len(usable), len(indices), average, None,
                       *support(stamps), entity)
            continue
        count = int(selected.sum())
        summed = metric in {"eligible", "matched", "unmatched"}
        a = _unit(signal, idx[selected], summed)
        b = _unit(baseline, target[selected], summed) if paired else None
        value = a
        if paired and count:
            # Preserve the frozen estimator. Subtract first on common valid
            # timestamps. Ratios of sums use their own denominators per side.
            value = (fmean(values[selected] - other[selected])
                     if signal.denominator is None and not summed else a - b)
            if spec.relative:
                value = value / b if b else None
        yield name, None, value, count, len(idx), a, b, *support(times[selected]), None


def support(stamps):
    """Exact valid support checksum, with bounds, not an interpolated range."""
    if not len(stamps):
        return None, None, None
    times = np.sort(np.asarray(stamps, dtype="<f8"))
    return float(times[0]), float(times[-1]), sha256(times.tobytes()).hexdigest()


@lru_cache(maxsize=256)
def _critical(confidence, n):
    return float(student_t.ppf((1 + confidence) / 2, n - 1))


def statistics(values, spec, independent):
    """Hyndman-Fan 7 linear quantiles. Fences are not whisker positions."""
    n = len(values)
    avg = sd = se = low = high = None
    if n:
        if independent and spec.confidence == .95:
            avg, sd, low, high, _ = _ci(values)
        else:
            avg = fmean(values)
            sd = stdev(values) if n > 1 else None
            if independent and sd is not None:
                margin = _critical(spec.confidence, n) * sd / sqrt(n)
                low, high = avg-margin, avg+margin
        if sd is not None:
            se = sd / sqrt(n)
    if n:
        ordered = np.asarray(values, dtype=float)
        levels = (0, 25, 50, 75, 100, *spec.percentiles)
        lo, q1, median, q3, hi, *quantiles = np.percentile(ordered, levels, method="linear").tolist()
        iqr = q3-q1
        keep = ordered[(ordered >= q1-1.5*iqr) & (ordered <= q3+1.5*iqr)]
        lower, upper = float(keep.min()), float(keep.max())
        outliers = int(n-len(keep))
    else:
        lo = q1 = median = q3 = hi = iqr = lower = upper = outliers = None
        quantiles = [None] * len(spec.percentiles)
    return dict(n=n, mean=avg, std=sd, se=se, variance=sd*sd if sd is not None else None,
                ci_low=low, ci_high=high, min=lo, max=hi, median=median, q1=q1, q3=q3, iqr=iqr,
                percentiles=tuple(quantiles), whisker_low=lower, whisker_high=upper, outliers=outliers)


# Densely selected time series can have millions of samples. Small integers
# index the shared scope and group descriptors. Materialise a row only on demand.
class Samples(Sequence):
    def __init__(self, runs, *, publications=False, pairs=False):
        self.runs = runs
        self.groups = array("Q")
        self.sources = array("Q")
        self.values = array("d")
        # A timestamp and both sides of a dense contrast would otherwise require
        # as many Python dictionaries/tuples as there are measurements.
        self.timestamps = array("d") if publications else None
        self.left = array("d") if pairs else None
        self.right = array("d") if pairs else None
        self.sides = {}
        self.supports = {}

    def add(self, group, scope, value, count, potential, left, right, start, end, digest, member):
        i = len(self.groups)
        self.groups.append(group)
        self.sources.append(scope)
        self.values.append(nan if value is None else value)
        if self.left is not None:
            self.left.append(nan if left is None else left)
            self.right.append(nan if right is None else right)
        elif right is not None or left != value:
            self.sides[i] = left, right
        if self.timestamps is not None:
            self.timestamps.append(start)
        elif digest or member or potential != 1 or start != end:
            self.supports[i] = count, potential, start, end, digest, member
        return i

    def __len__(self):
        return len(self.groups)

    def __getitem__(self, key):
        if isinstance(key, slice):
            return tuple(self[i] for i in range(*key.indices(len(self))))
        if key < 0:
            key += len(self)
            if key < 0:
                raise IndexError(key)
        group = self.groups[key]
        item = self.rows[group]
        scope = self.runs[self.sources[key]]
        value = _finite(self.values[key])
        stamp = item["time"]
        moment = self.timestamps[key] if self.timestamps is not None else stamp
        count, potential, start, end, digest, member = self.supports.get(
            key, (int(value is not None), 1, moment, moment, None, None))
        if self.left is not None:
            left, right = _finite(self.left[key]), _finite(self.right[key])
        else:
            left, right = self.sides.get(key, (value, None))
        return dict(scope, group=group, metric=item["metric"], unit=item["unit"], interval=item["interval"],
                    object=item["object"], value=value, samples=count, potential=potential, time=stamp,
                    variant_value=left, baseline_value=right, support_start=start, support_end=end,
                    support_sha256=digest, member=member)
