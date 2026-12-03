"""Detect stage helper: what the layout says when a camera hears glass break.

In:  the observation, the recent timeline, the house's Plan (the layout
     tied to entities, layout/match.py), how far back to look, and a way to
     ask whether an entity is open right now.
Out: the sentences from layout/glass.py, or nothing when the house has no
     layout, the entity isn't a glass-break sensor named on a Camera line,
     or it isn't turning on.

Like detect/route.py, it only turns entities into the names used in the
layout and back. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from ..kinds import is_opening
from ..layout.glass import glass_lines
from ..layout.match import Plan
from ..models import Observation


def glass_facts(
    obs: Observation,
    timeline: Sequence[Observation],
    plan: Plan,
    window_s: float,
    is_open: Callable[[str], bool],
) -> list[str]:
    """What the map says about this glass break: which camera heard it, the glass there, and what opened."""
    label = plan.label_of.get(obs.entity_id)
    if label not in plan.layout.hears or obs.new != "on" or obs.old == "on":
        return []
    start = obs.ts - window_s
    ago: dict[str, float] = {}
    for other in reversed(timeline):  # newest first
        if other.ts < start:
            break
        other_label = plan.label_of.get(other.entity_id)
        if other_label is not None and other.ts <= obs.ts and is_opening(other):
            ago.setdefault(other_label, obs.ts - other.ts)
    standing = {name for entity_id, name in plan.label_of.items() if is_open(entity_id)}
    return glass_lines(plan.layout, label, ago, standing, window_s, plan.called)
