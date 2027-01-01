"""Axis extents, ticks and presentation units for the native analysis canvas."""
from __future__ import annotations

from decimal import Decimal
from itertools import groupby
import math
import sys
import numpy as np


SECONDS = {'ms': .001, 's': 1., 'seconds': 1., 'min': 60., 'h': 3600.}


def pixels(value, interval, width):
    """Linear mapping without forming an overflowing scale or signed span."""
    low, high = interval
    span = high-low
    if not math.isfinite(span):
        return (value*.5-low*.5) * (width / (high*.5-low*.5))
    if span < 1e-290:
        return ((value-low) / span) * width
    return (value-low) * (width/span)


def grid_chunks(rows, window):
    """Limit scratch space to roughly 2 MiB per scalar array for a shared grid."""
    size = max(1, 250000 // max(1, len(rows[0].x[window])))
    for i in range(0, len(rows), size):
        yield rows[i:i+size]


def _bounds(rows, interval):
    for _, shared in groupby(rows, key=lambda r: (id(r.x), r.band, r.source.interval)):
        rows = list(shared)
        window = rows[0].window(interval)
        if not len(rows[0].x[window]):
            continue
        if len(rows) >= 8 and not rows[0].band:
            for block in grid_chunks(rows, window):
                values = np.stack([r.values[0][window] for r in block])
                yield values, values, np.isfinite(values)
        else:
            for row in rows:
                yield row.values[0][window], row.values[-1][window], row.valid[window]


def extent(samples, interval, integer=False):
    """Autoscale on visible *original* samples, without imputing a missing point."""
    low, high = math.inf, -math.inf
    for lower, upper, mask in _bounds(samples, interval):
        if not mask.any():
            continue
        low = min(low, float(np.min(lower, where=mask, initial=math.inf)))
        high = max(high, float(np.max(upper, where=mask, initial=-math.inf)))
    if low > high:
        return None
    margin = (high - low) * .09
    if not math.isfinite(margin):
        margin = high*.09 - low*.09
    if integer:
        margin = max(.5, margin)
    if not margin:
        margin = max(abs(high)*.1, 16*math.ulp(high)) if high else 1.
    # Keep a visible baseline for small positive counts and values near zero.
    left = max(0., low - margin) if low >= 0 else low - margin
    right = high + margin
    return max(-sys.float_info.max, left), min(sys.float_info.max, right)


def _ticks(low, high, target, integer):
    estimate = (high-low) / max(1, target)
    if integer:
        estimate = max(1., estimate)
    magnitude = 10. ** math.floor(math.log10(estimate))
    # Favour half-second or decimal divisions at subsecond zoom. Multiples of
    # 0.3 seconds regularly miss the publication grid (e.g. t = 257).
    choices = (1, 2, 5, 10) if magnitude < 1 else (1, 2, 2.5, 3, 5, 10)
    step = min(magnitude*k for k in choices if magnitude*k >= estimate
               and (not integer or (magnitude*k).is_integer()))
    i, j = math.ceil(low / step - 1e-10), math.floor(high / step + 1e-10)
    if j <= i and not integer:
        step *= .5
        i, j = math.ceil(low / step - 1e-10), math.floor(high / step + 1e-10)
        if j <= i:
            return (low, high), high-low
    return (n*step for n in range(i, j+1)), step


def number(value, spanish, factor=1.):
    """Use the shortest round-trip decimal representation in inspectors."""
    scaled = float(value)/factor
    if not math.isfinite(scaled) or (value and abs(scaled) < 1e-308):
        text = str(Decimal(str(value))/Decimal(str(factor)))
    else:
        text = str(scaled)
    return text.replace('.', ',') if spanish else text


def ticks(low, high, target, spanish, *, integer=False, clock=False, unit='s'):
    factor = .01 if unit == '%' else SECONDS.get(unit, 1.)
    start, end = float(low)/factor, float(high)/factor
    if (not 1e-280 <= end-start <= 1e280 or max(abs(start), abs(end)) > 1e280
            or end-start < 4*math.ulp(end)):
        # A converted value may exceed the float range even for a finite input.
        # Keep canonical coordinates, only converting the labels in this case.
        for value in (low, 0., high) if low < 0 < high else (low, high):
            yield value, number(value, spanish, factor) + (' s' if clock else '')
        return
    positions, step = _ticks(start, end, target, integer)
    digits = max(0, -math.floor(math.log10(step)))
    if not math.isclose(step, round(step, digits)):
        digits += 1
    for x in positions:
        if clock:
            divisor = 10 ** digits
            seconds, fraction = divmod(round(abs(x)*divisor), divisor)
            hours, seconds = divmod(seconds, 3600)
            minutes, seconds = divmod(seconds, 60)
            label = f'{minutes:02}:{seconds:02}'
            if hours or high >= 3600:
                label = f'{hours:02}:' + label
            if x < 0:
                label = '-' + label
            if digits:
                label += f'.{fraction:0{digits}d}'
        elif x and (abs(x) >= 1e6 or abs(x) < .0001):
            precision = max(2, 1 + math.ceil(math.log10(abs(x)/step)))
            label = f'{x:.{precision}g}'
        else:
            label = f'{x:,.{digits}f}'
        yield x*factor, label.translate(str.maketrans('.,', ',.')) if spanish else label
