"""Detect data: everything a detector needs to know about one observation.

Measured before the Learn stage updates the baseline, so a change never
counts towards its own normal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models import Evidence, Observation


@dataclass(slots=True)
class Moment:
    """One observation in context."""

    obs: Observation
    profile: str  # Home, Night or Away right now
    evidence: Evidence = field(default_factory=Evidence)  # what happened just before, nearby
    rarity: float | None = None  # share of comparable days this happens on; None = not enough history
    rarity_threshold: float = 0.0  # the Rarity threshold setting
    novel: bool = False  # the entity is new to the house
    heard_glass: bool = False  # a glass-break sensor named in the layout just fired
