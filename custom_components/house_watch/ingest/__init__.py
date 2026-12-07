"""Ingest stage: turn a Home Assistant state change into an Observation, or drop it.

Gates run in the order listed in GATES. Each takes a Change and the House
and returns a reason to drop it, or None to let it through. The first gate
that answers stops the change. The Replay gate runs separately, after the
state-since note, because a restored state still counts for always-tell-me
rules (see watcher.py).

Enrichers then add facts to the Observation's attributes, in the order
listed in ENRICHERS. Each takes the Change, the Observation and the House,
and returns nothing.
"""

from __future__ import annotations

from collections.abc import Callable

from ..house import House
from ..models import Observation
from . import (
    attribute_only,
    event_details,
    ignored_entity,
    plate_guesses,
    plate_owner,
    requested_by,
    text_sensor,
    unavailable,
    vehicle_colour,
    watched_domain,
)
from .change import Change

Gate = Callable[[Change, House], str | None]
Enricher = Callable[[Change, Observation, House], None]

GATES: list[Gate] = [
    watched_domain.check,
    unavailable.check,
    attribute_only.check,
    ignored_entity.check,
    text_sensor.check,
]

ENRICHERS: list[Enricher] = [
    event_details.enrich,
    vehicle_colour.enrich,
    plate_guesses.enrich,
    plate_owner.enrich,
    requested_by.enrich,
]


def first_drop_reason(change: Change, house: House) -> str | None:
    """Run the gates in order; the first reason to drop wins."""
    for gate in GATES:
        reason = gate(change, house)
        if reason:
            return reason
    return None


def enrich(change: Change, obs: Observation, house: House) -> None:
    """Run every enricher in order."""
    for enricher in ENRICHERS:
        enricher(change, obs, house)
