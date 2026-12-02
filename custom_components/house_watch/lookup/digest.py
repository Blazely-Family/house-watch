"""Lookup helpers: boil many entities' history down to "what happened".

No Home Assistant imports. Points are (timestamp, state) pairs, oldest
first. A first point at or before `start` is the state the thing was
already in; every point after `start` is a change.

* kind_of:       which part of the digest an entity belongs in, from its
                 shape (domain, device class), never its name.
* activity:      how many times one thing opened or came on, when first and
                 last, for how long in total, and whether it still is.
* event_times:   when an event entity fired.
* changes:       for anything else: how many times it changed, and to what.
* offline:       how long a thing was unavailable, counting only stretches
                 long enough to matter (a restart blips everything).
* still_stretch: the longest stretch in which nothing in a list of moments
                 happened.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..const import OPENING_DEVICE_CLASSES, PRESENCE_DEVICE_CLASSES

Point = tuple[float, str]

OPENING = "opening"
LOCK = "lock"
MOVEMENT = "movement"
SAFETY = "safety"
EVENT = "event"
OTHER = "other"

SAFETY_DEVICE_CLASSES = {"smoke", "gas", "carbon_monoxide", "moisture", "safety", "tamper", "problem", "heat"}
ACTIVE_STATES = {"on", "open", "opening", "closing", "unlocked", "unlocking"}
NOT_A_STATE = {"unavailable", "unknown"}
OFFLINE_MIN_SECONDS = 300
STILL_MIN_SECONDS = 3600


def kind_of(entity_id: str, device_class: str | None) -> str | None:
    """The digest section for this entity, or None when it has none (readings)."""
    domain = entity_id.split(".", 1)[0]
    if domain == "sensor":
        return None
    if domain == "event":
        return EVENT
    if domain == "lock":
        return LOCK
    if domain == "siren":
        return SAFETY
    if domain == "cover":
        return OPENING if device_class in OPENING_DEVICE_CLASSES or device_class is None else OTHER
    if domain == "binary_sensor":
        if device_class in OPENING_DEVICE_CLASSES:
            return OPENING
        if device_class in PRESENCE_DEVICE_CLASSES or "person" in entity_id:
            return MOVEMENT
        if device_class in SAFETY_DEVICE_CLASSES:
            return SAFETY
    return OTHER


@dataclass(slots=True)
class Activity:
    """How one thing was active (open, on, unlocked) over the period."""

    times: int = 0  # times it became active during the period
    moments: list[float] = field(default_factory=list)  # when
    seconds: float = 0.0  # active in total, within the period
    now: bool = False  # still active at the end

    @property
    def any(self) -> bool:
        """True when it was active at any point in the period."""
        return self.times > 0 or self.seconds > 0


def real_states(points: list[Point]) -> list[Point]:
    """The points without unavailable and unknown, so a dropout doesn't count as a change."""
    return [p for p in points if p[1] not in NOT_A_STATE]


def activity(points: list[Point], start: float, stop: float) -> Activity:
    """Count the times this thing became active, and for how long."""
    out = Activity()
    since: float | None = None
    for ts, state in real_states(points):
        active = state in ACTIVE_STATES
        if active and since is None:
            since = max(ts, start)
            if ts > start:
                out.times += 1
                out.moments.append(ts)
        elif not active and since is not None:
            out.seconds += max(ts, start) - since
            since = None
    if since is not None:
        out.seconds += stop - since
        out.now = True
    return out


def event_times(points: list[Point], start: float) -> list[float]:
    """When an event entity fired: each new state after the start is one event.

    An event entity's state is the time it last fired, and a restart writes
    that same state back, so a state equal to the one before isn't an event.
    """
    fired, before = [], None
    for ts, state in real_states(points):
        if ts > start and state != before:
            fired.append(ts)
        before = state
    return fired


def changes(points: list[Point], start: float) -> tuple[int, str | None]:
    """(how many times it changed after the start, the state it ended in)."""
    real = real_states(points)
    count = sum(1 for (_, a), (ts, b) in zip(real, real[1:], strict=False) if ts > start and a != b)
    return count, real[-1][1] if real else None


def offline(points: list[Point], start: float, stop: float) -> tuple[float, bool]:
    """(seconds unavailable in stretches that matter, still unavailable at the end)."""
    total, since = 0.0, None
    for ts, state in points:
        if state == "unavailable":
            since = max(ts, start) if since is None else since
        elif since is not None:
            lasted = max(ts, start) - since
            total += lasted if lasted >= OFFLINE_MIN_SECONDS else 0.0
            since = None
    if since is not None and stop - since >= OFFLINE_MIN_SECONDS:
        return total + stop - since, True
    return total, False


def still_stretch(moments: list[float], start: float, stop: float) -> tuple[float, float] | None:
    """The longest stretch with none of these moments in it, when it is an hour or more."""
    edges = [start, *sorted(m for m in moments if start <= m <= stop), stop]
    begin, end = max(zip(edges, edges[1:], strict=False), key=lambda gap: gap[1] - gap[0])
    return (begin, end) if end - begin >= STILL_MIN_SECONDS else None
