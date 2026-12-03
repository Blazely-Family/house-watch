"""Layout node: the ways to walk between two doors.

In:  a Layout and two door sensors (by the name used in the layout).
Out: ways_between: every sensible way to walk from one to the other, each
     with the places it passes, the other sensored doors it opens, whether
     it stays inside and whether it uses the stairs. The way that stays
     inside comes first: that is how people in the house walk.
     way_that_fits: the way that needs only doors that did open (or are
     standing open), or None when there isn't one.
     way_in: for one door, the outside doors and the windows through which
     someone outside could reach it without opening anything else that has
     a sensor.

A "sensible way" is the cheapest walk for one set of other doors: the one
that stays inside, the one round the outside when both ends open onto it,
then the one opening the fewest other sensored doors, then the next best
once each of those doors is ruled out in turn. Which way
was actually walked isn't guessed: way_that_fits checks the map against the
doors that opened, exactly. No Home Assistant imports.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from .read_layout import Layout

MAX_WAYS = 4
MAX_TRIES = 60
_DOOR_COST = 1000  # one more sensored door is worse than any number of extra rooms


@dataclass(slots=True)
class Way:
    """One way to walk between two doors."""

    places: list[str]
    sensors: list[str]  # the other sensored doors it opens, in order
    inside: bool
    stairs: bool


def _walk(layout: Layout, starts: list[str], ends: set[str], skip: set[str], *, indoors: bool = False) -> Way | None:
    """The cheapest walk from any start to any end, not through the doors in `skip`."""
    outside = layout.outside - layout.raised
    best: dict[str, int] = {}
    came: dict[str, tuple[str, str | None]] = {}
    heap: list[tuple[int, str]] = []
    for place in starts:
        if place in layout.ways and not (indoors and place in outside):
            best[place] = 0
            heapq.heappush(heap, (0, place))
    while heap:
        cost, here = heapq.heappop(heap)
        if cost > best.get(here, cost):
            continue
        if here in ends:
            places, sensors = [here], []
            while places[0] in came:
                before, sensor = came[places[0]]
                places.insert(0, before)
                if sensor:
                    sensors.insert(0, sensor)
            stairs = any(frozenset(pair) in layout.stairs for pair in zip(places, places[1:], strict=False))
            return Way(places, sensors, all(p not in outside for p in places), stairs)
        for neighbour, sensor in layout.ways[here].items():
            if (sensor and sensor in skip) or (indoors and neighbour in outside):
                continue
            step = cost + 1 + (_DOOR_COST if sensor else 0)
            if step < best.get(neighbour, step + 1):
                best[neighbour] = step
                came[neighbour] = (here, sensor)
                heapq.heappush(heap, (step, neighbour))
    return None


def sensible_ways(layout: Layout, starts: list[str], ends: set[str], skip: set[str]) -> list[Way]:
    """Every sensible way from any start to any end, never through the doors in `skip`. Inside ways first."""
    found: dict[tuple[bool, frozenset[str]], Way] = {}

    def add(way: Way | None) -> None:
        if way is not None:
            found.setdefault((way.inside, frozenset(way.sensors)), way)

    add(_walk(layout, starts, ends, skip, indoors=True))
    ground = set(layout.ground())  # between two outside doors, the way round the outside is always worth listing
    add(_walk(layout, [p for p in starts if p in ground], ends & ground, skip))
    ruled_out: list[frozenset[str]] = [frozenset()]
    tries = 0
    while ruled_out and len(found) < MAX_WAYS and tries < MAX_TRIES:
        tries += 1
        ban = ruled_out.pop(0)
        way = _walk(layout, starts, ends, skip | ban)
        if way is None:
            continue
        add(way)
        ruled_out += [ban | {sensor} for sensor in way.sensors]
    return sorted(found.values(), key=lambda w: (not w.inside, len(w.sensors), len(w.places)))


def ways_between(layout: Layout, first: str, then: str) -> list[Way]:
    """Every sensible way to walk from the door `first` to the door `then`, inside ways first."""
    doors = layout.doors()
    if first not in doors or then not in doors or first == then:
        return []
    return sensible_ways(layout, list(doors[first]), set(doors[then]), {first, then})


def way_that_fits(layout: Layout, first: str, then: str, could_pass: set[str]) -> Way | None:
    """A way from the door `first` to the door `then` through no sensored door outside `could_pass`.

    `could_pass` is the doors that opened in between or are standing open.
    None means every way needs a sensored door that stayed shut. The way
    that stays inside is preferred.
    """
    doors = layout.doors()
    if first not in doors or then not in doors or first == then:
        return None
    shut = (set(doors) - could_pass) | {first, then}
    starts, ends = list(doors[first]), set(doors[then])
    return _walk(layout, starts, ends, shut, indoors=True) or _walk(layout, starts, ends, shut)


@dataclass(slots=True)
class WayIn:
    """How someone outside could get to a door."""

    perimeter: bool  # the door itself opens to the outside
    doors: list[str]  # outside doors from which it can be reached with no other sensored door between
    windows: list[str]  # rooms with an unsensored window someone could climb through, likewise
    free: Way | None = None  # a walk in from outside that opens nothing with a sensor at all
    watched_windows: list[str] = field(default_factory=list)  # sensored windows someone could climb through, likewise


def way_in(layout: Layout, then: str) -> WayIn | None:
    """The ways in from outside that lead to the door `then` without opening anything else with a sensor."""
    doors = layout.doors()
    if then not in doors:
        return None
    ground = set(layout.ground())
    ends = set(doors[then])
    if ends & ground:
        return WayIn(True, [], [])
    free = [then]  # walks may not use the door itself

    def reaches(start: str, skip: set[str]) -> bool:
        way = _walk(layout, [start], ends, skip)
        return way is not None and not way.sensors

    first_doors = []
    for sensor, (a, b) in doors.items():
        if sensor == then or not ({a, b} & ground) or {a, b} <= ground:
            continue
        indoors_side = b if a in ground else a
        if reaches(indoors_side, {*free, sensor}):
            first_doors.append(sensor)
    windows = [
        place
        for place, panes in layout.windows.items()
        if place not in ground
        and any(w.reachable and w.opens and not w.sensor for w in panes)
        and reaches(place, set(free))
    ]
    watched = [
        w.sensor
        for place, panes in layout.windows.items()
        if place not in ground and reaches(place, set(free))
        for w in panes
        if w.reachable and w.opens and w.sensor
    ]
    free_way = _walk(layout, sorted(ground), ends, set(free))
    free_way = free_way if free_way is not None and not free_way.sensors else None
    return WayIn(False, first_doors, windows, free_way, watched)


def ways_between_places(layout: Layout, starts: list[str], ends: list[str], skip: set[str]) -> list[Way]:
    """The sensible ways between two sets of places, for "how do you get from A to B"."""
    starts = [p for p in starts if p in layout.ways]
    goals = {p for p in ends if p in layout.ways}
    if not starts or not goals:
        return []
    return sensible_ways(layout, starts, goals, skip)
