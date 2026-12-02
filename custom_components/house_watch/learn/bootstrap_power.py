"""Learn loop: learn how the picked loads and supplies have run, from history.

Runs at start, and does nothing unless a meter has been picked in Configure
since the last time. Replays up to 28 days of those meters' readings, a day
at a time, through the same Power nodes that run live (load_state,
supply_state), so "seen 16 times before, usually 7 minutes" is known on day
one rather than after a fortnight.

In:  the house and memory.
Out: memory.baseline with each new meter's starts, run lengths and episodes
     of extra load; memory.power_learned lists the meters done.

replay_readings is the part with no Home Assistant in it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ..const import BASELINE_DAYS, CONF_LOAD_SENSORS, CONF_SUPPLY_SENSORS
from ..power.load_state import Load, note_load
from ..power.supply_state import Supply, note_supply
from ..power.units import reading
from .baseline import Baseline
from .history import fetch_day, history_point, recorder_available
from .learn_power import learn_episode, learn_load

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

_LOGGER = logging.getLogger(__name__)

START_DELAY = 30  # seconds: let the number entities restore the household's thresholds first


def replay_readings(
    readings: list[tuple[float, str, float]],
    loads_picked: set[str],
    learn: set[str],
    baseline: Baseline,
    loads: dict[str, Load],
    supplies: dict[str, Supply],
    *,
    running_watts: float,
    unexplained_watts: float,
    hold_seconds: float,
    when: object = None,
) -> None:
    """Feed (time, entity, watts) readings, oldest first, through the Power nodes; learn the meters in `learn`.

    Whether anyone was home isn't known for history, so it is counted as home.
    """
    to_local = when or (lambda ts: datetime.fromtimestamp(ts).astimezone())
    for ts, entity_id, watts in readings:
        if entity_id in loads_picked:
            change = note_load(loads, entity_id, entity_id, watts, ts, running_watts)
            if change is not None and entity_id in learn:
                learn_load(baseline, change, to_local(ts), True)
            continue
        event = note_supply(
            supplies, entity_id, watts, ts, loads, threshold=unexplained_watts, hold_seconds=hold_seconds
        )
        if event is not None and entity_id in learn:
            learn_episode(baseline, event, to_local(ts), True)


async def learn_power_history(house: House, memory: Memory) -> None:
    """Replay history for meters picked since last time."""
    loads_picked = list(house.options.get(CONF_LOAD_SENSORS) or [])
    picked = loads_picked + list(house.options.get(CONF_SUPPLY_SENSORS) or [])
    new = {e for e in picked if e not in memory.power_learned}
    if not new or not recorder_available():
        return
    await asyncio.sleep(START_DELAY)
    tunables = house.settings.tunables
    units = {
        e: (st.attributes.get("unit_of_measurement") if (st := house.hass.states.get(e)) else None) for e in picked
    }
    loads: dict[str, Load] = {}
    supplies: dict[str, Supply] = {}
    end = dt_util.utcnow()
    try:
        for day in range(BASELINE_DAYS, 0, -1):
            start = end - timedelta(days=day)
            states = await fetch_day(house, start, start + timedelta(days=1), picked)
            readings = []
            for entity_id, items in states.items():
                for raw in items:
                    ts, state = history_point(raw)
                    watts = reading(state, units.get(entity_id))
                    if watts is not None:
                        readings.append((ts, entity_id, watts))
            replay_readings(
                sorted(readings),
                set(loads_picked),
                new,
                memory.baseline,
                loads,
                supplies,
                running_watts=tunables["load_running_watts"],
                unexplained_watts=tunables["unexplained_load_watts"],
                hold_seconds=tunables["unexplained_load_minutes"] * 60,
                when=lambda ts: dt_util.as_local(dt_util.utc_from_timestamp(ts)),
            )
            await asyncio.sleep(0)
    except Exception:  # noqa: BLE001 - live learning still works without history
        _LOGGER.exception("House Watch couldn't learn the picked meters from history; learning live instead")
        return
    memory.power_learned = sorted(set(memory.power_learned) | new)
    memory.save_later()
    _LOGGER.info("House Watch learned %d picked meter(s) from history", len(new))
