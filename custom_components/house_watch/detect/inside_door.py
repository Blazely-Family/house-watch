"""Detect stage helper: who could have opened an inside door?

In:  the observation, the house's Plan (the layout tied to entities), and
     how guarded the house is right now, in words and as a yes or no
     (house/guard.py).
Out: one sentence, or nothing when the house has no layout, the thing isn't
     a door between two inside places, or it isn't opening.

An inside door has people on both sides of it whenever the house is lived
in, so the door opening says very little without knowing whether anyone is
home and whether the alarm is set:

* "Right now someone is home, no alarm is armed: anyone inside could have
  opened it."
* "Right now nobody is home, no alarm is armed."
* "Right now someone is home, the alarm is armed (armed night)."

This is a fact for the judge to weigh, not a verdict. No Home Assistant
imports.
"""

from __future__ import annotations

from ..kinds import is_opening
from ..layout.match import Plan
from ..models import Observation

_ALREADY_OPEN = {"on", "open", "opening"}


def inside_door(obs: Observation, plan: Plan, guard: str, lived_in: bool) -> list[str]:
    """For a door between two inside places: the state of the house when it opened."""
    label = plan.label_of.get(obs.entity_id)
    if label is None or not is_opening(obs) or obs.old in _ALREADY_OPEN:
        return []
    ends = plan.layout.doors().get(label)
    if ends is None or any(place in plan.layout.outside for place in ends):
        return []
    if lived_in:
        return [f"Right now {guard}: anyone inside could have opened it."]
    return [f"Right now {guard}."]
