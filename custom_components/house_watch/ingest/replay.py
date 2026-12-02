"""Ingest gate: drop states that are being replayed, not happening now.

In:  a Change.  Out: RESTORED, OLD_EVENT, or None.

* RESTORED: an entity coming back at startup or after an outage reports its
  last state. That isn't a change in the house, though always-tell-me rules
  still look at it (a door that was open before the restart is still open).
* OLD_EVENT: an event entity reporting an event that happened more than two
  minutes ago (or coming back from unavailable) is re-sending an old event.

Runs after the state-since note (see watcher.py), not in the GATES list.
"""

from __future__ import annotations

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from .change import Change

RESTORED = "restored at startup or after an outage"
OLD_EVENT = "old event re-sent"
STALE_EVENT_SECONDS = 120


def check(change: Change) -> str | None:
    """Why this change is a replay, or None when it's live."""
    old = change.old
    if change.is_event:
        if old is None or old.state == STATE_UNAVAILABLE or _stale_event(change.new.state, change.ts):
            return OLD_EVENT
        return None
    if old is None or old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return RESTORED
    return None


def _stale_event(state: str, now: float) -> bool:
    """An event entity's state is when the event happened; old ones are replays."""
    when = dt_util.parse_datetime(state)
    return when is None or now - when.timestamp() > STALE_EVENT_SECONDS
