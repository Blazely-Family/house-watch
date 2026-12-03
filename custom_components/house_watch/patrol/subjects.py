"""Patrol node: the things one look is about. No Home Assistant imports.

In:  the observations behind the digest's lines, the house's Plan (the
     layout tied to entities), the local time, and the conditions that hold
     right now ("nobody home", "wet weather").
Out: the names of the subjects, in the order they came up. These are the
     folders of its notebook: the model is handed the notes filed under them, and
     may file a new note only under one of them.

The list is closed on purpose. A subject is always a real thing in this
house or a fixed stretch of the week, never a phrase the model made up, so the
same thing is always filed in the same place:

* the thing itself, by its name, and the room Home Assistant has it in;
* for a door or window in the layout: the name it goes by there, and the
  places either side of it;
* the stretch of the week it is now ("weekday mornings", "weekend nights");
* each condition that holds right now.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from ..layout.match import Plan
from ..models import Observation

MAX_SUBJECTS = 40
NOBODY_HOME = "nobody home"
WET = "wet weather"
WINDY = "windy weather"


def stretch_of_week(now: datetime) -> str:
    """'weekday mornings', 'weekend nights' and so on: eight stretches cover the week."""
    hour = now.hour
    if hour < 5 or hour >= 22:
        part = "nights"
    elif hour < 12:
        part = "mornings"
    elif hour < 17:
        part = "afternoons"
    else:
        part = "evenings"
    return f"{'weekend' if now.weekday() >= 5 else 'weekday'} {part}"


def _places(plan: Plan, label: str) -> list[str]:
    """The places either side of a door, or the room a window is in."""
    doors = plan.layout.doors()
    if label in doors:
        return list(doors[label])
    return [place for place, panes in plan.layout.windows.items() if any(p.sensor == label for p in panes)]


def subjects_for(shown: Sequence[Observation], plan: Plan, now: datetime, conditions: Sequence[str] = ()) -> list[str]:
    """Every subject this look touches, each once, in the order it came up."""
    names: list[str] = []
    for obs in shown:
        names.append(obs.name)
        label = plan.label_of.get(obs.entity_id)
        if label is not None:
            names.append(plan.called.get(label, label))
            names += _places(plan, label)
        if obs.area_name:
            names.append(obs.area_name)
    once: dict[str, str] = {}
    for name in names:
        once.setdefault(" ".join(name.lower().split()), name)
    return [*list(once.values())[:MAX_SUBJECTS], stretch_of_week(now), *conditions]
