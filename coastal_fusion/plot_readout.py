"""Queries of recorded plot data; no interpolation of discrete GOSPA values."""
from bisect import bisect_left, bisect_right
import math


def nearby_publication(times, instant, pixels_per_second, radius=12.):
    """Return a real publication within the horizontal screen-pixel radius."""
    if not times or not math.isfinite(instant) or pixels_per_second <= 0:
        return None
    offset = bisect_left(times, instant)
    indices = range(max(0, offset-1), min(len(times), offset+1))
    index = min(indices, key=lambda index: (abs(times[index]-instant), times[index]))
    return index if abs(times[index]-instant)*pixels_per_second <= radius else None


def age_at(series, instant):
    """Read the right-continuous unit-slope segments, including NaN gaps.

    Duplicate abscissae encode instantaneous incorporation jumps. Selecting the
    last value at that time never draws a diagonal across a rejuvenation event.
    The recorded history extent, deletions and missing attributes bound queries.
    """
    times, values = series
    if not times or not math.isfinite(instant) or instant < times[0] or instant > times[-1]:
        return None
    index = bisect_right(times, instant)-1
    value = values[index]
    return value+instant-times[index] if math.isfinite(value) else None


def ordinary_number(value, *, spanish=False):
    if value is None or not math.isfinite(value):
        return '—'
    text = f'{value:.3f}'
    return text.replace('.', ',') if spanish else text


def recorded_metric_line(rows, field='gospa', order=None):
    """Join recorded values, breaking at missing reference or execution changes.

    Costs with different p have different units and cannot share one view.
    NaN separators are drawing instructions, never added metric results.
    """
    xs, ys = [], []
    connected, execution = False, None
    for row in rows:
        value = row.get(field)
        valid = (row.get('gospa') is not None and math.isfinite(row['gospa'])
                 and value is not None and math.isfinite(value)
                 and (order is None or row.get('p') == order))
        if not valid:
            connected = False
            continue
        if xs and (not connected or execution != row.get('execution_id')):
            xs.append(math.nan)
            ys.append(math.nan)
        xs.append(row['time'])
        ys.append(value)
        connected, execution = True, row.get('execution_id')
    return xs, ys
