"""Learn node: where motion was seen last.

In:  the area -> time map and a new observation.
Out: the map updated when the observation is presence (motion, occupancy,
     a person) in a known area.

Daytime alerts are spoken on the panel where someone was seen last
(deliver/panels.py).
"""

from __future__ import annotations

from ..kinds import is_presence
from ..models import Observation


def note_motion(last_motion: dict[str, float], obs: Observation) -> None:
    """Remember when presence was last seen in the observation's area."""
    if is_presence(obs) and obs.area_id:
        last_motion[obs.area_id] = obs.ts
