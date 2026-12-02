"""Deliver stage node: decide which channels a finding goes to. No Home Assistant imports.

In:  the finding's severity and profile, the speak switch, whether it came
     from the LLM, the speaking budget left, and shadow mode.
Out: a Route (panels? phones? advisory list?) with a reason in words.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..const import (
    PROFILE_AWAY,
    SEVERITY_ADVISE,
    SEVERITY_ALERT,
)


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
