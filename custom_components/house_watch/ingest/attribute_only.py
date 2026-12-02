"""Ingest gate: drop changes where only attributes changed.

In:  a Change.  Out: a reason to drop it, or None.

A light's brightness or a media player's position changing isn't a new
state. Event entities are exempt: the same event type can fire twice.
"""

from __future__ import annotations

from ..house import House
from .change import Change


def check(change: Change, house: House) -> str | None:
    """Drop attribute-only updates."""
    if not change.is_event and change.old is not None and change.old.state == change.new.state:
        return "attribute-only change"
    return None
