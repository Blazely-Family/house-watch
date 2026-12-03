"""Detect stage helper: what the layout says about a door or window that just opened.

In:  the observation, the recent timeline, the house's Plan (the layout
     tied to entities, layout/match.py), how far back to look, and a way to
     ask whether an entity is open right now.
Out: the sentences from layout/sentence.py, or nothing when the house has
     no layout, the thing isn't in it, or it isn't an opening.

This is the only place the layout meets live events: it turns entities into
the names used in the layout and back. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..kinds import is_opening
from ..layout.match import Plan
from ..layout.sentence import Opened, route_lines
from ..models import Observation

_ALREADY_OPEN = {"on", "open", "opening"}


def route_facts(
    obs: Observation,
    timeline: Sequence[Observation],
    plan: Plan,
    window_s: float,
    is_open: Callable[[str], bool],
) -> list[str]:
    """What the map says about this opening: where it is, and whether a walk from an earlier door fits."""
    label = plan.label_of.get(obs.entity_id)
    if label is None or not is_opening(obs) or obs.old in _ALREADY_OPEN:
        return []
    start = obs.ts - window_s
    earlier: dict[str, Opened] = {}
    for other in reversed(timeline):  # newest first
        if other.ts < start:
            break
        other_label = plan.label_of.get(other.entity_id)
        if other_label in (None, label) or other.ts > obs.ts or not is_opening(other):
            continue  # not in the layout, or this same door's other sensor
        earlier.setdefault(other_label, Opened(other_label, obs.ts - other.ts))
    standing = {name for entity_id, name in plan.label_of.items() if name != label and is_open(entity_id)}
    return route_lines(plan.layout, label, list(earlier.values()), standing, window_s, plan.called)
