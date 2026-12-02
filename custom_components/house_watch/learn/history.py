"""Learn helpers: read the recorder's history, one day at a time.

* entities_to_learn: which entities' history is worth reading (the same ones
  Ingest would watch), plus the people (to know who was home when).
* fetch_day:         one day of state history for those entities.
* history_point:     (timestamp, state) from a recorder row.

Used by learn/bootstrap.py and learn/seed_since.py.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import State
from homeassistant.util import dt as dt_util

from ..const import NUMERIC_DEVICE_CLASSES, WATCHED_DOMAINS

if TYPE_CHECKING:
    from ..house import House


def entities_to_learn(house: House) -> tuple[list[str], list[str]]:
    """(people, every entity to read): watched, not ignored, numeric sensors only."""
    persons = house.person_ids()
    wanted = list(persons)
    for st in house.hass.states.async_all():
        if st.domain not in WATCHED_DOMAINS or st.domain == "event":
            continue
        info = house.info(st.entity_id, st)
        if info.excluded:
            continue
        if st.domain == "sensor" and info.device_class not in NUMERIC_DEVICE_CLASSES:
            continue
        wanted.append(st.entity_id)
    return persons, wanted


async def fetch_day(house: House, start: datetime, stop: datetime, entity_ids: list[str]) -> dict[str, list[Any]]:
    """Every state change between start and stop, with the state at the start."""
    from homeassistant.components.recorder import get_instance, history

    return await get_instance(house.hass).async_add_executor_job(
        lambda: history.get_significant_states(
            house.hass,
            start,
            stop,
            entity_ids=entity_ids,
            include_start_time_state=True,
            significant_changes_only=False,
            minimal_response=True,
            no_attributes=True,
        )
    )


def recorder_available() -> bool:
    """True when the recorder integration can be imported."""
    try:
        from homeassistant.components.recorder import get_instance, history  # noqa: F401
    except ImportError:
        return False
    return True


def history_point(s: Any) -> tuple[float, str]:
    """(timestamp, state) from a recorder row or State."""
    if isinstance(s, State):
        return s.last_changed.timestamp(), s.state
    ts = s.get("last_changed")
    ts = ts.timestamp() if isinstance(ts, datetime) else dt_util.parse_datetime(str(ts)).timestamp()
    return ts, str(s.get("state"))
