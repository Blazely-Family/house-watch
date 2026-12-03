"""Layout node: what the map says about one door or window opening, in words.

In:  a Layout, the sensor that just opened, the other doors that opened in
     the minutes before (newest first), and the doors standing open now.
Out: up to three short sentences for the judge:

* where it is: "Shed Door leads outside: Shed to Yard. Cameras that see
  Yard: Yard."
* whether a walk from an earlier door fits: "A walk from Back Door (opened
  40 s earlier) to here fits: through Hall and Kitchen, staying inside."
  or "No walk from Back Door (40 s earlier) to here fits: every way needs
  another sensored door that stayed shut (the easiest needs Side Door)."
* when no walk fits, how someone outside would have to get here: "From
  outside, it can only be reached through Back Door or Side Door or an
  unsensored window in Study. None of those doors opened in the last 5 min."
  A way in that did open, or is standing open, is named instead.

These are facts from the map, checked exactly. What they mean (the same
person walking through, two people, someone already inside) is left to the
judge. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .read_layout import Layout
from .ways import Way, way_in, way_that_fits, ways_between

MAX_EARLIER = 3
MAX_NAMED = 3  # more doors or rooms than this are counted, not named


@dataclass(slots=True)
class Opened:
    """Another door that opened before the one being looked at."""

    sensor: str
    ago: float  # seconds earlier


def listed(items: list[str], last: str = "and") -> str:
    """'A', 'A and B', 'A, B and C'."""
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} {last} {items[-1]}"


def how_long(seconds: float) -> str:
    """'40 s' or '3 min'."""
    return f"{round(seconds)} s" if seconds < 90 else f"{round(seconds / 60)} min"


def describe(way: Way, called: Mapping[str, str] | None = None) -> str:
    """One way in words: the places, inside or out, stairs, and the doors it passes."""
    called = called or {}
    if len(way.places) == 1:
        text = f"both doors are on {way.places[0]}"
    else:
        text = f"through {listed(way.places)}, {'staying inside' if way.inside else 'going outside'}"
    if way.stairs:
        text += ", using the stairs"
    if way.sensors:
        text += f", by way of {listed([called.get(s, s) for s in way.sensors])}"
    return text


def where_line(layout: Layout, sensor: str, called: Mapping[str, str] | None = None) -> str | None:
    """Where this door or window is, and the cameras that see the outside of it."""
    name = (called or {}).get(sensor, sensor)
    doors = layout.doors()
    if sensor not in doors:
        for place, panes in layout.windows.items():
            for pane in panes:
                if pane.sensor == sensor:
                    reach = "which someone outside could reach" if pane.reachable else "off the ground"
                    return f"{name} is a window in {place}, {reach}."
        return None
    a, b = doors[sensor]
    out = [p for p in (a, b) if p in layout.outside]
    if not out:
        return f"{name} is an inside door, between {a} and {b}."
    if len(out) == 2:
        text = f"{name} is outside, between {a} and {b}."
    else:
        inside = b if out[0] == a else a
        height = ", which is off the ground" if out[0] in layout.raised else ""
        text = f"{name} leads outside: {inside} to {out[0]}{height}."
    cameras = list(dict.fromkeys(c for place in out for c in layout.cameras.get(place, [])))
    if cameras:
        text += f" Cameras that see {listed(out)}: {listed(cameras)}."
    return text


def _walk_line(
    layout: Layout, sensor: str, earlier: list[Opened], standing_open: set[str], called: Mapping[str, str]
) -> tuple[str | None, bool]:
    """(the sentence about a walk from an earlier door, whether one fits)."""
    doors = layout.doors()
    tried = [o for o in earlier if o.sensor in doors and o.sensor != sensor][:MAX_EARLIER]
    if not tried:
        return None, False
    between: set[str] = set()
    for opened in tried:  # newest first: the doors nearer in time count as opened in between
        way = way_that_fits(layout, opened.sensor, sensor, between | standing_open)
        if way is not None:
            name = called.get(opened.sensor, opened.sensor)
            return (
                f"A walk from {name} (opened {how_long(opened.ago)} earlier) to here fits: {describe(way, called)}.",
                True,
            )
        between.add(opened.sensor)
    names = [f"{called.get(o.sensor, o.sensor)} ({how_long(o.ago)} earlier)" for o in tried]
    text = f"No walk from {listed(names, 'or')} to here fits: every way needs another sensored door that stayed shut"
    easiest = ways_between(layout, tried[0].sensor, sensor)
    shut = [called.get(s, s) for s in (easiest[0].sensors if easiest else []) if s not in standing_open]
    if shut:
        text += f" (the easiest needs {listed(shut)})"
    return text + ".", False


def _way_in_line(
    layout: Layout,
    sensor: str,
    earlier: list[Opened],
    standing_open: set[str],
    window_s: float,
    called: Mapping[str, str],
) -> str | None:
    """How someone outside would have to get to this inside door, and whether any of that happened."""
    found = way_in(layout, sensor)
    if found is None or found.perimeter:
        return None
    if found.free is not None:
        return f"From outside, it can be reached without opening any sensored door: {describe(found.free, called)}."
    if not found.doors and not found.windows and not found.watched_windows:
        return "From outside, nobody can reach it without opening at least two other sensored doors."
    parts = []
    if found.doors:
        doors = [called.get(d, d) for d in found.doors]
        parts.append(
            f"through {listed(doors, 'or')}"
            if len(doors) <= MAX_NAMED
            else f"through one of {len(doors)} outside doors"
        )
    if found.windows:
        rooms = listed(found.windows, "or") if len(found.windows) <= MAX_NAMED else f"{len(found.windows)} rooms"
        parts.append(f"an unsensored window in {rooms}")
    text = f"From outside, it can only be reached {listed(parts, 'or')}." if parts else ""
    ago = {o.sensor: o.ago for o in earlier}
    ways_in = [*found.doors, *found.watched_windows]
    did = [f"{called.get(s, s)} opened {how_long(ago[s])} earlier" for s in ways_in if s in ago]
    did += [f"{called.get(s, s)} is standing open" for s in ways_in if s in standing_open and s not in ago]
    if did:
        text += f" {listed(did)}."
    elif found.doors:
        text += f" None of those doors opened in the last {how_long(window_s)}."
    return text.strip() or None


def route_lines(
    layout: Layout,
    sensor: str,
    earlier: list[Opened],
    standing_open: set[str],
    window_s: float,
    called: Mapping[str, str] | None = None,
) -> list[str]:
    """The sentences for one opening. `earlier` is newest first; `called` maps sensor names to display names."""
    called = called or {}
    where = where_line(layout, sensor, called)
    if where is None:
        return []
    lines = [where]
    if sensor not in layout.doors():
        return lines
    walk, fits = _walk_line(layout, sensor, earlier, standing_open, called)
    if walk:
        lines.append(walk)
    if not fits:
        way_in_text = _way_in_line(layout, sensor, earlier, standing_open, window_s, called)
        if way_in_text:
            lines.append(way_in_text)
    return lines
