"""Ingest gate: drop unavailable and unknown states.

In:  a Change.  Out: a reason to drop it, or None.

A device dropping off the network isn't something happening in the house.
(Offline devices are the job of other tools.) Event entities are exempt:
their state is a timestamp, and the Replay gate handles them.
"""

from __future__ import annotations

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN

from ..house import House
from .change import Change


def check(change: Change, house: House) -> str | None:
    """Drop unavailable / unknown, except for events."""
    if change.new.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) and not change.is_event:
        return "unavailable or unknown"
    return None
