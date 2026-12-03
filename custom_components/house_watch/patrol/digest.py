"""Patrol node: turn what was seen into the lines the model reads.

In:  what was seen since the last look (patrol/feed.py), and a clock that
     turns a timestamp into local time.
Out: a Digest: one line per thing that happened, oldest first, with the
     facts code worked out indented underneath; one sentence summing up
     what was left out as routine; and the things the lines are about.

Nothing is judged here. Three things keep it short enough to read:

* the same thing happening again is folded into its first line ("3 times,
  last 16:55:10"), keeping the facts from the first time;
* movement stopping is dropped: movement starting already said it;
* something that happens at this hour on most days, that code has nothing
  to say about and no detector picked out, is counted in the routine
  sentence, not listed. A door, gate or window opening is always listed.

No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from ..const import OPENING_DEVICE_CLASSES, PRESENCE_DEVICE_CLASSES
from ..kinds import is_opening, is_presence
from ..models import Observation
from .feed import Seen

ROUTINE_SHARE = 0.5  # happens at this hour on at least half of comparable days
MAX_LINES = 60
MAX_ROUTINE_NAMED = 5


@dataclass(slots=True)
class Digest:
    """What the model is shown for one look."""

    lines: list[str] = field(default_factory=list)  # one per thing, oldest first
    facts: list[list[str]] = field(default_factory=list)  # the facts under each line
    shown: list[Observation] = field(default_factory=list)  # the first observation behind each line
    routine: str | None = None  # the sentence about what was left out
    left_out: int = 0  # older lines dropped because there were too many


def in_words(obs: Observation) -> str:
    """What happened, in the words a person would use: "Back Door in Kitchen: opened"."""
    attrs = {k: v for k, v in obs.attrs.items() if not (k == "event_type" and str(v) == obs.new)}
    if obs.domain == "binary_sensor" and obs.device_class in OPENING_DEVICE_CLASSES and obs.new in ("on", "off"):
        what = "opened" if obs.new == "on" else "closed"
    elif is_presence(obs):
        what = "detected"
    elif obs.domain in ("button", "input_button"):
        what = "pressed"
    elif obs.old is None:
        what = obs.new  # an event: what kind it was
    else:
        what = f"{obs.old} -> {obs.new}"
    where = f" in {obs.area_name}" if obs.area_name else ""
    extra = f" ({', '.join(f'{k}={v}' for k, v in attrs.items())})" if attrs else ""
    return f"{obs.name}{where}: {what}{extra}"


def _stopped_moving(obs: Observation) -> bool:
    """A motion, occupancy or person sensor going quiet (the same test as kinds.is_presence, the other way)."""
    if obs.domain != "binary_sensor" or obs.new == "on":
        return False
    return obs.device_class in PRESENCE_DEVICE_CLASSES or "person" in obs.entity_id


def _routine(seen: Seen) -> bool:
    if seen.facts or seen.judged or is_opening(seen.obs):
        return False
    return seen.rarity is not None and seen.rarity >= ROUTINE_SHARE


def build_digest(seen: Sequence[Seen], clock: Callable[[float], str]) -> Digest:
    """The lines for one look."""
    digest = Digest()
    groups: dict[tuple[str, str], list[Seen]] = {}
    routine: dict[str, int] = {}
    for one in seen:
        if _stopped_moving(one.obs):
            continue
        if _routine(one):
            routine[one.obs.name] = routine.get(one.obs.name, 0) + 1
            continue
        groups.setdefault((one.obs.entity_id, in_words(one.obs)), []).append(one)
    listed = sorted(groups.items(), key=lambda kv: kv[1][0].obs.ts)
    digest.left_out = max(0, len(listed) - MAX_LINES)
    for (_entity_id, words), times in listed[-MAX_LINES:]:
        first = times[0]
        again = f", {len(times)} times (last {clock(times[-1].obs.ts)})" if len(times) > 1 else ""
        digest.lines.append(f"{clock(first.obs.ts)} {words}{again}")
        digest.facts.append(list(first.facts))
        digest.shown.append(first.obs)
    if routine:
        most = sorted(routine.items(), key=lambda kv: -kv[1])
        named = ", ".join(f"{name} {n}" for name, n in most[:MAX_ROUTINE_NAMED])
        more = f" and {len(most) - MAX_ROUTINE_NAMED} more" if len(most) > MAX_ROUTINE_NAMED else ""
        digest.routine = f"{sum(routine.values())} changes that are usual for this time of day ({named}{more})"
    return digest
