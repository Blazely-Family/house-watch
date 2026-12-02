"""Detector: rare for this time.

In:  a Moment.  Out: a reason, or None.

Flags a change that happens on fewer comparable days than the Rarity
threshold setting. Comparable means the same hour of day, weekday or
weekend, and whether anyone was home (learn/baseline.py).
"""

from __future__ import annotations

from .moment import Moment


def detect(moment: Moment) -> str | None:
    """Rare for the hour, day type and presence."""
    if moment.rarity is not None and moment.rarity < moment.rarity_threshold:
        return f"rare for this time: happens on about {moment.rarity:.0%} of comparable days"
    return None
