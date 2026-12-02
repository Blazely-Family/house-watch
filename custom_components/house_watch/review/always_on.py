"""Review gate: something that's always in this state isn't "left on".

In:  a Held and the baseline.
Out: True when this is just how the entity is: it has held the state for
     over a week and has never been seen leaving it (a fridge plug, an
     always-on screen).
"""

from __future__ import annotations

from ..learn.baseline import Baseline
from .held import Held

ALWAYS_ON_SECONDS = 7 * 24 * 3600


def is_its_normal(held: Held, baseline: Baseline) -> bool:
    """True when the entity has never been seen in any other state."""
    st = held.state
    return held.elapsed >= ALWAYS_ON_SECONDS and not baseline.durations.get(st.entity_id, {}).get(st.state)
