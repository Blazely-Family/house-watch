"""Learn node: learn from one state change.

In:  the baseline, the observation, the state it left and when it entered
     that state, the time, and whether anyone was home.
Out: the baseline updated: one more transition into the new state for this
     hour/day-type/presence slot, and how long the old active state lasted.

Run after the Detect stage has measured rarity, so a change never counts
towards its own normal.
"""

from __future__ import annotations

from datetime import datetime

from ..models import Observation
from .baseline import RESTING_STATES, Baseline


def learn_change(
    baseline: Baseline, obs: Observation, old_state: str | None, old_since: float | None, now: datetime, home: bool
) -> None:
    """Count the transition, and the duration of the state it left (if that was an active state)."""
    baseline.add_transition(obs.entity_id, obs.new, now, home)
    if old_state is not None and old_since is not None and old_state not in RESTING_STATES:
        baseline.add_duration(obs.entity_id, old_state, obs.ts - old_since)
