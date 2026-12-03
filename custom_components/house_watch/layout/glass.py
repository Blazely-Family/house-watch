"""Layout node: what glass a camera that heard glass break could have heard, in words.

In:  a Layout, the glass-break sensor that fired (the name in [square
     brackets] on a Camera line), how long ago each door or window in the
     layout last opened, and the ones standing open now.
Out: up to three short sentences for the judge:

* which camera heard it and what it sees: "It was heard by the Yard camera,
  which sees Yard."
* the door and window glass there: "Door and window glass there: Deck Door,
  Kitchen Window, a window in Study with no sensor and a fixed pane in
  Hall." Glass doors that touch those places, windows in them, and windows
  the text says face onto them. Or that there is none.
* whether any of it opened: "None of those with a sensor opened in the last
  5 min; a sensor shows a door or window opening, not its glass breaking."
  One that did open, or is standing open, is named instead.

Facts from the map only. Whether it was a window, a dropped bottle or a
passing truck is left to the judge. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .read_layout import Layout
from .sentence import how_long, listed

MAX_PANES = 6  # more glass than this is named up to here, and the rest counted


@dataclass(slots=True)
class Pane:
    """One piece of door or window glass."""

    room: str  # the room behind it
    sensor: str | None  # the sensor on it, if it has one
    door: bool
    opens: bool = True


def glass_at(layout: Layout, places: Iterable[str]) -> list[Pane]:
    """The glass doors touching these places, the windows in them, and the windows that face onto them."""
    spots = set(places)
    panes: list[Pane] = []
    done: set[frozenset[str]] = set()
    for place, exits in layout.ways.items():
        for neighbour, sensor in exits.items():
            way = frozenset((place, neighbour))
            if way in done or way not in layout.glass or not (way & spots):
                continue
            done.add(way)
            inside = [p for p in (place, neighbour) if p not in layout.outside]
            panes.append(Pane((inside or [place])[0], sensor, door=True))
    for room, windows in layout.windows.items():
        panes += [Pane(room, w.sensor, False, w.opens) for w in windows if room in spots or w.onto in spots]
    return panes


def _in_words(pane: Pane, called: Mapping[str, str]) -> str:
    if pane.sensor:
        return called.get(pane.sensor, pane.sensor)
    if pane.door:
        return f"a glass door into {pane.room} with no sensor"
    return f"a window in {pane.room} with no sensor" if pane.opens else f"a fixed pane in {pane.room}"


def glass_lines(
    layout: Layout,
    sensor: str,
    ago: Mapping[str, float],
    standing_open: set[str],
    window_s: float,
    called: Mapping[str, str] | None = None,
) -> list[str]:
    """The sentences for one glass-break sensor firing. `ago` maps a sensor name to seconds since it opened."""
    called = called or {}
    camera = layout.hears.get(sensor)
    if camera is None:
        return []
    places = layout.seen_by(camera)
    lines = [f"It was heard by the {camera} camera, which sees {listed(places)}."]
    panes = glass_at(layout, places)
    if not panes:
        return [*lines, "No door or window glass in the layout is there."]
    named = [_in_words(pane, called) for pane in panes]
    if len(named) > MAX_PANES:
        named = [*named[:MAX_PANES], f"{len(named) - MAX_PANES} more"]
    lines.append(f"Door and window glass there: {listed(named)}.")
    watched = list(dict.fromkeys(p.sensor for p in panes if p.sensor))
    did = [f"{called.get(s, s)} opened {how_long(ago[s])} earlier" for s in watched if s in ago]
    did += [f"{called.get(s, s)} is standing open" for s in watched if s in standing_open and s not in ago]
    if did:
        lines.append(f"{listed(did)}.")
    elif watched:
        lines.append(
            f"None of those with a sensor opened in the last {how_long(window_s)}; "
            "a sensor shows a door or window opening, not its glass breaking."
        )
    return lines
