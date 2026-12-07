"""Power stage runner: one reading from a meter picked in Configure.

In:  the meter's Observation (a raw reading), its unit, the role it was
     given in Configure, and the time.
Out: a PowerFact when the reading means something in words (a load started,
     the voltage left its range, a supply is carrying extra load nobody can
     account for), else None. Most readings mean nothing and return None.

Wiring, in order: read the value in watts or volts -> the role's node
(load_state / supply_state / voltage_state) -> learn from it -> turn the
event into an Observation -> say how often it has been seen before.

A load starting or stopping is a fact for the timeline, never judged on its
own: it is there to explain other things. A fact carries a reason only when
it deserves a judgement: a load running far longer than usual, extra load
nothing explains, or voltage out of range.

plug() is a second, separate question asked of a meter picked as a plug's
own: is it drawing close to what the plug is rated for (plug_state.py)? A
plug can be an appliance meter as well, so it is asked whatever the role.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from ..const import ROLE_LOAD, ROLE_SUPPLY
from ..learn.learn_power import learn_episode, learn_load, learn_plug, learn_voltage
from ..models import Observation
from . import seen_before
from .load_state import RUNNING_LONG, STARTED, note_load
from .observe import load_observation, plug_observation, supply_observation, voltage_observation
from .plug_state import NEAR_RATING, note_plug
from .supply_state import ENDED, SETTLE_SECONDS, note_supply
from .units import reading
from .voltage_state import OUT_OF_RANGE, note_voltage

if TYPE_CHECKING:
    from ..house import House
    from ..memory import Memory


@dataclass(slots=True)
class PowerFact:
    """What a meter reading means, as an Observation the other stages can use."""

    obs: Observation
    reason: str | None = None  # why it deserves a judgement; None = a fact for the timeline only
    facts: list[str] = field(default_factory=list)  # what is already known about it, as sentences
    look_back: float | None = None  # how far back its cause may lie, in seconds (None = the usual window)
    closes: bool = False  # the situation is over: findings about this meter can close


def _minutes(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} min"


class MeterReadings:
    """Turns the readings of picked meters into facts."""

    def __init__(self, house: House, memory: Memory) -> None:
        """Wire to the house (settings) and memory (meter states, baseline)."""
        self.house = house
        self.memory = memory

    def __call__(self, meter: Observation, unit: str | None, role: str, now: datetime) -> PowerFact | None:
        """What this reading means, or None."""
        value = reading(meter.new, unit)
        if value is None:
            return None
        if role == ROLE_LOAD:
            return self._load(meter, value, now)
        if role == ROLE_SUPPLY:
            return self._supply(meter, value, now)
        return self._voltage(meter, value, now)

    def plug(self, meter: Observation, unit: str | None, now: datetime) -> PowerFact | None:
        """What this reading means for the plug it came through, or None."""
        watts = reading(meter.new, unit)
        if watts is None:
            return None
        baseline, eid, tunables = self.memory.baseline, meter.entity_id, self.house.settings.tunables
        rating = tunables["plug_rating_watts"]
        seen = baseline.times_seen(eid, NEAR_RATING)  # measured before this one is learned
        usual = baseline.typical_duration(eid, NEAR_RATING)
        event = note_plug(self.memory.plugs, eid, watts, meter.ts, rating, tunables["plug_near_rating_percent"])
        if event is None:
            return None
        learn_plug(baseline, event, now, self.house.anyone_home)
        obs = plug_observation(meter, event, rating)
        if event.kind != NEAR_RATING:
            return PowerFact(obs, closes=True)
        facts = [f"{meter.name} has been this close to its rating {seen} times before"]
        if usual:
            facts.append(f"it usually stays there for about {_minutes(usual)}")
        return PowerFact(obs, reason=event.reason, facts=facts)

    def _load(self, meter: Observation, watts: float, now: datetime) -> PowerFact | None:
        baseline, eid = self.memory.baseline, meter.entity_id
        usual = baseline.typical_duration(eid, STARTED)
        runs = baseline.times_seen(eid, STARTED)  # measured before this start is learned
        threshold = self.house.settings.tunables["load_running_watts"]
        change = note_load(self.memory.loads, eid, meter.name, watts, meter.ts, threshold, usual)
        if change is None:
            return None
        learn_load(baseline, change, now, self.house.anyone_home)
        fact = PowerFact(load_observation(meter, change))
        if change.kind == RUNNING_LONG and usual:
            fact.reason = f"has been running for {_minutes(change.seconds)}; it usually stops within {_minutes(usual)}"
            fact.facts.append(f"{meter.name} has run {runs} times before")
        return fact

    def _supply(self, meter: Observation, watts: float, now: datetime) -> PowerFact | None:
        baseline, eid, tunables = self.memory.baseline, meter.entity_id, self.house.settings.tunables
        event = note_supply(
            self.memory.supplies,
            eid,
            watts,
            meter.ts,
            self.memory.loads,
            threshold=tunables["unexplained_load_watts"],
            hold_seconds=tunables["unexplained_load_minutes"] * 60,
            usual_seconds=lambda extra: seen_before.usual_seconds(baseline, eid, extra),
        )
        if event is None:
            return None
        if event.kind == ENDED:
            learn_episode(baseline, event, now, self.house.anyone_home)
            # Only an episode that was reported gets a "back to normal"; the rest are just remembered.
            return PowerFact(supply_observation(meter, event), closes=True) if event.reported else None
        seen = seen_before.times_seen(baseline, eid, event.watts)
        running = "; ".join(event.running) if event.running else "none"
        return PowerFact(
            supply_observation(meter, event),
            reason=event.reason,
            facts=[
                f"known loads running now: {running}",
                f"extra load about this size has been seen on {meter.name} {seen} times before",
            ],
            look_back=event.seconds + SETTLE_SECONDS,
        )

    def _voltage(self, meter: Observation, volts: float, now: datetime) -> PowerFact | None:
        baseline, eid, tunables = self.memory.baseline, meter.entity_id, self.house.settings.tunables
        seen = baseline.times_seen(eid, OUT_OF_RANGE)
        event = note_voltage(self.memory.volts, eid, volts, meter.ts, tunables["voltage_low"], tunables["voltage_high"])
        if event is None:
            return None
        learn_voltage(baseline, event, now, self.house.anyone_home)
        obs = voltage_observation(meter, event)
        if event.kind != OUT_OF_RANGE:
            return PowerFact(obs, closes=True)
        facts = [f"{meter.name} has been out of range {seen} times before"]
        return PowerFact(obs, reason=event.reason, facts=facts, look_back=event.seconds + SETTLE_SECONDS)
