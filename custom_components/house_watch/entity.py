"""Base entity: one House Watch device holds everything."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME, SIGNAL_UPDATE
from .watcher import Watcher


class HouseWatchEntity(Entity):
    """Common bits."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, watcher: Watcher, key: str) -> None:
        """Attach to the watcher."""
        self.watcher = watcher
        self._attr_unique_id = f"{watcher.entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, watcher.entry.entry_id)},
            name=NAME,
            manufacturer="Blazely Family",
            model="House Watch",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        """Refresh when the watcher changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{SIGNAL_UPDATE}_{self.watcher.entry.entry_id}",
                self.async_write_ha_state,
            )
        )
