"""Binary sensor: is the LLM reachable."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HouseWatchConfigEntry
from .entity import HouseWatchEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the binary sensor."""
    async_add_entities([LlmAvailable(entry.runtime_data)])


class LlmAvailable(HouseWatchEntity, BinarySensorEntity):
    """On when the last LLM call worked."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "llm_available")

    @property
    def is_on(self) -> bool | None:
        return self.watcher.llm_available
