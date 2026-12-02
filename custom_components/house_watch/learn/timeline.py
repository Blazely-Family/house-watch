"""Learn node: the rolling timeline of recent observations.

In:  the timeline and a new observation.
Out: the timeline with it added and anything older than two hours dropped.

Evidence gathering, routing, prompts and "what changed recently?" in chat
all read it. It isn't saved; it rebuilds after a restart.
"""

from __future__ import annotations

from collections import deque

from ..const import TIMELINE_SECONDS
from ..models import Observation


def remember(timeline: deque[Observation], obs: Observation) -> None:
    """Add the observation and drop what's too old."""
    timeline.append(obs)
    while timeline and timeline[0].ts < obs.ts - TIMELINE_SECONDS:
        timeline.popleft()
