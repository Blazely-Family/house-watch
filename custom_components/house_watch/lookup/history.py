"""Lookup node: what one sensor or device did over the last hours.

In:  the house, an entity id (already checked by which_entity.py), hours.
Out: a dict for the model: for a reading, lowest / highest / latest, a row
     per period, and how often it rose above the middle of its range and
     for how long; for an on/off thing, its changes and time in each state.

Reads Home Assistant's recorder; changes nothing.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.util import dt as dt_util

from ..learn.history import fetch_day, history_point, recorder_available
from .summarise import as_readings, summarise_readings, summarise_states

if TYPE_CHECKING:
    from ..house import House

MAX_HOURS = 14 * 24


def local_time(ts: float) -> str:
    """A timestamp as local text the model can read back: 'Tue 02 Dec 23:01:53'."""
    return dt_util.as_local(dt_util.utc_from_timestamp(ts)).strftime("%a %d %b %H:%M:%S")


async def fetch(house: House, entity_id: str, hours: float) -> dict[str, Any]:
    """The summary of this entity's recorded history."""
    if not recorder_available():
        return {"error": "Home Assistant's recorder isn't available, so there is no history to read."}
    hours = max(0.1, min(float(hours), MAX_HOURS))
    stop = dt_util.utcnow()
    start = stop - timedelta(hours=hours)
    states = await fetch_day(house, start, stop, [entity_id])
    points = [history_point(s) for s in states.get(entity_id, [])]
    points = [p for p in points if p[1] not in (STATE_UNAVAILABLE, STATE_UNKNOWN)]
    st = house.hass.states.get(entity_id)
    out: dict[str, Any] = {"entity_id": entity_id, "name": st.name if st else entity_id, "hours": hours}
    if not points:
        return out | {"error": "No recorded history for that period."}
    readings = as_readings(points)
    if readings is not None:
        out["unit"] = str(st.attributes.get("unit_of_measurement") or "") if st else ""
        return out | summarise_readings(readings, start.timestamp(), stop.timestamp(), local_time)
    return out | summarise_states(points, stop.timestamp(), local_time)
