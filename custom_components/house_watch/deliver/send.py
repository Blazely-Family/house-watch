"""Deliver stage: send one finding along its route, and arrange escalation.

In:  a finding and its Route (panels / phones / advisory).
Out: spoken on the chosen panels, pushed to the chosen phones, and noted in
     finding.delivery (targets and the routing reasons in words).

Wiring, in order: pick panels -> pick phones -> speak -> push -> if the
alert could go wider and nobody acknowledges within Escalate after, send it
again to everyone. A second (escalated) send only adds targets it hasn't
already used.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..models import Finding
from .actors import actors
from .escalation import Escalations, needs_escalation
from .panels import Panel, choose_panels, panels_from_settings
from .phones import Phone, choose_phones, phones_from_settings
from .push import push
from .route import Route
from .speak import speak

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory


class Sender:
    """Sends findings to panels and phones."""

    def __init__(self, house: House, memory: Memory, escalations: Escalations, notify: Callable[[], None]) -> None:
        """Wire to the house, memory (timeline, last motion) and the escalation timers."""
        self.house = house
        self.memory = memory
        self.escalations = escalations
        self.notify = notify

    async def __call__(self, finding: Finding, r: Route, *, escalated: bool = False) -> None:
        """Deliver one finding along its route."""
        panels = panels_from_settings(self.house)
        phones = phones_from_settings(self.house)
        sent_panels = list(finding.delivery.get("panel_targets", []))
        sent_phones = list(finding.delivery.get("phone_targets", []))
        why: list[str] = []
        p_targets: list[str] = []
        ph_targets: list[str] = []
        if r.panels:
            p_targets, p_why = choose_panels(
                panels,
                last_motion=self.memory.last_motion,
                now=time.time(),
                profile=finding.profile,
                escalated=escalated,
            )
            why.append(f"panels: {p_why}")
        if r.phones:
            ph_targets, ph_why = choose_phones(
                phones,
                profile=finding.profile,
                severity=finding.severity,
                actor_people=actors(finding, self.memory.timeline, self.house),
                escalated=escalated,
            )
            why.append(f"phones: {ph_why}")
        p_new = [p for p in p_targets if p not in sent_panels]
        ph_new = [p for p in ph_targets if p not in sent_phones]
        finding.delivery["panel_targets"] = sent_panels + p_new
        finding.delivery["phone_targets"] = sent_phones + ph_new
        finding.delivery["routing"] = finding.delivery.get("routing", []) + [
            ("escalated " if escalated else "") + "; ".join(why)
        ]
        if r.panels and (p_new or (not panels and not escalated)):
            # No speakers listed: the announcement script decides where.
            await speak(self.house, finding.headline, p_new)
        if ph_new:
            await push(self.house, finding, ph_new)
        if not escalated and not finding.shadow:
            self._maybe_escalate_later(finding, r, panels, phones, p_targets, ph_targets)
        self.memory.save_later()
        self.notify()

    def _maybe_escalate_later(
        self,
        finding: Finding,
        r: Route,
        panels: list[Panel],
        phones: list[Phone],
        p_targets: list[str],
        ph_targets: list[str],
    ) -> None:
        """Arrange a wider second send if this alert could reach more people."""
        all_panels = (
            choose_panels(
                panels, last_motion=self.memory.last_motion, now=time.time(), profile=finding.profile, escalated=True
            )[0]
            if r.panels
            else []
        )
        all_phones = [p.service for p in phones] if r.phones else []
        if needs_escalation(
            finding.severity,
            finding.profile,
            first_panels=p_targets,
            all_panels=all_panels,
            first_phones=ph_targets,
            all_phones=all_phones,
        ):
            self.escalations.schedule(
                finding,
                self.house.settings.tunables["escalate_after"],
                lambda f: self(f, r, escalated=True),
            )
