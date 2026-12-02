"""Deliver stage node: widen an alert nobody has acknowledged.

* needs_escalation (pure): is there anywhere wider for this alert to go?
* Escalations: one timer per finding. When it fires and nobody has
  acknowledged, given feedback, or seen the situation clear, the finding is
  delivered again to every panel and every phone.

In:  a finding and how to deliver it again.
Out: a timer (schedule), or nothing (cancel).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from ..const import PROFILE_AWAY, SEVERITY_ALERT
from ..models import Finding


def needs_escalation(
    severity: str,
    profile: str,
    *,
    first_panels: list[str],
    all_panels: list[str],
    first_phones: list[str],
    all_phones: list[str],
) -> bool:
    """True when an unacknowledged alert has somewhere wider to go."""
    if severity != SEVERITY_ALERT:
        return False
    if profile != PROFILE_AWAY and set(all_panels) - set(first_panels):
        return True
    return bool(set(all_phones) - set(first_phones))


class Escalations:
    """Pending escalation timers, one per finding."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Start with no timers."""
        self.hass = hass
        self._timers: dict[str, Callable[[], None]] = {}

    def schedule(self, finding: Finding, minutes: float, deliver_again: Callable[[Finding], Awaitable[None]]) -> None:
        """Deliver again, wider, after `minutes` unless the finding is dealt with first."""

        @callback
        def _fire(_now: datetime) -> None:
            self._timers.pop(finding.id, None)
            if finding.acked or finding.resolved or finding.feedback:
                return
            finding.delivery["escalated"] = True
            self.hass.async_create_task(deliver_again(finding))

        self.cancel(finding.id)
        self._timers[finding.id] = async_call_later(self.hass, minutes * 60, _fire)

    def cancel(self, finding_id: str) -> None:
        """Stop a pending escalation (acknowledged, feedback, snoozed or resolved)."""
        cancel = self._timers.pop(finding_id, None)
        if cancel:
            cancel()

    def cancel_all(self) -> None:
        """Stop every pending escalation (House Watch is stopping)."""
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()
