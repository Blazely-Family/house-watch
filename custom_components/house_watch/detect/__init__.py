"""Detect stage: why might this observation matter?

Each detector takes a Moment (the observation, its evidence, rarity,
novelty and the profile) and returns a reason in words, or None. Every
detector runs; the reasons are collected in the order of DETECTORS. Any
reason makes the observation a candidate for judging.

Numeric sensors take a separate path through detect/numeric_spike.py,
because they're judged by value rather than by state.
"""

from __future__ import annotations

from collections.abc import Callable

from ..models import Evidence
from . import away_activity, heard_glass, new_entity, rare_for_time, unexplained_opening
from .moment import Moment
from .unknown_plate import UnknownPlate

Detector = Callable[[Moment], str | None]


def build_detectors(unknown_plate: UnknownPlate) -> list[Detector]:
    """The detectors, in the order their reasons are listed."""
    return [
        rare_for_time.detect,
        new_entity.detect,
        unexplained_opening.detect,
        away_activity.detect,
        heard_glass.detect,
        unknown_plate,
    ]


def reasons_for(moment: Moment, detectors: list[Detector]) -> tuple[list[str], Evidence]:
    """Run every detector; return the reasons found and the evidence they saw."""
    reasons = [r for r in (d(moment) for d in detectors) if r]
    return reasons, moment.evidence
