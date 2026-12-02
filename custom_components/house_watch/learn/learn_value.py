"""Learn node: learn the usual value of a numeric sensor for this hour.

In:  the baseline, a numeric sensor's observation, the time.
Out: the baseline's running mean and variance for that hour updated.
     Non-numeric values are skipped.
"""

from __future__ import annotations

from datetime import datetime

from ..models import Observation
from .baseline import Baseline


def learn_value(baseline: Baseline, obs: Observation, now: datetime) -> None:
    """Add the reading to the hour's running statistics."""
    try:
        value = float(obs.new)
    except ValueError:
        return
    baseline.add_value(obs.entity_id, value, now)
