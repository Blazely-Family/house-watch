"""Power helper: turn a power event into the Observation the other stages use.

In:  the meter's own Observation (for its name, area and device) and a
     LoadChange, SupplyEvent, VoltageEvent or PlugEvent.
Out: an Observation that reads like any other change in the house:
     "Hot water: stopped -> started (watts=3400)".

The domain is "load" or "meter" rather than "sensor", so these show up in
the recent activity the model reads, while raw readings stay out of it.
"""

from __future__ import annotations

from dataclasses import replace

from ..models import Observation
from .load_state import STARTED, STOPPED, LoadChange
from .plug_state import NEAR_RATING, PlugEvent
from .supply_state import ENDED, SupplyEvent
from .voltage_state import NORMAL, OUT_OF_RANGE, VoltageEvent

LOAD_DOMAIN = "load"
METER_DOMAIN = "meter"
UNEXPLAINED_LOAD = "unexplained load"


def load_observation(meter: Observation, change: LoadChange) -> Observation:
    """A load starting, stopping or running long."""
    if change.kind == STARTED:
        old, attrs = STOPPED, {"watts": round(change.watts)}
    else:
        old, attrs = STARTED, {"peak_watts": round(change.watts), "minutes": round(change.seconds / 60, 1)}
    return replace(meter, ts=change.ts, domain=LOAD_DOMAIN, old=old, new=change.kind, attrs=attrs)


def supply_observation(meter: Observation, event: SupplyEvent) -> Observation:
    """A supply carrying extra load nobody can account for, or going back to normal."""
    attrs = {"extra_watts": round(event.watts), "minutes": round(event.seconds / 60, 1)}
    old, new = (UNEXPLAINED_LOAD, NORMAL) if event.kind == ENDED else (NORMAL, UNEXPLAINED_LOAD)
    return replace(meter, ts=event.ts, domain=METER_DOMAIN, old=old, new=new, attrs=attrs)


def voltage_observation(meter: Observation, event: VoltageEvent) -> Observation:
    """The voltage leaving its range, or coming back."""
    old = NORMAL if event.kind == OUT_OF_RANGE else OUT_OF_RANGE
    attrs = {"volts": round(event.volts), "minutes": round(event.seconds / 60, 1)}
    return replace(meter, ts=event.ts, domain=METER_DOMAIN, old=old, new=event.kind, attrs=attrs)


def plug_observation(meter: Observation, event: PlugEvent, rating: float) -> Observation:
    """A plug coming close to its rating, or dropping back."""
    if event.kind == NEAR_RATING:
        old, attrs = NORMAL, {"watts": round(event.watts), "rated_watts": round(rating)}
    else:
        old, attrs = NEAR_RATING, {"peak_watts": round(event.watts), "minutes": round(event.seconds / 60, 1)}
    return replace(meter, ts=event.ts, domain=METER_DOMAIN, old=old, new=event.kind, attrs=attrs)
