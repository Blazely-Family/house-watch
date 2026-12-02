"""Event entity: one event per finding, for automations and history."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HouseWatchConfigEntry
from .const import DOMAIN, SEVERITIES
from .entity import HouseWatchEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the event entity."""
    async_add_entities([FindingEvent(entry.runtime_data)])


class FindingEvent(HouseWatchEntity, EventEntity):
    """Fires with the finding's severity as event type."""

    _attr_event_types = list(SEVERITIES)

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "finding")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(f"{DOMAIN}_finding", self._on_finding))

    @callback
    def _on_finding(self, event: Event) -> None:
        data = dict(event.data)
        data.pop("evidence", None)
        self._trigger_event(data.get("severity", "log"), data)
        self.async_write_ha_state()
