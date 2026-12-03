"""Patrol node: what was seen since the last look.

In:  the feed, and one thing that was just seen (an observation, the facts
     code worked out about it at that moment, how common it is at this hour,
     and whether a detector already sent it to the judge).
Out: the feed with it added and anything older than half an hour dropped;
     `since` gives back what was seen after a moment.

The facts are worked out when the thing happens, not when the model reads it,
because a door that was standing open then may be shut by the time the model
looks. It isn't saved; it rebuilds after a restart. No Home Assistant
imports.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..models import Observation

FEED_SECONDS = 30 * 60
MAX_FEED = 600


@dataclass(slots=True)
class Seen:
    """One thing that happened, as the patrol will read it."""

    obs: Observation
    facts: list[str] = field(default_factory=list)  # worked out by code at the moment it happened
    rarity: float | None = None  # share of comparable days this happens on at this hour; None = not known yet
    judged: bool = False  # a detector already sent it to the judge


def note_seen(feed: deque[Seen], seen: Seen) -> None:
    """Add it and drop what's too old."""
    feed.append(seen)
    while feed and (feed[0].obs.ts < seen.obs.ts - FEED_SECONDS or len(feed) > MAX_FEED):
        feed.popleft()


def since(feed: deque[Seen], ts: float) -> list[Seen]:
    """Everything seen after ts, oldest first."""
    return [seen for seen in feed if seen.obs.ts > ts]
