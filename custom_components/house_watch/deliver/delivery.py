"""Deliver stage runner: every finding comes through here.

In:  a Finding, plus whether it came from the LLM, is a rule reminder, or
     arrived late.
Out: the finding recorded in memory, a house_watch_finding event fired, and
     (unless a gate stops it) the finding sent on its way.

Wiring, in order:

1. Snoozed?   household said not now / never -> record as shadow, don't send.
2. Cooldown?  same situation delivered recently -> drop (rule reminders skip this).
3. Route      severity x profile x speaking budget x shadow mode -> channels.
4. Too late?  late judgements aren't spoken.
5. Send       panels, phones, escalation (deliver/send.py).

record_only is the side door for findings that must never be sent (the
patrol's): recorded and shown like any other, but no gate can route them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..const import DOMAIN
from ..household.snooze import is_snoozed
from ..models import Finding
from .cooldown import Cooldown
from .route import route
from .send import Sender
from .speaking_budget import SpeakingBudget
from .too_late import quiet_if_late

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

_LOGGER = logging.getLogger(__name__)


class Delivery:
    """Gates, routes, records and sends findings."""

    def __init__(self, house: House, memory: Memory, send: Sender, notify: Callable[[], None]) -> None:
        """Wire to the house, memory and the sender."""
        self.house = house
        self.memory = memory
        self.send = send
        self.notify = notify
        self.cooldown = Cooldown()
        self.budget = SpeakingBudget()

    def emit(self, finding: Finding, *, from_llm: bool, reminder: bool = False, late: bool = False) -> None:
        """Record a finding and deliver it unless a gate says otherwise."""
        settings = self.house.settings
        now = finding.ts
        if is_snoozed(self.memory.suppressed, finding.dedupe_key, now):
            finding.delivery = {"reason": "snoozed by household"}
            finding.shadow = True
        elif not reminder and self.cooldown.recently_raised(finding.dedupe_key, now, settings.tunables["cooldown"]):
            return  # same situation already raised recently
        else:
            r = route(
                finding.severity,
                finding.profile,
                speak_enabled=settings.switches["speak"],
                from_llm=from_llm,
                budget_left=self.budget.left(settings.tunables["speak_budget"]),
                shadow=settings.switches["shadow_mode"],
            )
            r = quiet_if_late(r, late)
            finding.delivery = {"panels": r.panels, "phones": r.phones, "advisory": r.advisory, "reason": r.reason}
            if r.panels or r.phones or r.advisory:
                self.cooldown.note(finding.dedupe_key, now)
            if r.panels and from_llm:
                self.budget.spend()
            self.house.hass.async_create_task(self.send(finding, r))
        self._record(finding)

    def record_only(self, finding: Finding, why: str) -> bool:
        """Record a finding that is never sent to anyone, whatever the switches say (patrol/).

        Returns False when the same situation was recorded this way within the cooldown.
        """
        if self.cooldown.recently_raised(finding.dedupe_key, finding.ts, self.house.settings.tunables["cooldown"]):
            return False
        self.cooldown.note(finding.dedupe_key, finding.ts)
        finding.delivery = {"reason": why}
        finding.shadow = True
        self._record(finding)
        return True

    def _record(self, finding: Finding) -> None:
        """Keep the finding, log it, fire its event and refresh the entities."""
        self.memory.records.append(finding)
        _LOGGER.info(
            "House Watch %s [%s%s]: %s (%s)",
            finding.severity,
            finding.source,
            ", shadow" if finding.shadow else "",
            finding.headline,
            finding.delivery.get("reason"),
        )
        self.house.hass.bus.async_fire(f"{DOMAIN}_finding", finding.as_dict())
        self.memory.save_later()
        self.notify()
