"""Learn node: remember how a load ran, or how an episode of extra load went.

In:  the baseline, a power event (power/), the time and whether anyone was home.
Out: the baseline updated, using the same counts and durations as every
     other entity:

* a load starting is one more "started" for this hour;
* a load stopping adds how long that run lasted;
* an episode of extra load ending is filed by size ("extra 2500 W") with
  how long it lasted;
* the voltage leaving its range is one more "out of range", and coming back
  adds how long it was out;
* a plug coming close to its rating is one more "near its rating", and
  dropping back adds how long it stayed there.

So "has this happened before, and for how long?" has one answer everywhere.
"""

from __future__ import annotations

from datetime import datetime

from ..power.load_state import STARTED, STOPPED, LoadChange
from ..power.plug_state import NEAR_RATING, PlugEvent
from ..power.seen_before import bucket
from ..power.supply_state import ENDED, SupplyEvent
from ..power.voltage_state import NORMAL, OUT_OF_RANGE, VoltageEvent
from .baseline import Baseline


def learn_load(baseline: Baseline, change: LoadChange, now: datetime, home: bool) -> None:
    """Count a start; record the length of a run that just ended."""
    if change.kind == STARTED:
        baseline.add_transition(change.entity_id, STARTED, now, home)
    elif change.kind == STOPPED:
        baseline.add_transition(change.entity_id, STOPPED, now, home)
        baseline.add_duration(change.entity_id, STARTED, change.seconds)


def learn_episode(baseline: Baseline, event: SupplyEvent, now: datetime, home: bool) -> None:
    """File an ended episode of extra load by its size."""
    if event.kind == ENDED:
        state = bucket(event.watts)
        baseline.add_transition(event.entity_id, state, now, home)
        baseline.add_duration(event.entity_id, state, event.seconds)


def learn_voltage(baseline: Baseline, event: VoltageEvent, now: datetime, home: bool) -> None:
    """Count an excursion; record how long it lasted when it ends."""
    if event.kind == OUT_OF_RANGE:
        baseline.add_transition(event.entity_id, OUT_OF_RANGE, now, home)
    elif event.kind == NORMAL:
        baseline.add_duration(event.entity_id, OUT_OF_RANGE, event.seconds)


def learn_plug(baseline: Baseline, event: PlugEvent, now: datetime, home: bool) -> None:
    """Count a plug coming close to its rating; record how long it stayed there when it drops back."""
    if event.kind == NEAR_RATING:
        baseline.add_transition(event.entity_id, NEAR_RATING, now, home)
    else:
        baseline.add_duration(event.entity_id, NEAR_RATING, event.seconds)
