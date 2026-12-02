"""Look up an entity's name, area and device, and whether House Watch ignores it.

In:  Home Assistant, the entity id, its current state, the ignore label.
Out: an EntityInfo.

The ignore rule lives here (not in the ingest gate) because the situation
review and the history bootstrap need the same answer. An entity is ignored
when any of these is true:

* it, or its device, carries the ignore label (label a device to skip all of it);
* it is a helper computed from other entities (watching it double-counts its sources);
* it is a diagnostic or config entity;
* it is one of House Watch's own entities.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from ..const import DOMAIN
from ..models import EntityInfo

# Integrations whose entities are computed from other entities.
DERIVED_PLATFORMS = {
    "group",
    "min_max",
    "integration",
    "utility_meter",
    "statistics",
    "derivative",
    "tod",
    "threshold",
    "trend",
}


def look_up(hass: HomeAssistant, entity_id: str, state: State, ignore_label: str) -> EntityInfo:
    """Registry facts for one entity. Entities without a registry entry are watched, with no area."""
    entry = er.async_get(hass).async_get(entity_id)
    excluded = False
    area_id = device_id = parent_device_id = None
    if entry is not None:
        excluded = (
            entry.platform == DOMAIN
            or entry.platform in DERIVED_PLATFORMS
            or entry.entity_category is not None
            or ignore_label in entry.labels
        )
        device_id = entry.device_id
        area_id = entry.area_id
        device = dr.async_get(hass).async_get(device_id) if device_id else None
        if device is not None:
            parent_device_id = device.via_device_id
            excluded = excluded or ignore_label in device.labels
            if area_id is None:
                area_id = device.area_id  # the entity follows its device's area
    area_name = None
    if area_id:
        area = ar.async_get(hass).async_get_area(area_id)
        area_name = area.name if area else None
    return EntityInfo(
        excluded=excluded,
        name=state.name,
        device_class=state.attributes.get("device_class"),
        area_id=area_id,
        area_name=area_name,
        device_id=device_id,
        parent_device_id=parent_device_id,
    )
