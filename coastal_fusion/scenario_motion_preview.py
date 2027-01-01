"""Read-only nominal paths computed with the Simulator's motion models."""

from dataclasses import replace
import math

from .simulation import ControlledWorld


_MOVEMENT_ACTIONS = frozenset({"course", "target", "stop"})
_MAX_PREVIEW_MOTION_STEPS = 12_000
_MAX_PREVIEW_SCHEDULE_SCANS = 2_000_000


def timed_movement_controls(config, vessel_id):
    """Return the vessel's movement commands in scenario order."""
    return tuple(
        event for event in config.control_events
        if event["vessel_id"] == vessel_id and event["action"] in _MOVEMENT_ACTIONS
    )


def nominal_preview_supported(config):
    """Bound the work of a map preview without changing the model time step."""
    if not math.isfinite(config.duration) or not math.isfinite(config.truth_step) or config.truth_step < 1e-6:
        return False
    created = [event["vessel"] for event in config.control_events if event["action"] == "create"]
    vessels = len(config.vessels) + len(created)
    boundaries = len(config.control_events) + sum(
        len(vessel.manoeuvres) + bool(vessel.birth_time) for vessel in config.vessels
    ) + sum(len(vessel.get("manoeuvres", ())) for vessel in created)
    steps = config.duration / config.truth_step + boundaries + 2
    return (vessels * steps <= _MAX_PREVIEW_MOTION_STEPS
            and boundaries * steps <= _MAX_PREVIEW_SCHEDULE_SCANS)


def nominal_paths(config):
    """Sample programmed movement up to the configured duration, without noise.

    All vessels and controls remain in the private world because their event
    times can split a bounded turn or acceleration step for another vessel.
    """
    if not nominal_preview_supported(config):
        return {}
    commanded = {event["vessel_id"] for event in config.control_events
                 if event["action"] in _MOVEMENT_ACTIONS and event["time"] <= config.duration}
    selected = [
        vessel.truth_id for vessel in config.vessels
        if vessel.birth_time <= config.duration and (
            any(command["time"] <= config.duration for command in vessel.manoeuvres)
            or vessel.truth_id in commanded
        )
    ]
    if not selected:
        return {}

    controls = [
        {**event, "vessel": {**event["vessel"], "process_noise": 0.0}}
        if event["action"] == "create" else event
        for event in config.control_events
    ]
    nominal = replace(
        config, control_events=controls,
        vessels=[replace(vessel, process_noise=0.0, initial_state=list(vessel.initial_state))
                 for vessel in config.vessels],
    )
    # The desktop Simulator starts the controlled world even for a fixed-duration run.
    world = ControlledWorld(nominal, history_limit=2)
    times = {round(index * config.truth_step, 6)
             for index in range(math.floor(config.duration / config.truth_step) + 1)}
    times.add(config.duration)
    times.update(vessel.birth_time for vessel in nominal.vessels)
    times.update(event["time"] for event in controls if event["action"] not in {"availability", "source_availability"})
    times.update(command["time"] for vessel in nominal.vessels for command in vessel.manoeuvres)
    times.update(command["time"] for event in controls if event["action"] == "create"
                 for command in event["vessel"].get("manoeuvres", ()) if command["time"] >= event["time"])
    paths = {identifier: [] for identifier in selected}
    for stamp in sorted(time for time in times if time <= config.duration):
        for point in world.at(stamp):
            if point.truth_id in paths:
                paths[point.truth_id].append(point)
    return paths
