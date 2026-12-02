"""Detect stage helper: join the dots around one observation, in words.

In:  the observation, what changed just before it anywhere in the house
     (detect/just_before.py), the learned pairs (learn/pairs.py), and how
     often this change has been seen before.
Out: short sentences for the judge:

* "changed elsewhere just before: Hot water: stopped -> started, 27 s earlier"
* "usually follows Doorbell pressed (12 of 14 times), as it did now"
* "this has happened 140 times before, and usually lasts up to 7 min"

These are worked out by code, every time, so the model never has to go
looking for them (and can't forget to). No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..learn.pairs import Pairs, usual_partners
from ..models import Observation
from .just_before import lines


def seen_before_line(times: int, usual_seconds: float | None = None, what: str = "this") -> str:
    """How often this has been seen, and how long it usually lasts."""
    if times <= 0:
        return f"{what} has not been seen before"
    text = f"{what} has happened {times} time{'s' if times != 1 else ''} before"
    if usual_seconds:
        text += f", and usually lasts up to {max(1, round(usual_seconds / 60))} min"
    return text


def joined_dots(
    obs: Observation,
    before: list[Observation],
    pairs: Pairs,
    *,
    already_listed: Iterable[Observation] = (),
    seen: str | None = None,
) -> list[str]:
    """The sentences. `already_listed` are changes the evidence shows anyway (same room or device)."""
    skip = {id(o) for o in already_listed}
    elsewhere = lines(obs, [o for o in before if id(o) not in skip])
    out = []
    if elsewhere:
        out.append("changed elsewhere just before: " + "; ".join(elsewhere))
    out += usual_partners(pairs, obs, before)
    if seen:
        out.append(seen)
    return out
