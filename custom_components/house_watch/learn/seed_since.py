"""Learn loop: learn when each entity entered its current state, from the recorder.

Runs after the bootstrap, and once after an upgrade that changed how this is
learned (memory.SINCE_VERSION). Without it, after a restart everything looks
"just changed" and nothing seems to have been open for long.

In:  the house, memory.
Out: memory.since filled in from history (unless the entity has moved on
     since), memory.since_seeded set.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from ..const import BASELINE_DAYS
from .history import entities_to_learn, fetch_day, history_point, recorder_available

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

_LOGGER = logging.getLogger(__name__)


async def seed_since(house: House, memory: Memory) -> None:
    """Learn when each entity entered its current state, from the recorder."""
    if not recorder_available():
        return
    _persons, wanted = entities_to_learn(house)
    wanted = [e for e in wanted if not e.startswith("sensor.")]
    end = dt_util.utcnow()
    last: dict[str, list[Any]] = {}  # entity_id -> [state, when it last changed]
    try:
        for day in range(BASELINE_DAYS, 0, -1):
            start = end - timedelta(days=day)
            states = await fetch_day(house, start, start + timedelta(days=1), wanted)
            for entity_id, items in states.items():
                for raw in items:
                    ts, state = history_point(raw)
                    if state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                        continue  # outages and restarts don't end a state
                    cur = last.get(entity_id)
                    if cur is None or cur[0] != state:
                        last[entity_id] = [state, ts]
            await asyncio.sleep(0)
    except Exception:  # noqa: BLE001 - durations fall back to Home Assistant's own times
        _LOGGER.exception("House Watch couldn't learn state durations from history")
        return
    # History is the authority, unless the entity has moved on since.
    for entity_id, (state, ts) in last.items():
        st = house.hass.states.get(entity_id)
        if st is not None and st.state == state:
            memory.since[entity_id] = [state, ts]
    memory.since_seeded = True
    memory.save_later()
