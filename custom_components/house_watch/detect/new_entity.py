"""Detector: an entity new to the house.

In:  a Moment.  Out: a reason, or None.

is_new_to_house decides novelty (measured before learning): the baseline
has never seen the entity change, the history bootstrap has finished, and
the entity was added to Home Assistant within the last week. A new device
doing things is worth a look; an old one that simply hasn't changed in a
while isn't.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from ..learn.baseline import Baseline
from .moment import Moment

NOVEL_SECONDS = 7 * 24 * 3600


def is_new_to_house(hass: HomeAssistant, baseline: Baseline, entity_id: str, bootstrap_done: bool) -> bool:
    """New to the house: created recently and never seen changing."""
    if not bootstrap_done or not baseline.is_novel_entity(entity_id):
        return False
    entry = er.async_get(hass).async_get(entity_id)
    created = getattr(entry, "created_at", None)
    if not isinstance(created, datetime):
        return False
    return (dt_util.utcnow() - created).total_seconds() < NOVEL_SECONDS


def detect(moment: Moment) -> str | None:
    """First time this entity has been seen."""
    return "first time this entity has been seen" if moment.novel else None
