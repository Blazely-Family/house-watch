"""Ingest gate: drop entities House Watch has been told (or knows) to ignore.

In:  a Change.  Out: a reason to drop it, or None.

The rule itself is in house/entity_info.py, because the situation review and
the history bootstrap ask the same question: the ignore label on the entity
or its device, helpers computed from other entities, diagnostic and config
entities, and House Watch's own entities. A meter picked in Configure
(power/roles.py), plug meters included, is always let through: picking it is
the household saying "watch this", and whole-house meters are often helpers.
"""

from __future__ import annotations

from ..house import House
from .change import Change


def check(change: Change, house: House) -> str | None:
    """Drop ignored entities."""
    if house.power_role(change.entity_id) or house.is_plug(change.entity_id):
        return None
    if house.info(change.entity_id, change.new).excluded:
        return "ignored entity"
    return None
