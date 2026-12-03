"""Detect stage helper: was anyone seen inside before a door or window to the outside opened?

In:  the observation, the recent timeline, the house's Plan (the layout
     tied to entities), how far back to look, and a way to ask whether a
     place has a motion sensor at all.
Out: one sentence, or nothing when the house has no layout, the thing isn't
     a door or window that leads outside, or Home Assistant has no room by
     that name.

Someone opening a door from the inside walks up to it first, so the room
behind it usually sees them. The room is the inside place the layout gives
for the door, matched by name to the area a motion sensor is in:

* "Movement was seen in Kitchen 20 s before it opened."
* "No movement was seen in Kitchen in the 5 min before it opened."
* "Kitchen has no motion sensor, so nobody would have been seen inside
  before it opened." A room nobody can be seen in must never read as a room
  nobody was in.

This is a fact for the judge to weigh, not a verdict. No Home Assistant
imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..kinds import is_opening, is_presence
from ..layout.match import Plan
from ..layout.sentence import how_long
from ..models import Observation

_ALREADY_OPEN = {"on", "open", "opening"}


def _plain(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def room_behind(plan: Plan, label: str) -> str | None:
    """The inside place behind a door or window that leads outside, or None for anything else."""
    layout = plan.layout
    doors = layout.doors()
    if label in doors:
        inside = [place for place in doors[label] if place not in layout.outside]
        return inside[0] if len(inside) == 1 else None
    for place, panes in layout.windows.items():
        if place not in layout.outside and any(pane.sensor == label for pane in panes):
            return place
    return None


def inside_first(
    obs: Observation,
    timeline: Sequence[Observation],
    plan: Plan,
    window_s: float,
    has_motion_sensor: Callable[[str], bool | None],
) -> list[str]:
    """Whether movement was seen in the room behind this opening just before it."""
    label = plan.label_of.get(obs.entity_id)
    if label is None or not is_opening(obs) or obs.old in _ALREADY_OPEN:
        return []
    room = room_behind(plan, label)
    sensed = has_motion_sensor(room) if room else None
    if room is None or sensed is None:
        return []
    if not sensed:
        return [f"{room} has no motion sensor, so nobody would have been seen inside before it opened."]
    start, wanted = obs.ts - window_s, _plain(room)
    for other in reversed(timeline):  # newest first
        if other.ts < start:
            break
        if other.ts <= obs.ts and is_presence(other) and _plain(other.area_name) == wanted:
            return [f"Movement was seen in {room} {how_long(obs.ts - other.ts)} before it opened."]
    return [f"No movement was seen in {room} in the {how_long(window_s)} before it opened."]
