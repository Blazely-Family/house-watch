"""Power node: is this appliance running?

In:  the loads kept in memory, one reading from an appliance's own meter
     (entity, name, watts, time) and the Load running threshold.
Out: a LoadChange ("started", "stopped" or "running long"), or None when
     nothing changed.

A load starts when it reaches the threshold and stops when it falls below
half of it, so a reading that hovers at the threshold doesn't flap. The
peak and the run time are reported when it stops. When the caller knows how
long this load usually runs, a run past twice that (and at least ten
minutes) is reported once as "running long".
"""

from __future__ import annotations

from dataclasses import dataclass

STARTED = "started"
STOPPED = "stopped"
RUNNING_LONG = "running long"
STOP_FACTOR = 0.5
LONG_FACTOR = 2.0
LONG_MIN_SECONDS = 600


@dataclass(slots=True)
class Load:
    """One appliance, as last seen."""

    name: str
    running: bool = False
    since: float = 0.0  # when it entered this state
    watts: float = 0.0  # latest reading
    peak: float = 0.0  # highest reading this run
    long_flagged: bool = False  # "running long" already reported this run


@dataclass(slots=True)
class LoadChange:
    """An appliance started or stopped."""

    entity_id: str
    name: str
    kind: str  # STARTED, STOPPED or RUNNING_LONG
    ts: float
    watts: float  # at the start, or the peak of the run
    seconds: float = 0.0  # how long the run has lasted (not for started)
    was_since: float | None = None  # when the state it left began (None if never seen)


def note_load(
    loads: dict[str, Load],
    entity_id: str,
    name: str,
    watts: float,
    ts: float,
    threshold: float,
    usual_seconds: float | None = None,
) -> LoadChange | None:
    """Update the load with this reading; say so if it started, stopped or has run too long."""
    first = entity_id not in loads
    load = loads.setdefault(entity_id, Load(name=name, since=ts))
    load.name = name
    load.watts = watts
    if not load.running and watts >= threshold:
        was_since = None if first else load.since
        load.running, load.since, load.peak, load.long_flagged = True, ts, watts, False
        return LoadChange(entity_id, name, STARTED, ts, watts, was_since=was_since)
    if load.running:
        load.peak = max(load.peak, watts)
        if watts < threshold * STOP_FACTOR:
            change = LoadChange(entity_id, name, STOPPED, ts, load.peak, seconds=ts - load.since, was_since=load.since)
            load.running, load.since, load.peak = False, ts, 0.0
            return change
        ran = ts - load.since
        if usual_seconds and not load.long_flagged and ran >= max(LONG_MIN_SECONDS, usual_seconds * LONG_FACTOR):
            load.long_flagged = True
            return LoadChange(entity_id, name, RUNNING_LONG, ts, load.peak, seconds=ran, was_since=load.since)
    return None


def running_now(loads: dict[str, Load]) -> list[str]:
    """The loads running now, as "Name (1,234 W)", biggest first."""
    on = sorted((load for load in loads.values() if load.running), key=lambda load: -load.watts)
    return [f"{load.name} ({load.watts:,.0f} W)" for load in on]
