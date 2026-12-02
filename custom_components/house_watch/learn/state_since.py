"""Learn node: when each entity really entered its current state.

Home Assistant's own last_changed resets on every restart, so a door open
for three hours looks "just opened" after a reboot. House Watch keeps its
own record, ignoring outages and restarts.

* note_since: in the record, an entity id, its new state and the time.
* since_ts:   in the record and a State; out the time it entered that state.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State


def note_since(since: dict[str, list[Any]], entity_id: str, state: str, ts: float) -> None:
    """Remember when an entity entered a state, ignoring outages and restarts."""
    if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return
    cur = since.get(entity_id)
    if cur is None or (cur[0] != state and ts >= cur[1]):
        since[entity_id] = [state, ts]


def since_ts(since: dict[str, list[Any]], state: State) -> float:
    """When this entity really entered its current state (the earlier of ours and HA's)."""
    changed = state.last_changed.timestamp()
    cur = since.get(state.entity_id)
    if cur is not None and cur[0] == state.state:
        return min(cur[1], changed)
    return changed
