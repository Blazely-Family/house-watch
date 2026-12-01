"""Pure decisions: threat profile and where a finding is delivered."""

from __future__ import annotations

from dataclasses import dataclass

from .const import (
    PROFILE_AUTO,
    PROFILE_AWAY,
    PROFILE_HOME,
    PROFILE_NIGHT,
    SEVERITIES,
    SEVERITY_ADVISE,
    SEVERITY_ALERT,
)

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


def max_severity(a: str, b: str) -> str:
    """Return the higher of two severities."""
    return a if SEVERITIES.index(a) >= SEVERITIES.index(b) else b


@dataclass(slots=True)
class Route:
    """Where a finding goes."""

    panels: bool = False
    phones: bool = False
    advisory: bool = False
    reason: str = ""


def route(
    severity: str,
    profile: str,
    *,
    speak_enabled: bool,
    from_llm: bool,
    budget_left: int,
    shadow: bool,
) -> Route:
    """Decide channels for a finding.

    * Shadow findings from the LLM are recorded only.
    * Away: phones only; nobody is there to hear a panel.
    * Alerts speak on panels and push to phones; LLM alerts spend the daily
      speaking budget and drop to advisories when it is gone.
    * Advisories go to the advisory list (and phones when away).
    """
    if from_llm and shadow:
        return Route(reason="shadow mode")
    if severity not in (SEVERITY_ADVISE, SEVERITY_ALERT):
        return Route(reason="log only")
    if severity == SEVERITY_ALERT and from_llm and budget_left <= 0:
        severity = SEVERITY_ADVISE
        downgraded = True
    else:
        downgraded = False
    if profile == PROFILE_AWAY:
        return Route(phones=True, advisory=True, reason="away: phones only")
    if severity == SEVERITY_ALERT:
        return Route(
            panels=speak_enabled,
            phones=True,
            advisory=True,
            reason="alert" if speak_enabled else "alert, speaking switched off",
        )
    return Route(
        advisory=True,
        reason="advisory (speaking budget used up)" if downgraded else "advisory",
    )
