"""How guarded the house is right now, in words. No Home Assistant imports.

In:  whether anyone is home, and the alarm panel's state (None when no
     panel is picked in Configure).
Out: one short sentence, such as "someone is home, no alarm is armed" or
     "nobody is home, the alarm is armed (armed away)".

The judge reads it before every judgement. People moving about inside a
house that is lived in and not armed is ordinary life; the same movement
in an empty or armed house is not. Which is which is a fact code knows
exactly, so it is said plainly, and what it means is left to the judge.
"""

from __future__ import annotations

_ARMED_PREFIX = "armed"


def is_armed(alarm_state: str | None) -> bool:
    """True for any armed state of an alarm panel (armed_home, armed_night, armed_away, ...)."""
    return bool(alarm_state) and str(alarm_state).startswith(_ARMED_PREFIX)


def lived_in(anyone_home: bool, alarm_state: str | None) -> bool:
    """True when someone is home and no alarm is armed: people inside are expected."""
    return anyone_home and not is_armed(alarm_state)


def guard_line(anyone_home: bool, alarm_state: str | None) -> str:
    """Who is in, and whether the alarm is set."""
    who = "someone is home" if anyone_home else "nobody is home"
    if is_armed(alarm_state):
        return f"{who}, the alarm is armed ({str(alarm_state).replace('_', ' ')})"
    return f"{who}, no alarm is armed"
