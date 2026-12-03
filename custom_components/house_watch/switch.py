"""Switches: speak, shadow mode, LLM triage, situation review, vision, talk back, second opinion, patrol."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import HouseWatchConfigEntry
from .const import SWITCHES
from .entity import HouseWatchEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add switches."""
    async_add_entities(WatchSwitch(entry.runtime_data, key) for key in SWITCHES)


class WatchSwitch(HouseWatchEntity, SwitchEntity, RestoreEntity):
    """A behaviour switch that survives restarts."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, watcher, key: str) -> None:
        super().__init__(watcher, key)
        self._key = key

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in ("on", "off"):
            self.watcher.switches[self._key] = last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.watcher.switches[self._key]

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.watcher.switches[self._key] = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.watcher.switches[self._key] = False
        self.async_write_ha_state()
