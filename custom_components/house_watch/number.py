"""Number entities: tunables that survive restarts."""

from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HouseWatchConfigEntry
from .const import TUNABLES
from .entity import HouseWatchEntity

_UNITS = {"s": "s", "min": "min", "km/h": "km/h", "W": "W", "V": "V", "%": "%"}


async def async_setup_entry(
    hass: HomeAssistant, entry: HouseWatchConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add tunables."""
    async_add_entities(Tunable(entry.runtime_data, key) for key in TUNABLES)


class Tunable(HouseWatchEntity, RestoreNumber):
    """A tunable value."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX

    def __init__(self, watcher, key: str) -> None:
        super().__init__(watcher, key)
        default, lo, hi, step, unit = TUNABLES[key]
        self._key = key
        self._attr_native_min_value = lo
        self._attr_native_max_value = hi
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = _UNITS.get(unit or "")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self.watcher.tunables[self._key] = float(last.native_value)

    @property
    def native_value(self) -> float:
        return self.watcher.tunables[self._key]

    async def async_set_native_value(self, value: float) -> None:
        self.watcher.tunables[self._key] = value
        self.async_write_ha_state()
