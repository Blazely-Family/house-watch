"""Judge node: the background the model reads before every judgement.

In:  the House and Memory.
Out: short lists of lines for the prompt:

* right_now:      local time, profile, dark, people home, alarm, weather.
* recent_lines:   the last half hour of changes (no numeric readings), oldest first.
* feedback_lines: what the household said about similar findings (up to 5).
* guidance_lines: the household's standing guidance.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ..house import weather

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

MAX_RECENT_LINES = 40
MAX_FEEDBACK_LINES = 5


def right_now(house: House) -> dict[str, Any]:
    """The context block: time, profile, darkness, people, alarm, weather."""
    states = house.person_states()
    ctx: dict[str, Any] = {
        "local time": dt_util.now().strftime("%A %H:%M"),
        "profile": house.profile,
        "dark outside": "yes" if house.dark else "no",
        "people home": f"{sum(1 for s in states if s == 'home')} of {len(states)}",
    }
    if house.alarm:
        ctx["alarm"] = house.alarm
    summary = weather.summary(house)
    if summary:
        ctx["weather"] = summary
    return ctx


def recent_lines(memory: Memory, minutes: int = 30) -> list[str]:
    """Recent changes as "HH:MM:SS what", oldest first."""
    start = time.time() - minutes * 60
    lines = []
    for o in memory.timeline:
        if o.ts < start or o.domain == "sensor":
            continue
        t = dt_util.as_local(dt_util.utc_from_timestamp(o.ts)).strftime("%H:%M:%S")
        lines.append(f"{t} {o.short()}")
    return lines[-MAX_RECENT_LINES:]


def feedback_lines(memory: Memory, entity_ids: set[str]) -> list[str]:
    """Household feedback on findings about these entities (any, if none given), newest first."""
    out = []
    for rec in reversed(memory.records):
        if rec.feedback and (not entity_ids or entity_ids & set(rec.entity_ids)):
            out.append(f'"{rec.headline}" -> household said: {rec.feedback.replace("_", " ")}')
        if len(out) >= MAX_FEEDBACK_LINES:
            break
    return out


def guidance_lines(memory: Memory) -> list[str]:
    """The household's standing guidance, as plain sentences."""
    return [g["text"] for g in memory.guidance]
