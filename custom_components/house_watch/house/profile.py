"""The threat profile: Home, Night or Away. No Home Assistant imports.

In:  the override select, the alarm panel's state, each person's state, darkness.
Out: one of PROFILE_HOME, PROFILE_NIGHT, PROFILE_AWAY.

Detectors, routing and talk-back all behave differently per profile.
"""

from __future__ import annotations

from ..const import PROFILE_AUTO, PROFILE_AWAY, PROFILE_HOME, PROFILE_NIGHT

_ALARM_AWAY = {"armed_away", "armed_vacation"}
_ALARM_NIGHT = {"armed_night", "armed_home"}


def effective_profile(
    override: str,
    alarm_state: str | None,
    person_states: list[str],
    dark: bool,
) -> str:
    """Home, Night or Away.

    An explicit override wins, then an armed alarm (an explicit statement),
    then presence (a guess), then darkness. Unknown presence counts as home,
    so missing phones never turn the house hostile.
    """
    if override and override != PROFILE_AUTO:
        return override
    if alarm_state in _ALARM_AWAY:
        return PROFILE_AWAY
    if alarm_state in _ALARM_NIGHT:
        return PROFILE_NIGHT
    known = [s for s in person_states if s not in ("unknown", "unavailable")]
    if known and all(s != "home" for s in known):
        return PROFILE_AWAY
    return PROFILE_NIGHT if dark else PROFILE_HOME
