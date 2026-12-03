"""Ingest node: build the Observation from a Change that got through the gates.

In:  a Change and the House.
Out: an Observation: entity, name, area, device, old -> new state.

For event entities the "new" value is the event type (e.g. "vehicle"), not
the timestamp, and there's no old value. Enrichers add attributes after.
"""

from __future__ import annotations

from ..house import House
from ..models import Observation
from .change import Change


def build(change: Change, house: House) -> Observation:
    """The observation, before enrichment."""
    info = house.info(change.entity_id, change.new)
    if change.is_event:
        new = str(change.new.attributes.get("event_type") or "event")
        old = None
    else:
        new = change.new.state
        old = change.old.state if change.old else None
    return Observation(
        ts=change.ts,
        entity_id=change.entity_id,
        domain=change.domain,
        name=info.name,
        old=old,
        new=new,
        device_class=info.device_class,
        area_id=info.area_id,
        area_name=info.area_name,
        device_id=info.device_id,
        parent_device_id=info.parent_device_id,
    )
