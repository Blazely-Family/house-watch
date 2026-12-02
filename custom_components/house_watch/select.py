"""Selects: profile override and personality."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import HouseWatchConfigEntry
from .const import PROFILE_AUTO, PROFILES
from .entity import HouseWatchEntity
from .personality.phrase_bank import STYLES


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the profile override."""
    async_add_entities([ProfileOverride(entry.runtime_data), PersonalityStyle(entry.runtime_data)])


class ProfileOverride(HouseWatchEntity, SelectEntity, RestoreEntity):
    """Auto, or force Home / Night / Away."""

    _attr_options = [PROFILE_AUTO, *PROFILES]

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "profile_override")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in self._attr_options:
            self.watcher.profile_override = last.state

    @property
    def current_option(self) -> str:
        return self.watcher.profile_override

    async def async_select_option(self, option: str) -> None:
        self.watcher.profile_override = option
        self.watcher.notify_entities()


class PersonalityStyle(HouseWatchEntity, SelectEntity, RestoreEntity):
    """How much character reminders get. Danger is always plain."""

    _attr_options = STYLES

    def __init__(self, watcher) -> None:
        super().__init__(watcher, "personality")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in STYLES:
            self.watcher.style = last.state

    @property
    def current_option(self) -> str:
        return self.watcher.style

    async def async_select_option(self, option: str) -> None:
        changed = option != self.watcher.style
        self.watcher.style = option
        if changed and option != "off":
            self.watcher.bank.lines.clear()  # lines were written for the old style
            self.watcher.queue_bank()
        self.watcher.notify_entities()
