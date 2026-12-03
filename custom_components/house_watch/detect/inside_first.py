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

A room with no motion sensor of its own is still walked into from somewhere,
so the rooms one step from it on the layout stand in for it:

* "Dining Room has no motion sensor of its own, but movement was seen next
  door in Lounge 40 s before it opened."
* "Dining Room has no motion sensor of its own, and no movement was seen
  next door in Lounge or Hall in the 5 min before it opened."
* "Neither Landing nor the rooms next to it have a motion sensor, so nobody
  would have been seen inside before it opened." A room nobody can be seen
  in must never read as a room nobody was in.

This is a fact for the judge to weigh, not a verdict. No Home Assistant
imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..kinds import is_opening, is_presence
from ..layout.match import Plan
from ..layout.sentence import how_long, listed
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


def rooms_next_door(plan: Plan, room: str) -> list[str]:
    """The inside places one step from this room on the layout."""
    layout = plan.layout
    return [place for place in layout.ways.get(room, {}) if place not in layout.outside]


def _last_seen(
    obs: Observation, timeline: Sequence[Observation], rooms: list[str], window_s: float
) -> tuple[str, float] | None:
    """The newest movement in any of these rooms before the opening: (room, seconds earlier)."""
    start, wanted = obs.ts - window_s, {_plain(room): room for room in rooms}
    for other in reversed(timeline):  # newest first
        if other.ts < start:
            break
        if other.ts <= obs.ts and is_presence(other) and _plain(other.area_name) in wanted:
            return wanted[_plain(other.area_name)], obs.ts - other.ts
    return None


def inside_first(
    obs: Observation,
    timeline: Sequence[Observation],
    plan: Plan,
    window_s: float,
    has_motion_sensor: Callable[[str], bool | None],
) -> list[str]:
    """Whether movement was seen in the room behind this opening, or next door to it, just before it."""
    label = plan.label_of.get(obs.entity_id)
    if label is None or not is_opening(obs) or obs.old in _ALREADY_OPEN:
        return []
    room = room_behind(plan, label)
    if room is None:
        return []
    sensed = has_motion_sensor(room)
    if sensed:
        seen = _last_seen(obs, timeline, [room], window_s)
        if seen:
            return [f"Movement was seen in {room} {how_long(seen[1])} before it opened."]
        return [f"No movement was seen in {room} in the {how_long(window_s)} before it opened."]
    next_door = rooms_next_door(plan, room)
    watched = [place for place in next_door if has_motion_sensor(place)]
    if watched:
        seen = _last_seen(obs, timeline, watched, window_s)
        if seen:
            return [
                f"{room} has no motion sensor of its own, but movement was seen next door in {seen[0]} "
                f"{how_long(seen[1])} before it opened."
            ]
        return [
            f"{room} has no motion sensor of its own, and no movement was seen next door in "
            f"{listed(watched, 'or')} in the {how_long(window_s)} before it opened."
        ]
    if sensed is None:
        return []  # no room of that name in Home Assistant, and nothing next door to go by
    if next_door:
        return [
            f"Neither {room} nor the rooms next to it have a motion sensor, so nobody would have been seen "
            "inside before it opened."
        ]
    return [f"{room} has no motion sensor, so nobody would have been seen inside before it opened."]
