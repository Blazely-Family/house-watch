"""Lookup node: what else changed in the house around a moment?

In:  the house, memory, a moment, and how many minutes either side.
Out: a dict for the model listing, oldest first, every watched thing that
     changed in that window: state changes, events, real steps in readings
     (not drift), and loads starting or stopping (power/) when the moment is
     recent enough to still be on the timeline.

This is the look a person does first: "what else happened right then?".
Reads Home Assistant's recorder; changes nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ..learn.history import fetch_day, history_point, recorder_available
from ..power.observe import LOAD_DOMAIN, METER_DOMAIN
from .history import local_time
from .summarise import around_rows
from .which_entity import watched_entities

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory

MAX_ROWS = 60
MAX_MINUTES = 30


async def fetch(house: House, memory: Memory, when: float, minutes: float) -> dict[str, Any]:
    """Everything watched that changed within `minutes` of `when`."""
    if not recorder_available():
        return {"error": "Home Assistant's recorder isn't available, so there is no history to read."}
    minutes = max(1.0, min(float(minutes), MAX_MINUTES))
    start, stop = when - minutes * 60, when + minutes * 60
    watched = watched_entities(house, events=True)
    states = await fetch_day(
        house, dt_util.utc_from_timestamp(start), dt_util.utc_from_timestamp(stop), [st.entity_id for st in watched]
    )
    series = {entity_id: [history_point(s) for s in items] for entity_id, items in states.items()}
    rows = around_rows(
        series,
        {st.entity_id: st.name for st in watched},
        {st.entity_id: str(st.attributes.get("unit_of_measurement") or "") for st in watched},
        start,
        {st.entity_id for st in watched if st.domain == "event"},
    )
    rows += [
        (o.ts, o.short()) for o in memory.timeline if o.domain in (LOAD_DOMAIN, METER_DOMAIN) and start <= o.ts <= stop
    ]
    rows.sort(key=lambda row: abs(row[0] - when))  # nearest the moment first, when there are too many
    kept = sorted(rows[:MAX_ROWS])
    return {
        "around": local_time(when),
        "minutes_either_side": minutes,
        "changes": [{"when": local_time(ts), "what": what} for ts, what in kept],
        "left_out": max(0, len(rows) - len(kept)),
    }
