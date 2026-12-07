"""Detector (numeric sensors only): a value far from the hour's normal.

In:  a sensor's Observation, the time, and how long the reading has to stay
     unusual before it counts (seconds; 0 = straight away).
Out: a reason, or None.

Flags a reading at least 4 standard deviations from the usual value for
this hour, that is also at least 20% (and at least 1 unit) away from it, so
a steady sensor ticking by one unit isn't news. Each sensor is flagged at
most once an hour. Measured before learn/learn_value.py adds the reading.

With a hold time, one stray sample is never news: every reading has to stay
that far out, on the same side of normal, for the whole hold time. The
first reading back inside starts the clock again. This is judged as
readings arrive, so a sensor that stops reporting isn't flagged until it
reports again.

on_hold says whether a sensor's latest reading is still waiting out its
hold time. The caller doesn't learn from such a reading: otherwise the
excursion would stretch the hour's normal while it is being timed, and
could talk itself out of being unusual.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from ..models import Observation

if TYPE_CHECKING:
    from ..memory import Memory

MIN_ZSCORE = 4
NUMERIC_MIN_CHANGE = 0.2
REFLAG_SECONDS = 3600


class NumericSpike:
    """Flags unusual readings, once an hour per sensor."""

    def __init__(self, memory: Memory) -> None:
        """No sensor flagged, or reading unusual, yet."""
        self.memory = memory
        self._flagged: dict[str, float] = {}
        # sensor -> (unusual since, above normal?, has lasted the hold time?)
        self._unusual: dict[str, tuple[float, bool, bool]] = {}

    def on_hold(self, entity_id: str) -> bool:
        """True while the latest reading is unusual but hasn't yet lasted the hold time."""
        state = self._unusual.get(entity_id)
        return state is not None and not state[2]

    def __call__(self, obs: Observation, now: datetime, hold_seconds: float = 0) -> str | None:
        """Why this reading is unusual, or None."""
        baseline = self.memory.baseline
        try:
            value = float(obs.new)
        except ValueError:
            return None
        z = baseline.value_zscore(obs.entity_id, value, now)
        mean = baseline.value_mean(obs.entity_id, now)
        far = z is not None and mean is not None and abs(z) >= MIN_ZSCORE
        if not far or abs(value - mean) < max(abs(mean) * NUMERIC_MIN_CHANGE, 1.0):
            self._unusual.pop(obs.entity_id, None)
            return None
        above = value > mean
        since, was_above, _ = self._unusual.get(obs.entity_id, (obs.ts, above, False))
        if was_above != above:
            since = obs.ts  # swung to the other side of normal: a new excursion
        held = obs.ts - since
        self._unusual[obs.entity_id] = (since, above, held >= hold_seconds)
        if held < hold_seconds:
            return None
        if obs.ts - self._flagged.get(obs.entity_id, 0) < REFLAG_SECONDS:
            return None
        self._flagged[obs.entity_id] = obs.ts
        reason = f"value {value:g} is {z:+.1f} standard deviations from normal for this hour"
        if hold_seconds:
            usual = float(f"{mean:.3g}")  # three figures is plenty: 1,687.4 reads as 1690
            reason += f" (usually about {usual:g}), and has stayed that far out for {max(1, round(held / 60))} min"
        return reason
