"""Data-only simulator editing helpers; no observation or filter-state access."""
from __future__ import annotations

import math


def simplify_route(points, tolerance_m):
    """Ramer–Douglas–Peucker simplification in local metres, retaining endpoints."""
    tolerance = float(tolerance_m)
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Route tolerance must be a finite non-negative distance.")
    values = []
    for point in points:
        value = (float(point[0]), float(point[1]))
        if not all(math.isfinite(component) for component in value):
            raise ValueError("Route coordinates must be finite.")
        if not values or value != values[-1]:
            values.append(value)
    if len(values) < 3 or tolerance == 0:
        return values
    keep = {0, len(values) - 1}
    stack = [(0, len(values) - 1)]
    while stack:
        first, last = stack.pop()
        x, y = values[first]
        dx, dy = values[last][0] - x, values[last][1] - y
        length_squared = dx * dx + dy * dy
        maximum, chosen = -1.0, None
        for index in range(first + 1, last):
            px, py = values[index]
            ratio = max(0.0, min(1.0, ((px-x)*dx+(py-y)*dy)/length_squared)) if length_squared else 0.0
            distance = math.hypot(px-x-ratio*dx, py-y-ratio*dy)
            if distance > maximum:
                maximum, chosen = distance, index
        if chosen is not None and maximum > tolerance:
            keep.add(chosen)
            stack.extend(((first, chosen), (chosen, last)))
    return [values[index] for index in sorted(keep)]


def editable_positions(configuration):
    """Return anchors of real editable objects, never estimated tracks/reports."""
    positions = {("sensor", s.source_id): (s.east, s.north) for s in configuration.sensors}
    for vessel in configuration.vessels:
        positions[("vessel", vessel.truth_id)] = (vessel.initial_state[0], vessel.initial_state[2])
        positions.update({("waypoint", f"{vessel.truth_id}:{index}"): (point["east"], point["north"])
                          for index, point in enumerate(vessel.waypoints)})
    for annotation in configuration.annotations:
        if annotation.get("points"):
            positions[("annotation", annotation["id"])] = tuple(annotation["points"][0])
    return positions


def translate_editable(configuration, selection, east_delta, north_delta):
    """Translate a selection once; selecting a vessel also translates its route."""
    de, dn = float(east_delta), float(north_delta)
    if not all(math.isfinite(value) for value in (de, dn)):
        raise ValueError("Translation must be finite.")
    selected = {tuple(item) for item in selection}
    known = editable_positions(configuration)
    selected &= known.keys()
    for sensor in configuration.sensors:
        if ("sensor", sensor.source_id) in selected:
            sensor.east += de
            sensor.north += dn
    for vessel in configuration.vessels:
        whole = ("vessel", vessel.truth_id) in selected
        if whole:
            vessel.initial_state[0] += de
            vessel.initial_state[2] += dn
        for index, point in enumerate(vessel.waypoints):
            if whole or ("waypoint", f"{vessel.truth_id}:{index}") in selected:
                point["east"] += de
                point["north"] += dn
    for annotation in configuration.annotations:
        if ("annotation", annotation["id"]) in selected:
            annotation["points"] = [[east+de, north+dn] for east, north in annotation["points"]]
    return sorted(selected)


class PresentationAliases:
    """Stable UI-only aliases; technical IDs remain the values in every signal."""
    def __init__(self):
        self.vessels = {}
        self.names = {}

    def clear(self):
        self.vessels.clear()
        self.names.clear()

    def vessel(self, identifier, display_name=None):
        if not self.vessels:
            self.names.clear()
        if identifier not in self.vessels:
            self.vessels[identifier] = f"SV{len(self.vessels)+1:03d}"
        if display_name is not None:
            self.names[identifier] = display_name
        display_name = self.names.get(identifier, "")
        alias = self.vessels[identifier]
        return display_name if display_name else alias

