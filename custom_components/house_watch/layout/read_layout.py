"""Layout node: read the household's layout text into a map.

In:  the layout text from the settings.
Out: a Layout: the places, the ways between them (and the sensor on each
     door, if it has one), which places are outside, the stairs, cameras,
     windows, which doors are glass, the glass-break sensors, and every
     exit line that couldn't be read.

The text is written for people and for the model, so the rules are few:

* A line starting with # is a heading. Places under a heading with
  "outside" in it are outside.
* A place is a line that starts at the margin and has indented lines under
  it. Its name is everything before " (" or " - ". "off the ground" on that
  line marks a balcony or roof: outside, but not a way in.
* Each indented line is one exit: a direction, a colon, then the place it
  leads to, exactly as that place is named. A sensor's name (or entity id)
  goes in [square brackets]; a door with more than one sensor lists each in
  its own brackets, and they count as the one door. "up" and "down" are
  stairs.
* An exit that leads to no known place is a window if it says "window";
  "off the ground" marks one nobody could climb through, "fixed" one that
  does not open (glass, but not a way in), and "onto" followed by a place
  says which outside place it faces.
* A door that says "glass" after the place it leads to is a glass door.
* "Camera: Name" lines list the cameras that see the place. A sensor in
  [square brackets] on one is that camera's glass-break sensor.
* An exit that starts with a compass direction, up or down but leads to no
  known place is listed as unread, so a misspelt name shows up.
* Anything else indented, such as a note in a sentence, is left alone.

An exit written on either side counts for both. No Home Assistant imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_DIRECTION = 28
OFF_THE_GROUND = "off the ground"
_FIXED = re.compile(r"\bfixed\b", re.IGNORECASE)
_GLASS = re.compile(r"\bglass\b", re.IGNORECASE)
_ONTO = re.compile(r"\bonto (?:the )?(.+)", re.IGNORECASE)
STAIRS = {"up", "down"}
_COMPASS = {"n", "ne", "e", "se", "s", "sw", "w", "nw", "north", "east", "south", "west"} | STAIRS
_SENSOR = re.compile(r"\[([^\]]+)\]")
_NAME_END = re.compile(r" \(| - ")


@dataclass(slots=True)
class Window:
    """One window: its sensor's name if it has one, and whether someone could climb in."""

    sensor: str | None
    reachable: bool
    opens: bool = True  # False for a fixed pane: glass, but nobody opens it
    onto: str | None = None  # the outside place it faces, when the text says


@dataclass(slots=True)
class Layout:
    """The house as a map."""

    ways: dict[str, dict[str, str | None]] = field(default_factory=dict)  # place -> neighbour -> sensor name
    outside: set[str] = field(default_factory=set)
    raised: set[str] = field(default_factory=set)  # outside but off the ground
    stairs: set[frozenset[str]] = field(default_factory=set)
    cameras: dict[str, list[str]] = field(default_factory=dict)
    windows: dict[str, list[Window]] = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)  # exit lines that led nowhere known
    also: dict[str, str] = field(default_factory=dict)  # a door's second sensor -> the name the door goes by
    glass: set[frozenset[str]] = field(default_factory=set)  # the ways that are glass doors
    hears: dict[str, str] = field(default_factory=dict)  # a glass-break sensor's name -> its camera

    def doors(self) -> dict[str, tuple[str, str]]:
        """Every sensor on a way between two places: sensor name -> the two places."""
        found: dict[str, tuple[str, str]] = {}
        for place, exits in self.ways.items():
            for neighbour, sensor in exits.items():
                if sensor:
                    found.setdefault(sensor, (place, neighbour))
        return found

    def sensors(self) -> list[str]:
        """Every sensor name in the text: doors, their second sensors, windows, then glass-break sensors."""
        on_windows = [w.sensor for ws in self.windows.values() for w in ws if w.sensor]
        return list(dict.fromkeys([*self.doors(), *self.also, *on_windows, *self.hears]))

    def seen_by(self, camera: str) -> list[str]:
        """The places a camera sees."""
        return [place for place, cameras in self.cameras.items() if camera in cameras]

    def ground(self) -> list[str]:
        """The outside places someone could be standing in."""
        return [p for p in self.ways if p in self.outside and p not in self.raised]


def _blocks(text: str) -> list[tuple[str, bool, list[str]]]:
    """(place line, under an outside heading, its indented lines) for each place."""
    blocks: list[tuple[str, bool, list[str]]] = []
    outside, current = False, None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if raw.lstrip().startswith("#"):
            outside, current = "outside" in raw.lower(), None
        elif raw[0] in " \t":
            if current is not None:
                current[2].append(raw.strip())
        else:
            current = (raw.strip(), outside, [])
            blocks.append(current)
    return [b for b in blocks if b[2]]  # a line with nothing under it is prose


def _name(line: str) -> str:
    return _NAME_END.split(line, maxsplit=1)[0].strip()


def _leads_to(rest: str, names: dict[str, str]) -> str | None:
    """The place this exit names first: the longest place name the text starts with."""
    low = rest.lower()
    fits = [n for n in names if low.startswith(n) and not low[len(n) : len(n) + 1].isalnum()]
    return names[max(fits, key=len)] if fits else None


def read_layout(text: str) -> Layout:
    """Read the layout text. Never raises: what can't be read is listed in `unread`."""
    layout = Layout()
    blocks = _blocks(text or "")
    names = {_name(line).lower(): _name(line) for line, _, _ in blocks}
    for line, outside, _ in blocks:
        place = _name(line)
        layout.ways.setdefault(place, {})
        raised = OFF_THE_GROUND in line.lower()
        if outside or raised:
            layout.outside.add(place)
        if raised:
            layout.raised.add(place)
    for line, _, exits in blocks:
        place = _name(line)
        for exit_line in exits:
            direction, colon, rest = exit_line.partition(":")
            if not colon or len(direction) > MAX_DIRECTION or "[" in direction:
                continue  # a note in a sentence
            rest = rest.strip()
            sensors = [name.strip() for name in _SENSOR.findall(rest)]
            sensor = sensors[0] if sensors else None
            said = _SENSOR.sub("", rest).strip()  # the line without its sensors
            if direction.lower().startswith("camera"):
                camera = re.split(r",| \(", said, maxsplit=1)[0].strip()
                layout.cameras.setdefault(place, []).append(camera)
                layout.hears.update({name: camera for name in sensors if name not in layout.hears})
                continue
            target = _leads_to(said, names)
            if target is None or target == place:
                if "window" in rest.lower():
                    reachable = OFF_THE_GROUND not in rest.lower()
                    faces = _ONTO.search(said)
                    onto = _leads_to(faces.group(1), names) if faces else None
                    layout.windows.setdefault(place, []).append(
                        Window(sensor, reachable, not _FIXED.search(said), onto)
                    )
                elif re.split(r"[\s,-]", direction.strip().lower(), maxsplit=1)[0] in _COMPASS:
                    layout.unread.append(f"{place}: {exit_line}")
                continue  # anything else is a note with a colon in it
            sensor = layout.ways[place].get(target) or sensor  # the name it was first given stands
            layout.ways[place][target] = layout.ways[target][place] = sensor
            layout.also.update({other: sensor for other in sensors if sensor and other != sensor})
            if direction.strip().lower() in STAIRS:
                layout.stairs.add(frozenset((place, target)))
            if _GLASS.search(said[len(target) :]):
                layout.glass.add(frozenset((place, target)))
    return layout
