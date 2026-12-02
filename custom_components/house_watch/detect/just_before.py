"""Detect stage helper: what else changed anywhere in the house just before?

In:  the observation, the recent timeline and how far back to look.
Out: the other changes in that window, as Observations, most telling first.

detect/evidence.py only looks at the same device or room. This looks at the
whole house, because the cause is often somewhere else: the hot water
starting explains a jump at the meter, a doorbell press explains a gate.
Raw readings (the "sensor" domain) are left out; loads starting and
stopping (power/) are put first, then requests, then everything else,
nearest in time first. No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..kinds import is_presence, is_request
from ..models import Observation

MAX_LINES = 6
# A jump in a reading is often reported a minute or two after its cause, so look further back for those.
READING_WINDOW = 180
_LOAD_DOMAINS = {"load", "meter"}


def changed_just_before(obs: Observation, timeline: Sequence[Observation], window_s: float) -> list[Observation]:
    """Other entities' changes in the window before obs, most telling first."""
    start = obs.ts - window_s
    latest: dict[str, Observation] = {}
    for other in reversed(timeline):  # newest first, so the first one seen per entity is its latest
        if other.ts < start:
            break
        if other is obs or other.entity_id == obs.entity_id or other.domain == "sensor":
            continue
        if other.ts <= obs.ts + 1:
            latest.setdefault(other.entity_id, other)

    def rank(o: Observation) -> tuple[int, float]:
        kind = 0 if o.domain in _LOAD_DOMAINS else 1 if is_request(o) else 3 if is_presence(o) else 2
        return kind, obs.ts - o.ts

    return sorted(latest.values(), key=rank)


def lines(obs: Observation, before: list[Observation]) -> list[str]:
    """Those changes as short sentences for the model."""
    out = []
    for o in before[:MAX_LINES]:
        ago = max(0, round(obs.ts - o.ts))
        out.append(f"{o.short()}, {ago} s earlier")
    return out
