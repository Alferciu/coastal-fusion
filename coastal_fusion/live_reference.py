"""Write independent Simulator samples on a live recording's publication grid."""

from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import sqlite3

from .geometry import enu_to_wgs84, wgs84_to_enu


@dataclass(frozen=True)
class ReferenceRecording:
    path: Path
    origin: tuple[float, float, float]
    grid_start: float
    period: float
    execution_id: str | None
    realtime_anchor: float | None


def reference_in_frame(points, origin, destination, stamp, execution_id):
    """Express detached truth points in the recording or display coordinate frame."""
    if origin == destination:
        return tuple(replace(point, time=stamp, execution_id=execution_id) for point in points)
    converted = []
    for point in points:
        east, speed_east, north, speed_north = point.state
        location = enu_to_wgs84(east, north, *origin)
        next_location = enu_to_wgs84(east + speed_east, north + speed_north, *origin)
        x, y = wgs84_to_enu(*location, *destination)
        next_x, next_y = wgs84_to_enu(*next_location, *destination)
        converted.append(replace(point, time=stamp, execution_id=execution_id,
                                 state=(x, next_x - x, y, next_y - y)))
    return tuple(converted)


class LiveReferenceWriter:
    """Use a separate connection. The tracker never reads these samples."""

    def __init__(self):
        self.path = None
        self.connection = None
        self.last_stamp = None
        self.error = ""

    def save(self, target, origin, *, local_start, local_end, offset, truth_at):
        if target.path != self.path:
            self.close()
            self.path = target.path
        if self.error:
            return
        start = target.grid_start
        lower = local_start + offset
        if self.last_stamp is not None:
            lower = max(lower, self.last_stamp + target.period)
        index = max(0, math.ceil((lower - start - 1e-8) / target.period))
        rows = []
        while (stamp := round(start + index * target.period, 6)) <= local_end + offset + 1e-8:
            local = round(stamp - offset, 6)
            points = reference_in_frame(truth_at(local), origin, target.origin, stamp, target.execution_id)
            rows.append((stamp, json.dumps([asdict(point) for point in points], ensure_ascii=False)))
            index += 1
        if not rows:
            return
        try:
            if self.connection is None:
                # The receiver creates and owns the recording. Never recreate
                # a file that has been closed and deleted by the operator.
                self.connection = sqlite3.connect(target.path.as_uri() + "?mode=rw", uri=True,
                                                  timeout=2, check_same_thread=False)
                self.connection.execute("CREATE TABLE IF NOT EXISTS live_reference(time REAL PRIMARY KEY, truth TEXT NOT NULL)")
            with self.connection:
                self.connection.executemany("INSERT OR IGNORE INTO live_reference VALUES (?,?)", rows)
            self.last_stamp = rows[-1][0]
        except sqlite3.Error as error:
            self.close()
            self.path, self.error = target.path, str(error)

    def close(self):
        if self.connection is not None:
            self.connection.close()
        self.path = self.connection = self.last_stamp = None
        self.error = ""
