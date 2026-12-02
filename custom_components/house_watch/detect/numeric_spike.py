"""Detector (numeric sensors only): a value far from the hour's normal.

In:  a sensor's Observation and the time.  Out: a reason, or None.

Flags a reading at least 4 standard deviations from the usual value for
this hour, that is also at least 20% (and at least 1 unit) away from it, so
a steady sensor ticking by one unit isn't news. Each sensor is flagged at
most once an hour. Measured before learn/learn_value.py adds the reading.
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
        """No sensor flagged yet."""
        self.memory = memory
        self._flagged: dict[str, float] = {}

    def __call__(self, obs: Observation, now: datetime) -> str | None:
        """Why this reading is unusual, or None."""
        baseline = self.memory.baseline
        try:
            value = float(obs.new)
        except ValueError:
            return None
        z = baseline.value_zscore(obs.entity_id, value, now)
        mean = baseline.value_mean(obs.entity_id, now)
        if z is None or abs(z) < MIN_ZSCORE or mean is None:
            return None
        if abs(value - mean) < max(abs(mean) * NUMERIC_MIN_CHANGE, 1.0):
            return None
        if obs.ts - self._flagged.get(obs.entity_id, 0) < REFLAG_SECONDS:
            return None
        self._flagged[obs.entity_id] = obs.ts
        return f"value {value:g} is {z:+.1f} standard deviations from normal for this hour"
