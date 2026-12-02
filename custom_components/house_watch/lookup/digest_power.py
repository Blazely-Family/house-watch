"""Lookup helper: how an appliance ran over a period, from its own meter.

In:  the meter's readings as (timestamp, watts), oldest first, the period,
     and the Load running threshold.
Out: Runs: how many times it started, how long it ran in total, its longest
     run and whether it is running at the end.

It feeds the readings through the same node that decides "started" and
"stopped" live (power/load_state.py), so chat and the watcher agree on
what a run is. No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..power.load_state import STARTED, STOPPED, Load, note_load


@dataclass(slots=True)
class Runs:
    """One appliance's runs over the period."""

    runs: int = 0
    seconds: float = 0.0
    longest: float = 0.0
    now: bool = False


def load_runs(readings: list[tuple[float, float]], start: float, stop: float, threshold: float) -> Runs:
    """Count this appliance's runs. A run already going at the start counts as one."""
    out = Runs()
    loads: dict[str, Load] = {}
    since: float | None = None

    def ended(at: float) -> None:
        lasted = at - since
        out.seconds += lasted
        out.longest = max(out.longest, lasted)

    for ts, watts in readings:
        change = note_load(loads, "load", "load", watts, ts, threshold)
        if change is None:
            continue
        if change.kind == STARTED:
            out.runs += 1
            since = max(ts, start)
        elif change.kind == STOPPED and since is not None:
            ended(max(ts, start))
            since = None
    if since is not None:
        ended(stop)
        out.now = True
    return out
