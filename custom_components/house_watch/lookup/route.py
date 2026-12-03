"""Lookup node: how do you get from one place or door to another?

In:  the house's Plan (the layout tied to entities), and one or two names:
     places or doors, as the layout or Home Assistant calls them.
Out: a dict for the model. With two names: the sensible ways to walk
     between them, each with the places it passes, the sensored doors on
     the way, whether it stays inside and whether it uses the stairs. With
     one name: what that place leads to (or where that door is), its
     cameras, and how someone outside would have to reach it.

Worked out by code from the layout, so the model never has to trace a route
through the text itself (small models invent doors when they try). Reads
nothing but the layout. No Home Assistant imports.
"""

from __future__ import annotations

from typing import Any

from ..layout.match import Plan
from ..layout.sentence import describe, where_line
from ..layout.ways import way_in, ways_between_places

NO_LAYOUT = "No layout has been written in House Watch's Configure yet, so routes can't be worked out."


def _find(plan: Plan, text: str) -> tuple[str, str] | None:
    """('place' or 'door', its name in the layout) for what was asked, or None."""
    want = " ".join(str(text).lower().split())
    doors = plan.layout.doors()
    known = [("place", p, p) for p in plan.layout.ways]
    known += [("door", d, d) for d in doors]
    known += [("door", d, plan.called[d]) for d in doors if d in plan.called]
    known += [("door", d, plan.entity_of[d]) for d in doors if d in plan.entity_of]
    exact = {(kind, name) for kind, name, says in known if says.lower() == want}
    fits = exact or {(kind, name) for kind, name, says in known if want and want in says.lower()}
    return next(iter(fits)) if len(fits) == 1 else None


def _ends(plan: Plan, kind: str, name: str) -> tuple[list[str], set[str]]:
    """(the places to walk from or to, the doors the walk may not use) for one end."""
    if kind == "place":
        return [name], set()
    return list(plan.layout.doors()[name]), {name}


def _unknown(plan: Plan, text: str) -> dict[str, Any]:
    return {
        "error": f"The layout has no single place or door called '{text}'. Ask again with one of these names.",
        "places": list(plan.layout.ways),
        "doors": [plan.called.get(d, d) for d in plan.layout.doors()],
    }


def _about(plan: Plan, kind: str, name: str) -> dict[str, Any]:
    """One place or door on its own."""
    layout = plan.layout
    if kind == "door":
        out: dict[str, Any] = {"door": plan.called.get(name, name), "where": where_line(layout, name, plan.called)}
        found = way_in(layout, name)
        if found is not None and not found.perimeter:
            out["from_outside_first_open_one_of"] = [plan.called.get(d, d) for d in found.doors]
            out["or_climb_through_an_unsensored_window_in"] = found.windows
            if found.free is not None:
                out["reachable_from_outside_without_any_sensored_door"] = describe(found.free, plan.called)
        return out
    return {
        "place": name,
        "outside": name in layout.outside,
        "off_the_ground": name in layout.raised,
        "leads_to": [
            {"place": other, "door_sensor": plan.called.get(sensor, sensor) if sensor else None}
            for other, sensor in layout.ways[name].items()
        ],
        "windows": len(layout.windows.get(name, [])),
        "cameras": layout.cameras.get(name, []),
    }


def find_way(plan: Plan, start: str, end: str | None = None) -> dict[str, Any]:
    """The ways between two places or doors, or what one of them is next to."""
    if plan.empty:
        return {"error": NO_LAYOUT}
    first = _find(plan, start)
    if first is None:
        return _unknown(plan, start)
    if not end:
        return _about(plan, *first)
    last = _find(plan, end)
    if last is None:
        return _unknown(plan, end)
    starts, skip_a = _ends(plan, *first)
    ends, skip_b = _ends(plan, *last)
    ways = ways_between_places(plan.layout, starts, ends, skip_a | skip_b)
    out: dict[str, Any] = {
        "from": plan.called.get(first[1], first[1]),
        "to": plan.called.get(last[1], last[1]),
        "ways": [
            {
                "through": way.places,
                "sensored_doors_on_the_way": [plan.called.get(s, s) for s in way.sensors],
                "stays_inside": way.inside,
                "uses_stairs": way.stairs,
            }
            for way in ways
        ],
    }
    if not ways:
        out["note"] = "The layout shows no way to walk between them."
    return out
