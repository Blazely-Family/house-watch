"""Deliver stage output: push a finding to phones.

In:  the finding and the notify services to use.
Out: a notification on each phone (failures are logged, never raised).

Every push carries three buttons: Got it, Not useful, Never for this. The
answers come back as mobile_app_notification_action events, handled by
household/. Alerts are marked time-sensitive so they break through Focus.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from ..const import ACTION_PREFIX, SEVERITY_ALERT
from ..models import Finding

if TYPE_CHECKING:
    from ..house import House

_LOGGER = logging.getLogger(__name__)


async def push(house: House, finding: Finding, services: list[str]) -> None:
    """Send the finding's headline to each notify service, with answer buttons."""
    actions = [
        {"action": f"{ACTION_PREFIX}|ack|{finding.id}", "title": "Got it"},
        {"action": f"{ACTION_PREFIX}|not_useful|{finding.id}", "title": "Not useful"},
        {"action": f"{ACTION_PREFIX}|never|{finding.id}", "title": "Never for this"},
    ]
    data: dict[str, Any] = {"actions": actions, "tag": finding.dedupe_key[:64]}
    if finding.severity == SEVERITY_ALERT:
        data["push"] = {"interruption-level": "time-sensitive"}
    for svc in services:
        try:
            await house.hass.services.async_call(
                "notify",
                svc,
                {"title": "House Watch", "message": finding.headline, "data": data},
                blocking=False,
            )
        except Exception as err:  # noqa: BLE001 - one phone failing must not stop the others
            _LOGGER.warning("House Watch could not notify %s: %s", svc, err)
